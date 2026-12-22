"""Brief losses over a window (incidents/brief_losses.py): the counts GET /api/brief-losses answers and the reliability
report, the dossier, the AI pack and the MCP `incidents` tool state. The shape of the latency spikes' (reports/spikes.py),
with the ones during a traffic burst counted beside them; a brief loss counts where it started. None is left out of
`count`: a burst is a likely reason, not proof."""

from bisect import bisect_right
from datetime import tzinfo
from typing import Any, Dict, List

from pengumon.reports.repository_views import BriefLossesRepository
from pengumon.reports.spikes import after_words, by_stage, stage_words
from pengumon.time_windows import day_cells

DEFAULT_AFTER_SECONDS = 15.0  # classifier.loss_incident_after_seconds' default, for a caller without a config


def loss_after_seconds(config) -> float:
    """classifier.loss_incident_after_seconds of `config` (its default without one)."""
    return float(getattr(getattr(config, "classifier", None), "loss_incident_after_seconds", DEFAULT_AFTER_SECONDS))


async def brief_loss_rows(repository: "BriefLossesRepository", start: float, end: float) -> List[Dict[str, Any]]:
    """The brief losses that started in [start, end], oldest first; none from a repository that keeps none (a test's
    stand-in)."""
    if not hasattr(repository, "brief_losses_between"):
        return []
    return await repository.brief_losses_between(start, end)


def summarize_brief_losses(rows: List[Dict[str, Any]], start: float, end: float, tz: tzinfo,
                           after_seconds: float = DEFAULT_AFTER_SECONDS) -> Dict[str, Any]:
    """The answer of GET /api/brief-losses for the window [start, end] from its rows (docs/api.md): the total and how many
    of them came during an upload or download burst, the seconds they lasted together, the split by stage, and the counts
    per local calendar day of the window (windows.day_cells: the first and last day `partial`, with the `hours` they
    hold)."""
    cells = day_cells(start, end, tz)
    starts = [c["start"] for c in cells]
    counts, bursts = [0] * len(cells), [0] * len(cells)
    for r in rows:
        i = bisect_right(starts, r["start_time"]) - 1
        if 0 <= i < len(cells):
            counts[i] += 1
            bursts[i] += bool(r["burst"])
    return {
        "window_start": start,
        "window_end": end,
        "incident_after_seconds": after_seconds,
        "count": len(rows),
        "during_burst": sum(1 for r in rows if r["burst"]),
        "total_seconds": round(sum((max(0.0, r["end_time"] - r["start_time"]) for r in rows), 0.0), 1),
        "by_stage": by_stage(rows),
        "days": [{"day": c["day"], "start": c["start"], "end": c["end"], "partial": c["partial"], "hours": c["hours"],
                  "count": n, "during_burst": b} for c, n, b in zip(cells, counts, bursts)],
    }


async def brief_loss_summary(repository: "BriefLossesRepository", config, start: float, end: float,
                             tz: tzinfo) -> Dict[str, Any]:
    """summarize_brief_losses over the stored ones of [start, end], with the config's wait."""
    return summarize_brief_losses(await brief_loss_rows(repository, start, end), start, end, tz, loss_after_seconds(config))


def brief_loss_words(s: Dict[str, Any]) -> str:
    """"lost probes that were over within 15 s; not counted as incidents): provider's network 3. 2 of them came during ...":
    the sentence the dossier and the AI pack share, after the count and an opening parenthesis."""
    within = f"within {after_words(s['incident_after_seconds'])}" if s["incident_after_seconds"] else "at once"
    burst = (f" {s['during_burst']} of them came during an upload or download burst, a likely reason."
             if s["during_burst"] else "")
    return f"lost probes that were over {within}; not counted as incidents): {stage_words(s['by_stage'])}.{burst}"
