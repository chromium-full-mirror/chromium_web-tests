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
from unittest import mock

from crossbench.action_runner.config import DEFAULT_VIRTUAL_DEVICES
from crossbench.action_runner.virtual_device.mouse import (
  MouseVirtualDeviceConfig,
)
from crossbench.benchmarks.loading.config.pages import PagesConfig
from crossbench.benchmarks.loading.input_source import InputSource
from crossbench.cli.config.extension import ExtensionConfig
from crossbench.runner.cooldown import (
  CooldownConfig,
  CooldownTiming,
  CpuIdleGate,
)
from runner import test_discovery
from runner.config import Benchmark, Cuj, TracingPreset
from runner.cooldown_config import CooldownPreset
from runner.paths import BENCHMARKS, CUJS, WEB_TESTS_INDEX, WEB_TESTS_ROOT
from runner.web_tests_config import (
  WEB_TESTS_CONFIG_FILE,
  WebTestsConfig,
  WorkflowConfig,
  load_index,
)

if TYPE_CHECKING:
  from runner.config import Test

SAMPLE_DOCS = (
  'description: "Sample test.", '
  'workflow: { prerequisites: "None.", main_actions: "Runs sample." }, '
  'invariants: ["Preserve sample behavior."]'
)


class WebTestsConfigTestCase(unittest.TestCase):
  def setUp(self) -> None:
    tmp_dir = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
    self.addCleanup(tmp_dir.cleanup)
    self.base_path = Path(tmp_dir.name)
    self.test_path = self.base_path / "sample"
    self.test_path.mkdir()
    for name in (
      "browser-flags.hjson",
      "page-config.hjson",
      "mobile.page-config.hjson",
      "mobile.browser-flags.hjson",
      "probe-config.hjson",
    ):
      (self.test_path / name).write_text("{}", encoding="utf-8")

  def _write_config(self, content: str) -> None:
    (self.test_path / WEB_TESTS_CONFIG_FILE).write_text(
      textwrap.dedent(content), encoding="utf-8"
    )

  def _load(self, content: str) -> dict[str, Cuj]:
    self._write_config(content)
    config = WebTestsConfig.parse(self.test_path / WEB_TESTS_CONFIG_FILE)
    tests = config.tests("sample", self.test_path.resolve(), Cuj)
    return {test.variant: test for test in tests}

  def test_defaults_and_overrides(self) -> None:
    tests = self._load(f"""
        {{
          {SAMPLE_DOCS}
          defaults: {{
            browser_flags: "./browser-flags.hjson"
            tracing_preset: DETAILED
          }}
          variants: {{
            default: {{
              description: "Default run."
              page_config: "./page-config.hjson"
            }}
            mobile: {{
              description: "Mobile run."
              page_config: "./mobile.page-config.hjson"
              browser_flags: "./mobile.browser-flags.hjson"
            }}
          }}
        }}
        """)
    self.assertEqual(sorted(tests), ["", "mobile"])
    default, mobile = tests[""], tests["mobile"]
    self.assertEqual(default.full_name, "sample")
    self.assertEqual(mobile.full_name, "sample_mobile")
    self.assertEqual(
      default.page_config, (self.test_path / "page-config.hjson").resolve()
    )
    self.assertEqual(
      default.browser_flags, (self.test_path / "browser-flags.hjson").resolve()
    )
    self.assertEqual(default.extensions, ())
    self.assertEqual(
      mobile.browser_flags,
      (self.test_path / "mobile.browser-flags.hjson").resolve(),
    )
    self.assertEqual(mobile.tracing_preset, TracingPreset.DETAILED)

  def _write_extension(self, path: str) -> ExtensionConfig:
    unpacked = self.base_path.resolve() / path
    unpacked.mkdir(parents=True)
    (unpacked / "manifest.json").write_text("{}", encoding="utf-8")
    return ExtensionConfig(unpacked=unpacked)

  def test_extensions(self) -> None:
    default_ext = self._write_extension("sample/ext")
    nested_ext = self._write_extension("nested/unpacked")
    cws_id, nested_cws_id = "a" * 32, "b" * 32
    (self.base_path / "nested" / "extensions.hjson").write_text(
      f'["./unpacked", "{nested_cws_id}"]', encoding="utf-8"
    )
    # Files can also refer to another file, as in the tab-stress CUJ.
    (self.test_path / "extensions.hjson").write_text(
      "../nested/extensions.hjson", encoding="utf-8"
    )
    tests = self._load(f"""
        {{
          {SAMPLE_DOCS}
          defaults: {{
            browser_flags: "./browser-flags.hjson"
            page_config: "./page-config.hjson"
            extensions: "./ext"
          }}
          variants: {{
            default: {{ description: "Inherits the defaults." }}
            mixed: {{
              description: "Directory, Chrome Web Store ID and file."
              extensions: ["./ext", "{cws_id}", "./extensions.hjson"]
            }}
            none: {{
              description: "Clears the defaults."
              extensions: []
            }}
          }}
        }}
        """)
    self.assertEqual(tests[""].extensions, (default_ext,))
    self.assertEqual(
      tests["mixed"].extensions,
      (
        default_ext,
        ExtensionConfig(id=cws_id),
        nested_ext,
        ExtensionConfig(id=nested_cws_id),
      ),
    )
    self.assertEqual(tests["none"].extensions, ())

  def test_invalid_extensions(self) -> None:
    (self.test_path / "no-manifest").mkdir()
    (self.test_path / "typo.hjson").write_text(
      '["./missing-extension"]', encoding="utf-8"
    )
    for value in ("./missing", "./no-manifest", "./typo.hjson"):
      with (
        self.subTest(value=value),
        self.assertRaises(argparse.ArgumentTypeError),
      ):
        self._load(f"""
            {{
              {SAMPLE_DOCS}
              defaults: {{ browser_flags: "./browser-flags.hjson" }}
              variants: {{
                default: {{
                  description: "Default run."
                  page_config: "./page-config.hjson"
                  extensions: "{value}"
                }}
              }}
            }}
            """)

  def test_cb_args(self) -> None:
    tests = self._load(f"""
        {{
          {SAMPLE_DOCS}
          defaults: {{ browser_flags: "./browser-flags.hjson" }}
          variants: {{
            default: {{
              description: "Default run."
              cb_args: ["--wpr", "$[WEB_TESTS]/wpr/a b.wprgo", "--debug"]
            }}
          }}
        }}
        """)
    self.assertEqual(
      shlex.split(tests[""].crossbench_args),
      ["--wpr", f"{WEB_TESTS_ROOT.as_posix()}/wpr/a b.wprgo", "--debug"],
    )

  def test_no_cb_args(self) -> None:
    tests = self._load(f"""
        {{
          {SAMPLE_DOCS}
          defaults: {{ browser_flags: "./browser-flags.hjson" }}
          variants: {{ default: {{ description: "Default run." }} }}
        }}
        """)
    self.assertEqual(tests[""].crossbench_args, "")
    self.assertIsNone(tests[""].page_config)
    self.assertEqual(tests[""].virtual_devices, ())
    self.assertIsNone(tests[""].secrets)

  def test_secrets(self) -> None:
    tests = self._load(f"""
        {{
          {SAMPLE_DOCS}
          defaults: {{
            browser_flags: "./browser-flags.hjson"
            secrets: gcp-secret://my-project/my-secret
          }}
          variants: {{
            default: {{ description: "Inherits default URI." }}
            gcs: {{
              description: "Overrides with GCS URI."
              secrets: gs://my-bucket/path/secrets.hjson
            }}
          }}
        }}
        """)
    self.assertEqual(tests[""].secrets, "gcp-secret://my-project/my-secret")
    self.assertEqual(tests["gcs"].secrets, "gs://my-bucket/path/secrets.hjson")

  def test_virtual_devices(self) -> None:
    tests = self._load(f"""
        {{
          {SAMPLE_DOCS}
          defaults: {{
            browser_flags: "./browser-flags.hjson"
            virtual_devices: [
              keyboard
              touchscreen
              {{ type: "mouse", polling_rate_hz: 1000 }}
            ]
          }}
          variants: {{
            default: {{ description: "Default run." }}
            disabled: {{
              description: "Disabled virtual devices."
              virtual_devices: []
            }}
          }}
        }}
        """)
    self.assertEqual(
      tests[""].virtual_devices,
      (
        DEFAULT_VIRTUAL_DEVICES[InputSource.KEYBOARD],
        DEFAULT_VIRTUAL_DEVICES[InputSource.TOUCH],
        MouseVirtualDeviceConfig(name="default_mouse", polling_rate_hz=1000),
      ),
    )
    self.assertEqual(tests["disabled"].virtual_devices, ())

  def test_cooldown_presets_and_inline_override(self) -> None:
    tests = self._load(f"""
        {{
          {SAMPLE_DOCS}
          defaults: {{
            browser_flags: "./browser-flags.hjson"
            cooldown: STEADY_STATE
          }}
          variants: {{
            default: {{ description: "Inherits preset." }}
            disabled: {{
              description: "Disables cooldown."
              cooldown: NONE
            }}
            custom: {{
              description: "Custom inline cooldown."
              cooldown: {{
                when: "before_browser"
                timeout: "2m"
                gates: ["cpu_idle"]
              }}
            }}
          }}
        }}
        """)
    self.assertEqual(
      tests[""].cooldown, CooldownPreset.STEADY_STATE.to_cooldown_config()
    )
    self.assertEqual(
      tests["disabled"].cooldown, CooldownPreset.NONE.to_cooldown_config()
    )
    self.assertEqual(
      tests["custom"].cooldown,
      CooldownConfig(
        when=CooldownTiming.BEFORE_BROWSER,
        timeout=CooldownConfig.parse({"timeout": "2m"}).timeout,
        gates=(CpuIdleGate(),),
      ),
    )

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
    self.assertEqual(
      config.variants_overview, "Two variants: default and mobile."
    )
    self.assertEqual(
      config.workflow,
      WorkflowConfig(
        prerequisites="Requires network access.",
        main_actions="Loads the page and clicks a button.",
        teardown="Clears cookies.",
      ),
    )
    self.assertEqual(
      config.invariants,
      ("Keep native input events.", "Preserve custom timing marks."),
    )
    self.assertEqual(
      config.variants["default"].description, "Desktop baseline."
    )
    self.assertEqual(config.variants["mobile"].description, "Mobile viewport.")

  def test_workflow_optional_teardown(self) -> None:
    self._write_config("""
        {
          description: "Benchmark run."
          workflow: {
            prerequisites: "None required."
            main_actions: "Runs benchmark."
          }
          invariants: ["Keep defaults."]
          defaults: { browser_flags: "./browser-flags.hjson" }
          variants: { default: { description: "Default run." } }
        }
        """)
    config = WebTestsConfig.parse(self.test_path / WEB_TESTS_CONFIG_FILE)
    self.assertEqual(
      config.workflow,
      WorkflowConfig(
        prerequisites="None required.",
        main_actions="Runs benchmark.",
        teardown=None,
      ),
    )

  def test_important_metrics(self) -> None:
    self._write_config(f"""
        {{
          {SAMPLE_DOCS}
          defaults: {{
            browser_flags: "./browser-flags.hjson"
            important_metrics: ["metric_a", "metric_b"]
          }}
          variants: {{
            default: {{
              description: "Inherits defaults."
            }}
            override: {{
              description: "Overrides defaults."
              important_metrics: ["metric_c"]
            }}
            cleared: {{
              description: "Clears inherited defaults."
              important_metrics: []
            }}
          }}
        }}
        """)
    config = WebTestsConfig.parse(self.test_path / WEB_TESTS_CONFIG_FILE)
    self.assertEqual(
      config.defaults.merge(config.variants["default"]).important_metrics,
      ("metric_a", "metric_b"),
    )
    self.assertEqual(
      config.defaults.merge(config.variants["override"]).important_metrics,
      ("metric_c",),
    )
    self.assertEqual(
      config.defaults.merge(config.variants["cleared"]).important_metrics, ()
    )

  def _assert_error(self, content: str, message: str) -> None:
    with self.assertRaisesRegex(argparse.ArgumentTypeError, message):
      self._load(content)

  def test_errors(self) -> None:
    flags = 'browser_flags: "./browser-flags.hjson"'
    vdesc = 'description: "Default run."'
    wf = 'workflow: { prerequisites: "x", main_actions: "y" }'
    inv = 'invariants: ["z"]'
    cases = {
      "variant 'default'(?s:.*)unused properties: 'browser-flags'": f"{{ {SAMPLE_DOCS}, variants: {{ default: {{ "
      'browser-flags: "x" } } }',
      "unused properties: 'variant'": f"{{ {SAMPLE_DOCS}, variants: {{ default: {{ {vdesc} }} }}, "
      "variant: {} }",
      "No value provided for required config option 'variants'": f"{{ {SAMPLE_DOCS}, defaults: {{}} }}",
      "No value provided for required config option 'description'": f"{{ {wf}, {inv}, defaults: {{ {flags} }}, "
      f"variants: {{ default: {{ {vdesc} }} }} }}",
      "No value provided for required config option 'workflow'": f'{{ description: "d", {inv}, defaults: {{ {flags} }}, '
      f"variants: {{ default: {{ {vdesc} }} }} }}",
      "No value provided for required config option 'invariants'": f'{{ description: "d", {wf}, defaults: {{ {flags} }}, '
      f"variants: {{ default: {{ {vdesc} }} }} }}",
      "at least one variant": f"{{ {SAMPLE_DOCS}, variants: {{}} }}",
      "variant 'default': description is required": f"{{ {SAMPLE_DOCS}, defaults: {{ {flags} }}, "
      "variants: { default: {} } }",
      "browser_flags is required": f"{{ {SAMPLE_DOCS}, variants: {{ default: {{ {vdesc} }} }} }}",
      "page_config(?s:.*)path does not exist: 'missing.hjson'": f"{{ {SAMPLE_DOCS}, variants: {{ default: {{ {vdesc}, {flags}, "
      'page_config: "./missing.hjson" } } }',
      "cb_args must be a list of strings": f"{{ {SAMPLE_DOCS}, defaults: {{ {flags} }}, variants: {{ "
      f'default: {{ {vdesc}, cb_args: "--debug" }} }} }}',
      "invalid variant name 'a b'": f"{{ {SAMPLE_DOCS}, defaults: {{ {flags} }}, "
      f'variants: {{ "a b": {{ {vdesc} }} }} }}',
      "description must be set on variants, not defaults": f"{{ {SAMPLE_DOCS}, defaults: {{ {flags}, "
      f'description: "bad" }}, variants: {{ default: {{ {vdesc} }} }} }}',
      "description(?s:.*)Non-empty string value expected": f'{{ description: "", {wf}, {inv}, defaults: {{ {flags} }}, '
      f"variants: {{ default: {{ {vdesc} }} }} }}",
      "variants_overview(?s:.*)Non-empty string value expected": f'{{ {SAMPLE_DOCS}, variants_overview: "", '
      f"defaults: {{ {flags} }}, "
      f"variants: {{ default: {{ {vdesc} }} }} }}",
      "expected a workflow map": f'{{ description: "d", workflow: "run", {inv}, '
      f"defaults: {{ {flags} }}, "
      f"variants: {{ default: {{ {vdesc} }} }} }}",
      "required config option 'prerequisites'": f'{{ description: "d", workflow: {{ main_actions: "x" }}, {inv}, '
      f"defaults: {{ {flags} }}, "
      f"variants: {{ default: {{ {vdesc} }} }} }}",
      "required config option 'main_actions'": f'{{ description: "d", workflow: {{ prerequisites: "x" }}, {inv}, '
      f"defaults: {{ {flags} }}, "
      f"variants: {{ default: {{ {vdesc} }} }} }}",
      "unused properties: 'setup'": f'{{ description: "d", workflow: {{ prerequisites: "x", '
      f'main_actions: "y", setup: "z" }}, {inv}, '
      f"defaults: {{ {flags} }}, "
      f"variants: {{ default: {{ {vdesc} }} }} }}",
      "Expected invariants to be a non-empty sequence": f'{{ description: "d", {wf}, invariants: [], '
      f"defaults: {{ {flags} }}, "
      f"variants: {{ default: {{ {vdesc} }} }} }}",
      "variant 'default'(?s:.*)Non-empty string value expected": f"{{ {SAMPLE_DOCS}, defaults: {{ {flags} }}, "
      'variants: { default: { description: "" } } }',
      "important_metrics(?s:.*)Non-empty string value expected": f"{{ {SAMPLE_DOCS}, defaults: {{ {flags}, "
      'important_metrics: [""] }, '
      f"variants: {{ default: {{ {vdesc} }} }} }}",
      "Unexpected duplicates in important_metrics": f"{{ {SAMPLE_DOCS}, defaults: {{ {flags}, "
      'important_metrics: ["m1", "m1"] }, '
      f"variants: {{ default: {{ {vdesc} }} }} }}",
      "Unknown VirtualDeviceType: 'gamepad'": f"{{ {SAMPLE_DOCS}, defaults: {{ {flags}, "
      'virtual_devices: ["gamepad"] }, '
      f"variants: {{ default: {{ {vdesc} }} }} }}",
      "Unexpected duplicates in virtual_devices": f"{{ {SAMPLE_DOCS}, defaults: {{ {flags}, "
      'virtual_devices: ["touchscreen", "touchscreen"] }, '
      f"variants: {{ default: {{ {vdesc} }} }} }}",
      "Invalid secrets: Expected scheme to be one of 'gcp-secret','gs'": f"{{ {SAMPLE_DOCS}, defaults: {{ {flags}, "
      'secrets: "https://example.com/secrets.json" }, '
      f"variants: {{ default: {{ {vdesc} }} }} }}",
      "secrets(?s:.*)Non-empty string url expected": f"{{ {SAMPLE_DOCS}, defaults: {{ {flags}, "
      'secrets: "" }, '
      f"variants: {{ default: {{ {vdesc} }} }} }}",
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
      textwrap.dedent(f"""
            {{
              {SAMPLE_DOCS}
              defaults: {{ browser_flags: "./browser-flags.hjson" }}
              variants: {{
                default: {{
                  description: "Default run."
                  page_config: "./page-config.hjson"
                }}
              }}
            }}
            """),
      encoding="utf-8",
    )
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
    self.assertEqual(
      test.page_config, (self.test_path / "page-config.hjson").resolve()
    )

  def test_embedded_entry(self) -> None:
    tests = self._load_index(f"""
        {{
          benchmarks: {{
            speedometer: {{
              {SAMPLE_DOCS}
              defaults: {{ browser_flags: "./cujs/sample/browser-flags.hjson" }}
              variants: {{
                default: {{ description: "Default run." }}
                fast: {{ description: "Fast run.", cb_args: ["--fast"] }}
              }}
            }}
          }}
        }}
        """)
    self.assertEqual(sorted(tests), ["speedometer", "speedometer_fast"])
    test = tests["speedometer"]
    self.assertIsInstance(test, Benchmark)
    self.assertEqual(test.crossbench_command, "speedometer")
    self.assertEqual(test.path, self.base_path.resolve())
    self.assertEqual(
      test.browser_flags, (self.test_path / "browser-flags.hjson").resolve()
    )

  def test_empty_index(self) -> None:
    self.assertEqual(self._load_index("{ cujs: {}, benchmarks: {} }"), {})

  def test_index_defaults_precedence(self) -> None:
    override_dir = self.base_path / "cujs" / "override"
    override_dir.mkdir(parents=True)
    for name in ("browser-flags.hjson", "page-config.hjson"):
      (override_dir / name).write_text("{}", encoding="utf-8")
    (override_dir / WEB_TESTS_CONFIG_FILE).write_text(
      textwrap.dedent(f"""
            {{
              {SAMPLE_DOCS}
              defaults: {{
                browser_flags: "./browser-flags.hjson"
                cooldown: NONE
              }}
              variants: {{
                default: {{
                  description: "Test default override."
                  page_config: "./page-config.hjson"
                }}
                moderate: {{
                  description: "Variant override."
                  page_config: "./page-config.hjson"
                  cooldown: THERMAL_MODERATE
                }}
              }}
            }}
            """),
      encoding="utf-8",
    )
    tests = self._load_index("""
        {
          defaults: {
            cooldown: STEADY_STATE
          }
          cujs: {
            sample: ./cujs/sample/web-tests-config.hjson
            override: ./cujs/override/web-tests-config.hjson
          }
        }
        """)
    self.assertEqual(
      tests["sample"].cooldown, CooldownPreset.STEADY_STATE.to_cooldown_config()
    )
    self.assertEqual(
      tests["override"].cooldown, CooldownPreset.NONE.to_cooldown_config()
    )
    self.assertEqual(
      tests["override_moderate"].cooldown,
      CooldownPreset.THERMAL_MODERATE.to_cooldown_config(),
    )

  def test_errors(self) -> None:
    cases = {
      "unused properties: 'test'": "{ test: {} }",
      "test 'a'(?s:.*)config file not found: ./missing.hjson": '{ cujs: { a: "./missing.hjson" } }',
      "invalid test name 'a b'": '{ cujs: { "a b": "./cujs/sample/web-tests-config.hjson" } }',
      "test 'a': expected a config file path or a map": "{ cujs: { a: [] } }",
      "test 'a'(?s:.*)required config option 'variants'": "{ benchmarks: { a: {} } }",
      "benchmarks(?s:.*)Expected dict": "{ benchmarks: [] }",
      "description must be set on variants, not defaults": '{ defaults: { description: "bad" } }',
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
      encoding="utf-8",
    )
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
      WEB_TESTS_ROOT.glob(f"cuj/crossbench/**/{WEB_TESTS_CONFIG_FILE}")
    ):
      with self.subTest(config=str(config_file)):
        self.assertIn(config_file.parent.resolve(), test_paths)

  def test_no_orphan_page_configs(self) -> None:
    # Every top-level *page-config.hjson in a CUJ directory is referenced by
    # a variant in that CUJ's web-tests-config.hjson.
    tests = test_discovery.enumerate_all_tests()
    referenced_page_configs = {
      test.page_config.resolve()
      for test in tests
      if test.page_config is not None
    }
    for cuj_dir in sorted(CUJS.iterdir()):
      if not cuj_dir.is_dir():
        continue
      for page_config in sorted(cuj_dir.glob("*page-config.hjson")):
        with self.subTest(page_config=str(page_config)):
          self.assertIn(page_config.resolve(), referenced_page_configs)

  def test_no_per_test_readmes(self) -> None:
    # Per-test documentation lives in web-tests-config.hjson, not README.md.
    for base_path in (CUJS, BENCHMARKS):
      for test_dir in sorted(base_path.iterdir()):
        if not test_dir.is_dir():
          continue
        readme = test_dir / "README.md"
        with self.subTest(test=test_dir.name):
          self.assertFalse(
            readme.exists(),
            f"{readme} should not exist; document tests in "
            f"{WEB_TESTS_CONFIG_FILE}",
          )

  def test_repository_virtual_devices(self) -> None:
    # Benchmarks should not configure virtual devices, and any CUJ whose page
    # config uses native input injection must declare the corresponding virtual
    # devices in web-tests-config.hjson.
    def _collect_source_devices(
      obj: object, out: set[str], seen: set[int]
    ) -> None:
      if obj is None or id(obj) in seen:
        return
      seen.add(id(obj))
      if src_dev := getattr(obj, "source_device", None):
        out.add(src_dev)
      for attr in (
        "blocks",
        "setup",
        "teardown",
        "login",
        "actions",
        "then_actions",
        "else_actions",
      ):
        child = getattr(obj, attr, None)
        if isinstance(child, (list, tuple)):
          for item in child:
            _collect_source_devices(item, out, seen)
        elif child is not None:
          _collect_source_devices(child, out, seen)

    parsed_cache: dict[Path, set[str]] = {}
    for test in test_discovery.enumerate_all_tests():
      if isinstance(test, Benchmark):
        with self.subTest(benchmark=test.full_name):
          self.assertEqual(test.virtual_devices, ())
      elif isinstance(test, Cuj) and test.page_config:
        if test.page_config not in parsed_cache:
          used: set[str] = set()
          seen: set[int] = set()
          for page in PagesConfig.parse(test.page_config).pages:
            _collect_source_devices(page, used, seen)
          parsed_cache[test.page_config] = used
        used_devices = parsed_cache[test.page_config]
        declared_names = {d.name for d in test.virtual_devices}
        with self.subTest(cuj=test.full_name):
          self.assertTrue(
            used_devices.issubset(declared_names),
            f"{test.full_name} uses native input devices "
            f"{sorted(used_devices - declared_names)} not declared in "
            "virtual_devices",
          )

  def test_repository_cooldown_configs(self) -> None:
    expected_overrides = {
      "browser-startup": CooldownPreset.STEADY_STATE_BEFORE_BROWSER,
      "drive-cleanup": CooldownPreset.NONE,
      "loadline-tablet": CooldownPreset.THERMAL_MODERATE,
      "loadline2-tablet": CooldownPreset.THERMAL_MODERATE,
      "web-power": CooldownPreset.NONE,
    }
    for test in load_index(WEB_TESTS_INDEX):
      expected_preset = expected_overrides.get(
        test.name, CooldownPreset.STEADY_STATE
      )
      with self.subTest(test=test.full_name):
        self.assertEqual(test.cooldown, expected_preset.to_cooldown_config())

  def test_enumerate_all_tests_optional_internal_index(self) -> None:
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      pub_dir = root / "pub"
      int_dir = root / "int"
      pub_dir.mkdir()
      int_dir.mkdir()
      for d in (pub_dir, int_dir):
        (d / "browser-flags.hjson").write_text("{}", encoding="utf-8")
        (d / "page-config.hjson").write_text("{}", encoding="utf-8")
        (d / WEB_TESTS_CONFIG_FILE).write_text(
          f"""
          {{
            {SAMPLE_DOCS}
            defaults: {{ browser_flags: "./browser-flags.hjson" }}
            variants: {{
              default: {{
                description: "Default run."
                page_config: "./page-config.hjson"
              }}
            }}
          }}
          """,
          encoding="utf-8",
        )
      pub_index = root / "pub-index.hjson"
      pub_index.write_text(
        f'{{ cujs: {{ pub-test: "./pub/{WEB_TESTS_CONFIG_FILE}" }} }}',
        encoding="utf-8",
      )
      int_index = root / "int-index.hjson"

      # Absent internal index: only public tests are returned.
      with (
        mock.patch.object(test_discovery, "WEB_TESTS_INDEX", pub_index),
        mock.patch.object(
          test_discovery, "INTERNAL_WEB_TESTS_INDEX", int_index
        ),
      ):
        self.assertEqual(
          [t.name for t in test_discovery.enumerate_all_tests()], ["pub-test"]
        )

      # Present internal index: both public and internal tests are returned.
      int_index.write_text(
        f'{{ cujs: {{ int-test: "./int/{WEB_TESTS_CONFIG_FILE}" }} }}',
        encoding="utf-8",
      )
      with (
        mock.patch.object(test_discovery, "WEB_TESTS_INDEX", pub_index),
        mock.patch.object(
          test_discovery, "INTERNAL_WEB_TESTS_INDEX", int_index
        ),
      ):
        self.assertEqual(
          [t.name for t in test_discovery.enumerate_all_tests()],
          ["pub-test", "int-test"],
        )

      # Duplicate test name across public and internal indices raises ValueError.
      int_index.write_text(
        f'{{ cujs: {{ pub-test: "./int/{WEB_TESTS_CONFIG_FILE}" }} }}',
        encoding="utf-8",
      )
      with (
        mock.patch.object(test_discovery, "WEB_TESTS_INDEX", pub_index),
        mock.patch.object(
          test_discovery, "INTERNAL_WEB_TESTS_INDEX", int_index
        ),
        self.assertRaisesRegex(ValueError, "Duplicate test name: pub-test"),
      ):
        test_discovery.enumerate_all_tests()


if __name__ == "__main__":
  unittest.main()
