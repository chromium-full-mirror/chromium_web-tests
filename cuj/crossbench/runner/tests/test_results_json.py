# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from __future__ import annotations

import itertools
import json
from datetime import UTC, timedelta
from datetime import datetime as dt
from typing import TYPE_CHECKING
from unittest import mock

from crossbench.cli.config.driver import DriverConfig
from crossbench.cli.config.driver_type import BrowserDriverType
from runner import config as runner_config
from runner.cli import run_tests

if TYPE_CHECKING:
  from pathlib import Path


def _make_benchmark(
  tmp_path: Path,
  name: str,
  variant: str = "",
) -> runner_config.Benchmark:
  bench_dir = tmp_path / "benchmarks" / name
  bench_dir.mkdir(parents=True, exist_ok=True)
  flags_file = bench_dir / "flags.hjson"
  flags_file.write_text("{}", encoding="utf-8")
  return runner_config.Benchmark(
    name=name,
    variant=variant,
    path=bench_dir,
    browser_flags=flags_file,
    extensions=None,
    crossbench_args="",
  )


def _make_run_config(
  results_root: Path,
  tests: list[runner_config.TestInvocationConfig],
) -> runner_config.RunConfig:
  return runner_config.RunConfig(
    driver=DriverConfig(
      BrowserDriverType.ANDROID,
      device_id="192.168.231.100:5555",
    ),
    browser=None,
    secrets=None,
    upload=False,
    results_root=results_root,
    tag=None,
    debug=False,
    dry_run=False,
    no_symlinks=True,
    list_tests=False,
    tests=tests,
  )


def test_run_tests_writes_grouped_per_test_verdicts_and_retries(
  tmp_path: Path,
) -> None:
  speedometer = _make_benchmark(tmp_path, "speedometer_3.1")
  motionmark = _make_benchmark(tmp_path, "motionmark_1.3")
  jetstream = _make_benchmark(tmp_path, "jetstream_2.2")
  loadline = _make_benchmark(tmp_path, "loadline2", variant="phone")

  tests_cfg = [
    runner_config.TestInvocationConfig(test=speedometer, min_successes=1),
    runner_config.TestInvocationConfig(
      test=motionmark, min_successes=1, max_consecutive_failures=2
    ),
    runner_config.TestInvocationConfig(
      test=jetstream, min_successes=1, max_consecutive_failures=2
    ),
    runner_config.TestInvocationConfig(
      test=loadline, min_successes=3, max_consecutive_failures=1
    ),
  ]
  results_root = tmp_path / "results_2026-11-25_010000"
  run_cfg = _make_run_config(results_root, tests_cfg)

  attempt_counts: dict[str, int] = {}
  tick = itertools.count()
  base_dt = dt(2026, 11, 25, 1, 0, 0, tzinfo=UTC)

  def fake_now(tz=None):
    current = base_dt + timedelta(seconds=next(tick))
    return current if tz is not None else current.replace(tzinfo=None)

  def fake_execute_crossbench(**kwargs):
    cb_name = kwargs["crossbench_args"][0]
    results_path: Path = kwargs["results_path"]
    results_path.mkdir(parents=True, exist_ok=True)
    attempt = attempt_counts.get(cb_name, 0) + 1
    attempt_counts[cb_name] = attempt

    if cb_name == "speedometer_3.1":
      (results_path / "raw_crossbench_logs.txt").write_text(
        "Score: 42.1\n", encoding="utf-8"
      )
      return

    if cb_name == "motionmark_1.3":
      (results_path / "raw_crossbench_logs.txt").write_text(
        f"Attempt {attempt}\n"
        "CrossbenchError: Renderer process crashed during Canvas Arcs\n",
        encoding="utf-8",
      )
      raise RuntimeError("Crossbench failed with exit code 1")

    if cb_name == "jetstream_2.2":
      if attempt == 1:
        (results_path / "raw_crossbench_logs.txt").write_text(
          "TimeoutError: transient startup stall\n", encoding="utf-8"
        )
        raise RuntimeError("Crossbench failed with exit code 1")
      (results_path / "raw_crossbench_logs.txt").write_text(
        "JetStream passed on retry\n", encoding="utf-8"
      )
      return

    if cb_name == "loadline2":
      if attempt == 1:
        (results_path / "raw_crossbench_logs.txt").write_text(
          "Pass 1 of 3\n", encoding="utf-8"
        )
        return
      (results_path / "raw_crossbench_logs.txt").write_text(
        "AssertionError: WPR archive proxy exited unexpectedly\n",
        encoding="utf-8",
      )
      raise RuntimeError("Crossbench failed with exit code 1")

  with (
    mock.patch(
      "runner.runner.execute_crossbench",
      side_effect=fake_execute_crossbench,
    ),
    mock.patch("runner.runner.dt") as mock_dt,
  ):
    mock_dt.now.side_effect = fake_now
    all_passed, states = run_tests(tests_cfg, run_cfg)

  assert all_passed is False
  assert [s.status for s in states] == [
    runner_config.TestStatus.PASS,
    runner_config.TestStatus.FAIL,
    runner_config.TestStatus.PASS,
    runner_config.TestStatus.FAIL,
  ]

  results_json = json.loads(
    (results_root / "web_tests_results.json").read_text(encoding="utf-8")
  )
  assert results_json["passes"] == 3
  assert results_json["failures"] == 4

  by_name = {entry["test"]: entry for entry in results_json["tests"]}

  sp_entry = by_name["speedometer_3.1"]
  assert sp_entry["status"] == "PASS"
  assert sp_entry["passes"] == 1
  assert sp_entry["failures"] == 0
  assert sp_entry["start_time"].endswith("Z")
  assert sp_entry["duration_sec"] >= 0.0
  assert "error_message" not in sp_entry
  assert "error_trace" not in sp_entry

  mm_entry = by_name["motionmark_1.3"]
  assert mm_entry["status"] == "FAIL"
  assert mm_entry["passes"] == 0
  assert mm_entry["failures"] == 2
  assert mm_entry["error_message"] == "Crossbench failed with exit code 1"
  assert "Attempt 2" in mm_entry["error_trace"]
  assert "Renderer process crashed" in mm_entry["error_trace"]

  # JetStream failed once then passed on retry: must report PASS without errors.
  js_entry = by_name["jetstream_2.2"]
  assert js_entry["status"] == "PASS"
  assert js_entry["passes"] == 1
  assert js_entry["failures"] == 1
  assert "error_message" not in js_entry
  assert "error_trace" not in js_entry

  # LoadLine2 passed once (< min_successes=3) then hit max_consecutive_failures.
  ll_entry = by_name["loadline2_phone"]
  assert ll_entry["status"] == "FAIL"
  assert ll_entry["passes"] == 1
  assert ll_entry["failures"] == 1
  assert ll_entry["error_message"] == "Crossbench failed with exit code 1"
  assert "WPR archive proxy exited unexpectedly" in ll_entry["error_trace"]
