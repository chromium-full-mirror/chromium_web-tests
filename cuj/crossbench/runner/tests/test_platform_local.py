# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from __future__ import annotations

import argparse
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from runner import runner as runner_module
from runner.config import CliConfig, Cuj, RunConfig, TargetPlatform
from runner.config import TestInvocationConfig as InvocationConfig
from runner.logging import LogCapture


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

  def test_local_disables_downloads_probe(self) -> None:
    cmd = _crossbench_args(
        TargetPlatform.LOCAL,
        self.results_path,
        LogCapture(max_lines=50),
        crossbench_args="--cool-down-threshold=moderate")
    self.assertIn("--no-probe=downloads", cmd)
    self.assertNotIn("--cool-down-threshold=moderate", cmd)


if __name__ == "__main__":
  unittest.main()
