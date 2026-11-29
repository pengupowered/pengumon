"""The stand-in router of tests/ui/serve.py publishes the next hour of traffic when the hour turns, as a live one does.

test_ui_smoke.py seeds the router's traffic relative to the run's start: the newest hour published is the one two hours
back, and the router's 24-hour app counts end with it. A live router publishes another hour every hour. Seeded data that
stood still would, once the clock passes the top of an hour during a run, look like a router that missed a read: the
range then ends at the current hour, the app counts no longer fit in it ("apps not broken down"), and the traffic steps
would test a different page from the one they expect (seen 2026-11-21 in runs across 21:00 and 22:00 UTC).

So at each top of the hour the seeded traffic moves on by an hour: the hours of the last 36 (the seed's), the latest app
window and the 24-hour chain behind it. The day rows (windows that end at a midnight) stay, as a live router's would.
tests/test_ui_router_publish.py checks it against the app's own traffic summary.
"""
import sqlite3
import time


def publish_next_hour(db_path: str, now: float) -> bool:
    """Moves the router's seeded traffic one hour on; False when there is none (variants without a router)."""
    con = sqlite3.connect(db_path, timeout=30, isolation_level=None)
    try:
        con.execute("BEGIN IMMEDIATE")
        newest = con.execute("SELECT MAX(hour) FROM traffic_hourly WHERE device_id = 'router' AND client = ''").fetchone()[0]
        latest = con.execute("SELECT MAX(window_end) FROM traffic_apps WHERE device_id = 'router' AND day = ''").fetchone()[0]
        if newest is None or latest is None:
            con.execute("ROLLBACK")
            return False
        read_at = now - 300
        # (negated first: a row's next hour is taken by the row after it until that one has moved too)
        con.execute("UPDATE traffic_hourly SET hour = -(hour + 3600), read_at = ? WHERE device_id = 'router' AND hour >= ?",
                    (read_at, newest - 35 * 3600))
        con.execute("UPDATE traffic_hourly SET hour = -hour WHERE device_id = 'router' AND hour < 0")
        con.execute("UPDATE traffic_apps SET window_end = window_end + 3600, read_at = ? "
                    "WHERE device_id = 'router' AND (day = '' OR day LIKE 'window-%')", (read_at,))
        con.execute("UPDATE traffic_app_hours SET window_end = -(window_end + 3600), read_at = ? "
                    "WHERE device_id = 'router' AND window_end % 86400 = ? AND window_end > ?",
                    (read_at, latest % 86400, latest - 3 * 86400))
        con.execute("UPDATE traffic_app_hours SET window_end = -window_end WHERE device_id = 'router' AND window_end < 0")
        con.execute("COMMIT")
        return True
    finally:
        con.close()


def publish_missed_hours(db_path: str, now: float) -> int:
    """Publishes the hours the seed is behind at `now` (the newest one published is the one two hours back, as the seed has it);
    returns how many. The suite's data is seeded by the test process before the app starts, and a run that begins seconds before
    the top of an hour (scripts/test-clock.sh) is past it by the time the app is up: the first wait of keep_publishing is then for
    the hour after, and the seed would stand still for the whole run."""
    con = sqlite3.connect(db_path, timeout=30)
    try:
        newest = con.execute("SELECT MAX(hour) FROM traffic_hourly WHERE device_id = 'router' AND client = ''").fetchone()[0]
    finally:
        con.close()
    if newest is None:
        return 0
    published = 0
    while newest + 2 * 3600 < int(now // 3600) * 3600 and published < 48 and publish_next_hour(db_path, now):
        newest += 3600
        published += 1
    return published


def keep_publishing(db_path: str) -> None:
    """Publishes what the seed is behind at once, then again just after every top of the hour (serve.py starts it on a daemon
    thread)."""
    publish_missed_hours(db_path, time.time())
    while True:
        time.sleep(3600 - time.time() % 3600 + 0.5)
        publish_missed_hours(db_path, time.time())
