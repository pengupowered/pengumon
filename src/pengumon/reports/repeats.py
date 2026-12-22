"""Times that repeat, for the readers: GET /api/repeats, the AI pack's findings and the MCP `incidents` tool. Reads what
incidents/repeats.py judges (the losses of the last 90 days, the days with probes, the WAN's peaks and the router's traffic
per device in the hour of the time) and says the result in plain words.

A device is named only when its traffic in that hour stands out on the days the loss is due (incidents.repeats.standout), and as
the reader may see it (devices.traffic.Namer). The words stay a likelihood: the timing fits, which is no proof.

What "Hide this" hides is kept in the database (meta HIDDEN_META), for everyone who opens this install's dashboard: the time and
the rhythm, so a finding at another time or with another rhythm shows again."""

import asyncio
import json
import re
import time
from datetime import tzinfo
from statistics import median
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from pengumon.clients.keys import client_key
from pengumon.devices.traffic import HOUR, Namer, gb, hour_floor
from pengumon.incidents import repeats
from pengumon.incidents.repeats import DEVICE_RULES, RULES, Loss, Peaks, Repeat
from pengumon.incidents.taxonomy import LATENCY_ONLY_KINDS, incident_cause, is_minor_kind, is_service_kind
from pengumon.reports.queries import probed_quarters, traffic_in_hours, wan_peaks
from pengumon.reports.repository_views import RepeatsRepository

DAY = 86400.0
HIDDEN_META = "repeats_hidden"
MAX_HIDDEN = 20
REPEAT_ID = r"^\d{1,4}-[0-7](-[0-6])?$"   # a finding's id: minute of the day, days between two (0: no rhythm), weekday
HIDDEN_MINUTES = 10.0             # a hidden time that moved by no more than this is the same one
SPEED_TEST_SLACK = 30.0           # a loss this near one of Pengumon's own speed tests is the test's
BEFORE_MINUTES = (20, 10)         # "shortly before": from 20 to 10 minutes before the time
PAIRED_DAYS = 14                  # a daily time: the device's other hours are read for this many days
PAIRED_HOURS = (-8, -5, -3, -2, 2, 3, 5, 8)
OFTEN = 0.6                       # a loss on at least this share of the expected days is "a loss", under it "now and then"
HEAVY_DOWN = 50 * 10**6           # what is called downloading or uploading heavily, in the hour
HEAVY_UP = 10 * 10**6
NO_LOSS_KINDS = LATENCY_ONLY_KINDS | {"dns_slow", "busy_isp_hops", "busy_speedtest", "nominal"}
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


async def _losses(repository: "RepeatsRepository", start: float, end: float) -> List[Loss]:
    """The incidents with loss and the brief losses that started in [start, end]: no expected (busy line) or minor ones, no host
    apps, and none during a speed test of Pengumon's own, whose reason is known."""
    rows = [Loss(r["start_time"], r["end_time"] or end, r["id"], incident_cause(r["kind"], r["cause_code"], r["description"]))
            for r in await repository.get_incidents_since(start)
            if r["start_time"] <= end and not r["expected"] and r["kind"] not in NO_LOSS_KINDS
            and not is_minor_kind(r["kind"]) and not is_service_kind(r["kind"])]
    rows += [Loss(r["start_time"], r["end_time"], None, r["stage"])
             for r in await repository.brief_losses_between(start, end) if not is_minor_kind(r["kind"])]
    tests = [(t["ts"] - SPEED_TEST_SLACK, t["ts"] + (t["duration_s"] or 0) + SPEED_TEST_SLACK)
             for t in await repository.get_speed_tests(start, end, limit=10_000) if t["status"] != "skipped"]
    return [x for x in rows if not any(a <= x.start <= b for a, b in tests)] if tests else rows


async def _surroundings(repository: "RepeatsRepository", minutes: Set[int], today: int, now: float, tz: tzinfo,
                        device_id: Optional[str]) -> Tuple[Dict[int, Set[int]], Dict[int, Dict[int, Peaks]]]:
    """Per time (whole minute of the day): the days with probes then, and the WAN's peaks per day."""
    reach = RULES.tolerance
    at = {(m, d): t for m in minutes for d in range(today - max(RULES.windows) + 1, today + 1)
          for t in (repeats.moment(d, m, tz),) if t + (reach + 2) * 60 <= now}
    probed = await probed_quarters(repository, {int(t // 900) for t in at.values()})
    watched: Dict[int, Set[int]] = {m: set() for m in minutes}
    for (m, d), t in at.items():
        if int(t // 900) in probed:
            watched[m].add(d)
    peaks: Dict[int, Dict[int, Peaks]] = {m: {} for m in minutes}
    if device_id is not None:
        spans = {}
        for key, t in at.items():
            minute = int(t // 60)
            spans[key, 0] = (minute - int(reach), minute + int(reach))
            spans[key, 1] = (minute - BEFORE_MINUTES[0], minute - BEFORE_MINUTES[1])
        found = await wan_peaks(repository, device_id, spans)
        for (m, d) in at:
            near, before = found.get(((m, d), 0)), found.get(((m, d), 1))
            if near and before:
                peaks[m][d] = Peaks(near, before)
    return watched, peaks


async def _device(repository: "RepeatsRepository", source: Optional[Tuple[str, Namer]], r: Repeat, watched: Set[int],
                  tz: tzinfo) -> Tuple[Optional[str], str, Tuple[float, float]]:
    """(the device that stands out or None, "named" | "none" | "unknown", its median (up, down) in the hour). "unknown": the
    router stored too little traffic to tell. A device's hour counts only when the router counted any device then: some
    routers' counters stop, and an hour of nothing is no quiet hour."""
    if source is None or r.busy is False:   # (measured, and the line was not busy then: whatever ran that hour was not it)
        return None, "unknown" if source is None else "none", (0.0, 0.0)
    daily = r.rhythm is not None and r.rhythm.every == 1
    due = set(r.expected if r.rhythm is not None else r.seen)
    if daily:
        due = set(sorted(due)[-PAIRED_DAYS:])

    def hours_of(day: int, shift: int = 0) -> Set[int]:
        t = repeats.moment(day, r.minute, tz) + shift * HOUR
        return {hour_floor(t - RULES.tolerance * 60), hour_floor(t + RULES.tolerance * 60)}

    # each sample (a day's hour, or for a daily time another hour of a due day) and whether the loss is due in it
    samples = {(d, 0): (hours_of(d), True) for d in due}
    if daily:
        samples.update({(d, s): (hours_of(d, s), False) for d in due for s in PAIRED_HOURS})
    else:
        samples.update({(d, 0): (hours_of(d), False) for d in watched - due if d >= r.expected[0]})
    traffic = await traffic_in_hours(repository, source[0], {h for hours, _ in samples.values() for h in hours})
    rows: List[Tuple[bool, Dict[str, Tuple[int, int]]]] = []
    for hours, is_due in samples.values():
        moved: Dict[str, Tuple[int, int]] = {}
        for h in hours:
            for client, (up, down) in traffic.get(h, {}).items():
                a = moved.get(client, (0, 0))
                moved[client] = (a[0] + up, a[1] + down)
        if any(up + down for up, down in moved.values()):
            rows.append((is_due, moved))
    clients = {c for _, moved in rows for c in moved}
    on = {c: [sum(m.get(c, (0, 0))) for is_due, m in rows if is_due] for c in clients}
    off = {c: [sum(m.get(c, (0, 0))) for is_due, m in rows if not is_due] for c in clients}
    counts = [is_due for is_due, _ in rows]
    if sum(counts) < DEVICE_RULES.min_days or len(counts) - sum(counts) < DEVICE_RULES.min_other_days:
        return None, "unknown", (0.0, 0.0)
    who = repeats.standout(on, off)
    if who is None:
        return None, "none", (0.0, 0.0)
    mine = [m.get(who, (0, 0)) for is_due, m in rows if is_due]
    return who, "named", (median(u for u, _ in mine), median(d for _, d in mine))


# --- in words --------------------------------------------------------------------------------------------------------

def rhythm_words(r: Repeat, weekdays: bool = True) -> str:
    """"every second day", "every Sunday" (without `weekdays`: "once a week"), "on some days"."""
    if r.rhythm is None:
        return "on some days"
    if r.rhythm.every == 1:
        return "every day" if r.rhythm.rate >= RULES.daily_rate else "most days"
    if r.rhythm.every == repeats.WEEK:
        return f"every {WEEKDAYS[(r.rhythm.phase - 1) % 7]}" if weekdays else "once a week"   # (ordinal 1 was a Monday)
    return f"every {({2: 'second', 3: 'third'}).get(r.rhythm.every) or r.rhythm.every} day{'s' if r.rhythm.every > 3 else ''}"


def _text(r: Repeat, state: str, who: Optional[str], moved: Tuple[float, float]) -> str:
    """The sentence after "04:52, every second day: "."""
    seconds = median(max(0.0, x.end - x.start) for x in r.losses)
    loss = "a short loss" if seconds < 60 else f"a loss of about {max(1, round(seconds / 60))} min"
    if r.rhythm is not None and len(r.seen) < OFTEN * len(r.expected):
        loss = f"now and then {loss}"
    if state == "named":
        up, down = moved
        does = " and ".join(w for w, on in (("uploads", up >= HEAVY_UP), ("downloads", down >= HEAVY_DOWN)) if on) or "is busy"
        return f"{loss} while {who} {does}{'' if does == 'is busy' else ' heavily'}; probably not your provider."
    if r.busy:
        none = ", though no device stands out" if state == "none" else ""
        return f"{loss} while your home uses the line heavily{none}; probably not your provider."
    causes = {x.cause for x in r.losses}
    if causes == {"router"}:
        return f"{loss} that starts at your router; probably not your provider."
    unknown = "No device at home stands out; the cause is not known." if state == "none" else "The cause is not known."
    return f"{loss}{' that starts at your gateway' if causes == {'gateway'} else ''}. {unknown}"


def seen_words(r: Repeat) -> str:
    """"Seen 9 of the last 9 expected days", or without a rhythm "Seen on 5 of the last 30 days"."""
    return (f"Seen {len(r.seen)} of the last {len(r.expected)} expected days" if r.rhythm is not None
            else f"Seen on {len(r.seen)} of the last {len(r.expected)} days")


async def _maker(repository: "RepeatsRepository", mac: str) -> Optional[str]:
    """The maker the router gave for a device it does not list now."""
    key = client_key(mac)
    return next((d.maker for d in await repository.get_seen_devices() if d.key == key), None)


def _answer(r: Repeat, source: Optional[Tuple[str, Namer]], mac: Optional[str], state: str,
            moved: Tuple[float, float], weekdays: bool, maker: Optional[str] = None) -> Dict[str, Any]:
    every = r.rhythm.every if r.rhythm is not None else 0
    minute = int(r.minute)
    device, who = None, None
    if mac is not None and source is not None:
        namer = source[1]
        row = namer.row(mac)
        generic = namer.mode == "generic"
        if row["label"] == mac or (maker and namer.mode == "masked"):   # no name: "Example Co 5C01", not its address
            row = {**row, "label": f"{row['vendor'] or maker or 'Device'} {mac.replace(':', '')[-4:].upper()}"}
        who = "a device at home" if generic and row["label"] == "device" else f"a device at home ({row['label']})"
        device = {"key": row["key"], "label": row["label"], "kind": row["kind"], "upload_bytes": int(moved[0]),
                  "download_bytes": int(moved[1])}
    text = _text(r, state, who, moved)
    return {
        "id": f"{minute}-{every}" + (f"-{r.rhythm.phase}" if every == repeats.WEEK else ""),
        "time": f"{minute // 60:02d}:{minute % 60:02d}",
        "every_days": every or None,
        "rhythm": rhythm_words(r, weekdays),
        "text": text,
        "seen_text": seen_words(r),
        "seen_days": len(r.seen), "expected_days": len(r.expected),
        "first_at": r.losses[0].start, "last_at": r.losses[-1].start,
        "incident_ids": [x.id for x in r.losses if x.id is not None],
        "brief_losses": sum(1 for x in r.losses if x.id is None),
        "line_busy": r.busy,
        "device": device, "device_state": state,
        "chance": float(f"{r.chance:.1g}"),
    }


async def repeating_times(repository: "RepeatsRepository", tz: tzinfo, source: Optional[Tuple[str, Namer]] = None,
                          now: Optional[float] = None, wan_device: Optional[str] = None,
                          weekdays: bool = True, busy_days: bool = False) -> List[Dict[str, Any]]:
    """The times that repeat, the surest first (docs/api.md has the fields). `source`: the traffic device and how this reader
    is shown its clients (devices.traffic.traffic_source); `wan_device`: the device whose WAN rates are stored. The search
    runs in a thread and the extra reads only for a time that passed, so on most installs this is one read of the incidents.
    `busy_days`: each finding also has `busy_days`, the day ordinals on which the line had the burst at that time (the
    dossier's; not part of GET /api/repeats)."""
    now = time.time() if now is None else now
    losses = await _losses(repository, now - (max(RULES.windows) + 1) * DAY, now)
    found = await asyncio.to_thread(repeats.candidate_times, losses, now, tz)
    if not found:
        return []
    today = repeats.local_place(now, tz)[0]
    watched, peaks = await _surroundings(repository, {int(m) for _, m, _ in found}, today, now, tz, wan_device)
    out = []
    for r in await asyncio.to_thread(repeats.find_repeats, losses, now, tz, watched, peaks, candidates=found):
        mac, state, moved = await _device(repository, source, r, watched[_read_minute(r, watched)], tz)
        maker = None
        if mac is not None and source is not None and source[1].mode != "generic" and mac not in source[1].by_mac:
            maker = await _maker(repository, mac)
        answer = _answer(r, source, mac, state, moved, weekdays, maker)
        if busy_days:
            answer["busy_days"] = sorted(r.busy_days)
        out.append(answer)
    return out


def _read_minute(r: Repeat, watched: Mapping[int, Set[int]]) -> int:
    return int(r.minute) if int(r.minute) in watched else min(watched, key=lambda m: repeats.apart(m, r.minute))


def repeat_line(r: Dict[str, Any]) -> str:
    """One finding as one line of text (the AI pack)."""
    device = r["device"]
    moved = (f" That device moved about {gb(device['download_bytes'])} down and {gb(device['upload_bytes'])} up in that hour on "
             "the days the loss was due, and far less on the others." if device and r["every_days"] != 1 else "")
    return f"{r['time']}, {r['rhythm']}: {r['text']} {r['seen_text']}.{moved}"


# --- hidden ----------------------------------------------------------------------------------------------------------

def _parts(repeat_id: str) -> Tuple[int, int, int]:
    """(minute, every, weekday phase or -1) of a finding's id."""
    parts = [int(p) for p in repeat_id.split("-")]
    return parts[0], parts[1], parts[2] if len(parts) > 2 else -1


def same_repeat(a: str, b: str) -> bool:
    """Whether two ids name the same pattern: the time within HIDDEN_MINUTES, and the same rhythm (one not known yet, on
    "some days", is not another)."""
    (minute_a, every_a, day_a), (minute_b, every_b, day_b) = _parts(a), _parts(b)
    return (repeats.apart(minute_a, minute_b) <= HIDDEN_MINUTES
            and (0 in (every_a, every_b) or (every_a, day_a) == (every_b, day_b)))


async def hidden_ids(repository: "RepeatsRepository") -> List[str]:
    try:
        stored = json.loads(await repository.get_meta(HIDDEN_META) or "[]")
    except ValueError:
        return []
    return [i for i in stored if isinstance(i, str) and re.match(REPEAT_ID, i)] if isinstance(stored, list) else []


async def set_hidden(repository: "RepeatsRepository", repeat_id: str, hidden: bool) -> List[str]:
    """Hides or shows the pattern this id names; answers the hidden ids."""
    kept = [i for i in await hidden_ids(repository) if not same_repeat(i, repeat_id)]
    if hidden:
        kept = (kept + [repeat_id])[-MAX_HIDDEN:]
    await repository.set_meta(HIDDEN_META, json.dumps(kept))
    return kept


def with_hidden(found: Sequence[Mapping[str, Any]], hidden: Sequence[str]) -> List[Dict[str, Any]]:
    """The findings, each with `hidden`."""
    return [{**r, "hidden": any(same_repeat(r["id"], h) for h in hidden)} for r in found]
