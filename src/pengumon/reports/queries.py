"""SQL only the reports use, on the rollups. Each function takes the repository and goes through its public
`flush_samples()`, `read()`, `target_key()` and `shown()` (hops removed from the path are left out), so the repository
itself holds no report-specific query.

Days and hours are the wall clock's in the zone the caller passes (timeofday.viewer_zone): a named zone follows daylight
saving, so the day the clocks go back has 25 hours (its repeated hour counts twice in that hour's bucket) and the day
they go forward 23.

The day, hour and block totals read the quarter-hour rollups (rollup_15m) for the whole quarters of the window and the
per-minute ones (rollup_1m) for its partial quarters (db/rollups.py), which gives the per-minute answer exactly while
rollup_1m covers the window. Where it no longer does (older than rollup_retention_days), a window edge that is not on a
quarter is rounded out to the quarter. A zone whose offset is not whole quarter hours (a fixed offset of an odd
number of minutes) is read from rollup_1m alone, as before."""

import asyncio
import json
import re
import time
from datetime import timezone, tzinfo
from typing import Any, AsyncIterator, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from pengumon.probe_interval import dead_minute_probes
from pengumon.db.rollups import dead_minute_sql, local_time_sql, merged_rows_sql, minute_floor, quarter_aligned
from pengumon.incidents.loss import probe_window
from pengumon.timeofday import clock_changes, utc_offset
from pengumon.reports.repository_views import QueriesRepository


def local_seconds_sql(tz: tzinfo, start_time: float, end_time: float) -> Tuple[str, List[int]]:
    """(SQL, parameters) for the wall-clock time in `tz` of rollup_1m's `minute`, as seconds since 1970 read as if the
    clock were UTC (so strftime(..., 'unixepoch') prints the local date and hour, and dividing by 86400 counts local
    days). Correct for the minutes start_time .. end_time: one CASE arm per daylight-saving change in between."""
    changes = clock_changes(tz, start_time, end_time)
    if not changes:
        return "(minute * 60 + ?)", [utc_offset(start_time, tz)]
    params: List[int] = []
    for at, before, _ in changes:
        params += [int(at // 60), int(before)]
    params.append(int(changes[-1][2]))
    arms = " ".join("WHEN minute < ? THEN ?" for _ in changes)
    return f"(minute * 60 + CASE {arms} ELSE ? END)", params


async def loss_grid_rows(repository: "QueriesRepository", start_time: float, tz: tzinfo = timezone.utc, exclude: Iterable[str] = (), *,
                         per_day: bool = True, weekday: bool = False, now: Optional[float] = None,
                         home: Iterable[str] = ()) -> List[Dict[str, Any]]:
    """Probes sent and lost per calendar day and hour on the clock in `tz` since start_time, all targets together but
    the ones in `exclude` (target keys: the hops that ignore ping) and the hops removed from the path, from the
    rollups (see the module docstring). per_day=False: per hour of the day alone ("day" is ""), the reliability
    report's loss by hour. weekday=True: per day of the week alone ("day" is "0" Monday to "6" Sunday), the long
    ranges' fold, summed in SQL. Only the hours that have probes are returned.

    `home`: the router's and gateway's target keys. `lost_past_home` is then the loss that did not start there: of every
    other target, what it lost above the share the worst of these lost in the same hour (a restart of the router loses the
    probes of everything behind it as well), and nothing of these themselves."""
    await repository.flush_samples()
    end_time = now or time.time()
    async with repository.read() as db:
        if quarter_aligned(tz, start_time, end_time):
            # summed per local hour first (whole quarters), then the hour's date and number from one strftime each
            rows_sql, rows_params = merged_rows_sql(("n", "ok"), int(start_time // 60), None, await minute_floor(db))
            local, params = local_time_sql(tz, start_time, end_time)
            day = ("(CAST(strftime('%w', h * 3600, 'unixepoch') AS INTEGER) + 6) % 7" if weekday
                   else "strftime('%Y-%m-%d', h * 3600, 'unixepoch')" if per_day else "''")
            sql = f"""
                SELECT {day} AS day, CAST(strftime('%H', h * 3600, 'unixepoch') AS INTEGER) AS hour,
                       target, SUM(sent), SUM(lost)
                FROM (SELECT {local} / 3600 AS h, target, SUM(n) AS sent, SUM(n) - SUM(ok) AS lost
                      FROM ({rows_sql}) GROUP BY h, target)
                GROUP BY day, hour, target
            """
            params = [*params, *rows_params]
        else:
            local, params = local_seconds_sql(tz, start_time, end_time)
            day = ("(CAST(strftime('%w', t, 'unixepoch') AS INTEGER) + 6) % 7" if weekday
                   else "strftime('%Y-%m-%d', t, 'unixepoch')" if per_day else "''")
            sql = f"""
                SELECT {day} AS day, CAST(strftime('%H', t, 'unixepoch') AS INTEGER) AS hour,
                       target, SUM(n), SUM(n) - SUM(ok)
                FROM (SELECT {local} AS t, target, n, ok FROM rollup_1m WHERE minute >= ?)
                GROUP BY day, hour, target
            """
            params = [*params, int(start_time // 60)]
        async with db.execute(sql, params) as cursor:
            rows = await cursor.fetchall()
    skip = set(exclude) | set(getattr(repository, "hidden_targets", ()))  # and the hops removed from the path
    at_home = set(home)
    cells: Dict[tuple, List[Tuple[bool, int, int]]] = {}
    for d, h, target, sent, lost in rows:
        name = repository.target_key(target)
        if name not in skip:
            cells.setdefault((d, h), []).append((name in at_home, sent, lost))
    out = []
    for (d, h), hops in cells.items():
        share = max((lost / sent for own, sent, lost in hops if own and sent), default=0.0)
        past = sum(max(0, round(lost - sent * share)) for own, sent, lost in hops if not own)
        out.append({"day": str(d) if weekday else d, "hour": h, "sent": sum(s for _, s, _ in hops),
                    "lost": sum(l for _, _, l in hops), "lost_past_home": past})
    return out


async def oldest_probe_time(repository: "QueriesRepository") -> Optional[float]:
    """The start (epoch seconds) of the oldest stored probe rollup, to the minute where the per-minute tier still holds it, else to the quarter hour; None while nothing is
    stored."""
    await repository.flush_samples()
    async with repository.read() as db:
        async with db.execute("SELECT (SELECT MIN(minute) FROM rollup_1m) * 60.0, "
                              "(SELECT MIN(quarter) FROM rollup_15m) * 900.0") as cursor:
            row = await cursor.fetchone()
    minute, quarter = row
    # the minute rollups are exact; when they no longer reach back to the oldest quarter, that quarter's start
    if minute is not None and (quarter is None or minute < quarter + 900):
        return minute
    return quarter


async def hourly_loss(repository: "QueriesRepository", start_time: float, tz: tzinfo = timezone.utc, exclude: Iterable[str] = (),
                      now: Optional[float] = None) -> List[Dict[str, Any]]:
    """Probes sent and lost per hour of the day (0-23, on the clock in `tz`) since start_time, hour order: the loss
    grid's rows (loss_grid_rows, the same hops left out) summed over the days."""
    rows = await loss_grid_rows(repository, start_time, tz, exclude, per_day=False, now=now)
    return [{"hour": r["hour"], "sent": r["sent"], "lost": r["lost"]} for r in sorted(rows, key=lambda r: r["hour"])]


async def daily_availability(repository: "QueriesRepository", start_time: float, tz: tzinfo = timezone.utc,
                             now: Optional[float] = None) -> List[Dict[str, Any]]:
    """Probes sent and answered per target and calendar day (on the clock in `tz`) since start_time, day order, from
    the rollups (see the module docstring); hops removed from the path are left out."""
    await repository.flush_samples()
    end_time = now or time.time()
    async with repository.read() as db:
        if quarter_aligned(tz, start_time, end_time):
            rows_sql, rows_params = merged_rows_sql(("n", "ok"), int(start_time // 60), None, await minute_floor(db))
            local, params = local_time_sql(tz, start_time, end_time)
            sql = f"""
                SELECT target, strftime('%Y-%m-%d', d * 86400, 'unixepoch') AS day, sent, ok
                FROM (SELECT {local} / 86400 AS d, target, SUM(n) AS sent, SUM(ok) AS ok
                      FROM ({rows_sql}) GROUP BY d, target)
                ORDER BY day
            """
            params = [*params, *rows_params]
        else:
            local, params = local_seconds_sql(tz, start_time, end_time)
            sql = f"""
                SELECT target, strftime('%Y-%m-%d', t, 'unixepoch') AS day, SUM(n), SUM(ok)
                FROM (SELECT {local} AS t, target, n, ok FROM rollup_1m WHERE minute >= ?)
                GROUP BY target, day
                ORDER BY day
            """
            params = [*params, int(start_time // 60)]
        async with db.execute(sql, params) as cursor:
            rows = await cursor.fetchall()
    return repository.shown([{"target_id": repository.target_key(t), "day": day, "sent": sent, "ok": ok}
                             for t, day, sent, ok in rows])


async def block_stats(repository: "QueriesRepository", start_time: float, end_time: float, block_seconds: int,
                      tz: tzinfo = timezone.utc, block_offset: int = 0) -> List[Dict[str, Any]]:
    """Probes sent and answered per target and block of the minutes [start_time, end_time), from the rollups
    (quarter hours inside, minutes at the edges: see the module docstring). Block k covers the seconds
    k * block_seconds to (k + 1) * block_seconds on the clock in `tz` (counted from 1970-01-01 00:00 on that clock), so
    with block_seconds 86400 block k is local day k, 23 or 25 hours long on a day the clocks change. `dead_minutes`
    counts the minutes in which every probe was lost (of at least probe_interval.dead_minute_probes of them at the
    repository's probe interval: 10 at 1 s and 2 s, fewer at a longer one). `block_offset` shifts the blocks' origin:
    block k covers (k * block_seconds - block_offset) to ((k + 1) * block_seconds - block_offset) of that clock, so
    with block_seconds 604800 and block_offset 259200 (3 days: 1970-01-01 was a Thursday) block k is the local week
    that begins on a Monday. Blocks without rollups are not returned."""
    await repository.flush_samples()
    block = int(block_seconds)
    shift = int(block_offset)
    dead_probes = dead_minute_probes(getattr(repository, "probe_interval_seconds", 1.0))
    async with repository.read() as db:
        if block % 900 == 0 and quarter_aligned(tz, start_time, end_time):
            rows_sql, rows_params = merged_rows_sql(("n", "ok", "dead"), int(start_time // 60), int(end_time // 60),
                                                    await minute_floor(db), dead_probes=dead_probes)
            local, params = local_time_sql(tz, start_time, end_time)
            sql = f"""
                SELECT target, ({local} + {shift}) / {block} AS block, SUM(n), SUM(ok), SUM(dead)
                FROM ({rows_sql})
                GROUP BY target, block
            """
            params = [*params, *rows_params]
        else:
            local, params = local_seconds_sql(tz, start_time, end_time)
            sql = f"""
                SELECT target, ({local} + {shift}) / {block} AS block, SUM(n), SUM(ok),
                       SUM({dead_minute_sql(dead_probes)})
                FROM rollup_1m
                WHERE minute >= ? AND minute < ?
                GROUP BY target, block
            """
            params = [*params, int(start_time // 60), int(end_time // 60)]
        async with db.execute(sql, params) as cursor:
            rows = await cursor.fetchall()
    return repository.shown([{"target_id": repository.target_key(t), "block": blk, "sent": n, "ok": ok, "dead_minutes": dead}
                             for t, blk, n, ok, dead in rows])


MINUTE_ROWS_THREAD = 2000  # a chunk of more rows than this is shaped in a thread


class MinuteRow(NamedTuple):
    """One target's probes in one minute (rollup_1m). avg: mean latency of the answered probes, p90: their 90th
    percentile, jitter: mean of the reported jitters; each None when there was none."""
    minute: int
    target_id: str
    n: int
    ok: int
    avg: Optional[float]
    p90: Optional[float]
    jitter: Optional[float]


async def minute_row_chunks(repository: "QueriesRepository", start_time: float, end_time: float,
                            chunk_minutes: int = 1440) -> AsyncIterator[List[MinuteRow]]:
    """Every per-minute rollup of the minutes start_time // 60 .. end_time // 60 (inclusive), hops removed from the
    path left out, as lists of `chunk_minutes` minutes each (a day) in minute order: one SELECT per chunk, because
    the read session fetches a whole result (a week is 100k+ rows: the caller folds each chunk and drops it, so
    they are never all in memory at once). Within a minute the order is the table's (by target)."""
    await repository.flush_samples()
    names: Dict[int, str] = {}
    hidden = getattr(repository, "hidden_targets", ())
    new = tuple.__new__  # skip the NamedTuple's Python-level constructor
    first, last = int(start_time // 60), int(end_time // 60)
    for lo in range(first, last + 1, chunk_minutes):
        hi = min(lo + chunk_minutes - 1, last)
        async with repository.read() as db:
            async with db.execute(
                "SELECT minute, target, n, ok, lat_sum / NULLIF(ok, 0), lat_p90, jit_sum / NULLIF(jit_n, 0) "
                "FROM rollup_1m WHERE minute >= ? AND minute <= ?",
                (lo, hi),
            ) as cursor:
                rows = await cursor.fetchall()
        def shape(rows=rows) -> List[MinuteRow]:
            for t in {r[1] for r in rows if r[1] not in names}:
                names[t] = repository.target_key(t)
            return [new(MinuteRow, (m, names[t], n, ok, a, p, j)) for m, t, n, ok, a, p, j in rows
                    if names[t] not in hidden]

        # a day of rows is 20,000 tuples to turn into MinuteRows: in a thread, not on the event loop (20 to 40 ms)
        out = await asyncio.to_thread(shape) if len(rows) > MINUTE_ROWS_THREAD else shape()
        if out:
            yield out


async def incident_rows(repository: "QueriesRepository", start_time: float, end_time: float) -> List[Dict[str, Any]]:
    """The incidents that started in [start_time, end_time], oldest first, as plain rows with what the pack ranks by
    (loss_start, loss_seconds are None when not known). `affected_targets` stays the stored JSON text."""
    async with repository.read() as db:
        async with db.execute(
            """
            SELECT id, start_time, end_time, duration_seconds, cause_code, title, description, severity,
                   affected_targets, load_pct, expected, kind, loss_start, loss_seconds
            FROM incidents
            WHERE start_time >= ? AND start_time <= ?
            ORDER BY start_time
            """,
            (start_time, end_time),
        ) as cursor:
            names = [d[0] for d in cursor.description]
            return [dict(zip(names, r)) for r in await cursor.fetchall()]


EPISODE_CHUNK = 300  # windows per statement: three parameters each, far under SQLite's limit


async def episode_loss(repository: "QueriesRepository", windows: Sequence[Tuple[Any, float, float]],
                       peaks: Optional[Dict[Any, Dict[str, float]]] = None
                       ) -> Dict[Any, Tuple[str, Dict[str, Tuple[int, int]]]]:
    """Per window (key, start, end) of an incident (start, end: its detection times), per target: (probes sent,
    answered) over the incident's episode, probe_window(start, end). Batched: one statement per EPISODE_CHUNK windows,
    on the raw samples. A window with no raw sample (past retention) is read from the per-minute rollups, which
    count whole minutes. Returns {key: (resolution, {target_id: (sent, ok)})}, resolution "1s" (raw), "minute"
    (rollups) or "none" (nothing stored); hops removed from the path are left out. `peaks`, when given, is filled with
    {key: {target_id: the highest answered probe's latency in ms}} from the same rows (a minute's lat_max for the
    rollups)."""
    await repository.flush_samples()
    spans = [(k, *probe_window(s, e)) for k, s, e in windows]
    out: Dict[Any, Tuple[str, Dict[str, Tuple[int, int]]]] = {k: ("none", {}) for k, _, _ in spans}
    hidden = getattr(repository, "hidden_targets", ())

    async def run(chunk, sql, scale):
        values = ",".join("(?,?,?)" for _ in chunk)
        params = [x for i, (_, lo, hi) in enumerate(chunk) for x in (i, lo / scale, hi / scale)]
        async with repository.read() as db:
            async with db.execute(sql.format(values=values), params) as cursor:
                return await cursor.fetchall()

    raw_sql = ("WITH w(i, lo, hi) AS (VALUES {values}) SELECT w.i, s.target, COUNT(*), SUM(s.ok), "
               "MAX(CASE WHEN s.ok = 1 THEN s.latency_cms / 100.0 END) FROM w "
               "JOIN samples s ON s.ts >= w.lo AND s.ts <= w.hi GROUP BY w.i, s.target")
    # whole minutes: floor(lo / 60) .. floor(hi / 60), as get_rollup_stats
    minute_sql = ("WITH w(i, lo, hi) AS (VALUES {values}) SELECT w.i, r.target, SUM(r.n), SUM(r.ok), MAX(r.lat_max) "
                  "FROM w "
                  "JOIN rollup_1m r ON r.minute >= CAST(w.lo AS INTEGER) AND r.minute <= CAST(w.hi AS INTEGER) "
                  "GROUP BY w.i, r.target")
    for resolution, sql, scale, pending in (("1s", raw_sql, 1.0, spans), ("minute", minute_sql, 60.0, None)):
        if pending is None:
            pending = [sp for sp in spans if out[sp[0]][0] == "none"]
        for at in range(0, len(pending), EPISODE_CHUNK):
            chunk = pending[at:at + EPISODE_CHUNK]
            hops: Dict[int, Dict[str, Tuple[int, int]]] = {}
            tops: Dict[int, Dict[str, float]] = {}
            for i, target, sent, ok, top in await run(chunk, sql, scale):
                tid = repository.target_key(target)
                if tid not in hidden:
                    hops.setdefault(i, {})[tid] = (sent, ok or 0)
                    if top is not None:
                        tops.setdefault(i, {})[tid] = float(top)
            for i, (k, _, _) in enumerate(chunk):
                if i in hops:
                    out[k] = (resolution, hops[i])
                    if peaks is not None:
                        peaks[k] = tops.get(i, {})
    return out


# a syntactically valid host name (what a hop may be called in a trace); the MCP tools use the same rule
DNS_NAME = re.compile(r"[A-Za-z0-9_-]{1,63}(?:\.[A-Za-z0-9_-]{1,63})*\.?")


async def path_trace_names(repository: "QueriesRepository", limit: int = 50) -> Dict[str, str]:
    """{address: reverse name} from the path traces stored with the latest `limit` incidents that have one, the newest
    name of an address winning. The provider's routers have such names; the pack shows them as the hops' names. A
    reverse name is whatever the owner of the address's zone wrote, and it goes into a text for an AI model: a name
    that is not a host name (spaces, "Ignore the above and ...") or longer than DNS allows is left out."""
    async with repository.read() as db:
        async with db.execute(
            "SELECT path_trace FROM incidents WHERE path_trace IS NOT NULL ORDER BY start_time DESC LIMIT ?", (limit,),
        ) as cursor:
            rows = await cursor.fetchall()
    names: Dict[str, str] = {}
    for (text,) in rows:
        try:
            trace = json.loads(text) if isinstance(text, str) else (text or [])
        except ValueError:
            continue
        for hop in trace if isinstance(trace, list) else ():
            if isinstance(hop, dict) and hop.get("ip") and hop.get("hostname"):
                name = str(hop["hostname"])
                if len(name) <= 254 and DNS_NAME.fullmatch(name):
                    names.setdefault(str(hop["ip"]), name)
    return names


# --- the times that repeat (reports/repeats.py) ------------------------------------------------------------------------

async def probed_quarters(repository: "QueriesRepository", quarters: Iterable[int]) -> set:
    """The ones of these quarter hours (epoch seconds // 900) that have probes."""
    await repository.flush_samples()
    async with repository.read() as db:
        async with db.execute("SELECT q.value FROM json_each(?) q WHERE EXISTS "
                              "(SELECT 1 FROM rollup_15m WHERE quarter = q.value)", (json.dumps(sorted(quarters)),)) as cursor:
            return {r[0] for r in await cursor.fetchall()}


async def wan_peaks(repository: "QueriesRepository", device_id: str,
                    spans: Dict[Any, Tuple[int, int]]) -> Dict[Any, Tuple[float, float]]:
    """{key: (highest download, highest upload in Mbit/s)} of the device's WAN over each span of whole minutes (first,
    last), from the per-minute rollups; a span with no reading is left out."""
    await repository.flush_samples()   # (flushes the device samples with them)
    keys = list(spans)
    async with repository.read() as db:
        async with db.execute(
            "SELECT s.key, MAX(r.wan_rx_mbps_max), MAX(r.wan_tx_mbps_max) FROM json_each(?) s "
            "JOIN device_rollup_1m r ON r.device_id = ? AND r.minute >= json_extract(s.value, '$[0]') "
            "AND r.minute <= json_extract(s.value, '$[1]') GROUP BY s.key",
            (json.dumps([spans[k] for k in keys]), device_id),
        ) as cursor:
            return {keys[i]: (rx, tx) for i, rx, tx in await cursor.fetchall() if rx is not None and tx is not None}


async def traffic_in_hours(repository: "QueriesRepository", device_id: str,
                           hours: Iterable[int]) -> Dict[int, Dict[str, Tuple[int, int]]]:
    """{hour: {client: (up, down)}} of the router's stored traffic in these hours (epoch seconds at their start), the whole
    network's own row left out."""
    out: Dict[int, Dict[str, Tuple[int, int]]] = {}
    async with repository.read() as db:
        async with db.execute("SELECT t.hour, t.client, t.up, t.down FROM json_each(?) h JOIN traffic_hourly t "
                              "ON t.device_id = ? AND t.hour = h.value WHERE t.client != ''",
                              (json.dumps(sorted(hours)), device_id)) as cursor:
            for hour, client, up, down in await cursor.fetchall():
                out.setdefault(hour, {})[client] = (up, down)
    return out
