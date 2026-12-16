#!/usr/bin/env python3
# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Cached host runner for executing `chromium/web-tests` on shared CI/lab hosts.

Responsibilities:
1. Point `gclient` (`git_cache`), `vpython3` (`VPYTHON_VIRTUALENV_ROOT`), and
   `cipd` (`CIPD_CACHE_DIR`) at concurrency-safe shared caches under
   `--cache-dir`, and configure `git-credential-luci` for
   `chrome-internal.googlesource.com` from `GOOGLE_APPLICATION_CREDENTIALS`.
2. Sync an isolated per-invocation `gclient` workspace under `--work-dir`
   (including the `internal/` `web-tests-internal` checkout), check out the
   requested `git_ref` and optional `internal_git_ref` (including `origin/main`,
   branches, full commit SHAs, or Gerrit `refs/changes/*`), and run
   `gclient runhooks`.
3. Write `test_config.json` and run `cuj/crossbench/runner/run.py`.
4. Copy standalone `web_tests_results.json`, `metrics.json`, and any
   `--extract-file` artifacts into `--results-dir`, archive `results.zip`, and
   clean up the per-invocation workspace.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
  from collections.abc import Sequence

DEFAULT_CACHE_DIR = Path.home() / ".cache" / "web-tests"
DEFAULT_RESULTS_DIR = Path("/tmp/web-tests/results")  # noqa: S108
DEFAULT_WORK_DIR = Path("/tmp/web-tests/work")  # noqa: S108
DEFAULT_EXTRACT_FILES = (
  "web_tests_results.json",
  "metrics.json",
)
WEB_TESTS_REPO_URL = "https://chromium.googlesource.com/chromium/web-tests"
CHROME_INTERNAL_HOST_URL = "https://chrome-internal.googlesource.com"
WEB_TESTS_INTERNAL_REPO_URL = (
  f"{CHROME_INTERNAL_HOST_URL}/chrome/web-tests-internal"
)
SETUP_FAILURE_EXIT_CODE = 3
SETUP_CMD_TIMEOUT_SEC = 1800
ABBREV_HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,39}$")
SAFE_GIT_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def run_cmd(
  cmd: Sequence[str],
  *,
  cwd: Path | None = None,
  timeout: float | None = None,
  check: bool = True,
  capture_output: bool = False,
) -> subprocess.CompletedProcess[str]:
  return subprocess.run(
    list(cmd),
    cwd=str(cwd) if cwd else None,
    timeout=timeout,
    check=check,
    capture_output=capture_output,
    text=True,
  )


def validate_git_ref(git_ref: str) -> str:
  ref = (git_ref or "origin/main").strip()
  if (
    not SAFE_GIT_REF_RE.match(ref)
    or ".." in ref
    or "//" in ref
    or ref.endswith(("/", ".lock"))
  ):
    raise ValueError(f"Invalid git_ref: {git_ref!r}")
  if ref.startswith("origin/"):
    remote_branch = ref.removeprefix("origin/")
    if not SAFE_GIT_REF_RE.match(remote_branch):
      raise ValueError(f"Invalid git_ref: {git_ref!r}")
  if ABBREV_HEX_SHA_RE.match(ref):
    raise ValueError(
      f"Use full 40-character commit SHA instead of abbreviated SHA: {ref!r}"
    )
  return ref


def validate_extract_filename(name: str) -> str:
  cleaned = (name or "").strip()
  if not SAFE_FILENAME_RE.match(cleaned) or ".." in cleaned:
    raise ValueError(f"Invalid --extract-file name: {name!r}")
  return cleaned


def configure_cache_env(cache_dir: Path) -> None:
  """Configures concurrency-safe vpython/CIPD cache and git auth env vars."""
  vpython_dir = cache_dir / "vpython"
  cipd_dir = cache_dir / "cipd"
  vpython_dir.mkdir(parents=True, exist_ok=True)
  cipd_dir.mkdir(parents=True, exist_ok=True)
  os.environ["VPYTHON_VIRTUALENV_ROOT"] = str(vpython_dir)
  os.environ["CIPD_CACHE_DIR"] = str(cipd_dir)
  os.environ.setdefault("DEPOT_TOOLS_UPDATE", "0")
  os.environ.setdefault("DEPOT_TOOLS_METRICS", "0")
  os.environ.setdefault("GCLIENT_SUPPRESS_GIT_VERSION_WARNING", "1")
  os.environ.setdefault("GIT_TERMINAL_PROMPT", "0")

  luci_auth_dir = cache_dir / "luci_auth"
  luci_auth_dir.mkdir(parents=True, exist_ok=True)
  helper_key = f"credential.{CHROME_INTERNAL_HOST_URL}.helper"
  os.environ["GIT_CONFIG_COUNT"] = "2"
  os.environ["GIT_CONFIG_KEY_0"] = helper_key
  os.environ["GIT_CONFIG_VALUE_0"] = ""
  os.environ["GIT_CONFIG_KEY_1"] = helper_key
  os.environ["GIT_CONFIG_VALUE_1"] = (
    "!git-credential-luci"
    f" -secrets-dir {shlex.quote(str(luci_auth_dir))}"
    " -service-account-json "
    f"{shlex.quote(os.environ['GOOGLE_APPLICATION_CREDENTIALS'])}"
  )


def _checkout_git_ref(
  repo_dir: Path,
  repo_url: str,
  ref: str,
  label: str,
) -> None:
  fetch_spec = (
    f"refs/heads/{ref.removeprefix('origin/')}"
    if ref.startswith("origin/")
    else ref
  )
  logging.info("Checking out %s ref: %s", label, ref)
  run_cmd(
    [
      "git",
      "fetch",
      "--no-tags",
      "--depth=1",
      repo_url,
      "--",
      fetch_spec,
    ],
    cwd=repo_dir,
    timeout=SETUP_CMD_TIMEOUT_SEC,
  )
  run_cmd(
    ["git", "checkout", "--force", "--detach", "FETCH_HEAD"],
    cwd=repo_dir,
    timeout=SETUP_CMD_TIMEOUT_SEC,
  )
  head_line = run_cmd(
    ["git", "log", "-1", "--oneline"],
    cwd=repo_dir,
    timeout=SETUP_CMD_TIMEOUT_SEC,
    capture_output=True,
  ).stdout.strip()
  logging.info("Checked out %s HEAD: %s", label, head_line)


def checkout_workspace(
  work_dir: Path,
  cache_dir: Path,
  git_ref: str,
  internal_git_ref: str = "",
) -> Path:
  """Syncs an isolated web-tests workspace backed by shared caches."""
  ref = validate_git_ref(git_ref)
  internal_ref = (
    validate_git_ref(internal_git_ref) if internal_git_ref.strip() else ""
  )
  configure_cache_env(cache_dir)
  git_cache_dir = cache_dir / "git_cache"
  git_cache_dir.mkdir(parents=True, exist_ok=True)

  workspace_dir = work_dir / "workspace"
  shutil.rmtree(workspace_dir, ignore_errors=True)
  workspace_dir.mkdir(parents=True, exist_ok=True)

  gclient_cfg = (
    "solutions = [\n"
    "  {\n"
    '    "name": "web-tests",\n'
    f'    "url": "{WEB_TESTS_REPO_URL}",\n'
    '    "deps_file": "DEPS",\n'
    '    "managed": False,\n'
    '    "custom_vars": {\n'
    '      "checkout_web_tests_dev": False,\n'
    '      "checkout_variations_seed": True,\n'
    '      "checkout_web_tests_internal": True,\n'
    "    },\n"
    "  },\n"
    "]\n"
    f"cache_dir = {str(git_cache_dir)!r}\n"
  )
  (workspace_dir / ".gclient").write_text(gclient_cfg, encoding="utf-8")

  sync_cmd = ["gclient", "sync", "--nohooks", "--noprehooks", "--no-history"]
  logging.info("Syncing isolated workspace via git_cache: %s", git_cache_dir)
  run_cmd(sync_cmd, cwd=workspace_dir, timeout=SETUP_CMD_TIMEOUT_SEC)

  web_tests_dir = workspace_dir / "web-tests"
  deps_path = web_tests_dir / "DEPS"
  prev_deps = deps_path.read_bytes() if deps_path.is_file() else None

  _checkout_git_ref(
    web_tests_dir, WEB_TESTS_REPO_URL, ref, "chromium/web-tests"
  )

  curr_deps = deps_path.read_bytes() if deps_path.is_file() else None
  if curr_deps != prev_deps:
    logging.info("DEPS changed for %s; re-running gclient sync...", ref)
    run_cmd(sync_cmd, cwd=workspace_dir, timeout=SETUP_CMD_TIMEOUT_SEC)

  if internal_ref:
    _checkout_git_ref(
      web_tests_dir / "internal",
      WEB_TESTS_INTERNAL_REPO_URL,
      internal_ref,
      "chrome/web-tests-internal",
    )

  run_cmd(
    ["gclient", "runhooks"], cwd=workspace_dir, timeout=SETUP_CMD_TIMEOUT_SEC
  )
  return web_tests_dir


def archive_results_dir(
  cb_out_dir: Path,
  results_dir: Path,
  extra_extract_files: Sequence[str] = (),
) -> None:
  """Copies standalone artifacts into results_dir and archives results.zip."""
  results_dir.mkdir(parents=True, exist_ok=True)
  entries = list(cb_out_dir.iterdir()) if cb_out_dir.is_dir() else []
  if not entries:
    logging.warning("No output files produced in %s.", cb_out_dir)
    return

  single_run_dir = (
    entries[0] if len(entries) == 1 and entries[0].is_dir() else None
  )
  search_dirs = [single_run_dir, cb_out_dir] if single_run_dir else [cb_out_dir]

  for filename in dict.fromkeys([*DEFAULT_EXTRACT_FILES, *extra_extract_files]):
    src = next(
      (d / filename for d in search_dirs if (d / filename).is_file()), None
    )
    if src is not None:
      dest = results_dir / filename
      try:
        shutil.copy2(src, dest)
        logging.info(
          "Copied standalone artifact %s (%d bytes)",
          dest.name,
          dest.stat().st_size,
        )
      except OSError as exc:
        logging.warning("Failed to copy standalone %s: %s", filename, exc)

  zip_path = shutil.make_archive(
    str(results_dir / "results"),
    "zip",
    root_dir=str(cb_out_dir),
    base_dir=single_run_dir.name if single_run_dir else None,
  )
  logging.info(
    "Archived results directory to %s (%d bytes)",
    Path(zip_path).name,
    Path(zip_path).stat().st_size,
  )


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--device", required=True)
  parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
  parser.add_argument("--results-dir", type=Path, default=DEFAULT_RESULTS_DIR)
  parser.add_argument("--work-dir", type=Path, default=DEFAULT_WORK_DIR)
  parser.add_argument("--config-file", type=Path, default=None)
  parser.add_argument("--config-json", default="{}")
  parser.add_argument("--secrets-file", type=Path, default=None)
  parser.add_argument(
    "--extract-file",
    action="append",
    default=[],
    dest="extract_files",
    help=(
      "Additional top-level output filename to copy into --results-dir"
      " alongside results.zip (may be repeated)."
    ),
  )
  return parser.parse_args(argv)


def load_config_payload(args: argparse.Namespace) -> dict[str, Any]:
  raw_json = (
    args.config_file.read_text(encoding="utf-8")
    if args.config_file is not None
    else (args.config_json or "{}")
  )
  payload = json.loads(raw_json or "{}")
  if not isinstance(payload, dict):
    raise ValueError("Runner config payload must be a JSON object.")
  return payload


def main(argv: Sequence[str]) -> int:
  logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
  )
  args = parse_args(argv)
  cb_out_dir = args.work_dir / "cb_out"
  extra_extract_files: list[str] = []

  try:
    try:
      extra_extract_files = [
        validate_extract_filename(f) for f in args.extract_files
      ]
      payload = load_config_payload(args)
      git_ref = validate_git_ref(str(payload.get("git_ref") or "origin/main"))
      internal_git_ref = str(payload.get("internal_git_ref") or "").strip()
      if internal_git_ref:
        internal_git_ref = validate_git_ref(internal_git_ref)
      platform = str(payload.get("platform") or "adb").strip()
      browser = str(payload.get("browser") or "").strip()
      debug = bool(payload.get("debug"))
      runner_args = payload.get("runner_args") or []
      if not isinstance(runner_args, list):
        raise ValueError("`runner_args` must be a JSON list of strings.")
      test_config = payload.get("test_config")
      if not isinstance(test_config, dict) or not test_config.get("groups"):
        raise ValueError(
          "Runner config payload must include a non-empty `test_config` "
          'object ({"groups": [...]}).'
        )

      secrets_path: Path | None = None
      if args.secrets_file is not None:
        secrets_path = args.secrets_file.resolve()
        if not secrets_path.is_file():
          raise ValueError(f"Secrets file not found: {args.secrets_file}")

      args.work_dir.mkdir(parents=True, exist_ok=True)
      shutil.rmtree(cb_out_dir, ignore_errors=True)
      cb_out_dir.mkdir(parents=True, exist_ok=True)

      test_config_path = args.work_dir / "test_config.json"
      test_config_path.write_text(
        json.dumps(test_config, indent=2), encoding="utf-8"
      )
      web_tests_dir = checkout_workspace(
        args.work_dir,
        args.cache_dir,
        git_ref,
        internal_git_ref=internal_git_ref,
      )
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
      logging.error("web-tests setup failed: %s", exc)
      return SETUP_FAILURE_EXIT_CODE

    runner_dir = web_tests_dir / "cuj" / "crossbench" / "runner"
    device = args.device.strip()
    cmd = ["vpython3", "run.py"]
    if platform != "local":
      cmd.append(f"{platform}:{device}" if device else platform)
    cmd.extend(
      [
        "--out-dir",
        str(cb_out_dir),
        "--no-symlinks",
        "--tests",
        str(test_config_path),
      ]
    )
    if secrets_path is not None:
      cmd.extend(["--secrets", str(secrets_path)])
    if browser:
      cmd.extend(["--browser", browser])
    if debug:
      cmd.append("--debug")
    cmd.extend(s for arg in runner_args if (s := str(arg).strip()))

    logging.info("Executing web-tests runner: %s", " ".join(cmd))
    proc = run_cmd(cmd, cwd=runner_dir, check=False)
    return 1 if proc.returncode == SETUP_FAILURE_EXIT_CODE else proc.returncode
  finally:
    try:
      archive_results_dir(cb_out_dir, args.results_dir, extra_extract_files)
    finally:
      shutil.rmtree(cb_out_dir, ignore_errors=True)
      shutil.rmtree(args.work_dir / "workspace", ignore_errors=True)


if __name__ == "__main__":
  sys.exit(main(sys.argv[1:]))
