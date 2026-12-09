# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Persistent worker pool for in-process Crossbench dry-runs.

Importing Crossbench (and its transitive dependencies such as scipy and
google.genai) dominates the cost of a single dry-run invocation. Running
dry-runs inside a ProcessPoolExecutor pays that import cost once per worker
instead of once per test variant, while still isolating process-global state
such as working directory across concurrent tests.
"""

from __future__ import annotations

import contextlib
import io
import logging
import multiprocessing
import os
import sys
import traceback
from concurrent.futures import ProcessPoolExecutor
from typing import TYPE_CHECKING, Any

from runner.paths import THIRD_PARTY_CROSSBENCH

if TYPE_CHECKING:
  from pathlib import Path

_MAX_DRY_RUN_WORKERS = 16
_SINGLE_THREAD_ENV_VARS = (
  "OPENBLAS_NUM_THREADS",
  "OMP_NUM_THREADS",
  "MKL_NUM_THREADS",
  "NUMEXPR_NUM_THREADS",
)

# Populated once per worker process by _init_worker().
_CROSSBENCH_CLI_CLS: Any = None


def _ensure_crossbench_paths() -> None:
  for path in (
    str(THIRD_PARTY_CROSSBENCH),
    str(THIRD_PARTY_CROSSBENCH / "third_party" / "protoc" / "gen"),
  ):
    if path not in sys.path:
      sys.path.append(path)


def _init_worker() -> None:
  global _CROSSBENCH_CLI_CLS  # noqa: PLW0603
  for var in _SINGLE_THREAD_ENV_VARS:
    os.environ.setdefault(var, "1")
  _ensure_crossbench_paths()
  # Deferred until worker init so BLAS thread env vars and sys.path are set
  # before Crossbench (and scipy/numpy) are imported.
  from crossbench.cli.cli import CrossBenchCLI  # noqa: PLC0415

  _CROSSBENCH_CLI_CLS = CrossBenchCLI


def _cleanup_root_logging() -> None:
  root_logger = logging.getLogger()
  for handler in list(root_logger.handlers):
    with contextlib.suppress(Exception):
      handler.flush()
    root_logger.removeHandler(handler)


def run_crossbench_dry_run(
  crossbench_args: list[str],
  cwd: Path,
  results_path: Path,
) -> tuple[str, str | None]:
  """Executes one Crossbench dry-run invocation inside a worker process.

  Returns:
    A (captured_output, error_message) tuple. error_message is None on success.
  """
  if _CROSSBENCH_CLI_CLS is None:
    _init_worker()

  buffer = io.StringIO()
  error_message: str | None = None
  try:
    with (
      contextlib.redirect_stdout(buffer),
      contextlib.redirect_stderr(buffer),
      contextlib.chdir(cwd),
    ):
      cli = _CROSSBENCH_CLI_CLS()
      cli.run(crossbench_args)
  except SystemExit as e:
    code = e.code
    if code not in (None, 0):
      error_message = f"Crossbench failed with exit code {code}"
      buffer.write(f"{error_message}\n")
  except Exception as e:  # noqa: BLE001
    error_message = f"Crossbench failed with {type(e).__name__}: {e}"
    traceback.print_exc(file=buffer)
  finally:
    _cleanup_root_logging()

  output = buffer.getvalue()
  results_path.mkdir(parents=True, exist_ok=True)
  (results_path / "raw_crossbench_logs.txt").write_text(
    output, encoding="utf-8"
  )
  return output, error_message


def create_dry_run_pool(num_tests: int) -> ProcessPoolExecutor:
  """Creates a spawned ProcessPoolExecutor sized for dry-run validation."""
  for var in _SINGLE_THREAD_ENV_VARS:
    os.environ.setdefault(var, "1")
  worker_count = max(
    1, min(os.cpu_count() or 1, _MAX_DRY_RUN_WORKERS, num_tests)
  )
  return ProcessPoolExecutor(
    max_workers=worker_count,
    mp_context=multiprocessing.get_context("spawn"),
    initializer=_init_worker,
  )
