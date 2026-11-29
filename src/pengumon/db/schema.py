"""The SQL the running code needs now: the rollup statements the writers and the readers run, and the sample rounding they
share. The tables themselves are made by the migrations (db/migrations/), each with its own frozen SQL
(db/migrations/frozen_ddl.py): a migration never reads this module, so changing a statement here changes nothing an old
migration does to an old database (docs/storage.md)."""

from typing import Optional

# The device_samples columns that count the clients (added to the table by schema v10): the device rollups sum them.
DEVICE_SAMPLES_V10_COLUMNS = ("clients_online", "clients_wired", "clients_wifi_2g", "clients_wifi_5g",
                              "clients_wifi_other")


# (Re)computes the rollup_15m rows of every quarter in the minutes [?, ?) (both multiples of 15) from rollup_1m. A minute
# is dead when every probe in it was lost and it held at least `dead_probes` of them (probe_interval.dead_minute_probes
# of the interval in force when the row is written).
def upsert_rollup_15m_from_1m(dead_probes: int) -> str:
    return _UPSERT_ROLLUP_15M_FROM_1M.replace("{dead}", str(int(dead_probes)))


_UPSERT_ROLLUP_15M_FROM_1M = """
INSERT OR REPLACE INTO rollup_15m (quarter, target, n, ok, lat_sum, lat_min, lat_max, jit_sum, jit_n,
                                   p10_sum, p10_ok, p90_sum, p90_ok, dead_minutes)
SELECT minute / 15 AS quarter, target, SUM(n), SUM(ok), SUM(lat_sum), MIN(lat_min), MAX(lat_max), SUM(jit_sum), SUM(jit_n),
       SUM(lat_p10 * ok), SUM(CASE WHEN lat_p10 IS NOT NULL THEN ok END),
       SUM(lat_p90 * ok), SUM(CASE WHEN lat_p90 IS NOT NULL THEN ok END),
       SUM(CASE WHEN ok = 0 AND n >= {dead} THEN 1 ELSE 0 END)
FROM rollup_1m
WHERE minute >= ? AND minute < ?
GROUP BY quarter, target
"""


# The router's and the mesh's storage tiers (schema v21), and the rollups of the probes' samples (v2, v18, v21).
#
# The same pattern as the probes (rollup_1m, rollup_15m): the raw polls are kept `retention_days`, a minute tier
# `rollup_retention_days` and a quarter-hour tier `long_rollup_retention_days`. Sums and counts, never averages, so
# a bucket of any width merges raw polls, minutes and quarters exactly: avg = SUM(sum) / SUM(n). `<c>_n` counts the
# polls that measured the figure (NULL is not an idle line). The six figures of the router history chart, then the
# lowest WAN link speed, then the five client counts (each its own sum and count: a poll may carry only some).
DEVICE_ROLLUP_FIGURES = ("wan_rx_mbps", "wan_tx_mbps", "cpu_pct", "mem_pct", "client_count", "cpu_temp_c")
DEVICE_ROLLUP_CLIENT_COLUMNS = DEVICE_SAMPLES_V10_COLUMNS


def _device_rollup_select() -> str:
    """The aggregate columns (after the key columns) of a device rollup row, from raw device_samples rows."""
    parts = [f"SUM({c}), COUNT({c}), MAX({c})" for c in DEVICE_ROLLUP_FIGURES]
    parts.append("MIN(wan_link_mbps)")
    # the client counts of the polls that carry counts (the reading that sets clients_online sets them all)
    parts += [f"SUM(CASE WHEN clients_online IS NOT NULL THEN {c} END), "
              f"COUNT(CASE WHEN clients_online IS NOT NULL THEN {c} END)" for c in DEVICE_ROLLUP_CLIENT_COLUMNS]
    return ", ".join(parts)


_DEVICE_ROLLUP_COLUMN_NAMES = ", ".join(
    [f"{c}_{s}" for c in DEVICE_ROLLUP_FIGURES for s in ("sum", "n", "max")] + ["wan_link_min"]
    + [f"{c}_{s}" for c in DEVICE_ROLLUP_CLIENT_COLUMNS for s in ("sum", "n")])

# (Re)computes the device_rollup_1m rows of the minutes [?, ?) (seconds, both multiples of 60) of one device (?3) from
# its raw polls. Recomputing keeps the rows exact when a poll is replaced.
UPSERT_DEVICE_ROLLUP_1M_FROM_SAMPLES = (
    f"INSERT OR REPLACE INTO device_rollup_1m (device_id, minute, {_DEVICE_ROLLUP_COLUMN_NAMES}) "
    f"SELECT device_id, CAST(ts / 60 AS INTEGER) AS minute, {_device_rollup_select()} FROM device_samples "
    "WHERE device_id = ?3 AND ts >= ?1 AND ts < ?2 GROUP BY device_id, minute")


def _sum_columns() -> str:
    parts = [f"SUM({c}_sum), SUM({c}_n), MAX({c}_max)" for c in DEVICE_ROLLUP_FIGURES]
    parts.append("MIN(wan_link_min)")
    parts += [f"SUM({c}_sum), SUM({c}_n)" for c in DEVICE_ROLLUP_CLIENT_COLUMNS]
    return ", ".join(parts)


# (Re)computes the device_rollup_15m rows of the quarters in the minutes [?1, ?2) (both multiples of 15) from
# device_rollup_1m, for one device (?3).
UPSERT_DEVICE_ROLLUP_15M_FROM_1M = (
    f"INSERT OR REPLACE INTO device_rollup_15m (device_id, quarter, {_DEVICE_ROLLUP_COLUMN_NAMES}) "
    f"SELECT device_id, minute / 15 AS quarter, {_sum_columns()} FROM device_rollup_1m "
    "WHERE device_id = ?3 AND minute >= ?1 AND minute < ?2 GROUP BY device_id, quarter")


# (Re)computes the mesh_rollup_15m rows of the quarters touched by the raw readings in [?1, ?2) (seconds, multiples of
# 900), every device (?3 given: one).
UPSERT_MESH_ROLLUP_15M_FROM_SAMPLES = (
    "INSERT OR REPLACE INTO mesh_rollup_15m (device_id, quarter, node_id, clients_sum, clients_n, clients_max) "
    "SELECT device_id, CAST(ts / 900 AS INTEGER) AS quarter, node_id, SUM(clients), COUNT(clients), MAX(clients) "
    "FROM mesh_samples WHERE ts >= ?1 AND ts < ?2 AND (?3 IS NULL OR device_id = ?3) "
    "GROUP BY device_id, quarter, node_id")


def sample_cms(ms: Optional[float]) -> Optional[int]:
    """A latency or jitter in milliseconds as samples.latency_cms / jitter_cms: the nearest hundredth of a millisecond,
    halves away from zero, computed as SQLite computes CAST(ROUND(ms * 100) AS INTEGER) (it adds 0.5 to ms * 100 and
    truncates), so a value stored by the flush and one converted by the v25 migration are the same integer. None stays
    None. The prober's values are already whole hundredths (round(x, 2)): for them this is exact."""
    if ms is None:
        return None
    x = ms * 100
    return int(x + 0.5) if x >= 0 else -int(-x + 0.5)


# The rollup columns (n, ok, lat_sum, lat_min, lat_max, jit_sum, jit_n, lat_p10, lat_p90) of the samples of a subquery
# that has `rank` and `answered` (the probe's rank by latency among the answered probes of its group, and their count):
# the percentiles are nearest rank. Each row's milliseconds are summed, as before v25.
_ROLLUP_AGGREGATES = """
       COUNT(*), SUM(ok),
       SUM(CASE WHEN ok = 1 THEN latency_cms / 100.0 END),
       MIN(CASE WHEN ok = 1 THEN latency_cms / 100.0 END),
       MAX(CASE WHEN ok = 1 THEN latency_cms / 100.0 END),
       SUM(jitter_cms / 100.0), COUNT(jitter_cms),
       MIN(CASE WHEN ok = 1 AND rank * 10 >= answered THEN latency_cms / 100.0 END),
       MIN(CASE WHEN ok = 1 AND rank * 10 >= answered * 9 THEN latency_cms / 100.0 END)"""

# (Re)computes the rollup rows of every minute in [?, ?) from the raw samples. Recomputing instead of adding the batch
# keeps rollups exact when INSERT OR IGNORE drops a duplicate sample. Both bounds must be multiples of 60 so no minute
# is split.
UPSERT_ROLLUP_1M_FROM_SAMPLES = f"""
INSERT OR REPLACE INTO rollup_1m (minute, target, n, ok, lat_sum, lat_min, lat_max, jit_sum, jit_n, lat_p10, lat_p90)
SELECT minute, target,{_ROLLUP_AGGREGATES}
FROM (
    SELECT CAST(ts / 60 AS INTEGER) AS minute, target, ok, latency_cms, jitter_cms,
           ROW_NUMBER() OVER w AS rank, COUNT(*) OVER (PARTITION BY CAST(ts / 60 AS INTEGER), target, ok) AS answered
    FROM samples
    WHERE ts >= ? AND ts < ?
    WINDOW w AS (PARTITION BY CAST(ts / 60 AS INTEGER), target, ok ORDER BY latency_cms)
)
GROUP BY minute, target
"""


def slot_rows_from_samples(where: str) -> str:
    """A SELECT of rollup_10s rows (slot, target, n, ok, lat_sum, lat_min, lat_max, jit_sum, jit_n, lat_p10, lat_p90)
    computed from the raw samples that match `where` (a condition on ts), by the rules of UPSERT_ROLLUP_1M_FROM_SAMPLES:
    the percentiles are nearest rank over the slot's answered probes."""
    return f"""
SELECT slot, target,{_ROLLUP_AGGREGATES}
FROM (
    SELECT CAST(ts / 10 AS INTEGER) AS slot, target, ok, latency_cms, jitter_cms,
           ROW_NUMBER() OVER w AS rank, COUNT(*) OVER (PARTITION BY CAST(ts / 10 AS INTEGER), target, ok) AS answered
    FROM samples
    WHERE {where}
    WINDOW w AS (PARTITION BY CAST(ts / 10 AS INTEGER), target, ok ORDER BY latency_cms)
)
GROUP BY slot, target
"""


# (Re)computes the rollup_10s rows of every slot in [?, ?) (seconds, both multiples of 10) from the raw samples.
UPSERT_ROLLUP_10S_FROM_SAMPLES = (
    "INSERT OR REPLACE INTO rollup_10s (slot, target, n, ok, lat_sum, lat_min, lat_max, jit_sum, jit_n, lat_p10, lat_p90)"
    + slot_rows_from_samples("ts >= ? AND ts < ?")
)
