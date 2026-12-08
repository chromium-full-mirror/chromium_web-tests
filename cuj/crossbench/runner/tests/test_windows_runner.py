# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from __future__ import annotations

import io
import os
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from runner import runner as runner_module
from runner.config import Cuj, RunConfig, TargetPlatform
from runner.config import TestInvocationConfig as InvocationConfig
from runner.logging import LogCapture

SYMLINK_WARNING = "Symlinks are not supported on Windows"


def _crossbench_args(platform: TargetPlatform,
                     results_path: Path,
                     log_buffer: LogCapture,
                     crossbench_args: str = "",
                     no_symlinks: bool = False) -> list[str]:
  config = InvocationConfig(
      Cuj(name="sample",
          variant="",
          path=results_path.parent,
          probe_config=None,
          browser_flags=results_path.parent / "browser-flags.hjson",
          extensions=None,
          crossbench_args=crossbench_args))
  run_config = RunConfig(
      platform=platform,
      device=None,
      adb_bin=None,
      browser=None,
      secrets=None,
      wpr=None,
      upload=False,
      results_root=results_path.parent,
      tag=None,
      debug=False,
      dry_run=True,
      no_symlinks=no_symlinks,
      list_tests=False,
      tests=[config])
  return runner_module.build_crossbench_args(
      config,
      run_config,
      probe_config_file=None,
      browser_config_file=results_path.parent / "browser-config.json",
      results_path=results_path,
      log_buffer=log_buffer)


class ExecuteCrossbenchSymlinksTestCase(unittest.TestCase):

  def setUp(self) -> None:
    tmp_dir = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
    self.addCleanup(tmp_dir.cleanup)
    self.results_path = Path(tmp_dir.name) / "run"
    self.log_buffer = LogCapture(max_lines=50)
    self.cmd: list[str] = []
    self.env: dict[str, str] = {}
    self.child_output = b""

  def _fake_popen(self, cmd: list[str], **kwargs: Any) -> mock.MagicMock:
    self.cmd = cmd
    self.env = kwargs["env"]
    process = mock.MagicMock()
    process.stdout = io.BufferedReader(io.BytesIO(self.child_output))
    process.wait.return_value = 0
    process.__enter__.return_value = process
    return process

  def _execute(self, host_os_name: str, no_symlinks: bool) -> None:
    # Only replace os inside runner.runner: patching the real os.name would
    # also change pathlib and tempfile behavior in this process.
    fake_os = types.SimpleNamespace(name=host_os_name, environ=os.environ)
    with mock.patch.object(runner_module, "os", fake_os), \
        mock.patch.object(runner_module.subprocess, "Popen",
                          side_effect=self._fake_popen):
      crossbench_args = _crossbench_args(
          TargetPlatform.LOCAL,
          self.results_path,
          self.log_buffer,
          no_symlinks=no_symlinks)
      runner_module.execute_crossbench(crossbench_args, self.results_path,
                                       self.log_buffer)

  def test_windows_forces_no_symlinks_with_warning(self) -> None:
    self._execute(host_os_name="nt", no_symlinks=False)
    self.assertEqual(self.cmd.count("--no-symlinks"), 1)
    self.assertIn(SYMLINK_WARNING, self.log_buffer.get_text())

  def test_windows_explicit_no_symlinks_has_no_warning(self) -> None:
    self._execute(host_os_name="nt", no_symlinks=True)
    self.assertEqual(self.cmd.count("--no-symlinks"), 1)
    self.assertNotIn(SYMLINK_WARNING, self.log_buffer.get_text())

  def test_posix_keeps_symlinks(self) -> None:
    self._execute(host_os_name="posix", no_symlinks=False)
    self.assertNotIn("--no-symlinks", self.cmd)
    self.assertNotIn(SYMLINK_WARNING, self.log_buffer.get_text())

  def test_posix_explicit_no_symlinks(self) -> None:
    self._execute(host_os_name="posix", no_symlinks=True)
    self.assertEqual(self.cmd.count("--no-symlinks"), 1)
    self.assertNotIn(SYMLINK_WARNING, self.log_buffer.get_text())

  def test_child_uses_utf8_stdio(self) -> None:
    self._execute(host_os_name="nt", no_symlinks=False)
    self.assertEqual(self.env["PYTHONIOENCODING"], "utf-8")

  def _raw_log(self) -> str:
    raw_log = self.results_path / "raw_crossbench_logs.txt"
    return raw_log.read_text(encoding="utf-8", newline="")

  def test_windows_normalizes_crlf(self) -> None:
    self.child_output = b"   GET\r\r\nAction failed\r\n"
    self._execute(host_os_name="nt", no_symlinks=False)
    self.assertTrue(self._raw_log().endswith("   GET\r\nAction failed\n"))
    self.assertIn("Action failed", self.log_buffer.get_text())

  def test_posix_keeps_crlf(self) -> None:
    self.child_output = b"Action failed\r\n"
    self._execute(host_os_name="posix", no_symlinks=False)
    self.assertTrue(self._raw_log().endswith("Action failed\r\n"))


class CrlfNormalizerTestCase(unittest.TestCase):

  def test_crlf_split_across_chunks(self) -> None:
    normalizer = runner_module.CrlfNormalizer(enabled=True)
    self.assertEqual(normalizer.feed("line one\r"), "line one")
    self.assertEqual(normalizer.feed("\nline two\r\n"), "\nline two\n")
    self.assertEqual(normalizer.flush(), "")

  def test_transient_status_stays_transient(self) -> None:
    normalizer = runner_module.CrlfNormalizer(enabled=True)
    self.assertEqual(normalizer.feed("   GET\r"), "   GET")
    self.assertEqual(normalizer.feed("Finished\r\n"), "\rFinished\n")
    self.assertEqual(normalizer.feed("status\r\r\n"), "status\r\n")

  def test_flush_emits_held_carriage_return(self) -> None:
    normalizer = runner_module.CrlfNormalizer(enabled=True)
    self.assertEqual(normalizer.feed("prompt\r"), "prompt")
    self.assertEqual(normalizer.flush(), "\r")
    self.assertEqual(normalizer.flush(), "")

  def test_disabled_is_passthrough(self) -> None:
    normalizer = runner_module.CrlfNormalizer(enabled=False)
    self.assertEqual(normalizer.feed("a\r\nb\r"), "a\r\nb\r")
    self.assertEqual(normalizer.flush(), "")


if __name__ == "__main__":
  unittest.main()
