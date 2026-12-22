# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""
Gathers crossbench execution results and compiles them into a unified flat
metrics JSON file.

JSON Schema:
The output `metrics.json` uses a tabular (flat list) format for metrics
to maximize compatibility with data analysis pipelines (like Pandas,
BigQuery, etc.) and visualization tools, paired with top-level `"metadata"`.
Unavailable string metadata fields default to `""` (`browser_flags` defaults
to `[]` and `system_ram_bytes` defaults to `null`).

{
  "metadata": {
    "run_id": "2026-07-16_161929",
    "generated_at_utc": "2026-07-16T16:19:29Z",
    # Browser metadata (from stories/cb.results.json)
    "cr_version": "158.0.8127.36",
    "cr_channel": "beta",
    "browser_app_name": "com.chrome.beta",
    "browser_flags": ["--enable-field-trial-config"],
    # OS and DUT hardware metadata (from cb.system.details.json)
    "cr_os_name": "Android",      # 'Android', 'CrOS', 'Linux', 'Darwin', etc.
    "cr_os_version": "17",
    "android_build_fingerprint": "Generic/device_a/...",  # Android only
    "android_build_id": "AB1A.260101.001",                # Android only
    "dut_board": "device_a",      # Android or CrOS board/device
    "dut_model": "Generic Device",  # Android ro.product.model
    "hwid": "HWID-GENERIC-001",   # Android ro.boot.product.hardware.id
    "dut_sku": "SKU-GENERIC-99",  # Android hardware SKU
    "system_machine": "x64",
    "system_ram_bytes": 34359738368,
    # Runner invocation config (from RunConfig)
    "platform": "adb",            # 'adb', 'cros', 'local', or 'mac'
    "requested_browser": "chrome-latest-beta",  # Raw --browser flag value
    "tag": "press-repro",         # Optional --tag value
    # Source revisions and base64-encoded unified git diffs
    "web_tests_sha": "1111111...",    # Merge-base SHA with origin/main
    "web_tests_diff": "ZGlmZi...",    # Base64 diff from web_tests_sha
    "crossbench_sha": "6c1ab20...",   # Canonical upstream crossbench SHA
    "crossbench_diff": "ZGlmZi..."    # Base64 crossbench patch diff
  },
  "metrics": [
    {
      "test_name": "speedometer_3.1",
      # Corresponds to web-tests variant (e.g. from --variant flag)
      "variant": "default",
      "browser": "chrome_v150",
      "metric": "Score",             # The specific metric name
      "values": [36.7, 37.1],        # Array of float values
      "units": "score",
      "improvement_direction": "up",  # 'up', 'down', or ''
      # Only present (and true) for Perfetto v2 metrics that declare
      # `dimension_uniqueness: NOT_UNIQUE`: "values" holds the raw samples of a
      # single iteration rather than one value per iteration.
      "is_sample_series": true
    },
    ...
  ]
}
"""

from __future__ import annotations

import base64
import csv
import datetime as dt
import json
import math
import subprocess
from typing import TYPE_CHECKING, Any

from crossbench.cli.config.driver_type import BrowserDriverType
from protos.perfetto.trace_summary import file_pb2, v2_metric_pb2

from runner.paths import THIRD_PARTY_CROSSBENCH, WEB_TESTS_ROOT
from runner.test_discovery import enumerate_all_tests

if TYPE_CHECKING:
  from pathlib import Path

  from runner.config import RunConfig

_ANDROID_PKG_CHANNELS: dict[str, str] = {
  "com.android.chrome": "stable",
  "com.chrome.beta": "beta",
  "com.chrome.dev": "dev",
  "com.chrome.canary": "canary",
}


def _extract_browser_metadata(pass_dir: Path, metadata: dict[str, Any]) -> bool:
  results_file = next(pass_dir.glob("*/stories/cb.results.json"), None)
  if results_file is None:
    return False
  browser = json.loads(results_file.read_text(encoding="utf-8")).get("browser")
  if not browser:
    return False
  path = browser["path"]
  metadata["cr_version"] = browser["version"]
  metadata["cr_channel"] = _ANDROID_PKG_CHANNELS.get(path, browser["channel"])
  metadata["browser_app_name"] = (
    path if path in _ANDROID_PKG_CHANNELS else browser["app_name"]
  )
  metadata["browser_flags"] = browser["flags"]
  return True


def _extract_system_metadata(pass_dir: Path, metadata: dict[str, Any]) -> bool:
  details_file = next(pass_dir.rglob("cb.system.details.json"), None)
  if details_file is None:
    return False
  details = json.loads(details_file.read_text(encoding="utf-8"))
  metadata["system_machine"] = details["machine"]
  if sys_mem := details.get("system_memory_bytes"):
    metadata["system_ram_bytes"] = sys_mem
  if "crossbench" in details:
    metadata["crossbench_sha"] = details["crossbench"].get(
      "canonical_parent_hash", ""
    )

  if "Android" in details:
    android = details["Android"]
    metadata["cr_os_name"] = "Android"
    metadata["cr_os_version"] = android.get("ro.build.version.release", "")
    metadata["android_build_fingerprint"] = android.get(
      "ro.build.fingerprint", ""
    )
    metadata["android_build_id"] = android.get("ro.build.id", "")
    metadata["dut_board"] = android.get("ro.product.board") or android.get(
      "ro.product.device", ""
    )
    metadata["dut_model"] = android.get("ro.product.model", "")
    metadata["hwid"] = android.get("ro.boot.product.hardware.id", "")
    metadata["dut_sku"] = android.get("ro.boot.hardware.sku") or android.get(
      "ro.boot.product.hardware.sku", ""
    )
  elif "ChromeOS" in details:
    cros = details["ChromeOS"]
    metadata["cr_os_name"] = "CrOS"
    metadata["cr_os_version"] = cros.get("CHROMEOS_RELEASE_VERSION", "")
    metadata["dut_board"] = cros.get("CHROMEOS_RELEASE_BOARD", "")
  else:
    os_info = details["os"]
    metadata["cr_os_name"] = os_info["system"]
    metadata["cr_os_version"] = os_info["release"]

  return True


def _git_bytes(repo_dir: Path, *args: str) -> bytes | None:
  try:
    return subprocess.run(
      ["git", "-C", str(repo_dir), *args],
      capture_output=True,
      check=True,
      timeout=5,
    ).stdout
  except OSError, subprocess.SubprocessError:
    return None


def _repo_sha_and_diff(repo_dir: Path) -> tuple[str, str] | None:
  base_out = _git_bytes(repo_dir, "merge-base", "HEAD", "origin/main")
  if not base_out:
    return None
  sha = base_out.decode("utf-8").strip()
  diff = _git_bytes(repo_dir, "diff", "--ignore-submodules", sha)
  if diff is None:
    return None
  return sha, base64.b64encode(diff).decode("ascii")


def _extract_git_metadata(metadata: dict[str, Any], has_cb_patch: bool) -> None:
  if wt := _repo_sha_and_diff(WEB_TESTS_ROOT):
    metadata["web_tests_sha"], metadata["web_tests_diff"] = wt
  if not metadata["crossbench_sha"] or not has_cb_patch:
    if cb := _repo_sha_and_diff(THIRD_PARTY_CROSSBENCH):
      metadata["crossbench_sha"] = metadata["crossbench_sha"] or cb[0]
      if not has_cb_patch:
        metadata["crossbench_diff"] = cb[1]


def _format_dimension_value(
  dimension: v2_metric_pb2.TraceMetricV2Bundle.Row.Dimension,
) -> str:
  dimension_field = dimension.WhichOneof("value_oneof")
  if dimension_field == "string_value":
    return str(dimension.string_value)
  if dimension_field == "int64_value":
    return str(dimension.int64_value)
  if dimension_field == "double_value":
    return str(dimension.double_value)
  if dimension_field == "bool_value":
    return str(dimension.bool_value)
  return "None"


def _parse_v2_metrics(
  pb_file: Path, test_name: str, variant: str, browser: str
) -> list[dict[str, Any]]:

  metric_polarity = v2_metric_pb2.TraceMetricV2Spec.MetricPolarity
  uniqueness = v2_metric_pb2.TraceMetricV2Spec.DimensionUniqueness
  grouped: dict[str, dict[str, Any]] = {}
  summary = file_pb2.TraceSummary()
  summary.ParseFromString(pb_file.read_bytes())
  for bundle in summary.metric_bundles:
    for row in bundle.row:
      metric_dimensions = [
        _format_dimension_value(dimension) for dimension in row.dimension
      ]

      for value_i, value in enumerate(row.values):
        if value_i >= len(bundle.specs):
          continue
        if value.WhichOneof("value_oneof") == "null_value":
          continue

        spec = bundle.specs[value_i]
        polarity = spec.polarity
        if polarity == metric_polarity.HIGHER_IS_BETTER:
          imp_dir = "up"
        elif polarity == metric_polarity.LOWER_IS_BETTER:
          imp_dir = "down"
        else:
          imp_dir = ""

        val = value.double_value
        metric_name = "-".join([spec.id, *metric_dimensions])

        which_unit = spec.WhichOneof("unit_oneof")
        if which_unit == "unit":
          unit = v2_metric_pb2.TraceMetricV2Spec.MetricUnit.Name(spec.unit)
        elif which_unit == "custom_unit":
          unit = spec.custom_unit
        else:
          unit = "unknown"

        # Group multi-row (NOT_UNIQUE) samples within a single v2_metrics.pb
        # into one entry so each trace/iteration preserves its sample cluster.
        entry = grouped.get(metric_name)
        if entry is None:
          grouped[metric_name] = {
            "test_name": test_name,
            "variant": variant,
            "browser": browser,
            "metric": metric_name,
            "values": [val],
            "units": unit,
            "improvement_direction": imp_dir,
          }
          if spec.dimension_uniqueness == uniqueness.NOT_UNIQUE:
            grouped[metric_name]["is_sample_series"] = True
        else:
          entry["values"].append(val)
  return list(grouped.values())


def _parse_probe_json(
  json_file: Path, test_name: str, variant: str
) -> list[dict]:
  metrics = []
  with json_file.open("r", encoding="utf-8") as f:
    data = json.load(f)

  for browser, browser_data in data.items():
    if not isinstance(browser_data, dict) or "data" not in browser_data:
      continue
    for metric_name, metric_info in browser_data["data"].items():
      if not isinstance(metric_info, dict) or "values" not in metric_info:
        continue

      metrics.append(
        {
          "test_name": test_name,
          "variant": variant,
          "browser": browser,
          "metric": metric_name,
          "values": metric_info["values"],
          "units": "score",
          "improvement_direction": metric_info.get(
            "improvement_direction", "up"
          ),
        }
      )
  return metrics


def _parse_score_value(raw: str) -> float | None:
  text = raw.split("±", 1)[0].strip()
  if not text:
    return None
  try:
    val = float(text)
  except ValueError:
    return None
  return val if math.isfinite(val) else None


def _parse_benchmark_score_csv(  # noqa: C901
  csv_file: Path, test_name: str, variant: str
) -> list[dict]:
  """Parses Crossbench LoadLine 1/2 benchmark_score.csv files."""
  metrics: list[dict] = []
  with csv_file.open("r", encoding="utf-8", newline="") as f:
    rows = list(csv.reader(f))
  if len(rows) < 2 or len(rows[0]) < 2:
    return metrics

  header = [col.strip() for col in rows[0]]
  first_col = header[0].lower()
  if first_col == "metric":
    # LoadLine 2 layout: rows are metrics, columns are browsers.
    browsers = header[1:]
    for row in rows[1:]:
      if not row:
        continue
      metric_name = row[0].strip()
      if not metric_name:
        continue
      for browser, cell in zip(browsers, row[1:], strict=False):
        if not browser:
          continue
        val = _parse_score_value(cell)
        if val is not None:
          metrics.append(
            {
              "test_name": test_name,
              "variant": variant,
              "browser": browser,
              "metric": metric_name,
              "values": [val],
              "units": "score",
              "improvement_direction": "up",
            }
          )
  elif first_col == "browser":
    # LoadLine 1 layout: rows are browsers, columns are metrics.
    metric_names = header[1:]
    for row in rows[1:]:
      if not row:
        continue
      browser = row[0].strip()
      if not browser:
        continue
      for metric_name, cell in zip(metric_names, row[1:], strict=False):
        if not metric_name:
          continue
        val = _parse_score_value(cell)
        if val is not None:
          metrics.append(
            {
              "test_name": test_name,
              "variant": variant,
              "browser": browser,
              "metric": metric_name,
              "values": [val],
              "units": "score",
              "improvement_direction": "up",
            }
          )
  return metrics


def _platform_metadata_name(driver_type: BrowserDriverType) -> str:
  if driver_type == BrowserDriverType.ANDROID:
    return "adb"
  if driver_type == BrowserDriverType.CHROMEOS_SSH:
    return "cros"
  if driver_type == BrowserDriverType.WEB_DRIVER:
    return "local"
  return driver_type.to_json()


def generate_metrics_json(
  results_dir: Path, run_config: RunConfig | None = None
) -> None:
  all_tests = {t.full_name: t for t in enumerate_all_tests()}
  metrics: list[dict[str, Any]] = []
  metadata: dict[str, Any] = {
    "run_id": results_dir.name,
    "generated_at_utc": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "cr_version": "",
    "cr_channel": "",
    "browser_app_name": "",
    "browser_flags": [],
    "cr_os_name": "",
    "cr_os_version": "",
    "android_build_fingerprint": "",
    "android_build_id": "",
    "dut_board": "",
    "dut_model": "",
    "hwid": "",
    "dut_sku": "",
    "system_machine": "",
    "system_ram_bytes": None,
    "platform": "",
    "requested_browser": "",
    "tag": "",
    "web_tests_sha": "",
    "web_tests_diff": "",
    "crossbench_sha": "",
    "crossbench_diff": "",
  }
  found_browser = False
  found_system = False
  has_cb_patch = False

  for test_dir in sorted(results_dir.glob("*")):
    if not test_dir.is_dir() or test_dir.name not in all_tests:
      continue
    test_obj = all_tests[test_dir.name]

    for pass_dir in sorted(test_dir.glob("pass/*")):
      patch_file = pass_dir / "patch.diff"
      if not has_cb_patch and patch_file.is_file():
        metadata["crossbench_diff"] = base64.b64encode(
          patch_file.read_bytes()
        ).decode("ascii")
        has_cb_patch = True
      if not found_browser:
        found_browser = _extract_browser_metadata(pass_dir, metadata)
      if not found_system:
        found_system = _extract_system_metadata(pass_dir, metadata)

      # 1. Parse JSON probe data (press benchmarks, memory_probe, etc.)
      for candidate in (f"{test_obj.name}.json", f"{test_obj.name}_probe.json"):
        json_file = pass_dir / candidate
        if json_file.exists():
          metrics.extend(
            _parse_probe_json(json_file, test_obj.name, test_obj.variant)
          )

      # 2. Parse LoadLine CSV benchmark scores (benchmark_score.csv)
      score_csv = pass_dir / "benchmark_score.csv"
      if score_csv.exists():
        metrics.extend(
          _parse_benchmark_score_csv(score_csv, test_obj.name, test_obj.variant)
        )

      # 3. Parse Perfetto v2_metrics.pb (deduplicating Crossbench's convenience
      # symlinks such as stories/v2_metrics.pb).
      seen_pb_files: set[Path] = set()
      for pb_file in sorted(pass_dir.rglob("v2_metrics.pb")):
        resolved = pb_file.resolve()
        if resolved in seen_pb_files:
          continue
        seen_pb_files.add(resolved)
        # Extract browser from path (e.g. <timestamp>/<browser>/...)
        rel_parts = pb_file.relative_to(pass_dir).parts
        if len(rel_parts) > 1:
          browser = rel_parts[0]
          metrics.extend(
            _parse_v2_metrics(pb_file, test_obj.name, test_obj.variant, browser)
          )

  if run_config is not None:
    metadata["platform"] = _platform_metadata_name(run_config.driver_type)
    metadata["requested_browser"] = run_config.browser or ""
    metadata["tag"] = run_config.tag or ""

  _extract_git_metadata(metadata, has_cb_patch)

  out_file = results_dir / "metrics.json"
  with out_file.open("w", encoding="utf-8") as f:
    json.dump({"metadata": metadata, "metrics": metrics}, f, indent=2)
