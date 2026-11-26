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

from crossbench import hjson as cb_hjson
from crossbench.cli.config.probe import ProbeConfig
from crossbench.cli.config.probe_list import ProbeListConfig
from crossbench.probes.cb_perfetto.chrome_triggers import ChromeTriggerConfig
from runner import probe_config as probe_config_module
from runner.config import (
    TRACE_CONFIG_SUFFIX,
    Cuj,
    TargetPlatform,
    TracingPreset,
)
from runner.paths import COMMON_METRICS_DIR, CUJS, TRACE_CONFIG_DIR
from runner.probe_config import build_probe_config, write_probe_config
from runner.web_tests_config import WEB_TESTS_CONFIG_FILE, WebTestsConfig

# The common probes as a Crossbench template, which the probe-config.hjson
# files that aren't migrated yet fill in. It must list the same probes as
# probe_config.build_probe_config().
BASE_PROBE_CONFIG = CUJS.parent / "base-probe-config.hjson"
# The shared probe-config.hjson, a template of base-probe-config.hjson without
# Chrome triggers, which most CUJ probe configs fill in.
SHARED_PROBE_CONFIG = CUJS.parent / "probe-config.hjson"


def _cuj(**probe_fields: Any) -> Cuj:
  return Cuj(
      name="sample",
      variant="",
      path=Path("."),
      probe_config=None,
      browser_flags=Path("browser-flags.hjson"),
      extensions=None,
      crossbench_args="",
      **probe_fields)


def legacy_probe_settings(probe_config_file: Path) -> Cuj:
  """Returns a test with the probe settings of a CUJ probe-config.hjson, which
  fills in the shared probe-config.hjson or base-probe-config.hjson
  template."""
  with probe_config_file.open(encoding="utf-8") as f:
    config = cb_hjson.load_unique_keys(f)
  if isinstance(config, str):
    # A probe config that only points to another probe config file.
    return legacy_probe_settings(probe_config_file.parent / config)
  base_dir = probe_config_file.parent
  template = (base_dir / config["template"]).resolve()
  if template not in (BASE_PROBE_CONFIG.resolve(),
                      SHARED_PROBE_CONFIG.resolve()):
    raise ValueError(f"{probe_config_file}: unexpected template {template}")
  args = config["args"]
  trace_config = Path(args["TRACE_CONFIG"]).name
  if not trace_config.endswith(TRACE_CONFIG_SUFFIX):
    raise ValueError(f"{probe_config_file}: unexpected trace config")
  return _cuj(
      tracing_preset=TracingPreset.parse(
          trace_config[:-len(TRACE_CONFIG_SUFFIX)].replace("-", "_")),
      metrics=tuple((base_dir / metric).resolve()
                    for metric in args["METRIC_DEFINITIONS"]),
      extra_probes=tuple(
          ProbeConfig.parse(
              str((base_dir /
                   probe).resolve()) if isinstance(probe, str) else dict(probe))
          for probe in args["ADDITIONAL_PROBES"]),
      chrome_triggers=tuple(
          ChromeTriggerConfig.parse(dict(trigger))
          for trigger in args.get("CHROME_TRIGGERS", ())))


def _probe_summary(config_file: Path) -> list[tuple[str, dict[str, str]]]:
  """Describes the probes Crossbench creates from a probe config file."""
  return [(type(probe).__name__, {
      key: _stable_repr(value) for key, value in sorted(vars(probe).items())
  }) for probe in ProbeListConfig.parse(config_file).probes]


def _stable_repr(value: object) -> str:
  # Default object reprs include the memory address, which differs per object.
  return re.sub(r" at 0x[0-9a-fA-F]+", "", repr(value))


class ProbeConfigTestCase(unittest.TestCase):

  def setUp(self) -> None:
    tmp_dir = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
    self.addCleanup(tmp_dir.cleanup)
    self.tmp_path = Path(tmp_dir.name)

  def test_matches_legacy_cuj_probe_configs(self) -> None:
    # On a platform without platform rules, the generated config must create
    # the same probes as the legacy templated config.
    legacy_files = sorted(CUJS.glob("*/*probe-config.hjson"))
    self.assertGreater(len(legacy_files), 0)
    for legacy_file in legacy_files:
      name = f"{legacy_file.parent.name}/{legacy_file.name}"
      with self.subTest(probe_config=name):
        test = legacy_probe_settings(legacy_file)
        generated = write_probe_config(test, TargetPlatform.ANDROID,
                                       self.tmp_path / "probe-config.json")
        self.assertEqual(_probe_summary(generated), _probe_summary(legacy_file))

  def test_matches_base_probe_config_template(self) -> None:
    # The probe-config.hjson files that aren't migrated yet get the common
    # probes from base-probe-config.hjson: it must create the same probes.
    metric = COMMON_METRICS_DIR / "scroll_distance.textproto"
    trigger = {
        "name": "laggy_key_press",
        "histogram_name": "EventLatency.KeyPressed.TotalLatency",
        "min_value": 300000,
    }
    template = self.tmp_path / "template.hjson"
    template.write_text(
        json.dumps({
            "template": str(BASE_PROBE_CONFIG),
            "args": {
                "METRIC_DEFINITIONS": [str(metric)],
                "TRACE_CONFIG": str(TracingPreset.RING_BUFFER.trace_config),
                "CHROME_TRIGGERS": [trigger],
                "ADDITIONAL_PROBES": [{
                    "name": "dump_heap"
                }],
            },
        }),
        encoding="utf-8")
    test = _cuj(
        tracing_preset=TracingPreset.RING_BUFFER,
        metrics=(metric,),
        extra_probes=(ProbeConfig.parse("dump_heap"),),
        chrome_triggers=(ChromeTriggerConfig.parse(trigger),))
    generated = write_probe_config(test, TargetPlatform.ANDROID,
                                   self.tmp_path / "generated.json")
    self.assertEqual(_probe_summary(generated), _probe_summary(template))

  def _probes(self,
              platform: TargetPlatform,
              host_os_name: str = "posix") -> dict[str, dict[str, Any]]:
    test = _cuj(
        tracing_preset=TracingPreset.DETAILED,
        extra_probes=(ProbeConfig.parse("dump_heap"),))
    fake_os = types.SimpleNamespace(name=host_os_name)
    with mock.patch.object(probe_config_module, "os", fake_os):
      config = build_probe_config(test, platform)
    json.dumps(config)
    return {probe["name"]: probe for probe in config["probes"]}

  def test_chrome_triggers(self) -> None:
    trigger = ChromeTriggerConfig.parse({
        "name": "laggy",
        "histogram_name": "A.B",
        "min_value": 5,
        "stop_delay": "1500ms",
    })
    test = _cuj(
        tracing_preset=TracingPreset.RING_BUFFER, chrome_triggers=(trigger,))
    perfetto = {
        probe["name"]: probe
        for probe in build_probe_config(test, TargetPlatform.ANDROID)["probes"]
    }["perfetto"]
    self.assertEqual(perfetto["chrome_triggers"], [{
        "name": "laggy",
        "histogram_name": "A.B",
        "min_value": 5,
        "stop_delay": 1.5,
        "max_triggers": 5,
    }])
    # Crossbench reads the written trigger back unchanged.
    self.assertEqual(
        ChromeTriggerConfig.parse(perfetto["chrome_triggers"][0]), trigger)
    self.assertEqual(
        self._probes(TargetPlatform.ANDROID)["perfetto"]["chrome_triggers"], [])

  def test_desktop_drops_downloads_probe(self) -> None:
    self.assertIn("downloads", self._probes(TargetPlatform.ANDROID))
    probes = self._probes(TargetPlatform.LOCAL)
    self.assertNotIn("downloads", probes)
    self.assertIn("dump_heap", probes)

  def test_trace_config_path_on_posix(self) -> None:
    perfetto = self._probes(TargetPlatform.LOCAL)["perfetto"]
    self.assertEqual(perfetto["textproto"],
                     str(TracingPreset.DETAILED.trace_config))

  def test_windows_trace_config_drops_write_into_file(self) -> None:
    original = TracingPreset.DETAILED.trace_config.read_text(encoding="utf-8")
    self.assertIn("write_into_file", original)
    perfetto = self._probes(TargetPlatform.LOCAL, host_os_name="nt")["perfetto"]
    trace_config = perfetto["textproto"]
    self.assertIsInstance(trace_config, dict)
    for field in ("writeIntoFile", "fileWritePeriodMs", "maxFileSizeBytes"):
      self.assertNotIn(field, trace_config)
    self.assertIn("buffers", trace_config)
    # The checked-in trace config is not modified.
    self.assertEqual(
        TracingPreset.DETAILED.trace_config.read_text(encoding="utf-8"),
        original)

  def test_windows_config_is_valid_for_crossbench(self) -> None:
    test = _cuj(tracing_preset=TracingPreset.LONG_RUNNING)
    fake_os = types.SimpleNamespace(name="nt")
    with mock.patch.object(probe_config_module, "os", fake_os):
      generated = write_probe_config(test, TargetPlatform.LOCAL,
                                     self.tmp_path / "probe-config.json")
    names = [name for name, _ in _probe_summary(generated)]
    self.assertIn("PerfettoProbe", names)
    self.assertNotIn("DownloadsProbe", names)

  def test_every_trace_config_has_a_preset(self) -> None:
    files = {
        path.name for path in TRACE_CONFIG_DIR.glob(f"*{TRACE_CONFIG_SUFFIX}")
    }
    presets = {preset.trace_config.name for preset in TracingPreset}
    self.assertEqual(presets, files)


class WebTestsConfigProbeSettingsTestCase(unittest.TestCase):

  def setUp(self) -> None:
    tmp_dir = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
    self.addCleanup(tmp_dir.cleanup)
    self.test_path = Path(tmp_dir.name) / "sample"
    self.test_path.mkdir()
    for name in ("browser-flags.hjson", "probe-config.hjson",
                 "metric.textproto"):
      (self.test_path / name).write_text("{}", encoding="utf-8")
    (self.test_path / "shell-probe.hjson").write_text(
        '{ name: "meminfo" }', encoding="utf-8")

  def _load(self, variant: str) -> Cuj:
    (self.test_path / WEB_TESTS_CONFIG_FILE).write_text(
        textwrap.dedent(f"""
            {{
              defaults: {{ browser_flags: "./browser-flags.hjson" }}
              variants: {{
                default: {{
            {textwrap.indent(textwrap.dedent(variant), "      ")}
                }}
              }}
            }}
            """),
        encoding="utf-8")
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
    self.assertIsNone(test.probe_config)
    self.assertEqual(test.tracing_preset, TracingPreset.LONG_RUNNING)
    self.assertEqual(test.metrics,
                     ((self.test_path / "metric.textproto").resolve(),))
    self.assertEqual([probe.name for probe in test.extra_probes],
                     ["dump_heap", "meminfo", "screenshot"])

  def test_chrome_triggers(self) -> None:
    test = self._load("""
        tracing_preset: RING_BUFFER
        chrome_triggers: [
          { name: "laggy", histogram_name: "A.B", min_value: 5 }
        ]
        """)
    self.assertEqual(test.chrome_triggers, (ChromeTriggerConfig.parse({
        "name": "laggy",
        "histogram_name": "A.B",
        "min_value": 5
    }),))

  def test_no_tracing_preset(self) -> None:
    test = self._load('probe_config: "./probe-config.hjson"')
    self.assertIsNone(test.tracing_preset)
    self.assertEqual(test.probe_config,
                     (self.test_path / "probe-config.hjson").resolve())

  def test_errors(self) -> None:
    cases = {
        "Unknown TracingPreset: 'FAST'":
            "tracing_preset: FAST",
        "\\['extra_probes'\\] need a tracing_preset":
            "extra_probes: []",
        "probe_config can't be combined with \\['tracing_preset'\\]":
            ('probe_config: "./probe-config.hjson"\n'
             "tracing_preset: DETAILED"),
        "metrics: Expected sequence": ("tracing_preset: DETAILED\n"
                                       "metrics: 5"),
        "Invalid Probe name: 'no_such_probe'":
            ("tracing_preset: DETAILED\n"
             'extra_probes: [ { name: "no_such_probe" } ]'),
        "histogram_name": ("tracing_preset: RING_BUFFER\n"
                           'chrome_triggers: [ { name: "laggy" } ]'),
    }
    for message, variant in cases.items():
      with self.subTest(message=message):
        with self.assertRaisesRegex(argparse.ArgumentTypeError, message):
          self._load(variant)


if __name__ == "__main__":
  unittest.main()
