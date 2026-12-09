# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from __future__ import annotations

import logging
import os
import sys
from concurrent.futures import Future
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from runner import dry_run_worker
from runner import runner as runner_module
from runner.logging import LogCapture


class _FakeCrossBenchCLI:
  behavior: Any = None
  recorded_calls: list[tuple[list[str], Path]] = []

  def run(self, argv: list[str]) -> None:
    self.recorded_calls.append((list(argv), Path.cwd()))
    behavior = _FakeCrossBenchCLI.behavior
    if behavior is not None:
      behavior(argv)


@pytest.fixture(autouse=True)
def _reset_fake_cli(monkeypatch: pytest.MonkeyPatch) -> None:
  _FakeCrossBenchCLI.behavior = None
  _FakeCrossBenchCLI.recorded_calls = []
  monkeypatch.setattr(dry_run_worker, "_CROSSBENCH_CLI_CLS", _FakeCrossBenchCLI)


def test_run_crossbench_dry_run_success_captures_output_and_cwd(
  tmp_path: Path,
) -> None:
  work_dir = tmp_path / "cuj_dir"
  work_dir.mkdir()
  results_path = tmp_path / "results"
  original_cwd = Path.cwd()

  def _behavior(argv: list[str]) -> None:
    del argv
    print("hello stdout")
    print("hello stderr", file=sys.stderr)

  _FakeCrossBenchCLI.behavior = _behavior

  output, error = dry_run_worker.run_crossbench_dry_run(
    ["loading", "--dry-run"], work_dir, results_path
  )

  assert error is None
  assert "hello stdout" in output
  assert "hello stderr" in output
  assert Path.cwd() == original_cwd
  assert _FakeCrossBenchCLI.recorded_calls == [
    (["loading", "--dry-run"], work_dir.resolve())
  ]
  raw_log = (results_path / "raw_crossbench_logs.txt").read_text(
    encoding="utf-8"
  )
  assert raw_log == output


def test_run_crossbench_dry_run_exception_captures_traceback_and_cleans_logging(
  tmp_path: Path,
) -> None:
  results_path = tmp_path / "missing_results_dir"
  leaked_handler = logging.StreamHandler()

  def _behavior(argv: list[str]) -> None:
    del argv
    logging.getLogger().addHandler(leaked_handler)
    raise ValueError("bad page config")

  _FakeCrossBenchCLI.behavior = _behavior

  output, error = dry_run_worker.run_crossbench_dry_run(
    ["loading", "--dry-run"], tmp_path, results_path
  )

  assert error == "Crossbench failed with ValueError: bad page config"
  assert "ValueError: bad page config" in output
  assert leaked_handler not in logging.getLogger().handlers
  assert (results_path / "raw_crossbench_logs.txt").is_file()


def test_run_crossbench_dry_run_system_exit(tmp_path: Path) -> None:
  _FakeCrossBenchCLI.behavior = lambda _argv: sys.exit(0)
  _, error_ok = dry_run_worker.run_crossbench_dry_run(
    ["loading"], tmp_path, tmp_path / "ok"
  )
  assert error_ok is None

  _FakeCrossBenchCLI.behavior = lambda _argv: sys.exit(2)
  output_fail, error_fail = dry_run_worker.run_crossbench_dry_run(
    ["loading"], tmp_path, tmp_path / "fail"
  )
  assert error_fail == "Crossbench failed with exit code 2"
  assert "exit code 2" in output_fail


def test_execute_crossbench_in_pool_propagates_output_and_errors(
  tmp_path: Path,
) -> None:
  log_buffer = LogCapture(max_lines=50)
  fake_executor = mock.MagicMock()

  ok_future: Future[tuple[str, str | None]] = Future()
  ok_future.set_result(("dry-run ok\n", None))
  fake_executor.submit.return_value = ok_future

  runner_module.execute_crossbench_in_pool(
    ["loading", "--dry-run"],
    tmp_path,
    tmp_path / "out",
    log_buffer,
    fake_executor,
  )
  assert "dry-run ok" in log_buffer.get_text()

  fail_future: Future[tuple[str, str | None]] = Future()
  fail_future.set_result(("boom trace\n", "Crossbench failed with exit code 1"))
  fake_executor.submit.return_value = fail_future

  with pytest.raises(RuntimeError, match="exit code 1"):
    runner_module.execute_crossbench_in_pool(
      ["loading", "--dry-run"],
      tmp_path,
      tmp_path / "out2",
      log_buffer,
      fake_executor,
    )
  assert "boom trace" in log_buffer.get_text()


def test_create_dry_run_pool_sets_thread_env_and_caps_workers(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  for var in dry_run_worker._SINGLE_THREAD_ENV_VARS:  # noqa: SLF001
    monkeypatch.delenv(var, raising=False)
  monkeypatch.setattr(os, "cpu_count", lambda: 64)

  with mock.patch.object(dry_run_worker, "ProcessPoolExecutor") as mock_pool:
    dry_run_worker.create_dry_run_pool(num_tests=3)
    assert mock_pool.call_args.kwargs["max_workers"] == 3

    dry_run_worker.create_dry_run_pool(num_tests=311)
    assert (
      mock_pool.call_args.kwargs["max_workers"]
      == dry_run_worker._MAX_DRY_RUN_WORKERS  # noqa: SLF001
    )

  for var in dry_run_worker._SINGLE_THREAD_ENV_VARS:  # noqa: SLF001
    assert os.environ.get(var) == "1"
