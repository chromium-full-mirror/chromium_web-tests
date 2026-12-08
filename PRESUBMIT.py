#!/usr/bin/env python3
# Copyright 2025 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from __future__ import annotations

import functools
import importlib.util
import platform
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
  from collections.abc import Sequence

  from presubmit_support import InputApi, OutputApi
  from presubmit_thread_pool import CommandData

USE_PYTHON3: Final[bool] = True

EXTRA_LICENSE_FILES: Final[tuple[str, ...]] = (
    r".+\.hjson$",
    r".+\.sql$",
    r".+\.css$",
    r".+\.html$",
)

def _LoadCrossbenchPyreflyParser(repo_root: Path) -> Any:
  pyrefly_check_path = (
      repo_root / "third_party" / "crossbench" / "tools" / "presubmit" /
      "pyrefly_check.py")
  spec = importlib.util.spec_from_file_location(
      "crossbench_pyrefly_check", pyrefly_check_path)
  assert spec is not None and spec.loader is not None
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module.ParsePyreflyOutput

def CheckChange(
    input_api: InputApi,
    output_api: OutputApi,
    on_commit: bool,
) -> list[object]:
  repo_root = Path(input_api.PresubmitLocalPath())
  tools_path = str(repo_root / "tools")
  if tools_path not in sys.path:
    sys.path.insert(0, tools_path)

  from presubmit.common import (
      SOURCE_SKIP_RE,
      GetNodeExecutable,
      ModifiedFiles,
  )
  from presubmit.format_check import CheckFormattedFiles
  from presubmit.ruff_check import RunRuff

  # ---------------------------------------------------------------------------
  # Ruff (runs first because upload mode auto-fixes files):
  # ---------------------------------------------------------------------------
  if ruff_errors := RunRuff(input_api, output_api, repo_root, on_commit):
    return ruff_errors

  tests: list[CommandData] = []
  results: list[object] = []
  modified_py_files: list[str] = ModifiedFiles(
      input_api, filename_pattern="*.py")

  # ---------------------------------------------------------------------------
  # Validate the vpython spec:
  # ---------------------------------------------------------------------------
  if platform.system() in ("Linux", "Darwin"):
    tests += input_api.canned_checks.CheckVPythonSpec(input_api, output_api)

  # ---------------------------------------------------------------------------
  # PanProject & License Checks:
  # ---------------------------------------------------------------------------
  results += input_api.canned_checks.PanProjectChecks(
      input_api,
      output_api,
      excluded_paths=SOURCE_SKIP_RE,
      owners_check=False,
  )
  results += input_api.canned_checks.CheckLicense(
      input_api,
      output_api,
      source_file_filter=lambda x: input_api.FilterSourceFile(
          x,
          files_to_check=EXTRA_LICENSE_FILES,
          files_to_skip=SOURCE_SKIP_RE,
      ))

  # ---------------------------------------------------------------------------
  # Skills:
  # ---------------------------------------------------------------------------
  results += input_api.canned_checks.CheckSkillFiles(input_api, output_api)

  # ---------------------------------------------------------------------------
  # Pyrefly:
  # ---------------------------------------------------------------------------
  typer_files_to_check: list[str] = TyperFilesToCheck(
      input_api, on_commit, modified_py_files)
  if typer_files_to_check and (platform.system() != "Linux" or
                               platform.machine() == "x86_64"):
    parse_pyrefly_output = _LoadCrossbenchPyreflyParser(repo_root)

    tests.append(
        input_api.Command(
            name="pyrefly",
            cmd=[
                input_api.python3_executable,
                "-m",
                "pyrefly",
                "check",
                f"--python-interpreter-path={input_api.python3_executable}",
                "--output-format=json",
                "-c",
                str(repo_root / "pyproject.toml"),
            ] + typer_files_to_check,
            message=output_api.PresubmitError,
            kwargs={},
            python3=True,
            output_parser=functools.partial(
                parse_pyrefly_output, output_api, repo_root),
        ))

  # ---------------------------------------------------------------------------
  # JS formatting & syntax check:
  # ---------------------------------------------------------------------------
  results += input_api.canned_checks.CheckPatchFormatted(
      input_api, output_api, check_js=True)
  node_bin = GetNodeExecutable(input_api)
  for js_file in ModifiedFiles(input_api, filename_pattern="*.js"):
    tests.append(
        input_api.Command(
            name=f"node --check {js_file}",
            cmd=[node_bin, "--check", js_file],
            message=output_api.PresubmitError,
            kwargs={},
            python3=False,
        ))

  # ---------------------------------------------------------------------------
  # Web Tests Analyzer Unit Tests:
  # ---------------------------------------------------------------------------
  tests.append(
      input_api.Command(
          name="analysis-tool tests",
          cmd=[
              node_bin,
              "--test",
              "analysis/**/*.test.js",
          ],
          message=output_api.PresubmitError,
          kwargs={},
          python3=False,
      ))

  # ---------------------------------------------------------------------------
  # Runner Unit Tests:
  # ---------------------------------------------------------------------------
  tests.append(
      input_api.Command(
          name="runner unit tests",
          cmd=[
              input_api.python3_executable,
              "-m",
              "pytest",
              "-q",
              str(repo_root / "cuj" / "crossbench" / "runner" / "tests"),
              str(repo_root / "tools"),
          ],
          message=output_api.PresubmitError,
          kwargs={},
          python3=True,
      ))

  # ---------------------------------------------------------------------------
  # Format all supported config files:
  # ---------------------------------------------------------------------------
  results += CheckFormattedFiles(
      input_api,
      output_api,
      ModifiedFiles(input_api, filename_pattern="*"),
      on_commit,
  )

  # ---------------------------------------------------------------------------
  # Crossbench dry run:
  # ---------------------------------------------------------------------------
  runner_path = str(
      repo_root / "cuj" / "crossbench" / "runner" / "run.py")
  tests.append(
      input_api.Command(
          name="crossbench dry run",
          cmd=[
              input_api.python3_executable,
              runner_path,
              "--platform=local",
              "--dry-run",
              "--out-dir",
              "/tmp",  # noqa: S108
              # TODO(b/531933642): Loadline and Web power are incompatible with
              # --dry-run, as they run with multiple browser sessions.
              # alice has no page-config.hjson and requires --page-config.
              "--tests",
              "^(?!.*loadline|web-power|alice).*$",
          ],
          message=output_api.PresubmitError,
          kwargs={},
          python3=True,
      ))

  # ---------------------------------------------------------------------------
  # Run all tests:
  # ---------------------------------------------------------------------------
  results += input_api.RunTests(tests)
  return results


def TyperFilesToCheck(
    input_api: InputApi,
    on_commit: bool,
    modified_py_files: Sequence[str],
) -> list[str]:
  from presubmit.common import IsSkippedPath

  repo_root = Path(input_api.PresubmitLocalPath())
  typer_files_to_check = {"PRESUBMIT.py"}
  if on_commit:
    runner_dir = repo_root / "cuj" / "crossbench" / "runner"
    typer_files_to_check.add(str(runner_dir / "run.py"))
    typer_files_to_check.add(str(runner_dir / "runner"))
    typer_files_to_check.add(str(runner_dir / "tests"))
    typer_files_to_check.add(str(repo_root / "tools"))
  elif modified_py_files:
    typer_files_to_check.update(modified_py_files)

  return [
      file for file in typer_files_to_check
      if not IsSkippedPath(input_api, file)
  ]


def CheckChangeOnUpload(
    input_api: InputApi,
    output_api: OutputApi,
) -> list[object]:
  return CheckChange(input_api, output_api, on_commit=False)


def CheckChangeOnCommit(
    input_api: InputApi,
    output_api: OutputApi,
) -> list[object]:
  return CheckChange(input_api, output_api, on_commit=True)
