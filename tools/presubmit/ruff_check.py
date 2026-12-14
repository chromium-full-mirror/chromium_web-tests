# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Presubmit wrapper around Ruff linting."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

if TYPE_CHECKING:
  from pathlib import Path

  from presubmit_support import InputApi, OutputApi


def GetUntrackedFiles(input_api: InputApi) -> list[str]:
  try:
    return input_api.subprocess.check_output(
      ["git", "ls-files", "--others", "--exclude-standard"],
      encoding="utf-8",
    ).splitlines()
  except input_api.subprocess.CalledProcessError:
    return []


def RunRuff(
  input_api: InputApi,
  output_api: OutputApi,
  repo_root: Path,
  on_commit: bool,
  config_path: Path | None = None,
) -> list[object]:
  ruff_cmd = [
    input_api.python3_executable,
    "-m",
    "ruff",
    "check",
  ]
  if config_path is not None:
    ruff_cmd.extend(["--config", str(config_path)])
  if not on_commit:
    ruff_cmd.extend(["--fix", "--exit-non-zero-on-fix"])
  for untracked_file in GetUntrackedFiles(input_api):
    if untracked_file.endswith(".py"):
      ruff_cmd.extend(["--extend-exclude", untracked_file])
  ruff_cmd.append(str(repo_root))

  proc = subprocess.run(ruff_cmd, check=False, capture_output=True, text=True)
  if proc.returncode == 0:
    return []
  hint = (
    "Run 'vpython3 -m ruff check --fix .' and amend your commit."
    if on_commit
    else "Some files may have been auto-fixed; please update your commit."
  )
  return [
    output_api.PresubmitError(
      f"Ruff check failed. {hint}\n{proc.stdout}\n{proc.stderr}".strip()
    )
  ]
