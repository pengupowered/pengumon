"""Brief losses (incidents/brief_losses.py): a loss episode waits classifier.loss_incident_after_seconds before it becomes
an incident (then from its start); one that ends sooner is stored as a brief loss, never announced. The tracker's rules
first (scripts of verdicts), then whole rounds, the traffic around them, and the counts. The latency half of the wait:
tests/test_latency_spikes.py."""

import sqlite3
from datetime import timedelta, timezone

import pytest

from pengumon.engine.classifier import ClassifierCore
from pengumon.engine.classifier.tracker import IncidentTracker, TrackerOutcome
from pengumon.engine.classifier.verdict import NOMINAL, Verdict
from pengumon.engine.classifier_settings import ClassifierConfig
from pengumon.engine.load import LineLoad
from pengumon.engine.load_settings import LineConfig
from pengumon.engine.replay import StoredLoad, replay
from pengumon.reports.brief_losses import brief_loss_words, summarize_brief_losses

from test_episode_evidence import BEYOND
from test_latency_spikes import LOSS, SLOW, T0, feed, make as make_tracker, started_at
from test_latency_spikes import Repo as SpikeRepo
from test_partial_outage import HOPS, LAN, V4, Line
from test_replay import TARGETS5, make_db, spec_for

DOWN = Verdict("isp_outage", "down", "access_line_drop", "Line or Hub Outage", "down", "critical", ("isp",))
CALM = (NOMINAL, 3, False, None)


class Repo(SpikeRepo):
    def __init__(self, fail_losses: int = 0):
        super().__init__()
        self.losses, self.fail_losses = [], fail_losses

    async def create_brief_loss(self, loss):
        if self.fail_losses:
            self.fail_losses -= 1
            raise RuntimeError("database is locked")
        self.losses.append(loss)
        return len(self.losses)


# --- the wait ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("verdict", [LOSS, DOWN], ids=["loss", "hard outage"])
async def test_loss_that_ends_within_the_wait_is_a_brief_loss_and_no_incident(verdict):
    repo = Repo()
    tracker = make_tracker(repo)
    out = await feed(tracker, [(verdict, 15, True, None), CALM])
    assert repo.incidents == [] and started_at(out) == [] and repo.spikes == []
    (loss,) = repo.losses
    assert (loss.start_time, loss.end_time, loss.kind, loss.stage) == (T0 + 1, T0 + 15, verdict.kind, "line")
    assert loss.load_pct is None and loss.burst is None  # the load is not known
    assert out[-1].brief_loss is loss and out[-1].spike is None and tracker.idle


async def test_loss_that_lasts_the_wait_is_an_incident_from_its_true_start():
    repo = Repo()
    out = await feed(make_tracker(repo), [(DOWN, 60, True, None), CALM])
    assert started_at(out) == [15]  # the round 15 s after the first with loss
    assert repo.incidents[0].start_time == T0 + 1 and repo.resolved == [(1, T0 + 60)] and repo.losses == []


async def test_setting_0_opens_at_once():
    repo = Repo()
    out = await feed(make_tracker(repo, loss_incident_after_seconds=0), [(LOSS, 4, True, None), CALM])
    assert started_at(out) == [2] and repo.incidents[0].start_time == T0 + 1 and repo.losses == []


async def test_a_run_shorter_than_the_start_rule_is_nothing():
    repo = Repo()
    await feed(make_tracker(repo), [(LOSS, 2, True, None), CALM])
    assert repo.incidents == [] and repo.losses == []


async def test_the_worst_verdict_of_the_wait_is_what_opens():
    repo = Repo()
    await feed(make_tracker(repo), [(LOSS, 5, True, None), (DOWN, 5, True, None), (LOSS, 10, True, None)])
    assert (repo.incidents[0].severity, repo.incidents[0].kind) == ("critical", "isp_outage")


async def test_a_short_healthy_spell_inside_does_not_end_the_wait():
    repo = Repo()
    out = await feed(make_tracker(repo), [(LOSS, 8, True, None), (NOMINAL, 2, False, None), (LOSS, 8, True, None)])
    assert started_at(out) == [15] and repo.incidents[0].start_time == T0 + 1


async def test_latency_that_turns_lossy_is_a_loss_episode_counted_once():
    repo = Repo()
    out = await feed(make_tracker(repo), [(SLOW, 30, False, 150.0), (LOSS, 5, True, None), CALM])
    assert started_at(out) == [] and repo.spikes == []
    assert [(x.start_time, x.end_time, x.kind) for x in repo.losses] == [(T0 + 31, T0 + 35, "isp_loss")]
    repo = Repo()
    out = await feed(make_tracker(repo), [(SLOW, 30, False, 150.0), (LOSS, 20, True, None), CALM])
    assert started_at(out) == [45]
    assert (repo.incidents[0].start_time, repo.incidents[0].kind) == (T0 + 1, "isp_loss")  # from where it all began
    assert repo.spikes == [] and repo.losses == []


async def test_slowness_after_a_short_loss_does_not_make_it_an_incident():
    repo = Repo()
    out = await feed(make_tracker(repo), [(LOSS, 4, True, None), (SLOW, 40, False, 150.0), CALM])
    assert started_at(out) == [] and len(repo.losses) == 1
    # also when latency opens at once
    repo = Repo()
    out = await feed(make_tracker(repo, latency_incident_after_seconds=0), [(LOSS, 4, True, None), (SLOW, 9, False, 150.0),
                                                                           CALM])
    assert started_at(out) == [] and len(repo.losses) == 1


async def test_a_failed_write_keeps_the_episode_for_the_next_round():
    repo = Repo(fail_losses=1)
    tracker = make_tracker(repo)
    with pytest.raises(RuntimeError):
        await feed(tracker, [(LOSS, 8, True, None), CALM])
    assert tracker.pending is not None and repo.losses == []
    out = await feed(tracker, [(NOMINAL, 1, False, None)], start=T0 + 20)
    assert out[0].brief_loss is repo.losses[0] and repo.losses[0].end_time == T0 + 8


async def test_a_pending_loss_is_stored_when_measuring_stops():
    repo = Repo()
    tracker = make_tracker(repo)
    await feed(tracker, [(DOWN, 6, True, None)])
    assert await tracker.stop_measuring(T0 + 7) is None
    assert [x.end_time for x in repo.losses] == [T0 + 6] and tracker.idle


async def test_slowness_after_the_loss_is_no_part_of_the_brief_loss():
    repo = Repo()
    out = await feed(make_tracker(repo), [(DOWN, 8, True, None), (SLOW, 100, False, 150.0), CALM])
    assert started_at(out) == [] and [(x.start_time, x.end_time) for x in repo.losses] == [(T0 + 1, T0 + 8)]


class Broken(Repo):
    """Every write fails until `works`."""

    works = False

    async def create_incident(self, incident):
        if not self.works:
            raise RuntimeError("database is locked")
        return await super().create_incident(incident)

    async def create_brief_loss(self, loss):
        if not self.works:
            raise RuntimeError("database is locked")
        return await super().create_brief_loss(loss)


@pytest.mark.parametrize("how", ["recovers", "stops measuring", "shuts down"])
async def test_an_outage_that_could_not_be_stored_in_time_is_an_incident_once_storing_works(how):
    repo = Broken()
    tracker = make_tracker(repo)
    ts, started, resolved = T0, [], []

    async def rounds(verdict, n):
        nonlocal ts
        for _ in range(n):
            ts += 1.0
            try:
                out = await tracker.observe(verdict, is_loss_or_outage=verdict.is_fault, reading=None, ts=ts)
            except RuntimeError:
                continue
            started.extend([out.started] if out.started else [])
            resolved.extend([out.resolved] if out.resolved else [])
    await rounds(DOWN, 300)
    if how == "recovers":
        await rounds(NOMINAL, 20)
        repo.works = True
        await rounds(NOMINAL, 5)
        assert [i.resolved for i in started] == [True] and resolved == started  # announced as begun and over
    else:
        repo.works = True
        if how == "stops measuring":
            await tracker.stop_measuring(ts)
        else:
            await tracker.settle_pending(TrackerOutcome())
    assert repo.losses == [] and len(repo.incidents) == 1 and tracker.active_incident is None and tracker.pending is None
    assert repo.incidents[0].start_time == T0 + 1 and repo.resolved == [(1, T0 + 300)]


async def test_a_clock_set_back_while_an_episode_waits_does_not_hide_the_outage():
    repo = Repo()
    tracker = make_tracker(repo)
    await feed(tracker, [(DOWN, 6, True, None)])
    out = await feed(tracker, [(DOWN, 600, True, None), CALM], start=T0 - 3600)
    assert started_at(out) == [0] and len(repo.incidents) == 1 and repo.losses == []
    repo = Repo()  # and for slowness
    tracker = make_tracker(repo)
    await feed(tracker, [(SLOW, 30, False, 150.0)])
    out = await feed(tracker, [(SLOW, 600, False, 150.0), CALM], start=T0 - 3600)
    assert started_at(out) == [0] and repo.spikes == []


# --- a line that keeps dropping --------------------------------------------------------------------------------------

DROP = 8  # rounds: far under the wait


async def dropping(tracker, times, every, verdict=DOWN, start=T0):
    """`times` drops of DROP rounds, one every `every` seconds. Returns when the next would begin."""
    for _ in range(times):
        await feed(tracker, [(verdict, DROP, True, None), CALM], start=start)
        start += every
    return start


@pytest.mark.parametrize("every, brief", [(30, 3), (300, 3), (600, 3), (620, 8)])
async def test_a_line_that_keeps_dropping_becomes_incidents_after_three_brief_losses(every, brief):
    """And the wait stays off as long as it goes on: the drops that opened at once count too."""
    repo = Repo()
    await dropping(make_tracker(repo), 8, every)
    assert (len(repo.losses), len(repo.incidents)) == (brief, 8 - brief)
    for k, incident in enumerate(repo.incidents, start=brief):  # each with its own true start and end
        assert (incident.start_time, repo.resolved[k - brief][1]) == (T0 + k * every + 1, T0 + k * every + DROP)


async def test_it_opens_by_the_normal_start_rule():
    repo = Repo()
    tracker = make_tracker(repo)
    at = await dropping(tracker, 3, 60)
    assert started_at(await feed(tracker, [(DOWN, 2, True, None), CALM], start=at)) == []
    assert started_at(await feed(tracker, [(DOWN, 5, True, None), CALM], start=at + 60)) == [2]


async def test_after_a_quiet_spell_the_wait_is_back():
    repo = Repo()
    tracker = make_tracker(repo)
    at = await dropping(tracker, 5, 60)
    assert (len(repo.losses), len(repo.incidents)) == (3, 2)
    await dropping(tracker, 1, 60, start=at + 1800)
    assert (len(repo.losses), len(repo.incidents)) == (4, 2)


async def test_slowness_that_turns_lossy_on_a_dropping_line_opens_at_the_third_lossy_round():
    repo = Repo()
    tracker = make_tracker(repo)
    at = await dropping(tracker, 3, 60)
    out = await feed(tracker, [(SLOW, 20, False, 150.0), (LOSS, 5, True, None), CALM], start=at)
    assert started_at(out) == [22] and repo.incidents[0].start_time == at + 1 and repo.spikes == []


async def test_a_steady_load_does_not_hide_a_line_that_keeps_dropping():
    """25 % of the capacity marks every drop as in a burst; they count all the same."""
    repo = Repo()
    tracker = IncidentTracker(ClassifierConfig(), repo, load_between=lambda start, end: LineLoad(
        LINE, lambda: [(start + 1, 250.0, 1.0)]).peak_between(start, end))
    await dropping(tracker, 6, 60)
    assert [x.burst for x in repo.losses] == [True] * 3 and len(repo.incidents) == 3


async def test_one_burst_a_day_stays_brief():
    repo = Repo()
    tracker = IncidentTracker(ClassifierConfig(), repo, load_between=lambda start, end: LineLoad(
        LINE, lambda: [(start + 1, 5.0, 24.0)]).peak_between(start, end))
    await dropping(tracker, 7, 86400)
    assert [x.burst for x in repo.losses] == [True] * 7 and repo.incidents == []


async def test_a_minor_blip_does_not_count():
    line = Line(LAN + HOPS + V4, loss_incident_after_seconds=15.0)
    for tracker in line.core.trackers:
        tracker.repository = repo = Repo() if tracker is line.core.tracker else repo
    await line.run(20)
    for _ in range(5):
        await line.run(5, lost={"one"})
        await line.run(40)
    assert [x.kind for x in repo.losses] == ["server_outage"] * 5
    for drops in range(1, 5):  # the line itself: three brief ones, then an incident
        await line.run(5, lost=BEYOND)
        await line.run(40)
        assert len(line.incidents) == (drops == 4)
    assert line.incidents[0].kind == "isp_outage"


async def test_the_setting_applies_from_the_next_round_and_0_needs_no_drops():
    repo = Repo()
    tracker = make_tracker(repo)
    at = await dropping(tracker, 3, 60)
    tracker.config = ClassifierConfig(loss_incident_after_seconds=0)
    at = await dropping(tracker, 3, 60, start=at)
    assert (len(repo.losses), len(repo.incidents)) == (3, 3)
    tracker.config = ClassifierConfig(loss_incident_after_seconds=60)  # the drops seen before still count
    at = await dropping(tracker, 1, 60, start=at)
    assert (len(repo.losses), len(repo.incidents)) == (3, 4)


async def test_a_stop_of_measuring_keeps_the_drops_and_ends_the_one_under_way_as_one():
    repo = Repo()
    tracker = make_tracker(repo)
    at = await dropping(tracker, 2, 60)
    await feed(tracker, [(DOWN, DROP, True, None)], start=at)
    await tracker.stop_measuring(at + DROP)
    await dropping(tracker, 1, 60, start=at + 120)
    assert (len(repo.losses), len(repo.incidents)) == (3, 1)


async def test_the_replay_of_a_dropping_line_sends_one_alert_and_starts_afresh_after_a_gap(tmp_path):
    begin = 1_760_000_000.0

    def drops(start):
        rows = []
        for i in range(6 * 60):
            down = i >= 30 and i % 60 < 6
            rows += [(start + i, t[0], None if down and t[1] in ("isp", "public") else 5.0) for t in TARGETS5]
        return rows

    async def run(name, rows, rates=()):
        await make_db(tmp_path / name, rows, rates)
        spec = spec_for(TARGETS5, begin, rows[-1][0], dns=())
        spec["rules"]["current"]["classifier"]["loss_incident_after_seconds"] = 15.0
        return await replay(spec, sqlite3.connect(tmp_path / name))

    result, (current, _) = await run("one.db", drops(begin))
    assert (result["current"]["brief_losses"], result["current"]["incidents"], result["current"]["alerts"]) == (3, 2, 1)
    busy = [(begin + n, 250.0, 1.0) for n in range(0, 360, 10)]  # a steady 25 % load: the same alert
    result, (current, _) = await run("busy.db", drops(begin), busy)
    assert all(x.burst for x in current.brief_losses)
    assert (result["current"]["brief_losses"], result["current"]["incidents"], result["current"]["alerts"]) == (3, 2, 1)
    result, (current, _) = await run("two.db", drops(begin) + drops(begin + 420))
    assert result["window"]["gaps"] and (len(current.brief_losses), len(current.incidents)) == (6, 4)


# --- whole rounds ----------------------------------------------------------------------------------------------------

async def test_a_real_outage_after_a_minor_one_waits_its_own_time():
    """A silent server's incident is open; the line then fails for longer than the wait: opened, from its own start."""
    line = await Line(LAN + HOPS + V4, loss_incident_after_seconds=15.0).run(20)
    await line.run(60, lost={"one"})
    assert line.kinds() == ["server_outage"]
    began = line.now
    await line.run(30, lost=BEYOND)
    assert line.kinds() == ["server_outage", "isp_outage"] and line.incidents[0].resolved
    assert began < line.incidents[1].start_time <= began + 5


async def test_a_brief_loss_is_placed_by_all_its_probes():
    """The gateway's first probes are lost a moment after the servers': the stage is the gateway's all the same."""
    line = Line(LAN + HOPS + V4, loss_incident_after_seconds=60.0)
    line.core.tracker.repository = repo = Repo()
    await line.run(20)
    await line.run(4, lost=BEYOND)
    await line.run(12, lost=BEYOND | {"gw"})
    await line.run(20)
    assert [(x.kind, x.stage) for x in repo.losses] == [("gateway_down", "gateway")] and line.incidents == []


# --- the traffic around it -----------------------------------------------------------------------------------------

LINE = LineConfig(down_mbps=1000.0, up_mbps=40.0)


@pytest.mark.parametrize("rates, load, burst", [
    ([(T0 - 5, 100.0, 1.0), (T0 + 5, 5.0, 24.0)], 60.0, True),       # an upload seen as a 10 s average
    ([(T0 - 15, 300.0, 1.0), (T0 + 5, 5.0, 1.0)], 30.0, True),       # the test's download, just before
    ([(T0 - 5, 50.0, 4.0), (T0 + 5, 5.0, 1.0)], 10.0, False),
    ([(T0 - 60, 5.0, 39.0), (T0 + 5, 5.0, 1.0)], 2.5, False),        # a burst that was over long before
    ([], None, None),
])
async def test_the_highest_load_near_it_says_whether_it_came_during_a_burst(rates, load, burst):
    live = LineLoad(LINE, rates_source=lambda: rates)
    stored = StoredLoad(rates, LineLoad(LINE))
    for source in (live, stored):  # the replay reads the same
        tracker = IncidentTracker(ClassifierConfig(), repo := Repo(), load_between=source.peak_between)
        await feed(tracker, [(LOSS, 8, True, None), CALM])
        assert (repo.losses[0].load_pct, repo.losses[0].burst) == (load, burst)


async def test_the_core_hands_the_load_to_both_trackers():
    core = ClassifierCore(ClassifierConfig(), None, load_between=LineLoad(LINE, lambda: [(T0, 5.0, 24.0)]).peak_between)
    for tracker in core.trackers:
        out = await feed(tracker, [(LOSS, 8, True, None), CALM])
        assert out[-1].brief_loss.burst is True


# --- the counts --------------------------------------------------------------------------------------------------------

def _row(ts, stage="line", burst=None, seconds=8):
    return {"id": 1, "start_time": ts, "end_time": ts + seconds, "kind": "isp_loss", "stage": stage, "load_pct": None,
            "burst": burst}


def test_the_summary_counts_by_local_day_and_stage_and_the_ones_in_a_burst():
    tz = timezone(timedelta(hours=-5))
    end = 1_793_000_000.0  # 2026-10-26 02:33 at UTC-5
    start = end - 2 * 86400
    rows = [_row(start + 60, burst=True), _row(start + 600, "isp"), _row(end - 86400, burst=False), _row(end - 60, burst=True)]
    out = summarize_brief_losses(rows, start, end, tz, 15.0)
    assert (out["count"], out["during_burst"], out["total_seconds"], out["incident_after_seconds"]) == (4, 2, 32.0, 15.0)
    assert out["by_stage"] == [{"stage": "line", "count": 3}, {"stage": "isp", "count": 1}]
    assert [d["partial"] for d in out["days"]] == [True, False, True]
    assert [(d["count"], d["during_burst"]) for d in out["days"]] == [(2, 1), (1, 0), (1, 1)]
    assert "over within 15 s" in brief_loss_words(out) and "2 of them came during" in brief_loss_words(out)
