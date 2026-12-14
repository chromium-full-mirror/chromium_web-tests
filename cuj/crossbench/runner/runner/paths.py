# Copyright 2025 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from __future__ import annotations

import logging
from pathlib import Path

WEB_TESTS_ROOT: Path = (
  Path(__file__).resolve().parent.parent.parent.parent.parent
)
THIRD_PARTY_CROSSBENCH: Path = WEB_TESTS_ROOT / "third_party" / "crossbench"

if not (THIRD_PARTY_CROSSBENCH).is_dir():
  logging.warning(
    "web-tests does not have the expected layout. Imports may fail."
  )

BENCHMARKS: Path = WEB_TESTS_ROOT / "cuj" / "crossbench" / "benchmarks"
CUJS: Path = WEB_TESTS_ROOT / "cuj" / "crossbench" / "cujs"
WEB_TESTS_INDEX: Path = (
  WEB_TESTS_ROOT / "cuj" / "crossbench" / "web-tests-index.hjson"
)
COMMON_METRICS_DIR: Path = (
  WEB_TESTS_ROOT / "cuj" / "crossbench" / "common-metrics"
)
SQL_PACKAGES: Path = WEB_TESTS_ROOT / "cuj" / "crossbench" / "sql_packages"
TRACE_CONFIG_DIR: Path = WEB_TESTS_ROOT / "cuj" / "crossbench" / "trace-config"
# Optional Google-internal checkout (web-tests-internal), fetched by gclient
# when `checkout_web_tests_internal` is set.
INTERNAL: Path = WEB_TESTS_ROOT / "internal"
INTERNAL_WEB_TESTS_INDEX: Path = (
  INTERNAL / "cuj" / "crossbench" / "web-tests-index.hjson"
)
INTERNAL_SQL_PACKAGES: Path = (
  INTERNAL / "cuj" / "crossbench" / "sql_packages_internal"
)
RESULTS: Path = WEB_TESTS_ROOT / "cuj" / "crossbench" / "runner" / "results"
VARIATIONS_SEED: Path = WEB_TESTS_ROOT / "third_party" / "variations_seed"
