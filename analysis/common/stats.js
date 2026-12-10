// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

export function mean(arr) {
  if (arr.length === 0) return 0;
  return arr.reduce((a, b) => a + b, 0) / arr.length;
}

export function max(arr) {
  if (arr.length === 0) return 0;
  let m = arr[0];
  for (let i = 1; i < arr.length; i++) {
    if (arr[i] > m) m = arr[i];
  }
  return m;
}

// Computes the p-th percentile (0 <= p <= 100) from a pre-sorted numeric array
// using linear interpolation (R-7, matching Perfetto SQL percentile()).
export function percentileFromSorted(sorted, p) {
  const n = sorted.length;
  if (n === 0) return 0;
  if (n === 1) return sorted[0];
  const clamped = Math.min(100, Math.max(0, p));
  const pos = (clamped / 100) * (n - 1);
  const lo = Math.floor(pos);
  const hi = Math.ceil(pos);
  if (lo === hi) return sorted[lo];
  const frac = pos - lo;
  return sorted[lo] + frac * (sorted[hi] - sorted[lo]);
}

export function percentile(arr, p) {
  if (arr.length === 0) return 0;
  const sorted = Float64Array.from(arr);
  sorted.sort();
  return percentileFromSorted(sorted, p);
}

export function stddev(arr) {
  if (arr.length < 2) return 0;
  const m = mean(arr);
  const sumSq = arr.reduce((acc, v) => acc + (v - m) * (v - m), 0);
  return Math.sqrt(sumSq / (arr.length - 1));
}

// Number of ways to choose k of n, or Infinity once it exceeds `limit`.
function binomialUpTo(n, k, limit) {
  k = Math.min(k, n - k);
  let c = 1;
  for (let i = 1; i <= k; i++) {
    c = (c * (n - k + i)) / i;
    if (c > limit) return Infinity;
  }
  return Math.round(c);
}

// Simple permutation test for difference in means (two-tailed)
export function permutationTest(leftVals, rightVals, resamples = 5000) {
  const leftLen = leftVals.length;
  const rightLen = rightVals.length;
  const n = leftLen + rightLen;

  // Shift all values by a common offset before summing. Metrics often share
  // a large baseline (e.g. memory in MB) relative to the difference between
  // groups, and the rounding error of sums such as `total - leftSum` scales
  // with the magnitude of the values. Computing everything from the shifted
  // values keeps that error far below the tie tolerance below.
  const offset = leftVals[0];
  const combined = new Float64Array(n);
  let leftSum0 = 0;
  let maxAbs = 0;
  for (let j = 0; j < leftLen; j++) {
    const v = leftVals[j] - offset;
    combined[j] = v;
    leftSum0 += v;
    const av = Math.abs(v);
    if (av > maxAbs) maxAbs = av;
  }
  let rightSum0 = 0;
  for (let j = 0; j < rightLen; j++) {
    const v = rightVals[j] - offset;
    combined[leftLen + j] = v;
    rightSum0 += v;
    const av = Math.abs(v);
    if (av > maxAbs) maxAbs = av;
  }
  const total = leftSum0 + rightSum0;
  // Use the same formula as the permutations below so that the observed
  // split (and its mirror) always count as ties.
  const obsDiff = Math.abs(leftSum0 / leftLen - (total - leftSum0) / rightLen);
  // A difference within rounding noise of the values means "no difference".
  if (obsDiff <= maxAbs * 1e-14) return 1.0;
  // Tolerate rounding differences from summation order so permutations that
  // tie with the observed difference are still counted.
  const threshold = obsDiff * (1 - 1e-12);

  // Exact test: if there are no more possible splits than resamples (e.g. 252
  // for 5 vs 5), enumerate them all. This is exact and much cheaper.
  const numSplits = binomialUpTo(n, leftLen, resamples);
  if (numSplits !== Infinity) {
    const idx = Array.from({length: leftLen}, (_, j) => j);
    let count = 0;
    for (;;) {
      let leftSum = 0;
      for (let j = 0; j < leftLen; j++) leftSum += combined[idx[j]];
      const diff = Math.abs(leftSum / leftLen - (total - leftSum) / rightLen);
      if (diff >= threshold) count++;
      // Advance to the next combination in lexicographic order.
      let j = leftLen - 1;
      while (j >= 0 && idx[j] === n - leftLen + j) j--;
      if (j < 0) break;
      idx[j]++;
      for (let m = j + 1; m < leftLen; m++) idx[m] = idx[m - 1] + 1;
    }
    return count / numSplits;
  }

  // Monte Carlo: reuse a single buffer and shuffle it in place (copying the
  // array on every resample dominated the cost for tens of thousands of
  // metrics).
  let count = 0;
  for (let i = 0; i < resamples; i++) {
    // Partial Fisher-Yates: only the first leftLen slots need to be a uniform
    // random subset; the remaining values form the right group.
    let newLeftSum = 0;
    for (let j = 0; j < leftLen; j++) {
      const k = j + Math.floor(Math.random() * (n - j));
      const temp = combined[j];
      combined[j] = combined[k];
      combined[k] = temp;
      newLeftSum += combined[j];
    }
    const newRightSum = total - newLeftSum;

    const newDiff = Math.abs(newLeftSum / leftLen - newRightSum / rightLen);

    if (newDiff >= threshold) {
      count++;
    }
  }

  return count / resamples;
}

function poolClustersInto(clusters, indices, count, out) {
  let pos = 0;
  for (let i = 0; i < count; i++) {
    const cluster = clusters[indices[i]];
    for (let j = 0; j < cluster.length; j++) {
      out[pos++] = cluster[j];
    }
  }
  return pos;
}

// Iteration-level (cluster) permutation test for comparing pooled statistics
// (mean, max, and percentiles) across two groups of clustered raw samples.
// Permutes iteration labels rather than individual events to avoid
// pseudoreplication when samples within an iteration are correlated.
export function clusterPermutationTests(
    leftClusters,
    rightClusters,
    percentiles = [50, 75, 90, 95, 99],
    resamples = 5000,
) {
  const leftLen = leftClusters.length;
  const rightLen = rightClusters.length;
  const numClusters = leftLen + rightLen;
  const allClusters = [...leftClusters, ...rightClusters];

  let totalSamples = 0;
  let maxAbs = 0;
  const clusterSums = new Float64Array(numClusters);
  const clusterCounts = new Int32Array(numClusters);
  const clusterMaxes = new Float64Array(numClusters);

  // Shift values for the mean calculation to preserve precision with large
  // baselines, matching permutationTest().
  const offset = leftClusters[0][0];
  for (let i = 0; i < numClusters; i++) {
    const c = allClusters[i];
    let s = 0;
    let cm = -Infinity;
    for (let j = 0; j < c.length; j++) {
      const v = c[j];
      s += v - offset;
      if (v > cm) cm = v;
      const av = Math.abs(v);
      if (av > maxAbs) maxAbs = av;
    }
    clusterSums[i] = s;
    clusterCounts[i] = c.length;
    clusterMaxes[i] = cm;
    totalSamples += c.length;
  }

  let totalSum = 0;
  for (let i = 0; i < numClusters; i++) totalSum += clusterSums[i];

  const leftBuf = new Float64Array(totalSamples);
  const rightBuf = new Float64Array(totalSamples);
  const allIdx = Int32Array.from({length: numClusters}, (_, i) => i);

  // Compute observed differences.
  const obsLeftLen = poolClustersInto(allClusters, allIdx, leftLen, leftBuf);
  const obsRightIdx = allIdx.subarray(leftLen);
  const obsRightLen = poolClustersInto(
      allClusters,
      obsRightIdx,
      rightLen,
      rightBuf,
  );
  const obsLeftSlice = leftBuf.subarray(0, obsLeftLen);
  const obsRightSlice = rightBuf.subarray(0, obsRightLen);
  obsLeftSlice.sort();
  obsRightSlice.sort();

  let obsLeftSum = 0;
  let obsLeftMax = -Infinity;
  for (let i = 0; i < leftLen; i++) {
    obsLeftSum += clusterSums[i];
    if (clusterMaxes[i] > obsLeftMax) obsLeftMax = clusterMaxes[i];
  }
  let obsRightMax = -Infinity;
  for (let i = leftLen; i < numClusters; i++) {
    if (clusterMaxes[i] > obsRightMax) obsRightMax = clusterMaxes[i];
  }

  const statKeys = ['avg', 'max', ...percentiles.map((p) => `p${p}`)];
  const obsDiffs = new Float64Array(statKeys.length);
  obsDiffs[0] = Math.abs(
      obsLeftSum / obsLeftLen - (totalSum - obsLeftSum) / obsRightLen,
  );
  obsDiffs[1] = Math.abs(obsLeftMax - obsRightMax);
  for (let k = 0; k < percentiles.length; k++) {
    const p = percentiles[k];
    obsDiffs[2 + k] = Math.abs(
        percentileFromSorted(obsLeftSlice, p) -
        percentileFromSorted(obsRightSlice, p),
    );
  }

  const tol = maxAbs * 1e-14;
  const thresholds = new Float64Array(statKeys.length);
  const counts = new Int32Array(statKeys.length);
  let needsPercentilePerm = false;
  for (let k = 0; k < statKeys.length; k++) {
    thresholds[k] = obsDiffs[k] * (1 - 1e-12);
    if (k >= 2 && obsDiffs[k] > tol) {
      needsPercentilePerm = true;
    }
  }

  const evaluateSplit = (leftIndices, rightIndices) => {
    let lSum = 0;
    let lCount = 0;
    let lMax = -Infinity;
    for (let i = 0; i < leftLen; i++) {
      const ci = leftIndices[i];
      lSum += clusterSums[ci];
      lCount += clusterCounts[ci];
      if (clusterMaxes[ci] > lMax) lMax = clusterMaxes[ci];
    }
    const rCount = totalSamples - lCount;
    const rSum = totalSum - lSum;
    if (
      obsDiffs[0] > tol &&
      Math.abs(lSum / lCount - rSum / rCount) >= thresholds[0]
    ) {
      counts[0]++;
    }
    if (obsDiffs[1] > tol) {
      let rMax = -Infinity;
      for (let i = 0; i < rightLen; i++) {
        const ci = rightIndices[i];
        if (clusterMaxes[ci] > rMax) rMax = clusterMaxes[ci];
      }
      if (Math.abs(lMax - rMax) >= thresholds[1]) {
        counts[1]++;
      }
    }
    if (needsPercentilePerm) {
      const lLen = poolClustersInto(allClusters, leftIndices, leftLen, leftBuf);
      const rLen = poolClustersInto(
          allClusters,
          rightIndices,
          rightLen,
          rightBuf,
      );
      const lSlice = leftBuf.subarray(0, lLen);
      const rSlice = rightBuf.subarray(0, rLen);
      lSlice.sort();
      rSlice.sort();
      for (let k = 0; k < percentiles.length; k++) {
        if (obsDiffs[2 + k] <= tol) continue;
        const p = percentiles[k];
        const diff = Math.abs(
            percentileFromSorted(lSlice, p) - percentileFromSorted(rSlice, p),
        );
        if (diff >= thresholds[2 + k]) {
          counts[2 + k]++;
        }
      }
    }
  };

  const numSplits = binomialUpTo(numClusters, leftLen, resamples);
  let totalDraws = numSplits;
  if (numSplits !== Infinity) {
    const idx = Int32Array.from({length: leftLen}, (_, j) => j);
    const rightIdx = new Int32Array(rightLen);
    const inLeft = new Uint8Array(numClusters);
    for (;;) {
      inLeft.fill(0);
      for (let j = 0; j < leftLen; j++) inLeft[idx[j]] = 1;
      let rPos = 0;
      for (let c = 0; c < numClusters; c++) {
        if (!inLeft[c]) rightIdx[rPos++] = c;
      }
      evaluateSplit(idx, rightIdx);

      let j = leftLen - 1;
      while (j >= 0 && idx[j] === numClusters - leftLen + j) j--;
      if (j < 0) break;
      idx[j]++;
      for (let m = j + 1; m < leftLen; m++) idx[m] = idx[m - 1] + 1;
    }
  } else {
    totalDraws = resamples;
    const perm = Int32Array.from({length: numClusters}, (_, i) => i);
    const leftView = perm.subarray(0, leftLen);
    const rightView = perm.subarray(leftLen);
    for (let r = 0; r < resamples; r++) {
      for (let j = 0; j < leftLen; j++) {
        const k = j + Math.floor(Math.random() * (numClusters - j));
        const tmp = perm[j];
        perm[j] = perm[k];
        perm[k] = tmp;
      }
      evaluateSplit(leftView, rightView);
    }
  }

  const pValues = {};
  for (let k = 0; k < statKeys.length; k++) {
    pValues[statKeys[k]] = obsDiffs[k] <= tol ? 1.0 : counts[k] / totalDraws;
  }
  return pValues;
}

// Holm-Bonferroni correction (FWER)
export function holmBonferroni(results) {
  if (results.length === 0) return results;
  const numVariants = results[0].comparisons ?
    results[0].comparisons.length :
    0;

  for (let v = 0; v < numVariants; v++) {
    const valid = [];
    for (let i = 0; i < results.length; i++) {
      const comp = results[i].comparisons[v];
      if (comp && !comp.insufficientData) {
        valid.push(comp);
      } else if (comp) {
        comp.significant = false;
      }
    }

    // Sort valid by p-value ascending
    valid.sort((a, b) => a.pValue - b.pValue);
    const m = valid.length;

    let rejectNull = true;
    for (let i = 0; i < m; i++) {
      const adjustedAlpha = 0.05 / (m - i);
      if (rejectNull && valid[i].pValue <= adjustedAlpha) {
        valid[i].significant = true;
      } else {
        rejectNull = false;
        valid[i].significant = false;
      }
    }
  }

  return results;
}
