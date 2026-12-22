"""The incident state machine: turns the per-round verdicts into incidents (onset, escalation, recovery), and brief
latency-only episodes into latency spikes (incidents.spikes), brief loss into brief losses (incidents.brief_losses)."""

from collections import deque
from dataclasses import dataclass
from typing import Callable, Deque, Optional, Union

from pengumon.engine.classifier_settings import ClassifierConfig
from pengumon.engine.classifier.evidence import EpisodeEvidence, Probes
from pengumon.engine.classifier.repository_views import TrackerRepository
from pengumon.engine.classifier.verdict import Verdict
from pengumon.engine.load import LoadReading
from pengumon.incidents.brief_losses import (BURST_AFTER_SECONDS, BURST_BEFORE_SECONDS, BURST_PCT, DROPPING_COUNT,
                                               DROPPING_SECONDS, BriefLoss)
from pengumon.incidents.model import Incident
from pengumon.incidents.spikes import LatencySpike
from pengumon.incidents.taxonomy import LATENCY_ONLY_KINDS, incident_cause, is_minor_kind
from pengumon.observability.telemetry import incidents_started


# What the record of an incident says when probing stopped under it (it did not recover as far as anyone knows)
MEASURING_STOPPED = ("Measuring stopped here: this computer could no longer send pings, so Pengumon cannot say whether "
                     "the network recovered.")


@dataclass
class TrackerOutcome:
    started: Optional[Incident] = None  # created (and stored) this round
    resolved: Optional[Incident] = None  # resolved this round (no longer active)
    escalated: Optional[Incident] = None  # the active incident's severity rose to critical this round
    spike: Optional[LatencySpike] = None  # a latency-only episode ended before it became an incident (stored now)
    brief_loss: Optional[BriefLoss] = None  # a loss episode ended before it became an incident (stored now)

    def keep_brief(self, episode: Union[LatencySpike, BriefLoss, None]) -> None:
        """Notes what IncidentTracker.flush_pending returned."""
        if isinstance(episode, BriefLoss):
            self.brief_loss = episode
        else:
            self.spike = episode


class IncidentTracker:
    """Turns the per-round verdicts into incidents: onset, escalation, recovery. Knows nothing about probes.

    Side effects that belong to the classifier (the path-trace task, log lines, callbacks) are left to the
    caller, which reads them from the returned TrackerOutcome.

    A latency-only episode (a verdict of taxonomy.LATENCY_ONLY_KINDS, no round with loss) that meets the start rule is
    `pending`, not yet an incident: nothing is stored or announced until it has lasted
    `config.latency_incident_after_seconds` (judged at each faulty round), when it becomes the incident it would have
    been, starting where the episode started. It ends by the incident end rule (healthy rounds in a row), and one that
    ends first is stored as a latency spike.

    A loss episode waits the same way, for `config.loss_incident_after_seconds`, counted from its first round with loss. It
    becomes an incident in a round with loss, of the worst verdict seen while it waited; one that ends first is stored as a
    brief loss. A round with loss while a latency episode is pending turns it into a loss episode (loss is never a spike,
    and the episode is counted once): the incident it may become starts where the latency began.

    With a wait of 0 an episode of that sort is an incident at once. So is loss on a line that keeps dropping: when
    DROPPING_COUNT drops ended in the DROPPING_SECONDS before it began, it opens by the start rule alone. A drop is a brief
    loss (no minor fault) or an incident that opened this way, so the wait stays off until the line
    has been quiet. The drops are kept in memory only: after a restart they are counted afresh.

    When an incident ends, however it ends, its cause is judged again from all its probes (`judge`: evidence.judge_episode;
    without one the verdict of the start stays), and stored and announced with the final one.
    """

    def __init__(self, config: ClassifierConfig, repository: Optional[TrackerRepository] = None,
                 judge: Optional[Callable[[Incident, EpisodeEvidence], Optional[Verdict]]] = None,
                 load_between: Optional[Callable[[float, float], Optional[LoadReading]]] = None):
        self.config = config
        self.repository = repository
        self.active_incident: Optional[Incident] = None
        self.failure_counter: int = 0
        self.loss_failure_counter: int = 0
        self.latency_failure_counter: int = 0
        self.recovery_counter: int = 0
        self.last_failure_ts: float = 0.0
        # when the current run of loss / latency rounds began (an incident starts there, whatever the round spacing)
        self._loss_first_ts: float = 0.0
        self._latency_first_ts: float = 0.0
        self._stored_load_pct: Optional[float] = None
        # the episode waiting to become an incident (not stored); the first round with loss of it, when it had one (it is a
        # loss episode then); and the highest probe of the faulty rounds since nothing was held and the counters were last
        # zero (a latency spike's peak)
        self.pending: Optional[Incident] = None
        self._pending_loss_ts: Optional[float] = None
        self._last_loss_ts: float = 0.0
        self._due = False  # `pending` has lasted its wait: it is an incident, even when it could not be stored yet
        self._run_peak: Optional[float] = None
        self._drops: Deque[float] = deque(maxlen=DROPPING_COUNT)  # when the last drops of the line ended
        self._without_wait = False  # the open incident is loss that opened because the line keeps dropping
        self._judge = judge
        self._load_between = load_between  # the highest line load between two times (LineLoad.peak_between)
        self.evidence = EpisodeEvidence()

    @property
    def idle(self) -> bool:
        """No incident open, no episode pending and no faulty round counted: a healthy round changes nothing."""
        return (self.active_incident is None and self.pending is None and not self.failure_counter
                and not self.loss_failure_counter and not self.latency_failure_counter)

    def _keeps_dropping(self, start: float) -> bool:
        """Whether loss that began at `start` is one more drop of a line that keeps dropping."""
        return (self.config.loss_incident_after_seconds > 0 and len(self._drops) == DROPPING_COUNT
                and 0 <= start - self._drops[0] <= DROPPING_SECONDS)

    def _waits(self, verdict: Verdict, is_loss_or_outage: bool, start: float, ts: float) -> bool:
        """Whether an episode that began at `start` and meets the start rule this round waits as `pending` instead of
        opening at once."""
        if is_loss_or_outage or self.loss_failure_counter >= self.config.consecutive_failures_for_incident:
            return not self._lasted(start, ts, self.config.loss_incident_after_seconds) and not self._keeps_dropping(start)
        return verdict.kind in LATENCY_ONLY_KINDS and not self._lasted(start, ts, self.config.latency_incident_after_seconds)

    @staticmethod
    def _lasted(start: float, ts: float, wait: float) -> bool:
        """Whether an episode that began at `start` has lasted `wait` by `ts`. A clock that was set back since counts as
        lasted: how long it was cannot be known, and waiting for the clock to catch up would hide an outage."""
        return not 0 <= ts - start < wait

    async def _go_on(self, verdict: Verdict, is_loss_or_outage: bool, ts: float, outcome: TrackerOutcome) -> None:
        """A faulty round while an episode is pending: it becomes an incident once it has lasted its wait (judged now: a
        changed setting applies from this round)."""
        pending = self.pending
        if is_loss_or_outage:
            first = self._pending_loss_ts is None
            if first:
                self._pending_loss_ts = ts
            if first or (verdict.severity == "critical" and pending.severity != "critical"):
                self.pending = pending = pending.model_copy(update={
                    "kind": verdict.kind, "cause_code": verdict.cause, "title": verdict.title,
                    "description": verdict.description, "severity": verdict.severity,
                    "affected_targets": list(verdict.affected)})
            lasted = (self._lasted(self._pending_loss_ts, ts, self.config.loss_incident_after_seconds)
                      or (self._keeps_dropping(self._pending_loss_ts)
                          and self.loss_failure_counter >= self.config.consecutive_failures_for_incident))
        else:
            lasted = (self.latency_failure_counter >= self.config.consecutive_failures_for_latency_incident
                      and self._lasted(pending.start_time, ts, self.config.latency_incident_after_seconds))
        if lasted or self._due:
            self._due = True
            if self._pending_loss_ts is not None and self.config.loss_incident_after_seconds > 0:
                await self._judge_again(pending)  # it waited: more is known than when it began
            await self._open(pending, outcome)

    async def observe(
        self, verdict: Verdict, *, is_loss_or_outage: bool, reading: Optional[LoadReading], ts: float,
        peak_ms: Optional[float] = None, probes: Probes = (),
    ) -> TrackerOutcome:
        """Feeds one round's verdict in. `is_loss_or_outage` is judged on the base diagnosis, before the load
        adjustment; `reading` is the line load of this round, if known; `peak_ms` the slowest answered probe of the
        verdict's stage this round (RoundMetrics.peak_latency), the peak a latency spike records; `probes` the round's probes
        (RoundMetrics.probes), the evidence the cause is judged from again at the end."""
        outcome = TrackerOutcome()
        self.evidence.add(probes, self.config.window_probes, ts)
        held = self.active_incident or self.pending
        if reading is not None and held is not None:
            held.load_pct = max(held.load_pct or 0.0, reading.pct)

        # "busy" counts like healthy: the delay is explained by the load, so it neither builds up toward an
        # incident nor keeps an active one open.
        if verdict.is_fault:
            self.recovery_counter = 0
            self.last_failure_ts = ts
            self.evidence.begin()
            if peak_ms is not None:
                self._run_peak = peak_ms if self._run_peak is None else max(self._run_peak, peak_ms)

            if is_loss_or_outage:
                if self.loss_failure_counter == 0:
                    self._loss_first_ts = ts
                self._last_loss_ts = ts
                self.loss_failure_counter += 1
                self.failure_counter = self.loss_failure_counter
            else:
                if self.latency_failure_counter == 0:
                    self._latency_first_ts = ts
                self.latency_failure_counter += 1
                self.failure_counter = self.latency_failure_counter

            latency_threshold = self.config.consecutive_failures_for_latency_incident
            should_trigger = (
                self.loss_failure_counter >= self.config.consecutive_failures_for_incident
                or self.latency_failure_counter >= latency_threshold
            )

            if self.pending is not None and self.active_incident is None:
                await self._go_on(verdict, is_loss_or_outage, ts, outcome)
            elif should_trigger:
                if not self.active_incident:
                    # Start new incident accurately timed from onset
                    first_ts = self._loss_first_ts if is_loss_or_outage else self._latency_first_ts
                    actual_start = min(round(first_ts, 2), ts)  # (rounding must not put it after this round)
                    incident = Incident(
                        start_time=actual_start,
                        kind=verdict.kind,
                        cause_code=verdict.cause,
                        title=verdict.title,
                        description=verdict.description,
                        severity=verdict.severity,
                        affected_targets=list(verdict.affected),
                        resolved=False,
                        load_pct=reading.pct if reading else None,
                    )
                    if self._waits(verdict, is_loss_or_outage, actual_start, ts):
                        self.pending = incident  # held, not stored: it may end as a latency spike or a brief loss
                        self._pending_loss_ts = self._loss_first_ts if is_loss_or_outage else None
                    else:
                        await self._open(incident, outcome)
                else:
                    # Update active incident if cause escalated
                    if verdict.severity == "critical" and self.active_incident.severity != "critical":
                        self.active_incident.severity = "critical"
                        self.active_incident.kind = verdict.kind
                        self.active_incident.cause_code = verdict.cause
                        self.active_incident.title = verdict.title
                        self.active_incident.description = verdict.description
                        if self.repository and self.active_incident.id:
                            await self.repository.update_incident_classification(
                                self.active_incident.id,
                                self.active_incident.kind,
                                self.active_incident.cause_code,
                                self.active_incident.title,
                                self.active_incident.description,
                                self.active_incident.severity,
                            )
                        outcome.escalated = self.active_incident
        else:
            self.loss_failure_counter = 0
            self.latency_failure_counter = 0
            self.failure_counter = 0
            if self.active_incident:
                self.recovery_counter += 1
                if self.recovery_counter >= self.config.consecutive_successes_for_recovery:
                    # Resolve incident accurately at the last anomalous sample
                    resolve_ts = self.last_failure_ts if self.last_failure_ts > 0 else ts
                    resolve_ts = max(resolve_ts, self.active_incident.start_time)  # a clock stepped back
                    await self._close(resolve_ts)
                    outcome.resolved = self.active_incident
                    self.active_incident = None
            elif self.pending is not None:
                self.recovery_counter += 1
                if self.recovery_counter >= self.config.consecutive_successes_for_recovery:
                    # ended before it became an incident: brief, ending at its last faulty round
                    await self.settle_pending(outcome)
            if self.active_incident is None and self.pending is None:
                self._run_peak = None
                self.evidence.clear()
        return outcome

    async def _open(self, incident: Incident, outcome: TrackerOutcome) -> None:
        """Stores `incident` and makes it the active one (from pending, if it was)."""
        if self.repository:
            # Stored first: when this raises (database busy), no incident is held that was never stored, and the
            # failure counters (or the pending episode) stay, so the next faulty round tries again.
            incident.id = await self.repository.create_incident(incident)
        self.pending = self._pending_loss_ts = None
        self._due = False
        self.active_incident = incident
        self._without_wait = self.loss_failure_counter > 0 and self._keeps_dropping(incident.start_time)
        self._stored_load_pct = incident.load_pct
        outcome.started = incident
        incidents_started.add(1, {"kind": incident.kind, "severity": incident.severity})

    def _pending_brief(self) -> Union[LatencySpike, BriefLoss, None]:
        """The pending episode as the latency spike or the brief loss it is so far, ending at its last faulty round (None:
        none is pending). Changes nothing."""
        p = self.pending
        if p is None:
            return None
        end = max(self.last_failure_ts or p.start_time, p.start_time)
        if self._pending_loss_ts is not None:
            end = max(self._last_loss_ts, p.start_time)  # (slowness after the loss is no loss)
            verdict = self._judge(p, self.evidence) if self._judge else None
            kind, cause, text = ((p.kind or "", p.cause_code, p.description) if verdict is None
                                 else (verdict.kind, verdict.cause, verdict.description))
            start = min(max(round(self._pending_loss_ts, 2), p.start_time), end)
            around = self._load_between(start - BURST_BEFORE_SECONDS, end + BURST_AFTER_SECONDS) if self._load_between else None
            load = around.pct if around is not None else p.load_pct
            return BriefLoss(start_time=start, end_time=end, kind=kind, stage=incident_cause(kind, cause, text), load_pct=load,
                             burst=None if load is None else load >= BURST_PCT)
        peak = None if self._run_peak is None else round(self._run_peak, 2)
        return LatencySpike(start_time=p.start_time, end_time=end, kind=p.kind or "",
                            stage=incident_cause(p.kind, p.cause_code, p.description), expected=p.expected,
                            peak_ms=peak)

    async def settle_pending(self, outcome: TrackerOutcome) -> None:
        """Ends the pending episode at its last faulty round. One that lasted its wait but could not be stored then (the
        database was busy) is opened and closed as the incident it is; any other is brief (flush_pending)."""
        if self.pending is not None and self._due:
            await self._open(self.pending, outcome)
            outcome.resolved = await self.close(self.last_failure_ts)
        else:
            outcome.keep_brief(await self.flush_pending())

    async def flush_pending(self) -> Union[LatencySpike, BriefLoss, None]:
        """Ends the pending episode as a latency spike or a brief loss (stored, when there is a repository), at its last
        faulty round: at its end, and when measuring stops or the app shuts down (it never became an incident while it
        was watched). Returns it, or None when none was pending. When storing raises, it stays pending."""
        brief = self._pending_brief()
        if brief is None:
            return None
        if self.repository:
            create = (self.repository.create_brief_loss if isinstance(brief, BriefLoss)
                      else self.repository.create_latency_spike)
            brief.id = await create(brief)
        if isinstance(brief, BriefLoss) and not is_minor_kind(brief.kind):
            self._drops.append(brief.end_time)
        self.pending = self._pending_loss_ts = None
        self._due = False
        self._run_peak = None
        return brief

    async def _judge_again(self, incident: Incident) -> None:
        """Gives the incident the cause its whole episode supports, when that is clearly another one (stored first: when
        that raises, the next round tries again)."""
        verdict = self._judge(incident, self.evidence) if self._judge else None
        if verdict is None:
            return
        affected = list(verdict.affected) or incident.affected_targets
        if self.repository and incident.id:
            await self.repository.update_incident_classification(
                incident.id, verdict.kind, verdict.cause, verdict.title, verdict.description, verdict.severity, affected)
        incident.kind, incident.cause_code, incident.title = verdict.kind, verdict.cause, verdict.title
        incident.description, incident.severity = verdict.description, verdict.severity
        incident.affected_targets = affected

    async def _close(self, end_ts: float, note: str = "") -> None:
        """Ends the active incident at `end_ts` (stored, with the peak load and the cause judged again), adding `note` to
        its description."""
        incident = self.active_incident
        await self._judge_again(incident)  # before it is resolved: its loss span is read from the affected targets
        incident.end_time = end_ts
        incident.duration_seconds = round(max(1.0, end_ts - incident.start_time), 1)
        incident.resolved = True
        if note:
            incident.description = f"{incident.description} {note}"
        if self.repository and incident.id:
            await self.repository.resolve_incident(incident.id, incident.end_time)
            if note:
                await self.repository.update_incident_classification(
                    incident.id, incident.kind, incident.cause_code, incident.title, incident.description,
                    incident.severity)
            if incident.load_pct != self._stored_load_pct:
                # Peak load over the whole incident, not just at its start.
                await self.repository.set_incident_load(incident.id, incident.load_pct)
        if self._without_wait:  # (last: when a write above raises, the next round ends it again)
            self._drops.append(end_ts)
            self._without_wait = False

    async def close(self, ts: float) -> Optional[Incident]:
        """Ends the open incident at `ts`, if there is one, and returns it."""
        incident = self.active_incident
        if incident is None:
            return None
        await self._close(max(ts, incident.start_time))
        self.active_incident = None
        return incident

    async def end(self) -> TrackerOutcome:
        """Ends whatever is held or counted at its last faulty round, without waiting for a recovery: something else is
        followed from here on."""
        outcome = TrackerOutcome()
        await self.settle_pending(outcome)
        outcome.resolved = await self.close(self.last_failure_ts) or outcome.resolved
        self._reset_counters()
        return outcome

    def _reset_counters(self) -> None:
        self.failure_counter = self.loss_failure_counter = self.latency_failure_counter = self.recovery_counter = 0
        self._run_peak = None
        self.evidence.clear()

    async def stop_measuring(self, ts: float) -> Optional[Incident]:
        """Probing became unavailable (this host cannot send pings): the open incident ends at `ts`, the moment the
        last round was measured, with a note that measuring stopped. Not a recovery: nothing says the network is
        back, so the caller sends no "resolved". A pending episode is stored as the brief one it was so far
        (settle_pending). Returns the incident, or None when none was open."""
        await self.settle_pending(TrackerOutcome())
        incident = self.active_incident
        if incident is not None:
            await self._close(max(ts, incident.start_time), MEASURING_STOPPED)
            self.active_incident = None
        self._reset_counters()
        return incident
