#!/usr/bin/env python3
# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Unit tests for tools/cached_runner.py."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import cached_runner


class ValidateInputsTests(unittest.TestCase):
  def test_valid_refs(self) -> None:
    self.assertEqual(cached_runner.validate_git_ref(""), "origin/main")
    self.assertEqual(
      cached_runner.validate_git_ref("origin/main"), "origin/main"
    )
    self.assertEqual(
      cached_runner.validate_git_ref("refs/changes/12/1234567/2"),
      "refs/changes/12/1234567/2",
    )
    full_sha = "0123456789abcdef0123456789abcdef01234567"
    self.assertEqual(cached_runner.validate_git_ref(full_sha), full_sha)

  def test_rejects_option_injection_and_malformed_refs(self) -> None:
    for bad in (
      "--upload-pack=evil",
      "-c",
      "origin/..main",
      "origin/-flag",
      "refs/heads//main",
      "main@{1}",
      "refs/heads/main.lock",
      "refs/heads/",
      "main;id",
      "deadbeef1234",
    ):
      with self.assertRaises(ValueError, msg=f"should reject {bad!r}"):
        cached_runner.validate_git_ref(bad)

  def test_validate_extract_filename(self) -> None:
    self.assertEqual(
      cached_runner.validate_extract_filename("extra_results.txt"),
      "extra_results.txt",
    )
    for bad in ("", "../secret", "dir/file.txt", "-flag"):
      with self.assertRaises(ValueError, msg=f"should reject {bad!r}"):
        cached_runner.validate_extract_filename(bad)


class CachedCheckoutTests(unittest.TestCase):
  def test_syncs_workspace_fetches_ref_and_runs_hooks(self) -> None:
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      work_dir = root / "work"
      cache_dir = root / "cache"
      sa_file = root / "sa.json"
      sa_file.write_text("{}", encoding="utf-8")
      seen_cmds: list[list[str]] = []

      def fake_run_cmd(cmd, *, cwd=None, **_kwargs):
        seen_cmds.append(list(cmd))
        if cmd[:2] == ["gclient", "sync"]:
          assert cwd is not None
          wt = Path(cwd) / "web-tests"
          wt.mkdir(parents=True, exist_ok=True)
          (wt / "DEPS").write_text("deps = {}\n", encoding="utf-8")
        elif cmd[:2] == ["git", "checkout"]:
          assert cwd is not None
          # Simulate a CL that modified DEPS to verify conditional re-sync.
          (Path(cwd) / "DEPS").write_text(
            "deps = {'a': 'b'}\n", encoding="utf-8"
          )
        elif cmd[:2] == ["git", "log"]:
          return subprocess.CompletedProcess(cmd, 0, stdout="abc1234 subject\n")
        return subprocess.CompletedProcess(cmd, 0, stdout="")

      with mock.patch.object(
        cached_runner, "run_cmd", side_effect=fake_run_cmd
      ):
        with mock.patch.dict(
          os.environ,
          {"GOOGLE_APPLICATION_CREDENTIALS": str(sa_file)},
          clear=False,
        ):
          wt = cached_runner.checkout_workspace(
            work_dir, cache_dir, "refs/changes/12/12345/1"
          )
          self.assertEqual(wt, work_dir / "workspace" / "web-tests")
          self.assertEqual(
            os.environ["VPYTHON_VIRTUALENV_ROOT"], str(cache_dir / "vpython")
          )
          self.assertEqual(
            os.environ["CIPD_CACHE_DIR"], str(cache_dir / "cipd")
          )

      gclient_text = (work_dir / "workspace" / ".gclient").read_text(
        encoding="utf-8"
      )
      self.assertIn('"checkout_web_tests_dev": False', gclient_text)
      self.assertIn('"checkout_variations_seed": True', gclient_text)
      self.assertIn('"checkout_web_tests_internal": True', gclient_text)
      self.assertIn(
        f"cache_dir = {str(cache_dir / 'git_cache')!r}", gclient_text
      )
      self.assertIn(
        [
          "git",
          "fetch",
          "--no-tags",
          "--depth=1",
          cached_runner.WEB_TESTS_REPO_URL,
          "--",
          "refs/changes/12/12345/1",
        ],
        seen_cmds,
      )
      self.assertEqual(
        sum(1 for c in seen_cmds if c[:2] == ["gclient", "sync"]), 2
      )
      self.assertEqual(seen_cmds[-1], ["gclient", "runhooks"])

  def test_checks_out_internal_git_ref_after_deps_resync(self) -> None:
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      work_dir = root / "work"
      cache_dir = root / "cache"
      sa_file = root / "sa.json"
      sa_file.write_text("{}", encoding="utf-8")
      seen_calls: list[tuple[list[str], Path | None]] = []

      def fake_run_cmd(cmd, *, cwd=None, **_kwargs):
        seen_calls.append((list(cmd), Path(cwd) if cwd else None))
        if cmd[:2] == ["gclient", "sync"]:
          assert cwd is not None
          wt = Path(cwd) / "web-tests"
          (wt / "internal").mkdir(parents=True, exist_ok=True)
          (wt / "DEPS").write_text("deps = {}\n", encoding="utf-8")
        elif cmd[:2] == ["git", "checkout"] and cwd == (
          work_dir / "workspace" / "web-tests"
        ):
          assert cwd is not None
          (Path(cwd) / "DEPS").write_text(
            "deps = {'a': 'b'}\n", encoding="utf-8"
          )
        elif cmd[:2] == ["git", "log"]:
          return subprocess.CompletedProcess(cmd, 0, stdout="def5678 subject\n")
        return subprocess.CompletedProcess(cmd, 0, stdout="")

      with mock.patch.object(
        cached_runner, "run_cmd", side_effect=fake_run_cmd
      ):
        with mock.patch.dict(
          os.environ,
          {"GOOGLE_APPLICATION_CREDENTIALS": str(sa_file)},
          clear=False,
        ):
          wt = cached_runner.checkout_workspace(
            work_dir,
            cache_dir,
            "origin/main",
            internal_git_ref="refs/changes/18/10229018/2",
          )

      internal_dir = wt / "internal"
      internal_fetch = (
        [
          "git",
          "fetch",
          "--no-tags",
          "--depth=1",
          cached_runner.WEB_TESTS_INTERNAL_REPO_URL,
          "--",
          "refs/changes/18/10229018/2",
        ],
        internal_dir,
      )
      self.assertIn(internal_fetch, seen_calls)
      last_sync_idx = max(
        i
        for i, (cmd, _) in enumerate(seen_calls)
        if cmd[:2] == ["gclient", "sync"]
      )
      internal_fetch_idx = seen_calls.index(internal_fetch)
      runhooks_idx = seen_calls.index(
        (["gclient", "runhooks"], work_dir / "workspace")
      )
      self.assertGreater(internal_fetch_idx, last_sync_idx)
      self.assertLess(internal_fetch_idx, runhooks_idx)

  def test_configures_git_credential_luci_from_adc(self) -> None:
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      cache_dir = root / "cache"
      sa_file = root / "sa key.json"

      with mock.patch.dict(
        os.environ, {"GOOGLE_APPLICATION_CREDENTIALS": str(sa_file)}, clear=True
      ):
        cached_runner.configure_cache_env(cache_dir)

        self.assertEqual(os.environ["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(os.environ["GIT_CONFIG_COUNT"], "2")
        self.assertEqual(
          os.environ["GIT_CONFIG_KEY_0"],
          "credential.https://chrome-internal.googlesource.com.helper",
        )
        self.assertEqual(os.environ["GIT_CONFIG_VALUE_0"], "")
        self.assertEqual(
          os.environ["GIT_CONFIG_KEY_1"],
          "credential.https://chrome-internal.googlesource.com.helper",
        )
        self.assertIn(
          "!git-credential-luci -secrets-dir ",
          os.environ["GIT_CONFIG_VALUE_1"],
        )
        self.assertIn(
          f"-service-account-json '{sa_file}'",
          os.environ["GIT_CONFIG_VALUE_1"],
        )
        self.assertTrue((cache_dir / "luci_auth").is_dir())


class ArchiveAndMainTests(unittest.TestCase):
  def test_archive_extracts_standalone_files_and_zips(self) -> None:
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      cb_out = root / "cb_out"
      run_dir = cb_out / "2026-12-02_speedometer"
      run_dir.mkdir(parents=True)
      (run_dir / "extra_summary.txt").write_text(
        "score: 25.0\n", encoding="utf-8"
      )
      (run_dir / "web_tests_results.json").write_text(
        '{"tests":[{"test":"speedometer_3.1","passes":1,"failures":0}]}',
        encoding="utf-8",
      )
      (run_dir / "metrics.json").write_text(
        '{"metrics":[{"name":"score","value":25.0}]}', encoding="utf-8"
      )

      results_dir = root / "results"
      cached_runner.archive_results_dir(
        cb_out, results_dir, extra_extract_files=["extra_summary.txt"]
      )

      self.assertEqual(
        (results_dir / "extra_summary.txt").read_text(encoding="utf-8"),
        "score: 25.0\n",
      )
      self.assertIn(
        "speedometer_3.1",
        (results_dir / "web_tests_results.json").read_text(encoding="utf-8"),
      )
      self.assertIn(
        '"value":25.0',
        (results_dir / "metrics.json").read_text(encoding="utf-8"),
      )
      with zipfile.ZipFile(results_dir / "results.zip") as zf:
        self.assertIn("2026-12-02_speedometer/metrics.json", set(zf.namelist()))

  def test_main_runs_cleans_workspace_and_remaps_exit_code_3(self) -> None:
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      work_dir = root / "work"
      results_dir = root / "results"
      cache_dir = root / "cache"
      secrets_file = root / "secrets.json"
      secrets_file.write_text("{}", encoding="utf-8")
      config_file = root / "config.json"
      config_file.write_text(
        json.dumps(
          {
            "git_ref": "origin/main",
            "internal_git_ref": "refs/changes/18/10229018/3",
            "platform": "adb",
            "browser": "com.android.chrome",
            "runner_args": ["--variations-seed=new"],
            "test_config": {
              "groups": [{"filter_regex": "^speedometer_3\\.1$"}]
            },
          }
        ),
        encoding="utf-8",
      )

      wt_dir = work_dir / "workspace" / "web-tests"
      (wt_dir / "cuj" / "crossbench" / "runner").mkdir(parents=True)

      seen_cmds: list[list[str]] = []

      def fake_run_cmd(cmd, **_kwargs):
        seen_cmds.append(list(cmd))
        out_dir = Path(cmd[cmd.index("--out-dir") + 1]) / "2026-12-02_run"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "metrics.json").write_text("{}", encoding="utf-8")
        (out_dir / "custom.txt").write_text("ok", encoding="utf-8")
        return subprocess.CompletedProcess(
          cmd, cached_runner.SETUP_FAILURE_EXIT_CODE
        )

      with (
        mock.patch.object(
          cached_runner, "checkout_workspace", return_value=wt_dir
        ) as mock_checkout,
        mock.patch.object(cached_runner, "run_cmd", side_effect=fake_run_cmd),
      ):
        rc = cached_runner.main(
          [
            "--device",
            "127.0.0.1:5555",
            "--cache-dir",
            str(cache_dir),
            "--work-dir",
            str(work_dir),
            "--results-dir",
            str(results_dir),
            "--config-file",
            str(config_file),
            "--secrets-file",
            str(secrets_file),
            "--extract-file",
            "custom.txt",
          ]
        )

      self.assertEqual(rc, 1)
      mock_checkout.assert_called_once_with(
        work_dir,
        cache_dir,
        "origin/main",
        internal_git_ref="refs/changes/18/10229018/3",
      )
      self.assertEqual(len(seen_cmds), 1)
      self.assertEqual(
        seen_cmds[0][:3], ["vpython3", "run.py", "adb:127.0.0.1:5555"]
      )
      self.assertIn("--secrets", seen_cmds[0])
      self.assertIn("--variations-seed=new", seen_cmds[0])
      self.assertTrue((results_dir / "metrics.json").is_file())
      self.assertTrue((results_dir / "custom.txt").is_file())
      self.assertTrue((results_dir / "results.zip").is_file())
      self.assertFalse((work_dir / "workspace").exists())

  def test_main_rejects_non_list_runner_args(self) -> None:
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      rc = cached_runner.main(
        [
          "--device",
          "127.0.0.1:5555",
          "--work-dir",
          str(root / "work"),
          "--results-dir",
          str(root / "results"),
          "--config-json",
          json.dumps(
            {
              "runner_args": "--debug",
              "test_config": {"groups": [{"filter_regex": "^s$"}]},
            }
          ),
        ]
      )
      self.assertEqual(rc, cached_runner.SETUP_FAILURE_EXIT_CODE)


if __name__ == "__main__":
  unittest.main()
