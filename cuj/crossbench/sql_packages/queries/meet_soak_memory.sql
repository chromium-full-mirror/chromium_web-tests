-- Copyright 2026 The Chromium Authors
-- Use of this source code is governed by a BSD-style license that can be
-- found in the LICENSE file.

-- Memory growth of the browser during a long Meet call (soak test).
--
-- The `49p-soak-30m` variant of the `meet` CUJ records two meminfo snapshots
-- with the `meminfo` action, titled 'minute-5' and 'minute-30'. The metric is
-- the growth of the total PSS between the two snapshots.

DROP TABLE IF EXISTS meet_soak_meminfo;

CREATE PERFETTO TABLE meet_soak_meminfo AS
SELECT
  json_extract(detail, '$.title') AS title,
  sum(CAST(json_extract(p.value, '$.pss_total') AS REAL)) / 1024.0 AS pss_mb
FROM (
  SELECT
    ts,
    extract_arg(arg_set_id, 'debug.data.detail') AS detail
  FROM slice
  WHERE
    category = 'blink.user_timing' AND name = 'crossbench-meminfo'
) AS m, json_each(json_extract(m.detail, '$.processes')) AS p
GROUP BY
  m.ts,
  title;

DROP TABLE IF EXISTS meet_soak_memory_output;

CREATE PERFETTO TABLE meet_soak_memory_output AS
SELECT
  early.pss_mb AS pss_minute_5_mb,
  late.pss_mb AS pss_minute_30_mb,
  100.0 * (late.pss_mb - early.pss_mb) / early.pss_mb AS pss_growth_pct
FROM (
  SELECT
    pss_mb
  FROM meet_soak_meminfo
  WHERE
    title = 'minute-5'
) AS early, (
  SELECT
    pss_mb
  FROM meet_soak_meminfo
  WHERE
    title = 'minute-30'
) AS late;
