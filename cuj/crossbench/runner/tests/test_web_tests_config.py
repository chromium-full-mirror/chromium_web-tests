# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from __future__ import annotations

import argparse
import shlex
import tempfile
import textwrap
import unittest
from pathlib import Path
from typing import TYPE_CHECKING

from runner import test_discovery
from runner.config import Benchmark, Cuj
from runner.paths import BENCHMARKS, CUJS, WEB_TESTS_ROOT
from runner.web_tests_config import (
    WEB_TESTS_CONFIG_FILE,
    WebTestsConfig,
    WorkflowConfig,
    load_index,
)

if TYPE_CHECKING:
  from runner.config import Test


class WebTestsConfigTestCase(unittest.TestCase):

  def setUp(self) -> None:
    tmp_dir = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
    self.addCleanup(tmp_dir.cleanup)
    self.base_path = Path(tmp_dir.name)
    self.test_path = self.base_path / "sample"
    self.test_path.mkdir()
    for name in ("browser-flags.hjson", "page-config.hjson",
                 "mobile.page-config.hjson", "mobile.browser-flags.hjson",
                 "probe-config.hjson", "extensions.hjson"):
      (self.test_path / name).write_text("{}", encoding="utf-8")

  def _write_config(self, content: str) -> None:
    (self.test_path / WEB_TESTS_CONFIG_FILE).write_text(
        textwrap.dedent(content), encoding="utf-8")

  def _load(self, content: str) -> dict[str, Cuj]:
    self._write_config(content)
    config = WebTestsConfig.parse(self.test_path / WEB_TESTS_CONFIG_FILE)
    tests = config.tests("sample", self.test_path.resolve(), Cuj)
    return {test.variant: test for test in tests}

  def test_defaults_and_overrides(self) -> None:
    tests = self._load("""
        {
          defaults: {
            browser_flags: "./browser-flags.hjson"
            probe_config: "./probe-config.hjson"
          }
          variants: {
            default: { page_config: "./page-config.hjson" }
            mobile: {
              page_config: "./mobile.page-config.hjson"
              browser_flags: "./mobile.browser-flags.hjson"
              extensions: "./extensions.hjson"
            }
          }
        }
        """)
    self.assertEqual(sorted(tests), ["", "mobile"])
    default, mobile = tests[""], tests["mobile"]
    self.assertEqual(default.full_name, "sample")
    self.assertEqual(mobile.full_name, "sample_mobile")
    self.assertEqual(default.page_config,
                     (self.test_path / "page-config.hjson").resolve())
    self.assertEqual(default.browser_flags,
                     (self.test_path / "browser-flags.hjson").resolve())
    self.assertIsNone(default.extensions)
    self.assertEqual(mobile.browser_flags,
                     (self.test_path / "mobile.browser-flags.hjson").resolve())
    self.assertEqual(mobile.probe_config,
                     (self.test_path / "probe-config.hjson").resolve())
    self.assertEqual(mobile.extensions,
                     (self.test_path / "extensions.hjson").resolve())

  def test_cb_args(self) -> None:
    tests = self._load("""
        {
          defaults: { browser_flags: "./browser-flags.hjson" }
          variants: {
            default: {
              cb_args: ["--wpr", "$[WEB_TESTS]/wpr/a b.wprgo", "--debug"]
            }
          }
        }
        """)
    self.assertEqual(
        shlex.split(tests[""].crossbench_args),
        ["--wpr", f"{WEB_TESTS_ROOT.as_posix()}/wpr/a b.wprgo", "--debug"])

  def test_no_cb_args(self) -> None:
    tests = self._load("""
        {
          defaults: { browser_flags: "./browser-flags.hjson" }
          variants: { default: {} }
        }
        """)
    self.assertEqual(tests[""].crossbench_args, "")
    self.assertIsNone(tests[""].page_config)

  def test_documentation_fields(self) -> None:
    self._write_config("""
        {
          description: "Benchmarks sample user journey."
          variants_overview: "Two variants: default and mobile."
          workflow: {
            prerequisites: "Requires network access."
            main_actions: "Loads the page and clicks a button."
            teardown: "Clears cookies."
          }
          invariants: [
            "Keep native input events."
            "Preserve custom timing marks."
          ]
          defaults: { browser_flags: "./browser-flags.hjson" }
          variants: {
            default: {
              description: "Desktop baseline."
              page_config: "./page-config.hjson"
            }
            mobile: {
              description: "Mobile viewport."
              page_config: "./mobile.page-config.hjson"
            }
          }
        }
        """)
    config = WebTestsConfig.parse(self.test_path / WEB_TESTS_CONFIG_FILE)
    self.assertEqual(config.description, "Benchmarks sample user journey.")
    self.assertEqual(config.variants_overview,
                     "Two variants: default and mobile.")
    self.assertEqual(
        config.workflow,
        WorkflowConfig(
            prerequisites="Requires network access.",
            main_actions="Loads the page and clicks a button.",
            teardown="Clears cookies.",
        ))
    self.assertEqual(
        config.invariants,
        ("Keep native input events.", "Preserve custom timing marks."))
    self.assertEqual(config.variants["default"].description,
                     "Desktop baseline.")
    self.assertEqual(config.variants["mobile"].description, "Mobile viewport.")

  def test_workflow_optional_teardown(self) -> None:
    self._write_config("""
        {
          workflow: {
            prerequisites: "None required."
            main_actions: "Runs benchmark."
          }
          defaults: { browser_flags: "./browser-flags.hjson" }
          variants: { default: {} }
        }
        """)
    config = WebTestsConfig.parse(self.test_path / WEB_TESTS_CONFIG_FILE)
    self.assertEqual(
        config.workflow,
        WorkflowConfig(
            prerequisites="None required.",
            main_actions="Runs benchmark.",
            teardown=None,
        ))

  def _assert_error(self, content: str, message: str) -> None:
    with self.assertRaisesRegex(argparse.ArgumentTypeError, message):
      self._load(content)

  def test_errors(self) -> None:
    flags = "browser_flags: \"./browser-flags.hjson\""
    cases = {
        "variant 'default'(?s:.*)unused properties: 'browser-flags'":
            "{ variants: { default: { browser-flags: \"x\" } } }",
        "unused properties: 'variant'":
            "{ variants: { default: {} }, variant: {} }",
        "No value provided for required config option 'variants'":
            "{ defaults: {} }",
        "at least one variant":
            "{ variants: {} }",
        "browser_flags is required":
            "{ variants: { default: {} } }",
        "page_config(?s:.*)path does not exist: 'missing.hjson'":
            f"{{ variants: {{ default: {{ {flags}, "
            "page_config: \"./missing.hjson\" } } }",
        "cb_args must be a list of strings":
            f"{{ defaults: {{ {flags} }}, variants: {{ default: "
            "{ cb_args: \"--debug\" } } }",
        "invalid variant name 'a b'":
            f"{{ defaults: {{ {flags} }}, variants: {{ \"a b\": {{}} }} }}",
        "description must be set on variants, not defaults":
            f"{{ defaults: {{ {flags}, description: \"bad\" }}, "
            "variants: { default: {} } }",
        "description(?s:.*)Non-empty string value expected":
            f"{{ description: \"\", defaults: {{ {flags} }}, "
            "variants: { default: {} } }",
        "variants_overview(?s:.*)Non-empty string value expected":
            f"{{ variants_overview: \"\", defaults: {{ {flags} }}, "
            "variants: { default: {} } }",
        "expected a workflow map":
            f"{{ workflow: \"run\", defaults: {{ {flags} }}, "
            "variants: { default: {} } }",
        "required config option 'prerequisites'":
            f"{{ workflow: {{ main_actions: \"x\" }}, defaults: {{ {flags} }}, "
            "variants: { default: {} } }",
        "required config option 'main_actions'":
            f"{{ workflow: {{ prerequisites: \"x\" }}, "
            f"defaults: {{ {flags} }}, variants: {{ default: {{}} }} }}",
        "unused properties: 'setup'":
            f"{{ workflow: {{ prerequisites: \"x\", main_actions: \"y\", "
            f"setup: \"z\" }}, defaults: {{ {flags} }}, "
            "variants: { default: {} } }",
        "Expected invariants to be a non-empty sequence":
            f"{{ invariants: [], defaults: {{ {flags} }}, "
            "variants: { default: {} } }",
        "variant 'default'(?s:.*)Non-empty string value expected":
            f"{{ defaults: {{ {flags} }}, "
            "variants: { default: { description: \"\" } } }",
    }
    for message, content in cases.items():
      with self.subTest(message=message):
        self._assert_error(content, message)


class IndexTestCase(unittest.TestCase):

  def setUp(self) -> None:
    tmp_dir = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
    self.addCleanup(tmp_dir.cleanup)
    self.base_path = Path(tmp_dir.name)
    self.test_path = self.base_path / "cujs" / "sample"
    self.test_path.mkdir(parents=True)
    for name in ("browser-flags.hjson", "page-config.hjson"):
      (self.test_path / name).write_text("{}", encoding="utf-8")
    (self.test_path / WEB_TESTS_CONFIG_FILE).write_text(
        textwrap.dedent("""
            {
              defaults: { browser_flags: "./browser-flags.hjson" }
              variants: { default: { page_config: "./page-config.hjson" } }
            }
            """),
        encoding="utf-8")
    self.index_file = self.base_path / "index.hjson"

  def _load_index(self, content: str) -> dict[str, Test]:
    self.index_file.write_text(textwrap.dedent(content), encoding="utf-8")
    return {test.full_name: test for test in load_index(self.index_file)}

  def test_config_file_entry(self) -> None:
    tests = self._load_index("""
        {
          cujs: {
            renamed: ./cujs/sample/web-tests-config.hjson
          }
        }
        """)
    self.assertEqual(list(tests), ["renamed"])
    test = tests["renamed"]
    self.assertIsInstance(test, Cuj)
    self.assertEqual(test.path, self.test_path.resolve())
    self.assertEqual(test.page_config,
                     (self.test_path / "page-config.hjson").resolve())

  def test_embedded_entry(self) -> None:
    tests = self._load_index("""
        {
          benchmarks: {
            speedometer: {
              defaults: { browser_flags: "./cujs/sample/browser-flags.hjson" }
              variants: { default: {}, fast: { cb_args: ["--fast"] } }
            }
          }
        }
        """)
    self.assertEqual(sorted(tests), ["speedometer", "speedometer_fast"])
    test = tests["speedometer"]
    self.assertIsInstance(test, Benchmark)
    self.assertEqual(test.crossbench_command, "speedometer")
    self.assertEqual(test.path, self.base_path.resolve())
    self.assertEqual(test.browser_flags,
                     (self.test_path / "browser-flags.hjson").resolve())

  def test_empty_index(self) -> None:
    self.assertEqual(self._load_index("{ cujs: {}, benchmarks: {} }"), {})

  def test_errors(self) -> None:
    cases = {
        "unused properties: 'test'":
            "{ test: {} }",
        "test 'a'(?s:.*)config file not found: ./missing.hjson":
            "{ cujs: { a: \"./missing.hjson\" } }",
        "invalid test name 'a b'":
            "{ cujs: { \"a b\": \"./cujs/sample/web-tests-config.hjson\" } }",
        "test 'a': expected a config file path or a map":
            "{ cujs: { a: [] } }",
        "test 'a'(?s:.*)required config option 'variants'":
            "{ benchmarks: { a: {} } }",
        "benchmarks(?s:.*)Expected dict":
            "{ benchmarks: [] }",
    }
    for message, content in cases.items():
      with self.subTest(message=message):
        with self.assertRaisesRegex(argparse.ArgumentTypeError, message):
          self._load_index(content)

  def test_duplicate_names(self) -> None:
    # Names must be unique across cujs and benchmarks.
    self.index_file.write_text(
        textwrap.dedent("""
            {
              cujs: { a: "./cujs/sample/web-tests-config.hjson" }
              benchmarks: { a: "./cujs/sample/web-tests-config.hjson" }
            }
            """),
        encoding="utf-8")
    tests = load_index(self.index_file)
    self.assertEqual(len(tests), 2)
    cuj, benchmark = tests[0], tests[1]
    self.assertIsInstance(cuj, Cuj)
    self.assertIsInstance(benchmark, Benchmark)
    test_discovery.check_unique_names([cuj])
    with self.assertRaisesRegex(ValueError, "Duplicate test name: a"):
      test_discovery.check_unique_names([cuj, benchmark])

  def test_repository_index(self) -> None:
    # Every test directory and every web-tests-config.hjson is listed in the
    # index, so that no test is left out.
    tests = test_discovery.enumerate_all_tests()
    test_paths = {test.path for test in tests}
    for base_path in (CUJS, BENCHMARKS):
      for test_path in sorted(base_path.iterdir()):
        if test_path.is_dir():
          with self.subTest(test=test_path.name):
            self.assertIn(test_path.resolve(), test_paths)
    for config_file in sorted(
        WEB_TESTS_ROOT.glob(f"cuj/crossbench/**/{WEB_TESTS_CONFIG_FILE}")):
      with self.subTest(config=str(config_file)):
        self.assertIn(config_file.parent.resolve(), test_paths)


if __name__ == "__main__":
  unittest.main()
