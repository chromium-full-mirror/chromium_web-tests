# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from __future__ import annotations

import argparse
import datetime as dt
import json
import unittest
from unittest import mock

from crossbench.cli.config.driver_type import BrowserDriverType
from crossbench.plt.thermal import ThermalStatus
from crossbench.runner.cooldown import (
  CooldownConfig,
  CooldownTiming,
  CpuIdleGate,
  HalTemperatureGate,
  IoIdleGate,
  OsThrottledGate,
  ThermalStatusGate,
  ThermalSteadyGate,
)
from runner.cooldown_config import (
  CooldownPreset,
  build_cooldown_args,
  parse_cooldown_config,
  resolve_cooldown_for_platform,
)


class CooldownPresetTestCase(unittest.TestCase):
  def test_steady_state_preset(self) -> None:
    cfg = CooldownPreset.STEADY_STATE.to_cooldown_config()
    self.assertIs(cfg.when, CooldownTiming.AFTER_BROWSER)
    self.assertEqual(cfg.min_delay, dt.timedelta())
    self.assertEqual(cfg.timeout, dt.timedelta(minutes=5))
    self.assertEqual(cfg.poll_interval, dt.timedelta(seconds=1))
    self.assertTrue(cfg.fan_boost)
    self.assertEqual(
      cfg.gates,
      (
        ThermalSteadyGate(
          max_stddev_c=3.0, max_timeout_temp_c=37.5, window_size=60
        ),
        CpuIdleGate(),
        IoIdleGate(window_size=60),
      ),
    )

  def test_steady_state_before_browser_preset(self) -> None:
    cfg = CooldownPreset.STEADY_STATE_BEFORE_BROWSER.to_cooldown_config()
    self.assertIs(cfg.when, CooldownTiming.BEFORE_BROWSER)
    self.assertTrue(cfg.fan_boost)
    self.assertEqual(
      cfg.gates, CooldownPreset.STEADY_STATE.to_cooldown_config().gates
    )

  def test_thermal_moderate_preset(self) -> None:
    cfg = CooldownPreset.THERMAL_MODERATE.to_cooldown_config()
    self.assertIs(cfg.when, CooldownTiming.BEFORE_BROWSER)
    self.assertFalse(cfg.fan_boost)
    self.assertEqual(
      cfg.gates, (ThermalStatusGate(threshold=ThermalStatus.MODERATE),)
    )

  def test_none_preset(self) -> None:
    cfg = CooldownPreset.NONE.to_cooldown_config()
    self.assertEqual(cfg.min_delay, dt.timedelta())
    self.assertFalse(cfg.fan_boost)
    self.assertEqual(cfg.gates, ())


class ParseCooldownConfigTestCase(unittest.TestCase):
  def test_parse_preset_names(self) -> None:
    for raw, preset in (
      ("STEADY_STATE", CooldownPreset.STEADY_STATE),
      ("steady_state", CooldownPreset.STEADY_STATE),
      (
        "STEADY_STATE_BEFORE_BROWSER",
        CooldownPreset.STEADY_STATE_BEFORE_BROWSER,
      ),
      ("THERMAL_MODERATE", CooldownPreset.THERMAL_MODERATE),
      ("NONE", CooldownPreset.NONE),
      ("none", CooldownPreset.NONE),
    ):
      with self.subTest(raw=raw):
        self.assertEqual(
          parse_cooldown_config(raw), preset.to_cooldown_config()
        )

  def test_parse_inline_dict_and_shorthands(self) -> None:
    self.assertEqual(
      parse_cooldown_config("5s"),
      CooldownConfig.from_delay(dt.timedelta(seconds=5)),
    )
    self.assertEqual(
      parse_cooldown_config("light"),
      CooldownConfig.from_threshold(ThermalStatus.LIGHT),
    )
    custom = parse_cooldown_config(
      {
        "when": "after_browser",
        "min_delay": "2s",
        "timeout": "3m",
        "poll_interval": "500ms",
        "fan_boost": True,
        "gates": [
          {"type": "thermal_steady", "max_stddev_c": 2.0, "window_size": 30},
          "cpu_idle",
        ],
      }
    )
    self.assertEqual(
      custom,
      CooldownConfig(
        when=CooldownTiming.AFTER_BROWSER,
        min_delay=dt.timedelta(seconds=2),
        timeout=dt.timedelta(minutes=3),
        poll_interval=dt.timedelta(milliseconds=500),
        fan_boost=True,
        gates=(
          ThermalSteadyGate(max_stddev_c=2.0, window_size=30),
          CpuIdleGate(),
        ),
      ),
    )

  def test_parse_invalid_raises(self) -> None:
    for invalid in ("", "unknown_preset", {"when": "invalid"}):
      with self.subTest(invalid=invalid):
        with self.assertRaises(argparse.ArgumentTypeError):
          parse_cooldown_config(invalid)


class CooldownSerializationTestCase(unittest.TestCase):
  def test_round_trip_presets_and_custom_configs(self) -> None:
    configs = [
      *(preset.to_cooldown_config() for preset in CooldownPreset),
      CooldownConfig(
        when=CooldownTiming.AFTER_BROWSER,
        min_delay=dt.timedelta(milliseconds=500),
        timeout=dt.timedelta(minutes=2),
        poll_interval=dt.timedelta(milliseconds=250),
        fan_boost=True,
        gates=(
          OsThrottledGate(),
          ThermalStatusGate(threshold=ThermalStatus.SEVERE),
          HalTemperatureGate(max_temp_c=34.0),
          ThermalSteadyGate(
            max_stddev_c=1.5, max_timeout_temp_c=40.0, window_size=20
          ),
          CpuIdleGate(),
          IoIdleGate(window_size=15),
        ),
      ),
      CooldownConfig.from_delay("input"),
    ]
    for cfg in configs:
      with self.subTest(cfg=cfg):
        serialized = cfg.to_json()
        self.assertEqual(CooldownConfig.parse(serialized), cfg)
        self.assertEqual(CooldownConfig.parse(json.dumps(serialized)), cfg)


class CooldownPlatformAdaptationTestCase(unittest.TestCase):
  def test_steady_state_preserved_on_chromeos_android_and_local_linux(
    self,
  ) -> None:
    steady = CooldownPreset.STEADY_STATE.to_cooldown_config()
    self.assertEqual(
      resolve_cooldown_for_platform(steady, BrowserDriverType.CHROMEOS_SSH),
      steady,
    )
    self.assertEqual(
      resolve_cooldown_for_platform(steady, BrowserDriverType.ANDROID), steady
    )
    with mock.patch("sys.platform", "linux"):
      self.assertEqual(
        resolve_cooldown_for_platform(steady, BrowserDriverType.WEB_DRIVER),
        steady,
      )

  def test_steady_state_on_local_macos_and_windows_returns_none(self) -> None:
    steady = CooldownPreset.STEADY_STATE.to_cooldown_config()
    for host_platform in ("darwin", "win32"):
      with self.subTest(host_platform=host_platform):
        with mock.patch("sys.platform", host_platform):
          self.assertIsNone(
            resolve_cooldown_for_platform(steady, BrowserDriverType.WEB_DRIVER)
          )

  def test_min_delay_preserved_when_all_gates_filtered(self) -> None:
    cfg = CooldownConfig(
      min_delay=dt.timedelta(seconds=5),
      fan_boost=True,
      gates=(CpuIdleGate(),),
    )
    with mock.patch("sys.platform", "darwin"):
      resolved = resolve_cooldown_for_platform(
        cfg, BrowserDriverType.WEB_DRIVER
      )
    self.assertEqual(
      resolved,
      CooldownConfig(
        min_delay=dt.timedelta(seconds=5),
        fan_boost=True,
        gates=(OsThrottledGate(),),
      ),
    )

  def test_thermal_moderate_android_only(self) -> None:
    moderate = CooldownPreset.THERMAL_MODERATE.to_cooldown_config()
    self.assertEqual(
      resolve_cooldown_for_platform(moderate, BrowserDriverType.ANDROID),
      moderate,
    )
    for platform in (
      BrowserDriverType.CHROMEOS_SSH,
      BrowserDriverType.WEB_DRIVER,
    ):
      with self.subTest(platform=platform):
        self.assertIsNone(resolve_cooldown_for_platform(moderate, platform))

  def test_hal_temperature_android_only(self) -> None:
    hal_cfg = CooldownConfig(gates=(HalTemperatureGate(max_temp_c=34.0),))
    self.assertEqual(
      resolve_cooldown_for_platform(hal_cfg, BrowserDriverType.ANDROID),
      hal_cfg,
    )
    args = build_cooldown_args(hal_cfg, BrowserDriverType.ANDROID)
    self.assertEqual(len(args), 2)
    self.assertEqual(args[0], "--cooldown-config")
    self.assertEqual(CooldownConfig.parse(args[1]), hal_cfg)

    for platform in (
      BrowserDriverType.CHROMEOS_SSH,
      BrowserDriverType.WEB_DRIVER,
    ):
      with self.subTest(platform=platform):
        self.assertIsNone(resolve_cooldown_for_platform(hal_cfg, platform))
        self.assertEqual(build_cooldown_args(hal_cfg, platform), [])

    hal_with_delay = CooldownConfig(
      min_delay=dt.timedelta(seconds=5),
      gates=(HalTemperatureGate(max_temp_c=34.0),),
    )
    self.assertEqual(
      resolve_cooldown_for_platform(
        hal_with_delay, BrowserDriverType.CHROMEOS_SSH
      ),
      CooldownConfig(
        min_delay=dt.timedelta(seconds=5),
        fan_boost=False,
        gates=(OsThrottledGate(),),
      ),
    )

  def test_none_preset_emitted_on_all_platforms(self) -> None:
    none_cfg = CooldownPreset.NONE.to_cooldown_config()
    for platform, host in (
      (BrowserDriverType.ANDROID, "linux"),
      (BrowserDriverType.CHROMEOS_SSH, "linux"),
      (BrowserDriverType.WEB_DRIVER, "linux"),
      (BrowserDriverType.WEB_DRIVER, "darwin"),
      (BrowserDriverType.WEB_DRIVER, "win32"),
    ):
      with self.subTest(platform=platform, host=host):
        with mock.patch("sys.platform", host):
          args = build_cooldown_args(none_cfg, platform)
        self.assertEqual(len(args), 2)
        self.assertEqual(args[0], "--cooldown-config")
        parsed = CooldownConfig.parse(args[1])
        self.assertEqual(parsed, none_cfg)

  def test_build_cooldown_args_none_config(self) -> None:
    self.assertEqual(build_cooldown_args(None, BrowserDriverType.ANDROID), [])


if __name__ == "__main__":
  unittest.main()
