# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Presubmit wrapper around tools/format_files.py."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
  from collections.abc import Sequence

  from presubmit_support import InputApi, OutputApi

FORMATTED_EXTENSIONS: Final[frozenset[str]] = frozenset(
  {".hjson", ".textproto", ".pbtxt"}
)


def CheckFormattedFiles(
  input_api: InputApi,
  output_api: OutputApi,
  modified_files: Sequence[str],
  on_commit: bool,
  public_root: Path | None = None,
) -> list[object]:
  repo_root = Path(input_api.change.RepositoryRoot())
  tools_root = public_root if public_root is not None else repo_root
  target_files = [
    str(repo_root / file)
    for file in modified_files
    if Path(file).suffix in FORMATTED_EXTENSIONS
  ]
  if not target_files:
    return []

  formatter = tools_root / "tools" / "format_files.py"
  cmd = [input_api.python3_executable, str(formatter)]
  if on_commit:
    cmd.append("--check")
  cmd.extend(target_files)

  proc = subprocess.run(cmd, check=False, capture_output=True, text=True)
  if proc.returncode == 0:
    return []

  result_cls = (
    output_api.PresubmitError
    if on_commit
    else output_api.PresubmitPromptWarning
  )
  if proc.returncode == 1:
    items = [line for line in proc.stdout.splitlines() if line.strip()]
    hint = (
      "Run 'vpython3 tools/format_files.py <files>' and amend your commit."
      if on_commit
      else "Files were auto-formatted; please update your commit."
    )
    return [
      result_cls(
        "Unformatted files:",
        items=items,
        long_text=hint,
      )
    ]
  return [
    result_cls(
      "Failed to format files:",
      items=target_files,
      long_text=f"{proc.stdout}\n{proc.stderr}".strip(),
    )
  ]
