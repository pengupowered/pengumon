"""The evidence of a whole episode: how many probes each hop was sent and lost from the first lossy round to the last, and
the cause judged again from it when the incident ends.

A verdict is made in the first seconds, when the windows still hold mostly answered probes: a gateway that restarts can lose
its first probes a moment after the servers beyond it, and the incident is then the line's for good. A little later the
picture is clear. What failed first is the cause; what fails later is a consequence, or somebody's attempt to repair it (a
modem switched off and on during an outage of the line). So `judge_episode` reads the opening of the episode
(OPENING_SECONDS), not its total, and moves an incident to another stage only when the counts say so; a tie keeps the verdict
of the start. It lives in memory: after a crash nothing is judged again, and the stored verdict stays."""

import dataclasses
from collections import deque
from typing import Any, Deque, Dict, List, Optional, Tuple

from pengumon.engine.classifier.metrics import CATEGORIES, CategoryMetrics, RoundMetrics, majority_loss
from pengumon.engine.classifier.rules import diagnose
from pengumon.engine.classifier.verdict import Verdict
from pengumon.engine.classifier_settings import ClassifierConfig
from pengumon.engine.prober_settings import DEFAULT_WINDOW_PROBES
from pengumon.incidents.model import Incident
from pengumon.incidents.taxonomy import LATENCY_ONLY_KINDS, incident_cause
from pengumon.lines import LineWording

# internal: the first stage that loses at least this share of what the worst stage beyond it loses is where the loss
# begins (a fault at a stage takes everything beyond it along, and the stages rarely lose exactly the same)
CARRIES = 0.6
# internal: the part of an episode that shows what failed first: its first seconds, but at least one judged
# window of rounds (when they are further apart, a stage needs that many to be seen going down)
OPENING_SECONDS = 60.0
# internal: a stage of the home that goes down at most this much later than what lies beyond it failed with it (three stored
# restarts of a modem: the line was gone 12, 14 and 20 s before its home-side address was); one that goes down later is a
# consequence, or somebody switching the modem off and on, which nobody does this fast
TOGETHER_SECONDS = 24.0
_PATH = ("local", "gateway", "isp", "public")
_HOME = ("local", "gateway")
_STAGE_OF_CAUSE = {"router": "local", "gateway": "gateway", "line": "isp", "isp": "public", "dns": "dns"}
_LOAD_NOTE = " During heavy load ("  # rules.apply_load's sentence, kept when the cause changes

Probes = Tuple[Tuple[Any, str, bool], ...]  # RoundMetrics.probes: (target, role, answered)
_Counts = Dict[str, List[Any]]  # target id -> [target, role, sent, lost]


class _Tally:
    """Probes sent and lost per target, up to the last lossy round."""

    def __init__(self) -> None:
        self.counts: _Counts = {}
        self._since: _Counts = {}  # the rounds since the last lossy one: part of the episode once another one follows

    def fold(self, probes: Probes) -> None:
        lossy = False
        for target, role, ok in probes:
            row = self._since.setdefault(target.target_id, [target, role, 0, 0])
            row[2] += 1
            if not ok:
                row[3] += 1
                lossy = True
        if lossy:
            for tid, (target, role, sent, lost) in self._since.items():
                row = self.counts.setdefault(tid, [target, role, 0, 0])
                row[2] += sent
                row[3] += lost
            self._since = {}


class EpisodeEvidence:
    """Probes sent and lost per hop, from the first lossy round to the last. Until an episode begins it remembers the last
    window of rounds: the start rule sees a loss a few rounds late, and those rounds belong to the episode."""

    def __init__(self) -> None:
        self._before: Deque[Tuple[float, Probes]] = deque()
        self._window = DEFAULT_WINDOW_PROBES
        self.clear()

    def add(self, probes: Probes, window: int, ts: float) -> None:
        self._window = window
        probes = tuple(p for p in probes if not p[0].ignores_ping)  # its silence says nothing
        if self.running:
            self._fold(ts, probes)
            return
        self._before.append((ts, probes))
        while len(self._before) > window:
            self._before.popleft()

    def begin(self) -> None:
        """An episode began with the round added last."""
        if self.running:
            return
        self.running = True
        rounds = list(self._before)
        self._before.clear()
        first = next((n for n, (_, probes) in enumerate(rounds) if not all(ok for _, _, ok in probes)), len(rounds))
        for ts, probes in rounds[first:]:
            self._fold(ts, probes)

    def clear(self) -> None:
        self._whole, self._opening = _Tally(), _Tally()
        self._start: Optional[float] = None
        self._rounds = 0
        self._recent: Dict[str, Deque[bool]] = {}  # the last window of each target in the opening
        # role -> when the highest loss of a target of it, over a window of the opening, rose, and to what (%)
        self._rises: Dict[str, List[Tuple[float, float]]] = {}
        self.running = False

    def _fold(self, ts: float, probes: Probes) -> None:
        self._whole.fold(probes)
        if self._start is None:
            self._start = ts
        self._rounds += 1
        if self._rounds > self._window and not 0 <= ts - self._start < OPENING_SECONDS:
            return
        self._opening.fold(probes)
        for target, role, ok in probes:
            recent = self._recent.setdefault(target.target_id, deque(maxlen=self._window))
            recent.append(ok)
            level = recent.count(False) / self._window * 100.0
            rises = self._rises.setdefault(role, [])
            if level > (rises[-1][1] if rises else 0.0):
                rises.append((ts, level))

    def down_at(self, role: str, down: float) -> Optional[float]:
        """When, in the opening, a target of `role` first lost `down` % of a judged window (None: it did not)."""
        return next((ts for ts, level in self._rises.get(role, ()) if level >= down), None)

    def worst(self, role: str) -> float:
        """The highest loss (%) of a target of `role` over a judged window of the opening."""
        rises = self._rises.get(role)
        return rises[-1][1] if rises else 0.0

    def opening(self, degraded: float) -> RoundMetrics:
        """`metrics` of the opening alone; the affected targets are the whole episode's."""
        return dataclasses.replace(self._metrics(self._opening.counts, degraded),
                                   failed_targets=self._metrics(self._whole.counts, degraded).failed_targets)

    def metrics(self, degraded: float) -> RoundMetrics:
        """The episode as one round's metrics: the loss of each role over all of it, no latency. A target is affected when it
        lost `degraded` % or more."""
        return self._metrics(self._whole.counts, degraded)

    @staticmethod
    def _metrics(counts: _Counts, degraded: float) -> RoundMetrics:
        roles: Dict[str, List[List[Any]]] = {role: [] for role in (*CATEGORIES, "public_v6", "isp_v6")}
        for row in counts.values():
            roles[row[1]].append(row)

        def category(role: str) -> CategoryMetrics:
            rows = roles[role]
            losses = tuple(round(lost / sent * 100.0, 1) for _, _, sent, lost in rows)
            sent = sum(r[2] for r in rows)
            loss = round(sum(r[3] for r in rows) / sent * 100.0, 1) if sent else 0.0
            if role.startswith("public"):
                loss = majority_loss(loss, losses)
            return CategoryMetrics(role, tuple(r[0] for r in rows), loss, None, None, 0, losses)

        failed = tuple(tid for tid, (_, _, sent, lost) in counts.items() if lost / sent * 100.0 >= degraded)
        return RoundMetrics(**{c: category(c) for c in CATEGORIES}, failed_targets=failed,
                            public_v6=category("public_v6") if roles["public_v6"] else None)


def _first_stage_down(evidence: EpisodeEvidence, down: float) -> Tuple[Optional[str], List[str]]:
    """The first stage of the home that went down together with the path beyond it, and the ones that went down too late to
    be the cause (or did not, while the path beyond did). Down means about as far down as the path beyond (CARRIES): a
    gateway that drops every third ping has a bad moment too now and then."""
    beyond = [t for s in _PATH if s not in _HOME and (t := evidence.down_at(s, down)) is not None]
    if not beyond:
        return None, []
    level = max(down, CARRIES * max(evidence.worst(s) for s in _PATH if s not in _HOME))
    at = {s: evidence.down_at(s, level) for s in _HOME}
    late = [s for s in _HOME if at[s] is None or at[s] - min(beyond) > TOGETHER_SECONDS]
    return next((s for s in _HOME if s not in late), None), late


def _failed_later(evidence: EpisodeEvidence, placed: str, down: float) -> bool:
    """Whether a stage of the home went down clearly after the path beyond it (probe rounds far apart: it can be down by the
    time the first verdict is made)."""
    at = evidence.down_at(placed, down) if placed in _HOME else None
    beyond = [t for s in _PATH if s not in _HOME and (t := evidence.down_at(s, down)) is not None]
    return at is not None and bool(beyond) and at - min(beyond) > TOGETHER_SECONDS


def _first_lossy_stage(loss: Dict[str, float], dns_loss: float, degraded: float) -> Optional[str]:
    """The first stage that loses, where what it loses carries through to the stages beyond it."""
    for n, stage in enumerate(_PATH):
        beyond = [loss[s] for s in _PATH[n + 1:] if s in loss]
        if loss.get(stage, 0.0) < degraded or loss[stage] < CARRIES * max([*beyond, dns_loss]):
            continue
        if not beyond or max(beyond) >= degraded:
            return stage
    return None


def judge_episode(incident: Incident, evidence: EpisodeEvidence, config: ClassifierConfig, line: LineWording) -> Optional[Verdict]:
    """The verdict the opening of the episode supports clearly better than the incident's, or None: keep it. Moves toward home
    when an earlier stage went down together with those beyond it, or (below the down level) lost about as much. Moves outward only when
    the stage it was placed at hardly lost anything, and never from a stage of the home that was down in the opening: a line
    that takes minutes to come back after a modem restarted is the restart's doing. The severity stays (the highest reached while it lasted). A latency incident
    keeps its cause, and no path incident becomes a DNS one."""
    placed = _STAGE_OF_CAUSE.get(incident_cause(incident.kind, incident.cause_code, incident.description))
    if placed is None or incident.kind in LATENCY_ONLY_KINDS or incident.kind == "dns_slow":
        return None
    degraded = config.degraded_loss_pct
    if incident.severity == "critical" and all(evidence.down_at(s, config.down_loss_pct) is None for s in (*_PATH, "dns")):
        return None  # the outage came after the opening: the light loss before it does not say whose it was
    m = evidence.opening(degraded)
    loss = {s: getattr(m, s).loss_pct for s in _PATH if getattr(m, s).measured}
    later = _failed_later(evidence, placed, config.down_loss_pct)
    stage, late = _first_stage_down(evidence, config.down_loss_pct)
    if stage is None:
        loss.update({s: 0.0 for s in late if s in loss and (s != placed or later)})
        stage = _first_lossy_stage(loss, m.dns.loss_pct if placed == "dns" else 0.0, degraded)
    if stage is None or stage == placed:
        return None
    order = (*_PATH, "dns")
    if order.index(stage) > order.index(placed) and not later and (
            loss.get(placed, 0.0) >= degraded
            or placed in _HOME and evidence.down_at(placed, config.down_loss_pct) is not None):
        return None
    inner = _PATH[:_PATH.index(stage)]
    m = dataclasses.replace(m, **{s: dataclasses.replace(getattr(m, s), loss_pct=0.0) for s in inner})
    # the wording of the severity it had: a critical incident takes the outage form, a warning the loss form
    level = degraded if incident.severity == "critical" else 101.0
    verdict = diagnose(m, config.model_copy(update={"down_loss_pct": level}), 0.0, 0.0, line)
    if verdict.severity != incident.severity or (verdict.kind, verdict.cause) == (incident.kind, incident.cause_code):
        return None
    if _STAGE_OF_CAUSE.get(incident_cause(verdict.kind, verdict.cause, verdict.description)) != stage and "isp" in loss:
        return None
    note = incident.description.find(_LOAD_NOTE)
    return verdict.with_(description=verdict.description.replace("of recent probes", "of the probes")
                         + " Judged again at the end, by what failed first." + (incident.description[note:] if note >= 0 else ""))
