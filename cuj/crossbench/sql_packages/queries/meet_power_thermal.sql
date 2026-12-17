-- Copyright 2026 The Chromium Authors
-- Use of this source code is governed by a BSD-style license that can be
-- found in the LICENSE file.

-- System-level CPU, power and thermal metrics for each measured phase of a
-- Meet CUJ. Phases are delimited by `performance.mark('meet-phase',
-- {detail: '<name>'})` marks emitted by the Meet action blocks. The first 10
-- seconds of every phase are skipped.
--
-- Requires the `linux.sys_stats` (stat + thermal) and `android.power` data
-- sources, which are enabled in the detailed and long-running trace configs.

INCLUDE PERFETTO MODULE android.battery;

INCLUDE PERFETTO MODULE android.power_rails;

DROP TABLE IF EXISTS meet_phase_windows;

CREATE PERFETTO TABLE meet_phase_windows AS
SELECT
  phase,
  start_ts + 10000000000 AS start_ts,
  end_ts
FROM (
  SELECT
    json_extract(extract_arg(arg_set_id, 'debug.data.detail'), '$') AS phase,
    ts AS start_ts,
    lead(ts) OVER (ORDER BY ts) AS end_ts
  FROM slice
  WHERE
    category = 'blink.user_timing' AND name = 'meet-phase'
)
WHERE
  phase NOT IN ('setup', 'in-call-setup', 'teardown')
  AND end_ts IS NOT NULL
  AND end_ts > start_ts + 10000000000;

-- System-wide CPU utilization from /proc/stat.
DROP TABLE IF EXISTS meet_phase_cpu;

CREATE PERFETTO TABLE meet_phase_cpu AS
WITH
  cpu_times AS (
    SELECT
      w.phase,
      cct.cpu,
      cct.name,
      max(c.value) - min(c.value) AS delta
    FROM counter AS c
    JOIN cpu_counter_track AS cct
      ON c.track_id = cct.id
    JOIN meet_phase_windows AS w
      ON c.ts >= w.start_ts AND c.ts <= w.end_ts
    WHERE
      cct.name GLOB 'cpu.times.*'
    GROUP BY
      w.phase,
      cct.cpu,
      cct.name
  )
SELECT
  phase,
  100.0 * (
    sum(delta) - sum(iif(name GLOB '*idle*' OR name GLOB '*io_wait*', delta, 0))
  ) / sum(delta) AS cpu_busy_pct
FROM cpu_times
GROUP BY
  phase
HAVING
  sum(delta) > 0;

-- Battery discharge power (only meaningful when running on battery).
DROP TABLE IF EXISTS meet_phase_battery;

CREATE PERFETTO TABLE meet_phase_battery AS
SELECT
  w.phase,
  avg(coalesce(b.power_mw, abs(b.current_ua * b.voltage_uv) / 1e9)) AS battery_power_mw
FROM android_battery_charge AS b
JOIN meet_phase_windows AS w
  ON b.ts >= w.start_ts AND b.ts <= w.end_ts
GROUP BY
  w.phase;

-- Sum of the average power of all power rails (ODPM).
DROP TABLE IF EXISTS meet_phase_rails;

CREATE PERFETTO TABLE meet_phase_rails AS
WITH
  per_rail AS (
    SELECT
      w.phase,
      r.power_rail_name,
      (max(r.energy_since_boot) - min(r.energy_since_boot)) / ((max(r.ts) - min(r.ts)) / 1e9) / 1000.0 AS power_mw
    FROM android_power_rails_counters AS r
    JOIN meet_phase_windows AS w
      ON r.ts >= w.start_ts AND r.ts <= w.end_ts
    GROUP BY
      w.phase,
      r.power_rail_name
    HAVING
      max(r.ts) > min(r.ts)
  )
SELECT
  phase,
  sum(power_mw) AS rails_power_mw
FROM per_rail
GROUP BY
  phase;

-- Thermal zone temperatures (sysfs thermal zones via linux.sys_stats).
DROP TABLE IF EXISTS meet_phase_thermal;

CREATE PERFETTO TABLE meet_phase_thermal AS
WITH
  per_zone AS (
    SELECT
      w.phase,
      t.name AS zone,
      max(c.value) AS max_c,
      avg(c.value) AS avg_c,
      max(c.value) - min(c.value) AS rise_c
    FROM counter AS c
    JOIN counter_track AS t
      ON c.track_id = t.id
    JOIN meet_phase_windows AS w
      ON c.ts >= w.start_ts AND c.ts <= w.end_ts
    WHERE
      t.type = 'thermal_temperature_sys'
    GROUP BY
      w.phase,
      t.name
  )
SELECT
  phase,
  max(max_c) AS thermal_max_c,
  max(avg_c) AS thermal_hottest_zone_avg_c
FROM per_zone
GROUP BY
  phase;

DROP TABLE IF EXISTS meet_power_thermal_output;

CREATE PERFETTO TABLE meet_power_thermal_output AS
SELECT
  w.phase,
  (w.end_ts - w.start_ts) / 1e9 AS duration_s,
  cpu.cpu_busy_pct,
  battery.battery_power_mw,
  rails.rails_power_mw,
  thermal.thermal_max_c,
  thermal.thermal_hottest_zone_avg_c
FROM meet_phase_windows AS w
LEFT JOIN meet_phase_cpu AS cpu
  USING (phase)
LEFT JOIN meet_phase_battery AS battery
  USING (phase)
LEFT JOIN meet_phase_rails AS rails
  USING (phase)
LEFT JOIN meet_phase_thermal AS thermal
  USING (phase);
