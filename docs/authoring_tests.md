# Authoring Tests in web-tests

This document provides a comprehensive guide to authoring new benchmarks and
Critical User Journeys (CUJs) in `web-tests`.

For a primer on the HJSON configuration format used in `web-tests`, please read
the [HJSON Config Primer](./hjson_config_primer.md).

# Overview: CUJ vs. Benchmark

The first step in adding a new test is to determine whether it should be a CUJ
or a benchmark.

|                    | CUJ (Critical User Journey)                                         | Benchmark                                                        |
| ------------------ | ------------------------------------------------------------------- | ---------------------------------------------------------------- |
| **Implementation** | HJSON configuration on top of the `loading` test framework.         | Python, implemented directly in crossbench.                      |
| **Use Case**       | Simulating user interactions like scrolling, clicking, typing.      | Flexible workloads, long-running tests, system state monitoring. |
| **Complexity**     | Lower implementation cost, static and deterministic.                | Higher implementation cost, requires crossbench owner approval.  |
| **Control Flow**   | No runtime control flow (no loops, if/else).                        | Full Python capabilities (loops, conditionals, etc.).            |
| **Example**        | Navigating through a series of web pages and interacting with them. | Playing a video on loop until the device battery is low.         |

If you are unsure which category your test falls into, please consult with one
of the `web-tests` owners.

# Directory Structure

**Benchmarks**: `cuj/crossbench/benchmarks/<benchmark_name>/`

**CUJs**: `cuj/crossbench/cujs/<cuj_name>/`

Each test directory has a `web-tests-config.hjson` that lists the test's
variants and their config files, and the test is listed in the test index,
`cuj/crossbench/web-tests-index.hjson`, under `cujs` or `benchmarks`. The runner
only runs the tests listed in the index.

## `web-tests-config.hjson` (Required)

```hjson
{
  description: Benchmarks editing and scrolling in Google Docs.
  // Optional: explain multi-axis variant naming or shared-template caveats.
  variants_overview: Runs a 1-hour baseline and a 2-hour endurance variant.
  workflow: {
    prerequisites: Requires Google test account login.
    main_actions: Opens a document, posts a comment, and scrolls.
    // Optional: omit if there is no teardown.
    teardown: Deletes temporary documents created during the run.
  }
  invariants: [
    Keep native keyboard and touch input for EventLatency tracking.
  ]
  defaults: {
    browser_flags: ./browser-flags.hjson
    tracing_preset: DETAILED
    // Optional: ordered list of headline metrics for analysis & dashboards.
    important_metrics: [
      cuj.docs.comment_opened
      EventLatency.KeyPressed.TotalLatency
    ]
  }
  variants: {
    default: {
      description: Baseline 1-hour run.
      page_config: ./page-config.hjson
    }
    2hour: {
      description: 2-hour endurance run.
      page_config: ./2hour.page-config.hjson
    }
  }
}
```

- Every CUJ and benchmark must populate `description`, `workflow`
  (`prerequisites`, `main_actions`, and optional `teardown`), `invariants`
  (behavioral guarantees, native input rules, and User Timing / Perfetto SQL
  contracts to preserve when healing), and a per-variant `description` on every
  entry under `variants`. `variants_overview` is optional.
- `variants` lists the variants by name. The `default` variant runs as
  `<test_name>`, any other one as `<test_name>_<variant_name>`.
- Each variant can set `page_config` (CUJs), `browser_flags` (required),
  `extensions`, `cb_args`, `important_metrics`, `virtual_devices` (CUJs using
  native input), `cooldown` (pre-run cooldown preset or inline Crossbench
  `CooldownConfig`), and the probe settings (`tracing_preset`, see
  [Probes and Metrics](#probes-and-metrics)). Settings merge in order:
  `web-tests-index.hjson` `defaults` → test `defaults` → variant (`description`
  must be set on each variant, not `defaults`). Setting `important_metrics: []`
  on a variant clears inherited `defaults.important_metrics`.
- Paths are relative to `web-tests-config.hjson`.

Then add the test to `cuj/crossbench/web-tests-index.hjson`:

```hjson
cujs: {
  my-cuj: ./cujs/my-cuj/web-tests-config.hjson
}
```

See `cuj/crossbench/runner/runner/web_tests_config.py` for the full format,
including configs embedded in the index.

# Common Configuration Files

Both benchmarks and CUJs use the following configuration files.

## `browser-flags.hjson` (Required)

This file specifies the command-line flags passed to the browser. Most tests
should derive from the common flags to ensure consistent behavior.

#### Example: `cuj/crossbench/benchmarks/MyTest/browser-flags.hjson`

```hjson
{
  template: ../../browser-flags/common-flags.hjson
  args: {
    // Add test-specific flags here
    CHROME_FLAGS: --disable-popup-blocking
  }
}
```

## Probes and Metrics

Probes are the crossbench data collectors. For details on the available probes,
refer to the crossbench probe documentation in
`third_party/crossbench/config/doc/probe/`.

### Probe settings in `web-tests-config.hjson`

A test states what it adds to the common probes, in its
`web-tests-config.hjson`. The runner builds the crossbench probe config from the
common probes in `cuj/crossbench/runner/runner/probe_config.py` and applies the
platform rules (for example, the trace config fields Chrome can't use on
Windows).

- `tracing_preset` (required): the Perfetto tracing preset, see below.
- `metrics`: metric definition files added to the common metrics, see
  [metrics.md](./metrics.md).
- `extra_probes`: probes added to the common probes, inline
  (`{ name: dump_heap }`) or as the path of a probe config file.
- `chrome_triggers`: Perfetto Chrome triggers, as inline maps.

```hjson
defaults: {
  browser_flags: ./browser-flags.hjson
  tracing_preset: DETAILED
  metrics: [
    ../../common-metrics/scroll_distance.textproto
  ]
}
```

To see the probe config the runner builds for a test, with the other configs
and the Crossbench command line, use `run.py --print-config`.

### Perfetto Traces (`tracing_preset`)

Perfetto traces are the primary source of metrics. All tests should enable
tracing. Each preset uses a trace config in `cuj/crossbench/trace-config/`; the
main ones are:

- **`DETAILED`** (`detailed-trace-config.pbtxt`): Provides highly detailed
  traces, ideal for most tests.
- **`LONG_RUNNING`** (`long-running-trace-config.pbtxt`): Use for tests that run
  longer than a few minutes to manage trace size.

Benchmarks whose score tracing would change use **`NO_TRACING`**: only the
screenshot and HTML dump probes, without `metrics`, `extra_probes` or
`chrome_triggers`.

Without a `tracing_preset`, the runner passes no probe config, and Crossbench
uses the benchmark's own default probes, if it has any (for example the
`memory` benchmark). CUJs run on Crossbench's `loading` benchmark, which has
none: a CUJ without a `tracing_preset` gets no trace and no metrics.

Perfetto traces are also useful for diagnosing performance issues. For
long-running or complex tests, you can annotate the trace to mark specific
sections of your test workload. This makes it easier to correlate trace events
with test phases.

To add annotations, execute `performance.mark("<message>")` in your test's
JavaScript at key points. These marks will appear in the Perfetto trace,
providing clear markers for your analysis.

#### **Example**:

```javascript
// Start of page navigation
performance.mark('navigate_to_page');

// After page navigation
performance.mark('navigate_to_page_end');
```

### `virtual_devices` (Optional)

CUJs that use native input injection (`touch`, `mouse`, `keyboard`, or `google`
login) should declare `virtual_devices` in `defaults` of their
`web-tests-config.hjson` so Crossbench pre-initializes virtual `uinput` devices
during setup instead of lazily during measured actions. Benchmarks and CUJs
without native input should omit `virtual_devices`.

```hjson
defaults: {
  virtual_devices: [
    keyboard
    touchscreen
    mouse
  ]
}
```

Shorthand device type strings (`keyboard`, `touchscreen`, `mouse`) expand to
Crossbench's default virtual devices (`default_keyboard`, `default_touchscreen`,
`default_mouse` with standard polling rates and display dimensions). Full
Crossbench `VirtualDeviceConfig` maps (e.g.
`{ type: mouse, polling_rate_hz: 1000 }`) are also accepted when custom device
parameters are needed.

### `cooldown` (Optional)

Pre-run device cooldown is declared via `cooldown` (defaulting to
`STEADY_STATE` in `cuj/crossbench/web-tests-index.hjson` `defaults`) instead
of passing raw `--cool-down-*` / `--no-cool-down` flags in `cb_args`. The
runner adapts the configured cooldown gates to the target platform (dropping
Android-only `thermal_status` and `hal_temperature` off Android, and dropping
POSIX sysfs/procfs gates on macOS and Windows) and passes the result to
Crossbench via `--cooldown-config`. On targets without EC fan control (e.g.
non-desktop Android devices or local desktop hosts), Crossbench's
`--env-validation=warn` logs a warning and skips `fan_boost`.

Named presets (`CooldownPreset` in `cuj/crossbench/runner/runner/cooldown_config.py`):

- **`STEADY_STATE`** (index default): Runs after browser startup
  (`when: after_browser`) with `fan_boost: true`, `timeout: 5m`,
  `poll_interval: 1s`, and gates `thermal_steady` (`max_stddev_c: 3.0`,
  `max_timeout_temp_c: 37.5`, `window_size: 60`), `cpu_idle`, and `io_idle`
  (`window_size: 60`).
- **`STEADY_STATE_BEFORE_BROWSER`**: Same steady-state gates and fan boost as
  `STEADY_STATE`, executed before launching the browser (`when: before_browser`,
  e.g. for `browser-startup`).
- **`THERMAL_MODERATE`**: Waits before browser launch until Android
  `thermalservice` status drops below `MODERATE` (e.g. for `loadline-tablet`
  and `loadline2-tablet`).
- **`NONE`**: Disables pre-run cooldown (`min_delay: 0s`, `gates: []`),
  overriding benchmark defaults such as `web-power`'s 2-minute cooldown.

Any native Crossbench `CooldownConfig` input is also accepted when custom
thresholds or gates are needed:

```hjson
defaults: {
  cooldown: {
    when: after_browser
    timeout: 3m
    fan_boost: true
    gates: [
      { type: thermal_steady, max_stddev_c: 2.0, window_size: 30 }
      cpu_idle
    ]
  }
}
```

### `cb_args` (Optional)

The `cb_args` key of a variant, or of `defaults`, in `web-tests-config.hjson`
lists additional command-line flags to pass to crossbench. The string
`$[WEB_TESTS]` is replaced with the absolute path to the `web-tests` directory.

#### **Example**: `cuj/crossbench/benchmarks/MyTest/web-tests-config.hjson`

```hjson
defaults: {
  cb_args: [
    --playback=3
    --local-file-server=$[WEB_TESTS]/cuj/crossbench/MyTest/www/
  ]
}
```

# CUJ-Specific Configuration

CUJs require one additional file to define the user interaction workload.

## `page-config.hjson`

This file defines the sequence of actions for the CUJ.

**Schema**:

```hjson
{
  pages: {
    <page_name>: {
      // Optional: for pages requiring Google account login
      login: google
      blocks: {
        // 'setup' runs once and is not repeated with --playback
        setup: [
          { action: get, url: "https://google.com" }
          ...
        ]
        // Other blocks define the main workload
        main_actions: [
          { action: click, selector: "..." }
          ...
        ]
        ...
      }
      ...
    }
    ...
  }
}
```

### Common Actions

Here are some of the most common actions available in CUJs:

| Action                 | Description                                      |
| ---------------------- | ------------------------------------------------ |
| `get`                  | Navigates to a URL.                              |
| `click`                | Clicks on an element.                            |
| `text_input`           | Enters text into an element.                     |
| `scroll`               | Scrolls the page or an element.                  |
| `wait`                 | Pauses execution for a fixed duration.           |
| `wait_for_element`     | Waits for an element to appear in the DOM.       |
| `wait_for_ready_state` | Waits for the document's `readyState` to change. |
| `switch_tab`           | Switches to a different tab.                     |
| `close_tab`            | Closes the current tab.                          |

For a complete list of actions and their arguments, see the implementations in
`third_party/crossbench/crossbench/action_runner/action/`.

#### Playback Control

To repeat a CUJ, use the `playback` flag. It can be set in `cb_args`
(`--playback=5x` for 5 iterations) or in `page-config.hjson`:

```
{
  pages: {
    page_with_playback: {
      playback: 2h // 2 hours of playback
      actions: [
        ...
      ]
    }
  }
}
```

When using `playback`, the `setup` block is executed only once, while the other
blocks are repeated. This is useful for one-time setup followed by a repetitive
action, like stress testing.

## Variants

Variants allow you to run the same test with different configurations. To create
a variant, add it to `variants` in the test's `web-tests-config.hjson` and set
the keys that differ from `defaults`.

**Example CUJ with a '1hour' and '2hour' variant**:

- `cuj/crossbench/cujs/MyCUJ/page-config.hjson` (base config, 1 hour), used by
  the `default` variant.
- `cuj/crossbench/cujs/MyCUJ/2hour.page-config.hjson` (2 hours), used by the
  `2hour` variant.

Every top-level `*page-config.hjson` in a CUJ directory must be referenced by a
variant in `web-tests-config.hjson`, enforced by `runner` unit tests in
presubmit.
