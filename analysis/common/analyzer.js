// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {
  mean,
  max,
  percentile,
  percentileFromSorted,
  stddev,
  permutationTest,
  clusterPermutationTests,
  holmBonferroni,
} from './stats.js';
import {
  getDisplayName,
  getAggregationMode,
  getSampleSeriesDisplayName,
  isSampleSeriesMetric,
  matchesAggMode,
  parseDataset,
} from './parser.js';
import {
  getImportantMetricsFromConfig,
  loadImportantMetricsForTests,
} from './web_tests_config.js';

export {loadImportantMetricsForTests};

export function getBaselineTests(dataModel) {
  if (!dataModel || !dataModel.groups || dataModel.groups.length === 0) {
    return [];
  }

  return Array.from(dataModel.groups[0].metrics.keys()).sort();
}

export function getDatasetMismatches(dataModel) {
  const warnings = [];
  if (!dataModel || !dataModel.groups || dataModel.groups.length < 2) {
    return warnings;
  }

  const baselineGroup = dataModel.groups[0];
  const baselineTests = Array.from(baselineGroup.metrics.keys());

  for (let i = 1; i < dataModel.groups.length; i++) {
    const group = dataModel.groups[i];
    const groupTests = Array.from(group.metrics.keys());

    const baselineMissing = groupTests.filter(
        (test) => !baselineGroup.metrics.has(test),
    );
    const groupMissing = baselineTests.filter(
        (test) => !group.metrics.has(test),
    );

    const allMissing = [...baselineMissing, ...groupMissing].sort();

    if (allMissing.length > 0) {
      warnings.push({
        baselineName: baselineGroup.name,
        groupName: group.name,
        missingTests: allMissing,
      });
    }
  }
  return warnings;
}

export function buildDataModel(dataModel) {
  for (const group of dataModel.groups) {
    if (group._rawStrings) {
      group.metrics = parseDataset(group._rawStrings);
      delete group._rawStrings;
    }
  }
  return dataModel;
}

const POOLED_SAMPLE_PERCENTILES = [50, 75, 90, 95, 99];
const POOLED_SAMPLE_AGG_MODES = [
  'avg',
  'p50',
  'p75',
  'p90',
  'p95',
  'p99',
  'max',
];

function computeSampleStat(values, aggMode) {
  if (aggMode === 'avg') return mean(values);
  if (aggMode === 'max') return max(values);
  return percentile(values, Number(aggMode.slice(1)));
}

function computePooledStats(pooledValues) {
  if (pooledValues.length === 0) return null;
  const sorted = Float64Array.from(pooledValues);
  sorted.sort();
  const stats = {
    avg: mean(pooledValues),
    max: sorted[sorted.length - 1],
  };
  for (const p of POOLED_SAMPLE_PERCENTILES) {
    stats[`p${p}`] = percentileFromSorted(sorted, p);
  }
  return stats;
}

function buildComparisonDirection(change, improvementDirection) {
  let isRegression = false;
  let isImprovement = false;
  if (
    improvementDirection === 'up' ||
    improvementDirection === 'HIGHER_IS_BETTER'
  ) {
    if (change < 0) isRegression = true;
    if (change > 0) isImprovement = true;
  } else if (
    improvementDirection === 'down' ||
    improvementDirection === 'LOWER_IS_BETTER'
  ) {
    if (change > 0) isRegression = true;
    if (change < 0) isImprovement = true;
  }
  return {isRegression, isImprovement};
}

export function analyzeTestMetrics(testName, dataModel) {
  const groupMetrics = dataModel.groups.map(
      (group) => group.metrics.get(testName) || new Map(),
  );

  const allMetricNames = new Set();
  for (const metrics of groupMetrics) {
    for (const metricName of metrics.keys()) {
      allMetricNames.add(metricName);
    }
  }

  let results = [];
  // TODO(b/595374123): Remove supersededAggKeys deduplication once legacy
  // pre-aggregated UMA summary metrics are retired.
  // Track (displayName, aggMode) pairs computed from raw per-sample metrics
  // so legacy pre-aggregated summary rows are not duplicated alongside them.
  const supersededAggKeys = new Set();

  // Datasets gathered before `is_sample_series` was recorded are recognized by
  // metric name.
  const isSampleSeries = (metricName) => isSampleSeriesMetric(metricName) ||
      groupMetrics.some((metrics) => metrics.get(metricName)?.isSampleSeries);

  // First pass: process raw sample-series metrics using pooled quantiles and
  // iteration-level (cluster) permutation tests.
  for (const metricName of allMetricNames) {
    if (!isSampleSeries(metricName))
      continue;

    const groupDataList = groupMetrics.map((metrics) =>
      metrics.get(metricName),
    );
    const missingData = groupDataList.some((data) => !data);
    if (groupDataList.every((data) => !data)) continue;

    const displayName = getSampleSeriesDisplayName(metricName);
    const groupClustersList = groupDataList.map((data) => {
      if (!data) return [];
      if (Array.isArray(data.iterations) && data.iterations.length > 0) {
        return data.iterations;
      }
      return data.values.length > 0 ? [data.values] : [];
    });
    const groupValuesList = groupDataList.map((data) =>
      data ? data.values : [],
    );
    const groupCounts = groupClustersList.map((clusters) => clusters.length);
    const groupPooledStats = groupValuesList.map((vals) =>
      computePooledStats(vals),
    );

    const units = groupDataList.find((data) => data != null)?.units || '';
    const improvementDirection =
      groupDataList.find((data) => data != null)?.improvement_direction || null;

    // Run one shared cluster permutation pass per variant vs baseline across
    // all derived aggregations.
    const clusterPValuesByVariant = [];
    if (dataModel.groups.length >= 2) {
      const lClusters = groupClustersList[0];
      for (let i = 1; i < dataModel.groups.length; i++) {
        const rClusters = groupClustersList[i];
        const compMissingData = !groupDataList[0] || !groupDataList[i];
        const compInsufficientData =
          compMissingData || lClusters.length < 2 || rClusters.length < 2;
        if (!compInsufficientData) {
          clusterPValuesByVariant.push(
              clusterPermutationTests(
                  lClusters,
                  rClusters,
                  POOLED_SAMPLE_PERCENTILES,
              ),
          );
        } else {
          clusterPValuesByVariant.push(null);
        }
      }
    }

    for (const aggMode of POOLED_SAMPLE_AGG_MODES) {
      supersededAggKeys.add(`${displayName}\0${aggMode}`);

      const groupMeans = groupPooledStats.map((stats) =>
        stats ? stats[aggMode] : null,
      );
      const groupStddevs = groupClustersList.map((clusters) =>
        clusters.length > 1 ?
          stddev(clusters.map((c) => computeSampleStat(c, aggMode))) :
          0,
      );

      const comparisons = [];
      if (dataModel.groups.length >= 2) {
        const lStat = groupMeans[0];
        const lClusters = groupClustersList[0];
        for (let i = 1; i < dataModel.groups.length; i++) {
          const rStat = groupMeans[i];
          const rClusters = groupClustersList[i];
          const compMissingData = !groupDataList[0] || !groupDataList[i];
          const compInsufficientData =
            compMissingData || lClusters.length < 2 || rClusters.length < 2;

          let change = 0;
          let isRegression = false;
          let isImprovement = false;
          let pValue = null;

          if (!compMissingData) {
            change =
              lStat !== 0 && lStat !== null && rStat !== null ?
                (rStat - lStat) / lStat :
                0;
            ({isRegression, isImprovement} = buildComparisonDirection(
                change,
                improvementDirection,
            ));
            const pMap = clusterPValuesByVariant[i - 1];
            if (pMap) {
              pValue = pMap[aggMode];
            }
          }

          comparisons.push({
            change,
            isRegression,
            isImprovement,
            pValue,
            rawSignificant: pValue !== null && pValue <= 0.05,
            missingData: compMissingData,
            insufficientData: compInsufficientData,
          });
        }
      }

      results.push({
        metricName: displayName,
        originalMetricName: `${metricName}-${aggMode}`,
        aggMode,
        groupCounts,
        groupMeans,
        groupStddevs,
        groupValuesList,
        comparisons,
        improvementDirection,
        missingData,
        units,
      });
    }
  }

  // Second pass: standard scalar/summary metrics.
  for (const metricName of allMetricNames) {
    if (isSampleSeries(metricName))
      continue;

    const displayName = getDisplayName(metricName);
    const aggMode = getAggregationMode(metricName);
    if (supersededAggKeys.has(`${displayName}\0${aggMode}`)) {
      continue;
    }

    const groupDataList = groupMetrics.map((metrics) =>
      metrics.get(metricName),
    );
    const missingData = groupDataList.some((data) => !data);

    if (groupDataList.every((data) => !data)) {
      continue;
    }

    const groupValuesList = groupDataList.map((data) =>
      data ? data.values : [],
    );
    const groupCounts = groupValuesList.map((values) => values.length);
    const groupMeans = groupValuesList.map((values) =>
      values.length > 0 ? mean(values) : null,
    );
    const groupStddevs = groupValuesList.map((values) =>
      values.length > 1 ? stddev(values) : 0,
    );

    const units = groupDataList.find((data) => data != null)?.units || '';
    const improvementDirection =
      groupDataList.find((data) => data != null)?.improvement_direction || null;

    const comparisons = [];

    if (dataModel.groups.length >= 2) {
      const lMean = groupMeans[0];
      const lVals = groupValuesList[0];

      for (let i = 1; i < dataModel.groups.length; i++) {
        const rMean = groupMeans[i];
        const rVals = groupValuesList[i];
        const compMissingData = !groupDataList[0] || !groupDataList[i];
        const compInsufficientData =
          compMissingData || lVals.length < 2 || rVals.length < 2;

        let change = 0;
        let isRegression = false;
        let isImprovement = false;
        let pValue = null;

        if (!compMissingData) {
          change =
            lMean !== 0 && lMean !== null && rMean !== null ?
              (rMean - lMean) / lMean :
              0;

          ({isRegression, isImprovement} = buildComparisonDirection(
              change,
              improvementDirection,
          ));

          if (!compInsufficientData) {
            pValue = permutationTest(lVals, rVals);
          }
        }

        comparisons.push({
          change,
          isRegression,
          isImprovement,
          pValue,
          rawSignificant: pValue !== null && pValue <= 0.05,
          missingData: compMissingData,
          insufficientData: compInsufficientData,
        });
      }
    }

    results.push({
      metricName: displayName,
      originalMetricName: metricName,
      aggMode,
      groupCounts,
      groupMeans,
      groupStddevs,
      groupValuesList,
      comparisons,
      improvementDirection,
      missingData,
      units,
    });
  }

  if (dataModel.groups.length >= 2) {
    results = holmBonferroni(results);
  }

  return results;
}

export function filterSignificantChanges(results, options = {}) {
  const {includeRawSignificant = false} = options;
  return results.filter((m) => {
    if (!m.comparisons || m.comparisons.length === 0) return true;
    return m.comparisons.some(
        (c) =>
          c.significant === true ||
        (includeRawSignificant && c.rawSignificant === true) ||
        c.pValue === null,
    );
  });
}

export function getImportantMetricsForTest(testName) {
  return getImportantMetricsFromConfig(testName);
}

export function filterMetrics(results, options = {}) {
  const {
    aggMode = 'all',
    importantMetrics = [],
    displayAll = false,
    significantOnly = false,
    includeRawSignificant = false,
    searchQuery = '',
  } = options;

  let filtered = results.map((r) => ({
    ...r,
    comparisons: r.comparisons ? r.comparisons.map((c) => ({...c})) : undefined,
  }));

  // Filter by aggMode
  if (aggMode !== 'all') {
    filtered = filtered.filter((r) => {
      const isAggregated = r.aggMode !== 'raw';
      if (isAggregated && !matchesAggMode(r.originalMetricName, aggMode)) {
        return false;
      }
      return true;
    });
  }

  // Filter by importantMetrics (exact display-name match) and handle missing metrics
  if (!displayAll && importantMetrics.length > 0) {
    const aggFilteredNames = new Set(filtered.map((r) => r.metricName));
    const importantIndex = new Map();
    const finalResults = [];

    // Add missing important metrics
    for (let i = 0; i < importantMetrics.length; i++) {
      const important = importantMetrics[i];
      if (!importantIndex.has(important)) {
        importantIndex.set(important, i);
      }
      if (!aggFilteredNames.has(important)) {
        finalResults.push({
          metricName: important,
          originalMetricName: important,
          missingData: true,
        });
      }
    }

    // Add existing important metrics
    for (const r of filtered) {
      const idx = importantIndex.get(r.metricName);
      if (idx !== undefined) {
        r.orderIndex = idx;
        finalResults.push(r);
      }
    }

    finalResults.sort((a, b) => {
      if (a.orderIndex !== undefined && b.orderIndex !== undefined) {
        return a.orderIndex - b.orderIndex;
      }
      if (a.orderIndex !== undefined) return -1;
      if (b.orderIndex !== undefined) return 1;
      return a.metricName.localeCompare(b.metricName);
    });
    filtered = finalResults;
  } else {
    // Sort alphabetically if we are not forcing the important metrics order
    filtered = [...filtered];
    filtered.sort((a, b) => a.metricName.localeCompare(b.metricName));
  }

  if (searchQuery) {
    const q = searchQuery.toLowerCase();
    filtered = filtered.filter(
        (r) =>
          r.metricName.toLowerCase().includes(q) ||
        (r.originalMetricName &&
          r.originalMetricName.toLowerCase().includes(q)),
    );
  }

  // Re-evaluate Holm-Bonferroni significance on the filtered hypothesis family
  // so multiple-testing correction is not diluted across hundreds of unfiltered
  // UMA histogram buckets and unused aggregation modes.
  const withComparisons = filtered.filter(
      (r) => Array.isArray(r.comparisons) && r.comparisons.length > 0,
  );
  if (withComparisons.length > 0) {
    holmBonferroni(withComparisons);
  }

  if (significantOnly) {
    filtered = filterSignificantChanges(filtered, {includeRawSignificant});
  }

  return filtered;
}
