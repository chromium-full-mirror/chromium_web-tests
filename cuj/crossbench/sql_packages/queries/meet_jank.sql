-- Copyright 2026 The Chromium Authors
-- Use of this source code is governed by a BSD-style license that can be
-- found in the LICENSE file.
INCLUDE PERFETTO MODULE chrome.histograms;

DROP TABLE IF EXISTS meet_jank_samples;

CREATE PERFETTO TABLE meet_jank_samples AS
SELECT hist.name AS hist_name, hist.value AS value
FROM chrome_histograms AS hist
WHERE
  hist.name IN (
    'Graphics.Smoothness.PercentDroppedFrames3.AllSequences',
    'Graphics.Smoothness.PercentDroppedFrames4.AllSequences',
    'Graphics.Smoothness.Jank3.AllSequences'
  )
  AND hist.ts
  > (
    SELECT min(ts)
    FROM slice
    WHERE
      category = 'blink.user_timing'
      AND name = 'meet-joined'
  );

-- TODO(b/595374123): Remove legacy per-trace summary table once downstream
-- consumers migrate to meet_jank_samples.
DROP TABLE IF EXISTS meet_jank_output;

CREATE PERFETTO TABLE meet_jank_output AS
WITH
  summaries AS (
    SELECT
      hist_name,
      avg(value) AS "avg",
      count(*) AS "count",
      sum(value) AS "total",
      max(value) AS "max",
      percentile(value, 99) AS "p99",
      percentile(value, 95) AS "p95",
      percentile(value, 90) AS "p90",
      percentile(value, 75) AS "p75",
      percentile(value, 50) AS "p50"
    FROM meet_jank_samples
    GROUP BY
      hist_name
  )
SELECT hist_name, 'avg' AS agg_type, "avg" AS value FROM summaries
UNION ALL
SELECT hist_name, 'count' AS agg_type, "count" AS value FROM summaries
UNION ALL
SELECT hist_name, 'total' AS agg_type, "total" AS value FROM summaries
UNION ALL
SELECT hist_name, 'max' AS agg_type, "max" AS value FROM summaries
UNION ALL
SELECT hist_name, 'p99' AS agg_type, "p99" AS value FROM summaries
UNION ALL
SELECT hist_name, 'p95' AS agg_type, "p95" AS value FROM summaries
UNION ALL
SELECT hist_name, 'p90' AS agg_type, "p90" AS value FROM summaries
UNION ALL
SELECT hist_name, 'p75' AS agg_type, "p75" AS value FROM summaries
UNION ALL
SELECT hist_name, 'p50' AS agg_type, "p50" AS value FROM summaries;
