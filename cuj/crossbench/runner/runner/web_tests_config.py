# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Loads test configurations from the test index and web-tests-config.hjson.

The test index, cuj/crossbench/web-tests-index.hjson, lists the tests by name,
CUJs in `cujs` and benchmarks in `benchmarks`. CUJs run Crossbench's loading
benchmark with their page configs; benchmarks run the Crossbench benchmark with
the same name as the test. Each entry is either the path of the test's
web-tests-config.hjson file or the same content embedded in the index:

  {
    cujs: {
      docs: ./cujs/docs/web-tests-config.hjson
    }
    benchmarks: {
      memory: {
        description: Measures browser memory usage across many tabs.
        workflow: {
          prerequisites: Uses Crossbench's built-in memory benchmark.
          main_actions: Opens tabs up to the memory target and measures RAM.
        }
        invariants: [
          Preserve the shared Chromium flags in browser-flags.hjson.
        ]
        defaults: {
          browser_flags: ./benchmarks/memory/browser-flags.hjson
        }
        variants: {
          default: {
            description: Standard memory benchmark run.
          }
        }
      }
    }
  }

The keys of `cujs` and `benchmarks` are the test names, unique across both.
Paths in a config are relative to the file that contains it: the config file,
or the index for embedded configs. An embedded test's directory is the index's
directory.

web-tests-config.hjson documents the test and lists its variants:

  {
    description: Benchmarks editing and scrolling in Google Docs.
    workflow: {
      prerequisites: Requires Google test account login.
      main_actions: Opens a document, posts a comment, and scrolls.
    }
    invariants: [
      Keep native keyboard and touch input for EventLatency tracking.
    ]
    defaults: {
      browser_flags: ./browser-flags.hjson
      tracing_preset: DETAILED
      important_metrics: [
        cuj.docs.comment_opened
      ]
    }
    variants: {
      default: {
        description: Baseline desktop run.
        page_config: ./page-config.hjson
      }
      mobile: {
        description: Mobile viewport run.
        page_config: ./mobile.page-config.hjson
      }
    }
  }

A key set in a variant replaces the same key in `defaults`. The variant named
`default` maps to the test name without a variant suffix.

A variant can set tracing_preset, and optionally metrics, extra_probes and
chrome_triggers: the runner then builds the probe config (see
runner/probe_config.py). Without tracing_preset, Crossbench uses the
benchmark's own default probes.
- tracing_preset: a TracingPreset (runner/config.py), e.g. DETAILED.
  NO_TRACING (screenshots and HTML dumps only) is for benchmarks whose score
  tracing would change.
- metrics: metric definition files added to the common metrics.
- extra_probes: probes added to the common probes, parsed like Crossbench's
  --probe: an inline probe config, e.g. { name: "dump_heap" }, a probe name,
  or the path of a probe config file, for large or commented configs such as
  gpu-swap's shell probe.
- chrome_triggers: Perfetto Chrome triggers (Crossbench ChromeTriggerConfig),
  e.g. { name: "laggy_key_press", histogram_name: "...", min_value: 300000 }.

A variant can also set extensions (Crossbench ExtensionListConfig): an unpacked
extension directory, a .crx file, a Chrome Web Store ID, a .hjson/.json file
listing them, or a list of any of these.

A variant can also set virtual_devices (Crossbench VirtualDeviceConfig entries,
either shorthand strings such as "keyboard", "touchscreen", "mouse" or full
dicts) to pre-initialize virtual input devices via --action-runner-config, and
secrets (a gcp-secret:// or gs:// URI) to pass to Crossbench's --secrets flag
when --secrets is not overridden on the CLI, and
cooldown (a CooldownPreset name such as "STEADY_STATE",
"STEADY_STATE_BEFORE_BROWSER", "THERMAL_MODERATE", or "NONE", or any inline
Crossbench CooldownConfig) to configure pre-run cooldown via
--cooldown-config. The test index may also set top-level `defaults` (e.g.
`cooldown: STEADY_STATE`), which are overridden by a test's `defaults` and
then by each variant.
"""

from __future__ import annotations

import dataclasses
import functools
import re
import shlex
from pathlib import Path
from typing import TYPE_CHECKING, Self, TypeVar, override

from crossbench import exception
from crossbench.action_runner.config import (
  ActionRunnerConfig,
  VirtualDeviceConfig,
)
from crossbench.cli.config.extension import (
  ExtensionConfig,
  ExtensionListConfig,
)
from crossbench.cli.config.probe import ProbeConfig
from crossbench.config import ConfigObject, ConfigParser, UnusedPropertiesMode
from crossbench.parse import ObjectParser, PathParser
from crossbench.probes.cb_perfetto.chrome_triggers import ChromeTriggerConfig

from runner.config import Benchmark, Cuj, Test, TracingPreset
from runner.cooldown_config import parse_cooldown_config
from runner.paths import WEB_TESTS_ROOT

if TYPE_CHECKING:
  from crossbench.runner.cooldown import CooldownConfig

WEB_TESTS_CONFIG_FILE = "web-tests-config.hjson"
DEFAULT_VARIANT = "default"
NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
TestT = TypeVar("TestT", bound=Test)


def load_index(index_file: Path) -> list[Test]:
  """Returns the tests of all the configs listed in the test index."""
  return WebTestsIndex.parse(index_file.resolve()).tests()


def _check_name(name: str, kind: str) -> None:
  if not NAME_RE.match(name):
    raise ValueError(f"invalid {kind} name '{name}'")


def _parse_cb_args(value: object) -> tuple[str, ...]:
  if not isinstance(value, list) or not all(
    isinstance(arg, str) for arg in value
  ):
    raise ValueError("cb_args must be a list of strings")
  # Forward slashes are valid on every platform and safe for shlex.
  web_tests = WEB_TESTS_ROOT.as_posix()
  return tuple(arg.replace("$[WEB_TESTS]", web_tests) for arg in value)


@dataclasses.dataclass(frozen=True)
class WorkflowConfig(ConfigObject):
  """The documented execution workflow of a test."""

  prerequisites: str
  main_actions: str
  teardown: str | None = None

  @classmethod
  @override
  def config_parser(cls) -> ConfigParser[Self]:
    parser = ConfigParser(
      cls, unused_properties_mode=UnusedPropertiesMode.ERROR
    )
    parser.add_argument(
      "prerequisites", type=ObjectParser.non_empty_str, required=True
    )
    parser.add_argument(
      "main_actions", type=ObjectParser.non_empty_str, required=True
    )
    parser.add_argument(
      "teardown", type=ObjectParser.non_empty_str, required=False
    )
    return parser

  @classmethod
  @override
  def parse_str(cls, value: str) -> Self:
    raise ValueError(f"expected a workflow map, got: {value}")


@dataclasses.dataclass(frozen=True)
class TestSettings(ConfigObject):
  """The settings of a variant, or the defaults of a config."""

  description: str | None = None
  page_config: Path | None = None
  browser_flags: Path | None = None
  extensions: tuple[ExtensionConfig, ...] | None = None
  cb_args: tuple[str, ...] | None = None
  tracing_preset: TracingPreset | None = None
  metrics: tuple[Path, ...] | None = None
  extra_probes: tuple[ProbeConfig, ...] | None = None
  chrome_triggers: tuple[ChromeTriggerConfig, ...] | None = None
  important_metrics: tuple[str, ...] | None = None
  virtual_devices: tuple[VirtualDeviceConfig, ...] | None = None
  secrets: str | None = None
  cooldown: CooldownConfig | None = None

  @classmethod
  @override
  def config_parser(cls) -> ConfigParser[Self]:
    parser = ConfigParser(
      cls, unused_properties_mode=UnusedPropertiesMode.ERROR
    )
    parser.add_argument(
      "description", type=ObjectParser.non_empty_str, required=False
    )
    for key in ("page_config", "browser_flags"):
      parser.add_argument(
        key, type=PathParser.existing_file_path, required=False
      )
    parser.add_argument("extensions", type=ExtensionListConfig, required=False)
    parser.add_argument("cb_args", type=_parse_cb_args, required=False)
    parser.add_argument("tracing_preset", type=TracingPreset, required=False)
    parser.add_argument(
      "metrics",
      type=PathParser.existing_file_path,
      is_list=True,
      required=False,
    )
    parser.add_argument(
      "extra_probes", type=ProbeConfig, is_list=True, required=False
    )
    parser.add_argument(
      "chrome_triggers", type=ChromeTriggerConfig, is_list=True, required=False
    )
    parser.add_argument(
      "important_metrics",
      type=ObjectParser.non_empty_str,
      is_list=True,
      required=False,
    )
    parser.add_argument(
      "virtual_devices", type=VirtualDeviceConfig, is_list=True, required=False
    )
    parser.add_argument(
      "secrets",
      type=functools.partial(
        ObjectParser.url_str, name="secrets", schemes=("gcp-secret", "gs")
      ),
      required=False,
    )
    parser.add_argument("cooldown", type=parse_cooldown_config, required=False)
    return parser

  @classmethod
  @override
  def parse_str(cls, value: str) -> Self:
    raise ValueError(f"expected a map of settings, got: {value}")

  @override
  def validate(self) -> None:
    if self.important_metrics is not None:
      ObjectParser.unique_sequence(self.important_metrics, "important_metrics")
    if self.virtual_devices is not None:
      ActionRunnerConfig(virtual_devices=self.virtual_devices)

  def merge(self, variant: TestSettings) -> TestSettings:
    """Returns these settings with the keys set in variant replaced."""
    # vars() and not dataclasses.asdict(), which would also turn the crossbench
    # configs in the values into dicts.
    return dataclasses.replace(
      self,
      **{
        key: value for key, value in vars(variant).items() if value is not None
      },
    )

  def check_probe_settings(self) -> None:
    """Checks that the settings extending the tracing preset fit it."""
    used = [
      key
      for key, value in (
        ("tracing_preset", self.tracing_preset),
        ("metrics", self.metrics),
        ("extra_probes", self.extra_probes),
        ("chrome_triggers", self.chrome_triggers),
      )
      if value is not None
    ]
    if used and self.tracing_preset is None:
      raise ValueError(f"{used} need a tracing_preset")
    if self.tracing_preset == TracingPreset.NO_TRACING and len(used) > 1:
      raise ValueError(
        f"tracing_preset NO_TRACING can't be combined with {used[1:]}"
      )


def _parse_variants(value: object) -> dict[str, TestSettings]:
  variants: dict[str, TestSettings] = {}
  for name, settings in ObjectParser.dict(value, "variants").items():
    with exception.annotate_argparsing(f"variant '{name}'"):
      _check_name(name, "variant")
      variants[name] = TestSettings.parse(settings)
  if not variants:
    raise ValueError("variants must list at least one variant")
  return variants


@dataclasses.dataclass(frozen=True)
class WebTestsConfig(ConfigObject):
  """The content of a web-tests-config.hjson file."""

  description: str
  workflow: WorkflowConfig
  invariants: tuple[str, ...]
  variants: dict[str, TestSettings]
  defaults: TestSettings = TestSettings()
  variants_overview: str | None = None

  @classmethod
  @override
  def config_parser(cls) -> ConfigParser[Self]:
    parser = ConfigParser(
      cls, unused_properties_mode=UnusedPropertiesMode.ERROR
    )
    parser.add_argument("variants", type=_parse_variants, required=True)
    parser.add_argument("defaults", type=TestSettings, default=TestSettings())
    parser.add_argument(
      "description", type=ObjectParser.non_empty_str, required=True
    )
    parser.add_argument(
      "variants_overview", type=ObjectParser.non_empty_str, required=False
    )
    parser.add_argument("workflow", type=WorkflowConfig, required=True)
    parser.add_argument(
      "invariants", type=ObjectParser.non_empty_str, is_list=True, required=True
    )
    return parser

  @classmethod
  @override
  def parse_str(cls, value: str) -> Self:
    raise ValueError(f"config file not found: {value}")

  @override
  def validate(self) -> None:
    ObjectParser.non_empty_sequence(self.invariants, "invariants")
    if self.defaults.description is not None:
      raise ValueError("description must be set on variants, not defaults")
    for name, variant_settings in self.variants.items():
      if variant_settings.description is None:
        raise ValueError(f"variant '{name}': description is required")
      settings = self.defaults.merge(variant_settings)
      if settings.browser_flags is None:
        raise ValueError(f"variant '{name}': browser_flags is required")
      with exception.annotate_argparsing(f"variant '{name}'"):
        settings.check_probe_settings()

  def tests(
    self,
    name: str,
    test_path: Path,
    test_class: type[TestT],
    index_defaults: TestSettings = TestSettings(),
  ) -> list[TestT]:
    tests: list[TestT] = []
    base_defaults = index_defaults.merge(self.defaults)
    for variant, variant_settings in self.variants.items():
      settings = base_defaults.merge(variant_settings)
      assert settings.browser_flags, "checked by validate()"
      tests.append(
        test_class(
          tracing_preset=settings.tracing_preset,
          metrics=settings.metrics or (),
          extra_probes=settings.extra_probes or (),
          chrome_triggers=settings.chrome_triggers or (),
          virtual_devices=settings.virtual_devices or (),
          secrets=settings.secrets,
          cooldown=settings.cooldown,
          name=name,
          variant="" if variant == DEFAULT_VARIANT else variant,
          path=test_path,
          browser_flags=settings.browser_flags,
          extensions=settings.extensions or (),
          crossbench_args=shlex.join(settings.cb_args or ()),
          page_config=settings.page_config,
        )
      )
    return tests


def _parse_index_entries(
  value: object,
) -> dict[str, tuple[Path, WebTestsConfig]]:
  """Returns the test directory and config of each entry.

  Relative paths resolve against the index directory, which is the working
  directory while the index is parsed."""
  entries: dict[str, tuple[Path, WebTestsConfig]] = {}
  for name, entry in ObjectParser.dict(value).items():
    with exception.annotate_argparsing(f"test '{name}'"):
      if isinstance(entry, str):
        test_path = Path(entry).resolve().parent
      elif isinstance(entry, dict):
        test_path = Path.cwd()
      else:
        raise ValueError("expected a config file path or a map")
      _check_name(name, "test")
      entries[name] = (test_path, WebTestsConfig.parse(entry))
  return entries


@dataclasses.dataclass(frozen=True)
class WebTestsIndex(ConfigObject):
  """The content of the test index."""

  cujs: dict[str, tuple[Path, WebTestsConfig]]
  benchmarks: dict[str, tuple[Path, WebTestsConfig]]
  defaults: TestSettings = TestSettings()

  @classmethod
  @override
  def config_parser(cls) -> ConfigParser[Self]:
    parser = ConfigParser(
      cls, unused_properties_mode=UnusedPropertiesMode.ERROR
    )
    parser.add_argument("defaults", type=TestSettings, default=TestSettings())
    parser.add_argument("cujs", type=_parse_index_entries, default={})
    parser.add_argument("benchmarks", type=_parse_index_entries, default={})
    return parser

  @classmethod
  @override
  def parse_str(cls, value: str) -> Self:
    raise ValueError(f"index file not found: {value}")

  @override
  def validate(self) -> None:
    if self.defaults.description is not None:
      raise ValueError("description must be set on variants, not defaults")

  def tests(self) -> list[Test]:
    tests: list[Test] = []
    for name, (test_path, config) in self.cujs.items():
      tests.extend(config.tests(name, test_path, Cuj, self.defaults))
    for name, (test_path, config) in self.benchmarks.items():
      tests.extend(config.tests(name, test_path, Benchmark, self.defaults))
    return tests
