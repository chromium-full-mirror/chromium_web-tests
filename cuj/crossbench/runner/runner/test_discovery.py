# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from __future__ import annotations

from typing import TYPE_CHECKING

from runner.paths import INTERNAL_WEB_TESTS_INDEX, WEB_TESTS_INDEX
from runner.web_tests_config import load_index

if TYPE_CHECKING:
  from collections.abc import Iterable

  from runner.config import Test


def enumerate_all_tests() -> list[Test]:
  """Returns the tests listed in the test index."""
  tests: list[Test] = load_index(WEB_TESTS_INDEX)
  if INTERNAL_WEB_TESTS_INDEX.is_file():
    tests.extend(load_index(INTERNAL_WEB_TESTS_INDEX))
  check_unique_names(tests)
  return tests


def check_unique_names(tests: Iterable[Test]) -> None:
  names: set[str] = set()
  for test in tests:
    if test.full_name in names:
      raise ValueError(f"Duplicate test name: {test.full_name}")
    names.add(test.full_name)
