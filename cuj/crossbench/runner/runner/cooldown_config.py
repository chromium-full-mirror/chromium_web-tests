# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Declarative cooldown configuration and platform adaptation for web-tests.

A test (or web-tests-index.hjson `defaults`) sets `cooldown` to either:
- A CooldownPreset name, e.g. `STEADY_STATE`, `STEADY_STATE_BEFORE_BROWSER`,
  `THERMAL_MODERATE`, or `NONE`.
- Any native Crossbench CooldownConfig input: an inline dict, a duration string
  (e.g. `"5s"`), an Android thermal threshold (e.g. `"moderate"`), or a path to
  a Crossbench cooldown `.hjson` file.

Before invoking Crossbench, the runner filters out gates that the target
platform does not support (for example `thermal_status` and `hal_temperature`
off Android, and POSIX sysfs/procfs gates on macOS and Windows) and serializes
the resolved config to `--cooldown-config`. Unsupported `fan_boost` requests
are handled by Crossbench's environment validation (`--env-validation`).
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import enum
import json
import sys

from crossbench.cli.config.driver_type import BrowserDriverType
from crossbench.config import ConfigEnum
from crossbench.plt.thermal import ThermalStatus
from crossbench.runner.cooldown import (
  CooldownConfig,
  CooldownGate,
  CooldownTiming,
  CpuIdleGate,
  HalTemperatureGate,
  IoIdleGate,
  OsThrottledGate,
  PosixCooldownGate,
  ThermalStatusGate,
  ThermalSteadyGate,
)

STEADY_STATE_GATES: tuple[CooldownGate, ...] = (
  ThermalSteadyGate(),
  CpuIdleGate(),
  IoIdleGate(),
)


@enum.unique
class CooldownPreset(ConfigEnum):
  """Named cooldown presets for web-tests-config.hjson and web-tests-index.hjson.

  Written in HJSON as e.g. `cooldown: STEADY_STATE` or `cooldown: NONE`.
  """

  STEADY_STATE = (
    "steady_state",
    "Wait after browser startup for thermal steady state, CPU idle, and "
    "disk I/O idle with fan boost enabled (when supported).",
  )
  STEADY_STATE_BEFORE_BROWSER = (
    "steady_state_before_browser",
    "Wait before browser launch for thermal steady state, CPU idle, and "
    "disk I/O idle with fan boost enabled (when supported).",
  )
  THERMAL_MODERATE = (
    "thermal_moderate",
    "Wait before browser launch until Android thermal status drops below "
    "MODERATE.",
  )
  NONE = (
    "none",
    "Disable pre-run cooldown (0s delay and no cooldown gates).",
  )

  def to_cooldown_config(self) -> CooldownConfig:
    if self == CooldownPreset.STEADY_STATE:
      return CooldownConfig(
        when=CooldownTiming.AFTER_BROWSER,
        fan_boost=True,
        gates=STEADY_STATE_GATES,
      )
    if self == CooldownPreset.STEADY_STATE_BEFORE_BROWSER:
      return CooldownConfig(
        when=CooldownTiming.BEFORE_BROWSER,
        fan_boost=True,
        gates=STEADY_STATE_GATES,
      )
    if self == CooldownPreset.THERMAL_MODERATE:
      return CooldownConfig.from_threshold(ThermalStatus.MODERATE)
    if self == CooldownPreset.NONE:
      return CooldownConfig(min_delay=dt.timedelta(), gates=())
    raise ValueError(f"Unsupported CooldownPreset: {self}")


def parse_cooldown_config(value: object) -> CooldownConfig:
  """Parses a CooldownPreset name or Crossbench CooldownConfig input."""
  if isinstance(value, CooldownConfig):
    return value
  if isinstance(value, CooldownPreset):
    return value.to_cooldown_config()
  if isinstance(value, str):
    try:
      preset = CooldownPreset.parse(value)
    except argparse.ArgumentTypeError:
      pass
    else:
      return preset.to_cooldown_config()
  return CooldownConfig.parse(value)


def _is_linux_host() -> bool:
  return sys.platform.startswith("linux")


def _gate_supported_on_platform(
  gate: CooldownGate, driver_type: BrowserDriverType
) -> bool:
  if isinstance(gate, (ThermalStatusGate, HalTemperatureGate)):
    return driver_type == BrowserDriverType.ANDROID
  if isinstance(gate, PosixCooldownGate):
    if driver_type in (
      BrowserDriverType.ANDROID,
      BrowserDriverType.CHROMEOS_SSH,
    ):
      return True
    return _is_linux_host()
  return True


def resolve_cooldown_for_platform(
  cooldown: CooldownConfig,
  driver_type: BrowserDriverType,
) -> CooldownConfig | None:
  """Adapts a CooldownConfig to what the target platform supports.

  Returns None when all configured gates are unsupported on the platform and
  no fixed min_delay was requested (falling back to Crossbench's default
  cross-platform cooldown). Preserves empty `gates=()` when explicitly
  configured (e.g. `CooldownPreset.NONE`) so benchmark defaults such as
  `web-power`'s 2-minute cooldown are still overridden.
  """
  if not cooldown.gates:
    return cooldown

  supported_gates = tuple(
    gate
    for gate in cooldown.gates
    if _gate_supported_on_platform(gate, driver_type)
  )
  if not supported_gates:
    if not cooldown.min_delay:
      return None
    supported_gates = (OsThrottledGate(),)
  if supported_gates == cooldown.gates:
    return cooldown
  return dataclasses.replace(cooldown, gates=supported_gates)


def build_cooldown_args(
  cooldown: CooldownConfig | None,
  driver_type: BrowserDriverType,
) -> list[str]:
  """Returns Crossbench CLI args for cooldown adapted to platform."""
  if cooldown is None:
    return []
  resolved = resolve_cooldown_for_platform(cooldown, driver_type)
  if resolved is None:
    return []
  return [
    "--cooldown-config",
    json.dumps(resolved.to_json()),
  ]
