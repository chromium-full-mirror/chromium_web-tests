# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from __future__ import annotations

from pathlib import Path
from typing import Callable, Iterable, Type, TypeVar

from runner.config import Benchmark, Cuj, Test
from runner.paths import BENCHMARKS, CUJS, WEB_TESTS_INDEX, WEB_TESTS_ROOT
from runner.web_tests_config import (
    has_web_tests_config,
    load_index,
    load_tests,
)


def is_probe_config(file: Path) -> bool:
  return file.name.endswith("probe-config.hjson")


def is_page_config(file: Path) -> bool:
  return file.name.endswith("page-config.hjson")


def is_cb_args(file: Path) -> bool:
  return file.name.endswith("cb-args")


def is_probe_config_or_cb_args(file: Path) -> bool:
  return is_probe_config(file) or is_cb_args(file)


def get_test_variant(config_file: Path) -> str:
  name_sections: list[str] = config_file.name.split(".")

  if len(name_sections) == 2 and name_sections[1] == "cb-args":
    return name_sections[0]

  if len(name_sections) <= 2:
    return ""

  return name_sections[0]


def get_test_variants(test_path: Path,
                      defines_variant: Callable[[Path], bool]) -> set[str]:
  variants: set[str] = set()

  for config_file in test_path.iterdir():
    if not defines_variant(config_file):
      continue

    variant: str = get_test_variant(config_file)
    variants.add(variant)

  if not variants:
    variants.add("")

  return variants


def get_variant_config_file(test_path: Path, config_file_basename: str,
                            variant: str) -> Path | None:
  config_file = test_path / f"{variant}.{config_file_basename}"

  if config_file.is_file():
    return config_file

  config_file = test_path / config_file_basename

  if config_file.is_file():
    return config_file

  return None


TestClass = TypeVar("TestClass", bound=Test)


def enumerate_tests(
    test_base_path: Path,
    defines_variant: Callable[[Path], bool],
    test_class: Type[TestClass],
    skip: Iterable[Path] = ()) -> list[Test]:
  tests: list[Test] = []
  skip = set(skip)
  for test_path in test_base_path.iterdir():
    if not test_path.is_dir() or test_path in skip:
      continue

    # Directories migrated to web-tests-config.hjson list their variants
    # explicitly; the others use the file-name-based discovery below.
    if has_web_tests_config(test_path):
      tests.extend(load_tests(test_path, test_class))
      continue

    variants: set[str] = get_test_variants(test_path, defines_variant)

    for variant in variants:
      page_config = get_variant_config_file(test_path, "page-config.hjson",
                                            variant)
      probe_config = get_variant_config_file(test_path, "probe-config.hjson",
                                             variant)
      browser_flags = get_variant_config_file(test_path, "browser-flags.hjson",
                                              variant)
      if browser_flags is None:
        raise ValueError(f"Missing browser flags for test: {test_path}")

      extensions = get_variant_config_file(test_path, "extensions.hjson",
                                           variant)
      cb_args_file = get_variant_config_file(test_path, "cb-args", variant)
      cb_args = ""

      if cb_args_file and cb_args_file.is_file():
        cb_args = cb_args_file.read_text()

      # cb-args are split with POSIX shlex rules, which treat backslashes as
      # escape characters, so always substitute a forward-slash path (also
      # valid on Windows).
      cb_args = cb_args.replace("$[WEB_TESTS]", WEB_TESTS_ROOT.as_posix())

      tests.append(
          test_class(
              name=test_path.name,
              variant=variant,
              path=test_path,
              probe_config=probe_config,
              browser_flags=browser_flags,
              extensions=extensions,
              crossbench_args=cb_args,
              page_config=page_config))

  return tests


def enumerate_all_tests() -> list[Test]:
  """Returns the tests listed in the test index, plus the tests in the
  directories that the index doesn't list yet.

  Scanning the directories is only needed until every test is listed in the
  index."""
  tests: list[Test] = load_index(WEB_TESTS_INDEX)
  indexed_paths = {test.path for test in tests}
  tests.extend(enumerate_tests(CUJS, is_page_config, Cuj, skip=indexed_paths))
  tests.extend(
      enumerate_tests(
          BENCHMARKS, is_probe_config_or_cb_args, Benchmark,
          skip=indexed_paths))
  check_unique_names(tests)
  return tests


def check_unique_names(tests: Iterable[Test]) -> None:
  names: set[str] = set()
  for test in tests:
    if test.full_name in names:
      raise ValueError(f"Duplicate test name: {test.full_name}")
    names.add(test.full_name)
