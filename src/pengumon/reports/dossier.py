"""The evidence dossier: facts decided from the stored data, then rendered as Markdown.

Every sentence in the dossier follows from the data in the window: loss figures come from the per-minute
rollups, RF wording appears only when DOCSIS evidence exists, and the failing hop is named only when its loss
stands out from the hops before it. Where loss starts is said in the provider's terms: the gateway is probed on its
home-side address, which does not use the line, so loss starting there is the gateway's, never called a line fault;
loss starting at the provider's first router while the gateway answers is the line or that router.

The text leads with the outages at the line or in the provider's network, with each hop's loss in the minutes of those
outages: an average over days hides short outages. Outages that started at home (router, modem) and minor incidents are
counted but not put to the provider."""

import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone, tzinfo
from typing import Any, Collection, Dict, Iterable, List, Optional, Tuple

from pengumon.lines import docsis
from pengumon.models.probes import probe_words
from pengumon.lines.docsis import channel_finding, is_degraded as _is_degraded, uncorrectable_increase as _uncorrectable_increase
from pengumon.incidents.inspector import UNREACHABLE_KINDS
from pengumon.devices.events import DeviceEvent, event_text, events_between
from pengumon.devices.traffic import NOT_YET, hours_explained
from pengumon.incidents.taxonomy import is_service_kind
from pengumon.capabilities.docsis import DocsisChannel, DocsisSignalSnapshot
from pengumon.lines.levels import LineSignalConfig
from pengumon.reports.brief_losses import brief_loss_summary, brief_loss_words
from pengumon.reports.common import (
    canonical_order, hop_label, split_incidents, config_targets, cause_totals, find_primary_failing_hop, lasted,
    material_loss_points, minor_count, ReportWindow,
)
from pengumon.reports.outages import (home_repeat, outage_side, own_restarts, repeat_findings, restart_note,
                                      window_outages)
from pengumon.incidents.outages import OutageBuilder, Rules
from pengumon.reports.speed import (SpeedSummary, counts_text, direction_text, latency_text, method_text, summarize,
                                    under_text)
from pengumon.reports.spikes import after_words, spike_summary, stage_words
from pengumon.reports.repository_views import DossierRepository


@dataclass(frozen=True)
class DossierFacts:
    """Everything the dossier states, decided from the stored data; render_dossier_markdown only formats it."""
    hours: int
    now: float
    total_incidents: int
    total_dur_sec: float
    total_dur_min: float
    excluded: int                              # expected incidents left out of the totals
    busy_pct: float
    under_load: int                            # incidents at or above busy_pct line load
    by_cause: List[Tuple[str, int, float]]     # (cause category, count, minutes), in render order (most frequent
    #                                            first); CAUSE_WORDS names them
    hop_stats: List[Dict[str, Any]]            # canonical order
    primary: Optional[Dict[str, Any]]          # first hop with elevated loss
    later_lossy: List[Dict[str, Any]]          # hops after `primary` that also lose >= material_loss_points
    labels: Dict[str, str]                     # target id -> "Name (address)"
    names: Dict[str, str]
    max_lan_loss: Optional[float]              # worst loss over local and gateway hops that sent probes
    docsis_snapshot: Optional[DocsisSignalSnapshot]
    snap_ok: bool                              # the latest snapshot holds modem readings
    has_window_snaps: bool
    unc_increase: int                          # new uncorrectable codewords across the window's snapshots
    degraded: List[Tuple[DocsisChannel, str]]  # channels outside typical levels, worst first, with the finding
    rf_evidence: bool
    local_name: str
    gw_name: str
    ignoring: frozenset = frozenset()          # hops that ignore ping (engine.path_rules): listed, never counted
    material: float = material_loss_points(None)  # percentage points that make a hop's loss material (reports:)
    primary_place: Optional[str] = None        # where `primary` sits: PLACES key (None: no primary, or another hop)
    window_readings: int = 0                   # modem readings in the window ...
    modem_unanswered: int = 0                  # ... and those where the modem could not be reached at all
    line_levels: Optional[LineSignalConfig] = None  # the config's line levels, "typical" in the text (None: defaults)
    zone: tzinfo = timezone.utc                # the clock "Generated" is shown on (timeofday.viewer_zone)
    speed: Optional[SpeedSummary] = None       # the window's speed tests (None: there were none)
    # the window's outages, oldest first (incidents.outages summaries), each with "side" (reports.outages.outage_side)
    outages: List[Dict[str, Any]] = field(default_factory=list)
    # Loss in the minutes of the outages at the line or in the provider's network (empty: there are none, or no figures
    # for their minutes, or it was not asked for): per hop in path order, and the same findings as for the window
    outage_hop_stats: List[Dict[str, Any]] = field(default_factory=list)
    # where loss starts is judged outage by outage: (place, hop id, outages) with the most common place first, the hop
    # being the one most of that place's outages start at. outage_primary is the first entry's hop.
    outage_starts: List[Tuple[Optional[str], str, int]] = field(default_factory=list)
    outage_primary: Optional[Dict[str, Any]] = None
    outage_primary_place: Optional[str] = None
    outage_later_lossy: List[Dict[str, Any]] = field(default_factory=list)
    outage_max_router_loss: Optional[float] = None
    device_events: List[DeviceEvent] = field(default_factory=list)  # restarts and WAN link changes, oldest first
    # The clock hours of the busy-line incidents (expected, or at busy_pct load or more) with the router's traffic in them
    # (devices/traffic.py hours_explained, clients by kind only), the busiest first; empty without traffic figures.
    busy_traffic: List[Dict[str, Any]] = field(default_factory=list)
    # target id -> how a hop not probed by ping is probed in words ("TCP port 443", "HTTPS request", never the path)
    probes: Dict[str, str] = field(default_factory=dict)
    # the window's brief latency spikes (reports/spikes.py summarize_spikes; None: none are kept)
    spikes: Optional[Dict[str, Any]] = None
    brief_losses: Optional[Dict[str, Any]] = None
    minor: int = 0  # incidents at one internet server or only over IPv6 while the rest answered: not counted


# The incidents' cause categories (incidents.taxonomy) in the provider's terms.
CAUSE_WORDS = {
    "router": "home network (router or Wi-Fi)",
    "gateway": "gateway (modem) not answering on its home side",
    "line": "line or the provider's first router",
    "isp": "provider's network beyond its first router",
    "internet": "public servers only",
    "dns": "DNS lookups",
    "load": "busy line",
    "unknown": "not attributed",
}


def place_of(primary: Optional[Dict[str, Any]], categories: Dict[str, Optional[str]],
             hop_stats: List[Dict[str, Any]]) -> Optional[str]:
    """Where the first hop with elevated loss sits: "home" (the router), "gateway" (the gateway's home-side address),
    "first_isp" (the provider's first hop, so the gateway answered), "isp" (a later provider hop), "internet", or None
    (no such hop, or a custom or DNS one)."""
    if primary is None:
        return None
    cat = categories.get(primary["target_id"])
    if cat == "isp":
        first_isp = next((h for h in hop_stats if categories.get(h["target_id"]) == "isp"), None)
        return "first_isp" if first_isp is primary else "isp"
    return {"local": "home", "gateway": "gateway", "public": "internet"}.get(cat)


def hop_note(h: Dict[str, Any], primary: Optional[Dict[str, Any]], ignoring=frozenset(),
             material: float = material_loss_points(None), probe: str = "", during: str = "") -> str:
    """The table's note for a hop; `probe` (how a hop not probed by ping is probed) is named in it. `during`: what the
    loss figures of `h` and `primary` cover when that is not the whole window (" during the outages")."""
    if h["target_id"] in ignoring:
        if probe:
            return "Ignores its probe (later hops answer, so traffic passes); not counted"
        return "Ignores ping (later hops answer, so traffic passes); not counted"
    if primary and h["target_id"] == primary["target_id"]:
        note = "Loss during outages starts here most often" if during else "First hop with elevated loss"
    elif h["loss_pct"] >= material:
        note = f"Elevated loss{during}"
    else:
        note = f"No material loss{during}"
    return f"{note}; probed by {probe}" if probe else note


async def _hop_findings(repository: "DossierRepository", cfg_targets, categories: Dict[str, Optional[str]], start_time: float, now: float,
                        open_ended: bool, ignoring: frozenset, material: float):
    """The per-hop totals in path order, the first hop with elevated loss, the later hops that also lose, each hop's
    label and the worst loss on the local and gateway hops. `open_ended`: the window has no `start` of its own, so
    the totals are not cut off at `now`."""
    names = {t.id: t.name for t in cfg_targets}
    addresses = {t.id: getattr(t, "address", "") or "" for t in cfg_targets}
    order = canonical_order(cfg_targets)
    # end_time is passed only with `start`: a repository that takes none (the characterization fake) is called as before
    hop_stats = await (repository.get_hop_stats(start_time) if open_ended
                       else repository.get_hop_stats(start_time, now))
    hop_stats.sort(key=lambda h: order.index(h["target_id"]) if h["target_id"] in order else 999)
    primary, later_lossy, max_lan_loss = _lossy_hops(hop_stats, categories, ignoring, material)
    labels = {h["target_id"]: hop_label(h["target_id"], names, addresses) for h in hop_stats}
    return hop_stats, primary, later_lossy, labels, max_lan_loss


def _lossy_hops(hop_stats, categories: Dict[str, Optional[str]], ignoring: frozenset, material: float):
    """The first hop with elevated loss, the later hops that also lose, and the worst loss on the local and gateway hops."""
    primary = find_primary_failing_hop(hop_stats, ignoring, material)
    later_lossy = []
    if primary:
        later_lossy = [h for h in hop_stats[hop_stats.index(primary) + 1:]
                       if h["sent"] and h["loss_pct"] >= material and h["target_id"] not in ignoring]
    local_hops = [h for h in hop_stats if categories.get(h["target_id"]) in ("local", "gateway") and h["sent"]
                  and h["target_id"] not in ignoring]
    return primary, later_lossy, max((h["loss_pct"] for h in local_hops), default=None)


def _minute_ranges(spans: Iterable[Tuple[float, float]]) -> List[Tuple[int, int]]:
    """The whole minutes the spans touch, as merged (first, last) ranges, so no minute is counted twice."""
    ranges: List[Tuple[int, int]] = []
    for start, end in sorted(spans):
        first, last = int(start // 60), int(max(start, end - 0.001) // 60)
        if ranges and first <= ranges[-1][1] + 1:
            ranges[-1] = (ranges[-1][0], max(ranges[-1][1], last))
        else:
            ranges.append((first, last))
    return ranges


async def _outage_hop_stats(repository: "DossierRepository", order: List[str], outages: List[OutageBuilder],
                            now: float) -> List[Dict[str, Any]]:
    """Each hop's probes in the minutes of the drops of `outages` (the per-minute rollups), in path order; empty when
    there are no figures for those minutes."""
    totals: Dict[str, List[int]] = {}
    spans = [(m.start, now if m.end is None else m.end) for o in outages for m in o.members]
    for first, last in _minute_ranges(spans):
        for h in await repository.get_hop_stats(first * 60.0, last * 60.0):
            total = totals.setdefault(h["target_id"], [0, 0])
            total[0] += h["sent"]
            total[1] += h["lost"]
    stats = [{"target_id": tid, "sent": sent, "lost": lost, "loss_pct": round(lost / sent * 100.0, 2) if sent else 0.0}
             for tid, (sent, lost) in totals.items()]
    stats.sort(key=lambda h: order.index(h["target_id"]) if h["target_id"] in order else 999)
    return stats if any(h["sent"] for h in stats) else []


async def _outage_loss(repository: "DossierRepository", order: List[str], outages: List[OutageBuilder], now: float,
                       categories: Dict[str, Optional[str]], ignoring: frozenset, material: float) -> Dict[str, Any]:
    """The DossierFacts fields about the loss in the minutes of the provider's `outages`. Where loss starts is judged
    outage by outage, so one outage that also took the modem down does not move the start of all the others there."""
    stats = await _outage_hop_stats(repository, order, outages, now)
    if not stats:
        return {}
    found: Dict[Optional[str], List[str]] = {}  # place -> the hop each outage that starts there starts at
    for outage in outages:
        one = await _outage_hop_stats(repository, order, [outage], now)
        first = find_primary_failing_hop(one, ignoring, material)
        if first:
            found.setdefault(place_of(first, categories, one), []).append(first["target_id"])
    # by the most outages; level ones by the place nearest the premises
    nearest = {h["target_id"]: n for n, h in enumerate(stats)}
    starts = [(place, max(sorted(set(ids), key=nearest.__getitem__), key=ids.count), len(ids))
              for place, ids in found.items()]
    starts.sort(key=lambda s: (-s[2], nearest[s[1]]))
    primary = next((h for h in stats if starts and h["target_id"] == starts[0][1]), None)
    later = [] if primary is None else [h for h in stats[stats.index(primary) + 1:]
                                        if h["sent"] and h["loss_pct"] >= material and h["target_id"] not in ignoring]
    router = [h["loss_pct"] for h in stats if categories.get(h["target_id"]) == "local" and h["sent"]
              and h["target_id"] not in ignoring]
    return {"outage_hop_stats": stats, "outage_starts": starts, "outage_primary": primary,
            "outage_primary_place": starts[0][0] if starts else None,
            "outage_later_lossy": later, "outage_max_router_loss": max(router, default=None)}


async def _modem_evidence(line, config, start_time: float, now: float):
    """What the modem shows: the latest snapshot, the window's snapshots, the new uncorrectable codewords, whether the
    snapshot can be trusted, the levels used, the channels outside them and whether any of it points at the line."""
    docsis_snapshot = None
    window_snaps: List[DocsisSignalSnapshot] = []
    if line is not None:
        docsis_snapshot = await line.get_latest_docsis_snapshot()
        window_snaps = await line.get_docsis_snapshots_in_range(start_time, now, padding_seconds=0)
    unc_increase = _uncorrectable_increase(window_snaps)

    snap_ok = bool(docsis_snapshot and docsis_snapshot.status not in ("unconfigured", "error"))
    line_levels = getattr(config, "line_signal", None) or docsis.DEFAULT_LEVELS
    degraded_channels = []
    if snap_ok:
        degraded_channels = sorted(
            (c for c in docsis_snapshot.channels if _is_degraded(c, line_levels)),
            key=lambda c: (c.uncorrectables_recent or 0, c.uncorrectables or 0,
                           -(c.snr_db if c.snr_db is not None else 99.0)),
            reverse=True,
        )
    rf_evidence = bool(degraded_channels or unc_increase > 0)
    return docsis_snapshot, window_snaps, unc_increase, snap_ok, line_levels, degraded_channels, rf_evidence


async def collect_dossier_facts(repository: "DossierRepository", config, window: ReportWindow, line=None, *, hours: int,
                                zone: Optional[tzinfo] = None, traffic=None,
                                event_devices: Optional[Collection[str]] = None,
                                outage_loss: bool = False, modems: Collection[str] = (),
                                wan_device: Optional[str] = None) -> DossierFacts:
    """`window` (reports.common.ReportWindow): the dossier covers [start, now]; `rolling` for "the last `hours`" (the
    dossier's own), else a window with a start of its own and hop totals that stop at `now` (the AI pack's windows end at
    their own end time). `window.ignoring`: the hops that ignore ping now (engine.path_rules); their loss counts in no
    finding. `zone`: the clock "Generated" and the busy hours are shown on (default: the window's). `line` is the line
    device's DocsisHistory (pengumon.lines.docsis); without one the dossier has no modem readings. `traffic`: (device id, devices.traffic.Namer in "generic" mode) of the router
    that reports traffic per client: the busy-line incidents' hours name the top downloader by its kind.
    `outage_loss`: also each hop's loss in the minutes of the provider's outages (the dossier's text needs it).
    `modems`: the ids of the modem devices, to name them in a restart's note (reports.outages.restart_note).
    With `outage_loss`, the times that repeat are read too (`wan_device`: the device whose WAN rates say when the line was
    busy): a short outage that is one of them, on a day the line had the burst, is not put to the provider.
    `event_devices`: only these devices' stored events are listed (a browser previewing without a device,
    pengumon.devices.preview.event_devices); None: every device's."""
    ignoring, now, start_time = window.ignoring, window.now, window.start
    zone = window.tz if zone is None else zone

    rows = await repository.get_incidents_since(start_time)
    incidents, excluded = split_incidents(rows)
    total_incidents = len(incidents)
    builders = await window_outages(repository, config, start_time, now)
    rules = Rules.from_config(config)
    restarts = await own_restarts(repository, min([start_time, *(o.start for o in builders)]), now, modems,
                                  event_devices)
    findings = await repeat_findings(repository, window.tz, now, traffic, wan_device) if outage_loss else []
    outages = []
    for o in builders:
        summary = {**o.summary(now, rules), "side": outage_side(o)}
        note = restart_note(o.start, now if summary["end_time"] is None else summary["end_time"], restarts)
        if note and summary["side"] == "provider":  # not put to the provider
            summary.update(side="restart", restart=note)
        repeat = home_repeat(summary, findings, window.tz)
        if repeat and summary["side"] == "provider":
            summary.update(side="repeat", repeat=repeat)
        outages.append(summary)
    total_dur_sec = sum(lasted(r, now) for r in incidents)
    total_dur_min = round(total_dur_sec / 60.0, 1)
    busy_pct = getattr(getattr(config, "classifier", None), "busy_load_pct", 60.0)
    under_load = sum(1 for r in incidents if (r.get("load_pct") or 0) >= busy_pct)
    causes = [(c, n, m) for c, (n, m) in sorted(cause_totals(incidents, now).items(), key=lambda kv: -kv[1][0])]

    cfg_targets = config_targets(config)
    names = {t.id: t.name for t in cfg_targets}
    categories = {t.id: getattr(t, "category", None) for t in cfg_targets}
    probes = {t.id: probe_words(t) for t in cfg_targets if getattr(t, "probe", "icmp") != "icmp"}
    material = material_loss_points(config)
    hop_stats, primary, later_lossy, labels, max_lan_loss = await _hop_findings(
        repository, cfg_targets, categories, start_time, now, window.rolling, ignoring, material)

    during: Dict[str, Any] = {}
    if outage_loss:
        provider = [b for b, o in zip(builders, outages) if o["side"] == "provider"]
        during = await _outage_loss(repository, canonical_order(cfg_targets), provider, now, categories, ignoring,
                                    material)
    for h in during.get("outage_hop_stats", []):
        labels.setdefault(h["target_id"], hop_label(h["target_id"], names, {}))

    (docsis_snapshot, window_snaps, unc_increase, snap_ok, line_levels, degraded_channels,
     rf_evidence) = await _modem_evidence(line, config, start_time, now)

    speed = await _speed_summary(repository, config, start_time, now)
    device_events = (await events_between(repository, None, start_time, now)
                     if hasattr(repository, "get_device_events") else [])
    if event_devices is not None:
        device_events = [e for e in device_events if e.device_id in event_devices]
    busy_traffic = await _busy_traffic(repository, rows, busy_pct, traffic, now, zone)
    spikes = await spike_summary(repository, config, start_time, now, zone)

    return DossierFacts(
        hours=hours,
        now=now,
        total_incidents=total_incidents,
        total_dur_sec=total_dur_sec,
        total_dur_min=total_dur_min,
        excluded=excluded,
        busy_pct=busy_pct,
        under_load=under_load,
        by_cause=causes,
        hop_stats=hop_stats,
        ignoring=ignoring,
        probes=probes,
        material=material,
        primary=primary,
        primary_place=place_of(primary, categories, hop_stats),
        later_lossy=later_lossy,
        labels=labels,
        names=names,
        max_lan_loss=max_lan_loss,
        docsis_snapshot=docsis_snapshot,
        snap_ok=snap_ok,
        has_window_snaps=bool(window_snaps),
        window_readings=len(window_snaps),
        modem_unanswered=sum(1 for s in window_snaps if s.status == "error"
                             and (s.error_kind is None or s.error_kind in UNREACHABLE_KINDS)),
        unc_increase=unc_increase,
        degraded=[(c, channel_finding(c, line_levels)) for c in degraded_channels],
        rf_evidence=rf_evidence,
        local_name=next((t.name for t in cfg_targets if categories.get(t.id) == "local"), "the local router"),
        gw_name=next((t.name for t in cfg_targets if categories.get(t.id) == "gateway"), "the gateway"),
        line_levels=line_levels,
        zone=zone,
        speed=speed,
        outages=outages,
        **during,
        device_events=device_events,
        busy_traffic=busy_traffic,
        spikes=spikes,
        brief_losses=await brief_loss_summary(repository, config, start_time, now, zone),
        minor=minor_count(rows),
    )


BUSY_TRAFFIC_HOURS = 3  # busy hours the dossier names


async def _busy_traffic(repository: "DossierRepository", rows, busy_pct: float, traffic, now: float, zone: tzinfo) -> List[Dict[str, Any]]:
    """The hours of the window's busy-line incidents with the router's traffic in them, the busiest first (at most
    BUSY_TRAFFIC_HOURS, and the hours not published yet after them)."""
    if traffic is None:
        return []
    device_id, namer = traffic
    wanted: set = set()
    for r in rows:
        if is_service_kind(r.get("kind")) or not (r.get("expected") or (r.get("load_pct") or 0) >= busy_pct):
            continue
        end = r["end_time"] if r.get("end_time") is not None else now
        wanted.update(range(int(r["start_time"] // 3600) * 3600, int(end // 3600) * 3600 + 1, 3600))
    if not wanted:
        return []
    found = await hours_explained(repository, device_id, min(wanted), max(wanted), namer, max_hours=10**6, tz=zone)
    seen = {h["hour"]: h for h in found if h["hour"] in wanted}
    ready = sorted((h for h in seen.values() if h["available"]), key=lambda h: -(h["down"] or 0))
    pending = [h for h in seen.values() if not h["available"] and h["state"] == NOT_YET]
    return ready[:BUSY_TRAFFIC_HOURS] + pending[:1]


async def _speed_summary(repository: "DossierRepository", config, start_time: float, end_time: float) -> Optional[SpeedSummary]:
    """The speed tests that started in the window against the plan speed (Settings > Your line); None without any."""
    rows = await repository.get_speed_tests(start_time, end_time, limit=10_000)
    line = getattr(config, "line", None)
    return summarize(rows, getattr(line, "down_mbps", None), getattr(line, "up_mbps", None))


# The ticket's sentence after "Loss is first elevated at <hop>: <n>%.", by where that hop sits.
_TICKET_PLACE = {
    "first_isp": " That is the provider's first router; the gateway answered, so the loss starts on the line or at "
                 "that router.",
}


def _plural(n: int, one: str, many: Optional[str] = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _span(seconds: float) -> str:
    """A duration in words: "none", "45 seconds", "2 minutes 5 seconds", "1 hour 5 minutes"."""
    total = round(seconds)
    if total <= 0:
        return "none"
    h, rest = divmod(total, 3600)
    m, sec = divmod(rest, 60)
    parts = [_plural(h, "hour")] if h else []
    if m:
        parts.append(_plural(m, "minute"))
    if sec and not h:
        parts.append(_plural(sec, "second"))
    return " ".join(parts)


def _hop_name(name: str) -> str:
    """A target name without a leading "Hop 3:" (the table's own Hop column carries the number)."""
    return re.sub(r"^\s*Hop\s+\d+\s*[:\-–]\s*", "", name) or name


def _place_text(f: DossierFacts, place: Optional[str]) -> str:
    """The rest of "- Loss first appears at <hop>": what that place means, without claiming more than it shows."""
    if place == "gateway":
        return (f", the gateway probed on its home-side address, while {f.local_name} answers. These probes do not "
                "use the line, so the gateway itself stopped answering (restarting, overloaded, or the link from the "
                "router to it); a line fault shows here only if it made the gateway restart."
                + (" The modem's RF signs above are a separate finding." if f.rf_evidence else ""))
    if place == "first_isp":
        return (", the provider's first router, while the gateway answers: the line or that router."
                + (" The modem's RF signs in the same window point to the line itself." if f.rf_evidence else ""))
    if place == "isp":
        return ", inside the provider's network past its first router; the hops before it show no comparable loss."
    if place == "internet":
        return ", past the provider's routers."
    return "."


def _speed_lines(s: SpeedSummary) -> List[str]:
    """The "Speed tests" section: what ran, the speeds against the plan, the delay under load."""
    L = ["", "## Speed tests", f"- **Tests in the window:** {counts_text(s)}"]
    for text in (direction_text("Download", s.down_median, s.down_low, s.plan_down),
                 direction_text("Upload", s.up_median, s.up_low, s.plan_up), method_text(s), under_text(s),
                 latency_text(s)):
        if text:
            L.append(f"- {text}")
    if not s.measured:
        L.append("- No test measured a speed.")
    if not (s.plan_down or s.plan_up):
        L.append("- No plan speed is set in Pengumon (Settings > Your line), so the speeds are not compared with one.")
    return L


def _speed_ticket(s: SpeedSummary) -> str:
    """The ticket's one line about the speed tests."""
    parts = [t for t in (direction_text("download", s.down_median, None, s.plan_down),
                         direction_text("upload", s.up_median, None, s.plan_up), under_text(s)) if t]
    return f"Speed tests ({counts_text(s)}): " + "; ".join(parts) + "."


def _header_lines(f: DossierFacts) -> List[str]:
    """The title, the time and window, and the local-hardware line."""
    hours = f.hours
    max_lan_loss = f.max_lan_loss

    L: List[str] = [
        "# Broadband Packet Loss Evidence Report",
        f"**Generated:** {datetime.fromtimestamp(f.now, f.zone).strftime('%Y-%m-%d %H:%M:%S %Z')} | "
        f"**Observation window:** past {_plural(hours, 'hour')}",
    ]
    if max_lan_loss is None:
        L.append("**Local hardware:** no local or gateway probes in this window")
    else:
        L.append(f"**Local hardware:** {max_lan_loss}% worst loss across local and gateway hops "
                 f"({'below' if max_lan_loss < f.material else 'at or above'} the {f.material}% "
                 f"threshold)")
    return L


OUTAGES_LISTED = 20  # in the summary
OUTAGES_IN_TICKET = 10
_PLACE_NAMES = {"router": "router", "gateway": "modem", "line": "line", "isp": "provider network",
                "internet": "public servers", "dns": "DNS"}


def _sides(f: DossierFacts) -> Dict[str, List[Dict[str, Any]]]:
    """The window's outages by where they started, newest first."""
    sides: Dict[str, List[Dict[str, Any]]] = {"provider": [], "restart": [], "repeat": [], "home": [], "other": []}
    for o in reversed(f.outages):
        sides[o.get("side", "provider")].append(o)
    return sides


def _down(outages: List[Dict[str, Any]]) -> str:
    seconds = sum(o["down_seconds"] for o in outages)
    return f"fully down {_span(seconds)} in total" if round(seconds) else "never fully down"


def _outage_item(o: Dict[str, Any], zone: tzinfo) -> str:
    """"Nov 8 03:12:05 to 03:37:05 (25 minutes): down 14 minutes, 7 drops, line, likely maintenance"."""
    start = datetime.fromtimestamp(o["start_time"], zone)
    text = f"{start.strftime('%b')} {start.day} {start.strftime('%H:%M:%S')}"
    if o["end_time"] is None:
        text += " and still going"
    else:
        end = datetime.fromtimestamp(o["end_time"], zone)
        text += " to " + ("" if end.date() == start.date() else f"{end.strftime('%b')} {end.day} ") + end.strftime("%H:%M:%S")
    text += f" ({_span(o['duration_seconds'])}): "
    parts = [f"down {_span(o['down_seconds'])}" if round(o["down_seconds"]) else "degraded, not fully down"]
    if o["drops"] > 1:
        parts.append(f"{o['drops']} drops")
    parts.append(" and ".join(_PLACE_NAMES.get(p, p) for p in o["places"]))
    if o["likely_maintenance"]:
        parts.append("likely maintenance")
    return text + ", ".join(parts)


def _primary_of(f: DossierFacts) -> Tuple[Optional[Dict[str, Any]], Optional[str], List[Dict[str, Any]]]:
    """(first hop with elevated loss, where it sits, later lossy hops) as the text states them: from the minutes of the
    provider's outages when there are figures for them, else from the whole window."""
    if f.outage_hop_stats:
        return f.outage_primary, f.outage_primary_place, f.outage_later_lossy
    return f.primary, f.primary_place, f.later_lossy


_START_WORDS = {"home": "at the router ({})", "gateway": "at the modem ({})", "first_isp": "at the provider's first router ({})",
                "isp": "inside the provider's network ({})", "internet": "past the provider's routers ({})", None: "at {}"}


def _starts_text(f: DossierFacts, count: int) -> str:
    """"at the provider's first router (X) in 2 of 9, at the modem (Y) in 1; 6 show no packet loss to place"."""
    parts = [f"{_START_WORDS[place].format(f.labels[hop])} in {n}" + (f" of {count}" if i == 0 else "")
             for i, (place, hop, n) in enumerate(f.outage_starts)]
    rest = count - sum(n for _, _, n in f.outage_starts)
    text = ", ".join(parts)
    if not parts:
        return f"none of the {count} shows packet loss that starts at one hop"
    return text + (f"; {rest} {'shows' if rest == 1 else 'show'} no packet loss to place" if rest else "")


def _outage_summary_lines(f: DossierFacts) -> List[str]:
    """The head of the summary: the provider's outages, the loss during them, and what was left out."""
    if not f.outages:
        return []
    sides = _sides(f)
    provider, home, other = sides["provider"], sides["home"], sides["other"]
    L: List[str] = []
    if provider:
        L.append(f"- **Outages at the line or in the provider's network:** {len(provider)}, {_down(provider)} (drops that "
                 f"followed each other at neighboring places of the path are one outage).")
        L += [f"  - {_outage_item(o, f.zone)}" for o in provider[:OUTAGES_LISTED]]
        if len(provider) > OUTAGES_LISTED:
            L.append(f"  - {len(provider) - OUTAGES_LISTED} older ones are not listed here (Download CSV has all).")
        if f.outage_hop_stats:
            L.append(f"- **Where loss starts, outage by outage:** {_starts_text(f, len(provider))}. Section 2 lists "
                     "each hop's loss in the minutes of these outages.")
    else:
        L.append("- **Outages at the line or in the provider's network:** none in this window.")
    near = sides["restart"]
    if near:
        L.append(f"- **Short outages right after a restart of your own router or modem, not part of this request:** {len(near)}, "
                 f"{_down(near)}.")
        L += [f"  - {_outage_item(o, f.zone)}; {o['restart']}" for o in near[:OUTAGES_LISTED]]
        if len(near) > OUTAGES_LISTED:
            L.append(f"  - {len(near) - OUTAGES_LISTED} older ones are not listed here (Download CSV has all).")
    repeat = sides["repeat"]
    if repeat:
        L.append(f"- **Part of a time that repeats while your home uses the line heavily, not part of this request:** "
                 f"{len(repeat)}, {_down(repeat)}. Probably a device or job at home; the timing fits, which is no proof.")
        L += [f"  - {_outage_item(o, f.zone)}; repeats at {o['repeat']}" for o in repeat[:OUTAGES_LISTED]]
        if len(repeat) > OUTAGES_LISTED:
            L.append(f"  - {len(repeat) - OUTAGES_LISTED} older ones are not listed here (Download CSV has all).")
    if home:
        L.append(f"- **Outages that started at home (router or modem), not part of this request:** {len(home)}, "
                 f"{_down(home)}.")
    if other:
        L.append(f"- **Outages of DNS lookups or public servers only (no place shown):** {len(other)}, {_down(other)}.")
    return L


def _summary_lines(f: DossierFacts) -> List[str]:
    """Section 1: the provider's outages first, then the incident totals, busy hours and the first failing hop."""
    primary = f.primary

    L: List[str] = ["", "## 1. Summary"]
    L += _outage_summary_lines(f)
    L += [f"- **Recorded incidents:** {f.total_incidents}",
          f"- **Cumulative duration:** {_span(f.total_dur_sec)}"]
    if f.by_cause:
        parts = ", ".join(f"{CAUSE_WORDS.get(c, c)}: {n} ({_span(m * 60)})" for c, n, m in f.by_cause)
        L.append(f"- **By cause:** {parts}")
    if f.under_load:
        L.append(f"- {f.under_load} of these occurred while the line was at {f.busy_pct:g}% load or more.")
    if f.busy_traffic:
        L.append("- **Busy hours, by the router's own traffic count:** "
                 + "; ".join(h["text"] for h in f.busy_traffic) + ".")
    if f.excluded:
        L.append(f"- {_plural(f.excluded, 'event')} during heavy line load {'was' if f.excluded == 1 else 'were'} excluded (expected).")
    if f.minor:
        L.append(f"- {_plural(f.minor, 'event')} at a single internet server, or over IPv6 only, while the rest of the internet "
                 f"answered {'was' if f.minor == 1 else 'were'} left out (not the line).")
    L += _brief_loss_lines(f.brief_losses)
    L += _spike_lines(f.spikes)
    if _sides(f)["provider"] and f.outage_hop_stats:
        return L  # said above, from the outages' own minutes
    over = " over the whole window" if f.outages else ""
    if primary:
        L.append(f"- **First hop with elevated loss{over}:** {f.labels[primary['target_id']]} "
                 f"({primary['loss_pct']}% loss).")
    else:
        L.append(f"- No single failing hop was isolated{over}: no hop's loss exceeds that of the hops before it by "
                 f"{f.material} points or more.")
    return L


def _brief_loss_lines(losses: Optional[Dict[str, Any]]) -> List[str]:
    """The summary's line about the brief losses (none without any): how many, by stage, and per day."""
    if not losses or not losses["count"]:
        return []
    days = ", ".join(f"{d['day']}{' (part)' if d['partial'] else ''}: {d['count']}" for d in losses["days"])
    return [f"- **Brief losses:** {losses['count']} ({brief_loss_words(losses)} Per day: {days}."]


def _spike_lines(spikes: Optional[Dict[str, Any]]) -> List[str]:
    """The summary's line about the brief latency spikes (none without any): how many, by stage, and per day."""
    if not spikes or not spikes["count"]:
        return []
    days = ", ".join(f"{d['day']}{' (part)' if d['partial'] else ''}: {d['count']}" for d in spikes["days"])
    return [f"- **Brief latency spikes:** {spikes['count']} (latency or jitter with no packet loss that ended within "
            f"{after_words(spikes['incident_after_seconds'])}; not counted as incidents): "
            f"{stage_words(spikes['by_stage'])}. Per day: {days}."]


def _hop_table_lines(f: DossierFacts) -> List[str]:
    """Section 2: the loss per hop table (with the loss during the provider's outages) and the note on later hops."""
    primary, _, later_lossy = _primary_of(f)
    during = {h["target_id"]: h for h in f.outage_hop_stats}

    L: List[str] = ["", "## 2. Loss per hop",
          f"Probes are {'ICMP echo requests (TCP connections or HTTP requests for the hops noted) and DNS requests' if f.probes else 'ICMP/DNS requests'} sent about once per second per target; the table counts every probe "
          f"in the window, including those during heavy line load. Hops are listed from the premises outward."]
    if during:
        L.append(f"Loss % averages the whole window of {_plural(f.hours, 'hour')}, so short outages barely show in it. "
                 f"\"During outages\" counts only the minutes of the outages at the line or in the provider's network, "
                 f"and the notes go by it.")
    extra = " During outages |" if during else ""
    L += ["",
          f"| Hop | Target | Sent | Lost | Loss % |{extra} Avg RTT | Max RTT | Note |",
          "| :--- | :--- | :--- | :--- | :--- |" + (" :--- |" if during else "") + " :--- | :--- | :--- |"]
    for n, h in enumerate(f.hop_stats, 1):  # the position from the premises outward, not the internal target id
        tid = h["target_id"]
        probe = f.probes.get(tid, '')
        cell = ""
        if during:
            d = during.get(tid)
            cell = f" {d['loss_pct']}% |" if d and d["sent"] else " - |"
            note = hop_note(d or h, primary, f.ignoring, f.material, probe, " during outages") if d and d["sent"] \
                else "No figures for the outages"
        else:
            note = hop_note(h, primary, f.ignoring, f.material, probe)
        L.append(f"| Hop {n} | {_hop_name(f.names.get(tid, tid))} | {h['sent']} | {h['lost']} | {h['loss_pct']}% |{cell} "
                 f"{h['avg_ms']} ms | {h['max_ms']} ms | {note} |")
    if primary:
        if later_lossy:
            L += ["", f"Loss of {f.material} points or more is also present at later hops "
                      f"({', '.join(f.names.get(h['target_id'], h['target_id']) for h in later_lossy)}), so it continues past that point."]
        else:
            L += ["", f"Later hops show no comparable loss. Loss at a single intermediate hop can also be "
                      f"that router rate-limiting or deprioritizing ping, rather than traffic being dropped."]
    return L


def _modem_lines(f: DossierFacts) -> List[str]:
    """Section 3: the modem readings, the channels outside typical levels, router events, speed tests."""
    docsis_snapshot = f.docsis_snapshot
    degraded_channels = [c for c, _ in f.degraded]
    snap_ok = f.snap_ok
    unc_increase = f.unc_increase

    L: List[str] = ["", "## 3. Modem (DOCSIS) telemetry"]
    if docsis_snapshot is None or docsis_snapshot.status == "unconfigured":
        L.append("- No modem data: modem credentials are not configured in Pengumon.")
    elif docsis_snapshot.status == "error":
        L.append("- The modem could not be read at the last poll.")
    else:
        s, lv = docsis_snapshot, f.line_levels or docsis.DEFAULT_LEVELS  # "typical": the configured warning levels
        L += [f"- Downstream average power: {s.downstream_power_avg} dBmV (typical range "
              f"-{lv.ds_power_warning_abs_dbmv:g} to +{lv.ds_power_warning_abs_dbmv:g})",
              f"- Downstream average SNR: {s.downstream_snr_avg} dB (typically above {lv.ds_snr_warning_db:g})",
              f"- Upstream average power: {s.upstream_power_avg} dBmV (typically {lv.us_power_low_warning_dbmv:g} "
              f"to {lv.us_power_warning_dbmv:g})",
              f"- Uncorrectable codewords since modem boot: {s.uncorrectables_total:,}"]
        if f.has_window_snaps:
            L.append(f"- New uncorrectable codewords recorded in the window: {unc_increase:,}")
    if f.modem_unanswered:
        L.append(f"- The modem's status page did not answer in {f.modem_unanswered} of {f.window_readings} readings "
                 f"in the window.")

    if degraded_channels:
        worst = degraded_channels[0]
        L += ["", "### Channels outside typical levels", "",
              "| Direction | Channel | Frequency | Modulation | Power | SNR | Corrected | Uncorrectable | Finding |",
              "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |"]
        for c, finding in f.degraded:
            freq = f"{c.frequency_mhz:.1f} MHz" if c.frequency_mhz else "-"
            snr = f"{c.snr_db:.1f} dB" if c.snr_db is not None else "-"
            L.append(f"| {c.direction.title()} | `{c.channel_id}` | {freq} | {c.modulation or '-'} | "
                     f"{c.power_dbmv:.1f} dBmV | {snr} | {c.correcteds or 0:,} | {c.uncorrectables or 0:,} | {finding} |")
        L += ["", f"{len(degraded_channels)} of {len(docsis_snapshot.channels)} channels are outside typical levels; "
                  f"the most affected is {worst.direction} channel {worst.channel_id}."]
    elif snap_ok and docsis_snapshot.channels:
        L += ["", "- All bonded channels are within typical power and SNR ranges at the last poll."]

    if f.device_events:
        L += ["", "### Router events"]
        L += [f"- {datetime.fromtimestamp(e.ts, f.zone).strftime('%Y-%m-%d %H:%M')}: {e.device_id} "
              f"{event_text(e, f.zone)}" for e in f.device_events[-10:]]

    if f.speed is not None:
        L += _speed_lines(f.speed)
    return L


def _findings_lines(f: DossierFacts) -> List[str]:
    """Section 4: what the data shows, in wording that claims no more than it does."""
    primary, place, _ = _primary_of(f)
    degraded_channels = [c for c, _ in f.degraded]
    rf_evidence = f.rf_evidence
    snap_ok = f.snap_ok
    unc_increase = f.unc_increase

    L: List[str] = ["", "## 4. What the data shows"]
    if rf_evidence:
        bits = []
        if degraded_channels:
            bits.append(f"{len(degraded_channels)} channel(s) outside typical levels")
        if unc_increase > 0:
            bits.append(f"{unc_increase:,} new uncorrectable codewords in the window")
        L.append(f"- The modem reports RF-level signs: {'; '.join(bits)}. These are consistent with a "
                 f"cable-plant (RF) problem and justify a line check, but the probes alone do not prove the link.")
    elif snap_ok:
        L.append("- The modem shows no RF impairment in the window: no channel outside typical levels and no new "
                 "uncorrectable codewords. Any loss seen above is not explained by the modem's RF data.")
    else:
        L.append("- No modem data is available, so nothing can be said about the RF side.")
    during = bool(f.outage_hop_stats)
    if primary:
        head = "During the outages loss most often starts at" if during else "Loss first appears at"
        L.append(f"- {head} {f.labels[primary['target_id']]}{_place_text(f, place)}")
    elif during:
        L.append("- During the outages no single hop's loss stands out from the hops before it.")
    elif _sides(f)["provider"]:
        L.append("- There are no per-minute figures for the outages' minutes, and the whole window does not isolate a "
                 "single failing hop.")
    else:
        L.append("- The probes did not isolate a single failing hop.")
    return L


def _ticket_lines(f: DossierFacts) -> List[str]:
    """Section 5: the summary for a support ticket. Only the line and the provider's network are put to the provider:
    no outage that started at home, and no minor or expected incident."""
    hours = f.hours
    primary, place, _ = _primary_of(f)
    provider = _sides(f)["provider"]
    degraded_channels = [c for c, _ in f.degraded]
    rf_evidence = f.rf_evidence
    unc_increase = f.unc_increase

    L: List[str] = ["", "## 5. Summary for a support ticket", "```text"]
    head = f"Over the past {_plural(hours, 'hour')} Pengumon recorded"
    if provider:
        L.append(f"{head} {_plural(len(provider), 'outage')} at the line or in the provider's network, {_down(provider)}:")
        L += [f"  {_outage_item(o, f.zone)}" for o in provider[:OUTAGES_IN_TICKET]]
        if len(provider) > OUTAGES_IN_TICKET:
            L.append(f"  and {len(provider) - OUTAGES_IN_TICKET} earlier ones.")
    else:
        L.append(f"{head} no outage at the line or in the provider's network.")
    if f.outage_hop_stats:
        if f.outage_max_router_loss is not None:
            L.append(f"Loss to {f.local_name} during them: {f.outage_max_router_loss}%.")
    elif f.max_lan_loss is not None:
        L.append(f"Loss to {f.local_name} and {f.gw_name}: at most {f.max_lan_loss}%.")
    if f.outage_hop_stats:
        L.append(f"Where loss starts, outage by outage: {_starts_text(f, len(provider))}.")
    elif primary and place not in ("home", "gateway"):
        L.append(f"Loss is first elevated at {f.labels[primary['target_id']]}: {primary['loss_pct']}%."
                 + _TICKET_PLACE.get(place, ""))
    elif not primary and not f.outages:
        L.append("No single failing hop could be isolated from the probe data.")
    if f.speed is not None and f.speed.measured:
        L.append(_speed_ticket(f.speed))
    if rf_evidence:
        if degraded_channels:
            w = degraded_channels[0]
            freq = f" at {w.frequency_mhz:.1f} MHz" if w.frequency_mhz else ""
            L.append(f"Modem: {w.direction} channel {w.channel_id}{freq} is outside typical levels "
                     f"({len(degraded_channels)} channel(s) in total).")
        if unc_increase > 0:
            L.append(f"Modem: {unc_increase:,} new uncorrectable codewords in the window.")
        L.append("Request: please check the line (tap, drop, connectors) for RF impairment.")
    elif provider:
        L.append("Request: please check your side (line, local node, network) for these times.")
    L += ["```"]
    return L


def render_dossier_markdown(f: DossierFacts) -> str:
    """The dossier text: formatting only, no data access and no decisions beyond wording."""
    L: List[str] = _header_lines(f)
    L += _summary_lines(f)
    L += _hop_table_lines(f)
    L += _modem_lines(f)
    L += _findings_lines(f)
    L += _ticket_lines(f)
    return "\n".join(L)


async def build_dossier(repository: "DossierRepository", config, hours: int, now: Optional[float] = None, line=None,
                        ignoring: Iterable[str] = (), tz_name: Optional[str] = None,
                        tz_offset_minutes: int = 0, traffic=None,
                        event_devices: Optional[Collection[str]] = None,
                        modems: Collection[str] = (), wan_device: Optional[str] = None) -> Dict[str, Any]:
    """`tz_name` / `tz_offset_minutes`: the viewer's zone, the fallbacks of timeofday.viewer_zone (Settings wins)."""
    now = now or time.time()
    window = ReportWindow.for_viewer(config, now - hours * 3600, now, now, tz_name=tz_name,
                                     tz_offset_minutes=tz_offset_minutes, ignoring=ignoring, rolling=True)
    facts = await collect_dossier_facts(repository, config, window, line, hours=hours, traffic=traffic,
                                        event_devices=event_devices, outage_loss=True,
                                        modems=modems, wan_device=wan_device)
    sides = _sides(facts)
    primary = _primary_of(facts)[0]
    return {
        "observation_hours": hours,
        "total_incidents": facts.total_incidents,
        "total_duration_seconds": facts.total_dur_sec,
        "total_duration_minutes": facts.total_dur_min,
        "excluded_expected": facts.excluded,
        "excluded_minor": facts.minor,
        "primary_failing_hop": primary["target_id"] if primary else None,
        "hop_stats": facts.hop_stats,
        "outage_hop_stats": facts.outage_hop_stats,
        "provider_outages": len(sides["provider"]),
        "provider_down_seconds": sum(o["down_seconds"] for o in sides["provider"]),
        "home_outages": len(sides["home"]),
        "restart_outages": len(sides["restart"]),
        "repeat_outages": len(sides["repeat"]),
        "other_outages": len(sides["other"]),
        "docsis": facts.docsis_snapshot,
        "formatted_markdown": render_dossier_markdown(facts),
    }
