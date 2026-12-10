# Perfetto Trace Configs

This directory contains the Perfetto trace configuration files used by
`web-tests` benchmarks and CUJs:

- **`detailed-trace-config.template.pbtxt`** (generates **`detailed-trace-config.pbtxt`**):
  Default trace config used by most CUJs.
- **`extra-detailed-trace-config.template.pbtxt`** (generates **`extra-detailed-trace-config.pbtxt`**):
  Includes everything in `detailed-trace-config` plus an additional buffer for
  higher-overhead Chrome `toplevel` trace events.
- **`long-running-trace-config.template.pbtxt`** (generates **`long-running-trace-config.pbtxt`**):
  Lower-overhead trace config with larger ring buffers and a smaller subset of
  low-frequency UMA histograms for long-running / stress CUJs (e.g.
  `memory-pressure`, `tab-stress`, `videocall`).
- **`ring-buffer-trace-config.template.pbtxt`** (generates **`ring-buffer-trace-config.pbtxt`**):
  In-memory ring-buffer trace config (with `unique_session_name` and without
  `write_into_file`) so rolling snapshots can be cloned mid-run via
  `perfetto --clone-by-name`.

## Modifying Trace Configs & Chrome UMA Histograms

**Do not edit the generated `*.pbtxt` files directly.** Instead, edit the
corresponding `*.template.pbtxt` files and regenerate the output configs.

Perfetto's `org.chromium.histogram_sample` data source requires exact histogram
names at runtime and does not natively support wildcards. To make maintaining
the config easier:

1. Edit the `*.template.pbtxt` file(s) in this directory. Inside the
   `chromium_histogram_samples` block, `histogram_name` entries support both
   exact names and wildcard patterns (`*` and `?`, e.g. `EventLatency.*`,
   `Event.ScrollJank.*`).
2. Run [`tools/update_trace_config_histograms.py`](../../../tools/update_trace_config_histograms.py)
   pointing to a local Chromium checkout (which uses Chromium's
   `tools/metrics/histograms/print_expanded_histograms.py` to expand wildcards,
   serialize the final trace-config protobufs, and regenerate per-histogram v2
   metric specs in
   [`cuj/crossbench/common-metrics/uma_histogram_samples.textproto`](../common-metrics/uma_histogram_samples.textproto)
   with units and polarities):
   ```bash
   vpython3 tools/update_trace_config_histograms.py --chromium-src /path/to/chromium/src
   ```
3. If any newly added histograms have a known optimization direction
   (`LOWER_IS_BETTER` or `HIGHER_IS_BETTER`) and do not declare
   `<improvement direction="..."/>` in Chromium's `histograms.xml`, add their
   prefix to `HISTOGRAM_POLARITIES` in
   [`tools/update_trace_config_histograms.py`](../../../tools/update_trace_config_histograms.py)
   and rerun the script.
