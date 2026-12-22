"""The cause judged again when an incident ends (engine/classifier/evidence.py): moved on clear evidence of the whole
episode, kept on a tie, stored and announced with the final cause. The rounds run as in tests/test_partial_outage.py."""

import pytest

from pengumon.db.repository import DatabaseRepository
from pengumon.engine.classifier.evidence import CARRIES, EpisodeEvidence, judge_episode
from pengumon.engine.classifier.tracker import MEASURING_STOPPED
from pengumon.engine.classifier_settings import ClassifierConfig
from pengumon.incidents.model import Incident
from pengumon.lines import GENERIC
from pengumon.models.probes import TargetStats

from test_partial_outage import HOPS, LAN, SILENT, V4, V6, Line

PATH = LAN + HOPS + V4
BEYOND = {"hop"} | SILENT
CONFIG = ClassifierConfig()


def incident(kind="isp_outage", cause="access_line_drop", severity="critical", description="d"):
    return Incident(start_time=0.0, kind=kind, cause_code=cause, title="t", description=description, severity=severity)


def episode(rounds=100, late=None, **losses):
    """The evidence of an episode, a round a second, in which each target loses `losses[id]` of 100 probes: evenly spread, or
    for the targets in `late` ({id: after}) all in a row from that second on."""
    stats = {tid: TargetStats(target_id=tid, name=tid.capitalize(), category=c, address=tid, enabled=True)
             for tid, c, _ in PATH + [("dns", "dns", 4)]}
    evidence = EpisodeEvidence()

    def lost(tid, n):
        k, after = losses.get(tid, 0), (late or {}).get(tid)
        return after <= n < after + k if after is not None else (n + 1) * k // 100 > n * k // 100
    for n in range(rounds):
        evidence.add(tuple((st, st.category, not lost(tid, n)) for tid, st in stats.items()), 10, 1000.0 + n)
        if n == 0:
            evidence.begin()
    return evidence


async def test_a_gateway_restart_first_seen_at_the_internet_ends_as_the_gateways():
    """The servers' probes go unanswered a few seconds before the gateway's: placed at the line, then judged again."""
    line = await Line(PATH).run(20)
    await line.run(4, lost=BEYOND)
    (found,) = line.incidents
    assert found.kind in ("isp_loss", "isp_outage")
    await line.run(60, lost=BEYOND | {"gw"})
    assert found.severity == "critical" and found.kind == "isp_outage"  # it stays while the incident is open
    await line.run(30)
    assert found.resolved
    assert (found.kind, found.cause_code, found.severity) == ("gateway_down", "gateway_unreachable", "critical")
    assert found.title == "Gw Not Answering" and "Judged again at the end, by what failed first." in found.description
    assert set(found.affected_targets) == BEYOND | {"gw"}


async def test_a_line_outage_stays_the_lines():
    line = await Line(PATH).run(20)
    await line.run(60, lost=BEYOND)
    await line.run(30)
    (found,) = line.incidents
    assert (found.kind, found.cause_code) == ("isp_outage", "access_line_drop") and "Judged again" not in found.description


@pytest.mark.parametrize("losses, kind, cause, becomes", [
    ({"gw": 80, "hop": 90, "one": 90, "two": 90, "three": 90}, "isp_outage", "access_line_drop", "gateway_down"),
    ({"local": 85, "gw": 90, "hop": 90, "one": 90, "two": 90, "three": 90}, "gateway_down", "gateway_unreachable",
     "local_down"),
    # the gateway lost some, clearly less than what lies beyond it
    ({"gw": 21, "hop": 80, "one": 80, "two": 80, "three": 80}, "isp_outage", "access_line_drop", None),
    # ... or is down by itself, but far from as dead as what lies beyond it
    ({"gw": 50, "hop": 100, "one": 100, "two": 100, "three": 100}, "isp_outage", "access_line_drop", None),
    # the hop it was placed at hardly lost anything: outward
    ({"gw": 5, "hop": 3, "one": 60, "two": 60, "three": 60}, "gateway_down", "gateway_unreachable", "isp_outage"),
    ({"hop": 3, "one": 60, "two": 60, "three": 60}, "isp_outage", "access_line_drop", "isp_outage"),
    # ... but not when it lost enough to be a fault itself
    ({"gw": 20, "one": 60, "two": 60, "three": 60}, "gateway_down", "gateway_unreachable", None),
    # a gateway that ignores pings while the internet answers is no reason to move
    ({"gw": 90, "hop": 20}, "isp_outage", "access_line_drop", None),
    # nor a provider hop whose loss does not carry on to the internet
    ({"hop": 90}, "gateway_down", "gateway_unreachable", None),
    ({"hop": 40, "one": 50, "two": 50, "three": 50, "dns": 40}, "dns_outage", "dns_resolver_failure", "isp_outage"),
    ({"dns": 100}, "isp_outage", "access_line_drop", None),   # never from the path to DNS
    ({}, "isp_outage", "access_line_drop", None),
])
def test_the_cause_moves_only_on_clear_evidence(losses, kind, cause, becomes):
    verdict = judge_episode(incident(kind, cause), episode(**losses), CONFIG, GENERIC)
    assert (verdict and verdict.kind) == becomes
    if verdict is not None:
        assert verdict.severity == "critical" and (verdict.kind, verdict.cause) != (kind, cause)


def test_a_warning_moves_to_the_loss_form_and_keeps_its_severity():
    lossy = {"gw": 80, "hop": 90, "one": 90, "two": 90, "three": 90}
    verdict = judge_episode(incident("isp_loss", severity="warning"), episode(**lossy), CONFIG, GENERIC)
    assert (verdict.kind, verdict.severity, verdict.status) == ("gateway_loss", "warning", "degraded")


@pytest.mark.parametrize("gateway, moves", [(18, False), (19, True)])  # 10 and 11 lost of the opening's 60; beyond it 18
def test_below_the_down_level_the_share_counts(gateway, moves):
    assert CARRIES * 18 == pytest.approx(10.8)
    losses = {"gw": gateway, "hop": 30, "one": 30, "two": 30, "three": 30}
    assert (judge_episode(incident("isp_loss", severity="warning"), episode(**losses), CONFIG, GENERIC) is not None) == moves


# The order of failing (the reviewer's sequences): (rounds, what is lost) steps after a healthy spell -> the final kind
HOME, ALL = BEYOND | {"gw"}, BEYOND | {"gw", "local"}


@pytest.mark.parametrize("steps, kind", [
    # a restart of the modem or the router, then a long relock of the line: the restart is the cause
    ([(20, HOME), (280, BEYOND)], "gateway_down"), ([(40, HOME), (240, BEYOND)], "gateway_down"),
    ([(5, HOME), (280, BEYOND)], "gateway_down"),  # down for a moment only, but first
    ([(30, HOME), (170, BEYOND)], "gateway_down"), ([(60, HOME), (300, BEYOND)], "gateway_down"),
    ([(30, ALL), (180, BEYOND)], "local_down"),
    # the same, the line gone a moment before the modem's home side is (as in the stored restarts)
    ([(4, BEYOND), (60, HOME)], "gateway_down"), ([(20, BEYOND), (170, HOME)], "gateway_down"),
    ([(14, BEYOND), (30, HOME), (200, BEYOND)], "gateway_down"), ([(5, HOME), (60, ALL)], "local_down"),
    # an outage of the line during which somebody switches the modem or the router off and on: the line stays the cause
    ([(60, BEYOND), (120, HOME), (15, BEYOND)], "isp_outage"), ([(120, BEYOND), (240, HOME), (30, BEYOND)], "isp_outage"),
    ([(30, BEYOND), (60, HOME), (5, BEYOND)], "isp_outage"), ([(90, BEYOND), (150, ALL)], "isp_outage"),
])
async def test_what_failed_first_is_the_cause(steps, kind):
    line = await Line(PATH).run(20)
    for rounds, lost in steps:
        await line.run(rounds, lost=lost)
    await line.run(30)
    (found,) = line.incidents
    assert (found.kind, found.severity) == (kind, "critical")


@pytest.mark.parametrize("light", [ALL, HOME], ids=["on the whole path (Wi-Fi)", "from the gateway on"])
async def test_an_outage_after_a_spell_of_light_loss_keeps_its_own_cause(light):
    """One probe in four lost for 80 s, then the line is out: nothing was down in the opening, which decides nothing."""
    line = await Line(PATH).run(80)
    for n in range(80):
        await line.run(1, lost=light if n % 4 == 0 else ())
    await line.run(600, lost=BEYOND)
    await line.run(30)
    assert (line.incidents[-1].kind, line.incidents[-1].severity) == ("isp_outage", "critical")


@pytest.mark.parametrize("seconds, steps, kind", [
    (10, [(1, BEYOND), (20, HOME)], "gateway_down"),   # 10 s later: together
    (10, [(3, BEYOND), (20, HOME)], "isp_outage"),     # 30 s later: a consequence, although it lost most of the opening too
    (10, [(5, HOME), (30, BEYOND)], "gateway_down"),
    (20, [(2, BEYOND), (20, HOME)], "isp_outage"),
    (60, [(2, BEYOND), (20, HOME)], "isp_outage"),
    (60, [(5, HOME), (30, BEYOND)], "gateway_down"),
])
async def test_the_order_is_read_when_the_rounds_are_far_apart_too(seconds, steps, kind):
    line = Line(PATH)
    step = line.core.step
    line.core.step = lambda m, ts, reading, testing: step(m, ts * seconds, reading, testing=testing)
    await line.run(20)
    for rounds, lost in steps:
        await line.run(rounds, lost=lost)
    await line.run(30)
    assert line.kinds() == [kind]


def test_a_latency_incident_keeps_its_cause_and_a_heavy_load_note_is_carried_over():
    lossy = episode(gw=80, hop=90, one=90, two=90, three=90)
    assert judge_episode(incident("upstream_latency", severity="warning"), lossy, CONFIG, GENERIC) is None
    note = " During heavy load (80%): download 800 Mbps."
    verdict = judge_episode(incident(description="It broke." + note), lossy, CONFIG, GENERIC)
    assert verdict.description.endswith(note)


def test_the_evidence_starts_at_the_first_lost_probe_and_ends_at_the_last():
    st = TargetStats(target_id="gw", name="Gw", category="gateway", address="a", enabled=True)
    quiet = TargetStats(target_id="q", name="Q", category="isp", address="b", enabled=True, ignores_ping=True)
    evidence = EpisodeEvidence()
    for ok in [True] * 30 + [True, False, True, False]:  # (the last window is remembered until the episode begins)
        evidence.add(((st, "gateway", ok), (quiet, "isp", False)), 10, 0.0)
    evidence.begin()
    for ok in [False] * 7 + [True] * 50:
        evidence.add(((st, "gateway", ok), (quiet, "isp", False)), 10, 1.0)
    m = evidence.metrics(15.0)
    assert m.gateway.loss_pct == 90.0 and not m.isp.measured  # 9 of the 10 from the first lost to the last
    evidence.clear()
    assert not evidence.metrics(15.0).gateway.measured


async def test_the_final_cause_is_stored_with_its_affected_targets(tmp_path):
    repo = DatabaseRepository(db_path=str(tmp_path / "p.db"))
    await repo.initialize()
    try:
        line = Line(PATH)
        line.core.tracker.repository = repo
        await line.run(20)
        await line.run(4, lost=BEYOND)
        await line.run(40, lost=BEYOND | {"gw"})
        await line.run(20)
        stored = await repo.get_incident_by_id(line.incidents[0].id)
        assert (stored.kind, stored.cause_code, stored.title, stored.resolved) == (
            "gateway_down", "gateway_unreachable", "Gw Not Answering", True)
        assert set(stored.affected_targets) == BEYOND | {"gw"}
    finally:
        await repo.close()


async def test_a_failed_write_of_the_final_cause_is_tried_again_the_next_round():
    class Busy:
        def __init__(self):
            self.calls, self.fail = [], 1

        async def create_incident(self, incident):
            return 1

        async def set_incident_load(self, *a):
            pass

        async def resolve_incident(self, incident_id, end):
            self.calls.append("resolve")

        async def update_incident_classification(self, incident_id, kind, *rest):
            if kind == "gateway_down" and self.fail:
                self.fail -= 1
                raise RuntimeError("database is locked")
            self.calls.append(kind)

    line = Line(PATH)
    line.core.tracker.repository = busy = Busy()
    await line.run(20)
    await line.run(4, lost=BEYOND)
    await line.run(40, lost=BEYOND | {"gw"})
    with pytest.raises(RuntimeError):
        await line.run(30)
    assert not line.incidents[0].resolved and line.incidents[0].kind == "isp_outage"
    await line.run(1)
    assert busy.calls[-2:] == ["gateway_down", "resolve"] and line.incidents[0].kind == "gateway_down"


async def test_measuring_that_stops_also_judges_the_cause_again():
    line = await Line(PATH).run(20)
    await line.run(4, lost=BEYOND)
    await line.run(40, lost=BEYOND | {"gw"})
    ended = await line.core.tracker.stop_measuring(line.now)
    assert ended.kind == "gateway_down" and ended.description.endswith(MEASURING_STOPPED)


async def test_a_minor_incident_that_was_all_of_ipv6_is_named_so_at_the_end():
    line = await Line(PATH + V6).run(20)
    await line.run(8, lost={"six1"})
    await line.run(60, lost={"six1", "six2"})
    await line.run(20)
    (found,) = line.incidents
    assert found.kind == "ipv6_outage" and found.minor and "IPv4 Is Fine" in found.title
