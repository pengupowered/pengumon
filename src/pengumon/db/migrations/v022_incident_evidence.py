"""v22: each incident keeps its own evidence (incident_evidence, incident_evidence_probes, incident_evidence_readings).

Fills them for every resolved incident from what is stored now, before the retention of the shared tables can take it
away: raw probes while `samples` has them, else the per-minute rollups, else a row that says there was nothing.

The copy below is a frozen version of what db/evidence.py did when v22 was written (the window the inspector shows, the
rows it keeps), so the live evidence code can change without changing this migration."""

import json
import logging
import math
import time
from typing import Optional, Sequence

import aiosqlite

from pengumon.db.migrations.frozen_samples import EVIDENCE_COPY_RAW, EVIDENCE_COPY_SLOTS
from pengumon.db.migrations.frozen_ddl import (
    CREATE_INCIDENT_EVIDENCE_PROBES_TABLE,
    CREATE_INCIDENT_EVIDENCE_READINGS_TABLE,
    CREATE_INCIDENT_EVIDENCE_TABLE,
)

logger = logging.getLogger("pengumon.db")

VERSION = 22

# The inspector's window around an incident, and what the evidence keeps of a long one (as of v22).
WINDOW_PADDING_SECONDS = 45.0
SNAPSHOT_PADDING_SECONDS = 120.0
SNAPSHOT_REACH_SECONDS = 900.0
INSPECT_RAW_MAX_SECONDS = 1800
EVIDENCE_RAW_EDGE_SECONDS = 900
_ROUTER, _LINE = "router", "line"
_ROUTER_FIELDS = ("status", "error_kind", "wan_rx_bytes", "wan_tx_bytes", "wan_rx_mbps", "wan_tx_mbps", "cpu_pct",
                  "mem_pct", "client_count", "model", "uptime_s", "cpu_temp_c", "wan_link_mbps")
_LINE_FIELDS = ("technology", "status", "error_kind", "errors_total", "errors_recent", "summary", "detail")
_COPY_MINUTES = """
INSERT INTO incident_evidence_probes (incident_id, target, ts, width, n, ok, lat_sum, lat_min, lat_max, jit_sum, jit_n)
SELECT ?, target, minute * 60, 60, n, ok, lat_sum, lat_min, lat_max, jit_sum, jit_n
FROM rollup_1m WHERE minute >= ? AND minute <= ?
"""


def _end_of(start_time: float, end_time: Optional[float], duration_seconds: Optional[float]) -> float:
    """When a resolved incident ended; one with no duration at all lasted 10 seconds."""
    if end_time:
        return end_time
    if duration_seconds:
        return start_time + duration_seconds
    return start_time + 10.0


async def _copy_probes(db: aiosqlite.Connection, incident_id: int, window_start: float, window_end: float) -> str:
    """Copies the probes of the window; returns the resolution they give ("none": nothing was stored)."""
    copied = 0
    mixed = False
    if window_end - window_start > INSPECT_RAW_MAX_SECONDS:
        # raw at both ends, 10-second slots between: whole slots, so the raw ends take the rest
        mid_lo = math.ceil((window_start + EVIDENCE_RAW_EDGE_SECONDS) / 10) * 10
        mid_hi = math.floor((window_end - EVIDENCE_RAW_EDGE_SECONDS) / 10) * 10
        mixed = mid_lo < mid_hi
    if mixed:
        for statement, lo, hi in ((EVIDENCE_COPY_RAW.format(op="<"), window_start, mid_lo),
                                  (EVIDENCE_COPY_SLOTS, mid_lo, mid_hi),
                                  (EVIDENCE_COPY_RAW.format(op="<="), mid_hi, window_end)):
            cursor = await db.execute(statement, (incident_id, lo, hi))
            copied += cursor.rowcount
    else:
        cursor = await db.execute(EVIDENCE_COPY_RAW.format(op="<="), (incident_id, window_start, window_end))
        copied = cursor.rowcount
    if copied > 0:
        return "mixed" if mixed else "raw"
    cursor = await db.execute(_COPY_MINUTES, (incident_id, int(window_start // 60), int(window_end // 60)))
    return "minute" if cursor.rowcount > 0 else "none"


def _payload(row: Sequence, names: Sequence[str]) -> str:
    return json.dumps({k: v for k, v in zip(names, row) if v is not None}, separators=(",", ":"))


async def _copy_readings(db: aiosqlite.Connection, incident_id: int, window_start: float, window_end: float) -> None:
    """The router's polls within SNAPSHOT_PADDING_SECONDS of the window and the modem's readings the inspector may show:
    those within the padding, or, for a device with none there, those within the poll interval (SNAPSHOT_REACH_SECONDS)."""
    pad = SNAPSHOT_PADDING_SECONDS
    async with db.execute(
        f"SELECT device_id, ts, {', '.join(_ROUTER_FIELDS)} FROM device_samples WHERE ts >= ? AND ts <= ?",
        (window_start - pad, window_end + pad),
    ) as cursor:
        rows = await cursor.fetchall()
    await db.executemany(
        "INSERT OR IGNORE INTO incident_evidence_readings (incident_id, kind, device_id, ts, payload) "
        "VALUES (?, ?, ?, ?, ?)",
        [(incident_id, _ROUTER, r[0], r[1], _payload(r[2:], _ROUTER_FIELDS)) for r in rows],
    )
    wide = SNAPSHOT_REACH_SECONDS
    async with db.execute(
        f"SELECT device_id, ts, {', '.join(_LINE_FIELDS)} FROM line_samples WHERE ts >= ? AND ts <= ? "
        "ORDER BY device_id, ts",
        (window_start - max(wide, pad), window_end + max(wide, pad)),
    ) as cursor:
        rows = await cursor.fetchall()
    inside = {r[0] for r in rows if window_start - pad <= r[1] <= window_end + pad}
    await db.executemany(
        "INSERT OR IGNORE INTO incident_evidence_readings (incident_id, kind, device_id, ts, payload) "
        "VALUES (?, ?, ?, ?, ?)",
        [(incident_id, _LINE, r[0], r[1], _payload(r[2:], _LINE_FIELDS)) for r in rows
         if r[0] not in inside or window_start - pad <= r[1] <= window_end + pad],
    )


async def _store_evidence(db: aiosqlite.Connection, incident_id: int, start_time: float, end_time: Optional[float],
                          duration_seconds: Optional[float]) -> Optional[str]:
    """Writes the evidence of one resolved incident unless it has some already. Returns the resolution written, None
    when there was a row. An incident with no probe left gets only its row."""
    async with db.execute("SELECT 1 FROM incident_evidence WHERE incident_id = ?", (incident_id,)) as cursor:
        if await cursor.fetchone() is not None:
            return None
    window_start = start_time - WINDOW_PADDING_SECONDS
    window_end = _end_of(start_time, end_time, duration_seconds) + WINDOW_PADDING_SECONDS
    resolution = await _copy_probes(db, incident_id, window_start, window_end)
    if resolution != "none":
        await _copy_readings(db, incident_id, window_start, window_end)
    await db.execute(
        "INSERT INTO incident_evidence (incident_id, written_at, window_start, window_end, resolution) "
        "VALUES (?, ?, ?, ?, ?)",
        (incident_id, time.time(), window_start, window_end, resolution),
    )
    return resolution


async def migrate(db: aiosqlite.Connection):
    """The tables, then the evidence of every resolved incident that has none. Idempotent: an incident with a row is
    skipped."""
    await db.execute(CREATE_INCIDENT_EVIDENCE_TABLE)
    await db.execute(CREATE_INCIDENT_EVIDENCE_PROBES_TABLE)
    await db.execute(CREATE_INCIDENT_EVIDENCE_READINGS_TABLE)
    async with db.execute(
        "SELECT id, start_time, end_time, duration_seconds FROM incidents WHERE resolved = 1 "
        "AND id NOT IN (SELECT incident_id FROM incident_evidence) ORDER BY id"
    ) as cursor:
        incidents = await cursor.fetchall()
    if not incidents:
        return
    started = time.monotonic()
    logger.info(f"Schema v22: keeping the evidence of {len(incidents)} incidents")
    counts = {}
    for incident_id, start_time, end_time, duration in incidents:
        resolution = await _store_evidence(db, incident_id, start_time, end_time, duration)
        counts[resolution] = counts.get(resolution, 0) + 1
    logger.info(f"Schema v22: incident evidence done ({time.monotonic() - started:.1f} s; {counts})")
