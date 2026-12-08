#!/usr/bin/env vpython3

# Copyright 2025 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import argparse
import logging
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from immutabledict import immutabledict

if TYPE_CHECKING:
  from collections.abc import Callable, Sequence

WEB_TESTS_ROOT = Path(__file__).resolve().parent.parent
CROSSBENCH_THIRD_PARTY = WEB_TESTS_ROOT / "third_party" / "crossbench" / "third_party"
NODE_BASE = CROSSBENCH_THIRD_PARTY / "node"
NODE_BIN = (
    NODE_BASE / "node.exe"
    if sys.platform == "win32"
    else NODE_BASE / "bin" / "node"
)
HJSON_JS_BIN = CROSSBENCH_THIRD_PARTY / "hjson_js" / "bin" / "hjson"
CIPD_TXTPBFMT_BIN = WEB_TESTS_ROOT / "third_party" / "txtpbfmt" / "txtpbfmt"

EXIT_OK = 0
EXIT_UNFORMATTED = 1
EXIT_ERROR = 2


def get_txtpbfmt() -> Path:
  if CIPD_TXTPBFMT_BIN.is_file():
    return CIPD_TXTPBFMT_BIN
  if system_bin := shutil.which("txtpbfmt"):
    return Path(system_bin)
  raise FileNotFoundError(
      f"txtpbfmt not found at {CIPD_TXTPBFMT_BIN} or in PATH. "
      "Run 'gclient sync' on Linux, or install txtpbfmt on PATH."
  )


def format_textproto_contents(textproto_file: Path) -> str:
  txtpbfmt_bin = get_txtpbfmt()
  with tempfile.TemporaryDirectory() as tmp_dir:
    tmp_file = Path(tmp_dir) / textproto_file.name
    shutil.copyfile(textproto_file, tmp_file)
    subprocess.run(
        [str(txtpbfmt_bin), str(tmp_file)],
        check=True,
        capture_output=True,
        text=True,
    )
    return tmp_file.read_text(encoding="utf-8")


def format_hjson_contents(hjson_file: Path) -> str:
  return subprocess.run(
      [
          str(NODE_BIN),
          str(HJSON_JS_BIN),
          "-rt",
          "-sl",
          "-nocol",
          "-cond=0",
          str(hjson_file),
      ],
      check=True,
      capture_output=True,
      text=True,
  ).stdout


# TODO(b/594596782): Add standalone PerfettoSQL formatting once available
# without pulling full third_party/perfetto.
FORMATTERS: immutabledict[str, Callable[[Path], str]] = immutabledict({
    ".hjson": format_hjson_contents,
    ".textproto": format_textproto_contents,
    ".pbtxt": format_textproto_contents,
})


def format_files(files: Sequence[str], check_only: bool = False) -> int:
  unformatted: list[Path] = []
  had_error = False

  for file in files:
    full_path = Path(file).resolve()
    if full_path.suffix not in FORMATTERS:
      logging.warning("No formatter for file: %s", full_path)
      continue

    logging.info("%s: %s", "Checking" if check_only else "Formatting", full_path)
    try:
      original_contents = full_path.read_text(encoding="utf-8")
      formatted_contents = FORMATTERS[full_path.suffix](full_path)
    except (FileNotFoundError, OSError, subprocess.CalledProcessError) as e:
      detail = e.stderr if isinstance(e, subprocess.CalledProcessError) else str(e)
      logging.error("Failed to format file (%s): %s", full_path, detail)
      had_error = True
      continue

    if original_contents != formatted_contents:
      unformatted.append(full_path)
      if not check_only:
        full_path.write_text(formatted_contents, encoding="utf-8")

  if had_error:
    return EXIT_ERROR
  if unformatted:
    for path in unformatted:
      print(path)
    return EXIT_UNFORMATTED
  return EXIT_OK


def main(argv: Sequence[str]) -> int:
  parser = argparse.ArgumentParser(
      description="Format supported web-tests config files."
  )
  parser.add_argument(
      "--check",
      action="store_true",
      help="Check formatting without modifying files in place.",
  )
  parser.add_argument("files", nargs="*", help="Files to format.")
  args = parser.parse_args(argv)
  return format_files(args.files, check_only=args.check)


if __name__ == "__main__":
  logging.getLogger().setLevel(logging.INFO)
  sys.exit(main(sys.argv[1:]))
