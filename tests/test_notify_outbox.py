"""Alerts no channel could take (notify/outbox.py): they wait per channel, come when the line is back, one message per
outage, never a flood, bounded. A fake clock and fake servers (httpx.MockTransport); nothing here sleeps."""

import asyncio
import json
import logging

import httpx
import pytest

import obs_helpers
from pengumon.incidents.model import Incident
from pengumon.incidents.settings import IncidentsConfig
from pengumon.notify import outbox
from pengumon.notify.notifier import Notifier
from pengumon.notify.outbox import MAX_AGE_SECONDS, MAX_WAITING, TICK_SECONDS, refused_for_good
from pengumon.notify.policy import AlertPolicy
from pengumon.notify.settings import AlertsConfig, WebhookConfig
from pengumon.notify.webhook import WebhookSender

from test_new_device_alerts import Listener, queue_up, sighting
from test_notify_rules import FakeTime, at

obs_helpers.install()
MIN = 60.0
NOON = at(2026, 5, 4, 12)
QUIET = {"enabled": True, "start": "22:00", "end": "07:00"}


class Service:
    id, name = "app_a", "App A"


class Refused:
    message = "connection refused"


class Net:
    """The public ntfy server and a webhook in the home, and whether each can be reached. `got[host]`: (title, body)."""

    def __init__(self):
        self.answers = {"ntfy.example.com": 200, "home.example.lan": 200}
        self.got = {host: [] for host in self.answers}
        self.attempts = {host: 0 for host in self.answers}
        self.requests = []
        self.line = True

    def cut(self):
        self.line, self.answers["ntfy.example.com"] = False, None

    def restore(self):
        self.line, self.answers["ntfy.example.com"] = True, 200

    def __call__(self, request):
        host = request.url.host
        self.attempts[host] = self.attempts.get(host, 0) + 1
        self.requests.append(request)
        answer = self.answers.get(host, 200)
        if callable(answer):
            answer = answer(request)
        if answer is None:
            raise httpx.ConnectError("no route")
        if answer < 300:
            if host.startswith("ntfy"):
                self.got.setdefault(host, []).append((request.headers["Title"], request.content.decode()))
            else:
                body = json.loads(request.content)
                self.got.setdefault(host, []).append((body["title"], body["message"]))
        return httpx.Response(answer)

    @property
    def public(self):
        return [title for title, _ in self.got["ntfy.example.com"]]

    @property
    def home(self):
        return [title for title, _ in self.got["home.example.lan"]]


def policy(gap=10, tz="UTC", **alerts):
    return AlertPolicy(AlertsConfig(**alerts), tz, IncidentsConfig(group_gap_minutes=gap))


def hook(url="http://home.example.lan/x", hid="home", headers=None):
    return WebhookSender(WebhookConfig(url=url, id=hid, name=hid), headers or {}, retry_delay=0.0)


class World:
    def __init__(self, now=NOON, home=False, **rules):
        self.t, self.net = FakeTime(now), Net()
        self.n = Notifier("https://ntfy.example.com/topic", token="tok", wall=self.t, clock=self.t, schedule=self.t.schedule,
                          client=httpx.AsyncClient(transport=httpx.MockTransport(self.net)), policy=policy(**rules),
                          webhooks=[hook()] if home else [])
        self.n.watch_line(lambda: self.net.line, lambda: 120.0)
        self.ids = 0

    async def drain(self):
        while self.n._tasks:
            await asyncio.gather(*list(self.n._tasks))
            await asyncio.sleep(0)

    async def wait(self, seconds):
        end = self.t.now + seconds
        while self.t.now < end:
            self.t.to(min(end, self.t.now + TICK_SECONDS))
            await self.drain()

    async def start(self, severity="critical", cause="access_line_drop", kind=None):
        self.ids += 1
        inc = Incident(id=self.ids, start_time=self.t.now, cause_code=cause, title="Line outage",
                       description="Packets are lost", severity=severity, kind=kind)
        self.n.on_incident_started(inc)
        await self.drain()
        return inc

    async def end(self, inc):
        inc.end_time, inc.resolved, inc.duration_seconds = self.t.now, True, self.t.now - inc.start_time
        self.n.on_incident_resolved(inc)
        await self.drain()

    async def outage(self, seconds, **kw):
        """The line is down for `seconds`; the incident ends 20 s after it is back."""
        self.net.cut()
        inc = await self.start(**kw)
        await self.wait(seconds)
        self.net.restore()
        await self.wait(20)
        await self.end(inc)

    @property
    def waiting(self):
        return self.n._outbox.waiting()


# --- one message per outage -----------------------------------------------------------------------------------------

async def test_an_outage_nobody_heard_of_is_one_message_that_says_what_happened():
    w = World()
    await w.outage(8 * MIN)
    assert w.net.public == [] and w.waiting == 1
    await w.wait(10 * MIN)
    [(title, text)] = w.net.got["ntfy.example.com"]
    assert title == "Pengumon: your connection was down 12:00-12:08, line"
    assert "Cause: Line outage" in text and "No alert could be sent here while it lasted" in text
    assert "resolved" not in title
    await w.wait(3600)
    assert len(w.net.public) == 1 and w.waiting == 0 and w.t.waiting == []  # nothing left, and no timer that runs on
    await w.n.aclose()


async def test_a_flapping_line_is_still_one_message():
    w = World()
    for _ in range(5):
        await w.outage(3 * MIN)
        await w.wait(4 * MIN)
    assert w.net.public == []
    await w.wait(10 * MIN)
    assert len(w.net.public) == 1 and "Drops: 5" in w.net.got["ntfy.example.com"][0][1]
    await w.n.aclose()


async def test_the_start_does_not_slip_out_between_the_line_coming_back_and_the_end_of_the_incident():
    w = World()
    w.net.cut()
    inc = await w.start()
    await w.wait(8 * MIN)
    w.net.restore()
    await w.wait(90)  # the judged window still holds the losses: the incident is open, the server answers
    assert w.net.public == [] and w.waiting == 1
    await w.end(inc)
    await w.wait(11 * MIN)
    assert len(w.net.public) == 1 and "was down" in w.net.public[0]
    await w.n.aclose()


async def test_a_local_channel_hears_at_once_and_gets_the_usual_two():
    w = World(home=True)
    w.net.cut()
    inc = await w.start()
    assert w.net.home == ["Pengumon: Line outage"] and w.net.public == []
    await w.wait(8 * MIN)
    w.net.restore()
    await w.end(inc)
    await w.wait(11 * MIN)
    assert w.net.home == ["Pengumon: Line outage", "Pengumon: resolved, Line outage"]
    assert len(w.net.public) == 1 and "was down" in w.net.public[0]
    await w.n.aclose()


async def test_a_channel_that_took_the_start_is_told_resolved_even_when_that_is_late():
    w = World()
    inc = await w.start()
    await w.wait(5 * MIN)
    await w.end(inc)
    w.net.cut()  # down again just before the resolved message
    await w.wait(10 * MIN)
    assert w.net.public == ["Pengumon: Line outage"] and w.waiting == 1
    w.net.restore()
    await w.wait(2 * TICK_SECONDS)  # at once when the public servers answer again, not at the next step of the backoff
    title, text = w.net.got["ntfy.example.com"][-1]
    assert title == "Pengumon: resolved, Line outage" and w.waiting == 0
    await w.n.aclose()


async def test_an_incident_on_its_own_is_one_message_too():
    w = World(gap=0)
    await w.outage(8 * MIN)
    await w.wait(TICK_SECONDS)
    [title] = w.net.public
    assert title == "Pengumon: your connection was down 12:00-12:08, line"
    await w.n.aclose()


async def test_an_outage_that_goes_on_is_told_as_soon_as_the_channel_answers():
    """The channel had a hiccup; the incident goes on for hours with the line up (slow, or a lossy provider)."""
    w = World()
    w.net.answers["ntfy.example.com"] = 503
    inc = await w.start(severity="warning")
    w.net.answers["ntfy.example.com"] = 200
    await w.wait(5 * MIN)
    [(title, text)] = w.net.got["ntfy.example.com"]
    assert title == "Pengumon: Ongoing since 12:00: Line outage" and "Sent late: written 12:00" in text
    await w.end(inc)
    await w.wait(10 * MIN)
    assert w.net.public[1:] == ["Pengumon: resolved, Line outage"]
    await w.n.aclose()


# --- announced only when a channel took it --------------------------------------------------------------------------

async def test_an_alert_no_channel_took_does_not_start_the_repeat_window():
    w = World(gap=0, repeat_window_seconds=3600)
    w.net.answers["ntfy.example.com"] = 404  # refused: nobody was told
    first = await w.start()
    w.net.answers["ntfy.example.com"] = 200
    await w.wait(MIN)
    await w.start()
    assert w.net.public == ["Pengumon: Line outage"]
    await w.wait(MIN)
    await w.start()  # somebody was told of the second: now the window holds
    assert len(w.net.public) == 1
    await w.end(first)
    assert "was down" in w.net.public[1]  # the refused one was never told either: its end says all
    await w.n.aclose()


async def test_new_devices_are_stamped_only_when_a_channel_took_the_alert():
    w = World()
    listener = Listener()
    w.net.cut()
    queue_up(w.n, [sighting(1)], listener)
    await w.drain()
    queue_up(w.n, [sighting(2)], listener)
    await w.drain()
    assert listener.sent == [] and w.waiting == 2
    listener.full = False  # the owner turned the details off while it waited
    w.net.restore()
    await w.wait(2 * TICK_SECONDS)
    [(title, text)] = w.net.got["ntfy.example.com"]
    assert title == "Pengumon: 2 new devices on your network" and "02:00:5E" not in text and "0001" in text and "0002" in text
    assert [sorted(keys) for keys, _ in listener.sent] == [["02:00:5E:10:00:01", "02:00:5E:10:00:02"]]
    await w.n.aclose()


async def test_new_devices_a_server_refuses_are_reported_dropped():
    w = World()
    listener = Listener()
    w.net.answers["ntfy.example.com"] = 403
    queue_up(w.n, [sighting(1)], listener)
    await w.drain()
    assert listener.sent == [] and listener.dropped == [["02:00:5E:10:00:01"]] and w.waiting == 0
    await w.n.aclose()


# --- retries, refusals, order ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("reason, final", [
    ("the server answered 400", True), ("the server answered 401", True), ("the server answered 404", True),
    ("the server answered 429", False), ("the server answered 408", False), ("the server answered 503", False),
    ("the server answered 302", False), ("timed out", False), ("could not connect", False),
    ("the connection failed", False), ("refused: redirect to another host", True),
    ("a header has characters it cannot carry", True)])
def test_what_is_final(reason, final):
    assert refused_for_good(reason) is final


async def test_a_permanent_refusal_is_tried_once():
    w = World()
    w.net.answers["ntfy.example.com"] = 404
    w.n.notify_path_changed(["A new hop"])
    await w.drain()
    await w.wait(6 * 3600)
    assert w.net.attempts["ntfy.example.com"] == 1 and w.waiting == 0
    await w.n.aclose()


async def test_a_dead_channel_is_tried_less_and_less_often():
    w = World()
    w.net.answers["ntfy.example.com"] = None  # the line is fine, the server is gone
    w.n.notify_path_changed(["A new hop"])
    await w.drain()
    await w.wait(6 * 3600)
    assert 10 < w.net.attempts["ntfy.example.com"] < 35
    w.net.answers["ntfy.example.com"] = 200
    await w.wait(outbox.BACKOFF[-1] + TICK_SECONDS)
    assert w.net.public == ["Pengumon: your network path changed"] and w.waiting == 0
    await w.n.aclose()


async def test_the_order_is_kept_and_an_alert_that_always_fails_does_not_hold_the_rest():
    w = World()
    w.net.cut()
    w.n.notify_path_changed(["A new hop"])
    w.n.notify_service_down(Service, Refused, 310.0)
    w.n.notify_speed_slow(30.0, 19.0, 100.0, 20.0, 50)
    await w.drain()
    w.net.restore()
    await w.wait(2 * TICK_SECONDS)
    assert ["path" in w.net.public[0], "App A" in w.net.public[1], "slow" in w.net.public[2]] == [True] * 3

    w.net.answers["ntfy.example.com"] = lambda request: 500 if "path" in request.headers["Title"] else 200
    w.n.notify_path_changed(["Another hop"])
    w.n.notify_service_up(Service, 600.0)
    await w.drain()
    assert "is back" in w.net.public[3] and w.waiting == 1  # what is new does not wait for what failed
    w.n.notify_path_changed(["A third hop"])
    await w.wait(5 * MIN)
    assert len(w.net.public) == 4 and w.waiting == 1
    await w.n.aclose()


async def test_an_app_that_came_back_is_one_message_and_a_removed_one_is_none():
    w = World()
    w.net.cut()
    w.n.notify_service_down(Service, Refused, 310.0)
    await w.drain()
    w.n.notify_service_up(Service, 700.0)
    await w.drain()
    assert w.waiting == 1
    w.net.restore()
    await w.wait(2 * TICK_SECONDS)
    assert w.net.public == ["Pengumon: App A is back"]
    w.net.cut()
    w.n.notify_service_down(Service, Refused, 310.0)
    await w.drain()
    w.n.forget_service("app_a")
    assert w.waiting == 0
    await w.n.aclose()


async def test_an_end_that_comes_while_the_start_is_being_sent_does_not_leave_the_start_behind():
    w = World(gap=0)
    gate = asyncio.Event()

    async def slow(alert):
        await gate.wait()
        return "timed out"
    w.n._send_ntfy = slow
    inc = Incident(id=1, start_time=w.t.now - 60, cause_code="access_line_drop", title="Line outage", description="d",
                   severity="critical")
    w.n.on_incident_started(inc)
    await asyncio.sleep(0)
    inc.end_time, inc.resolved, inc.duration_seconds = w.t.now, True, 60.0
    w.n.on_incident_resolved(inc)
    gate.set()
    await w.drain()
    assert w.waiting == 1
    del w.n._send_ntfy
    await w.wait(MIN)
    assert len(w.net.public) == 1 and "was down" in w.net.public[0]
    await w.n.aclose()


# --- bounded ----------------------------------------------------------------------------------------------------------

async def test_hours_offline_are_not_a_flood():
    w = World()
    listener = Listener()
    w.net.cut()
    await w.start()
    for k in range(40):
        w.n.notify_service_down(Service, Refused, 310.0)
        w.n.notify_service_up(Service, 400.0)
        w.n.notify_path_changed([f"Change {k}"])
        queue_up(w.n, [sighting(k + 1)], listener)
        await w.wait(10 * MIN)
    w.net.restore()
    await w.wait(2 * TICK_SECONDS)
    assert len(w.net.public) == 3 and "Change 39" in "".join(text for _, text in w.net.got["ntfy.example.com"])
    assert w.waiting == 1  # the outage's own: it is told when the outage is over
    await w.n.aclose()


async def test_the_list_is_bounded_and_says_what_it_left_out():
    before = obs_helpers.total("pengumon.alerts", event="service_up", outcome="expired", channel="ntfy")
    w = World()
    w.net.cut()
    inc = await w.start()
    for k in range(MAX_WAITING + 4):
        w.n.notify_service_up(type("S", (), {"id": f"app{k}", "name": f"App {k}"}), 400.0)
        await w.drain()
        assert w.waiting <= MAX_WAITING
    assert w.waiting == MAX_WAITING
    assert obs_helpers.total("pengumon.alerts", event="service_up", outcome="expired", channel="ntfy") == before + 5
    w.net.restore()
    await w.end(inc)
    await w.wait(11 * MIN)
    sent = w.net.got["ntfy.example.com"]
    assert len(sent) == MAX_WAITING and "5 older alerts were left out" in sent[0][1]
    assert not any("left out" in text for _, text in sent[1:]) and "was down" in sent[-1][0]
    await w.n.aclose()


async def test_an_alert_older_than_a_day_is_dropped():
    w = World()
    w.net.cut()
    w.n.notify_path_changed(["A new hop"])
    await w.drain()
    await w.wait(MAX_AGE_SECONDS - MIN)
    assert w.waiting == 1
    await w.wait(2 * MIN)
    assert w.waiting == 0 and w.t.waiting == []
    await w.n.aclose()


# --- what the review found (2026-12-21) -------------------------------------------------------------------------------

@pytest.mark.parametrize("pause", [11, 13, 14.9])
async def test_the_message_after_an_outage_does_not_keep_the_next_one_quiet(pause):
    w = World(home=True)
    await w.outage(8 * MIN)
    await w.wait(pause * MIN)
    before = {h: len(w.net.got[h]) for h in w.net.got}
    assert before == {"ntfy.example.com": 1, "home.example.lan": 2}
    inc = await w.start()  # critical, two hours, with the line of the channel up
    await w.wait(120 * MIN)
    await w.end(inc)
    await w.wait(11 * MIN)
    for host, count in before.items():
        assert [t for t, _ in w.net.got[host][count:]] == ["Pengumon: Line outage", "Pengumon: resolved, Line outage"]
    await w.n.aclose()


async def test_the_repeat_window_is_each_channels_own():
    w = World(gap=0, home=True, repeat_window_seconds=3600)
    w.net.answers["ntfy.example.com"] = 404
    first = await w.start()  # only the home hears
    await w.wait(MIN)
    await w.end(first)
    w.net.answers["ntfy.example.com"] = 200
    second = await w.start()
    assert w.net.public == ["Pengumon: Line outage"]
    assert w.net.home == ["Pengumon: Line outage", "Pengumon: resolved, Line outage"]
    await w.wait(MIN)
    await w.end(second)
    assert w.net.public[1:] == ["Pengumon: resolved, Line outage"] and len(w.net.home) == 2  # kept from the home: its end too
    await w.n.aclose()


async def _suppressed_warning(w, first="critical"):
    """An outage that began as a warning 15 min after the start of another one: inside the repeat window of 30 min."""
    before = await w.start(severity=first)
    await w.wait(MIN)
    await w.end(before)
    await w.wait(14 * MIN)
    return await w.start(severity="warning")


@pytest.mark.parametrize("how", ["escalates", "a critical drop joins"])
async def test_an_outage_that_turns_critical_after_the_repeat_window_is_told_once(how):
    w = World(home=True, repeat_window_seconds=1800)
    inc = await _suppressed_warning(w)
    told = ["Pengumon: Line outage", "Pengumon: resolved, Line outage"]
    assert w.net.public == w.net.home == told

    async def critical():
        nonlocal inc
        if how == "escalates":
            inc.severity = "critical"
            w.n.on_incident_escalated(inc)
            await w.drain()
        else:
            await w.end(inc)
            await w.wait(MIN)
            inc = await w.start(severity="critical")
    await w.wait(5 * MIN)
    await critical()
    assert w.net.public == w.net.home == told  # still inside the window
    await w.wait(12 * MIN)
    for _ in range(5):  # it flaps between warning and critical
        inc.severity = "warning"
        await critical()
        await w.wait(8 * MIN)
    assert w.net.public == w.net.home == told + ["Pengumon: Line outage"]
    await w.end(inc)
    await w.wait(11 * MIN)
    assert w.net.public == w.net.home == told + told
    await w.n.aclose()


async def test_flapping_outages_send_one_start_per_window():
    w = World(repeat_window_seconds=1800)
    starts, seen = [], 0
    for _ in range(20):  # 11 min apart: outages of their own, each a warning that turns critical
        inc = await w.start(severity="warning")
        for _ in range(3):
            await w.wait(2 * MIN)
            inc.severity = "critical"
            w.n.on_incident_escalated(inc)
            await w.drain()
            inc.severity = "warning"
            new, seen = w.net.public[seen:], len(w.net.public)
            starts += [w.t.now] * sum("resolved" not in t for t in new)
        await w.end(inc)
        await w.wait(11 * MIN)
    assert len(starts) > 5 and all(b - a >= 1800 - 6 * MIN for a, b in zip(starts, starts[1:]))
    await w.n.aclose()


async def test_turning_critical_tells_only_the_channel_the_window_had_kept_quiet():
    w = World(home=True, repeat_window_seconds=1800)
    w.net.cut()
    inc = await _suppressed_warning(w)  # the public channel took nothing, so its window never began: its start waits
    w.net.restore()
    await w.wait(17 * MIN)
    assert len(w.net.home) == 2 and [t for t in w.net.public if "Ongoing" in t] == ["Pengumon: Ongoing since 12:15: Line outage"]
    public = len(w.net.public)
    inc.severity = "critical"
    w.n.on_incident_escalated(inc)
    await w.drain()
    assert w.net.home[2:] == ["Pengumon: Line outage"] and len(w.net.public) == public
    await w.end(inc)
    await w.wait(11 * MIN)
    assert w.net.home[3:] == w.net.public[public:] == ["Pengumon: resolved, Line outage"]
    await w.n.aclose()


async def test_an_outage_that_turned_critical_inside_the_delay_and_ended_is_not_announced():
    w = World(home=True, repeat_window_seconds=600, delay_seconds=300)
    first = await w.start()
    await w.wait(6 * MIN)
    await w.end(first)
    await w.wait(5 * MIN)
    inc = await w.start(severity="warning")
    before = len(w.net.home)
    await w.wait(MIN)
    inc.severity = "critical"
    w.n.on_incident_escalated(inc)
    await w.wait(MIN)
    await w.end(inc)
    await w.wait(20 * MIN)
    assert not any("resolved" not in t for t in w.net.home[before:])
    await w.n.aclose()


@pytest.mark.parametrize("delay", [0, 120])
async def test_a_channel_the_repeat_window_kept_quiet_still_hears_that_it_turned_critical(delay):
    w = World(gap=0, home=True, repeat_window_seconds=300, delay_seconds=delay)
    w.net.cut()
    first = await w.start(severity="warning")
    await w.wait(3 * MIN)
    await w.end(first)
    second = await w.start(severity="warning")  # quiet at home (the window); the public one could take nothing
    await w.wait(6 * MIN)
    assert w.net.home == ["Pengumon: Line outage", "Pengumon: resolved, Line outage"]
    second.severity = "critical"
    w.n.on_incident_escalated(second)
    await w.wait(3 * MIN)
    assert w.net.home[2:] == ["Pengumon: Line outage"]
    w.net.restore()
    await w.end(second)
    await w.wait(3 * MIN)
    assert w.net.home[3:] == ["Pengumon: resolved, Line outage"]
    assert len(w.net.public) == 2 and all("your connection" in t for t in w.net.public)
    await w.n.aclose()


@pytest.mark.parametrize("failure", [httpx.ReadTimeout("slow"), httpx.ReadError("cut"), httpx.RemoteProtocolError("closed"), 504])
async def test_a_server_that_takes_an_alert_without_answering_gets_it_three_times_at_most(failure):
    taken = {"ntfy.example.com": 0, "home.example.lan": 0}

    def swallow(request):
        taken[request.url.host] += 1
        if isinstance(failure, int):
            return failure
        raise failure
    w = World(home=True)
    w.net.answers.update(dict.fromkeys(taken, swallow))
    before = obs_helpers.total("pengumon.alerts", event="path_changed", outcome="expired", channel="ntfy")
    w.n.notify_path_changed(["A new hop"])
    await w.wait(24 * 3600)
    assert taken == {"ntfy.example.com": 3, "home.example.lan": 3} and w.waiting == 0
    assert obs_helpers.total("pengumon.alerts", event="path_changed", outcome="expired", channel="ntfy") == before + 1
    await w.n.aclose()


async def test_an_unanswered_alert_does_not_hold_up_the_others():
    w = World()
    lost = []

    def swallow(request):
        if "path" in request.headers["Title"]:
            lost.append(1)
            raise httpx.ReadTimeout("slow")
        return 200
    w.net.answers["ntfy.example.com"] = swallow
    w.n.notify_path_changed(["A new hop"])
    w.n.notify_service_down(Service, Refused, 310.0)
    await w.drain()
    assert w.net.public == ["Pengumon: App A not responding"] and lost == [1]
    await w.n.aclose()


async def test_a_working_channel_gets_every_alert_of_a_burst():
    w = World(home=True)
    for k in range(3 * MAX_WAITING):
        w.n.notify_service_down(type("S", (), {"id": f"app{k}", "name": f"App {k}"}), Refused, 310.0)
    await w.drain()
    for got in w.net.got.values():
        assert len(got) == 3 * MAX_WAITING and not any("left out" in text for _, text in got)
    await w.n.aclose()


@pytest.mark.parametrize("up, down", [(60, 60), (90, 30), (105, 15)])
async def test_a_line_that_comes_and_goes_inside_one_incident_does_not_hold_the_start_for_ever(up, down):
    w = World()
    w.net.cut()
    inc = await w.start()
    for _ in range(8):  # 16 minutes
        w.net.restore()
        await w.wait(up)
        w.net.cut()
        await w.wait(down)
    assert w.net.public == ["Pengumon: Ongoing since 12:00: Line outage"]
    w.net.restore()
    await w.end(inc)
    await w.wait(11 * MIN)
    assert w.net.public[1:] == ["Pengumon: resolved, Line outage"]
    await w.n.aclose()


@pytest.mark.parametrize("gap", [0, 10])
async def test_only_critical_set_while_a_warning_waits_silences_its_end_and_still_tells_a_critical_turn(gap):
    async def waiting_warning():
        w = World(gap=gap)
        w.net.cut()
        inc = await w.start(severity="warning")
        w.n.reconfigure(w.n.url, "tok", [], None, policy(gap=gap, min_severity="critical"))
        await w.drain()
        assert w.waiting == 0
        w.net.restore()
        return w, inc
    w, inc = await waiting_warning()
    await w.wait(5 * MIN)
    await w.end(inc)
    await w.wait(15 * MIN)
    assert w.net.public == []
    await w.n.aclose()

    w, inc = await waiting_warning()
    await w.wait(5 * MIN)
    inc.severity = "critical"
    w.n.on_incident_escalated(inc)
    await w.wait(5 * MIN)
    assert w.net.public == ["Pengumon: Ongoing since 12:00: Line outage"]
    await w.end(inc)
    await w.wait(15 * MIN)
    assert w.net.public[1:] == ["Pengumon: resolved, Line outage"]
    await w.n.aclose()


async def test_only_critical_set_after_the_end_of_a_warning_nobody_heard_of():
    w = World(gap=0)
    w.net.cut()
    inc = await w.start(severity="warning")
    await w.wait(5 * MIN)
    await w.end(inc)
    assert w.waiting == 1
    w.n.reconfigure(w.n.url, "tok", [], None, policy(gap=0, min_severity="critical"))
    w.net.restore()
    await w.wait(15 * MIN)
    assert w.net.public == [] and w.waiting == 0
    await w.n.aclose()


async def test_a_new_device_keeps_its_own_age():
    w = World()
    listener = Listener()
    w.net.cut()
    queue_up(w.n, [sighting(1)], listener)
    await w.drain()
    await w.wait(MAX_AGE_SECONDS - 5 * MIN)
    queue_up(w.n, [sighting(2)], listener)
    await w.drain()
    await w.wait(10 * MIN)
    assert listener.dropped == [["02:00:5E:10:00:01"]] and w.waiting == 1
    w.net.restore()
    await w.wait(2 * TICK_SECONDS)
    assert [keys for keys, _ in listener.sent] == [["02:00:5E:10:00:02"]]
    await w.n.aclose()


async def test_the_line_coming_back_during_an_attempt_is_not_missed():
    w = World()
    w.net.cut()
    w.n.notify_path_changed(["A new hop"])
    await w.drain()
    await w.wait(40 * MIN)  # the backoff is at 15 minutes

    def back(request):
        w.net.line = True  # the servers answer again while this attempt is still failing
        raise httpx.ConnectTimeout("slow")
    w.net.answers["ntfy.example.com"] = back
    seen = w.net.attempts["ntfy.example.com"]
    while w.net.attempts["ntfy.example.com"] == seen:
        await w.wait(TICK_SECONDS)
    w.net.answers["ntfy.example.com"] = 200
    await w.wait(2 * TICK_SECONDS)
    assert w.net.public == ["Pengumon: your network path changed"]
    await w.n.aclose()


@pytest.mark.parametrize("gap", [0, 10])
async def test_a_start_that_waits_when_measuring_stops_does_not_claim_to_go_on(gap):
    w = World(gap=gap)
    w.net.cut()
    inc = await w.start()
    await w.wait(5 * MIN)
    inc.end_time, inc.resolved = w.t.now, True
    w.n.on_measuring_stopped(inc)
    w.net.restore()
    await w.wait(5 * MIN)
    [(title, text)] = w.net.got["ntfy.example.com"]
    assert "Ongoing" not in title and "could not measure after 12:05" in text
    w.t.now += 3600
    await w.start()  # a later outage is one of its own
    assert w.net.public[1:] == ["Pengumon: Line outage"]
    await w.n.aclose()


async def test_a_clock_that_is_set_neither_holds_nor_drops_what_waits():
    for step in (-2 * 3600, 25 * 3600):
        w = World()
        steady = w.t
        shift = [0.0]
        w.n = Notifier("https://ntfy.example.com/topic", wall=lambda: steady.now + shift[0], clock=steady, schedule=steady.schedule,
                       client=httpx.AsyncClient(transport=httpx.MockTransport(w.net)), policy=policy())
        w.n.watch_line(lambda: w.net.line, lambda: 120.0)
        w.net.cut()
        inc = await w.start()
        w.n.notify_path_changed(["A new hop"])  # (unlike the start, this one can get too old)
        await w.wait(5 * MIN)
        shift[0] = step  # while both wait
        await w.wait(TICK_SECONDS)
        assert w.waiting == 2
        w.net.restore()
        await w.wait(MIN)
        shift[0] = 0.0  # and while the line's return holds the start
        await w.wait(2 * MIN)
        assert len(w.net.public) == 2 and not inc.resolved, step
        await w.n.aclose()


async def test_an_outage_of_more_than_a_day_says_the_day_it_ended():
    w = World()
    await w.outage(30 * 3600)
    await w.wait(11 * MIN)
    [(title, text)] = w.net.got["ntfy.example.com"]
    assert "4 May 12:00-5 May 18:00" in title and "Span: 4 May 12:00-5 May 18:00" in text
    await w.n.aclose()


@pytest.mark.parametrize("kind, place", [("upstream_latency", "provider"), ("internet_outage", "internet servers"), (None, "line")])
async def test_the_place_of_the_outage_comes_from_its_kind(kind, place):
    w = World()
    w.net.cut()
    inc = await w.start(kind=kind)  # the cause code is the line's
    await w.wait(5 * MIN)
    w.net.restore()
    await w.end(inc)
    await w.wait(11 * MIN)
    [title] = w.net.public
    assert title == f"Pengumon: your connection was down 12:00-12:05, {place}"
    await w.n.aclose()


async def test_stopping_leaves_no_timer():
    w = World()
    gate = asyncio.Event()

    async def slow(alert):
        await gate.wait()
        return "timed out"
    w.n._send_ntfy = slow
    w.n.notify_path_changed(["A new hop"])
    await asyncio.sleep(0)
    await w.n.aclose()
    assert w.t.waiting == []


# --- the rules still hold -------------------------------------------------------------------------------------------

async def test_quiet_hours_hold_a_waiting_alert_but_not_a_critical_one():
    for severity, title in (("warning", "had trouble"), ("critical", "was down")):
        w = World(now=at(2026, 5, 4, 21, 50), quiet_hours=QUIET)
        await w.outage(5 * MIN, severity=severity)
        await w.wait(30 * MIN)  # over at 21:55, told from 22:05 on
        assert len(w.net.public) == (1 if severity == "critical" else 0)
        w.t.now = at(2026, 5, 5, 6, 59)
        await w.wait(2 * MIN)
        assert len(w.net.public) == 1 and title in w.net.public[0]
        await w.n.aclose()


async def test_a_message_that_failed_before_quiet_hours_waits_for_their_end():
    w = World(now=at(2026, 5, 4, 21, 55), quiet_hours=QUIET)
    w.net.cut()
    w.n.notify_path_changed(["A new hop"])
    await w.drain()
    await w.wait(6 * MIN)
    w.net.restore()
    await w.wait(30 * MIN)
    assert w.net.public == []
    w.t.now = at(2026, 5, 5, 6, 59)
    await w.wait(2 * MIN)
    assert w.net.public == ["Pengumon: your network path changed"]
    await w.n.aclose()


async def test_an_outage_that_ends_inside_the_delay_leaves_nothing_waiting():
    w = World(delay_seconds=300)
    await w.outage(3 * MIN)
    await w.wait(30 * MIN)
    assert w.net.attempts["ntfy.example.com"] == 0 and w.waiting == 0
    await w.n.aclose()


async def test_only_critical_drops_a_waiting_warning_and_keeps_the_end_of_a_told_one():
    w = World(home=True)
    w.net.cut()
    inc = await w.start(severity="warning")
    w.n.reconfigure(w.n.url, "tok", w.n.webhooks, None, policy(min_severity="critical"))
    assert w.waiting == 0
    w.net.restore()
    await w.end(inc)
    await w.wait(11 * MIN)
    assert w.net.home[-1] == "Pengumon: resolved, Line outage"
    await w.n.aclose()


async def test_a_waiting_warning_that_turns_critical_says_so():
    w = World()
    w.net.answers["ntfy.example.com"] = None
    inc = await w.start(severity="warning")
    w.n.on_incident_escalated(inc.model_copy(update={"severity": "critical"}))
    w.net.answers["ntfy.example.com"] = 200
    await w.wait(5 * MIN)
    assert w.net.requests[-1].headers["Priority"] == "high"
    await w.n.aclose()


async def test_what_waits_goes_out_with_the_secrets_of_the_channel_as_it_is_now():
    """The settings manager gives a token or a header secret only for the address it was entered for; a waiting alert
    carries none of its own."""
    w = World()
    w.n.reconfigure(w.n.url, "tok", [hook(headers={"X-Key": "SECRET"})], None, policy())
    w.net.answers.update({"ntfy.example.com": None, "home.example.lan": None})
    w.n.notify_path_changed(["A new hop"])
    await w.drain()
    before = len(w.net.requests)
    w.n.reconfigure("https://other.example.org/topic", None, [hook(url="http://elsewhere.example.net/x")], None, policy())
    await w.drain()
    late = w.net.requests[before:]
    assert sorted(r.url.host for r in late) == ["elsewhere.example.net", "other.example.org"]
    assert not any("Authorization" in r.headers or "X-Key" in r.headers for r in late)
    await w.n.aclose()


async def test_a_removed_channel_takes_its_list_with_it():
    w = World(home=True)
    w.net.answers["home.example.lan"] = None
    w.n.notify_path_changed(["A new hop"])
    await w.drain()
    assert w.waiting == 1
    w.n.reconfigure(w.n.url, "tok", [], None, policy())
    assert w.waiting == 0
    await w.n.aclose()


async def test_stopping_says_how_many_alerts_are_lost(caplog):
    w = World()
    w.net.cut()
    w.n.notify_path_changed(["A new hop"])
    await w.drain()
    with caplog.at_level(logging.WARNING, logger="pengumon.notify"):
        await w.n.aclose()
    assert "1 alert(s) that no channel took yet are lost" in caplog.text


async def test_retries_are_not_counted_as_more_failed_alerts():
    def count(outcome):
        return obs_helpers.total("pengumon.alerts", event="path_changed", outcome=outcome, channel="ntfy")
    failed, sent = count("failed"), count("sent")
    w = World()
    w.net.cut()
    w.n.notify_path_changed(["A new hop"])
    await w.drain()
    await w.wait(20 * MIN)
    w.net.restore()
    await w.wait(MIN)
    assert (count("failed"), count("sent")) == (failed + 1, sent + 1)
    await w.n.aclose()


def test_the_line_answers_when_most_public_servers_do():
    from types import SimpleNamespace as NS

    from pengumon.notify.component import _line_answers

    def stat(last, category="public", **kw):
        return NS(**{"category": category, "enabled": True, "recent_latencies": [5.0, last], "ignores_ping": False,
                     "ipv6_unavailable": False, "probing_unavailable": False, **kw})

    def ctx(*stats):
        return NS(state=NS(prober=NS(stats=dict(enumerate(stats)))))
    assert _line_answers(ctx(stat(9.0), stat(9.0), stat(None))) is True
    assert _line_answers(ctx(stat(None), stat(None), stat(9.0), stat(1.0, "gateway"))) is False
    assert _line_answers(ctx(stat(1.0, "gateway"), stat(9.0, ipv6_unavailable=True))) is None
    assert _line_answers(NS(state=NS(prober=None))) is None
