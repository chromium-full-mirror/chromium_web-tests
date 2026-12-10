-- Copyright 2025 The Chromium Authors
-- Use of this source code is governed by a BSD-style license that can be
-- found in the LICENSE file.
INCLUDE PERFETTO MODULE chrome.histograms;

DROP TABLE IF EXISTS tab_switch_latency_samples;

CREATE PERFETTO TABLE tab_switch_latency_samples AS
SELECT value AS dur
FROM chrome_histograms
WHERE
  name GLOB '*SwitchDuration3'
  AND ts
  > (
    SELECT min(ts)
    FROM slice
    WHERE
      cat = 'blink.user_timing'
      AND slice.name GLOB 'navigate_to_tab*'
  );

-- TODO(b/595374123): Remove legacy per-trace summary view once downstream
-- consumers migrate to tab_switch_latency_samples.
DROP VIEW IF EXISTS tab_switch_latency_output;

CREATE VIEW tab_switch_latency_output AS
SELECT
  avg(dur) AS avg_dur,
  max(dur) AS max_dur,
  percentile(dur, 90) AS p90_dur,
  percentile(dur, 50) AS p50_dur,
  -- Note that there *should* be 18 values per run, but we output the count here
  -- because there are cases where we get fewer values. Left as a follow-up
  -- to investigate why.
  count(dur) AS "count"
FROM tab_switch_latency_samples;
