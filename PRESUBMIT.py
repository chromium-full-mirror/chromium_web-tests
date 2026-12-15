#!/usr/bin/env python3
# Copyright 2025 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from __future__ import annotations

import difflib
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
    repo_root
    / "third_party"
    / "crossbench"
    / "tools"
    / "presubmit"
    / "pyrefly_check.py"
  )
  spec = importlib.util.spec_from_file_location(
    "crossbench_pyrefly_check", pyrefly_check_path
  )
  assert spec is not None and spec.loader is not None
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module.ParsePyreflyOutput


def CheckChange(
  input_api: InputApi,
  output_api: OutputApi,
  on_commit: bool,
  public_root: Path | None = None,
  license_header: str | None = None,
) -> list[object]:
  check_root = Path(input_api.PresubmitLocalPath()).resolve()
  public_root = public_root.resolve() if public_root is not None else check_root
  is_internal = check_root != public_root
  internal_tools_dir = check_root / "tools"
  tools_path = str(public_root / "tools")
  if tools_path not in sys.path:
    sys.path.insert(0, tools_path)

  from generate_vpython_spec import generate_vpython_toml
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
  local_config = check_root / "pyproject.toml"
  ruff_config = (
    local_config
    if (is_internal and local_config.is_file())
    else public_root / "pyproject.toml"
  )
  if ruff_errors := RunRuff(
    input_api, output_api, check_root, on_commit, config_path=ruff_config
  ):
    return ruff_errors

  tests: list[CommandData] = []
  results: list[object] = []
  modified_py_files: list[str] = ModifiedFiles(
    input_api, filename_pattern="*.py"
  )

  # ---------------------------------------------------------------------------
  # Validate the vpython spec:
  # ---------------------------------------------------------------------------
  if platform.system() in ("Linux", "Darwin"):
    tests += input_api.canned_checks.CheckVPythonSpec(input_api, output_api)
  if not is_internal:
    wt_vpython = public_root / "vpython.toml"
    expected = generate_vpython_toml(public_root)
    actual = (
      wt_vpython.read_text(encoding="utf-8") if wt_vpython.is_file() else ""
    )
    if actual != expected:
      diff = "".join(
        difflib.unified_diff(
          actual.splitlines(keepends=True),
          expected.splitlines(keepends=True),
          fromfile="vpython.toml",
          tofile="expected vpython.toml",
        )
      )
      result_cls = (
        output_api.PresubmitError
        if on_commit
        else output_api.PresubmitPromptWarning
      )
      results.append(
        result_cls(
          "vpython.toml is out of sync with "
          "third_party/crossbench/vpython.toml.\n"
          "Run 'vpython3 tools/generate_vpython_spec.py' to regenerate.",
          long_text=diff,
        )
      )

  # ---------------------------------------------------------------------------
  # PanProject & License Checks:
  # ---------------------------------------------------------------------------
  results += input_api.canned_checks.PanProjectChecks(
    input_api,
    output_api,
    excluded_paths=SOURCE_SKIP_RE,
    license_header=license_header,
    owners_check=False,
  )
  results += input_api.canned_checks.CheckLicense(
    input_api,
    output_api,
    license_re_param=license_header,
    source_file_filter=lambda x: input_api.FilterSourceFile(
      x,
      files_to_check=EXTRA_LICENSE_FILES,
      files_to_skip=SOURCE_SKIP_RE,
    ),
  )

  # ---------------------------------------------------------------------------
  # Skills:
  # ---------------------------------------------------------------------------
  results += input_api.canned_checks.CheckSkillFiles(input_api, output_api)

  # ---------------------------------------------------------------------------
  # Pyrefly:
  # ---------------------------------------------------------------------------
  typer_files_to_check: list[str] = TyperFilesToCheck(
    input_api, on_commit, modified_py_files, public_root=public_root
  )
  if typer_files_to_check and (
    platform.system() != "Linux" or platform.machine() == "x86_64"
  ):
    parse_pyrefly_output = _LoadCrossbenchPyreflyParser(public_root)

    pyrefly_cmd = [
      input_api.python3_executable,
      "-m",
      "pyrefly",
      "check",
      f"--python-interpreter-path={input_api.python3_executable}",
      "--output-format=json",
      "-c",
      str(public_root / "pyproject.toml"),
    ]
    if is_internal and internal_tools_dir.is_dir():
      pyrefly_cmd += ["--search-path", str(internal_tools_dir)]
    pyrefly_cmd += typer_files_to_check

    tests.append(
      input_api.Command(
        name="pyrefly",
        cmd=pyrefly_cmd,
        message=output_api.PresubmitError,
        kwargs={},
        python3=True,
        output_parser=functools.partial(
          parse_pyrefly_output, output_api, check_root
        ),
      )
    )

  # ---------------------------------------------------------------------------
  # JS formatting & syntax check:
  # ---------------------------------------------------------------------------
  results += input_api.canned_checks.CheckPatchFormatted(
    input_api, output_api, check_js=True
  )
  node_bin = GetNodeExecutable(input_api, public_root=public_root)
  for js_file in ModifiedFiles(input_api, filename_pattern="*.js"):
    tests.append(
      input_api.Command(
        name=f"node --check {js_file}",
        cmd=[node_bin, "--check", js_file],
        message=output_api.PresubmitError,
        kwargs={},
        python3=False,
      )
    )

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
      kwargs={"cwd": str(public_root)},
      python3=False,
    )
  )

  # ---------------------------------------------------------------------------
  # Python unit tests:
  # ---------------------------------------------------------------------------
  tests.append(
    input_api.Command(
      name="python unit tests",
      cmd=[
        input_api.python3_executable,
        "-m",
        "pytest",
        "-q",
        str(public_root / "cuj" / "crossbench" / "runner" / "tests"),
        str(public_root / "tools"),
      ],
      message=output_api.PresubmitError,
      kwargs={},
      python3=True,
    )
  )
  if is_internal and internal_tools_dir.is_dir():
    tests.append(
      input_api.Command(
        name="internal python unit tests",
        cmd=[
          input_api.python3_executable,
          "-m",
          "pytest",
          "-q",
          str(internal_tools_dir),
        ],
        message=output_api.PresubmitError,
        kwargs={},
        python3=True,
      )
    )

  # ---------------------------------------------------------------------------
  # Format all supported config files:
  # ---------------------------------------------------------------------------
  results += CheckFormattedFiles(
    input_api,
    output_api,
    ModifiedFiles(input_api, filename_pattern="*"),
    on_commit,
    public_root=public_root,
  )

  # ---------------------------------------------------------------------------
  # Crossbench dry run:
  # ---------------------------------------------------------------------------
  tests.append(
    input_api.Command(
      name="crossbench dry run",
      cmd=[
        input_api.python3_executable,
        str(public_root / "tools" / "presubmit" / "dry_run.py"),
      ],
      message=output_api.PresubmitError,
      kwargs={},
      python3=True,
    )
  )

  # ---------------------------------------------------------------------------
  # Run all tests:
  # ---------------------------------------------------------------------------
  results += input_api.RunTests(tests)
  return results


def TyperFilesToCheck(
  input_api: InputApi,
  on_commit: bool,
  modified_py_files: Sequence[str],
  public_root: Path | None = None,
) -> list[str]:
  from presubmit.common import IsSkippedPath

  check_root = Path(input_api.PresubmitLocalPath()).resolve()
  is_internal = public_root is not None and check_root != public_root.resolve()
  typer_files_to_check: set[str] = set()
  if (check_root / "PRESUBMIT.py").is_file():
    typer_files_to_check.add("PRESUBMIT.py")
  if on_commit:
    if is_internal:
      internal_tools = check_root / "tools"
      if internal_tools.is_dir():
        typer_files_to_check.add(str(internal_tools))
      typer_files_to_check.update(modified_py_files)
    else:
      runner_dir = check_root / "cuj" / "crossbench" / "runner"
      typer_files_to_check.add(str(runner_dir / "run.py"))
      typer_files_to_check.add(str(runner_dir / "runner"))
      typer_files_to_check.add(str(runner_dir / "tests"))
      typer_files_to_check.add(str(check_root / "tools"))
  elif modified_py_files:
    typer_files_to_check.update(modified_py_files)

  return [
    file for file in typer_files_to_check if not IsSkippedPath(input_api, file)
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
