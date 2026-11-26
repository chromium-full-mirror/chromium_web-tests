# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Checks that web-tests-config.hjson reproduces the legacy test discovery.

For every CUJ and benchmark directory, the legacy config files are converted
to web-tests-config.hjson content, loaded with the new loader and compared
field by field with the tests from the file-name-based discovery.
"""

from __future__ import annotations

import shlex
import tempfile
import textwrap
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Type

from crossbench import hjson as cb_hjson
from crossbench.helper.cwd import change_cwd
from runner.config import Benchmark, Cuj
from runner.legacy_config import (
    add_to_index,
    format_web_tests_config,
    legacy_web_tests_config,
    migrate_test_dir,
)
from runner.paths import BENCHMARKS, CUJS
from runner.test_discovery import (
    enumerate_tests,
    is_page_config,
    is_probe_config_or_cb_args,
)
from runner.web_tests_config import (
    WebTestsConfig,
    has_web_tests_config,
    load_index,
)

if TYPE_CHECKING:
  from runner.config import Test


def _optional_path(path: Path | None) -> Path | None:
  return path.resolve() if path else None


def _comparable(test: Test) -> tuple[object, ...]:
  return (
      test.name,
      test.variant,
      test.path.resolve(),
      _optional_path(test.probe_config),
      test.browser_flags.resolve(),
      _optional_path(test.extensions),
      _optional_path(test.page_config),
      tuple(shlex.split(test.crossbench_args)),
  )


class LegacyConfigEquivalenceTestCase(unittest.TestCase):

  def _check_all(self, base_path: Path, defines_variant: Callable[[Path], bool],
                 test_class: Type[Test]) -> None:
    legacy_tests: dict[Path, set[tuple[object, ...]]] = {}
    for test in enumerate_tests(base_path, defines_variant, test_class):
      legacy_tests.setdefault(test.path, set()).add(_comparable(test))
    self.assertGreater(len(legacy_tests), 0)
    for test_path, expected in sorted(legacy_tests.items()):
      if has_web_tests_config(test_path):
        continue
      with self.subTest(test=test_path.name):
        config = legacy_web_tests_config(test_path, defines_variant)
        # Round-trip through the formatted text, as a migrated file would.
        parsed = cb_hjson.loads_unique_keys(format_web_tests_config(config))
        with change_cwd(test_path):
          tests = WebTestsConfig.parse(parsed).tests(test_path.name, test_path,
                                                     test_class)
        actual = {_comparable(t) for t in tests}
        self.assertEqual(actual, expected)

  def test_cujs(self) -> None:
    self._check_all(CUJS, is_page_config, Cuj)

  def test_benchmarks(self) -> None:
    self._check_all(BENCHMARKS, is_probe_config_or_cb_args, Benchmark)


class FormatWebTestsConfigTestCase(unittest.TestCase):

  def test_format(self) -> None:
    config = {
        "defaults": {
            "browser_flags": "./browser-flags.hjson",
            "cb_args": ["--wpr", "$[WEB_TESTS]/a.wprgo"],
        },
        "variants": {
            "default": {},
            "fast": {
                "page_config": "./fast.page-config.hjson"
            },
        },
    }
    text = format_web_tests_config(config)
    self.assertIn("    browser_flags: ./browser-flags.hjson\n", text)
    self.assertIn('    cb_args: ["--wpr", "$[WEB_TESTS]/a.wprgo"]\n', text)
    self.assertIn("    default: {}\n", text)
    self.assertEqual(cb_hjson.loads_unique_keys(text), config)


INDEX_HEADER = "// Copyright 2026 The Chromium Authors\n// The test index.\n"


class MigrateTestDirTestCase(unittest.TestCase):

  def setUp(self) -> None:
    tmp_dir = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
    self.addCleanup(tmp_dir.cleanup)
    self.base_path = Path(tmp_dir.name).resolve()
    self.cujs = self.base_path / "cujs"
    self.test_path = self.cujs / "sample"
    self.test_path.mkdir(parents=True)
    for name in ("browser-flags.hjson", "page-config.hjson",
                 "fast.page-config.hjson"):
      (self.test_path / name).write_text("{}", encoding="utf-8")
    (self.test_path / "cb-args").write_text("--debug", encoding="utf-8")
    self.index_file = self.base_path / "index.hjson"
    self.index_file.write_text(
        INDEX_HEADER + "{\n  cujs: {}\n  benchmarks: {}\n}\n", encoding="utf-8")

  def test_migrate(self) -> None:
    expected = {
        _comparable(test)
        for test in enumerate_tests(self.cujs, is_page_config, Cuj)
    }
    unused = migrate_test_dir(self.test_path, self.index_file)
    self.assertEqual(unused, [self.test_path / "cb-args"])
    self.assertEqual(
        self.index_file.read_text(encoding="utf-8"),
        INDEX_HEADER + textwrap.dedent("""\
            {
              cujs: {
                sample: ./cujs/sample/web-tests-config.hjson
              }
              benchmarks: {}
            }
            """))
    actual = {_comparable(test) for test in load_index(self.index_file)}
    self.assertEqual(actual, expected)

  def test_add_to_index_sorts_tests(self) -> None:
    add_to_index(self.index_file, "benchmarks", {"b": "./b.hjson"})
    add_to_index(self.index_file, "benchmarks", {"a": "./a.hjson"})
    index = cb_hjson.loads_unique_keys(
        self.index_file.read_text(encoding="utf-8"))
    self.assertEqual(index, {
        "cujs": {},
        "benchmarks": {
            "a": "./a.hjson",
            "b": "./b.hjson"
        }
    })


if __name__ == "__main__":
  unittest.main()
