#!/usr/bin/env python3
# Copyright 2025 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from __future__ import annotations

import functools
import importlib.util
import platform
import subprocess
from pathlib import Path
from typing import Any

USE_PYTHON3 = True

SOURCE_SKIP_RE = [r"^buildtools/.*", r"^third_party/.*"]


def GlobalSkipChecks(input_api, file_path: str):
  if input_api.fnmatch.fnmatch(file_path, "*buildtools/*"):
    return True
  if input_api.fnmatch.fnmatch(file_path, "*third_party/*"):
    return True
  return False


def GetNodeExecutable(input_api) -> str:
  node_base = (
      Path(input_api.change.RepositoryRoot()) / "third_party" / "crossbench" /
      "third_party" / "node")
  if input_api.platform == "win32":
    return str(node_base / "node.exe")
  return str(node_base / "bin" / "node")


FORMATTED_EXTENSIONS = frozenset({".hjson", ".textproto", ".pbtxt"})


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


def CheckChange(input_api, output_api, on_commit: bool):
  repo_root = Path(input_api.PresubmitLocalPath())

  tests = []
  results = []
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
  extra_license_files = [
      r".+\.hjson$",
      r".+\.sql$",
      r".+\.css$",
      r".+\.html$",
  ]
  results += input_api.canned_checks.CheckLicense(
      input_api,
      output_api,
      source_file_filter=lambda x: input_api.FilterSourceFile(
          x,
          files_to_check=extra_license_files,
          files_to_skip=SOURCE_SKIP_RE,
      ))

  # ---------------------------------------------------------------------------
  # Skills:
  # ---------------------------------------------------------------------------
  results += input_api.canned_checks.CheckSkillFiles(input_api, output_api)

  # ---------------------------------------------------------------------------
  # Pylint:
  # ---------------------------------------------------------------------------
  tests += input_api.canned_checks.GetPylint(
      input_api,
      output_api,
      files_to_check=[r"^[^\.]+\.py$"],
      files_to_skip=SOURCE_SKIP_RE,
      pylintrc=".pylintrc",
      version="3.2")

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
  modified_js_files: list[str] | None = ModifiedFiles(
      input_api, filename_pattern="*.js")
  for js_file in (modified_js_files or []):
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
              str(repo_root / "tools" / "format_files_test.py"),
          ],
          message=output_api.PresubmitError,
          kwargs={},
          python3=True,
      ))

  # ---------------------------------------------------------------------------
  # Sort Python imports (ruff I):
  # ---------------------------------------------------------------------------
  SortImports(input_api, output_api, results, modified_py_files, on_commit)

  # ---------------------------------------------------------------------------
  # Format all supported files:
  # ---------------------------------------------------------------------------
  FormatFiles(
      input_api,
      output_api,
      results,
      ModifiedFiles(input_api, filename_pattern="*"),
      on_commit,
  )

  # ---------------------------------------------------------------------------
  # Cached runner unit tests:
  # ---------------------------------------------------------------------------
  tests.append(
      input_api.Command(
          name="cached-runner unit tests",
          cmd=[
              input_api.python3_executable,
              "-m",
              "pytest",
              str(
                  Path(input_api.change.RepositoryRoot()) / "tools" /
                  "cached_runner_test.py"),
          ],
          message=output_api.PresubmitError,
          kwargs={},
          python3=True,
      ))

  # ---------------------------------------------------------------------------
  # crossbench:
  # ---------------------------------------------------------------------------
  runner_path = str(
      Path(input_api.change.RepositoryRoot()) / "cuj" / "crossbench" /
      "runner" / "run.py")
  tests.append(
      input_api.Command(
          name="crossbench dry run",
          cmd=[
              input_api.python3_executable,
              runner_path,
              "--platform=local",
              "--dry-run",
              "--out-dir",
              "/tmp",
              # TODO(b/531933642): Loadline and Web power are incompatible with
              # --dry-run, as they run with multiple browser sessions.
              # alice has no page-config.hjson and requires --page-config.
              "--tests",
              "^(?!.*loadline|web-power|alice).*$"
          ],
          message=output_api.PresubmitError,
          kwargs={},
          python3=True,
      ))

  # ---------------------------------------------------------------------------
  # Run all test
  # ---------------------------------------------------------------------------
  results += input_api.RunTests(tests)
  return results


def ModifiedFiles(input_api, filename_pattern: str) -> list[str]:
  files = [file.AbsoluteLocalPath() for file in input_api.AffectedFiles()]
  files_to_check = []
  for file_path in files:
    if not input_api.fnmatch.fnmatch(file_path, filename_pattern):
      continue
    if not input_api.os_path.isfile(file_path):
      continue
    rel_path = input_api.os_path.relpath(file_path,
                                         input_api.PresubmitLocalPath())
    if GlobalSkipChecks(input_api, rel_path):
      continue
    files_to_check.append(rel_path)
  return files_to_check


def TyperFilesToCheck(input_api, on_commit: bool,
                      modified_py_files: list[str] | None) -> list[str]:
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

  result = []
  for file in typer_files_to_check:
    if GlobalSkipChecks(input_api, file):
      continue
    result.append(file)
  return result


def SortImports(input_api, output_api, results, modified_py_files,
                on_commit: bool):
  if not modified_py_files:
    return
  repo_root = Path(input_api.change.RepositoryRoot())
  full_paths = [str(repo_root / py_file) for py_file in modified_py_files]
  cmd = [
      input_api.python3_executable,
      "-m",
      "ruff",
      "check",
      "--select=I",
      "--line-length=80",
  ]
  if not on_commit:
    cmd.extend(["--fix", "--exit-non-zero-on-fix"])
  cmd.extend(full_paths)

  proc = subprocess.run(cmd, check=False, capture_output=True, text=True)
  if proc.returncode != 0:
    result_cls = (
        output_api.PresubmitError
        if on_commit else output_api.PresubmitPromptWarning)
    hint = (
        "Run 'vpython3 -m ruff check --select=I --line-length=80 --fix' "
        "and amend your commit." if on_commit else
        "Files were auto-fixed; please update your commit.")
    results.append(
        result_cls(
            "Unsorted python imports detected:",
            long_text=f"{proc.stdout}\n{proc.stderr}\n{hint}".strip(),
        ))


def FormatFiles(input_api, output_api, results, modified_files,
                on_commit: bool):
  repo_root = Path(input_api.change.RepositoryRoot())
  target_files = [
      str(repo_root / file)
      for file in (modified_files or [])
      if Path(file).suffix in FORMATTED_EXTENSIONS
  ]
  if not target_files:
    return

  formatter = repo_root / "tools" / "format_files.py"
  cmd = [input_api.python3_executable, str(formatter)]
  if on_commit:
    cmd.append("--check")
  cmd.extend(target_files)

  proc = subprocess.run(cmd, check=False, capture_output=True, text=True)
  if proc.returncode == 0:
    return

  result_cls = (
      output_api.PresubmitError
      if on_commit else output_api.PresubmitPromptWarning)
  if proc.returncode == 1:
    items = [line for line in proc.stdout.splitlines() if line.strip()]
    hint = (
        "Run 'vpython3 tools/format_files.py <files>' and amend your commit."
        if on_commit else
        "Files were auto-formatted; please update your commit.")
    results.append(
        result_cls(
            "Unformatted files:",
            items=items,
            long_text=hint,
        ))
  else:
    results.append(
        result_cls(
            "Failed to format files:",
            items=target_files,
            long_text=f"{proc.stdout}\n{proc.stderr}".strip(),
        ))


def CheckChangeOnUpload(input_api, output_api):
  return CheckChange(input_api, output_api, on_commit=False)


def CheckChangeOnCommit(input_api, output_api):
  return CheckChange(input_api, output_api, on_commit=True)
