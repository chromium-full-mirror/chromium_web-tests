# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from crossbench.action_runner.config import (
  DEFAULT_VIRTUAL_DEVICES,
  ActionRunnerConfig,
  VirtualDeviceConfig,
)
from crossbench.benchmarks.loading.input_source import InputSource
from crossbench.runner.cooldown import CooldownConfig
from runner import runner as runner_module
from runner.config import CliConfig, Cuj, RunConfig, TargetPlatform
from runner.config import TestInvocationConfig as InvocationConfig
from runner.cooldown_config import CooldownPreset
from runner.logging import LogCapture


def _crossbench_args(
  platform: TargetPlatform,
  results_path: Path,
  log_buffer: LogCapture,
  crossbench_args: str = "",
  no_symlinks: bool = False,
  virtual_devices: tuple[VirtualDeviceConfig, ...] = (),
  test_secrets: str | None = None,
  cli_secrets: str | None = None,
  cooldown: CooldownConfig | None = None,
  dry_run: bool = True,
) -> list[str]:
  config = InvocationConfig(
    Cuj(
      name="sample",
      variant="",
      path=results_path.parent,
      browser_flags=results_path.parent / "browser-flags.hjson",
      extensions=None,
      crossbench_args=crossbench_args,
      virtual_devices=virtual_devices,
      secrets=test_secrets,
      cooldown=cooldown,
    )
  )
  run_config = RunConfig(
    platform=platform,
    device=None,
    adb_bin=None,
    browser=None,
    secrets=cli_secrets,
    wpr=None,
    upload=False,
    results_root=results_path.parent,
    tag=None,
    debug=False,
    dry_run=dry_run,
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


class ExecuteCrossbenchAudioMuteTestCase(unittest.TestCase):
  def setUp(self) -> None:
    tmp_dir = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
    self.addCleanup(tmp_dir.cleanup)
    self.results_path = Path(tmp_dir.name) / "run"
    self.log_buffer = LogCapture(max_lines=50)
    self.cmd: list[str] = []

  def _fake_popen(self, cmd: list[str], **kwargs: Any) -> mock.MagicMock:
    del kwargs
    self.cmd = cmd
    process = mock.MagicMock()
    process.stdout = io.BufferedReader(io.BytesIO(b""))
    process.wait.return_value = 0
    process.__enter__.return_value = process
    return process

  def _execute(
    self,
    platform: TargetPlatform,
    virtual_devices: tuple[VirtualDeviceConfig, ...] = (),
    cooldown: CooldownConfig | None = None,
    dry_run: bool = True,
  ) -> None:
    self.cmd = _crossbench_args(
      platform,
      self.results_path,
      self.log_buffer,
      virtual_devices=virtual_devices,
      cooldown=cooldown,
      dry_run=dry_run,
    )

  def test_android_enables_audio_muted(self) -> None:
    self._execute(platform=TargetPlatform.ANDROID)
    idx = self.cmd.index("--env")
    self.assertEqual(self.cmd[idx + 1], "{audio_muted:true}")

  def test_non_android_does_not_enable_audio_muted(self) -> None:
    for platform in (
      TargetPlatform.CHROME_OS,
      TargetPlatform.LOCAL,
    ):
      with self.subTest(platform=platform):
        self._execute(platform=platform)
        self.assertNotIn("--env", self.cmd)

  def test_virtual_devices_passed_via_action_runner_config(self) -> None:
    devices = (
      DEFAULT_VIRTUAL_DEVICES[InputSource.KEYBOARD],
      DEFAULT_VIRTUAL_DEVICES[InputSource.TOUCH],
      DEFAULT_VIRTUAL_DEVICES[InputSource.MOUSE],
    )
    self._execute(platform=TargetPlatform.ANDROID, virtual_devices=devices)
    idx = self.cmd.index("--action-runner-config")
    raw_config = self.cmd[idx + 1]
    self.assertEqual(
      json.loads(raw_config),
      {
        "virtual_devices": [
          {"name": "default_keyboard", "type": "keyboard"},
          {"name": "default_touchscreen", "type": "touchscreen"},
          {"name": "default_mouse", "type": "mouse"},
        ]
      },
    )
    self.assertEqual(
      ActionRunnerConfig.parse(raw_config),
      ActionRunnerConfig(virtual_devices=devices),
    )

  def test_empty_virtual_devices_omits_action_runner_config(self) -> None:
    self._execute(platform=TargetPlatform.ANDROID, virtual_devices=())
    self.assertNotIn("--action-runner-config", self.cmd)

  def test_cooldown_passed_via_cooldown_config(self) -> None:
    steady = CooldownPreset.STEADY_STATE.to_cooldown_config()
    for platform in (TargetPlatform.ANDROID, TargetPlatform.CHROME_OS):
      with self.subTest(platform=platform):
        self._execute(platform=platform, cooldown=steady, dry_run=False)
        idx = self.cmd.index("--cooldown-config")
        self.assertEqual(CooldownConfig.parse(self.cmd[idx + 1]), steady)

  def test_cooldown_passed_on_local_linux(self) -> None:
    steady = CooldownPreset.STEADY_STATE.to_cooldown_config()
    with mock.patch("sys.platform", "linux"):
      self._execute(platform=TargetPlatform.LOCAL, cooldown=steady)
    idx = self.cmd.index("--cooldown-config")
    self.assertEqual(CooldownConfig.parse(self.cmd[idx + 1]), steady)

  def test_none_cooldown_omits_cooldown_config(self) -> None:
    self._execute(platform=TargetPlatform.ANDROID, cooldown=None)
    self.assertNotIn("--cooldown-config", self.cmd)

  def test_env_validation_defaults_to_warn(self) -> None:
    self._execute(platform=TargetPlatform.ANDROID, dry_run=False)
    idx = self.cmd.index("--env-validation")
    self.assertEqual(self.cmd[idx + 1], "warn")

  def test_dry_run_sets_env_validation_skip(self) -> None:
    self._execute(platform=TargetPlatform.ANDROID, dry_run=True)
    idx = self.cmd.index("--env-validation")
    self.assertEqual(self.cmd[idx + 1], "skip")

  def test_local_browser_config_uses_live_network_for_dry_run_browser(
    self,
  ) -> None:
    flags = self.results_path.parent / "browser-flags.hjson"
    dry_run_cfg = RunConfig(
      platform=TargetPlatform.LOCAL,
      device=None,
      adb_bin=None,
      browser="dry-run",
      secrets=None,
      wpr=None,
      upload=False,
      results_root=self.results_path.parent,
      tag=None,
      debug=False,
      dry_run=True,
      no_symlinks=True,
      list_tests=False,
      tests=[],
    )
    config = runner_module.get_local_browser_config(dry_run_cfg, flags, None)
    self.assertEqual(config["browsers"]["dry-run"]["network"], "live")

    chrome_cfg = RunConfig(
      platform=TargetPlatform.LOCAL,
      device=None,
      adb_bin=None,
      browser="chrome",
      secrets=None,
      wpr=None,
      upload=False,
      results_root=self.results_path.parent,
      tag=None,
      debug=False,
      dry_run=True,
      no_symlinks=True,
      list_tests=False,
      tests=[],
    )
    chrome_config = runner_module.get_local_browser_config(
      chrome_cfg, flags, None
    )
    self.assertNotIn("network", chrome_config["browsers"]["chrome"])

  def test_secrets_uses_test_config_when_cli_omitted(self) -> None:
    cmd = _crossbench_args(
      TargetPlatform.ANDROID,
      self.results_path,
      self.log_buffer,
      test_secrets="gcp-secret://my-project/my-secret",
      dry_run=False,
    )
    idx = cmd.index("--secrets")
    self.assertEqual(cmd[idx + 1], "gcp-secret://my-project/my-secret")

  def test_secrets_cli_overrides_test_config(self) -> None:
    cmd = _crossbench_args(
      TargetPlatform.ANDROID,
      self.results_path,
      self.log_buffer,
      test_secrets="gcp-secret://my-project/default-secret",
      cli_secrets="gcp-secret://other-project/override-secret",
      dry_run=False,
    )
    idx = cmd.index("--secrets")
    self.assertEqual(cmd[idx + 1], "gcp-secret://other-project/override-secret")

  def test_secrets_omitted_when_neither_set(self) -> None:
    cmd = _crossbench_args(
      TargetPlatform.ANDROID,
      self.results_path,
      self.log_buffer,
      dry_run=False,
    )
    self.assertNotIn("--secrets", cmd)

  def test_secrets_skipped_on_dry_run_unless_cli_provided(self) -> None:
    cmd_no_cli = _crossbench_args(
      TargetPlatform.LOCAL,
      self.results_path,
      self.log_buffer,
      test_secrets="gcp-secret://my-project/my-secret",
      dry_run=True,
    )
    self.assertNotIn("--secrets", cmd_no_cli)

    cmd_with_cli = _crossbench_args(
      TargetPlatform.LOCAL,
      self.results_path,
      self.log_buffer,
      test_secrets="gcp-secret://my-project/my-secret",
      cli_secrets="gs://my-bucket/override.hjson",
      dry_run=True,
    )
    idx = cmd_with_cli.index("--secrets")
    self.assertEqual(cmd_with_cli[idx + 1], "gs://my-bucket/override.hjson")


class CliConfigSecretsTestCase(unittest.TestCase):
  def test_default_is_none(self) -> None:
    self.assertIsNone(CliConfig.from_cmdline([]).secrets)

  def test_uri_passed_through(self) -> None:
    for uri in (
      "gcp-secret://my-project/my-secret",
      "gcp-secret://my-project/my-secret/2",
      "gs://my-bucket/path/secrets.hjson",
    ):
      with self.subTest(uri=uri):
        self.assertEqual(
          CliConfig.from_cmdline(["--secrets", uri]).secrets, uri
        )

  def test_local_file_resolved(self) -> None:
    with tempfile.TemporaryDirectory() as tmp:
      secrets_file = Path(tmp) / "secrets.json"
      secrets_file.write_text("{}", encoding="utf-8")
      cfg = CliConfig.from_cmdline(["--secrets", str(secrets_file)])
      self.assertEqual(cfg.secrets, str(secrets_file.resolve()))

  def test_missing_local_file_errors(self) -> None:
    with tempfile.TemporaryDirectory() as tmp:
      missing = Path(tmp) / "does-not-exist.json"
      with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
        CliConfig.from_cmdline(["--secrets", str(missing)])


if __name__ == "__main__":
  unittest.main()
