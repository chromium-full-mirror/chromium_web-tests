# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from __future__ import annotations

import argparse
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from runner import runner as runner_module
from runner.config import CliConfig, TargetPlatform
from runner.logging import LogCapture


class TargetPlatformLocalTestCase(unittest.TestCase):

  def test_local_is_default(self) -> None:
    cli_config = CliConfig.from_cmdline([])
    self.assertEqual(cli_config.platform, TargetPlatform.LOCAL)

  def test_mac_removed(self) -> None:
    # macOS runs use --platform local, like Linux and Windows.
    with self.assertRaises(argparse.ArgumentTypeError):
      TargetPlatform.parse("mac")
    with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
      CliConfig.from_cmdline(["--platform", "mac"])


class LocalCrossbenchArgsTestCase(unittest.TestCase):

  def setUp(self) -> None:
    tmp_dir = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
    self.addCleanup(tmp_dir.cleanup)
    self.results_path = Path(tmp_dir.name) / "run"
    self.cmd: list[str] = []

  def _fake_popen(self, cmd: list[str], **kwargs: Any) -> mock.MagicMock:
    del kwargs
    self.cmd = cmd
    process = mock.MagicMock()
    process.stdout = None
    process.wait.return_value = 0
    process.__enter__.return_value = process
    return process

  def test_local_disables_downloads_probe(self) -> None:
    with mock.patch.object(
        runner_module.subprocess, "Popen", side_effect=self._fake_popen):
      runner_module.execute_crossbench(
          cb_benchmark_name="loading",
          probe_config_file=None,
          browser_config="{}",
          additional_crossbench_args="--cool-down-threshold=moderate",
          debug=False,
          dry_run=True,
          no_symlinks=True,
          results_path=self.results_path,
          log_buffer=LogCapture(max_lines=50),
          platform=TargetPlatform.LOCAL)
    self.assertIn("--no-probe=downloads", self.cmd)


if __name__ == "__main__":
  unittest.main()
