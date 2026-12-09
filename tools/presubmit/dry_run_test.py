#!/usr/bin/env vpython3
# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from __future__ import annotations

import io
import json
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from presubmit import dry_run


class DryRunTest(unittest.TestCase):
  def test_run_dry_run_uses_and_cleans_tempdir(self) -> None:
    captured_out_dir: list[Path] = []

    def fake_run(
      cmd: list[str], check: bool = False
    ) -> subprocess.CompletedProcess[str]:
      del check
      out_idx = cmd.index("--out-dir")
      out_dir = Path(cmd[out_idx + 1])
      self.assertTrue(out_dir.is_dir())
      captured_out_dir.append(out_dir)
      self.assertIn("--platform=local", cmd)
      self.assertIn("--browser=dry-run", cmd)
      self.assertIn("--dry-run", cmd)
      self.assertIn("--no-symlinks", cmd)
      return subprocess.CompletedProcess(cmd, returncode=0)

    with mock.patch.object(dry_run.subprocess, "run", side_effect=fake_run):
      rc = dry_run.run_dry_run(tests_regex="youtube")

    self.assertEqual(rc, 0)
    self.assertEqual(len(captured_out_dir), 1)
    self.assertFalse(captured_out_dir[0].exists())

  def test_run_dry_run_reports_failure_trace_before_cleanup(self) -> None:

    def fake_run(
      cmd: list[str], check: bool = False
    ) -> subprocess.CompletedProcess[str]:
      del check
      out_dir = Path(cmd[cmd.index("--out-dir") + 1])
      run_dir = out_dir / "2026-12-08_120000"
      run_dir.mkdir(parents=True)
      (run_dir / "web_tests_results.json").write_text(
        json.dumps(
          {
            "tests": [
              {
                "name": "youtube",
                "variant": "default",
                "status": "FAIL",
                "error_message": "Crossbench failed with exit code 1",
                "error_trace": "ValueError: invalid page config",
              },
              {
                "name": "docs",
                "variant": "",
                "status": "PASS",
              },
            ]
          }
        ),
        encoding="utf-8",
      )
      return subprocess.CompletedProcess(cmd, returncode=1)

    stderr = io.StringIO()
    with (
      mock.patch.object(dry_run.subprocess, "run", side_effect=fake_run),
      mock.patch.object(dry_run.sys, "stderr", stderr),
    ):
      rc = dry_run.run_dry_run()

    self.assertEqual(rc, 1)
    output = stderr.getvalue()
    self.assertIn("youtube (default)", output)
    self.assertIn("ValueError: invalid page config", output)
    self.assertNotIn("docs", output)


if __name__ == "__main__":
  unittest.main()
