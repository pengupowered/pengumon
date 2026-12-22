"""reports.calls: "good for calls" from the stored rollups, the E-model behind it and the targets it reads."""

import random
import sqlite3
from types import SimpleNamespace

import pytest

from pengumon.models.probes import ProbeSample
from pengumon.reports.calls import GOOD_R, call_quality, internet_targets, mos_of, r_factor

START = 1_760_000_400.0  # a whole quarter hour
assert START % 900 == 0


def target(tid, address="192.0.2.1", category="public", **extra):
    return SimpleNamespace(id=tid, address=address, category=category, **extra)


def cfg(*targets):
    return SimpleNamespace(targets=list(targets))


THREE = cfg(target("a"), target("b"), target("c"))


async def probes(repo, seconds, make, ids=("a", "b", "c")):
    """One probe a second for `seconds` s: make(target, second) -> (ok, latency_ms)."""
    batch = []
    for s in range(seconds):
        for t in ids:
            ok, ms = make(t, s)
            batch.append(ProbeSample(target_id=t, timestamp=START + s + 0.2, success=ok,
                                     latency_ms=ms if ok else None, jitter_ms=1.0 if ok else None))
    await repo.insert_samples(batch)
    await repo.flush_samples()


def test_the_rating_falls_with_delay_and_loss():
    assert r_factor(20, 1, 0) == pytest.approx(93.2 - 0.024 * 32)
    assert r_factor(20, 1, 1) == pytest.approx(r_factor(20, 1, 0) - 95 / 26.1)
    assert r_factor(400, 0, 0) == pytest.approx(93.2 - 0.024 * 220 - 0.11 * (220 - 177.3))
    assert r_factor(20, 1, 10) < GOOD_R < r_factor(20, 1, 3)
    assert r_factor(20, 1, 100) < 20
    assert (mos_of(0), round(mos_of(93.2), 2)) == (1.0, 4.41)


def test_the_internet_stage_is_the_public_ipv4_servers_that_answer_ping():
    config = cfg(target("a"), target("b"), target("six", "2001:db8::1"), target("name6", "x.example", family=6),
                 target("web", probe="http"), target("hop", category="isp"), target("off", enabled=False))
    assert internet_targets(config) == ["a", "b"]
    assert internet_targets(config, ignoring={"a"}) == ["b"]
    assert internet_targets(cfg(target("six", "2001:db8::1"))) == ["six"]  # IPv6 only: that is the line
    assert internet_targets(cfg(target("web", probe="http"))) == ["web"]
    assert internet_targets(cfg(target("hop", category="isp"))) == []


async def test_nothing_measured_is_not_good(repo):
    out = await call_quality(repo, THREE, START, START + 3600)
    assert out == {"good_pct": None, "mos": None, "measured_minutes": 0, "good_minutes": 0, "threshold_r": 70.0}


async def test_an_outage_of_three_minutes_in_an_hour(repo):
    await probes(repo, 3600, lambda t, s: (not 1200 <= s < 1380, 12.0))
    out = await call_quality(repo, THREE, START, START + 3600)
    assert (out["measured_minutes"], out["good_minutes"], out["good_pct"]) == (60, 57, 95.0)
    assert 4.0 < out["mos"] < 4.4


async def test_hours_without_data_are_left_out(repo):
    await probes(repo, 900, lambda t, s: (True, 12.0))
    out = await call_quality(repo, THREE, START, START + 30 * 86400)
    assert (out["measured_minutes"], out["good_pct"]) == (15, 100.0)


async def test_one_silent_server_of_three_does_not_make_a_call_bad_but_two_do(repo):
    await probes(repo, 900, lambda t, s: (not (t == "a" or (t == "b" and s >= 600)), 12.0))
    out = await call_quality(repo, THREE, START, START + 900)
    assert (out["measured_minutes"], out["good_minutes"]) == (15, 10)


async def test_the_shortcut_for_quiet_quarters_agrees_with_every_minute(repo):
    """A quarter hour with nothing off is taken whole; the result must be what rating each minute gives."""
    rng = random.Random(7)
    bad = {m for m in range(8 * 60) if rng.random() < 0.02}
    slow = {m for m in range(8 * 60) if rng.random() < 0.02}
    sent = {}

    def make(t, s):
        ok = not (s // 60 in bad and rng.random() < 0.3) and rng.random() > 0.001
        ms = 900.0 if s // 60 in slow else 12.0
        sent.setdefault((s // 60, t), []).append((ok, ms))
        return ok, ms

    await probes(repo, 8 * 3600, make)
    expected = 0
    for minute in range(8 * 60):
        figures = []
        for t in "abc":
            got = sent[(minute, t)]
            answered = [ms for ok, ms in got if ok]
            figures.append((sum(answered) / len(answered), 100.0 * (len(got) - len(answered)) / len(got)))
        lat, loss = (sorted(f[i] for f in figures)[1] for i in (0, 1))
        expected += r_factor(lat, 1.0, loss) >= GOOD_R
    out = await call_quality(repo, THREE, START, START + 8 * 3600)
    assert 0 < 480 - expected < 40
    assert (out["measured_minutes"], out["good_minutes"]) == (480, expected)


async def test_past_the_per_minute_rollups_the_quarter_hours_answer(repo):
    await probes(repo, 3600, lambda t, s: (not s < 450, 12.0))
    with sqlite3.connect(repo.db_path) as db:
        db.execute("DELETE FROM rollup_1m")
    out = await call_quality(repo, THREE, START, START + 3600)
    assert (out["measured_minutes"], out["good_minutes"], out["good_pct"]) == (60, 45, 75.0)


async def test_a_hop_removed_from_the_path_or_ignoring_ping_is_not_read(repo):
    await probes(repo, 900, lambda t, s: (t != "c", 12.0), ids=("a", "c"))
    both = cfg(target("a"), target("c"))
    assert (await call_quality(repo, cfg(target("c")), START, START + 900))["good_pct"] == 0.0
    assert (await call_quality(repo, both, START, START + 900, ignoring={"c"}))["good_pct"] == 100.0
    repo.hidden_targets = {"c"}
    assert (await call_quality(repo, cfg(target("c")), START, START + 900))["good_pct"] is None


async def test_an_outage_probed_more_rarely_than_the_interval_now_is_not_dropped(repo):
    """History from a longer probe interval: its minutes hold few probes, and must still count."""
    await repo.insert_samples([ProbeSample(target_id=t, timestamp=START + s, success=not s < 300,
                                           latency_ms=None if s < 300 else 12.0)
                               for s in range(0, 900, 20) for t in "abc"])
    await repo.flush_samples()
    out = await call_quality(repo, THREE, START, START + 900)
    assert (out["measured_minutes"], out["good_minutes"]) == (15, 10)
