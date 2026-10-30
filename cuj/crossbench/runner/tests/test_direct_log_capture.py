# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from __future__ import annotations

import io
import sys
import unittest
from unittest import mock

from runner.logging import DirectLogCapture


class DirectLogCaptureTestCase(unittest.TestCase):

  def test_unencodable_characters_are_replaced(self) -> None:
    # On Windows, redirected stdout uses the locale encoding (e.g. cp1252).
    raw = io.BytesIO()
    stdout = io.TextIOWrapper(raw, encoding="cp1252", newline="")
    with mock.patch.object(sys, "stdout", stdout):
      DirectLogCapture().write("progress \u258c done\n")
    self.assertEqual(raw.getvalue(), b"progress ? done\n")


if __name__ == "__main__":
  unittest.main()
