// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, it} from 'node:test';
import assert from 'node:assert';
import {
  extractAggMode,
  getSampleSeriesDisplayName,
  isSampleSeriesMetric,
  parseDataset,
} from '../parser.js';

describe('parser', () => {
  it('should parse datasets and aggregate values', () => {
    const sampleJson = {
      metadata: {run_id: 'converted'},
      metrics: [
        {
          test_name: 'jetstream_2.2',
          metric: '3d-cube-SP/Average',
          values: [100],
          units: 'ms',
        },
        {
          test_name: 'jetstream_2.2',
          metric: '3d-cube-SP/Average',
          values: [200],
          units: 'ms',
        },
        {
          test_name: 'speedometer',
          metric: 'Score',
          values: [300, 350],
          units: 'score',
        },
        {metric: 'invalid-json-key', values: [400]},
      ],
    };

    const map = parseDataset(JSON.stringify(sampleJson));

    // Assert 1: Basic test parsing and fallbacks
    assert(map.has('jetstream_2.2'), 'Missing jetstream_2.2');
    assert(map.has('speedometer'), 'Missing speedometer');
    assert(map.has('Unknown_Test'), 'Missing Unknown_Test for invalid key');

    // Assert 2: Values correctly aggregated across runs
    const jetstream = map.get('jetstream_2.2');
    assert(
        jetstream.has('3d-cube-SP/Average'),
        'Missing 3d-cube-SP/Average metric',
    );
    const vals = jetstream.get('3d-cube-SP/Average').values;
    assert.deepStrictEqual(vals, [100, 200], 'Values incorrectly aggregated');

    // Assert 3: Array values correctly aggregated
    const speedometerVals = map.get('speedometer').get('Score').values;
    assert.deepStrictEqual(
        speedometerVals,
        [300, 350],
        'Array values incorrectly aggregated',
    );
  });

  it('should extract metadata from common-metrics keys without polluting with performance metrics', () => {
    const sampleJson = {
      metadata: {
        system_ram_bytes: 1024,
        version: '123.0',
      },
      metrics: [
        {
          test_name: 'docs',
          metric: 'cuj.common-metrics.lmk_kill_count-1',
          values: [2],
        },
        {
          test_name: 'docs',
          metric: 'cuj.common-metrics.meminfo.browser_pss_total_mb-1-End',
          values: [512],
        },
      ],
    };
    const map = parseDataset(JSON.stringify(sampleJson));
    assert.strictEqual(map.metadata['system_ram_bytes'], 1024);
    assert.strictEqual(map.metadata['version'], '123.0');
    assert.strictEqual(map.metadata['lmk_kill_count'], undefined);
    assert.strictEqual(map.metadata['browser_pss_total_mb'], undefined);
  });

  it('should preserve enriched top-level metadata for press benchmarks without Perfetto', () => {
    const sampleJson = {
      metadata: {
        run_id: 'press_2026-11-20_100000',
        cr_version: '158.0.8127.36',
        cr_channel: 'beta',
        browser_app_name: 'com.chrome.beta',
        browser_flags: [],
        cr_os_name: 'Android',
        cr_os_version: '17',
        android_build_fingerprint:
          'Generic/device/device:DEV/XX.000000.000/0000000:userdebug/dev-keys',
        android_build_id: 'XX.000000.000',
        dut_board: 'device',
        dut_model: 'Generic Device 14',
        system_machine: 'x64',
        system_ram_bytes: 34359738368,
        platform: 'adb',
        requested_browser: 'chrome-latest-beta',
        tag: '',
        web_tests_sha: '1111111111111111111111111111111111111111',
        web_tests_diff: '',
        crossbench_sha: '2222222222222222222222222222222222222222',
        crossbench_diff: '',
      },
      metrics: [
        {
          test_name: 'speedometer_3.1',
          variant: '',
          browser: 'chrome_v158_com.chrome.beta',
          metric: 'Score',
          values: [38.4, 39.1],
          units: 'score',
          improvement_direction: 'up',
        },
      ],
    };

    const map = parseDataset(JSON.stringify(sampleJson));
    assert.strictEqual(map.metadata['cr_version'], '158.0.8127.36');
    assert.strictEqual(map.metadata['cr_channel'], 'beta');
    assert.strictEqual(map.metadata['android_build_id'], 'XX.000000.000');
    assert.strictEqual(map.metadata['dut_board'], 'device');
    assert.strictEqual(map.metadata['requested_browser'], 'chrome-latest-beta');
    assert.deepStrictEqual(
        map.get('speedometer_3.1').get('Score').values,
        [38.4, 39.1],
    );
  });

  it('should accurately extract aggregation modes without mangling raw metric names', () => {
    assert.deepStrictEqual(
        extractAggMode('cuj.uma.lower_is_better-EventLatency.TotalLatency-p90'),
        {displayName: 'EventLatency.TotalLatency', aggMode: 'p90'},
    );
    assert.deepStrictEqual(
        extractAggMode('cuj.docs_tab_switches.tab_switch_latency.p90'),
        {displayName: 'cuj.docs_tab_switches.tab_switch_latency', aggMode: 'p90'},
    );
    assert.deepStrictEqual(
        extractAggMode(
            'cuj.common-metrics.cpu_usage_stat.p50_cputime-cpu.times.user_ns',
        ),
        {
          displayName:
          'cuj.common-metrics.cpu_usage_stat.cputime-cpu.times.user_ns',
          aggMode: 'p50',
        },
    );
    assert.deepStrictEqual(
        extractAggMode('cuj.common-metrics.meminfo.browser_pss_total_mb-1-End'),
        {
          displayName: 'cuj.common-metrics.meminfo.browser_pss_total_mb-1-End',
          aggMode: 'raw',
        },
    );
    assert.deepStrictEqual(
        extractAggMode('cuj.common-metrics.lmk_kill_count-1'),
        {displayName: 'cuj.common-metrics.lmk_kill_count-1', aggMode: 'raw'},
    );
    assert.deepStrictEqual(
        extractAggMode('uma.EventLatency.KeyPressed.TotalLatency-p90'),
        {displayName: 'EventLatency.KeyPressed.TotalLatency', aggMode: 'p90'},
    );
    assert.deepStrictEqual(
        extractAggMode(
            'cuj.meet_jank.Graphics.Smoothness.PercentDroppedFrames4.AllSequences-p90',
        ),
        {
          displayName:
          'cuj.meet_jank-Graphics.Smoothness.PercentDroppedFrames4.AllSequences',
          aggMode: 'p90',
        },
    );
    assert.deepStrictEqual(
        extractAggMode('cuj.docs_tab_switches.tab_switch_latency-p90'),
        {displayName: 'cuj.docs_tab_switches.tab_switch_latency', aggMode: 'p90'},
    );
  });

  it('should identify raw sample-series metrics and preserve iteration clusters', () => {
    assert.strictEqual(
        isSampleSeriesMetric('uma.EventLatency.KeyPressed.TotalLatency'),
        true,
    );
    // Value-count metrics include a `-<value_label>` suffix and are scalars.
    assert.strictEqual(
        isSampleSeriesMetric(
            'uma.Viz.DisplayCompositor.OverlayStrategy-kNoStrategyUsed',
        ),
        false,
    );
    assert.strictEqual(
        isSampleSeriesMetric(
            'cuj.uma.lower_is_better-EventLatency.KeyPressed.TotalLatency-p90',
        ),
        false,
    );
    assert.strictEqual(
        isSampleSeriesMetric(
            'cuj.meet_jank.Graphics.Smoothness.PercentDroppedFrames4.AllSequences',
        ),
        true,
    );
    assert.strictEqual(
        isSampleSeriesMetric(
            'cuj.meet_jank-Graphics.Smoothness.PercentDroppedFrames4.AllSequences-p90',
        ),
        false,
    );
    assert.strictEqual(
        isSampleSeriesMetric('cuj.docs_tab_switches.tab_switch_latency'),
        true,
    );
    assert.strictEqual(
        getSampleSeriesDisplayName('uma.EventLatency.KeyPressed.TotalLatency'),
        'EventLatency.KeyPressed.TotalLatency',
    );
    assert.strictEqual(
        getSampleSeriesDisplayName(
            'cuj.meet_jank.Graphics.Smoothness.PercentDroppedFrames4.AllSequences',
        ),
        'cuj.meet_jank-Graphics.Smoothness.PercentDroppedFrames4.AllSequences',
    );
    assert.strictEqual(
        getSampleSeriesDisplayName('cuj.docs_tab_switches.tab_switch_latency'),
        'cuj.docs_tab_switches.tab_switch_latency',
    );

    const sampleJson = {
      metrics: [
        {
          test_name: 'docs',
          metric: 'uma.EventLatency.KeyPressed.TotalLatency',
          values: [10, 20, 30],
          units: 'TIME_MICROS',
          improvement_direction: 'down',
        },
        {
          test_name: 'docs',
          metric: 'uma.EventLatency.KeyPressed.TotalLatency',
          values: [40, 50],
          units: 'TIME_MICROS',
          improvement_direction: 'down',
        },
      ],
    };
    const map = parseDataset(JSON.stringify(sampleJson));
    const entry = map
        .get('docs')
        .get('uma.EventLatency.KeyPressed.TotalLatency');
    assert.deepStrictEqual(entry.values, [10, 20, 30, 40, 50]);
    assert.deepStrictEqual(entry.iterations, [
      [10, 20, 30],
      [40, 50],
    ]);
  });
});
