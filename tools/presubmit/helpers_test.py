#!/usr/bin/env vpython3
# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from __future__ import annotations

import fnmatch
import os
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from presubmit import common, format_check, ruff_check


class CommonHelpersTest(unittest.TestCase):

  def _make_input_api(self, root: str = "/repo") -> mock.MagicMock:
    input_api = mock.MagicMock()
    input_api.fnmatch = fnmatch
    input_api.os_path = os.path
    input_api.platform = "linux"
    input_api.PresubmitLocalPath.return_value = root
    input_api.change.RepositoryRoot.return_value = root
    return input_api

  def test_is_skipped_path(self) -> None:
    input_api = self._make_input_api()
    self.assertTrue(common.IsSkippedPath(input_api, "third_party/crossbench/a"))
    self.assertTrue(common.IsSkippedPath(input_api, "buildtools/foo"))
    self.assertFalse(common.IsSkippedPath(input_api, "tools/format_files.py"))

  def test_get_node_executable_linux_and_windows(self) -> None:
    input_api = self._make_input_api("/repo")
    self.assertEqual(
        common.GetNodeExecutable(input_api),
        "/repo/third_party/crossbench/third_party/node/bin/node",
    )
    input_api.platform = "win32"
    self.assertEqual(
        common.GetNodeExecutable(input_api),
        "/repo/third_party/crossbench/third_party/node/node.exe",
    )


class FormatCheckTest(unittest.TestCase):

  def test_commit_uses_check_flag_and_presubmit_error(self) -> None:
    input_api = mock.MagicMock()
    input_api.python3_executable = "vpython3"
    input_api.change.RepositoryRoot.return_value = "/repo"
    output_api = mock.MagicMock()
    output_api.PresubmitError.side_effect = lambda msg, **kw: ("err", msg, kw)

    proc = subprocess.CompletedProcess(
        [], returncode=1, stdout="/repo/a.hjson\n", stderr="")
    with mock.patch.object(
        format_check.subprocess, "run", return_value=proc) as run_mock:
      results = format_check.CheckFormattedFiles(
          input_api, output_api, ["a.hjson", "b.py"], on_commit=True)

    cmd = run_mock.call_args.args[0]
    self.assertIn("--check", cmd)
    self.assertIn("/repo/a.hjson", cmd)
    self.assertNotIn("/repo/b.py", cmd)
    self.assertEqual(len(results), 1)
    self.assertEqual(results[0][0], "err")  # type: ignore[index]

  def test_upload_auto_fixes_and_returns_prompt_warning(self) -> None:
    input_api = mock.MagicMock()
    input_api.python3_executable = "vpython3"
    input_api.change.RepositoryRoot.return_value = "/repo"
    output_api = mock.MagicMock()
    output_api.PresubmitPromptWarning.side_effect = (
        lambda msg, **kw: ("warn", msg, kw)
    )

    proc = subprocess.CompletedProcess(
        [], returncode=1, stdout="/repo/a.pbtxt\n", stderr="")
    with mock.patch.object(
        format_check.subprocess, "run", return_value=proc) as run_mock:
      results = format_check.CheckFormattedFiles(
          input_api, output_api, ["a.pbtxt"], on_commit=False)

    cmd = run_mock.call_args.args[0]
    self.assertNotIn("--check", cmd)
    self.assertEqual(len(results), 1)
    self.assertEqual(results[0][0], "warn")  # type: ignore[index]


class RuffCheckTest(unittest.TestCase):

  def test_commit_does_not_pass_fix(self) -> None:
    input_api = mock.MagicMock()
    input_api.python3_executable = "vpython3"
    input_api.subprocess = subprocess
    output_api = mock.MagicMock()

    with (
        mock.patch.object(
            ruff_check, "GetUntrackedFiles", return_value=["scratch.py"]),
        mock.patch.object(
            ruff_check.subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 0, "", ""),
        ) as run_mock,
    ):
      results = ruff_check.RunRuff(
          input_api, output_api, Path("/repo"), on_commit=True)

    self.assertEqual(results, [])
    cmd = run_mock.call_args.args[0]
    self.assertNotIn("--fix", cmd)
    self.assertIn("--extend-exclude", cmd)
    self.assertIn("scratch.py", cmd)

  def test_upload_passes_fix_and_exit_nonzero_on_fix(self) -> None:
    input_api = mock.MagicMock()
    input_api.python3_executable = "vpython3"
    output_api = mock.MagicMock()

    with (
        mock.patch.object(ruff_check, "GetUntrackedFiles", return_value=[]),
        mock.patch.object(
            ruff_check.subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 0, "", ""),
        ) as run_mock,
    ):
      ruff_check.RunRuff(input_api, output_api, Path("/repo"), on_commit=False)

    cmd = run_mock.call_args.args[0]
    self.assertIn("--fix", cmd)
    self.assertIn("--exit-non-zero-on-fix", cmd)


if __name__ == "__main__":
  unittest.main()
