# Copyright 2025 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from __future__ import annotations

import codecs
import contextlib
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
import urllib
from datetime import UTC
from datetime import datetime as dt
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
  from collections.abc import Iterator, Mapping
  from concurrent.futures import ProcessPoolExecutor

from crossbench import hjson as cb_hjson
from crossbench.action_runner.config import (
  ActionRunnerConfig,
  VirtualDeviceConfig,
)
from crossbench.helper.cwd import change_cwd

from runner.config import (
  RunConfig,
  TargetPlatform,
  TestInvocationConfig,
  TestInvocationState,
  TestStatus,
)
from runner.cooldown_config import build_cooldown_args
from runner.dry_run_worker import run_crossbench_dry_run
from runner.logging import DirectLogCapture, LogCapture, NullLogCapture
from runner.paths import WEB_TESTS_ROOT
from runner.probe_config import write_probe_config

_MAX_ERROR_LOG_CHARS = 4000


class CrlfNormalizer:
  """Converts "\\r\\n" to "\\n" in a stream of text chunks.

  On Windows the child process writes "\\r\\n" line endings, which LogCapture
  would treat as an overwritten transient status line. A trailing "\\r" is
  held back until the next chunk shows whether it starts a "\\r\\n" pair.
  """

  def __init__(self, enabled: bool) -> None:
    self._enabled = enabled
    self._pending_cr = False

  def feed(self, text: str) -> str:
    if not self._enabled:
      return text
    if self._pending_cr:
      text = "\r" + text
    self._pending_cr = text.endswith("\r")
    if self._pending_cr:
      text = text[:-1]
    return text.replace("\r\n", "\n")

  def flush(self) -> str:
    if self._pending_cr:
      self._pending_cr = False
      return "\r"
    return ""


def build_crossbench_args(
  config: TestInvocationConfig,
  run_config: RunConfig,
  probe_config_file: Path | None,
  browser_config_file: Path,
  results_path: Path,
  log_buffer: LogCapture | DirectLogCapture | NullLogCapture,
) -> list[str]:
  """Returns the crossbench arguments of a run of a test."""
  test = config.test
  platform = run_config.platform
  extra_cb_args = shlex.split(test.crossbench_args)
  # Skip test-configured remote secrets during hermetic --dry-run unless the
  # caller explicitly provided --secrets on the command line.
  secrets = run_config.secrets or (None if run_config.dry_run else test.secrets)
  return [
    test.crossbench_command,
    "--out-dir",
    str(results_path),
    *_config_args(test.page_config, config.page_config, probe_config_file),
    *_platform_probe_args(platform, config.record_video),
    "--browser-config",
    str(browser_config_file),
    "--viewport=maximized",
    *_action_runner_args(test.virtual_devices),
    *build_cooldown_args(test.cooldown, platform),
    *_browser_state_args(
      platform, config.clear_browser_cache, config.bypass_oobe
    ),
    *_run_option_args(
      secrets,
      config.playback,
      config.setup_delay,
      config.startup_delay,
      config.stories,
      run_config.debug,
      run_config.dry_run,
    ),
    *_host_args(platform, run_config.no_symlinks, log_buffer),
    "--throw",
    *_test_args(platform, extra_cb_args, run_config.wpr),
  ]


def _config_args(
  page_config_file: Path | None,
  inline_page_config: Mapping[str, Any] | None,
  probe_config_file: Path | None,
) -> list[str]:
  args: list[str] = []
  if inline_page_config:
    args += ["--page-config", json.dumps(dict(inline_page_config))]
  elif page_config_file:
    args += ["--page-config", str(page_config_file)]
  if probe_config_file:
    args += ["--probe-config", str(probe_config_file)]
  return args


def _platform_probe_args(
  platform: TargetPlatform | None, record_video: bool
) -> list[str]:
  args: list[str] = []
  if platform == TargetPlatform.ANDROID:
    args += ["--probe", "logcat", "--env", "{audio_muted:true}"]
  if record_video:
    video_opts = (
      "generate_timestrip:false,merge_runs:false,"
      "max_height:480,bit_rate:1000000,time_limit:0"
    )
    if platform == TargetPlatform.ANDROID:
      video_opts += ",codec_name:'c2.android.avc.encoder'"
    args += ["--probe", f"video:{{{video_opts}}}"]
  return args


def _action_runner_args(
  virtual_devices: tuple[VirtualDeviceConfig, ...],
) -> list[str]:
  if not virtual_devices:
    return []
  return [
    "--action-runner-config",
    json.dumps(ActionRunnerConfig(virtual_devices=virtual_devices).to_json()),
  ]


def _browser_state_args(
  platform: TargetPlatform | None, clear_browser_cache: bool, bypass_oobe: bool
) -> list[str]:
  args: list[str] = []
  if not clear_browser_cache:
    args.append("--keep-browser-cache")
  if platform == TargetPlatform.ANDROID and not bypass_oobe:
    args += ["--no-start-browser", "--no-splash"]
  return args


def _run_option_args(
  secrets: str | None,
  playback: str | None,
  setup_delay: str | None,
  startup_delay: str | None,
  stories: str | None,
  debug: bool,
  dry_run: bool,
) -> list[str]:
  args: list[str] = []
  for flag, value in (
    ("--secrets", secrets),
    ("--playback", playback),
    ("--setup-delay", setup_delay),
    ("--startup-delay", startup_delay),
    ("--stories", stories),
  ):
    if value:
      args += [flag, str(value)]
  if debug:
    args.append("--debug")
  if dry_run:
    args += ["--dry-run", "--env-validation", "skip"]
  else:
    args += ["--env-validation", "warn"]
  return args


def _host_args(
  platform: TargetPlatform | None,
  no_symlinks: bool,
  log_buffer: LogCapture | DirectLogCapture | NullLogCapture,
) -> list[str]:
  args: list[str] = []
  if platform in (None, TargetPlatform.LOCAL):
    # DownloadsProbe only supports Android and ChromeOS.
    args.append("--no-probe=downloads")
  if os.name == "nt" and not no_symlinks:
    log_buffer.write(
      "WARNING: Symlinks are not supported on Windows, "
      "passing --no-symlinks to crossbench.\n"
    )
    no_symlinks = True
  if no_symlinks:
    args.append("--no-symlinks")
  return args


def _test_args(
  platform: TargetPlatform | None,
  extra_cb_args: list[str],
  wpr_path: str | None,
) -> list[str]:
  """Returns the test's own crossbench args, without the ones the platform
  doesn't support, and --wpr."""
  args: list[str] = []
  skip_next = False
  for arg in extra_cb_args:
    if skip_next:
      skip_next = False
      continue
    # Thermal cooldown thresholds are only supported on Android.
    if platform != TargetPlatform.ANDROID:
      if arg == "--cool-down-threshold":
        skip_next = True
        continue
      if arg.startswith("--cool-down-threshold="):
        continue
    args.append(arg)
  # The command-line value of wpr takes precedence over any --wpr from cb-args
  if wpr_path:
    args += ["--wpr", wpr_path]
  return args


def crossbench_command(crossbench_args: list[str]) -> list[str]:
  cb_script = WEB_TESTS_ROOT / "third_party" / "crossbench" / "cb.py"
  return [sys.executable, str(cb_script)] + crossbench_args


def execute_crossbench(
  crossbench_args: list[str],
  results_path: Path,
  log_buffer: LogCapture | DirectLogCapture | NullLogCapture,
) -> None:
  """Runs crossbench and saves its output in results_path."""
  log_buffer.write(f"Running crossbench with args: {crossbench_args}\n")

  cmd = crossbench_command(crossbench_args)

  env = dict(os.environ)
  env["PYTHONUNBUFFERED"] = "1"
  # Windows pipes default to the ANSI code page (e.g. cp1252), which cannot
  # encode crossbench's banner and fails the run.
  env["PYTHONIOENCODING"] = "utf-8"
  if (
    isinstance(log_buffer, LogCapture) or sys.stdout.isatty()
  ) and not env.get("NO_COLOR"):
    env.setdefault("FORCE_COLOR", "1")

  decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
  newlines = CrlfNormalizer(enabled=os.name == "nt")
  log_file_tmp = results_path.with_name(
    results_path.name + "_raw_crossbench_logs.txt"
  )
  with (
    log_file_tmp.open("w", encoding="utf-8", newline="") as raw_log_file,
    subprocess.Popen(
      cmd,
      stdout=subprocess.PIPE,
      stderr=subprocess.STDOUT,
      env=env,
    ) as process,
  ):
    if isinstance(process.stdout, io.BufferedReader):
      while data := process.stdout.read1(4096):
        chunk = newlines.feed(decoder.decode(data, final=False))
        if chunk:
          log_buffer.write(chunk)
          raw_log_file.write(chunk)
      tail = newlines.feed(decoder.decode(b"", final=True)) + newlines.flush()
      if tail:
        log_buffer.write(tail)
        raw_log_file.write(tail)
    returncode = process.wait()

  # Close raw_log_file before moving it: on Windows, an open file handle
  # prevents renaming/replacing the file (WinError 32).
  results_path.mkdir(parents=True, exist_ok=True)
  log_file_tmp.replace(results_path / "raw_crossbench_logs.txt")

  if returncode != 0:
    raise RuntimeError(f"Crossbench failed with exit code {returncode}")


def execute_crossbench_in_pool(
  crossbench_args: list[str],
  cwd: Path,
  results_path: Path,
  log_buffer: LogCapture | DirectLogCapture | NullLogCapture,
  executor: ProcessPoolExecutor,
) -> None:
  """Runs a Crossbench dry-run inside a persistent worker pool."""
  log_buffer.write(f"Running crossbench with args: {crossbench_args}\n")
  output, error_message = executor.submit(
    run_crossbench_dry_run, crossbench_args, cwd, results_path
  ).result()
  if output:
    log_buffer.write(output)
  if error_message is not None:
    raise RuntimeError(error_message)


def get_android_browser_config(
  run_config: RunConfig,
  browser_flags_file: Path,
  extensions: object,
  bypass_oobe: bool = True,
  clear_browser_cache: bool = True,
) -> dict[str, Any]:
  # Default to normal chrome for android
  browser_string = "chrome"

  if run_config.browser:
    browser_string = run_config.browser

  driver_config: dict[str, Any] = {
    "type": "adb",
    "device_id": run_config.device,
    "settings": {
      "bypass_oobe": bypass_oobe,
    },
  }
  if run_config.adb_bin:
    driver_config["adb_bin"] = str(run_config.adb_bin)

  return {
    "flags": str(browser_flags_file),
    "browsers": {
      browser_string: {
        "browser": browser_string,
        "flags": ["flags"],
        "extensions": extensions,
        "clear_cache": clear_browser_cache,
        "driver": driver_config,
      }
    },
  }


def get_chromeos_browser_config(
  run_config: RunConfig,
  browser_flags_file: Path,
  extensions: object,
  clear_browser_cache: bool = True,
) -> dict[str, Any]:
  # Default to normal chrome for ChromeOS
  browser_string = "/opt/google/chrome/chrome"

  if run_config.browser:
    browser_string = run_config.browser

  ssh_info = urllib.parse.urlparse(f"ssh://{run_config.device}")

  return {
    "flags": str(browser_flags_file),
    "browsers": {
      browser_string: {
        "browser": browser_string,
        "flags": ["flags"],
        "extensions": extensions,
        "clear_cache": clear_browser_cache,
        "driver": {
          "type": "chromeos-ssh",
          "settings": {
            "host": ssh_info.hostname,
            "ssh_port": ssh_info.port if ssh_info.port else 22,
            "ssh_user": "root",
          },
        },
      }
    },
  }


def get_local_browser_config(
  run_config: RunConfig,
  browser_flags_file: Path,
  extensions: object,
  clear_browser_cache: bool = True,
) -> dict[str, Any]:

  # Default to normal chrome for local (Linux, macOS and Windows)
  browser_string = "chrome"

  if run_config.browser:
    browser_string = run_config.browser

  browser_entry: dict[str, Any] = {
    "browser": browser_string,
    "flags": ["flags"],
    "extensions": extensions,
    "clear_cache": clear_browser_cache,
  }
  if run_config.dry_run and browser_string == "dry-run":
    # Avoid downloading private GCS WPR archives or building wpr during
    # hermetic dry-run validation.
    browser_entry["network"] = "live"

  return {
    "flags": str(browser_flags_file),
    "browsers": {
      browser_string: browser_entry,
    },
  }


def get_browser_config(
  run_config: RunConfig,
  browser_flags_file: Path,
  extensions: object,
  bypass_oobe: bool = True,
  clear_browser_cache: bool = True,
) -> str:
  # TODO support different chrome versions (i.e. dev/beta)

  if run_config.platform == TargetPlatform.ANDROID:
    config_dict = get_android_browser_config(
      run_config,
      browser_flags_file,
      extensions,
      bypass_oobe=bypass_oobe,
      clear_browser_cache=clear_browser_cache,
    )
  elif run_config.platform == TargetPlatform.CHROME_OS:
    config_dict = get_chromeos_browser_config(
      run_config,
      browser_flags_file,
      extensions,
      clear_browser_cache=clear_browser_cache,
    )
  elif run_config.platform == TargetPlatform.LOCAL:
    config_dict = get_local_browser_config(
      run_config,
      browser_flags_file,
      extensions,
      clear_browser_cache=clear_browser_cache,
    )
  else:
    raise ValueError(f"Unsupported platform type: {run_config.platform}")

  if run_config.variations_seed:
    # Crossbench pushes the seed to remote devices.
    for browser in config_dict["browsers"].values():
      browser["flags"] += [
        f"--variations-test-seed-path={run_config.variations_seed}",
        "--accept-empty-variations-seed-signature",
      ]

  return json.dumps(config_dict)


def load_extensions(extension_config_file: Path | None) -> object:
  if not extension_config_file:
    return None

  with extension_config_file.open(encoding="utf-8") as f:
    extensions = cb_hjson.load_unique_keys(f)
  # Allow extensions config files to be a reference to another file.
  if isinstance(extensions, str):
    extensions = load_extensions(extension_config_file.parent / extensions)
  return extensions


def _read_failure_log_tail(fail_dir: Path | None) -> str | None:
  if fail_dir is None:
    return None
  log_path = fail_dir / "raw_crossbench_logs.txt"
  if not log_path.is_file():
    return None
  text = log_path.read_text(encoding="utf-8", errors="replace").strip()
  return text[-_MAX_ERROR_LOG_CHARS:] if text else None


def build_browser_config(
  config: TestInvocationConfig, run_config: RunConfig
) -> str:
  """Returns the crossbench browser config JSON of a test."""
  test = config.test
  return get_browser_config(
    run_config,
    test.browser_flags,
    load_extensions(test.extensions),
    bypass_oobe=config.bypass_oobe,
    clear_browser_cache=config.clear_browser_cache,
  )


@contextlib.contextmanager
def _temporary_file(content: str) -> Iterator[Path]:
  # Close the file before handing it to crossbench and delete it explicitly
  # afterwards: on Windows a delete-on-close NamedTemporaryFile cannot be
  # opened by another process.
  with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as file:
    file.write(content.encode("utf-8"))
  try:
    yield Path(file.name)
  finally:
    Path(file.name).unlink(missing_ok=True)


def run_test(
  inv_state: TestInvocationState,
  run_config: RunConfig,
  log_buffer: LogCapture | DirectLogCapture | NullLogCapture,
  dry_run_executor: ProcessPoolExecutor | None = None,
) -> bool:
  started_mono = time.monotonic()
  inv_state.status = TestStatus.RUNNING
  inv_state.start_time = dt.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
  inv_state.duration_sec = None
  inv_state.error_message = None
  inv_state.error_trace = None
  inv_state.successes = 0
  inv_state.failures = 0
  inv_state.total_failures = 0

  consecutive_failures = 0
  last_fail_dir: Path | None = None
  last_exception: Exception | None = None

  test_results_root = run_config.results_root / inv_state.config.test.full_name

  success_path = test_results_root / "pass"
  success_path.mkdir(parents=True, exist_ok=True)
  fail_path = test_results_root / "fail"
  fail_path.mkdir(parents=True, exist_ok=True)

  browser_config = build_browser_config(inv_state.config, run_config)
  cwd_ctx: contextlib.AbstractContextManager[Any] = (
    contextlib.nullcontext()
    if (run_config.dry_run and dry_run_executor is not None)
    else change_cwd(inv_state.config.test.path)
  )
  with cwd_ctx:
    while True:
      # Include microseconds so that quick retries within the same second
      # do not reuse an existing output directory.
      timestamp = dt.now().strftime("%Y-%m-%d_%H%M%S_%f")
      current_results_path: Path = test_results_root / timestamp

      full_name = inv_state.config.test.full_name
      log_buffer.write(f"Executing crossbench for Test: {full_name}\n")

      # Kept next to the results as a record of the probes used.
      probe_config_file = write_probe_config(
        inv_state.config.test,
        run_config.platform,
        test_results_root / f"{timestamp}_probe-config.json",
      )

      try:
        with _temporary_file(browser_config) as browser_config_file:
          crossbench_args = build_crossbench_args(
            inv_state.config,
            run_config,
            probe_config_file=probe_config_file,
            browser_config_file=browser_config_file,
            results_path=current_results_path,
            log_buffer=log_buffer,
          )
          if run_config.dry_run and dry_run_executor is not None:
            execute_crossbench_in_pool(
              crossbench_args=crossbench_args,
              cwd=inv_state.config.test.path,
              results_path=current_results_path,
              log_buffer=log_buffer,
              executor=dry_run_executor,
            )
          else:
            execute_crossbench(
              crossbench_args=crossbench_args,
              results_path=current_results_path,
              log_buffer=log_buffer,
            )
        if current_results_path.is_dir():
          success_results_dest = success_path / timestamp
          current_results_path.replace(success_results_dest)
          current_results_path = success_results_dest
        inv_state.successes += 1
        consecutive_failures = 0
      except Exception as e:  # noqa: BLE001
        last_exception = e
        log_buffer.write(
          f"Crossbench invocation for Test: {full_name} "
          f"failed\nFailure exception: {e}\n"
        )
        inv_state.failures = consecutive_failures + 1
        inv_state.total_failures += 1
        consecutive_failures += 1
        try:
          fail_results_dest = fail_path / timestamp
          current_results_path.replace(fail_results_dest)
          current_results_path = fail_results_dest
          last_fail_dir = fail_results_dest
        except Exception:  # noqa: BLE001
          if current_results_path.is_dir():
            last_fail_dir = current_results_path

      log_buffer.write(f"Web tests results: {current_results_path}\n")

      if (
        inv_state.config.max_consecutive_failures
        and consecutive_failures >= inv_state.config.max_consecutive_failures
      ):
        break

      if (
        not inv_state.config.min_successes
        or inv_state.successes >= inv_state.config.min_successes
      ):
        break

  passed = inv_state.successes >= (inv_state.config.min_successes or 1)
  inv_state.duration_sec = time.monotonic() - started_mono
  if passed:
    inv_state.status = TestStatus.PASS
  else:
    inv_state.status = TestStatus.FAIL
    inv_state.error_message = (
      str(last_exception) if last_exception else "Crossbench test failed"
    )
    inv_state.error_trace = _read_failure_log_tail(last_fail_dir)
  return passed
