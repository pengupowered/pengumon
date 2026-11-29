"""The window the inspector reads for one incident, and the constants that size it.

Shared by the inspector (incidents/inspector.py) and the incident evidence the database stores for it (db/evidence.py),
so both keep the same window and cannot drift apart. Pure apart from `end_of`, which reads the clock for an open
incident.
"""

import time
from dataclasses import dataclass
from typing import Optional

from pengumon.incidents.loss import LEAD_SECONDS, TAIL_SECONDS

# The window shown around an incident, and the lead-in that captures the drops which triggered it.
WINDOW_PADDING_SECONDS = 45.0
CALC_LEAD_SECONDS = LEAD_SECONDS  # the episode the stored loss span is read from, too (incidents.loss)
CALC_MIN_SECONDS = 20.0
CALC_TAIL_SECONDS = TAIL_SECONDS
SNAPSHOT_PADDING_SECONDS = 120.0
SNAPSHOT_REACH_SECONDS = 900.0  # a snapshot this far outside the window still describes it (one modem poll interval)

# Up to this long the inspector sends every raw probe; beyond it, buckets of about span / INSPECT_MAX_POINTS seconds.
INSPECT_RAW_MAX_SECONDS = 1800
INSPECT_MAX_POINTS = 1800  # per target


def end_of(start_time: float, end_time: Optional[float], duration_seconds: Optional[float], resolved: bool) -> float:
    """When an incident ended; one still open has lasted until now, and one with no duration at all, 10 seconds."""
    if end_time:
        return end_time
    if duration_seconds:
        return start_time + duration_seconds
    if not resolved:  # still open (no duration yet): the whole of it so far, not its first 10 seconds
        return max(start_time + 10.0, time.time())
    return start_time + 10.0


@dataclass(frozen=True)
class InspectionWindow:
    """The times the inspector reads for one incident (the incident's evidence, db/evidence.py, keeps the same ones)."""

    end: float  # when the incident ended
    window_start: float  # the window shown: the incident +- WINDOW_PADDING_SECONDS
    window_end: float
    calc_start: float  # the degradation episode the hop table is computed over
    calc_end: float


def inspection_window(start_time: float, end_time: Optional[float], duration_seconds: Optional[float],
                      resolved: bool) -> InspectionWindow:
    end = end_of(start_time, end_time, duration_seconds, resolved)
    # Per-hop impact is computed specifically during the degradation episode, with a lead-in buffer to capture the
    # initial packet drops that triggered the incident
    calc_start = start_time - CALC_LEAD_SECONDS
    return InspectionWindow(end=end, window_start=start_time - WINDOW_PADDING_SECONDS,
                            window_end=end + WINDOW_PADDING_SECONDS, calc_start=calc_start,
                            calc_end=max(end + CALC_TAIL_SECONDS, calc_start + CALC_MIN_SECONDS))
