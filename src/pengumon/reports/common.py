"""What the reports share: the configured targets in their order, hop labels, the failing-hop rule and the
split of incident rows into real and expected ones; and the lock that builds one AI pack at a time."""

import asyncio
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta, timezone, tzinfo
from typing import Any, Dict, Iterable, List, Optional

from pengumon.incidents.taxonomy import incident_cause, is_minor_kind, is_service_kind
from pengumon.reports.settings import ReportsConfig
from pengumon.timeofday import viewer_zone

_DEFAULTS = ReportsConfig()

# One AI pack at a time, whoever asks (GET /api/ai-pack, the MCP `ai_pack` tool): a build reads the whole window and
# every module's history. A caller that finds it locked answers "busy" rather than queue.
pack_building = asyncio.Lock()


@dataclass(frozen=True)
class ReportWindow:
    """What a report is asked about, built once where the request is understood and passed down whole: the window
    [start, end], the clock `now` (an open incident has lasted until then; the window may end earlier), the zone days and
    hours are counted in (`tz`; `tz_offset_minutes` is the fixed offset it falls back to, kept for the pack's facts),
    and the hops that ignore ping now. `rolling`: the window is "the last N hours up to now" (the dossier's own), not a
    window with a start of its own (the AI pack's)."""

    start: float
    end: float
    now: float
    tz: tzinfo = timezone.utc
    tz_offset_minutes: int = 0
    ignoring: frozenset = frozenset()
    rolling: bool = False
    zone_kind: str = "utc"  # named | offset | utc, and the zone's name: timeofday.viewer_zone's answer, for the pack's header
    zone_name: str = "UTC"

    @classmethod
    def of(cls, start: float, end: float, now: Optional[float] = None, *, tz: Optional[tzinfo] = None,
           tz_offset_minutes: int = 0, ignoring: Iterable[str] = (), rolling: bool = False) -> "ReportWindow":
        """A window in `tz`, or in the fixed offset `tz_offset_minutes` (east positive) when no zone is given."""
        return cls(start, end, time.time() if now is None else now,
                   tz or timezone(timedelta(minutes=tz_offset_minutes)), tz_offset_minutes, frozenset(ignoring), rolling)

    @classmethod
    def for_viewer(cls, config, start: float, end: float, now: float, *, tz_name: Optional[str] = None,
                   tz_offset_minutes: int = 0, ignoring: Iterable[str] = (), rolling: bool = False) -> "ReportWindow":
        """The window in the viewer's zone: the one place the fallbacks of timeofday.viewer_zone are applied (Settings
        wins, then the browser's zone `tz_name`, then its offset)."""
        tz, kind, name = viewer_zone(config, tz_name, tz_offset_minutes)
        return cls(start, end, now, tz, tz_offset_minutes, frozenset(ignoring), rolling, kind, name)


def material_loss_points(config) -> float:
    """How many percentage points above the hops before it make a hop lossy, and failing (reports.material_loss_points
    of the live config; its default without one)."""
    return getattr(getattr(config, "reports", None), "material_loss_points", _DEFAULTS.material_loss_points)


def config_targets(config) -> list:
    if not config:
        return []
    return list(config.targets) + list(config.dns_probes)


def canonical_order(cfg_targets: list) -> List[str]:
    return [t.id for t in cfg_targets]


def find_primary_failing_hop(hop_stats: List[Dict[str, Any]], ignoring: Iterable[str] = (),
                            material: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """First hop (list order) whose loss is at least `material` percentage points above every hop before it (None:
    the default of reports.material_loss_points).

    hop_stats must be in canonical order. Hops without probes are skipped, and so are the hops that ignore ping
    (`ignoring`, engine.path_rules): their unanswered pings are no loss on the path.
    """
    if material is None:
        material = _DEFAULTS.material_loss_points
    skip = set(ignoring)
    worst_before = 0.0
    for h in hop_stats:
        if not h["sent"] or h["target_id"] in skip:
            continue
        if h["loss_pct"] >= worst_before + material:
            return h
        worst_before = max(worst_before, h["loss_pct"])
    return None


def hop_label(target_id: str, names: Dict[str, str], addresses: Dict[str, str]) -> str:
    name = names.get(target_id, target_id)
    addr = addresses.get(target_id, "")
    return f"{name} ({addr})" if addr and addr not in name else name


def split_incidents(rows: List[Dict[str, Any]]):
    """(real network incidents, count of expected ones). App health incidents (service_down) are not about the
    line, so the network report leaves them out entirely; the minor ones (one internet server or IPv6 only, while the
    rest answered) are no down time and are counted on their own (minor_count)."""
    rows = [r for r in rows if not is_service_kind(r.get("kind")) and not is_minor_kind(r.get("kind"))]
    real = [r for r in rows if not r.get("expected")]
    return real, len(rows) - len(real)


def minor_count(rows: List[Dict[str, Any]]) -> int:
    """How many of the rows are minor incidents (taxonomy.MINOR_KINDS), which split_incidents leaves out."""
    return sum(1 for r in rows if is_minor_kind(r.get("kind")))


def lasted(r: Dict[str, Any], now: float) -> float:
    """How long an incident row lasted, in seconds; one still open has no duration yet: it has lasted until now."""
    return r["duration_seconds"] if r["duration_seconds"] is not None else max(0.0, now - r.get("start_time", now))


def cause_totals(incidents: Iterable[Dict[str, Any]], now: float) -> Dict[str, List[float]]:
    """{cause category: [incident count, minutes]} (incidents.taxonomy: the incident lanes' words), from the kind where
    it says enough: a cause code alone can stand for more than one place (older rows, and access_line_drop for upstream
    latency). The reports order them as they need."""
    causes: Dict[str, List[float]] = defaultdict(lambda: [0, 0.0])
    for r in incidents:
        cause = incident_cause(r.get("kind"), r["cause_code"], r.get("description"))
        causes[cause][0] += 1
        causes[cause][1] += lasted(r, now) / 60.0
    return causes
