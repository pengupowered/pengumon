"""How v9 turned a `docsis_signals` row into a `line_samples` row, frozen: the channel model and the compact encoding of
the channels and the averages (`detail` format version 1, `summary`) as pengumon.lines.docsis wrote them when v9 was
written. Edit nothing here: the live encoder may gain fields and formats, which are not what v9 stored.

The model is the one v9 validated rows with, so a channel that would not validate gave none, and a row the v8 reader
would have refused (an unknown status) is copied as it is."""

import json
from typing import Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, Field

TECHNOLOGY = "docsis"
_DETAIL_FIELDS = ("channel_id", "direction", "frequency_mhz", "power_dbmv", "snr_db", "modulation", "correcteds",
                  "uncorrectables", "uncorrectables_recent")
_DIRECTION_CODES = {"downstream": "d", "upstream": "u"}
_SUMMARY_KEYS = ("ds_power", "ds_snr", "us_power")
_COMPACT = (",", ":")
# Statuses without a reading: their error counts are NULL, not 0 (an error row read nothing).
_NO_READING_STATUSES = frozenset({"error", "unconfigured"})


class _Channel(BaseModel):
    channel_id: int
    direction: Literal["downstream", "upstream"]
    frequency_mhz: float
    power_dbmv: float
    snr_db: Optional[float] = None
    modulation: Optional[str] = None
    correcteds: Optional[int] = 0
    uncorrectables: Optional[int] = 0
    uncorrectables_recent: int = 0
    unerrored: Optional[int] = None
    grades: Dict[str, str] = Field(default_factory=dict)


def _channels(channels_json: Optional[str]) -> List[_Channel]:
    """The channels of a v8 row: all of them, or none when one does not validate."""
    if not channels_json:
        return []
    try:
        return [_Channel(**c) for c in json.loads(channels_json)]
    except Exception:
        return []


def _detail(channels: List[_Channel]) -> Optional[str]:
    rows = []
    for channel in channels:
        values = channel.model_dump()
        values["direction"] = _DIRECTION_CODES[values["direction"]]
        rows.append([values[f] for f in _DETAIL_FIELDS])
    return json.dumps({"v": 1, "ch": rows}, separators=_COMPACT) if rows else None


def _summary(ds_power, ds_snr, us_power) -> Optional[str]:
    known = {k: v for k, v in zip(_SUMMARY_KEYS, (ds_power, ds_snr, us_power)) if v is not None}
    return json.dumps(known, separators=_COMPACT) if known else None


def line_sample_values(device_id: str, row: Tuple) -> Tuple:
    """A `docsis_signals` row (timestamp, downstream_power_avg, downstream_snr_avg, upstream_power_avg,
    uncorrectables_total, uncorrectables_recent, status, channels_json, error_kind) as the values of a `line_samples`
    row, in its column order: device_id, ts, technology, status, error_kind, error_message, errors_total,
    errors_recent, summary, detail."""
    ts, ds_power, ds_snr, us_power, total, recent, status, channels_json, error_kind = row
    status = status or "unconfigured"
    reading = status not in _NO_READING_STATUSES
    total, recent = total or 0, recent or 0
    return (device_id, ts, TECHNOLOGY, status, error_kind, None, total if reading else None,
            recent if reading else None, _summary(ds_power, ds_snr, us_power), _detail(_channels(channels_json)))
