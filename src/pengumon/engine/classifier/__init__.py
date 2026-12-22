"""Diagnostic classifier engine for network root-cause isolation.

OutageClassifier is the orchestrator: it owns the clock, the load reading and the callbacks. Each round it computes
metrics.round_metrics and hands them to ClassifierCore.step, which runs rules.diagnose -> rules.apply_speedtest ->
rules.apply_load -> rules.apply_hop_deprioritization -> tracker.IncidentTracker.observe; the side effects (path
trace, log lines, callbacks) stay in OutageClassifier. The outage-rules preview (engine.replay) drives a ClassifierCore of its own with
the timestamps of stored samples. The pieces:

* verdict.py   Verdict, the frozen result of a round; its `kind` drives control flow, the texts are for people
* metrics.py   CategoryMetrics / RoundMetrics, computed once per round
* rules.py     the diagnosis as pure functions of the round metrics
* tracker.py   the incident state machine: onset, escalation, recovery. ClassifierCore runs two of them: `tracker` for the
               real faults and `minor` for part of the internet failing while the rest answers (rules.minor_fault)

time.time() is called here and only here, and OutageClassifier must stay in this module: the characterization
golden patches `time` and `_trigger_path_trace` on pengumon.engine.classifier.
"""

import asyncio
import time
import logging
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple
from pengumon.incidents.model import SystemDiagnosis, Incident
from pengumon.models.probes import ProbeSample, TargetStats
from pengumon.incidents.taxonomy import ISP_LINE_KINDS
from pengumon.engine.classifier_settings import ClassifierConfig
from pengumon.engine.classifier.repository_views import ClassifierRepository
from pengumon.engine.load import LineLoad, LoadReading
from pengumon.engine.classifier.evidence import EpisodeEvidence, Probes, judge_episode
from pengumon.engine.classifier.metrics import CategoryMetrics, RoundMetrics, round_metrics
from pengumon.engine.classifier.rules import (apply_hop_deprioritization, apply_load, apply_speedtest, diagnose,
                                              half_with_the_hop, minor_fault)
from pengumon.engine.classifier.tracker import IncidentTracker, TrackerOutcome
from pengumon.engine.classifier.verdict import NOMINAL, Verdict
from pengumon.lines import GENERIC, LineWording, wording
from pengumon.observability.telemetry import tracer

logger = logging.getLogger("pengumon.classifier")

PATH_TRACE_MAX_HOPS = 15  # the traceroute when an incident starts

__all__ = [
    "OutageClassifier", "ClassifierCore", "StepResult", "Verdict", "NOMINAL", "CategoryMetrics", "RoundMetrics",
    "IncidentTracker", "TrackerOutcome",
]


@dataclass
class StepResult:
    """What one ClassifierCore.step concluded. `is_loss_or_outage` is judged on the base diagnosis (before the load
    adjustment); `reading` is the load reading the step was given; `outcome` says which incident started, escalated
    or resolved this round, `minor` the same of the minor ones (taxonomy.MINOR_KINDS)."""

    verdict: Verdict
    is_loss_or_outage: bool
    reading: Optional[LoadReading]
    outcome: TrackerOutcome
    minor: TrackerOutcome = field(default_factory=TrackerOutcome)


DNS_KINDS = frozenset({"dns_outage", "dns_loss", "dns_slow"})  # the verdicts of engine.classifier.rules._dns_fault


class ClassifierCore:
    """The verdict logic of one round, without a clock, callbacks or background tasks: diagnose, the load and
    hop-deprioritization adjustments, and the incident tracker. Owns the tracker and the time of the last upstream
    issue (the DNS cooldown). `config` is read at every step, so a change to it applies from the next round.

    A minor fault (rules.minor_fault: one silent server, IPv6 only) has a tracker of its own, `minor`, so it can never
    stand in the way of a real one: the real fault is counted, timed and opened as if the minor one were not there, and a
    minor incident still open ends when a real one opens. While a real fault is seen, open or waiting, and until the
    judged window holds none of its probes, no minor episode begins: a line that comes back leaves uneven windows behind,
    which would look like one lossy server.

    The live OutageClassifier and the outage-rules replay both run their rounds through `step`, so the replay's
    verdicts are the live code's."""

    def __init__(self, config: ClassifierConfig, repository: Optional[ClassifierRepository] = None,
                 line: LineWording = GENERIC,
                 load_between: Optional[Callable[[float, float], Optional[LoadReading]]] = None):
        self.config = config
        self.line = line  # how access-line faults are described (pengumon.lines)
        self.tracker = IncidentTracker(config, repository, lambda i, e: judge_episode(i, e, self.config, self.line),
                                       load_between)
        self.minor = IncidentTracker(config, repository, self._judge_minor, load_between)
        self._answering: Dict[str, int] = {}  # provider hops that normally answer -> rounds silent while all servers answered
        self._rounds_since_fault: Optional[int] = None  # rounds since the last one with a real fault (None: none yet)
        self.last_upstream_issue_ts: float = 0.0

    @property
    def trackers(self) -> Tuple[IncidentTracker, IncidentTracker]:
        return self.tracker, self.minor

    @property
    def idle(self) -> bool:
        """A healthy round changes nothing in either tracker."""
        return self.tracker.idle and self.minor.idle

    def skip_round(self) -> None:
        """A round the caller knows to be healthy, passed over while `idle` (the replay's calm rounds)."""
        if self._rounds_since_fault is not None:
            self._rounds_since_fault += 1

    async def step(self, m: RoundMetrics, ts: float, reading: Optional[LoadReading],
                   testing: bool = False) -> StepResult:
        """Judges one round's metrics at time `ts`, with the line load `reading` of this round (None: unknown).
        `testing`: a speed test is running (or its probes are still in the judged window): a fault that is not a hard
        outage is "busy_speedtest", and the tracker holds still for that round (see below)."""
        config = self.config
        self._note_hops(m)
        m = half_with_the_hop(m, config, self._answering)
        previous_issue_ts = self.last_upstream_issue_ts
        if m.upstream_issue(config):
            self.last_upstream_issue_ts = ts

        # Classify root cause based on sustained rolling metrics
        verdict = diagnose(m, config, ts, self.last_upstream_issue_ts, self.line)

        # Determine if degradation is packet loss / hard outage vs pure latency / jitter
        is_loss_or_outage = m.is_loss_or_outage(verdict.status, config)

        if testing and verdict.is_fault:
            verdict = apply_speedtest(verdict)
            if verdict.kind == "busy_speedtest":
                # A round under the test's own load says nothing about the line either way, so the tracker does not
                # see it: it neither builds toward an incident nor counts as a recovery (an incident already open
                # stays open across the test instead of being resolved by it and opened again after). Nor does the
                # test's own load start the DNS cooldown, which would hide a real DNS fault that follows it.
                self.last_upstream_issue_ts = previous_issue_ts
                return StepResult(verdict, is_loss_or_outage, reading, TrackerOutcome())
        if verdict.is_fault and reading is not None:
            verdict = apply_load(verdict, m, reading, config, is_loss_or_outage)
        if verdict.is_fault and verdict.kind in ISP_LINE_KINDS:
            verdict = apply_hop_deprioritization(verdict, m, config)
        if not m.dns_probed and verdict.kind in DNS_KINDS:
            # A DNS verdict read from the last lookups' window in a round where none ran: the rule counts lookups, not
            # rounds, so the tracker holds still (it neither builds toward an incident nor counts a recovery).
            return StepResult(verdict, is_loss_or_outage, reading, TrackerOutcome())
        minor = minor_fault(m, config)
        if minor is not None and testing:
            minor = apply_speedtest(minor)
        peak = m.peak_latency(verdict.kind) if verdict.is_fault else None  # what a latency spike records
        outcome = await self.tracker.observe(verdict, is_loss_or_outage=is_loss_or_outage, reading=reading, ts=ts,
                                             peak_ms=peak, probes=m.probes)
        minor_outcome = TrackerOutcome()
        try:
            minor_outcome = await self._observe_minor(minor, verdict.is_fault, reading, ts, m.probes)
        except Exception as e:  # it could not be stored: the next round tries again, and the real one goes its way
            logger.error(f"Minor incident not recorded: {e}", exc_info=True)
        if minor is not None and verdict.status == "healthy":
            verdict = minor
        return StepResult(verdict, is_loss_or_outage, reading, outcome, minor_outcome)

    def _note_hops(self, m: RoundMetrics) -> None:
        """Keeps which provider hops normally answer: one that answers most of its judged probes does, one that stayed silent
        for a whole window while every public server answered ignores ping."""
        fine = m.public.measured and all(loss < self.config.degraded_loss_pct for loss in m.public.losses)
        for target, loss in zip(m.isp.targets, m.isp.losses):
            tid = target.target_id
            if loss < 50.0:
                self._answering[tid] = 0
            elif fine and tid in self._answering:
                self._answering[tid] += 1
                if self._answering[tid] > self.config.window_probes:
                    del self._answering[tid]

    def _judge_minor(self, incident: Incident, evidence: EpisodeEvidence) -> Optional[Verdict]:
        """What a minor incident was about over all of it, when that is the other kind (the IPv6 servers rarely fall silent in
        the same second: the first one alone looks like one silent server)."""
        verdict = minor_fault(evidence.metrics(self.config.degraded_loss_pct), self.config)
        return verdict if verdict is not None and verdict.kind != incident.kind else None

    async def _observe_minor(self, minor: Optional[Verdict], real_fault: bool, reading: Optional[LoadReading],
                             ts: float, probes: Probes) -> TrackerOutcome:
        """The minor tracker's part of a round (`minor`: rules.minor_fault's verdict; `real_fault`: the round has a real
        one)."""
        if real_fault:
            self._rounds_since_fault = 0
        elif self._rounds_since_fault is not None:
            self._rounds_since_fault += 1
        if self.tracker.active_incident is not None:
            return TrackerOutcome() if self.minor.idle else await self.minor.end()
        if real_fault or self.tracker.pending is not None or (minor is not None and not minor.is_fault):
            return TrackerOutcome()  # says nothing about the minor one (or a speed test's own load)
        settling = self._rounds_since_fault is not None and self._rounds_since_fault < self.config.window_probes
        if self.minor.idle and settling:
            return TrackerOutcome()
        return await self.minor.observe(minor or NOMINAL, is_loss_or_outage=minor is not None, reading=reading, ts=ts,
                                        probes=probes)


class OutageClassifier:
    """Evaluates multi-target probe samples to isolate failure root causes."""

    def __init__(
        self,
        config: ClassifierConfig,
        repository: Optional[ClassifierRepository] = None,
        known_targets: Optional[List] = None,
        load: Optional[LineLoad] = None,
        on_incident_started: Optional[Callable[[Incident], None]] = None,
        on_incident_resolved: Optional[Callable[[Incident], None]] = None,
        line_technology: Optional[str] = None,
        on_incident_escalated: Optional[Callable[[Incident], None]] = None,
        on_measuring_stopped: Optional[Callable[[Incident], None]] = None,
    ):
        # Plain synchronous callbacks that must return quickly (the notifier only schedules a task).
        self.on_incident_started = on_incident_started
        self.on_incident_resolved = on_incident_resolved
        self.on_measuring_stopped = on_measuring_stopped  # the open incident was closed because nothing can be probed
        self.on_incident_escalated = on_incident_escalated  # an active incident's severity rose to critical
        self.repository = repository
        self.known_targets = known_targets if known_targets is not None else []  # shared: a path edit updates it
        self.load = load
        self.core = ClassifierCore(config, repository, wording(line_technology),
                                   getattr(load, "peak_between", None))
        self.last_diagnosis: SystemDiagnosis = SystemDiagnosis()
        self.last_verdict: Verdict = NOMINAL
        # Whether a speed test is masking the verdicts now; set by the speedtest component (runner.is_masking)
        self.speedtest_active: Optional[Callable[[], bool]] = None
        self._last_measured_ts: float = 0.0  # when evaluate last ran: the time probing stopped, if it does
        # Strong references to background tasks: the event loop holds tasks only weakly.
        self._background: set = set()

    # The core's state, under the names callers and tests have always used.
    @property
    def config(self) -> ClassifierConfig:
        return self.core.config

    @property
    def line(self) -> LineWording:
        return self.core.line

    @line.setter
    def line(self, line: LineWording) -> None:
        self.core.line = line

    @property
    def tracker(self) -> IncidentTracker:
        return self.core.tracker

    @property
    def last_upstream_issue_ts(self) -> float:
        return self.core.last_upstream_issue_ts

    # State that lives in the tracker, under the names callers and tests have always used.
    @property
    def active_incident(self) -> Optional[Incident]:
        """The open incident: the real one, else a minor one."""
        return self.tracker.active_incident or self.core.minor.active_incident

    @property
    def failure_counter(self) -> int:
        return self.tracker.failure_counter

    @property
    def loss_failure_counter(self) -> int:
        return self.tracker.loss_failure_counter

    @property
    def latency_failure_counter(self) -> int:
        return self.tracker.latency_failure_counter

    @property
    def recovery_counter(self) -> int:
        return self.tracker.recovery_counter

    @property
    def last_failure_ts(self) -> float:
        return self.tracker.last_failure_ts

    async def not_probing(self, reason: str, fix: Optional[str]) -> SystemDiagnosis:
        """The diagnosis while this host cannot send pings (Prober.probing_problem): nothing was measured, so no
        verdict about the network and no new incident. An incident that is open ends at the last round measured, with a
        note that measuring stopped; only on_measuring_stopped hears of it (it is not a recovery, so no "resolved" goes out). A
        latency episode still waiting to become an incident ends as a latency spike at its last faulty round. Says
        why, and the one step that fixes it."""
        for tracker in self.core.trackers:
            if tracker.active_incident is None and tracker.pending is None:
                continue
            ended = await tracker.stop_measuring(self._last_measured_ts or time.time())
            if ended is not None:
                logger.warning(f"Network incident #{ended.id} ended: measuring stopped ({reason}); not a recovery")
                if self.on_measuring_stopped:
                    self.on_measuring_stopped(ended)
        text = ("Pengumon is running but cannot send pings from this computer, so it is measuring nothing and reports no "
                f"outage. Why: {reason}.")
        if fix:
            text += f" To fix it, run this once: {fix}"
        self.last_diagnosis = SystemDiagnosis(
            status="unknown", cause_code="nominal", title="Not probing: pings are not allowed", description=text,
            active_incident=self.active_incident, timestamp=time.time())
        return self.last_diagnosis

    async def evaluate(
        self,
        samples: List[ProbeSample],
        stats: Dict[str, TargetStats]
    ) -> SystemDiagnosis:
        """Evaluates the latest probe samples against the diagnostic matrix."""
        ts = self._last_measured_ts = time.time()

        # Each target's window (its last classifier.window_probes probes), summed up once for the round
        m = round_metrics(stats, samples, self.config.window_probes)
        reading = self.load.current(ts) if self.load else None
        result = await self.core.step(m, ts, reading, testing=bool(self.speedtest_active and self.speedtest_active()))
        verdict = result.verdict
        self.last_verdict = verdict
        for outcome in (result.minor, result.outcome):  # a minor one that ended before the real one that began
            self._announce(outcome)

        diagnosis = SystemDiagnosis(
            status=verdict.status,
            cause_code=verdict.cause,
            title=verdict.title,
            description=verdict.description,
            active_incident=self.active_incident,
            timestamp=ts,
            load_pct=reading.pct if reading else None,
        )
        self.last_diagnosis = diagnosis
        return diagnosis

    def _announce(self, outcome: TrackerOutcome) -> None:
        """The path trace, the log lines and the callbacks of what one tracker did this round."""
        if outcome.started is not None:
            if self.repository:
                task = asyncio.create_task(self._trigger_path_trace(outcome.started.id))
                self._background.add(task)
                task.add_done_callback(self._background.discard)
            logger.warning(f"🚨 Network Incident Started: {outcome.started.title} (ID: {outcome.started.id})")
            self._notify(self.on_incident_started, outcome.started)
        if outcome.escalated is not None:
            logger.warning(f"🚨 Network Incident Escalated to critical: {outcome.escalated.title} "
                           f"(ID: {outcome.escalated.id})")
            self._notify(self.on_incident_escalated, outcome.escalated)
        if outcome.resolved is not None:
            logger.info(
                f"✅ Network Incident Resolved: {outcome.resolved.title} (Duration: {outcome.resolved.duration_seconds}s)")
            self._notify(self.on_incident_resolved, outcome.resolved)
        # outcome.spike (a brief latency-only episode, stored as a latency spike) is announced to no one

    @staticmethod
    def _notify(callback: Optional[Callable[[Incident], None]], incident: Incident) -> None:
        if callback is None:
            return
        try:
            callback(incident)
        except Exception as e:
            logger.error(f"Incident callback failed: {e}", exc_info=True)

    async def shutdown(self) -> None:
        """The app stops: an episode still waiting is stored as what it was so far, and an incident still open is
        resolved now, since nothing watches it once the app has stopped (no "resolved" goes out)."""
        for tracker in self.core.trackers:
            try:
                await tracker.settle_pending(TrackerOutcome())
            except Exception as e:
                logger.error(f"Error storing the pending episode on shutdown: {e}")
            try:
                await tracker.close(time.time())
            except Exception as e:
                logger.error(f"Error resolving active incident on shutdown: {e}")

    async def cancel_background(self) -> None:
        """Cancels the background tasks (path traces) and waits for them; call before the repository closes."""
        tasks = list(self._background)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _trigger_path_trace(self, incident_id: int):
        """Asynchronously runs MTR path trace when an incident starts."""
        with tracer.start_as_current_span("incident.path_trace", attributes={"incident.id": incident_id}) as span:
            await self._path_trace(incident_id, span)

    async def _path_trace(self, incident_id: int, span) -> None:
        try:
            from pengumon.engine.mtr import MtrEngine
            from pengumon.models.probes import PathTraceHop
            engine = MtrEngine(target_host=self.config.path_trace_target, max_hops=PATH_TRACE_MAX_HOPS, timeout=1.5,
                               known_targets=self.known_targets)
            hops = await engine.run_trace()
            span.set_attribute("trace.hops", len(hops or []))
            if hops and self.repository:
                pt_hops = [
                    PathTraceHop(
                        hop=h.hop_number,
                        ip=h.ip or "*",
                        hostname=h.hostname or h.label,
                        latency_ms=h.rtt_ms,
                        loss_pct=100.0 if not h.ip else 0.0
                    )
                    for h in hops
                ]
                await self.repository.update_incident_path_trace(incident_id, pt_hops)
                for tracker in self.core.trackers:
                    if tracker.active_incident and tracker.active_incident.id == incident_id:
                        tracker.active_incident.path_trace = pt_hops
                logger.info(f"📍 Captured automated path trace for incident #{incident_id} ({len(pt_hops)} hops)")
        except Exception as ex:
            span.record_exception(ex)
            logger.warning(f"Error capturing path trace for incident {incident_id}: {ex}")
