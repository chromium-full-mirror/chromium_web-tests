# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Builds the native Crossbench probe config for a web-tests test variant.

A migrated test only states what it adds to the common probes, in
web-tests-config.hjson:

  tracing_preset: LONG_RUNNING  // a TracingPreset, see runner/config.py
  metrics: [ "../../common-metrics/heap_total.textproto" ]
  extra_probes: [ { name: "dump_heap" }, "./capture_shrinker_shell.hjson" ]
  chrome_triggers: [ { name: "laggy_key_press", histogram_name: "...", ... } ]

Platform rules apply to the common probes. Extra probes are passed on as they
are, so they must work on every platform the test runs on.

The runner starts from the common probes listed in build_probe_config(), adds
the test's metrics, extra probes and Chrome triggers, applies the platform
rules and writes a probe config JSON with absolute paths, which is passed to
Crossbench.

Benchmarks whose score tracing would change use the NO_TRACING preset, which
only has the screenshot and HTML dump probes.
"""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING, Any, Final

from crossbench.cli.config.driver_type import BrowserDriverType
from crossbench.cli.config.probe import ProbeConfig
from crossbench.probes import all as cb_probes
from google.protobuf import json_format, text_format
from third_party.protoc import trace_config_pb2

from runner.config import Test, TracingPreset
from runner.paths import (
  COMMON_METRICS_DIR,
  INTERNAL_SQL_PACKAGES,
  SQL_PACKAGES,
)

if TYPE_CHECKING:
  from pathlib import Path

  from crossbench.probes.cb_perfetto.chrome_triggers import ChromeTriggerConfig

# The metrics every test gets, in cuj/crossbench/common-metrics/.
COMMON_METRICS: Final[tuple[Path, ...]] = tuple(
  COMMON_METRICS_DIR / f"{name}.textproto"
  for name in (
    "cpu_usage_stat",
    "lmk_kill_list",
    "lmk_kill_count",
    # TODO(b/595374123): Remove once downstream consumers migrate to
    # uma_histogram_samples.
    "uma_histogram_summaries",
    "uma_histogram_samples",
    "battery_start_percent",
    "system_info",
    "browser_info",
    "slow_inputs",
    "d_state_stalls",
    "sys_memory_stats",
    "psi_stats",
  )
)

# The common probes that capture the page, without settings.
CAPTURE_PROBES: Final[tuple[ProbeConfig, ...]] = (
  ProbeConfig(cb_probes.ScreenshotProbe),
  ProbeConfig(cb_probes.DumpHtmlProbe),
  ProbeConfig(cb_probes.DumpUiTreeProbe),
)
# The probes of the NO_TRACING preset.
NO_TRACING_PROBES: Final[tuple[ProbeConfig, ...]] = (
  ProbeConfig(cb_probes.ScreenshotProbe),
  ProbeConfig(cb_probes.DumpHtmlProbe),
)
DOWNLOADS_PROBE: Final[ProbeConfig] = ProbeConfig(cb_probes.DownloadsProbe)
MEMINFO_PROBE: Final[ProbeConfig] = ProbeConfig(cb_probes.MeminfoProbe)

# Chrome only streams startup traces into a file on POSIX
# (crbug.com/40736989), and Crossbench rejects these fields on Windows.
WINDOWS_UNSUPPORTED_TRACE_CONFIG_FIELDS = (
  "write_into_file",
  "file_write_period_ms",
  "max_file_size_bytes",
)


def is_windows_target(driver_type: BrowserDriverType) -> bool:
  # Local desktop runs use the host OS, so Windows is detected from os.name.
  return driver_type.is_local_browser and os.name == "nt"


def build_probe_config(
  test: Test, driver_type: BrowserDriverType
) -> dict[str, Any]:
  """Returns the probe config of a test with a tracing preset."""
  assert test.tracing_preset, test.full_name
  if test.tracing_preset == TracingPreset.NO_TRACING:
    return {"probes": [_to_json(probe) for probe in NO_TRACING_PROBES]}
  module_paths = [str(SQL_PACKAGES)]
  if INTERNAL_SQL_PACKAGES.is_dir():
    module_paths.append(str(INTERNAL_SQL_PACKAGES))
  probes = [
    *CAPTURE_PROBES,
    ProbeConfig(
      cb_probes.TraceProcessorProbe,
      config_dict={
        "module_paths": module_paths,
        "metric_definitions": [
          str(path) for path in COMMON_METRICS + test.metrics
        ],
      },
    ),
    ProbeConfig(
      cb_probes.PerfettoProbe,
      config_dict={
        "textproto": _trace_config(test.tracing_preset, driver_type),
        "start_tracing_sequence": "story_setup",
        "chrome_triggers": [
          _trigger_to_json(trigger) for trigger in test.chrome_triggers
        ],
      },
    ),
  ]
  # The downloads probe only works on Android and ChromeOS.
  if driver_type.is_android or driver_type == BrowserDriverType.CHROMEOS_SSH:
    probes.append(DOWNLOADS_PROBE)
  probes.append(MEMINFO_PROBE)
  return {
    "probes": [_to_json(probe) for probe in [*probes, *test.extra_probes]]
  }


def _to_json(probe: ProbeConfig) -> dict[str, Any] | str:
  if probe.config_str:
    # A shorthand such as "name:preset", which Crossbench parses as is.
    return probe.src_str
  return {"name": probe.name, **(probe.config_dict or {})}


def _trigger_to_json(trigger: ChromeTriggerConfig) -> dict[str, Any]:
  fields = {
    "name": trigger.name,
    "histogram_name": trigger.histogram_name,
    "min_value": trigger.min_value,
    "max_value": trigger.max_value,
    "stop_delay": trigger.stop_delay.total_seconds(),
    "debounce": trigger.debounce.total_seconds(),
    "activation_delay": trigger.activation_delay.total_seconds(),
    "max_triggers": trigger.max_triggers,
  }
  return {key: value for key, value in fields.items() if value is not None}


def _trace_config(
  preset: TracingPreset, driver_type: BrowserDriverType
) -> str | dict[str, Any]:
  path = preset.trace_config
  if not is_windows_target(driver_type):
    return str(path)
  # The checked-in file stays as is: only the config used for this run drops
  # the fields Chrome can't use on Windows.
  trace_config = text_format.Parse(
    path.read_text(encoding="utf-8"), trace_config_pb2.TraceConfig()
  )
  for field in WINDOWS_UNSUPPORTED_TRACE_CONFIG_FIELDS:
    trace_config.ClearField(field)
  return json_format.MessageToDict(trace_config)


def write_probe_config(
  test: Test, driver_type: BrowserDriverType, path: Path
) -> Path | None:
  """Writes the probe config of test to path. Without a tracing preset there
  is none: Crossbench uses the benchmark's own default probes."""
  if not test.tracing_preset:
    return None
  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(
    json.dumps(build_probe_config(test, driver_type), indent=2) + "\n",
    encoding="utf-8",
  )
  return path
