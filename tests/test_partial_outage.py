"""Part of the internet fails while the rest answers: one public server, or IPv6 only (rules.minor_fault). It is recorded
as a minor incident of its own, never blamed on the line, and never in the way of a real one. The scenarios run whole
rounds through ClassifierCore, over windows kept as the prober keeps them."""

import random

import pytest

from pengumon.engine.classifier import ClassifierCore
from pengumon.engine.classifier.metrics import majority_loss, round_metrics
from pengumon.engine.classifier.rules import minor_fault
from pengumon.engine.classifier_settings import ClassifierConfig
from pengumon.incidents.model import Incident
from pengumon.incidents.outages import drop_of
from pengumon.incidents.taxonomy import KINDS, MINOR_KINDS, incident_cause
from pengumon.models.probes import ProbeSample, TargetStats
from pengumon.notify.policy import AlertPolicy
from pengumon.reports.common import minor_count, split_incidents

LAN = [("local", "local", 4), ("gw", "gateway", 4)]
V4 = [("one", "public", 4), ("two", "public", 4), ("three", "public", 4)]
V6 = [("six1", "public", 6), ("six2", "public", 6)]
HOPS = [("hop", "isp", 4)]
SILENT = {"one", "two", "three"}


class Line:
    """Rounds, one a second, through a core of its own: `run(n, lost)` probes every target n times, `lost` unanswered."""

    def __init__(self, targets, **settings):
        self.stats = {tid: TargetStats(target_id=tid, name=tid.capitalize(), category=category, address=f"{tid}.example",
                                       enabled=True, family=family) for tid, category, family in targets}
        self.core = ClassifierCore(ClassifierConfig(**{"loss_incident_after_seconds": 0, **settings}), None)
        self.now, self.incidents, self.verdicts = 1000.0, [], []

    def metrics(self, lost=()):
        samples = []
        for tid, st in self.stats.items():
            if st.ipv6_unavailable:
                continue
            ok = tid not in lost
            st.recent_latencies = (st.recent_latencies + [5.0 if ok else None])[-60:]
            samples.append(ProbeSample(target_id=tid, timestamp=self.now, success=ok, latency_ms=5.0 if ok else None))
        return round_metrics(self.stats, samples)

    async def run(self, rounds, lost=(), testing=False):
        for _ in range(rounds):
            self.now += 1.0
            result = await self.core.step(self.metrics(lost), self.now, None, testing=testing)
            self.verdicts.append(result.verdict)
            for outcome in (result.minor, result.outcome):
                if outcome.started is not None:
                    self.incidents.append(outcome.started)
        return self

    def kinds(self):
        return [i.kind for i in self.incidents]


# --- the majority rule ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("losses, pooled, counts", [
    ([100.0], 100.0, 100.0),               # one server: nothing to compare it with
    ([100.0, 0.0], 50.0, 0.0),             # one of two is a minority
    ([100.0, 100.0], 100.0, 100.0),
    ([100.0, 0.0, 0.0], 33.3, 0.0),
    ([100.0, 100.0, 0.0], 66.7, 66.7),     # never more than the pooled share
    ([20.0, 30.0, 100.0], 50.0, 30.0),
    ([100.0, 100.0, 0.0, 0.0], 50.0, 0.0),  # half is not most
    ([], 0.0, 0.0),
])
def test_the_public_loss_is_what_most_servers_lose(losses, pooled, counts):
    assert majority_loss(pooled, losses) == counts


async def test_one_silent_server_of_three_is_that_servers_trouble():
    line = await Line(LAN + HOPS + V4).run(20)
    await line.run(60, lost={"two"})
    await line.run(20)
    (incident,) = line.incidents
    assert (incident.kind, incident.cause_code, incident.severity) == ("server_outage", "target_specific_outage", "warning")
    assert incident.title == "Two Not Answering" and incident.affected_targets == ["two"]
    assert "the other internet servers answer" in incident.description
    assert incident.resolved and incident.cause == "internet"
    assert {v.status for v in line.verdicts} == {"healthy", "degraded"}  # never "down"


async def test_one_of_two_servers_is_a_minority_and_both_are_an_outage():
    line = await Line(LAN + HOPS + V4[:2]).run(20)
    assert (await line.run(30, lost={"one"})).kinds() == ["server_outage"]
    assert (await line.run(30, lost={"one", "two"})).kinds() == ["server_outage", "isp_outage"]


async def test_the_only_public_server_still_stands_for_the_internet():
    line = await Line(LAN + HOPS + V4[:1]).run(20)
    assert (await line.run(30, lost={"one"})).kinds() == ["isp_outage"]


async def test_two_of_three_servers_are_most_of_them():
    line = await Line(LAN + HOPS + V4).run(20)
    assert (await line.run(30, lost={"one", "two"})).kinds() == ["isp_outage"]


async def test_a_server_that_drops_a_few_pings_is_no_news():
    line = await Line(LAN + HOPS + V4).run(20)
    for _ in range(10):
        await line.run(2, lost={"one"})
        await line.run(8)
    assert line.incidents == []


async def test_several_silent_servers_are_named_together():
    many = [(f"s{n}", "public", 4) for n in range(5)]
    line = await Line(LAN + many).run(20)
    await line.run(20, lost={"s0", "s3"})
    assert line.incidents[0].title == "S0 and S3 Not Answering" and line.incidents[0].affected_targets == ["s0", "s3"]


# --- IPv6 -------------------------------------------------------------------------------------------------------------

async def test_ipv6_failing_while_ipv4_works_is_said_so():
    line = await Line(LAN + HOPS + V4 + V6).run(20)
    await line.run(40, lost={"six1", "six2"})
    (incident,) = line.incidents
    assert (incident.kind, incident.cause_code, incident.severity) == ("ipv6_outage", "target_specific_outage", "warning")
    assert "IPv6" in incident.title and "IPv4 Is Fine" in incident.title
    assert incident.affected_targets == ["six1", "six2"]
    assert line.verdicts[-1].status == "degraded"


async def test_a_failing_ipv6_provider_hop_is_not_the_line():
    line = await Line(LAN + HOPS + [("hop6", "isp", 6)] + V4 + V6).run(20)
    assert (await line.run(40, lost={"hop6", "six1", "six2"})).kinds() == ["ipv6_outage"]
    assert line.metrics().isp.loss_pct == 0.0
    line = await Line(LAN + HOPS + [("hop6", "isp", 6)] + V4 + V6).run(20)
    assert (await line.run(40, lost={"hop"} | SILENT)).kinds() == ["isp_outage"]  # the IPv4 hop still is


async def test_an_ipv6_only_setup_is_judged_as_a_line():
    line = await Line(LAN + [("hop6", "isp", 6)] + V6).run(20)
    assert (await line.run(30, lost={"six1", "six2"})).kinds() == ["isp_outage"]
    line = await Line(LAN + [("hop6", "isp", 6)] + V6).run(20)
    assert (await line.run(30, lost={"six1"})).kinds() == ["server_outage"]


def test_without_public_servers_the_provider_hops_of_one_family_count():
    line = Line(LAN + HOPS + [("hop6", "isp", 6)])
    assert [t.target_id for t in line.metrics().isp.targets] == ["hop"]
    line = Line(LAN + [("hop6", "isp", 6)])
    assert [t.target_id for t in line.metrics().isp.targets] == ["hop6"]


# --- what a minor fault must not do -----------------------------------------------------------------------------------

async def test_a_real_outage_during_a_minor_incident_is_recorded_timed_and_ends_the_minor_one():
    """The same outage, with and without a silent server before it: same start, kind, severity and end."""
    records = []
    for before in ((), {"two"}):
        line = await Line(LAN + HOPS + V4).run(20)
        await line.run(60, lost=before)
        await line.run(30, lost={"hop"} | SILENT)
        assert [i.kind for i in line.incidents if not i.resolved] == ["isp_outage"]
        await line.run(30, lost={"hop"} | SILENT)
        await line.run(30)
        real = [i for i in line.incidents if i.kind not in MINOR_KINDS]
        records.append([(i.kind, i.severity, i.start_time, i.end_time) for i in real])
        assert all(i.resolved for i in line.incidents)
    assert records[0] == records[1] and len(records[0]) == 1
    minor = [i for i in line.incidents if i.kind in MINOR_KINDS]
    assert [i.kind for i in minor] == ["server_outage"] and minor[0].end_time <= records[1][0][2] + 1


async def test_no_minor_incident_starts_in_the_uneven_windows_an_outage_leaves_behind():
    line = await Line(LAN + HOPS + V4).run(20)
    await line.run(30, lost=SILENT)
    await line.run(8, lost={"one"})  # one server comes back a few seconds after the others
    await line.run(40)
    assert line.kinds() == ["isp_outage"]


async def test_a_server_still_silent_after_an_outage_gets_its_minor_incident():
    line = await Line(LAN + HOPS + V4).run(20)
    await line.run(30, lost=SILENT)
    await line.run(60, lost={"one"})
    assert line.kinds() == ["isp_outage", "server_outage"]
    assert line.incidents[0].resolved and not line.incidents[1].resolved
    assert line.core.tracker.active_incident is None


async def test_a_speed_test_neither_opens_nor_ends_a_minor_incident():
    line = await Line(LAN + HOPS + V4).run(20)
    await line.run(30, lost={"one"}, testing=True)
    assert line.incidents == [] and line.verdicts[-1].status == "busy"
    await line.run(5, lost={"one"})
    await line.run(20, lost={"one"}, testing=True)
    assert len(line.incidents) == 1 and not line.incidents[0].resolved


async def test_a_silent_server_does_not_switch_dns_judging_off():
    line = await Line(LAN + HOPS + V4 + [("dns", "dns", 4)]).run(120)
    await line.run(60, lost={"one", "dns"})
    assert line.kinds() == ["dns_outage"]  # the real one; the minor one waits while it is open


async def test_a_lookup_sent_to_the_silent_server_is_that_servers_trouble_not_dns():
    line = Line(LAN + HOPS + V4 + [("dns1", "dns", 4), ("dns2", "dns", 4)])
    line.stats["dns1"].address = "example.com @one.example"
    line.stats["dns2"].address = "example.com @system"
    await line.run(120)
    assert (await line.run(60, lost={"one", "dns1"})).kinds() == ["server_outage"]
    assert "dns_outage" in (await line.run(60, lost={"one", "dns1", "dns2"})).kinds()


async def test_a_lossy_provider_hop_with_one_silent_server_is_a_hop_that_ignores_pings():
    line = await Line(LAN + HOPS + V4).run(20)
    assert (await line.run(40, lost={"hop", "one"})).kinds() == ["server_outage"]


def test_minor_kinds_are_no_outage_no_alert_and_no_down_time():
    assert MINOR_KINDS == {"server_outage", "ipv6_outage"}
    for kind in MINOR_KINDS:
        assert KINDS[kind].cause and incident_cause(kind, "target_specific_outage", "") == "internet"
        incident = Incident(id=1, start_time=1.0, end_time=100.0, cause_code="target_specific_outage", title="t",
                            description="d", severity="warning", kind=kind)
        assert incident.minor and drop_of(incident) is None
        assert not AlertPolicy().announces(incident)
        real = incident.model_copy(update={"kind": "isp_loss"})
        assert not real.minor and drop_of(real) is not None and AlertPolicy().announces(real)
        rows = [{"kind": kind, "expected": 0}, {"kind": "isp_loss", "expected": 0}, {"kind": "isp_loss", "expected": 1}]
        assert split_incidents(rows) == ([rows[1]], 1) and minor_count(rows) == 1


def test_the_minor_rule_leaves_a_failing_line_to_the_real_rules():
    line = Line(LAN + HOPS + V4 + V6)
    for _ in range(10):
        m = line.metrics(lost=SILENT | {"six1", "six2"})
    assert minor_fault(m, ClassifierConfig()) is None


# --- one server of the line's family, half of the servers, the same loss on all ----------------------------------------

SIX = V6 + [("six3", "public", 6)]


@pytest.mark.parametrize("targets, lost, kind", [
    (HOPS + V4[:1] + SIX, {"one"}, "server_outage"),               # the only IPv4 server, everything else answers
    (HOPS + V4[:1] + V6[:1], {"one"}, "server_outage"),
    (HOPS + V4[:1] + SIX, {"one", "hop"}, "isp_outage"),           # IPv4 is gone altogether
    (V4[:1] + SIX, {"one"}, "isp_outage"),                         # no provider hop: nothing shows that IPv4 works
    (HOPS + V4[:1] + SIX, {"one", "hop", "six1", "six2", "six3"}, "isp_outage"),
    (HOPS + V4[:2], {"one"}, "server_outage"),                     # half of them, the provider's hop answers
    (HOPS + V4[:2], {"one", "hop"}, "isp_outage"),                 # ... and is dead too: the line's or the provider's
    (HOPS + V4 + [("four", "public", 4)], {"one", "two", "hop"}, "isp_outage"),
    (HOPS + V4, {"one", "hop"}, "server_outage"),                  # one of three is less than half
    (HOPS, {"hop"}, "isp_outage"),                                 # no public server at all: nothing speaks for the hop
])
async def test_whose_fault_it_is(targets, lost, kind):
    line = await Line(LAN + targets).run(20)
    await line.run(300, lost=lost)
    await line.run(30)
    assert line.kinds() == [kind]
    assert line.incidents[0].duration_seconds == pytest.approx(300, abs=8)


async def test_a_hop_that_ignores_ping_does_not_make_half_of_the_servers_the_lines_fault():
    """Silent from the start, or since a while in which all servers answered."""
    line = await Line(LAN + HOPS + V4[:2]).run(60, lost={"hop"})
    assert (await line.run(60, lost={"hop", "one"})).kinds() == ["server_outage"]
    line = await Line(LAN + HOPS + V4[:2]).run(60)
    await line.run(60, lost={"hop"})
    assert (await line.run(60, lost={"hop", "one"})).kinds() == ["server_outage"]


@pytest.mark.parametrize("servers", [2, 3])
async def test_the_same_loss_on_all_servers_is_recorded_nearly_in_full(servers):
    """An hour of 20 % loss beyond the gateway. Judged by the pooled share alone it is about 2900 s of incidents."""
    rng, line = random.Random(1), Line(LAN + HOPS + V4[:servers])
    await line.run(20)
    for _ in range(3600):
        await line.run(1, lost={t[0] for t in V4[:servers] if rng.random() < 0.2})
    await line.run(30)
    real = [i for i in line.incidents if not i.minor]
    assert sum(i.end_time - i.start_time for i in real) > 2600
    assert len(line.incidents) - len(real) <= 2


async def test_a_server_that_falls_silent_after_a_shared_loss_is_still_that_servers():
    line = await Line(LAN + HOPS + V4[:2]).run(20)
    for n in range(60):
        await line.run(1, lost={"one", "two"} if n % 10 == 0 else ())
    assert (await line.run(60, lost={"one"})).kinds() == ["server_outage"]


@pytest.mark.parametrize("servers, lost, kind", [
    (3, {"six1"}, "server_outage"),
    (2, {"six1"}, "server_outage"),                  # half is not most
    (3, {"six1", "six2"}, "ipv6_outage"),
    (1, {"six1"}, "ipv6_outage"),                    # the only one stands for IPv6
])
@pytest.mark.parametrize("shaky", [False, True], ids=["quiet before", "a few lost before"])
async def test_one_silent_ipv6_server_is_not_ipv6(servers, lost, kind, shaky):
    six = SIX[:servers]
    line = await Line(LAN + HOPS + V4 + six).run(20)
    for n in range(60):
        await line.run(1, lost={t[0] for t in six} if shaky and n % 10 == 0 else ())
    await line.run(6, lost=lost)
    assert all("IPv6" not in v.title for v in line.verdicts) or kind == "ipv6_outage"
    await line.run(60, lost=lost)
    await line.run(20)
    assert line.kinds() == [kind]
    assert line.incidents[0].title.startswith("Six1 Not Answering" if kind == "server_outage" else "IPv6 ")
