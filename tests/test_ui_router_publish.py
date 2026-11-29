"""The browser runs' stand-in router publishes the next hour when the hour turns (tests/ui/router_publish.py).

Without it, a run that passed the top of an hour showed a router that had missed a read: the range moved to the current
hour and the device's app line said "apps not broken down" (seen 2026-11-21 in runs across 21:00 and 22:00 UTC). These
checks seed the browser runs' traffic (test_ui_smoke.seed_router_traffic), let the clock pass the hour, and compare the
app's own traffic summary with the one at the start: after the stand-in publishes, it is the same page an hour on.
"""
import asyncio
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from pengumon.db.repository import DatabaseRepository
from pengumon.devices import traffic

from test_ui_smoke import seed_router_traffic

sys.path.insert(0, str(Path(__file__).resolve().parent / "ui"))
from router_publish import publish_missed_hours, publish_next_hour  # noqa: E402

DESK_PC = "AA:AA:AA:00:00:01"
HOUR = 3600


def utc(text: str) -> float:
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp()


async def seeded(db: str, now: float) -> DatabaseRepository:
    repo = DatabaseRepository(db_path=db)
    await repo.initialize()
    await seed_router_traffic(repo, now)
    return repo


async def page(repo, now: float, **kw) -> dict:
    """What the Internet use card shows (the parts the browser steps check)."""
    body = await traffic.summary(repo, "router", 24, traffic.Namer("full"), now=now, tz=timezone.utc, **kw)
    desk = next(c for c in body["clients"] if c.get("mac") == DESK_PC)
    return {"end": body["wan"][-1]["hour"] + HOUR, "points": len(body["wan"]),
            "stored": sum(h["down"] is not None for h in body["wan"]), "hint": desk["traffic_hint"],
            "desk_apps": desk["apps"], "apps": body["apps"], "covered": body["apps_covered"]["hours"]}


async def windows(repo, now: float):
    """Every stored app window of the last 40 days: (client, window end), as the summaries find them."""
    return sorted((c, w) for c, w, _ in await repo.get_traffic_app_windows("router", now - 40 * 86400, now + 86400))


def day_rows(db: str):
    with sqlite3.connect(db) as con:
        return con.execute("SELECT client, day, window_end, apps FROM traffic_apps "
                           "WHERE day != '' AND day NOT LIKE 'window-%' ORDER BY client, day").fetchall()


# minutes before the top of an hour, as a run that then passes it starts: an ordinary hour, the hour before UTC midnight,
# and the hour whose 24-hour windows end at a midnight (02:00: the newest window then ends at 00:00, as the day rows do)
STARTS = ["2026-11-16 10:57:00", "2026-11-16 23:57:00", "2026-11-17 01:57:00"]


@pytest.mark.parametrize("start", STARTS)
def test_without_publishing_the_hour_turn_looks_like_a_missed_read(tmp_path, start):
    """Why the stand-in publishes: seeded data that stands still loses the app line once the hour turns."""
    async def run():
        t0 = utc(start)
        repo = await seeded(str(tmp_path / "p.db"), t0)
        try:
            before, after = await page(repo, t0), await page(repo, t0 + 300)
        finally:
            await repo.close()
        assert before["hint"] == "Sony PlayStation"
        assert after["end"] == before["end"] + 2 * HOUR  # the range jumped to the current hour
        assert after["hint"] is None  # the card's "apps not broken down"
    asyncio.run(run())


@pytest.mark.parametrize("start", STARTS)
def test_after_the_hour_turns_the_published_page_is_the_same_an_hour_on(tmp_path, start):
    async def run():
        t0 = utc(start)
        db = str(tmp_path / "p.db")
        repo = await seeded(db, t0)
        try:
            before, days = await page(repo, t0), day_rows(db)
            week_before, stored_before = await page(repo, t0, days=7), await windows(repo, t0)
            t1 = t0 + 300  # five minutes on: past the top of the hour
            assert publish_next_hour(db, t1)
            after, week_after, stored_after = await page(repo, t1), await page(repo, t1, days=7), await windows(repo, t1)
        finally:
            await repo.close()
        assert after["end"] == before["end"] + HOUR
        assert {k: v for k, v in after.items() if k != "end"} == {k: v for k, v in before.items() if k != "end"}
        assert after["hint"] == "Sony PlayStation" and after["points"] == 24 and after["stored"] == 24
        assert day_rows(db) == days  # the whole days stay where they are
        # every other stored window moved on by an hour, none left behind where it was (the hourly list included)
        # (the chain of 24-hour windows ends at the hour the newest one does; at 02:00 that is a midnight, so the chain
        # and the day rows share their ends, and the chain moves on while the day rows stay)
        midnights = {(c, w) for c, _, w, _ in days}
        chain = {(c, w) for c, w in stored_before if w % 86400 == before["end"] % 86400}
        moved = {(c, w + HOUR) for c, w in stored_before if (c, w) in chain or (c, w) not in midnights}
        assert stored_after == sorted(midnights | moved)
        # the 7-day range: the same 36 stored hours and the same apps, an hour on
        assert (week_after["stored"], week_after["apps"]) == (week_before["stored"], week_before["apps"]) == (36, week_before["apps"])
    asyncio.run(run())


def test_nothing_to_publish_without_a_router(tmp_path):
    async def run():
        repo = DatabaseRepository(db_path=str(tmp_path / "p.db"))
        await repo.initialize()
        await repo.close()
    asyncio.run(run())
    assert publish_next_hour(str(tmp_path / "p.db"), utc(STARTS[0])) is False


@pytest.mark.parametrize("start", STARTS)
def test_an_app_that_starts_after_the_hour_turned_publishes_the_hour_at_once(tmp_path, start):
    """The test process seeds, the app starts some seconds later: a run begun just before the top of an hour is past it by then,
    and the stand-in's first wait would be for the hour after (the card then showed a router that had missed a read)."""
    async def run():
        t0 = utc(start) + 170  # seeded 10 s before the top of the hour
        db = str(tmp_path / "p.db")
        repo = await seeded(db, t0)
        try:
            before = await page(repo, t0)
            assert publish_missed_hours(db, t0 + 5) == 0  # still in the hour it was seeded in
            assert publish_missed_hours(db, t0 + 30) == 1  # the app is up 20 s past the top of the hour
            assert publish_missed_hours(db, t0 + 31) == 0  # (and once only)
            after = await page(repo, t0 + 30)
        finally:
            await repo.close()
        assert after["end"] == before["end"] + HOUR
        assert {k: v for k, v in after.items() if k != "end"} == {k: v for k, v in before.items() if k != "end"}
        assert after["hint"] == "Sony PlayStation" and after["stored"] == 24
    asyncio.run(run())
