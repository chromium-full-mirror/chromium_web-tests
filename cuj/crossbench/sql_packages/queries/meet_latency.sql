-- Copyright 2026 The Chromium Authors
-- Use of this source code is governed by a BSD-style license that can be
-- found in the LICENSE file.

-- Latencies of Meet user actions recorded by Meet action blocks as
-- `performance.measure('meet-latency.<name>', ...)`, one row per measurement.
--
-- Examples: greenroom_ready, join_to_video, blur_ui, remote_mute, leave.

DROP TABLE IF EXISTS meet_latency_samples;

CREATE PERFETTO TABLE meet_latency_samples AS
SELECT
  substr(name, length('meet-latency.') + 1) AS latency_name,
  dur / 1e6 AS dur_ms
FROM slice
WHERE
  category = 'blink.user_timing' AND name GLOB 'meet-latency.*' AND dur >= 0;
