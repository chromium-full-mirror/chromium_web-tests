# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from __future__ import annotations

import argparse
import json
import re
import tempfile
import textwrap
import types
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from crossbench.cli.config.driver_type import BrowserDriverType
from crossbench.cli.config.probe import ProbeConfig
from crossbench.cli.config.probe_list import ProbeListConfig
from crossbench.probes.cb_perfetto.chrome_triggers import ChromeTriggerConfig
from runner import probe_config as probe_config_module
from runner.config import (
  TRACE_CONFIG_SUFFIX,
  Cuj,
  TracingPreset,
)
from runner.config import Test as WebTest
from runner.paths import TRACE_CONFIG_DIR
from runner.probe_config import build_probe_config, write_probe_config
from runner.test_discovery import enumerate_all_tests
from runner.web_tests_config import WEB_TESTS_CONFIG_FILE, WebTestsConfig


def _cuj(**probe_fields: Any) -> Cuj:
  return Cuj(
    name="sample",
    variant="",
    path=Path("."),
    browser_flags=Path("browser-flags.hjson"),
    crossbench_args="",
    **probe_fields,
  )


def _probe_summary(config_file: Path) -> list[tuple[str, dict[str, str]]]:
  """Describes the probes Crossbench creates from a probe config file."""
  return [
    (
      type(probe).__name__,
      {key: _stable_repr(value) for key, value in sorted(vars(probe).items())},
    )
    for probe in ProbeListConfig.parse(config_file).probes
  ]


def _stable_repr(value: object) -> str:
  # Default object reprs include the memory address, which differs per object.
  return re.sub(r" at 0x[0-9a-fA-F]+", "", repr(value))


class ProbeConfigTestCase(unittest.TestCase):
  def setUp(self) -> None:
    tmp_dir = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
    self.addCleanup(tmp_dir.cleanup)
    self.tmp_path = Path(tmp_dir.name)

  def test_every_test_builds_a_valid_probe_config(self) -> None:
    # Crossbench accepts the probe config of every test variant on every
    # platform. Variants often share their settings: each is checked once.
    tests: dict[str, WebTest] = {}
    for test in enumerate_all_tests():
      if test.tracing_preset:
        key = json.dumps(
          [
            test.tracing_preset.value,
            test.metrics,
            test.extra_probes,
            test.chrome_triggers,
          ],
          default=str,
        )
        tests.setdefault(key, test)
    self.assertGreater(len(tests), 0)
    for index, test in enumerate(tests.values()):
      for driver_type in (
        BrowserDriverType.ANDROID,
        BrowserDriverType.CHROMEOS_SSH,
        BrowserDriverType.WEB_DRIVER,
      ):
        with self.subTest(test=test.full_name, platform=driver_type.to_json()):
          generated = write_probe_config(
            test,
            driver_type,
            self.tmp_path
            / f"probe-config-{index}-{driver_type.to_json()}.json",
          )
          assert generated
          self.assertTrue(_probe_summary(generated))

  def _probes(
    self, driver_type: BrowserDriverType, host_os_name: str = "posix"
  ) -> dict[str, dict[str, Any]]:
    test = _cuj(
      tracing_preset=TracingPreset.DETAILED,
      extra_probes=(ProbeConfig.parse("dump_heap"),),
    )
    fake_os = types.SimpleNamespace(name=host_os_name)
    with mock.patch.object(probe_config_module, "os", fake_os):
      config = build_probe_config(test, driver_type)
    json.dumps(config)
    return {probe["name"]: probe for probe in config["probes"]}

  def test_chrome_triggers(self) -> None:
    trigger = ChromeTriggerConfig.parse(
      {
        "name": "laggy",
        "histogram_name": "A.B",
        "min_value": 5,
        "stop_delay": "1500ms",
        "debounce": "10s",
        "activation_delay": "90s",
      }
    )
    test = _cuj(
      tracing_preset=TracingPreset.RING_BUFFER, chrome_triggers=(trigger,)
    )
    perfetto = {
      probe["name"]: probe
      for probe in build_probe_config(test, BrowserDriverType.ANDROID)["probes"]
    }["perfetto"]
    self.assertEqual(
      perfetto["chrome_triggers"],
      [
        {
          "name": "laggy",
          "histogram_name": "A.B",
          "min_value": 5,
          "stop_delay": 1.5,
          "debounce": 10.0,
          "activation_delay": 90.0,
          "max_triggers": 5,
        }
      ],
    )
    # Crossbench reads the written trigger back unchanged.
    self.assertEqual(
      ChromeTriggerConfig.parse(perfetto["chrome_triggers"][0]), trigger
    )
    self.assertEqual(
      self._probes(BrowserDriverType.ANDROID)["perfetto"]["chrome_triggers"], []
    )

  def test_desktop_drops_downloads_probe(self) -> None:
    self.assertIn("downloads", self._probes(BrowserDriverType.ANDROID))
    probes = self._probes(BrowserDriverType.WEB_DRIVER)
    self.assertNotIn("downloads", probes)
    self.assertIn("dump_heap", probes)

  def test_trace_config_path_on_posix(self) -> None:
    perfetto = self._probes(BrowserDriverType.WEB_DRIVER)["perfetto"]
    self.assertEqual(
      perfetto["textproto"], str(TracingPreset.DETAILED.trace_config)
    )

  def test_windows_trace_config_drops_write_into_file(self) -> None:
    original = TracingPreset.DETAILED.trace_config.read_text(encoding="utf-8")
    self.assertIn("write_into_file", original)
    perfetto = self._probes(BrowserDriverType.WEB_DRIVER, host_os_name="nt")[
      "perfetto"
    ]
    trace_config = perfetto["textproto"]
    self.assertIsInstance(trace_config, dict)
    for field in ("writeIntoFile", "fileWritePeriodMs", "maxFileSizeBytes"):
      self.assertNotIn(field, trace_config)
    self.assertIn("buffers", trace_config)
    # The checked-in trace config is not modified.
    self.assertEqual(
      TracingPreset.DETAILED.trace_config.read_text(encoding="utf-8"), original
    )

  def test_windows_config_is_valid_for_crossbench(self) -> None:
    test = _cuj(tracing_preset=TracingPreset.LONG_RUNNING)
    fake_os = types.SimpleNamespace(name="nt")
    with mock.patch.object(probe_config_module, "os", fake_os):
      generated = write_probe_config(
        test, BrowserDriverType.WEB_DRIVER, self.tmp_path / "probe-config.json"
      )
    assert generated is not None
    names = [name for name, _ in _probe_summary(generated)]
    self.assertIn("PerfettoProbe", names)
    self.assertNotIn("DownloadsProbe", names)

  def test_every_trace_config_has_a_preset(self) -> None:
    files = {
      path.name for path in TRACE_CONFIG_DIR.glob(f"*{TRACE_CONFIG_SUFFIX}")
    }
    presets = {
      preset.trace_config.name
      for preset in TracingPreset
      if preset.has_trace_config
    }
    self.assertEqual(presets, files)


class WebTestsConfigProbeSettingsTestCase(unittest.TestCase):
  def setUp(self) -> None:
    tmp_dir = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
    self.addCleanup(tmp_dir.cleanup)
    self.test_path = Path(tmp_dir.name) / "sample"
    self.test_path.mkdir()
    for name in (
      "browser-flags.hjson",
      "probe-config.hjson",
      "metric.textproto",
    ):
      (self.test_path / name).write_text("{}", encoding="utf-8")
    (self.test_path / "shell-probe.hjson").write_text(
      '{ name: "meminfo" }', encoding="utf-8"
    )

  def _load(self, variant: str) -> Cuj:
    (self.test_path / WEB_TESTS_CONFIG_FILE).write_text(
      textwrap.dedent(f"""
            {{
              description: "Sample test."
              workflow: {{
                prerequisites: "None."
                main_actions: "Runs sample."
              }}
              invariants: ["Preserve sample behavior."]
              defaults: {{ browser_flags: "./browser-flags.hjson" }}
              variants: {{
                default: {{
                  description: "Default run."
            {textwrap.indent(textwrap.dedent(variant), "      ")}
                }}
              }}
            }}
            """),
      encoding="utf-8",
    )
    config = WebTestsConfig.parse(self.test_path / WEB_TESTS_CONFIG_FILE)
    tests = config.tests("sample", self.test_path.resolve(), Cuj)
    self.assertEqual(len(tests), 1)
    return tests[0]

  def test_probe_settings(self) -> None:
    test = self._load("""
        tracing_preset: LONG_RUNNING
        metrics: [ "./metric.textproto" ]
        extra_probes: [
          { name: "dump_heap" }
          ./shell-probe.hjson
          screenshot
        ]
        """)
    self.assertEqual(test.tracing_preset, TracingPreset.LONG_RUNNING)
    self.assertEqual(
      test.metrics, ((self.test_path / "metric.textproto").resolve(),)
    )
    self.assertEqual(
      [probe.name for probe in test.extra_probes],
      ["dump_heap", "meminfo", "screenshot"],
    )

  def test_chrome_triggers(self) -> None:
    test = self._load("""
        tracing_preset: RING_BUFFER
        chrome_triggers: [
          { name: "laggy", histogram_name: "A.B", min_value: 5 }
        ]
        """)
    self.assertEqual(
      test.chrome_triggers,
      (
        ChromeTriggerConfig.parse(
          {"name": "laggy", "histogram_name": "A.B", "min_value": 5}
        ),
      ),
    )

  def test_no_tracing_preset(self) -> None:
    test = self._load("")
    self.assertIsNone(test.tracing_preset)
    self.assertIsNone(
      write_probe_config(
        test, BrowserDriverType.WEB_DRIVER, self.test_path / "probe-config.json"
      )
    )

  def test_no_tracing(self) -> None:
    test = self._load("tracing_preset: NO_TRACING")
    self.assertEqual(test.tracing_preset, TracingPreset.NO_TRACING)

  def test_internal_sql_packages_optional(self) -> None:
    test = _cuj(tracing_preset=TracingPreset.DETAILED)
    missing = self.test_path / "missing_sql_packages"
    with mock.patch.object(
      probe_config_module, "INTERNAL_SQL_PACKAGES", missing
    ):
      probes = {
        p["name"]: p
        for p in build_probe_config(test, BrowserDriverType.ANDROID)["probes"]
      }
      self.assertEqual(
        probes["trace_processor"]["module_paths"],
        [str(probe_config_module.SQL_PACKAGES)],
      )

    present = self.test_path / "sql_packages_internal"
    present.mkdir()
    with mock.patch.object(
      probe_config_module, "INTERNAL_SQL_PACKAGES", present
    ):
      probes = {
        p["name"]: p
        for p in build_probe_config(test, BrowserDriverType.ANDROID)["probes"]
      }
      self.assertEqual(
        probes["trace_processor"]["module_paths"],
        [str(probe_config_module.SQL_PACKAGES), str(present)],
      )

  def test_errors(self) -> None:
    cases = {
      "Unknown TracingPreset: 'FAST'": "tracing_preset: FAST",
      "\\['extra_probes'\\] need a tracing_preset": "extra_probes: []",
      "unused properties: 'probe_config'": (
        'probe_config: "./probe-config.hjson"\ntracing_preset: DETAILED'
      ),
      "NO_TRACING can't be combined with \\['metrics', 'extra_probes'\\]": (
        "tracing_preset: NO_TRACING\n"
        'metrics: [ "./metric.textproto" ]\n'
        "extra_probes: []"
      ),
      "metrics: Expected sequence": ("tracing_preset: DETAILED\nmetrics: 5"),
      "Invalid Probe name: 'no_such_probe'": (
        "tracing_preset: DETAILED\n"
        'extra_probes: [ { name: "no_such_probe" } ]'
      ),
      "histogram_name": (
        'tracing_preset: RING_BUFFER\nchrome_triggers: [ { name: "laggy" } ]'
      ),
    }
    for message, variant in cases.items():
      with self.subTest(message=message):
        with self.assertRaisesRegex(argparse.ArgumentTypeError, message):
          self._load(variant)


if __name__ == "__main__":
  unittest.main()
