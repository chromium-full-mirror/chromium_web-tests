# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from __future__ import annotations

import argparse
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from crossbench.cli.config.driver import DriverConfig
from crossbench.cli.config.driver_type import BrowserDriverType
from runner import runner as runner_module
from runner.config import CliConfig, Cuj, RunConfig
from runner.config import TestInvocationConfig as InvocationConfig
from runner.logging import LogCapture


def _crossbench_args(
  driver_type: BrowserDriverType,
  results_path: Path,
  log_buffer: LogCapture,
  crossbench_args: str = "",
  no_symlinks: bool = False,
) -> list[str]:
  config = InvocationConfig(
    Cuj(
      name="sample",
      variant="",
      path=results_path.parent,
      browser_flags=results_path.parent / "browser-flags.hjson",
      extensions=None,
      crossbench_args=crossbench_args,
    )
  )
  with mock.patch.object(DriverConfig, "validate"):
    driver = DriverConfig(driver_type)
  run_config = RunConfig(
    driver=driver,
    browser=None,
    secrets=None,
    upload=False,
    results_root=results_path.parent,
    tag=None,
    debug=False,
    dry_run=True,
    no_symlinks=no_symlinks,
    list_tests=False,
    tests=[config],
  )
  return runner_module.build_crossbench_args(
    config,
    run_config,
    probe_config_file=None,
    browser_config_file=results_path.parent / "browser-config.json",
    results_path=results_path,
    log_buffer=log_buffer,
  )


class LocalDriverTestCase(unittest.TestCase):
  def test_local_is_default(self) -> None:
    cli_config = CliConfig.from_cmdline([])
    self.assertEqual(
      cli_config.driver.driver_type, BrowserDriverType.WEB_DRIVER
    )

  def test_device_parsing_uses_crossbench_driver_config(self) -> None:
    adb_tcp = CliConfig.from_cmdline(["192.168.0.5:5555"])
    self.assertEqual(adb_tcp.driver.driver_type, BrowserDriverType.ANDROID)
    self.assertEqual(adb_tcp.driver.device_id, "192.168.0.5:5555")

    with mock.patch.object(DriverConfig, "validate"):
      adb_cfg = CliConfig.from_cmdline(["adb"])
      cros_cfg = CliConfig.from_cmdline(["cros:my-dut:2222"])
    self.assertEqual(adb_cfg.driver.driver_type, BrowserDriverType.ANDROID)
    self.assertEqual(
      cros_cfg.driver.driver_type, BrowserDriverType.CHROMEOS_SSH
    )
    assert cros_cfg.driver.settings is not None
    self.assertEqual(cros_cfg.driver.settings["host"], "my-dut")
    self.assertEqual(cros_cfg.driver.settings["ssh_port"], 2222)

  def test_unsupported_driver_types_rejected(self) -> None:
    for arg in ("ios", "ssh:my-host", "cdp:192.168.0.5:5555", "applescript"):
      with self.subTest(arg=arg):
        stderr = io.StringIO()
        with (
          mock.patch.object(DriverConfig, "validate"),
          mock.patch("sys.stderr", stderr),
          self.assertRaises(SystemExit),
        ):
          CliConfig.from_cmdline([arg])
        self.assertIn("Unsupported driver type", stderr.getvalue())
        self.assertIn("cros:", stderr.getvalue())

  def test_unknown_device_suggests_cros_prefix(self) -> None:
    stderr = io.StringIO()
    with (
      mock.patch("crossbench.cli.config.driver.adb_devices", return_value={}),
      mock.patch("sys.stderr", stderr),
      self.assertRaises(SystemExit),
    ):
      CliConfig.from_cmdline(["my-dut"])
    self.assertIn("cros:", stderr.getvalue())

  def test_list_suppresses_local_warning(self) -> None:
    for argv in (["--list"], ["adb", "--list"]):
      with self.subTest(argv=argv):
        with mock.patch("runner.config.logging.warning") as mock_warn:
          cli_config = CliConfig.from_cmdline(argv)
        self.assertTrue(cli_config.list_tests)
        mock_warn.assert_not_called()

  def test_mac_removed(self) -> None:
    # macOS runs locally, like Linux and Windows.
    with self.assertRaises(argparse.ArgumentTypeError):
      BrowserDriverType.parse("mac")
    with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
      CliConfig.from_cmdline(["mac"])


class LocalCrossbenchArgsTestCase(unittest.TestCase):
  def setUp(self) -> None:
    tmp_dir = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
    self.addCleanup(tmp_dir.cleanup)
    self.results_path = Path(tmp_dir.name) / "run"

  def test_local_disables_downloads_probe(self) -> None:
    cmd = _crossbench_args(
      BrowserDriverType.WEB_DRIVER,
      self.results_path,
      LogCapture(max_lines=50),
      crossbench_args="--cool-down-threshold=moderate",
    )
    self.assertIn("--no-probe=downloads", cmd)
    self.assertNotIn("--cool-down-threshold=moderate", cmd)


if __name__ == "__main__":
  unittest.main()
