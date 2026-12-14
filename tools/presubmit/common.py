# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Shared path filtering and tool-discovery helpers for PRESUBMIT.py."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
  from presubmit_support import InputApi

SOURCE_SKIP_RE: Final[tuple[str, ...]] = (
  r"^buildtools/.*",
  r"^internal/.*",
  r"^third_party/.*",
)

_SKIP_GLOBS: Final[tuple[str, ...]] = (
  "*buildtools/*",
  "internal/*",
  "*third_party/*",
)


def IsSkippedPath(input_api: InputApi, file_path: str) -> bool:
  return any(
    input_api.fnmatch.fnmatch(file_path, pattern) for pattern in _SKIP_GLOBS
  )


def GetNodeExecutable(
  input_api: InputApi,
  public_root: Path | None = None,
) -> str:
  base = (
    public_root
    if public_root is not None
    else Path(input_api.change.RepositoryRoot())
  )
  node_base = base / "third_party" / "crossbench" / "third_party" / "node"
  if input_api.platform == "win32":
    return str(node_base / "node.exe")
  return str(node_base / "bin" / "node")


def ModifiedFiles(input_api: InputApi, filename_pattern: str) -> list[str]:
  files_to_check: list[str] = []
  for affected_file in input_api.AffectedFiles():
    file_path = affected_file.AbsoluteLocalPath()
    if not input_api.fnmatch.fnmatch(file_path, filename_pattern):
      continue
    if not input_api.os_path.isfile(file_path):
      continue
    rel_path = input_api.os_path.relpath(
      file_path, input_api.PresubmitLocalPath()
    )
    if IsSkippedPath(input_api, rel_path):
      continue
    files_to_check.append(rel_path)
  return files_to_check
