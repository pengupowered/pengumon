"""Times that repeat: the finder (incidents/repeats.py: recurring losses told from chance), the device, the words and the
hidden ones (reports/repeats.py), GET /api/repeats, the AI pack and the MCP `incidents` tool."""

import random
import sqlite3
import time
from datetime import date
from zoneinfo import ZoneInfo

import pytest
from httpx import ASGITransport, AsyncClient

from pengumon.config import AppConfig, PrivacyConfig
from pengumon.db.clients import SeenDevice
from pengumon.devices.registry import DeviceRegistry
from pengumon.devices.traffic import Namer, hour_floor
from pengumon.incidents import repeats
from pengumon.incidents.repeats import RULES, Loss, Peaks, find_repeats, local_place, moment, standout
from pengumon.main import app
from pengumon.reports.dossier import build_dossier
from pengumon.reports import repeats as report

from device_helpers import Clock
from test_traffic_views import GAME, LAPTOP, inventory, router_device

NY = ZoneInfo("America/New_York")
TODAY = date(2026, 12, 20).toordinal()
NOW = moment(TODAY, 20 * 60, NY)
AT = 4 * 60 + 52


def losses_on(days, minute=AT, spread=1.0, seconds=20.0, seed=1):
    rng = random.Random(seed)
    return [Loss(t, t + seconds, i + 1, "line") for i, d in enumerate(sorted(days))
            for t in (moment(d, minute, NY) + rng.uniform(-spread, spread) * 60,)]


def noise(count=60, days=90, seed=7):
    rng = random.Random(seed)
    return [Loss(moment(TODAY - rng.randrange(days), rng.random() * 1440, NY), 0.0, 1000 + i, "line") for i in range(count)]


def find(losses, watched=None, peaks=None, now=NOW, tz=NY, **kw):
    every_day = set(range(local_place(now, tz)[0] - 89, local_place(now, tz)[0] + 1))
    return find_repeats(losses, now, tz, _Every(every_day if watched is None else watched), _Every(peaks or {}), **kw)


class _Every(dict):
    """The same answer for every minute asked."""

    def __init__(self, value):
        super().__init__()
        self.value = value

    def get(self, key, default=None):
        return self.value


# --- the finder ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("every, count", [(1, 9), (2, 9), (3, 8), (7, 8)])
def test_a_time_that_repeats_is_found_among_other_losses_with_its_rhythm(every, count):
    days = [TODAY - every * i for i in range(count)]
    (r,) = find(losses_on(days) + noise(40))
    assert repeats.apart(r.minute, AT) <= 2 and r.rhythm.every == every and r.rhythm.due(TODAY)
    assert r.seen == sorted(days) and r.expected[-count:] == sorted(days)
    assert report.seen_words(r) == f"Seen {len(r.seen)} of the last {len(r.expected)} expected days"


def test_the_schedule_is_kept_when_some_of_its_days_had_no_loss():
    days = [TODAY - 2 * i for i in range(14) if i not in (2, 7, 9)]
    (r,) = find(losses_on(days))
    assert r.rhythm.every == 2 and len(r.seen) == 11 and len(r.expected) == 14


@pytest.mark.parametrize("today", [date(2026, 11, 12), date(2026, 3, 20)])
def test_the_clock_change_does_not_break_it(today):
    """The hour moves in UTC, the time on the wall does not."""
    last = today.toordinal()
    now = moment(last, 20 * 60, NY)
    days = [last - 2 * i for i in range(12)]
    losses = losses_on(days)
    assert len({int(x.start % 86400) // 3600 for x in losses}) == 2   # two hours in UTC
    (r,) = find(losses, now=now)
    assert repeats.apart(r.minute, AT) <= 2 and r.rhythm.every == 2 and len(r.seen) == len(r.expected) == 12


def test_a_time_at_midnight_is_one_time():
    before = range(TODAY - 89, TODAY)   # (today's 23:59 is still to come)
    (r,) = find(losses_on([TODAY - i for i in range(1, 11)], minute=0.0, spread=2.0), watched=before)
    assert repeats.apart(r.minute, 0) <= 3 and len(r.losses) == 10


def test_a_loss_either_side_of_midnight_belongs_to_one_night():
    """Every second midnight, up to 2 minutes early or late: one rhythm, though the dates differ."""
    nights = [TODAY - 1 - 2 * i for i in range(9)]
    (r,) = find(losses_on(nights, minute=0.0, spread=2.0), watched=range(TODAY - 89, TODAY))
    assert r.rhythm.every == 2 and (len(r.seen), len(r.expected)) == (9, 9)


def test_bad_half_hours_are_no_time_of_day():
    """20 days with 5 drops each, somewhere within 40 minutes: each day's own rate near the time explains them."""
    for seed in range(20):
        rng = random.Random(seed)
        drops = [(TODAY - d, AT + rng.uniform(-20, 20)) for d in rng.sample(range(60), 20) for _ in range(5)]
        assert not find([Loss(moment(d, m, NY), 0.0, i) for i, (d, m) in enumerate(drops)])


def test_days_without_a_rhythm_are_said_as_some_days():
    (r,) = find(losses_on([TODAY - d for d in (0, 1, 4, 5, 9, 11, 12, 13)]))
    assert r.rhythm is None and report.rhythm_words(r) == "on some days" and len(r.seen) == 8


def test_three_days_are_too_few_and_one_bad_day_is_one_day():
    assert not find(losses_on([TODAY, TODAY - 2, TODAY - 4]))
    flapping = [Loss(moment(TODAY - 1, AT + i / 5, NY), 0.0, i) for i in range(40)]
    assert not find(flapping)


def test_chance_finds_nothing():
    """Losses at random times, and losses that crowd in the evening (a busy hour is no time of day), in each window."""
    found = 0
    for seed in range(120):
        rng = random.Random(seed)
        found += bool(find(noise(rng.randrange(20, 400), seed=seed)))
        evening = [Loss(moment(TODAY - rng.randrange(30), rng.gauss(20 * 60, 70), NY), 0.0, i) for i in range(rng.randrange(20, 200))]
        found += bool(find([x for x in evening if x.start < NOW]))
    assert found == 0


def test_a_pattern_that_stopped_is_not_told():
    days = [TODAY - 40 - 2 * i for i in range(15)]
    assert not find(losses_on(days))
    assert find(losses_on(days), now=moment(TODAY - 39, 20 * 60, NY))   # while it went on it was
    assert find(losses_on([TODAY - i for i in range(1, 41)]))           # one quiet day after 40 is no end


def test_a_burst_of_the_home_line_on_the_schedule_supports_it():
    """The loss came on half of the days; the burst on every second day says which days are due."""
    due = {TODAY - 2 * i for i in range(20)}
    peaks = {TODAY - i: Peaks((300.0, 35.0) if TODAY - i in due else (0.4, 0.2), (0.4, 0.2)) for i in range(40)}
    (r,) = find(losses_on([TODAY - 2 * i for i in (0, 1, 4, 5, 8, 9, 13, 16)]), peaks=peaks)
    assert r.busy is True and r.rhythm.every == 2 and len(r.seen) == 8 and len(r.expected) >= 17
    quiet = {d: Peaks((0.4, 0.2), (0.4, 0.2)) for d in peaks}
    (r,) = find(losses_on([TODAY - 2 * i for i in range(9)]), peaks=quiet)
    assert r.busy is False


# --- the device ------------------------------------------------------------------------------------------------------

MB = 10**6


@pytest.mark.parametrize("on, off, who", [
    ({"a": [330 * MB] * 9, "b": [2 * MB] * 9}, {"a": [0] * 8, "b": [2 * MB] * 8}, "a"),
    ({"a": [330 * MB] * 9}, {"a": [300 * MB] * 8}, None),                                           # as busy on the others
    ({"a": [330 * MB] * 9}, {"a": [100 * MB] * 8}, None),                                           # more, but not clearly
    ({"a": [330 * MB] * 9, "b": [300 * MB] * 9}, {"a": [0] * 8, "b": [0] * 8}, None),               # two about equally
    ({"a": [3 * MB] * 9}, {"a": [0] * 8}, None),                                                    # hardly any traffic
    ({"a": [330 * MB] * 3}, {"a": [0] * 8}, None),                                                  # too few days
    ({"a": [330 * MB] * 5 + [0] * 4}, {"a": [0] * 8}, None),                                        # only on half of them
])
def test_a_device_is_named_only_when_it_stands_out_clearly(on, off, who):
    assert standout(on, off) == who


# --- the report on a database ----------------------------------------------------------------------------------------

def seed(repo, now, tz, *, every=2, count=9, traffic=True, client=GAME, off_bytes=300_000, wan=True, device="router"):
    """`count` incidents of 20 s at 04:52, every `every` days, a WAN burst with each, and the router's traffic in that hour."""
    today = local_place(now, tz)[0]
    last = today if moment(today, AT + 10, tz) < now else today - 1
    due = [last - every * i for i in range(count)]
    con = sqlite3.connect(repo.db_path)
    con.execute("INSERT OR IGNORE INTO targets (id, key) VALUES (99, 'x')")
    for d in range(last - every * count + 1, last + 1):
        t = moment(d, AT, tz)
        con.execute("INSERT OR IGNORE INTO rollup_15m (quarter, target, n, ok) VALUES (?, 99, 900, 900)", (int(t // 900),))
        if wan:
            for m in range(-21, 4):
                high = d in due and abs(m) <= 2
                con.execute("INSERT INTO device_rollup_1m (device_id, minute, wan_rx_mbps_max, wan_tx_mbps_max) VALUES (?, ?, ?, ?)",
                            (device, int(t // 60) + m, 300.0 if high else 0.5, 35.0 if high else 0.2))
        if traffic:
            for who in (GAME, LAPTOP):
                up, down = (30 * MB, 300 * MB) if d in due and who == client else (off_bytes // 10, off_bytes)
                con.execute("INSERT INTO traffic_hourly VALUES (?, ?, ?, ?, ?, ?)", (device, hour_floor(t), who, up, down, t))
        if d in due:
            con.execute("INSERT INTO incidents (start_time, end_time, duration_seconds, cause_code, title, description, severity, "
                        "affected_targets, resolved, expected, kind) VALUES (?, ?, 20, 'access_line_drop', 't', 'd', 'critical', "
                        "'[]', 1, 0, 'isp_outage')", (t, t + 20))
    con.commit()
    con.close()
    return due


def run(repo, namer=None, now=NOW, tz=NY, wan="router"):
    return report.repeating_times(repo, tz, ("router", namer or Namer("full", inventory())), now, wan_device=wan)


async def test_the_sentence_names_the_device_that_is_busy_then(repo):
    seed(repo, NOW, NY)
    (r,) = await run(repo)
    assert (r["id"], r["time"], r["rhythm"], r["every_days"]) == ("292-2", "04:52", "every second day", 2)
    assert r["text"] == ("a short loss while a device at home (Den console) uploads and downloads heavily; probably not your "
                         "provider.")
    assert r["seen_text"] == "Seen 9 of the last 9 expected days"
    assert (r["seen_days"], r["expected_days"], len(r["incident_ids"]), r["line_busy"]) == (9, 9, 9, True)
    assert (r["device_state"], r["device"]["label"], r["device"]["download_bytes"], r["device"]["upload_bytes"]) == (
        "named", "Den console", 300 * MB, 30 * MB)


async def test_a_device_without_a_name_is_called_by_its_maker_not_its_address(repo):
    from pengumon.clients.keys import client_key, mac_suffix
    seed(repo, NOW, NY)
    tail = GAME.replace(":", "")[-4:].upper()
    text = lambda rows: rows[0]["text"].split("(")[1].split(")")[0]
    # the router does not list it now, and nothing is known of it
    assert text(await run(repo, Namer("full"))) == f"Device {tail}"
    await repo.put_seen_devices([SeenDevice(client_key(GAME), "Example Co", mac_suffix(GAME), False, NOW, NOW, "known", True,
                                            None, None, False)])
    for mode in ("full", "masked"):
        found = await run(repo, Namer(mode))
        assert text(found) == found[0]["device"]["label"] == f"Example Co {tail}"
    assert text(await run(repo, Namer("full", names={GAME: "Mesh kitchen"}))) == "Mesh kitchen"   # a name given wins
    assert "Example" not in (await run(repo, Namer("generic")))[0]["text"]


async def test_no_device_stands_out_or_none_is_known(repo):
    seed(repo, NOW, NY, off_bytes=300 * MB)
    (r,) = await run(repo)
    assert r["device"] is None and r["device_state"] == "none"
    assert r["text"] == ("a short loss while your home uses the line heavily, though no device stands out; probably not your "
                         "provider.")
    (r,) = await run(repo, wan=None)
    assert r["text"] == "a short loss. No device at home stands out; the cause is not known." and r["line_busy"] is None


async def test_without_a_router_the_time_is_found_and_no_cause_claimed(repo):
    seed(repo, NOW, NY, traffic=False, wan=False)
    (r,) = await report.repeating_times(repo, NY, None, NOW)
    assert (r["text"], r["device"], r["device_state"]) == ("a short loss. The cause is not known.", None, "unknown")


async def test_hours_of_nothing_are_no_quiet_hours(repo):
    """A router whose counters stopped stores rows of zeros: too little to name a device or to clear them all."""
    seed(repo, NOW, NY)
    con = sqlite3.connect(repo.db_path)
    hours = [h for (h,) in con.execute("SELECT DISTINCT hour FROM traffic_hourly WHERE client = ? AND down < 1000000", (GAME,))]
    con.executemany("UPDATE traffic_hourly SET up = 0, down = 0 WHERE hour = ?", [(h,) for h in hours[:-2]])
    con.commit()
    con.close()
    (r,) = await run(repo)
    assert r["device_state"] == "unknown" and r["device"] is None


async def test_brief_losses_count_and_expected_or_speed_test_losses_do_not(repo):
    due = seed(repo, NOW, NY, traffic=False, wan=False)
    con = sqlite3.connect(repo.db_path)
    con.execute("INSERT INTO brief_losses (start_time, end_time, kind, stage) SELECT start_time, end_time, kind, 'line' FROM incidents "
                "WHERE id > 4")
    con.execute("DELETE FROM incidents WHERE id > 4")
    con.commit()
    (r,) = await report.repeating_times(repo, NY, None, NOW)
    assert (len(r["incident_ids"]), r["brief_losses"], r["seen_days"]) == (4, 5, 9)
    con.executemany("INSERT INTO speed_tests (ts, provider, trigger, status, duration_s) VALUES (?, 'x', 'scheduled', 'ok', 25)",
                    [(moment(d, AT, NY) - 5,) for d in due])
    con.commit()
    assert await report.repeating_times(repo, NY, None, NOW) == []
    con.execute("DELETE FROM speed_tests")
    con.execute("DELETE FROM brief_losses")
    con.execute("UPDATE incidents SET expected = 1")
    con.commit()
    con.close()
    assert await report.repeating_times(repo, NY, None, NOW) == []


async def test_a_quiet_history_costs_no_further_read(repo, monkeypatch):
    seed(repo, NOW, NY, count=3)

    async def never(*a, **kw):
        raise AssertionError("read")
    for name in ("probed_quarters", "wan_peaks", "traffic_in_hours"):
        monkeypatch.setattr(report, name, never)
    assert await run(repo) == []


# --- hidden ----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("a, b, same", [
    ("292-2", "292-2", True), ("292-2", "300-2", True), ("292-2", "0292-0", True), ("1438-1", "2-1", True),
    ("292-2", "305-2", False), ("292-2", "292-1", False), ("292-7-0", "292-7-3", False), ("292-7-0", "292-7-0", True)])
def test_a_hidden_time_stays_hidden_until_the_pattern_changes(a, b, same):
    assert report.same_repeat(a, b) is same


async def test_hidden_ones_are_kept_in_the_database_and_capped(repo):
    assert await report.set_hidden(repo, "292-2", True) == ["292-2"]
    assert await report.set_hidden(repo, "293-2", True) == ["293-2"]    # the same time: one entry
    assert [r["hidden"] for r in report.with_hidden([{"id": "292-2"}, {"id": "700-2"}], await report.hidden_ids(repo))] == [True, False]
    for i in range(30):
        await report.set_hidden(repo, f"{i * 40}-1", True)
    assert len(await report.hidden_ids(repo)) == report.MAX_HIDDEN
    assert await report.set_hidden(repo, f"{29 * 40}-1", False) == (await report.hidden_ids(repo))
    await repo.set_meta(report.HIDDEN_META, "{broken")
    assert await report.hidden_ids(repo) == []


# --- the route -------------------------------------------------------------------------------------------------------

def _api():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def _serve(app_state, repo, privacy):
    device, _ = router_device(repo, Clock(time.time()))
    device.monitor.latest_clients = inventory()
    app_state.devices = DeviceRegistry([device])
    app_state.config = AppConfig(privacy=PrivacyConfig(client_details=privacy))
    app_state.repository = repo


async def test_the_route_hides_and_shows_and_follows_client_details(app_state, repo):
    seed(repo, time.time(), NY)
    _serve(app_state, repo, "full")
    params = {"tz": "America/New_York"}
    async with _api() as ac:
        (r,) = (await ac.get("/api/repeats", params=params)).json()["repeats"]
        assert r["hidden"] is False and "(Den console)" in r["text"] and r["time"] == "04:52"
        assert (await ac.put(f"/api/repeats/{r['id']}/hidden")).json() == {"hidden": [r["id"]]}
        assert (await ac.get("/api/repeats", params=params)).json()["repeats"][0]["hidden"] is True   # (the kept answer)
        assert (await ac.delete(f"/api/repeats/{r['id']}/hidden")).json() == {"hidden": []}
        assert (await ac.get("/api/repeats", params=params)).json()["repeats"][0]["hidden"] is False
        assert (await ac.put("/api/repeats/nonsense/hidden")).status_code == 422
        app_state.config.privacy.client_details = "masked"
        masked = (await ac.get("/api/repeats", params=params)).text
    assert "Den console" not in masked and GAME not in masked and "a device at home (Example Games" in masked


# --- the AI pack and MCP ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("level", ["full", "vague", "anonymized"])
async def test_the_ai_pack_tells_it_at_every_level(tmp_path, monkeypatch, level):
    from ai_pack_helpers import built_pack
    from pengumon.reports import contributions

    async def found(repository, tz, source, now, **kw):
        assert kw["weekdays"] is False
        return [{"time": "04:52", "rhythm": "every second day", "text": "a short loss while a device at home (game console) "
                 "downloads heavily; probably not your provider.", "seen_text": "Seen 9 of the last 9 expected days",
                 "every_days": 2, "first_at": 0, "last_at": now, "device": {"download_bytes": 300 * MB, "upload_bytes": 30 * MB}}]
    monkeypatch.setattr(contributions, "repeating_times", found)
    text = str(await built_pack(tmp_path, monkeypatch, level))
    assert "**A time that repeats**" in text and "04:52, every second day: a short loss while a device at home (game" in text
    assert "about 300 MB down and 30 MB up in that hour" in text


async def test_the_pack_reads_them_by_kind_only_and_within_its_window(repo):
    from pengumon.reports.contributions import _repeats
    now = time.time()
    seed(repo, now, NY)
    device, _ = router_device(repo, Clock(now))
    device.monitor.latest_clients = inventory()
    (r,) = await _repeats(repo, DeviceRegistry([device]), NY, now - 7 * 86400, now, now)
    assert "Den console" not in str(r) and "a device at home (game console)" in r["text"]
    assert await _repeats(repo, DeviceRegistry([device]), NY, now - 80 * 86400, now - 60 * 86400, now) == []


async def test_the_incidents_tool_lists_them(mcp_state):
    from test_mcp_tools import call
    out = await call(mcp_state, "incidents")
    assert out["repeating_times"]["found"] == [] and "chance" in out["repeating_times"]["note"]
    seed(mcp_state.repository, time.time(), NY, traffic=False, wan=False)
    mcp_state.config.general.timezone = "America/New_York"
    (r,) = (await call(mcp_state, "incidents"))["repeating_times"]["found"]
    assert (r["time"], r["rhythm"], r["seen_days"], r["expected_days"], r["device"]) == ("04:52", "every second day", 9, 9, None)


def test_the_rules_hold_the_line_they_were_measured_at():
    """The limits behind "practically no false finding" (docs/diagnosis.md has the measurement): change them with a new one."""
    assert (RULES.windows, RULES.min_days, RULES.max_chance, RULES.max_rhythm_chance) == ((14, 30, 90), 4, 0.001, 0.02)


# --- the dossier -------------------------------------------------------------------------------------------------------

async def _dossier(repo, hours=24 * 30):
    config = AppConfig.model_validate({"database": {"db_path": repo.db_path}})
    return await build_dossier(repo, config, hours, now=NOW, tz_name="America/New_York",
                               traffic=("router", Namer("generic", inventory())), wan_device="router")


@pytest.mark.parametrize("wan", [True, False])
async def test_the_dossier_sets_the_busy_repeating_outages_aside_and_keeps_a_long_one(repo, wan):
    due = seed(repo, NOW, NY, wan=wan)
    con = sqlite3.connect(repo.db_path)                 # the newest one was a real outage: five minutes
    con.execute("UPDATE incidents SET end_time = start_time + 300, duration_seconds = 300 WHERE start_time = ?",
                (moment(due[0], AT, NY),))
    con.commit()
    con.close()
    found = await _dossier(repo)
    assert found["provider_outages"] + found["repeat_outages"] == len(due)
    if not wan:                                          # nothing says the line was busy on any day
        assert found["repeat_outages"] == 0
        return
    assert found["provider_outages"] == 1 and found["repeat_outages"] == len(due) - 1
    ticket = found["formatted_markdown"].split("```text")[1]
    assert ticket.count("04:52") == 1                     # the real one, and only it, is put to the provider
    assert "a device at home (" not in found["formatted_markdown"] and "(TV)" not in found["formatted_markdown"]


async def test_the_dossier_csv_names_the_repeating_time_for_each_of_its_outages(app_state, repo):
    due = seed(repo, time.time(), NY)
    _serve(app_state, repo, "full")
    async with _api() as ac:
        text = (await ac.get("/api/incidents/dossier.csv", params={"tz": "America/New_York", "hours": 720})).text
    rows = text.strip().splitlines()[1:]
    assert rows and len(rows) <= len(due) and all(r.endswith('"04:52, every second day"') for r in rows)
    assert "Den console" not in text and GAME not in text
