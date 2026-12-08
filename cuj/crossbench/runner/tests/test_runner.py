# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from runner import runner as runner_module
from runner.config import TargetPlatform
from runner.logging import LogCapture


class ExecuteCrossbenchAudioMuteTestCase(unittest.TestCase):

  def setUp(self) -> None:
    tmp_dir = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
    self.addCleanup(tmp_dir.cleanup)
    self.results_path = Path(tmp_dir.name) / "run"
    self.log_buffer = LogCapture(max_lines=50)
    self.cmd: list[str] = []

  def _fake_popen(self, cmd: list[str], **kwargs: Any) -> mock.MagicMock:
    del kwargs
    self.cmd = cmd
    process = mock.MagicMock()
    process.stdout = io.BufferedReader(io.BytesIO(b""))
    process.wait.return_value = 0
    process.__enter__.return_value = process
    return process

  def _execute(
      self,
      platform: TargetPlatform | None,
      dry_run: bool = True,
  ) -> None:
    with mock.patch.object(
        runner_module.subprocess, "Popen", side_effect=self._fake_popen):
      runner_module.execute_crossbench(
          cb_benchmark_name="loading",
          probe_config_file=None,
          browser_config="{}",
          additional_crossbench_args="",
          debug=False,
          dry_run=dry_run,
          no_symlinks=False,
          results_path=self.results_path,
          log_buffer=self.log_buffer,
          platform=platform,
      )

  def test_android_enables_audio_muted(self) -> None:
    self._execute(platform=TargetPlatform.ANDROID)
    idx = self.cmd.index("--env")
    self.assertEqual(self.cmd[idx + 1], "{audio_muted:true}")

  def test_non_android_does_not_enable_audio_muted(self) -> None:
    for platform in (
        None,
        TargetPlatform.CHROME_OS,
        TargetPlatform.LOCAL,
    ):
      with self.subTest(platform=platform):
        self._execute(platform=platform)
        self.assertNotIn("--env", self.cmd)

  def test_env_validation_defaults_to_warn(self) -> None:
    self._execute(platform=TargetPlatform.ANDROID, dry_run=False)
    idx = self.cmd.index("--env-validation")
    self.assertEqual(self.cmd[idx + 1], "warn")

  def test_dry_run_sets_env_validation_skip(self) -> None:
    self._execute(platform=TargetPlatform.ANDROID, dry_run=True)
    idx = self.cmd.index("--env-validation")
    self.assertEqual(self.cmd[idx + 1], "skip")


if __name__ == "__main__":
  unittest.main()
