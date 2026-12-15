#!/usr/bin/env vpython3
# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from __future__ import annotations

import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

import generate_vpython_spec

CROSSBENCH_TOML = """\
requires-python = '>=3.14,<3.15'
dependencies = [
  'pytest==9.0.2',
  'pyrefly==1.1.0; sys_platform != "linux" or platform_machine == "x86_64"',
  'ruff==0.15.17'
]
"""


class GenerateVPythonSpecTest(unittest.TestCase):
  def _make_repo(self, tmp_dir: str, cb: str = CROSSBENCH_TOML) -> Path:
    root = Path(tmp_dir)
    cb_path = root / "third_party" / "crossbench" / "vpython.toml"
    cb_path.parent.mkdir(parents=True)
    cb_path.write_text(cb, encoding="utf-8")
    return root

  def test_generate_includes_web_tests_and_crossbench_deps(self):
    with tempfile.TemporaryDirectory() as tmp_dir:
      content = generate_vpython_spec.generate_vpython_toml(
        self._make_repo(tmp_dir)
      )
    parsed = tomllib.loads(content)
    self.assertEqual(parsed["requires-python"], ">=3.14,<3.15")
    self.assertEqual(
      parsed["dependencies"],
      [
        *generate_vpython_spec.WEB_TESTS_DEPS,
        "pytest==9.0.2",
        'pyrefly==1.1.0; sys_platform != "linux" '
        'or platform_machine == "x86_64"',
        "ruff==0.15.17",
      ],
    )

  def test_update_writes_and_upgrades_only_when_changed(self):
    with tempfile.TemporaryDirectory() as tmp_dir:
      root = self._make_repo(tmp_dir)
      with mock.patch.object(
        generate_vpython_spec.subprocess,
        "run",
        return_value=subprocess.CompletedProcess([], 0),
      ) as run_mock:
        self.assertTrue(generate_vpython_spec.update_vpython_spec(root))
        run_mock.assert_called_once_with(
          ["vpython3", "-vpython-tool", "upgrade", str(root / "vpython.toml")],
          check=True,
        )

        run_mock.reset_mock()
        self.assertFalse(generate_vpython_spec.update_vpython_spec(root))
        run_mock.assert_not_called()


if __name__ == "__main__":
  unittest.main()
