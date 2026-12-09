#!/usr/bin/env vpython3
# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import format_files


class FormatFilesTest(unittest.TestCase):

  def test_get_txtpbfmt_prefers_cipd_binary(self):
    with tempfile.TemporaryDirectory() as tmp_dir:
      fake_cipd = Path(tmp_dir) / "txtpbfmt"
      fake_cipd.write_text("#!/bin/sh\n", encoding="utf-8")
      with mock.patch.object(format_files, "CIPD_TXTPBFMT_BIN", fake_cipd):
        self.assertEqual(format_files.get_txtpbfmt(), fake_cipd)

  def test_get_txtpbfmt_falls_back_to_path(self):
    with tempfile.TemporaryDirectory() as tmp_dir:
      missing_cipd = Path(tmp_dir) / "missing"
      with (
          mock.patch.object(format_files, "CIPD_TXTPBFMT_BIN", missing_cipd),
          mock.patch.object(
              format_files.shutil, "which", return_value="/usr/bin/txtpbfmt"
          ),
      ):
        self.assertEqual(
            format_files.get_txtpbfmt(), Path("/usr/bin/txtpbfmt")
        )

  def test_get_txtpbfmt_raises_when_missing(self):
    with tempfile.TemporaryDirectory() as tmp_dir:
      missing_cipd = Path(tmp_dir) / "missing"
      with (
          mock.patch.object(format_files, "CIPD_TXTPBFMT_BIN", missing_cipd),
          mock.patch.object(format_files.shutil, "which", return_value=None),
      ):
        with self.assertRaises(FileNotFoundError):
          format_files.get_txtpbfmt()

  def test_check_only_does_not_modify_file(self):
    with tempfile.TemporaryDirectory() as tmp_dir:
      sample = Path(tmp_dir) / "sample.hjson"
      sample.write_text("{a:1}\n", encoding="utf-8")
      with mock.patch.object(
          format_files,
          "FORMATTERS",
          {".hjson": lambda _: "{\n  a: 1\n}\n"},
      ):
        rc = format_files.format_files([str(sample)], check_only=True)
      self.assertEqual(rc, format_files.EXIT_UNFORMATTED)
      self.assertEqual(sample.read_text(encoding="utf-8"), "{a:1}\n")

  def test_error_returns_nonzero_exit_code(self):
    with tempfile.TemporaryDirectory() as tmp_dir:
      sample = Path(tmp_dir) / "bad.textproto"
      sample.write_text("foo: 1\n", encoding="utf-8")

      def fail(_path: Path) -> str:
        raise FileNotFoundError("txtpbfmt missing")

      with mock.patch.object(
          format_files,
          "FORMATTERS",
          {".textproto": fail},
      ):
        rc = format_files.format_files([str(sample)], check_only=True)
      self.assertEqual(rc, format_files.EXIT_ERROR)


if __name__ == "__main__":
  unittest.main()
