#!/usr/bin/env vpython3
# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Runs crossbench dry-run validation inside an isolated temp directory."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
  from collections.abc import Sequence

WEB_TESTS_ROOT = Path(__file__).resolve().parents[2]
RUNNER_SCRIPT = WEB_TESTS_ROOT / "cuj" / "crossbench" / "runner" / "run.py"

# alice has no page-config.hjson and requires --page-config.
DEFAULT_TESTS_REGEX = "^(?!.*alice).*$"


def _report_failed_tests(out_dir: Path) -> None:
  for results_json in sorted(out_dir.rglob("web_tests_results.json")):
    try:
      data = json.loads(results_json.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
      print(f"Failed to read {results_json}: {e}", file=sys.stderr)
      continue

    for test in data.get("tests", []):
      if test.get("status") != "FAIL":
        continue
      name = test.get("name", "<unknown>")
      variant = test.get("variant")
      label = f"{name} ({variant})" if variant else name
      print(f"\n--- Failure details: {label} ---", file=sys.stderr)
      if error_message := test.get("error_message"):
        print(f"Error: {error_message}", file=sys.stderr)
      if error_trace := test.get("error_trace"):
        print(error_trace, file=sys.stderr)


def run_dry_run(
  tests_regex: str = DEFAULT_TESTS_REGEX,
  python_executable: str = sys.executable,
) -> int:
  with tempfile.TemporaryDirectory(prefix="web_tests_dry_run_") as tmp_dir:
    out_dir = Path(tmp_dir)
    cmd = [
      python_executable,
      str(RUNNER_SCRIPT),
      "--platform=local",
      "--browser=dry-run",
      "--dry-run",
      "--no-symlinks",
      "--out-dir",
      str(out_dir),
      "--tests",
      tests_regex,
    ]
    proc = subprocess.run(cmd, check=False)
    if proc.returncode != 0:
      _report_failed_tests(out_dir)
    return proc.returncode


def main(argv: Sequence[str]) -> int:
  parser = argparse.ArgumentParser(
    description="Run web-tests crossbench dry-run in an isolated directory."
  )
  parser.add_argument(
    "--tests",
    default=DEFAULT_TESTS_REGEX,
    help="Regex of tests to dry-run (default excludes known incompatible).",
  )
  args = parser.parse_args(argv)
  return run_dry_run(tests_regex=args.tests)


if __name__ == "__main__":
  sys.exit(main(sys.argv[1:]))
