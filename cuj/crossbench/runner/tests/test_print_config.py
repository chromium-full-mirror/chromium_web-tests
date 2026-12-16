# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from __future__ import annotations

import io
import json
import shlex
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from crossbench.runner.cooldown import CooldownConfig
from runner.cli import describe_test_config, print_config
from runner.config import (
  CliConfig,
  Cuj,
  RunConfig,
  TargetPlatform,
  TracingPreset,
)
from runner.config import TestInvocationConfig as InvocationConfig
from runner.cooldown_config import CooldownPreset


class PrintConfigTestCase(unittest.TestCase):
  def setUp(self) -> None:
    tmp_dir = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
    self.addCleanup(tmp_dir.cleanup)
    self.tmp_path = Path(tmp_dir.name)
    self.test_path = self.tmp_path / "sample"
    self.test_path.mkdir()
    (self.test_path / "browser-flags.hjson").write_text(
      "{ flags: [ --enable-foo ] }", encoding="utf-8"
    )
    (self.test_path / "page-config.hjson").write_text(
      "{ pages: [] }", encoding="utf-8"
    )
    self.results_root = self.tmp_path / "results"

  def _config(
    self,
    variant: str = "",
    tracing_preset: TracingPreset | None = TracingPreset.DETAILED,
    cooldown: CooldownConfig | None = None,
  ) -> InvocationConfig:
    return InvocationConfig(
      Cuj(
        name="sample",
        variant=variant,
        path=self.test_path,
        browser_flags=self.test_path / "browser-flags.hjson",
        extensions=None,
        crossbench_args="--fast",
        page_config=self.test_path / "page-config.hjson",
        tracing_preset=tracing_preset,
        cooldown=cooldown,
      )
    )

  def _run_config(self, *configs: InvocationConfig) -> RunConfig:
    return RunConfig(
      platform=TargetPlatform.LOCAL,
      device=None,
      adb_bin=None,
      browser="/opt/chrome/chrome",
      secrets=None,
      wpr=None,
      upload=False,
      results_root=self.results_root,
      tag=None,
      debug=False,
      dry_run=False,
      no_symlinks=True,
      list_tests=False,
      tests=list(configs),
      print_config=True,
    )

  def _command(self, text: str) -> list[str]:
    return shlex.split(text.split("--- Crossbench command\n")[1])

  def test_describe(self) -> None:
    config = self._config()
    with mock.patch("os.name", "posix"):
      text = describe_test_config(config, self._run_config(config))
    out_dir = self.results_root / "sample"
    browser_config = out_dir / "browser-config.json"
    probe_config = out_dir / "probe-config.json"
    self.assertIn(f"--- Browser config: {browser_config}", text)
    self.assertIn(f"--- Probe config: {probe_config}", text)
    self.assertIn(
      f"--- Page config: {self.test_path / 'page-config.hjson'}", text
    )
    self.assertIn("{ pages: [] }", text)
    self.assertIn(
      f"--- Browser flags: {self.test_path / 'browser-flags.hjson'}", text
    )
    self.assertIn("--enable-foo", text)
    self.assertIn(
      "/opt/chrome/chrome",
      json.loads(browser_config.read_text(encoding="utf-8"))["browsers"],
    )
    names = [
      probe["name"]
      for probe in json.loads(probe_config.read_text(encoding="utf-8"))[
        "probes"
      ]
    ]
    self.assertIn("perfetto", names)
    # The command line is the one a run would use, with the written files.
    command = self._command(text)
    self.assertTrue(command[1].endswith("cb.py"))
    self.assertEqual(command[2], "loading")
    for flag, value in (
      ("--browser-config", browser_config),
      ("--probe-config", probe_config),
      ("--out-dir", out_dir / "results"),
    ):
      self.assertEqual(command[command.index(flag) + 1], str(value))
    self.assertIn("--fast", command)

  def test_no_tracing_preset(self) -> None:
    config = self._config(tracing_preset=None)
    text = describe_test_config(config, self._run_config(config))
    self.assertIn(
      "--- Probe config: none (Crossbench uses the benchmark's default probes)",
      text,
    )
    self.assertNotIn("--probe-config", self._command(text))

  def test_no_tracing(self) -> None:
    config = self._config(tracing_preset=TracingPreset.NO_TRACING)
    describe_test_config(config, self._run_config(config))
    probe_config = self.results_root / "sample" / "probe-config.json"
    names = [
      probe["name"]
      for probe in json.loads(probe_config.read_text(encoding="utf-8"))[
        "probes"
      ]
    ]
    self.assertEqual(names, ["screenshot", "dump_html"])

  def test_inline_page_config(self) -> None:
    config = InvocationConfig(
      self._config().test, page_config={"pages": ["about:blank"]}
    )
    text = describe_test_config(config, self._run_config(config))
    self.assertIn("--- Page config: inline", text)
    self.assertIn("about:blank", text)

  def test_print_every_variant(self) -> None:
    configs = (self._config(), self._config("mobile"))
    stdout = io.StringIO()
    with redirect_stdout(stdout):
      code = print_config(self._run_config(*configs))
    self.assertEqual(code, 0)
    self.assertIn("=== sample\n", stdout.getvalue())
    self.assertIn("=== sample_mobile\n", stdout.getvalue())
    self.assertTrue(
      (self.results_root / "sample_mobile" / "browser-config.json").is_file()
    )

  def test_print_config_includes_cooldown_config(self) -> None:
    steady = CooldownPreset.STEADY_STATE.to_cooldown_config()
    config = self._config(cooldown=steady)
    with mock.patch("os.name", "posix"), mock.patch("sys.platform", "linux"):
      text = describe_test_config(config, self._run_config(config))
    command = self._command(text)
    idx = command.index("--cooldown-config")
    self.assertEqual(CooldownConfig.parse(command[idx + 1]), steady)


class PrintConfigFlagTestCase(unittest.TestCase):
  def test_flag(self) -> None:
    cli_config = CliConfig.from_cmdline(["--print-config", "--tests", "open"])
    self.assertTrue(cli_config.print_config)
    self.assertFalse(CliConfig.from_cmdline([]).print_config)

  def test_flag_errors(self) -> None:
    for argv in (
      ["--print-config"],
      ["--print-config", "--tests", "open", "--list"],
      ["--print-config", "--tests", "open", "--upload"],
    ):
      with self.subTest(argv=argv):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
          CliConfig.from_cmdline(argv)


if __name__ == "__main__":
  unittest.main()
