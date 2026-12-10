# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from __future__ import annotations

import sys
from pathlib import Path

import pytest

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
  sys.path.insert(0, str(TOOLS_DIR))

# pylint: disable=wrong-import-position
import update_trace_config_histograms as gen

# pylint: enable=wrong-import-position


def test_lookup_polarity_prefers_xml_improvement_then_prefix_table() -> None:
  assert gen.lookup_polarity(
      "EventLatency.KeyPressed.TotalLatency"
  ) == gen.MetricPolarity.LOWER_IS_BETTER
  assert gen.lookup_polarity(
      "Browser.MainThreadsCongestion"
  ) == gen.MetricPolarity.LOWER_IS_BETTER
  assert gen.lookup_polarity(
      "WebRTC.Video.RenderFramesPerSecond"
  ) == gen.MetricPolarity.HIGHER_IS_BETTER
  assert gen.lookup_polarity("Unknown.Metric") is None
  assert gen.lookup_polarity(
      "Unknown.Metric",
      gen.HistogramMeta(units="ms", is_enum=False,
                        improvement="LOWER_IS_BETTER"),
  ) == gen.MetricPolarity.LOWER_IS_BETTER


def test_build_uma_samples_summary_spec_auto_classifies_enums_and_units(
) -> None:
  chromium_histograms = {
      "EventLatency.KeyPressed.TotalLatency":
          gen.HistogramMeta(units="microseconds", is_enum=False),
      "WebRTC.Video.RenderFramesPerSecond":
          gen.HistogramMeta(units="fps", is_enum=False),
      "Memory.Total.PrivateMemoryFootprint":
          gen.HistogramMeta(units="MB", is_enum=False),
      "Viz.DisplayCompositor.OverlayStrategy":
          gen.HistogramMeta(units="", is_enum=True),
      "Event.ScrollJank.MissedVsyncs.PerFrame":
          gen.HistogramMeta(units="counts", is_enum=False),
      "Compositing.Display.DrawToSwapUs":
          gen.HistogramMeta(units="microseconds", is_enum=False),
  }
  spec = gen.build_uma_samples_summary_spec(
      list(chromium_histograms),
      chromium_histograms,
  )

  by_id = {m.id: m for m in spec.metric_spec}
  assert "uma.Compositing.Display.DrawToSwapUs" not in by_id

  kp = by_id["uma.EventLatency.KeyPressed.TotalLatency"]
  assert not list(kp.dimensions)
  assert kp.value == "value"
  assert kp.dimension_uniqueness == gen.DimensionUniqueness.NOT_UNIQUE
  assert kp.unit == gen.MetricUnit.TIME_MICROS
  assert kp.polarity == gen.MetricPolarity.LOWER_IS_BETTER

  fps = by_id["uma.WebRTC.Video.RenderFramesPerSecond"]
  assert fps.unit == gen.MetricUnit.COUNT_PER_SECOND
  assert fps.polarity == gen.MetricPolarity.HIGHER_IS_BETTER

  mem = by_id["uma.Memory.Total.PrivateMemoryFootprint"]
  assert mem.unit == gen.MetricUnit.MEGABYTES
  assert mem.polarity == gen.MetricPolarity.LOWER_IS_BETTER

  # Enum histogram is auto-classified as value_counts from XML `enum`.
  ov = by_id["uma.Viz.DisplayCompositor.OverlayStrategy"]
  assert list(ov.dimensions) == ["value_label"]
  assert ov.value == "count"
  assert ov.dimension_uniqueness == gen.DimensionUniqueness.UNIQUE
  assert ov.unit == gen.MetricUnit.COUNT

  # Non-enum per-frame small-int counter is classified via VALUE_COUNT_PREFIXES.
  mv = by_id["uma.Event.ScrollJank.MissedVsyncs.PerFrame"]
  assert list(mv.dimensions) == ["value_label"]
  assert mv.dimension_uniqueness == gen.DimensionUniqueness.UNIQUE
  assert mv.unit == gen.MetricUnit.COUNT


def test_missing_histograms_fail_with_update_prompt() -> None:
  with pytest.raises(ValueError, match="Update your --chromium-src checkout"):
    gen.expand_patterns(["Missing.Histogram"], {})

  with pytest.raises(ValueError, match="Update your --chromium-src checkout"):
    gen.build_uma_samples_summary_spec(["Missing.Histogram"], {})
