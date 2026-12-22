// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

export const AGG_MODES = [
  'all',
  'avg',
  'max',
  'min',
  'p50',
  'p75',
  'p90',
  'p95',
  'p99',
  'sum',
  'count',
  'stddev',
];

const UMA_SAMPLE_PREFIX = 'uma.';
const MEET_JANK_SAMPLE_PREFIX = 'cuj.meet_jank.';
const TAB_SWITCH_LATENCY_SAMPLES = 'cuj.docs_tab_switches.tab_switch_latency';

const UMA_PREFIXES = [
  'multiwindow-memory-stress.uma.lower_is_better-',
  'multiwindow-memory-stress.uma.higher_is_better-',
  // TODO(b/595374123): Remove legacy cuj.uma.* summary prefixes once
  // historical metrics.json compatibility is no longer needed.
  'cuj.uma.lower_is_better-',
  'cuj.uma.higher_is_better-',
  'cuj.uma_histogram_summaries-',
  UMA_SAMPLE_PREFIX,
];

export function isSampleSeriesMetric(metricName) {
  if (metricName === TAB_SWITCH_LATENCY_SAMPLES) return true;
  if (metricName.startsWith(UMA_SAMPLE_PREFIX) && !metricName.includes('-')) {
    return true;
  }
  if (
    metricName.startsWith(MEET_JANK_SAMPLE_PREFIX) &&
    !metricName.includes('-')
  ) {
    return true;
  }
  return false;
}

export function getSampleSeriesDisplayName(metricName) {
  if (metricName === TAB_SWITCH_LATENCY_SAMPLES) {
    return TAB_SWITCH_LATENCY_SAMPLES;
  }
  if (metricName.startsWith(MEET_JANK_SAMPLE_PREFIX)) {
    return (
      'cuj.meet_jank-' + metricName.substring(MEET_JANK_SAMPLE_PREFIX.length)
    );
  }
  if (metricName.startsWith(UMA_SAMPLE_PREFIX)) {
    return metricName.substring(UMA_SAMPLE_PREFIX.length);
  }
  return metricName;
}

function stripUmaPrefix(metricName) {
  if (metricName.startsWith(MEET_JANK_SAMPLE_PREFIX)) {
    return (
      'cuj.meet_jank-' + metricName.substring(MEET_JANK_SAMPLE_PREFIX.length)
    );
  }
  for (const prefix of UMA_PREFIXES) {
    if (metricName.startsWith(prefix)) {
      return metricName.substring(prefix.length);
    }
  }
  return metricName;
}

const ALIASES = {
  mean: 'avg',
  total: 'sum',
};

const ALL_MODES = [
  ...AGG_MODES.filter((m) => m !== 'all'),
  ...Object.keys(ALIASES),
];

export function extractAggMode(metricName) {
  const displayName = stripUmaPrefix(metricName);

  for (const rawMode of ALL_MODES) {
    const canonicalMode = ALIASES[rawMode] || rawMode;

    // Check for suffix -mode or .mode (e.g. -avg, -p90, .avg, .p90)
    if (
      displayName.endsWith('-' + rawMode) ||
      displayName.endsWith('.' + rawMode)
    ) {
      return {
        displayName: displayName.slice(0, -(rawMode.length + 1)),
        aggMode: canonicalMode,
      };
    }

    // Check for cpu_usage_stat embedded mode (e.g. .p50_cputime- or .mean_cputime-)
    const match = displayName.match(new RegExp(`\\.${rawMode}(_cputime\\b)`));
    if (match) {
      const newName = displayName.replace(match[0], '.' + match[1].slice(1));
      return {
        displayName: newName,
        aggMode: canonicalMode,
      };
    }
  }

  return {
    displayName: displayName,
    aggMode: 'raw',
  };
}

export function getDisplayName(metricName) {
  return extractAggMode(metricName).displayName;
}

export function getAggregationMode(metricName) {
  return extractAggMode(metricName).aggMode;
}

export function matchesAggMode(metricName, mode) {
  if (mode === 'all') return true;
  return getAggregationMode(metricName) === mode;
}

export function parseDataset(jsonInput) {
  const jsonStrings = Array.isArray(jsonInput) ? jsonInput : [jsonInput];
  const map = new Map();
  map.metadata = {};

  for (const jsonString of jsonStrings) {
    if (!jsonString) continue;
    const data = JSON.parse(jsonString);

    if (data.metadata) {
      Object.assign(map.metadata, data.metadata);
    }

    if (data.metrics) {
      for (const metric of data.metrics) {
        let testName = metric.test_name || 'Unknown_Test';
        if (
          metric.variant &&
          metric.variant !== 'default' &&
          metric.variant !== ''
        ) {
          testName = `${testName} (${metric.variant})`;
        }

        if (metric.browser && !map.metadata['cr_version']) {
          map.metadata['cr_version'] = metric.browser;
        }

        if (!map.has(testName)) {
          map.set(testName, new Map());
        }
        const testMap = map.get(testName);
        const metricName = metric.metric;

        const metadataPrefixes = [
          'cuj.common-metrics.system_info.',
          'cuj.common-metrics.browser_info.',
        ];
        const matchedPrefix = metadataPrefixes.find((p) =>
          metricName.startsWith(p),
        );
        if (matchedPrefix) {
          const keyValString = metricName.substring(matchedPrefix.length);
          const firstDashIdx = keyValString.indexOf('-');
          if (firstDashIdx !== -1) {
            const fullKey = keyValString.substring(0, firstDashIdx);
            const value = keyValString.substring(firstDashIdx + 1);

            const keyParts = fullKey.split('.');
            const actualKey = keyParts[keyParts.length - 1];
            if (value !== '') {
              map.metadata[actualKey] = value;
            }
            // String-dimension system_info/browser_info entries have dummy_value=1.0;
            // do not insert them as numeric performance metrics.
            continue;
          } else if (metric.values && metric.values.length > 0) {
            const keyParts = keyValString.split('.');
            const actualKey = keyParts[keyParts.length - 1];
            map.metadata[actualKey] = metric.values[0];
          }
        }

        if (!testMap.has(metricName)) {
          testMap.set(metricName, {
            values: [],
            iterations: [],
            units: metric.units || '',
            improvement_direction: metric.improvement_direction || '',
            isSampleSeries: false,
          });
        }

        const vals = Array.isArray(metric.values) ?
          metric.values :
          [metric.values];
        const numericVals = vals.map(Number).filter((v) => !isNaN(v));
        const entry = testMap.get(metricName);
        entry.isSampleSeries ||= metric.is_sample_series === true;
        entry.values.push(...numericVals);
        if (numericVals.length > 0) {
          entry.iterations.push(numericVals);
        }
      }
    }
  }

  return map;
}
