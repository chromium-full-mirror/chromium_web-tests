# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Builds web-tests-config.hjson content from file-name-based test configs.

Used to migrate test directories to web-tests-config.hjson and list them in
the test index, and by the tests that check that both ways of configuring a
test produce the same tests.

Temporary: this module and its test are deleted together with the
file-name-based discovery, once every directory is migrated.
"""

from __future__ import annotations

import collections
import json
import os
import shlex
from pathlib import Path
from typing import Any, Callable

from crossbench import hjson as cb_hjson

from runner.paths import BENCHMARKS
from runner.test_discovery import (
    get_test_variants,
    get_variant_config_file,
    is_page_config,
    is_probe_config_or_cb_args,
)
from runner.web_tests_config import DEFAULT_VARIANT, WEB_TESTS_CONFIG_FILE

# web-tests-config.hjson key -> legacy config file base name.
LEGACY_FILES: dict[str, str] = {
    "page_config": "page-config.hjson",
    "browser_flags": "browser-flags.hjson",
    "extensions": "extensions.hjson",
    "probe_config": "probe-config.hjson",
    "cb_args": "cb-args",
}

HEADER = """// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.
"""


def legacy_web_tests_config(
    test_path: Path, defines_variant: Callable[[Path], bool]) -> dict[str, Any]:
  """Returns the web-tests-config.hjson content equivalent to the legacy config
  files in test_path. For a setting that every variant has, the most common
  value goes into `defaults` and only the variants that differ override it.
  page_config always stays in the variants."""
  variants: dict[str, dict[str, Any]] = {}
  for variant in sorted(get_test_variants(test_path, defines_variant)):
    name = variant or DEFAULT_VARIANT
    variants[name] = _legacy_variant_settings(test_path, variant)
  defaults = _common_settings(list(variants.values()))
  for settings in variants.values():
    for key, value in defaults.items():
      if settings[key] == value:
        del settings[key]
  config: dict[str, Any] = {}
  if defaults:
    config["defaults"] = defaults
  config["variants"] = variants
  return config


def _legacy_variant_settings(test_path: Path, variant: str) -> dict[str, Any]:
  settings: dict[str, Any] = {}
  for key, file_name in LEGACY_FILES.items():
    config_file = get_variant_config_file(test_path, file_name, variant)
    if not config_file:
      continue
    if key == "cb_args":
      settings[key] = shlex.split(config_file.read_text(encoding="utf-8"))
    else:
      settings[key] = f"./{config_file.name}"
  return settings


def _common_settings(variants: list[dict[str, Any]]) -> dict[str, Any]:
  common: dict[str, Any] = {}
  keys = set.intersection(*(set(settings) for settings in variants))
  # Each variant keeps its own page config, it's what defines the variant.
  keys.discard("page_config")
  for key in sorted(keys, key=list(LEGACY_FILES).index):
    counts = collections.Counter(
        json.dumps(settings[key]) for settings in variants)
    common[key] = json.loads(counts.most_common(1)[0][0])
  return common


def format_web_tests_config(config: dict[str, Any]) -> str:
  """Formats web-tests-config.hjson content with one setting per line, so
  that unquoted Hjson values end at the end of their line."""
  lines = [HEADER.rstrip("\n"), "{"]
  if defaults := config.get("defaults"):
    lines.extend(_format_map("defaults", defaults, indent=1))
  lines.append("  variants: {")
  for name, settings in config["variants"].items():
    lines.extend(_format_map(name, settings, indent=2))
  lines.extend(("  }", "}"))
  return "\n".join(lines) + "\n"


def _format_map(name: str, settings: dict[str, Any], indent: int) -> list[str]:
  prefix = "  " * indent
  if not settings:
    return [f"{prefix}{name}: {{}}"]
  lines = [f"{prefix}{name}: {{"]
  for key, value in settings.items():
    if isinstance(value, dict):
      lines.extend(_format_map(key, value, indent + 1))
    else:
      lines.append(f"{prefix}  {key}: {_format_value(value)}")
  lines.append(f"{prefix}}}")
  return lines


def _format_value(value: Any) -> str:
  if isinstance(value, list):
    return json.dumps(value)
  return str(value)


def migrate_test_dir(test_path: Path, index_file: Path) -> list[Path]:
  """Writes test_path's web-tests-config.hjson and lists it in the test index.

  Returns the cb-args files, whose content moved into the config: they are no
  longer used and can be deleted."""
  # The legacy layout decides the test type: benchmarks/ or cujs/.
  is_benchmark = test_path.resolve().is_relative_to(BENCHMARKS)
  defines_variant = (
      is_probe_config_or_cb_args if is_benchmark else is_page_config)
  config = legacy_web_tests_config(test_path, defines_variant)
  (test_path / WEB_TESTS_CONFIG_FILE).write_text(
      format_web_tests_config(config), encoding="utf-8")
  config_file = Path(
      os.path.relpath(test_path / WEB_TESTS_CONFIG_FILE, index_file.parent))
  add_to_index(index_file, "benchmarks" if is_benchmark else "cujs",
               {test_path.name: f"./{config_file.as_posix()}"})
  return sorted(test_path.glob("*cb-args"))


def add_to_index(index_file: Path, section: str, entries: dict[str,
                                                               str]) -> None:
  """Adds `name: config file` entries to a section of the test index, `cujs`
  or `benchmarks`, and sorts that section.

  The comment lines before the opening brace are kept, comments inside the
  index are not."""
  text = index_file.read_text(encoding="utf-8")
  header, brace, _ = text.partition("\n{\n")
  if not brace:
    raise ValueError(f"{index_file}: expected '{{' on its own line")
  index = cb_hjson.loads_unique_keys(text)
  tests = dict(index.get(section, {}))
  tests.update(entries)
  index[section] = dict(sorted(tests.items()))
  index_file.write_text(f"{header}\n{format_index(index)}", encoding="utf-8")


def format_index(index: dict[str, Any]) -> str:
  """Formats the test index content with one setting per line."""
  lines = ["{"]
  for key, value in index.items():
    lines.extend(_format_map(key, value, indent=1))
  lines.append("}")
  return "\n".join(lines) + "\n"
