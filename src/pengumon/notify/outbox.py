"""Alerts no channel has taken yet: one waiting list per channel, tried again until the channel answers.

The Notifier (notifier.py) decides what is announced and when; from then on the alert is here. Each channel is sent it at
once. When that fails for a reason that can pass (no connection, a 429, a 5xx), it waits in this channel's list and is
tried again: after 30 s, then less often (BACKOFF), and at once when the public servers answer again after an outage. A
refusal (another 4xx) is final. A request that went out whole and got no answer (webhook.Unsure) may have been taken: it is
sent at most UNSURE_TRIES times. A channel that works meanwhile, such as one in the home, waits for nobody.

The rules for what waits begin with an alert's first failure; until then every alert goes out as it came. Then a list holds
what is still worth saying, not everything that happened:

* One alert per subject (`Alert.subject`): the end of an outage takes the place of its start, an app that is back takes
  the place of "not responding", a newer route change or slow speed test replaces the older one. New devices go out in one
  message, each with an age of its own.
* A channel is told "resolved" only when it took the start. One that did not gets the alert's `missed` form instead: one
  message with what happened, from when to when.
* The start of an outage waits while the outage looks over, so that it does not arrive just before that message; a line that
  comes and goes inside one incident holds it for HOLD_SECONDS at most.
* At most MAX_WAITING alerts and MAX_AGE_SECONDS. What had to be left out is counted in the next message that arrives.

Quiet hours are asked again before every attempt, and so are the severity filter and the channels: a waiting alert goes to
the channel as it is configured now, with the secrets that belong to it now. Waits and ages run on the monotonic clock; the
time of day is only for quiet hours and texts. The lists are in memory and end with the process (docs/webhooks.md says so)."""

import dataclasses
import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Coroutine, Dict, List, Mapping, Optional, Protocol, Sequence, Set

from pengumon.notify import messages
from pengumon.notify.delivery import count_alert, deliver
from pengumon.notify.policy import AlertPolicy
from pengumon.notify.webhook import Alert, Unsure

logger = logging.getLogger("pengumon.notify")

BACKOFF = (30.0, 60.0, 120.0, 300.0, 900.0)  # seconds until a channel that failed is tried again; the last one repeats
TICK_SECONDS = 15.0         # how often the lists are looked at while something waits
MAX_WAITING = 10            # alerts per channel that were tried and failed; the new devices among them count as one
MAX_AGE_SECONDS = 24 * 3600.0
MAX_DEVICES = 50            # waiting new-device alerts per channel
UNSURE_TRIES = 3            # times an alert is sent that got no answer
LATE_SECONDS = 60.0         # an alert this old says that it is late
SETTLE_SECONDS = 120.0      # the least time the line must have answered before an outage's start is sent late
HOLD_SECONDS = 600.0        # the longest the start is held for that, counted from the first answer
PASS_AFTER = 3              # an alert the server failed on this often no longer holds up the ones after it


@dataclass(frozen=True)
class Channel:
    """`label`: the channel in the telemetry ("ntfy", or the webhook's id); `send`: None for sent, else the reason."""
    label: str
    send: Callable[[Alert], Awaitable[Optional[str]]]


class Desk(Protocol):
    """What the outbox asks of the Notifier. `channel` is a key of `senders()`."""

    policy: AlertPolicy

    def senders(self) -> Mapping[str, Channel]: ...            # the channels as they are configured now
    def spawn(self, work: Coroutine) -> None: ...              # runs it in the background
    def over(self, alert: Alert) -> bool: ...                  # a start whose end is on its way
    def devices(self, alerts: Sequence[Alert]) -> Alert: ...   # new-device alerts as one, as it should read now
    def taken(self, channel: str, alert: Alert) -> None: ...   # the channel took it
    def untaken(self, channel: str, alert: Alert) -> None: ...  # the channel failed to take it at the first attempt
    def given_up(self, channel: str, alert: Alert, unanswered: bool = False) -> None: ...  # it is not sent there again


def refused_for_good(reason: str) -> bool:
    """Whether trying again is pointless: the server refused the alert (a 4xx that is not about timing), or it cannot
    be sent at all (a redirect that is not followed, a header with characters it cannot carry)."""
    if reason.startswith("the server answered "):
        code = int(reason.removeprefix("the server answered ")[:3])
        return 400 <= code < 500 and code not in (408, 425, 429)
    return reason.startswith(("refused", "a header"))


def _goes_on(alert: Alert) -> bool:
    """It is news until its end replaces it: never too old."""
    return alert.event in ("incident_started", "service_down") and not alert.end_unknown


@dataclass(eq=False)
class _Item:
    alert: Alert
    created: float             # time of day, for the text
    since: float               # monotonic, as `not_before` and `held_since`
    tries: int = 0
    unsure: int = 0            # attempts that got no answer
    not_before: float = 0.0
    held_since: Optional[float] = None  # since when the line's return holds this start
    sending: bool = False
    gone: bool = False         # not worth saying anymore, noticed while it was being sent


@dataclass
class _Box:
    """One channel's list, oldest first."""
    key: str
    label: str
    items: List[_Item] = field(default_factory=list)
    told: Set[str] = field(default_factory=set)       # subjects whose start this channel took
    muted: Set[str] = field(default_factory=set)      # subjects whose start the repeat window kept from this channel
    filtered: Dict[str, _Item] = field(default_factory=dict)  # starts the severity filter took out while they waited
    failures: int = 0        # failed rounds in a row
    next_try: float = 0.0    # monotonic: when what failed is tried again
    left_out: int = 0        # alerts dropped for want of room or for their age, not yet said
    busy: bool = False       # a worker is sending


class Outbox:
    def __init__(self, desk: Desk, wall: Callable[[], float], clock: Callable[[], float],
                 schedule: Callable[[float, Callable[[], None]], Any]):
        self._desk = desk
        self._wall = wall
        self._clock = clock
        self._schedule = schedule
        self._boxes: Dict[str, _Box] = {}
        self._timer: Any = None
        self._closed = False
        self._answers: Callable[[], Optional[bool]] = lambda: None
        self._settle: Callable[[], float] = lambda: SETTLE_SECONDS
        self._line: Optional[bool] = None            # the public servers answer, as last seen while something waited
        self._answering_since: Optional[float] = None

    def watch(self, answers: Callable[[], Optional[bool]], settle: Callable[[], float]) -> None:
        """`answers()`: whether the public servers answer now (None: unknown). `settle()`: how long they must have
        answered before an outage that is still open is taken to go on (its end is confirmed later than the line is back)."""
        self._answers, self._settle = answers, settle

    def waiting(self) -> int:
        return sum(len(box.items) for box in self._boxes.values())

    # --- what comes in -----------------------------------------------------------------------------------------

    def add(self, alert: Alert) -> None:
        """Hands the alert to every channel, each on its own, so one slow channel delays no other."""
        for key, channel in self._desk.senders().items():
            if alert.only is not None and key not in alert.only:
                continue
            box = self._boxes.setdefault(key, _Box(key, channel.label))
            if alert.event == "incident_started" and key in alert.muted:
                box.muted.add(alert.subject)
                count_alert(alert.event, "suppressed", box.label)
                continue
            if alert.event == "incident_resolved" and alert.subject in box.muted:
                box.muted.discard(alert.subject)
                continue
            if alert.subject is not None:
                box.muted.discard(alert.subject)
            box.items.append(_Item(alert, self._wall(), self._clock()))
            self._work_on(box)

    def muted_in(self, subject: str) -> Set[str]:
        """The channels the repeat window kept the start of `subject` from."""
        return {key for key, box in self._boxes.items() if subject in box.muted}

    def louder(self, subject: str, severity: str) -> None:
        """The incident became more severe while its start waits: the start says so, and quiet hours or the severity
        filter may let it through now."""
        for box in self._boxes.values():
            for item in [*box.items, *box.filtered.values()]:
                if item.alert.subject == subject and item.alert.event == "incident_started":
                    item.alert = dataclasses.replace(item.alert, severity=severity, rank=severity, priority=(
                        "high" if severity == "critical" else item.alert.priority))
            self._let_through(box)

    def end_unknown(self, subject: str, note: str) -> None:
        """Nobody will say when this incident ended (measuring stopped): a start that waits says so."""
        for box in self._boxes.values():
            box.told.discard(subject)
            box.muted.discard(subject)
            box.filtered.pop(subject, None)
            for item in box.items:
                if item.alert.subject == subject and item.alert.event == "incident_started":
                    item.alert = dataclasses.replace(item.alert, message=f"{item.alert.message}\n{note}", end_unknown=True)

    def forget(self, subject: str) -> None:
        """Nothing about `subject` is worth saying anymore."""
        for box in self._boxes.values():
            for item in [i for i in box.items if i.alert.subject == subject]:
                item.gone = True
                if not item.sending:
                    box.items.remove(item)

    def reconfigured(self) -> None:
        """The channels or the rules changed: a removed channel's list goes, what the rules now refuse is dropped, and
        what waits is tried now."""
        senders, now = self._desk.senders(), self._clock()
        for key in [k for k in self._boxes if k not in senders]:
            for item in self._boxes.pop(key).items:
                self._desk.given_up(key, item.alert)
        for box in self._boxes.values():
            box.next_try = now
            self._drop_unwanted(box)
            self._let_through(box)
            self._work_on(box)

    def _unwanted(self, box: _Box, alert: Alert) -> bool:
        """Whether the rules refuse it now: new devices switched off, or a start under the least severity, and the end of
        an incident this channel was never told of for that reason."""
        policy = self._desk.policy
        if alert.event == "device_new":
            return not policy.new_devices.enabled
        if alert.subject in box.told:
            return False
        judged = alert if alert.event == "incident_started" else alert.missed
        return judged is not None and judged.rank is not None and not policy.passes_severity(judged.rank)

    def _drop_unwanted(self, box: _Box) -> None:
        for item in [i for i in box.items if not i.sending and self._unwanted(box, i.alert)]:
            if item.alert.event == "incident_resolved" and any(
                    i.sending and i.alert.subject == item.alert.subject for i in box.items):
                continue  # (its start is on its way: whether the channel was told is not known yet)
            self._remove(box, item)
            count_alert(item.alert.event, "dropped", box.label)
            if item.alert.event == "incident_started" and item.alert.subject is not None:
                box.filtered[item.alert.subject] = item
            self._desk.given_up(box.key, item.alert)

    def _let_through(self, box: _Box) -> None:
        """Starts the severity filter had taken out and lets through now wait again."""
        for subject, item in list(box.filtered.items()):
            if not self._unwanted(box, item.alert):
                del box.filtered[subject]
                item.not_before = 0.0
                box.items.append(item)
                box.next_try = min(box.next_try, self._clock())
                self._work_on(box)

    def close(self) -> None:
        self._closed = True
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        left = self.waiting()
        if left:
            logger.warning(f"{left} alert(s) that no channel took yet are lost: Pengumon is stopping")

    # --- the clock ---------------------------------------------------------------------------------------------

    def _arm(self) -> None:
        if self._timer is None and not self._closed and any(box.items for box in self._boxes.values()):
            self._timer = self._schedule(TICK_SECONDS, self._tick)

    def _tick(self) -> None:
        self._timer = None
        now = self._clock()
        if self._look(now):
            self._line_is_back(now)
        for box in list(self._boxes.values()):
            for item in [i for i in box.items if not i.sending and not _goes_on(i.alert)
                         and now - i.since > MAX_AGE_SECONDS]:
                self._leave_out(box, item)
            self._work_on(box)
        if self.waiting():
            self._arm()
        else:
            self._line = self._answering_since = None

    def _look(self, now: float) -> bool:
        """Reads whether the public servers answer; True when they do again after they did not."""
        before, self._line = self._line, self._answers()
        if not self._line:
            self._answering_since = None
        elif self._answering_since is None:
            self._answering_since = now
        return before is False and self._line is True

    def _line_is_back(self, now: float) -> None:
        for box in self._boxes.values():
            box.failures, box.next_try = 0, now

    # --- the limits --------------------------------------------------------------------------------------------

    def _tidy(self, box: _Box) -> None:
        """What failed gives way to newer news on its subject, and to the limits."""
        for item in [i for i in box.items if i.tries and not i.sending and i.alert.subject and not i.alert.sightings]:
            later = box.items[box.items.index(item) + 1:]
            if any(i.alert.subject == item.alert.subject for i in later):
                self._remove(box, item)
        failed = [i for i in box.items if i.tries and not i.sending]
        devices = [i for i in failed if i.alert.sightings]
        for item in devices[:max(0, len(devices) - MAX_DEVICES)]:
            self._leave_out(box, item)
        failed = [i for i in failed if not i.alert.sightings]
        room = MAX_WAITING - bool(devices)
        while len(failed) > room:
            # (the oldest that is over; one that still goes on only when there is no other)
            victim = next((i for i in failed if not _goes_on(i.alert)), failed[0])
            failed.remove(victim)
            self._leave_out(box, victim)

    def _leave_out(self, box: _Box, item: _Item) -> None:
        self._remove(box, item)
        box.left_out += 1
        count_alert(item.alert.event, "expired", box.label)
        self._desk.given_up(box.key, item.alert)

    @staticmethod
    def _remove(box: _Box, item: _Item) -> None:
        if item in box.items:
            box.items.remove(item)
        if item.alert.event == "incident_resolved" and item.alert.subject is not None:
            box.told.discard(item.alert.subject)
            box.filtered.pop(item.alert.subject, None)

    # --- sending -----------------------------------------------------------------------------------------------

    def _work_on(self, box: _Box) -> None:
        if not box.busy and self._next(box, set()) is not None:
            box.busy = True
            self._desk.spawn(self._work(box))
        self._arm()

    def _next(self, box: _Box, done: Set[int]) -> Optional[_Item]:
        """The oldest alert that may go out now and was not tried in this run (`done`). A new one gets its first attempt
        at once, also from a channel that just failed."""
        self._drop_unwanted(box)
        self._tidy(box)
        now = self._clock()
        for item in box.items:
            if item.sending or id(item) in done or item.tries and max(box.next_try, item.not_before) > now:
                continue
            if not self._held(item, now):
                return item
        return None

    def _held(self, item: _Item, now: float) -> bool:
        alert, wall = item.alert, self._wall()
        if alert.rank is not None and self._desk.policy.quiet_time(wall, alert.rank).at > wall:
            return True
        if not item.tries or not _goes_on(alert):
            return False
        if self._desk.over(alert):
            item.held_since = None  # (drops that ended on their own do not add up: the end is on its way)
            return True
        # An outage's end is noticed some rounds after the line is back. In that time its start would be stale news, one
        # step ahead of the message that says it all. But the line may come and go for hours inside one incident.
        if alert.event != "incident_started" or not self._answers():
            return False
        settle = self._settle()
        if self._answering_since is not None and now - self._answering_since >= settle:
            return False
        if item.held_since is None:
            item.held_since = now
        return now - item.held_since < max(HOLD_SECONDS, settle)

    async def _work(self, box: _Box) -> None:
        """Sends this channel what may go, oldest first."""
        done: Set[int] = set()
        try:
            while self._boxes.get(box.key) is box:
                channel = self._desk.senders().get(box.key)
                item = self._next(box, done)
                if channel is None or item is None:
                    return
                items = [item]
                if item.alert.sightings:  # every new device that may go now is in the one message
                    items = [i for i in box.items if i.alert.sightings and not i.sending and id(i) not in done]
                done.update(map(id, items))
                await self._send(channel, box, items)
        finally:
            box.busy = False
            self._arm()

    async def _send(self, channel: Channel, box: _Box, items: List[_Item]) -> None:
        """One attempt at one alert (or at the new devices, one message)."""
        alert, left_out = self._as_of(box, items), box.left_out
        first = all(i.tries == 0 for i in items)
        for item in items:
            item.sending = True
        try:
            reason = await deliver(channel.label, alert, channel.send(alert), count_failure=first)
        finally:
            for item in items:
                item.sending = False
        now = self._clock()
        if reason is None:
            box.failures, box.next_try = 0, now
            box.left_out -= left_out
            if alert.event == "incident_started" and alert.subject is not None and not alert.end_unknown:
                box.told.add(alert.subject)
            for item in items:
                self._remove(box, item)
            self._desk.taken(box.key, alert)
            return
        if first:
            self._desk.untaken(box.key, alert)
        for item in items:
            item.tries += 1
            item.unsure += isinstance(reason, Unsure)
            if refused_for_good(reason) or item.gone:
                self._remove(box, item)
                self._desk.given_up(box.key, item.alert)
            elif item.unsure >= UNSURE_TRIES:
                logger.warning(f"An alert ({item.alert.event}) got no answer from {box.label} {UNSURE_TRIES} times: not sent again")
                self._remove(box, item)
                count_alert(item.alert.event, "expired", box.label)
                self._desk.given_up(box.key, item.alert, unanswered=True)
        if refused_for_good(reason):
            return
        tries = max(i.tries for i in items)
        if isinstance(reason, Unsure) or reason.startswith("the server answered 5") and tries >= PASS_AFTER:
            # the server is there: only this alert waits
            for item in items:
                step = (item.unsure if isinstance(reason, Unsure) else tries) - 1
                item.not_before = now + BACKOFF[min(max(step, 0), len(BACKOFF) - 1)]
        elif box.next_try <= now:  # (else a new alert failed while the others wait for their time already)
            box.next_try = now + BACKOFF[min(box.failures, len(BACKOFF) - 1)]
            box.failures += 1
        if self._look(now):  # the line came back during the attempt
            self._line_is_back(now)

    def _as_of(self, box: _Box, items: List[_Item]) -> Alert:
        """What this channel is told: the `missed` form when it never took the start, the text as it should read now,
        and that it comes late."""
        alert, now = items[0].alert, self._clock()
        if alert.missed is not None and alert.subject not in box.told:
            alert = alert.missed
        if alert.sightings:
            alert = self._desk.devices([i.alert for i in items])
        if now - items[0].since >= LATE_SECONDS:
            alert = messages.late(self._desk.policy, alert, items[0].created, self._wall())
        return messages.with_left_out(alert, box.left_out) if box.left_out else alert
