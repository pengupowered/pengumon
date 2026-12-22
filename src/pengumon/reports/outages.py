"""Outages in the reports: the incidents of a window, grouped by the same rule as the API (incidents.outages); whose
fault each one is; and the CSV of them."""

import asyncio
import csv
import io
import re
from datetime import datetime, tzinfo
from typing import Any, Collection, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from pengumon.devices.events import RESTARTED, events_between

from pengumon.incidents.outage_read import outages_since
from pengumon.observability import get_logger
from pengumon.incidents.outages import OutageBuilder, Rules, group_outages
from pengumon.incidents.repeats import local_place, moment
from pengumon.reports.repeats import repeating_times

_log = get_logger("pengumon.reports")


def outages_of(rows: Iterable[Dict[str, Any]], config, now: float) -> List[Dict[str, Any]]:
    """The outage summaries (incidents.outages.OutageBuilder.summary) of the window's incident rows, oldest first.
    The caller passes the real network rows (reports.common.split_incidents)."""
    return group_outages(rows, Rules.from_config(config), now)


def outage_totals(outages: List[Dict[str, Any]]) -> Dict[str, Any]:
    """{count, down_minutes, longest_minutes, maintenance}: how many outages, the minutes the line was down in them
    (critical drops, overlaps once), the longest one's minutes (first drop to last), and how many are likely maintenance."""
    return {
        "count": len(outages),
        "down_minutes": round(sum(o["down_seconds"] for o in outages) / 60.0, 1),
        "longest_minutes": round(max((o["duration_seconds"] for o in outages), default=0.0) / 60.0, 1),
        "maintenance": sum(1 for o in outages if o["likely_maintenance"]),
    }


def gap_minutes(config) -> int:
    """incidents.group_gap_minutes of the config (0: grouping is off)."""
    return int(Rules.from_config(config).gap_seconds // 60)


async def window_outages(repository, config, since: float, now: float) -> List[OutageBuilder]:
    """Every outage that reaches the window [since, now], whole (also the drops before `since`), oldest first: the
    grouping of GET /api/outages."""
    return await outages_since(repository, Rules.from_config(config), since, now)


def outage_side(outage: OutageBuilder) -> str:
    """Where an outage started: "home" (router or modem), "provider" (the line or the provider's network) or "other"
    (only DNS lookups or public servers failed, which shows no place). What failed first decides, among the drops
    that took the connection down if any did."""
    members = [m for m in outage.members if m.severity == "critical"] or outage.members
    home = [m.start for m in members if m.place in ("router", "gateway")]
    provider = [m.start for m in members if m.place in ("line", "isp")]
    if home and (not provider or min(home) <= min(provider)):
        return "home"
    return "provider" if provider else "other"


# An outage that lies whole within this long after the home's own router or modem came back is not put to the provider.
RESTART_REACH_SECONDS = 600.0
Restart = Tuple[float, str]  # (up since, "router" or "modem")


async def own_restarts(repository, since: float, now: float, modems: Collection[str] = (),
                       event_devices: Optional[Collection[str]] = None) -> List[Restart]:
    """The restarts of the home's router and modem (`modems`: the ids of the modem devices; any other is a router) that
    could concern an outage from `since` on, by the time each device says it has been up since. `event_devices`: only
    these devices' events (a previewing browser); None: every device's."""
    if not hasattr(repository, "get_device_events"):
        return []
    found = []
    # an event is stamped when it was noticed, never before the device came up
    for e in await events_between(repository, None, since - RESTART_REACH_SECONDS, now):
        boot = e.detail.get("boot_at")
        if (e.kind == RESTARTED and isinstance(boot, (int, float))
                and (event_devices is None or e.device_id in event_devices)):
            found.append((float(boot), "modem" if e.device_id in modems else "router"))
    return sorted(found)


def restart_note(start: float, end: float, restarts: Iterable[Restart]) -> Optional[str]:
    """"began 5 minutes after the router restarted" when the outage lies whole within RESTART_REACH_SECONDS after a
    restart, else None. It says when, never why. A longer outage, or one that was there before the device was up again,
    is the provider's to explain: people restart their router because the line is down, and a line fault can restart a
    modem."""
    near = [(boot, who) for boot, who in restarts if boot < start and end <= boot + RESTART_REACH_SECONDS]
    if not near:
        return None
    boot, who = max(near)
    minutes = round((start - boot) / 60)
    span = "less than a minute" if not minutes else f"{minutes} minute{'' if minutes == 1 else 's'}"
    return f"began {span} after the {who} restarted"


# An outage this long or longer is never put down to a time that repeats at home.
REPEAT_MAX_SECONDS = 120.0
REPEATS_TIMEOUT = 5.0  # the finder takes a few hundred ms; a report does not wait for one that does not come back


async def repeat_findings(repository, zone: tzinfo, now: float, source=None,
                          wan_device: Optional[str] = None) -> List[Dict[str, Any]]:
    """The times that repeat (reports.repeats) with their busy days; none when they cannot be had, so that every outage
    stays where it was. `source`: how clients are named (the reports pass the generic one and print no name)."""
    if not hasattr(repository, "brief_losses_between"):
        return []
    try:
        return await asyncio.wait_for(repeating_times(repository, zone, source, now, wan_device, busy_days=True),
                                      REPEATS_TIMEOUT)
    except Exception as e:  # the report is made without them
        _log.warning("The repeating times could not be read for a report", error=type(e).__name__)
        return []


def repeats_at(incident_ids: Collection[int], findings: Iterable[Mapping[str, Any]]) -> str:
    """"04:52, every second day" for an outage with a drop in a finding (the surest one), else ""."""
    return next((f"{f['time']}, {f['rhythm']}" for f in findings if set(incident_ids) & set(f["incident_ids"])), "")


def home_repeat(outage: Mapping[str, Any], findings: Sequence[Mapping[str, Any]], zone: tzinfo) -> Optional[str]:
    """"04:52, every second day" when the outage (a summary) is probably the home's own use of the line, else None. All of
    it has to hold, since a provider's outage must not be set aside: it is over and short, a finding that knows the line was
    busy (or names a device) holds every one of its drops, and the line had the burst on that very day."""
    if outage["end_time"] is None or outage["duration_seconds"] >= REPEAT_MAX_SECONDS:
        return None
    for f in findings:
        if not (f["line_busy"] is True or f["device"]) or not set(outage["incident_ids"]) <= set(f["incident_ids"]):
            continue
        hour, minute = (int(x) for x in f["time"].split(":"))
        day = local_place(outage["start_time"], zone)[0]
        # the day whose time the outage is at: the one before or after for a time beside midnight
        day = min((day - 1, day, day + 1),
                  key=lambda d: abs(moment(d, hour * 60 + minute, zone) - outage["start_time"]))
        if day in f.get("busy_days", ()):
            return f"{f['time']}, {f['rhythm']}"
    return None


# The CSV names no device: an incident's title holds the hops' names, so the file's title is built from the place.
_PLACE_WORDS = {"router": "Router", "gateway": "Gateway", "line": "Line", "isp": "Provider network",
                "internet": "Internet", "dns": "DNS"}
_WHAT = ((re.compile(r"(Outage|Not Answering|Unreachable|Disconnect|Link Failure)$"), "outage"),
         (re.compile(r"(Loss|Drops)$"), "packet loss"),
         (re.compile(r"(Latency|Jitter|Delay|Slow)", re.IGNORECASE), "delay"))
CSV_COLUMNS = ("start", "end", "duration_seconds", "down_seconds", "drops", "severity", "where", "cause", "title",
               "likely_maintenance", "own_restart",
               "repeats_at")


def _plain_title(main_title: str, place: str) -> str:
    what = next((word for pattern, word in _WHAT if pattern.search(main_title)), "problem")
    return f"{_PLACE_WORDS.get(place, 'Connection')} {what}"


def _cell(value: Any) -> Any:
    """A text cell a spreadsheet would read as a formula gets a leading apostrophe."""
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r", "\n")):
        return "'" + value
    return value


def outages_csv(outages: Iterable[OutageBuilder], rules: Rules, zone: tzinfo, now: float,
                restarts: Iterable[Restart] = (), findings: Sequence[Mapping[str, Any]] = ()) -> str:
    """One row per outage, oldest first (RFC 4180), times in ISO 8601 with the offset of `zone`; `end` is empty while
    the outage is going on, and `own_restart` says when it came right after a restart of the home's router or modem, and `repeats_at` the time that repeats it belongs to."""
    def when(epoch):
        return "" if epoch is None else datetime.fromtimestamp(epoch, zone).isoformat(timespec="seconds")

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(CSV_COLUMNS)
    for outage in outages:
        o = outage.summary(now, rules)
        main = next((m for m in outage.members if (m.title, m.cause_code) == (o["title"], o["cause_code"])),
                    outage.members[0])
        row = (when(o["start_time"]), when(o["end_time"]), round(o["duration_seconds"]), round(o["down_seconds"]),
               o["drops"], o["severity"], "; ".join(o["places"]), o["cause_code"], _plain_title(o["title"], main.place),
               "yes" if o["likely_maintenance"] else "no",
               restart_note(o["start_time"], now if o["end_time"] is None else o["end_time"], restarts) or "",
               repeats_at(o["incident_ids"], findings))
        writer.writerow([_cell(v) for v in row])
    return buffer.getvalue()
