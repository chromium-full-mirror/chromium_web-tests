#!/usr/bin/env vpython3
# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Generates Perfetto trace configs and per-histogram UMA v2 metric specs.

Parses each *.template.pbtxt file in cuj/crossbench/trace-config/ as a
TraceConfig protobuf, expands wildcard histogram patterns using Chromium's
tools/metrics/histograms/print_expanded_histograms.py, writes the resulting
TraceConfig textprotos, and generates per-histogram Perfetto v2 metric specs
in cuj/crossbench/common-metrics/uma_histogram_samples.textproto.
"""

from __future__ import annotations

import argparse
import fnmatch
import logging
import re
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple
from xml.etree import ElementTree

from google.protobuf import text_format

WEB_TESTS_ROOT = Path(__file__).resolve().parent.parent
THIRD_PARTY_CROSSBENCH = WEB_TESTS_ROOT / "third_party" / "crossbench"
PROTOC_GEN_DIR = THIRD_PARTY_CROSSBENCH / "third_party" / "protoc" / "gen"
for _extra_path in (THIRD_PARTY_CROSSBENCH, PROTOC_GEN_DIR):
  if str(_extra_path) not in sys.path:
    sys.path.append(str(_extra_path))

# pylint: disable=wrong-import-position
from protos.perfetto.perfetto_sql import structured_query_pb2
from protos.perfetto.trace_summary import file_pb2, v2_metric_pb2
from third_party.protoc import trace_config_pb2

# pylint: enable=wrong-import-position

TRACE_CONFIG_DIR = WEB_TESTS_ROOT / "cuj" / "crossbench" / "trace-config"
UMA_SAMPLES_TEXTPROTO = (WEB_TESTS_ROOT / "cuj" / "crossbench" /
                         "common-metrics" / "uma_histogram_samples.textproto")
HISTOGRAM_DATA_SOURCE_NAME = "org.chromium.histogram_sample"
TEMPLATE_SUFFIX = ".template.pbtxt"

MetricUnit = v2_metric_pb2.TraceMetricV2Spec.MetricUnit
MetricPolarity = v2_metric_pb2.TraceMetricV2Spec.MetricPolarity
DimensionUniqueness = v2_metric_pb2.TraceMetricV2Spec.DimensionUniqueness
FilterOp = (
    structured_query_pb2.PerfettoSqlStructuredQuery.Filter.Operator)

CHROMIUM_UNIT_TO_PERFETTO: dict[str, MetricUnit] = {
    "%": MetricUnit.PERCENTAGE,
    "MB": MetricUnit.MEGABYTES,
    "KB": MetricUnit.KILOBYTES,
    "bytes": MetricUnit.BYTES,
    "counts": MetricUnit.COUNT,
    "fps": MetricUnit.COUNT_PER_SECOND,
    "frames": MetricUnit.COUNT,
    "janks": MetricUnit.COUNT,
    "microseconds": MetricUnit.TIME_MICROS,
    "ms": MetricUnit.TIME_MILLIS,
    "ns": MetricUnit.TIME_NANOS,
    "overlay candidates": MetricUnit.COUNT,
    "seconds": MetricUnit.TIME_SECONDS,
}

# Longest-prefix polarity overrides for UMA histograms (Chromium's
# histograms.xml rarely populates <improvement direction="..."/>).
HISTOGRAM_POLARITIES: tuple[tuple[str, MetricPolarity], ...] = (
    ("Browser.MainThreadsCongestion", MetricPolarity.LOWER_IS_BETTER),
    ("Browser.Tabs.TotalIncompleteSwitchDuration3",
     MetricPolarity.LOWER_IS_BETTER),
    ("Browser.Tabs.TotalSwitchDuration3", MetricPolarity.LOWER_IS_BETTER),
    ("Compositing.Display.DrawToSwapUs", MetricPolarity.LOWER_IS_BETTER),
    ("Compositing.Display.OverlayProcessorUsingStrategy.NumOverlaysFailed",
     MetricPolarity.LOWER_IS_BETTER),
    ("Compositing.Display.OverlayProcessorUsingStrategy.NumOverlaysPromoted",
     MetricPolarity.HIGHER_IS_BETTER),
    ("Compositing.Display.SwapStartToSwapEnd", MetricPolarity.LOWER_IS_BETTER),
    ("Discarding.DiscardLatency", MetricPolarity.LOWER_IS_BETTER),
    ("Event.ScrollJank.", MetricPolarity.LOWER_IS_BETTER),
    ("EventLatency.", MetricPolarity.LOWER_IS_BETTER),
    ("Graphics.Smoothness.Checkerboarding3.", MetricPolarity.LOWER_IS_BETTER),
    ("Graphics.Smoothness.Checkerboarding4.", MetricPolarity.LOWER_IS_BETTER),
    ("Graphics.Smoothness.Jank3.", MetricPolarity.LOWER_IS_BETTER),
    ("Graphics.Smoothness.PercentDroppedFrames3.",
     MetricPolarity.LOWER_IS_BETTER),
    ("Graphics.Smoothness.PercentDroppedFrames4.",
     MetricPolarity.LOWER_IS_BETTER),
    ("Memory.Browser.PrivateMemoryFootprint", MetricPolarity.LOWER_IS_BETTER),
    ("Memory.Gpu.PrivateMemoryFootprint", MetricPolarity.LOWER_IS_BETTER),
    ("Memory.Renderer.PrivateMemoryFootprint", MetricPolarity.LOWER_IS_BETTER),
    ("Memory.Total.PrivateMemoryFootprint", MetricPolarity.LOWER_IS_BETTER),
    ("PageLoad.Experimental.NavigationTiming.", MetricPolarity.LOWER_IS_BETTER),
    ("PageLoad.InteractiveTiming.FirstInputDelay4",
     MetricPolarity.LOWER_IS_BETTER),
    ("PageLoad.InteractiveTiming.InputDelay3", MetricPolarity.LOWER_IS_BETTER),
    ("PageLoad.InteractiveTiming.ProcessingTime",
     MetricPolarity.LOWER_IS_BETTER),
    ("PageLoad.InteractiveTiming.TimeToNextPaint",
     MetricPolarity.LOWER_IS_BETTER),
    ("PageLoad.InteractiveTiming.UserInteractionLatency.",
     MetricPolarity.LOWER_IS_BETTER),
    ("PageLoad.InteractiveTiming.WorstUserInteractionLatency.",
     MetricPolarity.LOWER_IS_BETTER),
    ("PageLoad.PaintTiming.", MetricPolarity.LOWER_IS_BETTER),
    ("Startup.", MetricPolarity.LOWER_IS_BETTER),
    ("Viz.FrameSink.GpuBusyDuration", MetricPolarity.LOWER_IS_BETTER),
    ("WebRTC.Video.DecodedFramesPerSecond", MetricPolarity.HIGHER_IS_BETTER),
    ("WebRTC.Video.DroppedFrames.", MetricPolarity.LOWER_IS_BETTER),
    ("WebRTC.Video.HarmonicFrameRate", MetricPolarity.HIGHER_IS_BETTER),
    ("WebRTC.Video.RenderFramesPerSecond", MetricPolarity.HIGHER_IS_BETTER),
)

# Non-enum per-frame small-integer histograms emitted as lossless value counts
# (Chromium enum histograms are auto-classified via their XML `enum` attribute).
VALUE_COUNT_PREFIXES: tuple[str, ...] = (
    "Compositing.Display.OverlayProcessorUsingStrategy.NumOverlays",
    "Event.ScrollJank.MissedVsyncs.PerFrame",
)

# High-frequency continuous timing and allocator histograms excluded from raw
# sample emission (kept in legacy uma_histogram_summaries).
SUMMARY_ONLY_PREFIXES: tuple[str, ...] = (
    "Compositing.Display.DrawToSwapUs",
    "Compositing.Display.SwapStartToSwapEnd",
    "Memory.PartitionAlloc.",
)


class HistogramMeta(NamedTuple):
  units: str
  is_enum: bool
  improvement: str = ""


def resolve_print_expanded_histograms_script(chromium_src: Path) -> Path:
  rel_script = Path("tools/metrics/histograms/print_expanded_histograms.py")
  for candidate_root in (chromium_src, chromium_src / "src"):
    candidate = candidate_root / rel_script
    if candidate.is_file():
      return candidate
  raise FileNotFoundError(f"Could not find {rel_script} under {chromium_src}. "
                          "Please pass a valid --chromium-src path.")


def fetch_chromium_histograms(
    script_path: Path,
    pattern: str,
) -> dict[str, HistogramMeta]:
  """Fetches expanded histogram names, units, and enum flags in one XML pass."""
  result = subprocess.run(
      [sys.executable, str(script_path), f"--pattern={pattern}"],
      check=True,
      capture_output=True,
      text=True,
  )
  root = ElementTree.fromstring(result.stdout)  # noqa: S314
  histograms: dict[str, HistogramMeta] = {}
  for elem in root.findall(".//histogram"):
    if name := elem.attrib.get("name"):
      imp_elem = elem.find("improvement")
      histograms[name] = HistogramMeta(
          units=elem.attrib.get("units", ""),
          is_enum=bool(elem.attrib.get("enum")),
          improvement=(imp_elem.attrib.get("direction", "")
                       if imp_elem is not None else ""),
      )
  return histograms


def lookup_polarity(
    hist_name: str,
    meta: HistogramMeta | None = None,
) -> MetricPolarity | None:
  if meta:
    if meta.improvement == "LOWER_IS_BETTER":
      return MetricPolarity.LOWER_IS_BETTER
    if meta.improvement == "HIGHER_IS_BETTER":
      return MetricPolarity.HIGHER_IS_BETTER
  matches = [
      (len(prefix), pol) for prefix, pol in HISTOGRAM_POLARITIES
      if hist_name.startswith(prefix)
  ]
  if not matches:
    return None
  matches.sort(key=lambda item: item[0], reverse=True)
  return matches[0][1]


def is_wildcard(pattern: str) -> bool:
  return "*" in pattern or "?" in pattern


def expand_patterns(
    patterns: list[str],
    chromium_histograms: dict[str, HistogramMeta],
) -> list[str]:
  expanded: list[str] = []
  seen: set[str] = set()
  missing: list[str] = []

  for pattern in patterns:
    if is_wildcard(pattern):
      regex = re.compile(fnmatch.translate(pattern))
      matches = [name for name in chromium_histograms if regex.match(name)]
      if not matches:
        missing.append(pattern)
        continue
      for match in matches:
        if match not in seen:
          seen.add(match)
          expanded.append(match)
    elif pattern not in chromium_histograms:
      missing.append(pattern)
    elif pattern not in seen:
      seen.add(pattern)
      expanded.append(pattern)

  if missing:
    raise ValueError(
        "Histograms not found in Chromium checkout: "
        f"{', '.join(missing)}. Update your --chromium-src checkout "
        "or remove expired histograms from the trace-config template.")
  return expanded


def parse_template_config(template_path: Path) -> trace_config_pb2.TraceConfig:
  trace_config = trace_config_pb2.TraceConfig()
  text_format.Parse(template_path.read_text(encoding="utf-8"), trace_config)
  return trace_config


def extract_histogram_patterns(
    trace_config: trace_config_pb2.TraceConfig) -> list[str]:
  return [
      sample.histogram_name
      for ds in trace_config.data_sources
      if ds.config.name == HISTOGRAM_DATA_SOURCE_NAME
      for sample in ds.config.chromium_histogram_samples.histograms
      if sample.histogram_name
  ]


def generate_trace_config(
    template_path: Path,
    output_path: Path,
    trace_config: trace_config_pb2.TraceConfig,
    chromium_histograms: dict[str, HistogramMeta],
) -> list[str]:
  expanded_all: list[str] = []
  for data_source in trace_config.data_sources:
    if data_source.config.name != HISTOGRAM_DATA_SOURCE_NAME:
      continue
    samples_config = data_source.config.chromium_histogram_samples
    patterns = [
        s.histogram_name for s in samples_config.histograms if s.histogram_name
    ]
    expanded = expand_patterns(patterns, chromium_histograms)
    samples_config.ClearField("histograms")
    for name in expanded:
      samples_config.histograms.add(histogram_name=name)
    expanded_all.extend(expanded)

  header = "\n".join([
      "# DO NOT EDIT THIS FILE MANUALLY.",
      f"# This file is generated from {template_path.name}.",
      "# To update, edit the template file and run:",
      "#   vpython3 tools/update_trace_config_histograms.py "
      "--chromium-src <path>",
      "",
  ])
  output_path.write_text(
      header + text_format.MessageToString(trace_config), encoding="utf-8")
  logging.info("Generated %s from %s (%d histograms)", output_path,
               template_path.name, len(expanded_all))
  return expanded_all


def build_uma_samples_summary_spec(
    histogram_names: list[str],
    chromium_histograms: dict[str, HistogramMeta],
) -> file_pb2.TraceSummarySpec:
  """Builds per-histogram Perfetto v2 metric specs (`uma.<HistogramName>`)."""
  spec = file_pb2.TraceSummarySpec()

  raw_q = spec.query.add()
  raw_q.id = "uma_histogram_raw_samples_query"
  raw_q.table.table_name = "uma_histogram_raw_samples"
  raw_q.table.module_name = "sql_packages.queries.uma_histogram_samples"
  raw_q.table.column_names.extend(["hist_name", "value"])

  vc_q = spec.query.add()
  vc_q.id = "uma_histogram_value_counts_query"
  vc_q.table.table_name = "uma_histogram_value_counts"
  vc_q.table.module_name = "sql_packages.queries.uma_histogram_samples"
  vc_q.table.column_names.extend(["hist_name", "value_label", "count"])

  missing = [h for h in sorted(set(histogram_names))
             if h not in chromium_histograms]
  if missing:
    raise ValueError(
        "Histograms missing from Chromium XML metadata: "
        f"{', '.join(missing)}. Update your --chromium-src checkout.")

  for hist_name in sorted(set(histogram_names)):
    if hist_name.startswith(SUMMARY_ONLY_PREFIXES):
      continue

    meta = chromium_histograms[hist_name]
    m = spec.metric_spec.add()
    m.id = f"uma.{hist_name}"
    if meta.is_enum or hist_name.startswith(VALUE_COUNT_PREFIXES):
      m.dimensions.append("value_label")
      m.value = "count"
      m.dimension_uniqueness = DimensionUniqueness.UNIQUE
      m.unit = MetricUnit.COUNT
      m.query.inner_query_id = vc_q.id
    else:
      m.value = "value"
      m.dimension_uniqueness = DimensionUniqueness.NOT_UNIQUE
      if meta.units in CHROMIUM_UNIT_TO_PERFETTO:
        m.unit = CHROMIUM_UNIT_TO_PERFETTO[meta.units]
      elif meta.units:
        m.custom_unit = meta.units
      polarity = lookup_polarity(hist_name, meta)
      if polarity is not None:
        m.polarity = polarity
      m.query.inner_query_id = raw_q.id

    flt = m.query.filters.add()
    flt.column_name = "hist_name"
    flt.op = FilterOp.EQUAL
    flt.string_rhs.append(hist_name)

  return spec


def generate_uma_samples_textproto(
    histogram_names: list[str],
    chromium_histograms: dict[str, HistogramMeta],
    output_path: Path = UMA_SAMPLES_TEXTPROTO,
) -> int:
  spec = build_uma_samples_summary_spec(histogram_names, chromium_histograms)
  header = (
      "# Copyright 2026 The Chromium Authors\n"
      "# Use of this source code is governed by a BSD-style license that "
      "can be\n"
      "# found in the LICENSE file.\n"
      "#\n"
      "# DO NOT EDIT THIS FILE MANUALLY.\n"
      "# Generated from cuj/crossbench/trace-config/*.pbtxt.\n"
      "# To update, run:\n"
      "#   vpython3 tools/update_trace_config_histograms.py "
      "--chromium-src <path>\n"
  )
  output_path.write_text(
      header + text_format.MessageToString(spec), encoding="utf-8")
  logging.info("Generated %s (%d metric specs)", output_path,
               len(spec.metric_spec))
  return len(spec.metric_spec)


def main(argv: list[str] | None = None) -> int:
  parser = argparse.ArgumentParser(
      description=(
          "Generate Perfetto trace configs and per-histogram UMA v2 metric "
          "specs via Chromium's print_expanded_histograms.py."))
  parser.add_argument(
      "--chromium-src",
      type=Path,
      required=True,
      help="Path to local Chromium src checkout.",
  )
  args = parser.parse_args(argv)

  logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

  script_path = resolve_print_expanded_histograms_script(
      args.chromium_src.expanduser().resolve())

  template_paths = sorted(TRACE_CONFIG_DIR.glob(f"*{TEMPLATE_SUFFIX}"))
  if not template_paths:
    raise FileNotFoundError(
        f"No *{TEMPLATE_SUFFIX} files found in {TRACE_CONFIG_DIR}")

  parsed_templates: list[tuple[Path, Path, trace_config_pb2.TraceConfig]] = []
  pattern_regexes: set[str] = set()
  for template_path in template_paths:
    output_path = template_path.with_name(
        template_path.name[:-len(TEMPLATE_SUFFIX)] + ".pbtxt")
    trace_config = parse_template_config(template_path)
    for pattern in extract_histogram_patterns(trace_config):
      pattern_regexes.add(
          fnmatch.translate(pattern) if is_wildcard(pattern) else
          f"^{re.escape(pattern)}$")
    parsed_templates.append((template_path, output_path, trace_config))

  combined_pattern = "|".join(f"(?:{r})" for r in sorted(pattern_regexes))
  logging.info("Running %s ...", script_path)
  chromium_histograms = fetch_chromium_histograms(script_path, combined_pattern)

  all_histograms: set[str] = set()
  for template_path, output_path, trace_config in parsed_templates:
    all_histograms.update(
        generate_trace_config(template_path, output_path, trace_config,
                              chromium_histograms))

  generate_uma_samples_textproto(sorted(all_histograms), chromium_histograms)
  return 0


if __name__ == "__main__":
  sys.exit(main())
