"""Brief losses: loss, or a hard outage, that was over before it became an incident. Counted, not listed.

A loss episode that reaches the incident start rule (`classifier.consecutive_failures_for_incident` faulty rounds) is held
by the incident tracker (engine/classifier/tracker.py) until it has lasted `classifier.loss_incident_after_seconds`: then
it becomes an incident that starts where the loss started. One that ends sooner (by the incident end rule,
`consecutive_successes_for_recovery` healthy rounds) is stored as a BriefLoss in the `brief_losses` table
(db/brief_losses.py): never announced, never in the incident list, its counts, the timeline or the outages, and kept and
pruned like the incidents (`database.incident_retention_days`). The counterpart of a latency spike (incidents/spikes.py).
The history stored before them is not converted.

While the line keeps dropping (DROPPING_COUNT) the wait does not apply, so a line that is never down for long still becomes
incidents, an outage and an alert.
"""

from typing import Optional

from pydantic import BaseModel

# internal: how far before a brief loss the line's traffic is looked at, and the share of the line's capacity, in either
# direction, from which that is a burst. A rate is a 10 s average of the router's counters, so a burst of a few seconds
# shows as far less than it was, and the test that causes one is often seen in the readings just before. Of the 7 days
# measured, 0.7 % of all moments pass; every loss during the speed test of a mesh system did (22 % and up), no other did
BURST_BEFORE_SECONDS = 20.0
BURST_AFTER_SECONDS = 3.0  # (the end is known three healthy rounds late: no later reading is waited for)
BURST_PCT = 20.0

# internal: a line that keeps dropping. Once this many drops (brief losses that are no minor fault)
# ended within this many seconds, the next loss is an incident at once, without the wait. 3 drops in 30 minutes catch a line
# that drops every 10 minutes or more often, as far apart as the drops of one outage may be (incidents.group_gap_minutes).
# One in a traffic burst counts too: a busy line that keeps dropping is still dropping. In the 6 weeks measured no quiet day has
# three such drops that close together: only the minutes before a 9-minute outage do
DROPPING_COUNT = 3
DROPPING_SECONDS = 1800.0


class BriefLoss(BaseModel):
    """A loss episode that ended before it became an incident. `start_time` and `end_time` are its first and last faulty
    round, `kind` the incident kind it would have had (isp_loss, gateway_down, ...), `stage` that kind's cause category
    (taxonomy.incident_cause: router, gateway, line, isp, internet, dns, unknown), `load_pct` the highest WAN load from
    shortly before it to its end, in % of the line's capacity, and `burst` whether that was an upload or download burst
    (BURST_PCT; both None: the load is not known)."""

    id: Optional[int] = None
    start_time: float
    end_time: float
    kind: str
    stage: str
    load_pct: Optional[float] = None
    burst: Optional[bool] = None

    @property
    def duration_seconds(self) -> float:
        return max(0.0, self.end_time - self.start_time)
