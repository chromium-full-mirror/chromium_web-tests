// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import test from 'node:test';
import assert from 'node:assert';
import {filterMetrics, getImportantMetricsForTest} from '../analyzer.js';
import {executeMcpTool} from '../mcp_tools.js';
import {getDisplayName} from '../parser.js';
import {
  createConfigLoader,
  parseTestAndVariant,
  resolveImportantMetrics,
} from '../web_tests_config.js';

test('parseTestAndVariant handles default, paren, and underscore formats', () => {
  const known = new Set(['docs', 'docs-tab-switches', 'jetstream_2.2']);

  assert.deepStrictEqual(parseTestAndVariant('docs', known), {
    test: 'docs',
    variant: 'default',
  });
  assert.deepStrictEqual(
      parseTestAndVariant('docs (with-background-cpu)', known),
      {test: 'docs', variant: 'with-background-cpu'},
  );
  assert.deepStrictEqual(
      parseTestAndVariant('docs_with-background-cpu', known),
      {test: 'docs', variant: 'with-background-cpu'},
  );
  assert.deepStrictEqual(parseTestAndVariant('jetstream_2.2', known), {
    test: 'jetstream_2.2',
    variant: 'default',
  });
  assert.deepStrictEqual(
      parseTestAndVariant('jetstream_2.2_perfetto-enabled', known),
      {test: 'jetstream_2.2', variant: 'perfetto-enabled'},
  );
  assert.deepStrictEqual(parseTestAndVariant('', known), {
    test: '',
    variant: 'default',
  });
});

test('resolveImportantMetrics enforces variant -> defaults -> index precedence', () => {
  const indexDefaults = {important_metrics: ['index_metric']};
  const config = {
    defaults: {important_metrics: ['default_a', 'default_b']},
    variants: {
      default: {},
      custom: {important_metrics: ['variant_only']},
      cleared: {important_metrics: []},
    },
  };

  assert.deepStrictEqual(
      resolveImportantMetrics(config, 'default', indexDefaults),
      ['default_a', 'default_b'],
  );
  assert.deepStrictEqual(
      resolveImportantMetrics(config, 'custom', indexDefaults),
      ['variant_only'],
  );
  assert.deepStrictEqual(
      resolveImportantMetrics(config, 'cleared', indexDefaults),
      [],
  );
  assert.deepStrictEqual(
      resolveImportantMetrics(
          {variants: {default: {}}},
          'default',
          indexDefaults,
      ),
      ['index_metric'],
  );
  assert.deepStrictEqual(
      resolveImportantMetrics({variants: {default: {}}}, 'default', null),
      [],
  );
});

test('createConfigLoader supports async browser preloading and embedded configs', async () => {
  const baseUrl = new URL(
      'https://example.com/cuj/crossbench/web-tests-index.hjson',
  );
  const files = new Map([
    [
      baseUrl.href,
      `{
        defaults: { important_metrics: ["global_metric"] }
        cujs: {
          sample: "./cujs/sample/web-tests-config.hjson"
        }
        benchmarks: {
          inline_bench: {
            defaults: { important_metrics: ["inline_a"] }
            variants: {
              default: {}
              alt: { important_metrics: ["inline_alt"] }
            }
          }
          inherits_index_defaults: {
            variants: {
              default: {}
            }
          }
        }
      }`,
    ],
    [
      'https://example.com/cuj/crossbench/cujs/sample/web-tests-config.hjson',
      `{
        defaults: { important_metrics: ["sample_default"] }
        variants: {
          default: {}
          override: { important_metrics: ["sample_override"] }
          empty: { important_metrics: [] }
        }
      }`,
    ],
  ]);

  const loader = createConfigLoader({
    indexUrl: baseUrl,
    readTextAsync: async (url) => {
      if (!files.has(url.href)) {
        throw new Error(`Not found: ${url.href}`);
      }
      return files.get(url.href);
    },
  });

  await loader.preloadTests([
    'sample',
    'sample (override)',
    'sample (empty)',
    'inline_bench',
    'inline_bench (alt)',
    'inherits_index_defaults',
    'unknown_test',
  ]);

  assert.deepStrictEqual(loader.getImportantMetrics('sample'), [
    'sample_default',
  ]);
  assert.deepStrictEqual(loader.getImportantMetrics('sample (override)'), [
    'sample_override',
  ]);
  assert.deepStrictEqual(loader.getImportantMetrics('sample (empty)'), []);
  assert.deepStrictEqual(loader.getImportantMetrics('inline_bench'), [
    'inline_a',
  ]);
  assert.deepStrictEqual(loader.getImportantMetrics('inline_bench (alt)'), [
    'inline_alt',
  ]);
  assert.deepStrictEqual(
      loader.getImportantMetrics('inherits_index_defaults'),
      ['global_metric'],
  );
  assert.deepStrictEqual(loader.getImportantMetrics('unknown_test'), []);
});

test('createConfigLoader supports optional internal index', async () => {
  const pubIndexUrl = new URL(
      'https://example.com/cuj/crossbench/web-tests-index.hjson',
  );
  const intIndexUrl = new URL(
      'https://example.com/internal/cuj/crossbench/web-tests-index.hjson',
  );
  const files = new Map([
    [
      pubIndexUrl.href,
      `{
        cujs: {
          pub_test: "./cujs/pub_test/web-tests-config.hjson"
        }
      }`,
    ],
    [
      'https://example.com/cuj/crossbench/cujs/pub_test/web-tests-config.hjson',
      `{
        defaults: { important_metrics: ["pub_metric"] }
        variants: { default: {} }
      }`,
    ],
  ]);

  const readTextSync = (url) => {
    if (!files.has(url.href)) {
      const err = new Error(`Not found: ${url.href}`);
      err.code = 'ENOENT';
      throw err;
    }
    return files.get(url.href);
  };

  // Absent internal index: only public tests load.
  const withoutInternal = createConfigLoader({
    indexUrl: pubIndexUrl,
    internalIndexUrl: intIndexUrl,
    readTextSync,
  });
  assert.deepStrictEqual(withoutInternal.getImportantMetrics('pub_test'), [
    'pub_metric',
  ]);
  assert.deepStrictEqual(withoutInternal.getImportantMetrics('int_test'), []);

  // Present internal index: both public and internal tests load.
  files.set(
      intIndexUrl.href,
      `{
        cujs: {
          int_test: "./cujs/int_test/web-tests-config.hjson"
        }
      }`,
  );
  files.set(
      'https://example.com/internal/cuj/crossbench/cujs/int_test/web-tests-config.hjson',
      `{
        defaults: { important_metrics: ["int_metric"] }
        variants: { default: {} }
      }`,
  );
  const withInternal = createConfigLoader({
    indexUrl: pubIndexUrl,
    internalIndexUrl: intIndexUrl,
    readTextSync,
  });
  assert.deepStrictEqual(withInternal.getImportantMetrics('pub_test'), [
    'pub_metric',
  ]);
  assert.deepStrictEqual(withInternal.getImportantMetrics('int_test'), [
    'int_metric',
  ]);
});

test('getImportantMetricsForTest loads from real repo web-tests-config.hjson', async () => {
  const docsMetrics = getImportantMetricsForTest('docs');
  assert.ok(docsMetrics.includes('EventLatency.KeyPressed.TotalLatency'));
  assert.deepStrictEqual(
      getImportantMetricsForTest('docs (with-background-cpu)'),
      docsMetrics,
  );
  assert.deepStrictEqual(
      getImportantMetricsForTest('docs_with-background-cpu'),
      docsMetrics,
  );

  assert.deepStrictEqual(getImportantMetricsForTest('speedometer_3.1'), [
    'Score',
  ]);
  assert.deepStrictEqual(
      getImportantMetricsForTest('speedometer_3.1 (perfetto-enabled)'),
      ['Score'],
  );
  assert.deepStrictEqual(getImportantMetricsForTest('loadline2-tablet'), [
    'TOTAL_SCORE',
  ]);
  assert.deepStrictEqual(getImportantMetricsForTest('loadline-tablet'), [
    'TOTAL_SCORE',
  ]);
  assert.ok(
      getImportantMetricsForTest('memory').includes(
          'playback_0/final_surviving_tabs_count',
      ),
  );

  // Per-variant overrides in real repo configs
  assert.ok(
      getImportantMetricsForTest('click-input-latency (mouse)').includes(
          'EventLatency.MousePressed.TotalLatency',
      ),
  );
  assert.ok(
      getImportantMetricsForTest('click-input-latency (touch)').includes(
          'EventLatency.GestureTap.TotalLatency',
      ),
  );
  assert.ok(
      getImportantMetricsForTest(
          'open-close (javaless-renderer-startup)',
      ).includes('javaless_renderer_startup_total_startup_ms'),
  );
  assert.deepStrictEqual(getImportantMetricsForTest('cpu-stress (1)'), [
    'cuj.cpu-stress.foreground_throughput-1',
  ]);
  assert.ok(
      getImportantMetricsForTest('cpu-stress (16)').includes(
          'cuj.cpu-stress.background_throughput-16',
      ),
  );

  assert.deepStrictEqual(getImportantMetricsForTest('drive-cleanup'), []);
  assert.deepStrictEqual(getImportantMetricsForTest('nonexistent-test'), []);

  const mcpResponse = await executeMcpTool(
      'get_important_metrics',
      {testName: 'docs (with-background-cpu)'},
      async () => null,
  );
  assert.deepStrictEqual(JSON.parse(mcpResponse.content[0].text), docsMetrics);
});

test('filterMetrics matches importantMetrics by exact display name only', () => {
  const results = [
    {metricName: 'score', originalMetricName: 'score', aggMode: 'raw'},
    {
      metricName: 'scoreLowerBound',
      originalMetricName: 'scoreLowerBound',
      aggMode: 'raw',
    },
    {
      metricName: 'Canvas Arcs/score',
      originalMetricName: 'Canvas Arcs/score',
      aggMode: 'raw',
    },
    {
      metricName: 'Browser.Tabs.TotalSwitchDuration3',
      originalMetricName:
        'cuj.uma.lower_is_better-Browser.Tabs.TotalSwitchDuration3-p90',
      aggMode: 'p90',
    },
    {
      metricName: 'Browser.Tabs.TotalSwitchDuration3.WithSavedFrames',
      originalMetricName:
        'cuj.uma.lower_is_better-Browser.Tabs.TotalSwitchDuration3.WithSavedFrames-p90',
      aggMode: 'p90',
    },
  ];

  const filteredScore = filterMetrics(results, {importantMetrics: ['score']});
  assert.deepStrictEqual(
      filteredScore.map((r) => r.metricName),
      ['score'],
  );

  const filteredTabs = filterMetrics(results, {
    importantMetrics: ['Browser.Tabs.TotalSwitchDuration3'],
  });
  assert.deepStrictEqual(
      filteredTabs.map((r) => r.metricName),
      ['Browser.Tabs.TotalSwitchDuration3'],
  );

  assert.strictEqual(
      getDisplayName(
          'cuj.meet_jank-Graphics.Smoothness.PercentDroppedFrames4.AllSequences-p90',
      ),
      'cuj.meet_jank-Graphics.Smoothness.PercentDroppedFrames4.AllSequences',
  );
});
