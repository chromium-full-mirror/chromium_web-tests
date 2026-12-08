# Copyright 2025 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from __future__ import annotations

import codecs
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
import urllib
from collections.abc import Mapping
from datetime import datetime as dt
from datetime import timezone
from pathlib import Path
from typing import Any

from crossbench import hjson as cb_hjson
from crossbench.action_runner.config import (
    ActionRunnerConfig,
    VirtualDeviceConfig,
)
from crossbench.helper.cwd import change_cwd

from runner.config import (
    RunConfig,
    TargetPlatform,
    TestInvocationState,
    TestStatus,
)
from runner.logging import DirectLogCapture, LogCapture, NullLogCapture
from runner.paths import WEB_TESTS_ROOT
from runner.probe_config import write_probe_config

_MAX_ERROR_LOG_CHARS = 4000


class CrlfNormalizer:
  """Converts "\\r\\n" to "\\n" in a stream of text chunks.

  On Windows the child process writes "\\r\\n" line endings, which LogCapture
  would treat as an overwritten transient status line. A trailing "\\r" is
  held back until the next chunk shows whether it starts a "\\r\\n" pair.
  """

  def __init__(self, enabled: bool) -> None:
    self._enabled = enabled
    self._pending_cr = False

  def feed(self, text: str) -> str:
    if not self._enabled:
      return text
    if self._pending_cr:
      text = "\r" + text
    self._pending_cr = text.endswith("\r")
    if self._pending_cr:
      text = text[:-1]
    return text.replace("\r\n", "\n")

  def flush(self) -> str:
    if self._pending_cr:
      self._pending_cr = False
      return "\r"
    return ""


def execute_crossbench(
    cb_benchmark_name: str,
    probe_config_file: Path | None,
    browser_config: str,
    additional_crossbench_args: str,
    debug: bool,
    dry_run: bool,
    no_symlinks: bool,
    results_path: Path,
    log_buffer: LogCapture | DirectLogCapture | NullLogCapture,
    platform: TargetPlatform | None = None,
    playback: str | None = None,
    page_config_file: Path | None = None,
    inline_page_config: Mapping[str, Any] | None = None,
    record_video: bool = False,
    bypass_oobe: bool = True,
    clear_browser_cache: bool = True,
    secrets_file: Path | None = None,
    setup_delay: str | None = None,
    startup_delay: str | None = None,
    stories: str | None = None,
    wpr_path: str | None = None,
    virtual_devices: tuple[VirtualDeviceConfig, ...] = (),
) -> None:
  # Close the browser config file before handing it to crossbench and delete
  # it explicitly afterwards: on Windows a delete-on-close NamedTemporaryFile
  # cannot be opened by another process.
  with tempfile.NamedTemporaryFile(
      suffix=".json", delete=False) as browser_config_file:
    browser_config_file.write(browser_config.encode("utf-8"))

  try:
    crossbench_args: list[str] = []

    crossbench_args.append(cb_benchmark_name)

    crossbench_args.append("--out-dir")
    crossbench_args.append(str(results_path))

    if inline_page_config:
      crossbench_args.append("--page-config")
      crossbench_args.append(json.dumps(dict(inline_page_config)))
    elif page_config_file:
      crossbench_args.append("--page-config")
      crossbench_args.append(str(page_config_file))

    if probe_config_file:
      crossbench_args.append("--probe-config")
      crossbench_args.append(str(probe_config_file))

    if platform == TargetPlatform.ANDROID:
      crossbench_args.append("--probe")
      crossbench_args.append("logcat")
      crossbench_args.append("--env")
      crossbench_args.append("{audio_muted:true}")

    if record_video:
      video_opts = ("generate_timestrip:false,merge_runs:false,"
                    "max_height:480,bit_rate:1000000,time_limit:0")
      if platform == TargetPlatform.ANDROID:
        video_opts += ",codec_name:'c2.android.avc.encoder'"
      crossbench_args.append("--probe")
      crossbench_args.append(f"video:{{{video_opts}}}")

    crossbench_args.append("--browser-config")
    crossbench_args.append(str(browser_config_file.name))

    crossbench_args.append("--viewport=maximized")

    extra_cb_args = shlex.split(additional_crossbench_args)

    if virtual_devices:
      crossbench_args.append("--action-runner-config")
      crossbench_args.append(
          json.dumps(
              ActionRunnerConfig(virtual_devices=virtual_devices).to_json()))

    if not clear_browser_cache and not any(
        arg.startswith((
            "--keep-browser-cache",
            "--no-clear-browser-cache",
            "--clear-browser-cache",
        )) for arg in extra_cb_args):
      crossbench_args.append("--keep-browser-cache")

    if platform == TargetPlatform.ANDROID and not bypass_oobe:
      if not any(
          arg.startswith(("--start-browser", "--no-start-browser"))
          for arg in extra_cb_args):
        crossbench_args.append("--no-start-browser")
        if not any(
            arg.startswith(("--no-splash", "--nosplash", "--splash"))
            for arg in extra_cb_args):
          crossbench_args.append("--no-splash")

    if secrets_file:
      crossbench_args.append("--secrets")
      crossbench_args.append(str(secrets_file))

    if playback:
      crossbench_args.append("--playback")
      crossbench_args.append(playback)

    if setup_delay:
      crossbench_args.append("--setup-delay")
      crossbench_args.append(str(setup_delay))

    if startup_delay:
      crossbench_args.append("--startup-delay")
      crossbench_args.append(str(startup_delay))

    if stories:
      crossbench_args.append("--stories")
      crossbench_args.append(str(stories))

    if debug:
      crossbench_args.append("--debug")

    if dry_run:
      crossbench_args.append("--dry-run")
      crossbench_args.append("--env-validation")
      crossbench_args.append("skip")
    else:
      crossbench_args.append("--env-validation")
      crossbench_args.append("warn")

    if platform in (None, TargetPlatform.LOCAL):
      # DownloadsProbe only supports Android and ChromeOS.
      crossbench_args.append("--no-probe=downloads")

    if os.name == "nt" and not no_symlinks:
      log_buffer.write("WARNING: Symlinks are not supported on Windows, "
                       "passing --no-symlinks to crossbench.\n")
      no_symlinks = True
    if no_symlinks:
      crossbench_args.append("--no-symlinks")

    crossbench_args.append("--throw")

    skip_next = False
    for arg in extra_cb_args:
      if skip_next:
        skip_next = False
        continue
      # Thermal cooldown thresholds are only supported on Android.
      if platform != TargetPlatform.ANDROID:
        if arg == "--cool-down-threshold":
          skip_next = True
          continue
        if arg.startswith("--cool-down-threshold="):
          continue
      crossbench_args.append(arg)

    # The command-line value of wpr takes precedence over any --wpr from cb-args
    if wpr_path:
      crossbench_args.append("--wpr")
      crossbench_args.append(wpr_path)

    log_buffer.write(f"Running crossbench with args: {crossbench_args}\n")

    cb_script = WEB_TESTS_ROOT / "third_party" / "crossbench" / "cb.py"
    cmd = [sys.executable, str(cb_script)] + crossbench_args

    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    # Windows pipes default to the ANSI code page (e.g. cp1252), which cannot
    # encode crossbench's banner and fails the run.
    env["PYTHONIOENCODING"] = "utf-8"
    if (isinstance(log_buffer, LogCapture) or
        sys.stdout.isatty()) and not env.get("NO_COLOR"):
      env.setdefault("FORCE_COLOR", "1")

    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    newlines = CrlfNormalizer(enabled=os.name == "nt")
    log_file_tmp = results_path.with_name(results_path.name +
                                          "_raw_crossbench_logs.txt")
    with (
        log_file_tmp.open("w", encoding="utf-8", newline="") as raw_log_file,
        subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
        ) as process,
    ):
      if isinstance(process.stdout, io.BufferedReader):
        while data := process.stdout.read1(4096):
          chunk = newlines.feed(decoder.decode(data, final=False))
          if chunk:
            log_buffer.write(chunk)
            raw_log_file.write(chunk)
        tail = newlines.feed(decoder.decode(b"", final=True)) + newlines.flush()
        if tail:
          log_buffer.write(tail)
          raw_log_file.write(tail)
      returncode = process.wait()

    # Close raw_log_file before moving it: on Windows, an open file handle
    # prevents renaming/replacing the file (WinError 32).
    results_path.mkdir(parents=True, exist_ok=True)
    log_file_tmp.replace(results_path / "raw_crossbench_logs.txt")

    if returncode != 0:
      raise RuntimeError(f"Crossbench failed with exit code {returncode}")
  finally:
    Path(browser_config_file.name).unlink(missing_ok=True)


def get_android_browser_config(
    run_config: RunConfig,
    browser_flags_file: Path,
    extensions: Any,
    bypass_oobe: bool = True,
    clear_browser_cache: bool = True,
) -> dict[str, Any]:
  # Default to normal chrome for android
  browser_string = "chrome"

  if run_config.browser:
    browser_string = run_config.browser

  driver_config: dict[str, Any] = {
      "type": "adb",
      "device_id": run_config.device,
      "settings": {
          "bypass_oobe": bypass_oobe,
      },
  }
  if run_config.adb_bin:
    driver_config["adb_bin"] = str(run_config.adb_bin)

  return {
      "flags": str(browser_flags_file),
      "browsers": {
          browser_string: {
              "browser": browser_string,
              "flags": ["flags"],
              "extensions": extensions,
              "clear_cache": clear_browser_cache,
              "driver": driver_config
          }
      }
  }


def get_chromeos_browser_config(
    run_config: RunConfig,
    browser_flags_file: Path,
    extensions: Any,
    clear_browser_cache: bool = True,
) -> dict[str, Any]:
  # Default to normal chrome for ChromeOS
  browser_string = "/opt/google/chrome/chrome"

  if run_config.browser:
    browser_string = run_config.browser

  ssh_info = urllib.parse.urlparse(f"ssh://{run_config.device}")

  return {
      "flags": str(browser_flags_file),
      "browsers": {
          browser_string: {
              "browser": browser_string,
              "flags": ["flags"],
              "extensions": extensions,
              "clear_cache": clear_browser_cache,
              "driver": {
                  "type": "chromeos-ssh",
                  "settings": {
                      "host": ssh_info.hostname,
                      "ssh_port": ssh_info.port if ssh_info.port else 22,
                      "ssh_user": "root",
                  }
              }
          }
      }
  }


def get_local_browser_config(
    run_config: RunConfig,
    browser_flags_file: Path,
    extensions: Any,
    clear_browser_cache: bool = True,
) -> dict[str, Any]:

  # Default to normal chrome for local (Linux, macOS and Windows)
  browser_string = "chrome"

  if run_config.browser:
    browser_string = run_config.browser

  return {
      "flags": str(browser_flags_file),
      "browsers": {
          browser_string: {
              "browser": browser_string,
              "flags": ["flags"],
              "extensions": extensions,
              "clear_cache": clear_browser_cache,
          }
      }
  }


def get_browser_config(
    run_config: RunConfig,
    browser_flags_file: Path,
    extensions: Any,
    bypass_oobe: bool = True,
    clear_browser_cache: bool = True,
) -> str:
  # TODO support different chrome versions (i.e. dev/beta)

  if run_config.platform == TargetPlatform.ANDROID:
    config_dict = get_android_browser_config(
        run_config,
        browser_flags_file,
        extensions,
        bypass_oobe=bypass_oobe,
        clear_browser_cache=clear_browser_cache,
    )
  elif run_config.platform == TargetPlatform.CHROME_OS:
    config_dict = get_chromeos_browser_config(
        run_config,
        browser_flags_file,
        extensions,
        clear_browser_cache=clear_browser_cache,
    )
  elif run_config.platform == TargetPlatform.LOCAL:
    config_dict = get_local_browser_config(
        run_config,
        browser_flags_file,
        extensions,
        clear_browser_cache=clear_browser_cache,
    )
  else:
    raise ValueError(f"Unsupported platform type: {run_config.platform}")

  if run_config.variations_seed:
    # Crossbench pushes the seed to remote devices.
    for browser in config_dict["browsers"].values():
      browser["flags"] += [
          f"--variations-test-seed-path={run_config.variations_seed}",
          "--accept-empty-variations-seed-signature",
      ]

  return json.dumps(config_dict)


def load_extensions(extension_config_file: Path | None) -> Any:
  if not extension_config_file:
    return None

  with extension_config_file.open(encoding="utf-8") as f:
    extensions = cb_hjson.load_unique_keys(f)
  # Allow exentions config files to be a reference to another file.
  if isinstance(extensions, str):
    with change_cwd(extension_config_file.parent):
      extensions = load_extensions(Path(extensions))
  return extensions


def _read_failure_log_tail(fail_dir: Path | None) -> str | None:
  if fail_dir is None:
    return None
  log_path = fail_dir / "raw_crossbench_logs.txt"
  if not log_path.is_file():
    return None
  text = log_path.read_text(encoding="utf-8", errors="replace").strip()
  return text[-_MAX_ERROR_LOG_CHARS:] if text else None


def run_test(
    inv_state: TestInvocationState,
    run_config: RunConfig,
    log_buffer: LogCapture | DirectLogCapture | NullLogCapture,
) -> bool:
  started_mono = time.monotonic()
  inv_state.status = TestStatus.RUNNING
  inv_state.start_time = dt.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
  inv_state.duration_sec = None
  inv_state.error_message = None
  inv_state.error_trace = None
  inv_state.successes = 0
  inv_state.failures = 0
  inv_state.total_failures = 0

  consecutive_failures = 0
  last_fail_dir: Path | None = None
  last_exception: Exception | None = None

  test_results_root = run_config.results_root / inv_state.config.test.full_name

  success_path = test_results_root / "pass"
  success_path.mkdir(parents=True, exist_ok=True)
  fail_path = test_results_root / "fail"
  fail_path.mkdir(parents=True, exist_ok=True)

  with change_cwd(inv_state.config.test.path):
    extensions = load_extensions(inv_state.config.test.extensions)
    browser_config = get_browser_config(
        run_config,
        inv_state.config.test.browser_flags,
        extensions,
        bypass_oobe=inv_state.config.bypass_oobe,
        clear_browser_cache=inv_state.config.clear_browser_cache,
    )

    while True:
      # Include microseconds so that quick retries within the same second
      # do not reuse an existing output directory.
      timestamp = dt.now().strftime("%Y-%m-%d_%H%M%S_%f")
      current_results_path: Path = test_results_root / timestamp

      full_name = inv_state.config.test.full_name
      log_buffer.write(f"Executing crossbench for Test: {full_name}\n")

      probe_config_file = inv_state.config.test.probe_config
      if inv_state.config.test.tracing_preset:
        # Kept next to the results as a record of the probes used.
        probe_config_file = write_probe_config(
            inv_state.config.test, run_config.platform,
            test_results_root / f"{timestamp}_probe-config.json")

      try:
        execute_crossbench(
            cb_benchmark_name=inv_state.config.test.crossbench_command,
            probe_config_file=probe_config_file,
            browser_config=browser_config,
            additional_crossbench_args=inv_state.config.test.crossbench_args,
            debug=run_config.debug,
            dry_run=run_config.dry_run,
            no_symlinks=run_config.no_symlinks,
            results_path=current_results_path,
            platform=run_config.platform,
            playback=inv_state.config.playback,
            page_config_file=inv_state.config.test.page_config,
            inline_page_config=inv_state.config.page_config,
            record_video=inv_state.config.record_video,
            bypass_oobe=inv_state.config.bypass_oobe,
            clear_browser_cache=inv_state.config.clear_browser_cache,
            setup_delay=inv_state.config.setup_delay,
            startup_delay=inv_state.config.startup_delay,
            stories=inv_state.config.stories,
            secrets_file=run_config.secrets,
            wpr_path=run_config.wpr,
            virtual_devices=inv_state.config.test.virtual_devices,
            log_buffer=log_buffer,
        )
        if current_results_path.is_dir():
          success_results_dest = success_path / timestamp
          current_results_path.replace(success_results_dest)
          current_results_path = success_results_dest
        inv_state.successes += 1
        consecutive_failures = 0
      # pylint: disable=broad-exception-caught
      except Exception as e:
        last_exception = e
        log_buffer.write(f"Crossbench invocation for Test: {full_name} "
                         f"failed\nFailure exception: {e}\n")
        inv_state.failures = consecutive_failures + 1
        inv_state.total_failures += 1
        consecutive_failures += 1
        try:
          fail_results_dest = fail_path / timestamp
          current_results_path.replace(fail_results_dest)
          current_results_path = fail_results_dest
          last_fail_dir = fail_results_dest
        except Exception:
          if current_results_path.is_dir():
            last_fail_dir = current_results_path

      log_buffer.write(f"Web tests results: {current_results_path}\n")

      if (inv_state.config.max_consecutive_failures and
          consecutive_failures >= inv_state.config.max_consecutive_failures):
        break

      if (not inv_state.config.min_successes or
          inv_state.successes >= inv_state.config.min_successes):
        break

  passed = inv_state.successes >= (inv_state.config.min_successes or 1)
  inv_state.duration_sec = time.monotonic() - started_mono
  if passed:
    inv_state.status = TestStatus.PASS
  else:
    inv_state.status = TestStatus.FAIL
    inv_state.error_message = (
        str(last_exception) if last_exception else "Crossbench test failed")
    inv_state.error_trace = _read_failure_log_tail(last_fail_dir)
  return passed
