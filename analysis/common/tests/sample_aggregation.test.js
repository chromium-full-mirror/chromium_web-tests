// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, it} from 'node:test';
import assert from 'node:assert';
import {
  analyzeTestMetrics,
  buildDataModel,
  filterMetrics,
} from '../analyzer.js';

function makeDataset(metrics) {
  return JSON.stringify({metadata: {}, metrics});
}

describe('raw sample-series pooled aggregation', () => {
  it('computes pooled P90 instead of averaging per-iteration P90s and supersedes legacy summaries', () => {
    // 9 clean iterations (all 30ms) + 1 spiky iteration (half 30ms, half 300ms).
    // Naive average of per-iteration P90s = (9*30 + 1*300)/10 = 57ms.
    // True pooled distribution across 100 samples: 95 samples at 30ms, 5 at 300ms
    // => pooled P90 = 30ms, pooled P99 = 300ms, pooled avg = 43.5ms.
    const metrics = [];
    for (let i = 0; i < 9; i++) {
      metrics.push({
        test_name: 'docs',
        metric: 'uma.EventLatency.KeyPressed.TotalLatency',
        values: Array(10).fill(30),
        units: 'TIME_MICROS',
        improvement_direction: 'down',
      });
      // Legacy summary coexisting additively in the same dataset.
      metrics.push({
        test_name: 'docs',
        metric:
          'cuj.uma.lower_is_better-EventLatency.KeyPressed.TotalLatency-p90',
        values: [30],
        improvement_direction: 'down',
      });
      metrics.push({
        test_name: 'docs',
        metric:
          'cuj.uma.lower_is_better-EventLatency.KeyPressed.TotalLatency-count',
        values: [10],
        improvement_direction: 'down',
      });
    }
    metrics.push({
      test_name: 'docs',
      metric: 'uma.EventLatency.KeyPressed.TotalLatency',
      values: [...Array(5).fill(30), ...Array(5).fill(300)],
      units: 'TIME_MICROS',
      improvement_direction: 'down',
    });
    metrics.push({
      test_name: 'docs',
      metric:
        'cuj.uma.lower_is_better-EventLatency.KeyPressed.TotalLatency-p90',
      values: [300],
      improvement_direction: 'down',
    });
    metrics.push({
      test_name: 'docs',
      metric:
        'cuj.uma.lower_is_better-EventLatency.KeyPressed.TotalLatency-count',
      values: [10],
      improvement_direction: 'down',
    });
    // Summary-only metric (DrawToSwapUs) and value-count metric remain untouched.
    metrics.push({
      test_name: 'docs',
      metric: 'cuj.uma.lower_is_better-Compositing.Display.DrawToSwapUs-p90',
      values: [1200],
      improvement_direction: 'down',
    });
    metrics.push({
      test_name: 'docs',
      metric: 'uma.Viz.DisplayCompositor.OverlayStrategy-kNoStrategyUsed',
      values: [500],
      units: 'COUNT',
      improvement_direction: '',
    });

    const dataModel = buildDataModel({
      groups: [{name: 'baseline', _rawStrings: [makeDataset(metrics)]}],
    });
    const results = analyzeTestMetrics('docs', dataModel);

    // Exactly one P90 row for KeyPressed (legacy summary deduplicated).
    const keyP90Rows = results.filter(
        (r) =>
          r.metricName === 'EventLatency.KeyPressed.TotalLatency' &&
        r.aggMode === 'p90',
    );
    assert.strictEqual(keyP90Rows.length, 1);
    assert.strictEqual(keyP90Rows[0].groupMeans[0], 30);
    assert.strictEqual(keyP90Rows[0].units, 'TIME_MICROS');
    // groupCounts reflects 10 iterations, not 100 raw events.
    assert.strictEqual(keyP90Rows[0].groupCounts[0], 10);

    const keyP99 = results.find(
        (r) =>
          r.metricName === 'EventLatency.KeyPressed.TotalLatency' &&
        r.aggMode === 'p99',
    );
    assert.strictEqual(keyP99.groupMeans[0], 300);

    const keyAvg = results.find(
        (r) =>
          r.metricName === 'EventLatency.KeyPressed.TotalLatency' &&
        r.aggMode === 'avg',
    );
    assert.ok(Math.abs(keyAvg.groupMeans[0] - 43.5) < 1e-9);

    // Legacy count, summary-only DrawToSwapUs, and value-count rows are kept.
    assert.ok(
        results.some(
            (r) =>
              r.metricName === 'EventLatency.KeyPressed.TotalLatency' &&
          r.aggMode === 'count',
        ),
    );
    assert.ok(
        results.some(
            (r) =>
              r.metricName === 'Compositing.Display.DrawToSwapUs' &&
          r.aggMode === 'p90',
        ),
    );
    assert.ok(
        results.some(
            (r) =>
              r.originalMetricName ===
            'uma.Viz.DisplayCompositor.OverlayStrategy-kNoStrategyUsed' &&
          r.aggMode === 'raw',
        ),
    );
  });

  it('uses cluster-level counts and avoids pseudoreplication when comparing groups', () => {
    // Only 1 iteration per group (even with 50 samples each) must be flagged as
    // insufficientData rather than running a fake N=50 permutation test.
    const baseline = makeDataset([
      {
        test_name: 'docs',
        metric: 'uma.EventLatency.KeyPressed.TotalLatency',
        values: Array(50).fill(20),
        units: 'TIME_MICROS',
        improvement_direction: 'down',
      },
    ]);
    const exp = makeDataset([
      {
        test_name: 'docs',
        metric: 'uma.EventLatency.KeyPressed.TotalLatency',
        values: Array(50).fill(200),
        units: 'TIME_MICROS',
        improvement_direction: 'down',
      },
    ]);
    const dataModel = buildDataModel({
      groups: [
        {name: 'baseline', _rawStrings: [baseline]},
        {name: 'exp', _rawStrings: [exp]},
      ],
    });
    const results = analyzeTestMetrics('docs', dataModel);
    const p90 = results.find(
        (r) =>
          r.metricName === 'EventLatency.KeyPressed.TotalLatency' &&
        r.aggMode === 'p90',
    );
    assert.deepStrictEqual(p90.groupCounts, [1, 1]);
    assert.strictEqual(p90.comparisons[0].insufficientData, true);
    assert.strictEqual(p90.comparisons[0].pValue, null);
  });

  it('matches importantMetrics for meet_jank and tab_switch_latency raw samples', () => {
    const metrics = [];
    for (let i = 0; i < 3; i++) {
      metrics.push({
        test_name: 'meet',
        metric:
          'cuj.meet_jank.Graphics.Smoothness.PercentDroppedFrames4.AllSequences',
        values: [1, 2, 5 + i],
        units: 'PERCENTAGE',
        improvement_direction: 'down',
      });
      metrics.push({
        test_name: 'meet',
        metric: 'cuj.docs_tab_switches.tab_switch_latency',
        values: [100, 120, 150 + i * 10],
        units: 'TIME_MILLIS',
        improvement_direction: 'down',
      });
    }
    const dataModel = buildDataModel({
      groups: [{name: 'baseline', _rawStrings: [makeDataset(metrics)]}],
    });
    const results = analyzeTestMetrics('meet', dataModel);
    const filtered = filterMetrics(results, {
      aggMode: 'p90',
      importantMetrics: [
        'cuj.meet_jank-Graphics.Smoothness.PercentDroppedFrames4.AllSequences',
        'cuj.docs_tab_switches.tab_switch_latency',
      ],
    });
    assert.strictEqual(filtered.length, 2);
    assert.strictEqual(filtered[0].missingData, false);
    assert.strictEqual(filtered[0].units, 'PERCENTAGE');
    assert.strictEqual(filtered[1].missingData, false);
    assert.strictEqual(filtered[1].units, 'TIME_MILLIS');
  });

  it('pools metrics flagged with is_sample_series, whatever their name', () => {
    const metric = (values, isSampleSeries) => ({
      test_name: 'meet',
      metric: 'cuj.meet_latency-leave',
      values,
      units: 'TIME_MILLIS',
      improvement_direction: 'down',
      ...(isSampleSeries && {is_sample_series: true}),
    });
    const analyze = (isSampleSeries) => {
      const dataset = (value) => makeDataset([
        metric(Array(20).fill(value), isSampleSeries),
      ]);
      return analyzeTestMetrics(
          'meet', buildDataModel({
            groups: [
              {name: 'baseline', _rawStrings: [dataset(100)]},
              {name: 'exp', _rawStrings: [dataset(200)]},
            ],
          }));
    };

    const flagged = analyze(true);
    assert.deepStrictEqual(
        flagged.map((r) => r.aggMode),
        ['avg', 'p50', 'p75', 'p90', 'p95', 'p99', 'max'],
    );
    for (const r of flagged) {
      assert.strictEqual(r.metricName, 'cuj.meet_latency-leave');
      assert.deepStrictEqual(r.groupCounts, [1, 1]);
      assert.strictEqual(r.comparisons[0].insufficientData, true);
    }

    const unflagged = analyze(false);
    assert.deepStrictEqual(unflagged.map((r) => r.aggMode), ['raw']);
    assert.deepStrictEqual(unflagged[0].groupCounts, [20, 20]);
  });
});
