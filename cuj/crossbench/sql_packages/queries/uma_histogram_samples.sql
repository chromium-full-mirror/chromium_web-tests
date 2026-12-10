-- Copyright 2026 The Chromium Authors
-- Use of this source code is governed by a BSD-style license that can be
-- found in the LICENSE file.
INCLUDE PERFETTO MODULE chrome.histograms;

INCLUDE PERFETTO MODULE sql_packages.queries.uma_histogram_constants;

DROP TABLE IF EXISTS uma_histogram_raw_samples;

-- Raw UMA histogram samples queried by per-histogram specs in
-- uma_histogram_samples.textproto.
CREATE PERFETTO TABLE uma_histogram_raw_samples AS
SELECT name AS hist_name, value FROM chrome_histograms;

DROP TABLE IF EXISTS uma_histogram_value_counts;

-- Exact per-value counts queried by enum and small-cardinality per-frame
-- counter specs in uma_histogram_samples.textproto.
CREATE PERFETTO TABLE uma_histogram_value_counts AS
SELECT
  hist.name AS hist_name,
  COALESCE(enum_table.enum_name, CAST(hist.value AS TEXT)) AS value_label,
  count(*) AS "count"
FROM chrome_histograms AS hist
LEFT JOIN enum_table
  ON hist.name = enum_table.histogram_name
  AND hist.value = enum_table.enum_value
GROUP BY
  hist.name,
  value_label;
