"""Call quality: how much of the time the line was good enough for a voice call, estimated from the stored probes.

The method is the simplified E-model (ITU-T G.107): a rating R from delay and loss, and from R the mean opinion score
(MOS, G.107 Annex B). It is an estimate, not a measurement of a call: Pengumon sends probes to public servers, not voice
to the person you call. Assumptions (docs/diagnosis.md, "Call quality"):

* one-way delay d = round trip / 2 + 2 x jitter (a jitter buffer) + 20 ms (the codec's packet);
* R = 93.2 - Id - Ie_eff, with Id = 0.024 d + 0.11 (d - 177.3) past 177.3 ms (Cole and Rosenbluth 2001) and
  Ie_eff = 95 Ppl / (Ppl + 25.1) for G.711 with loss concealment (G.113) and random loss, Ppl the loss in percent;
* good for calls: R of 70 or more (below it, G.109 says many users are dissatisfied).

It is worked out per minute, from the per-minute rollups; for time older than those, per quarter hour. So that months
cost little, a quarter hour in which no server lost enough probes (or had a slow enough answer) to make any of its minutes
bad is taken whole, and only the others are read minute by minute. Only the public
servers of the Internet stage count (IPv4 ones where there are any, ping or TCP ones where there are any), without the
hops that ignore ping. With one server its own figures, with two the better of each, with three or more their mean
without the highest and the lowest, so one silent server does not make a call bad. Time without enough probes is left
out: it is neither good nor bad. The sums are done in SQLite, off the event loop."""

import math
import time
from typing import Any, Dict, Iterable, List, Optional

from pengumon.db.rollups import minute_floor
from pengumon.probe_interval import dead_minute_probes
from pengumon.reports.repository_views import CallsRepository

GOOD_R = 70.0
BASE_R = 93.2
CODEC_DELAY_MS = 20.0
DELAY_KNEE_MS = 177.3
BPL = 25.1
IE_MAX = 95.0
# A quarter hour is read minute by minute when a server in it lost as many probes as BAD_LOSS_PCT of one minute's, or had
# an answer as slow as SLOW_MS. Below both, no minute in it can be rated under GOOD_R (short of an extreme jitter).
BAD_LOSS_PCT = 6.0
SLOW_MS = 250.0


def r_factor(rtt_ms: float, jitter_ms: float, loss_pct: float) -> float:
    """The E-model rating R (0 to 93.2) of the module docstring's assumptions."""
    d = rtt_ms / 2.0 + 2.0 * jitter_ms + CODEC_DELAY_MS
    delay = 0.024 * d + 0.11 * max(d - DELAY_KNEE_MS, 0.0)
    loss = IE_MAX * loss_pct / (loss_pct + BPL)
    return max(0.0, BASE_R - delay - loss)


def mos_of(r: float) -> float:
    """MOS (1 to 4.5) of a rating R: ITU-T G.107 Annex B."""
    if r <= 0:
        return 1.0
    if r >= 100:
        return 4.5
    return max(1.0, 1.0 + 0.035 * r + r * (r - 60.0) * (100.0 - r) * 7e-6)


def internet_targets(config, ignoring: Iterable[str] = ()) -> List[str]:
    """The target ids the figure is worked out from (see the module docstring)."""
    skip = set(ignoring)
    found = [t for t in (getattr(config, "targets", None) or ())
             if t.category == "public" and t.id not in skip and getattr(t, "enabled", True)]
    v4 = [t for t in found if ":" not in (t.address or "") and getattr(t, "family", 4) != 6]
    found = v4 or found
    plain = [t for t in found if getattr(t, "probe", None) != "http"]  # an HTTP request's time is not a round trip
    return [t.id for t in (plain or found)]


def _sql(marks: str) -> str:
    """One row (minutes rated, good minutes, sum of MOS x minutes) of the quarters [?, ?) for the targets `marks`."""
    def middle(x):  # one value, the better of two, or the mean without the extremes
        return (f"CASE WHEN COUNT({x}) >= 3 THEN (SUM({x}) - MIN({x}) - MAX({x})) / (COUNT({x}) - 2) "
                f"ELSE MIN({x}) END AS {x}")
    figures = "lat_sum / NULLIF(ok, 0) AS lat, jit_sum / NULLIF(jit_n, 0) AS jit, (n - ok) * 100.0 / n AS loss"
    return f"""
        WITH params(lo, hi, need, lost, floor) AS (VALUES (?, ?, ?, ?, ?)),
        rows15 AS (
            SELECT quarter, target, n, ok, lat_sum, lat_max, jit_sum, jit_n FROM params
            JOIN rollup_15m ON quarter >= lo AND quarter < hi AND target IN ({marks}) AND n >= need
        ),
        -- the quarters to read minute by minute: the per-minute rollups hold them whole and something in them is off
        close AS MATERIALIZED (
            SELECT quarter FROM rows15, params WHERE quarter * 15 >= floor
            GROUP BY quarter HAVING MAX(n - ok >= lost OR COALESCE(lat_max, 0) >= {SLOW_MS}) = 1
        ),
        per_target AS (
            SELECT quarter AS b, 15 AS weight, {figures} FROM rows15 WHERE quarter NOT IN (SELECT quarter FROM close)
            UNION ALL
            SELECT -minute AS b, 1 AS weight, m.lat_sum / NULLIF(m.ok, 0) AS lat, m.jit_sum / NULLIF(m.jit_n, 0) AS jit,
                   (m.n - m.ok) * 100.0 / m.n AS loss
            FROM close CROSS JOIN params CROSS JOIN rows15 q ON q.quarter = close.quarter
            CROSS JOIN rollup_1m m ON m.minute >= q.quarter * 15 AND m.minute < q.quarter * 15 + 15 AND m.target = q.target
            -- enough probes for a minute: as above, or half of what that quarter had a minute (a longer interval then)
            WHERE m.n >= MIN(need, q.n / 30.0)
        ),
        per_block AS (
            SELECT MIN(weight) AS weight, {middle('lat')}, {middle('jit')}, {middle('loss')} FROM per_target GROUP BY b
        ),
        delay AS (
            SELECT weight, COALESCE(lat, 0) / 2.0 + 2.0 * COALESCE(jit, 0) + {CODEC_DELAY_MS} AS d, loss FROM per_block
        ),
        rated AS (
            SELECT weight, MAX(0.0, {BASE_R} - 0.024 * d - 0.11 * MAX(d - {DELAY_KNEE_MS}, 0)
                                    - {IE_MAX} * loss / (loss + {BPL})) AS r FROM delay
        )
        SELECT SUM(weight), SUM(CASE WHEN r >= {GOOD_R} THEN weight ELSE 0 END),
               SUM(weight * CASE WHEN r <= 0 THEN 1.0
                                 ELSE MAX(1.0, 1.0 + 0.035 * r + r * (r - 60) * (100 - r) * 7e-6) END)
        FROM rated
    """


async def call_quality(repository: "CallsRepository", config, start_time: float, end_time: Optional[float] = None,
                       ignoring: Iterable[str] = ()) -> Dict[str, Any]:
    """{good_pct, mos, measured_minutes, good_minutes, threshold_r} of [start_time, end_time]; good_pct and mos are
    None when nothing was measured (or there is no public server to measure)."""
    end_time = time.time() if end_time is None else end_time
    await repository.flush_samples()
    hidden = set(getattr(repository, "hidden_targets", ()))
    names = [t for t in internet_targets(config, ignoring) if t not in hidden]
    measured = good = 0
    mos_sum = 0.0
    async with repository.read() as db:
        async with db.execute("SELECT id, key FROM targets") as cursor:
            known = {key: i for i, key in await cursor.fetchall()}
        ids = [known[t] for t in names if t in known]
        if ids:
            interval = getattr(repository, "probe_interval_seconds", 1.0)
            floor = await minute_floor(db)
            # the window in quarter hours (its edges rounded out)
            params = [int(start_time // 900), int(-(-end_time // 900)), dead_minute_probes(interval),
                      max(1, math.ceil(60.0 / interval * BAD_LOSS_PCT / 100.0)),
                      floor if floor is not None else 1 << 62, *ids]
            async with db.execute(_sql(",".join("?" * len(ids))), params) as cursor:
                measured, good, mos_sum = await cursor.fetchone()
            measured, good, mos_sum = measured or 0, good or 0, mos_sum or 0.0
    return {
        "good_pct": round(good * 100.0 / measured, 3) if measured else None,
        "mos": round(mos_sum / measured, 2) if measured else None,
        "measured_minutes": int(measured),
        "good_minutes": int(good),
        "threshold_r": GOOD_R,
    }
