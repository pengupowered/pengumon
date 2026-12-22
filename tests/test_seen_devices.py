"""The devices Pengumon has seen on the network (schema v26, clients/seen.py): storage, the tracker's rules, the
privacy of what it stores and logs. Made-up data: MACs 02:00:5E:... (private) and AC:DE:48:... (not), IPs 192.0.2.x."""

import sqlite3

from pengumon.db import migrations
from pengumon.db.clients import SeenDevice


async def test_v26_adds_the_seen_devices_table_to_a_v25_database(tmp_path, monkeypatch):
    path = str(tmp_path / "v25.db")
    full = migrations.MIGRATIONS
    monkeypatch.setattr(migrations, "MIGRATIONS", full[:25])
    monkeypatch.setattr(migrations, "LATEST_VERSION", 25)
    assert await migrations.migrate(path) == 25
    con = sqlite3.connect(path)
    assert not con.execute("SELECT name FROM sqlite_master WHERE name = 'seen_devices'").fetchall()
    con.close()

    monkeypatch.setattr(migrations, "MIGRATIONS", full[:26])
    monkeypatch.setattr(migrations, "LATEST_VERSION", 26)
    assert await migrations.migrate(path) == 26
    con = sqlite3.connect(path)
    assert [r[1] for r in con.execute("PRAGMA table_info(seen_devices)")] == [
        "key", "maker", "mac_suffix", "private", "first_seen", "last_seen", "state", "learned", "known_at",
        "alerted_at", "alert_pending"]
    con.close()
    assert await migrations.migrate(path) == 26  # runs once


async def test_seen_devices_round_trip_replace_and_delete(repo):
    assert await repo.get_seen_devices() == []
    await repo.put_seen_devices([])  # nothing to do
    a = SeenDevice("aaaaaaaaaaaa", "Example Corp", "0001", True, 100.0, 200.0, "new")
    b = SeenDevice("bbbbbbbbbbbb", None, "", False, 100.0, None, "known", learned=True, known_at=150.0,
                   alerted_at=120.0, alert_pending=True)
    await repo.put_seen_devices([a, b])
    assert sorted(await repo.get_seen_devices(), key=lambda r: r.key) == [a, b]
    a.state, a.alerted_at = "known", 300.0
    await repo.put_seen_devices([a])
    assert sorted(await repo.get_seen_devices(), key=lambda r: r.key) == [a, b]
    await repo.delete_seen_devices([])
    await repo.delete_seen_devices([a.key])
    assert await repo.get_seen_devices() == [b]


# --- the tracker (clients/seen.py) --------------------------------------------------------------------------------

import logging

import pytest

from pengumon.capabilities import Client, ClientsReading, MeshNode, MeshReading
from pengumon.clients import seen as seen_module
from pengumon.clients.alert_queue import DeviceAlertQueue
from pengumon.clients.keys import client_key
from pengumon.clients.names import ClientNames
from pengumon.clients.privacy import alert_details
from pengumon.clients.seen import BASELINE_META, NEW_UNSEEN_DAYS, SeenDevices
from pengumon.config import AppConfig
from pengumon.notify.settings import NewDeviceAlerts

PRIVATE = "02:00:5E:10:00:%02X"
PUBLIC = "AC:DE:48:00:00:%02X"
T0 = 1_800_000_000.0
HOUR, DAY = 3600.0, 86400.0


def dev(n, online=True, mac=None, vendor="Example Corp", **fields):
    """A made-up client; `n` makes its MAC (private form) and IP."""
    mac = mac or PRIVATE % n
    fields.setdefault("ip", f"192.0.2.{n}")
    fields.setdefault("label_parts", (f"host-{n}",))
    return Client(key=mac, mac=mac, vendor=vendor, online=online, **fields)


def listing(*clients):
    return ClientsReading(tuple(clients))


class RecordingQueue(DeviceAlertQueue):
    """The tracker's queue, remembering what was queued, refreshed and taken out."""

    def __init__(self):
        super().__init__()
        self.batches, self.dropped, self.refreshed = [], [], []

    def add(self, sightings):
        self.batches.append(list(sightings))
        super().add(sightings)

    def refresh(self, sighting):
        self.refreshed.append(sighting)
        super().refresh(sighting)

    def discard(self, key):
        found = super().discard(key)
        if found:
            self.dropped.append(key)
        return found


class FakeNotifier:
    """Stands in for the notifier: the tracker queues alerts and asks it to send them (it never does, here). What was
    queued is in `batches`, `refreshed` and `dropped` (the queue's record)."""

    def __init__(self, channels=True):
        self._channels = channels
        self.queue = RecordingQueue()
        self.scheduled, self.cancelled = 0, 0

    def channels(self):
        return [{"name": "ntfy"}] if self._channels else []

    def schedule_devices_new(self, queue):
        assert queue is self.queue
        self.scheduled += 1

    def cancel_devices_new(self):
        self.cancelled += 1

    batches = property(lambda self: self.queue.batches)
    dropped = property(lambda self: self.queue.dropped)
    refreshed = property(lambda self: self.queue.refreshed)

    @property
    def keys(self):
        return [s.key for batch in self.batches for s in batch]


async def tracker(repo, notifier="fake", token=False, **alerts):
    notifier = FakeNotifier() if notifier == "fake" else notifier
    config = AppConfig(alerts={"new_devices": alerts} if alerts else {})
    seen = SeenDevices(repo, notifier, config, ClientNames(), token_set=lambda: token,
                       queue=getattr(notifier, "queue", None))
    await seen.load(["router"])
    return seen, notifier


async def baseline(seen, *clients, device="router", ts=T0):
    await seen.observe(device, ts, listing(*clients), None)


def key(n, mac=None):
    return client_key(mac or PRIVATE % n)


async def test_the_first_reading_learns_every_listed_device_online_and_offline_without_an_alert(repo):
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1), dev(2, online=False))
    assert notifier.batches == []
    rows = {r.key: r for r in await repo.get_seen_devices()}
    assert set(rows) == {key(1), key(2)}
    assert all(r.state == "known" and r.learned and r.known_at is None for r in rows.values())
    assert rows[key(1)].last_seen == T0 and rows[key(2)].last_seen is None
    assert rows[key(1)].mac_suffix == "0001" and rows[key(1)].private and rows[key(1)].maker == "Example Corp"
    assert seen.baseline("router") == {"at": T0, "count": 2, "online": 1}  # 1 online, 1 offline the router remembered
    assert await repo.get_meta(BASELINE_META.format("router")) == '{"at": %s, "count": 2, "online": 1}' % T0
    # the offline one comes back later: learned, so no alert
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2)), None)
    assert notifier.batches == []


async def test_an_empty_list_or_no_reading_is_no_baseline(repo):
    seen, notifier = await tracker(repo)
    await seen.observe("router", T0, listing(), None)
    assert seen.baseline("router") is None and await repo.get_seen_devices() == []
    await baseline(seen, dev(1), ts=T0 + 60)
    assert seen.baseline("router")["at"] == T0 + 60 and notifier.batches == []


async def test_the_baseline_is_per_router_and_a_router_added_later_learns_silently_too(repo):
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1))
    await baseline(seen, dev(1), dev(7, mac=PUBLIC % 7), device="router2", ts=T0 + 60)
    assert notifier.batches == [] and seen.baseline("router2")["count"] == 1  # (dev 1 had its row already)
    assert key(7, PUBLIC % 7) in {r.key for r in await repo.get_seen_devices()}


async def test_the_baseline_survives_a_restart(repo):
    seen, _ = await tracker(repo)
    await baseline(seen, dev(1))
    again, notifier = await tracker(repo)
    assert again.baseline("router") == {"at": T0, "count": 1, "online": 1}
    await again.observe("router", T0 + 60, listing(dev(1), dev(2)), None)
    assert notifier.keys == [key(2)]  # a second baseline would have learned it silently
    assert [r.state for r in await repo.get_seen_devices() if r.key == key(2)] == ["new"]


async def test_a_baseline_stored_without_an_online_count_still_reads(repo):
    """Baselines stored before the online count was kept (and an unreadable one) load, without inventing a count."""
    await repo.set_meta(BASELINE_META.format("router"), '{"at": %s, "count": 60}' % T0)
    await repo.set_meta(BASELINE_META.format("router2"), '[1, 2]')
    seen, notifier = await tracker(repo)
    await seen.load(["router2"])
    assert seen.baseline("router") == {"at": T0, "count": 60}
    assert seen.baseline("router2") == {"at": 0.0, "count": 0}  # there, so never a second baseline
    await seen.observe("router", T0 + 60, listing(dev(1)), None)
    assert notifier.keys == [key(1)]


async def test_a_device_first_seen_after_the_baseline_alerts_once(repo):
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1))
    labels = MeshReading(nodes=(MeshNode(id="000001", label="Study"),))
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2, node="000001")), labels)
    [[sighting]] = notifier.batches
    assert sighting.key == key(2) and sighting.client.ip == "192.0.2.2" and sighting.node_label == "Study"
    assert sighting.private and sighting.first_seen == sighting.seen_at == T0 + 60 and not sighting.returning
    [row] = [r for r in await repo.get_seen_devices() if r.key == key(2)]
    assert row.state == "new" and not row.learned and row.alert_pending and row.first_seen == T0 + 60


async def test_an_offline_entry_never_seen_online_is_not_recorded_or_alerted(repo):
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1))
    await seen.observe("router", T0 + 60, listing(dev(1), dev(3, online=False)), None)
    assert notifier.batches == [] and {r.key for r in await repo.get_seen_devices()} == {key(1)}


async def test_a_private_address_is_flagged_and_alerts_like_any_device(repo):
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1))
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2), dev(3, mac=PUBLIC % 3)), None)
    flags = {s.key: s.private for s in notifier.batches[0]}
    assert flags == {key(2): True, key(3, PUBLIC % 3): False}
    rows = {r.key: r.private for r in await repo.get_seen_devices()}
    assert rows[key(2)] is True and rows[key(3, PUBLIC % 3)] is False


async def test_a_new_device_that_stays_online_does_not_alert_again(repo):
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1))
    for minute in range(1, 6):
        await seen.observe("router", T0 + minute * 60, listing(dev(1), dev(2)), None)
    await seen.observe("router", T0 + 3 * DAY, listing(dev(1), dev(2)), None)
    assert notifier.keys == [key(2)]


async def _leave_and_return(seen, gap, others=(dev(1),)):
    await seen.observe("router", T0 + 120, listing(*others, dev(2, online=False)), None)
    await seen.observe("router", T0 + 120 + gap, listing(*others, dev(2)), None)


async def test_a_new_device_that_comes_back_alerts_again_only_after_24_hours(repo):
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1))
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2)), None)
    sent_at = T0 + 60
    seen.alerts_sent([key(2)], sent_at)
    await _leave_and_return(seen, DAY - 120 - 60 - 60)  # back at sent_at + 23 h 59 min
    assert notifier.keys == [key(2)]
    await seen.observe("router", sent_at + 23 * HOUR + 59 * 60 + 30, listing(dev(1), dev(2, online=False)), None)
    await seen.observe("router", sent_at + DAY, listing(dev(1), dev(2)), None)
    assert notifier.keys == [key(2), key(2)]
    again = notifier.batches[1][0]
    assert again.returning and again.first_seen == T0 + 60 and again.seen_at == sent_at + DAY


async def test_coming_back_counts_across_routers(repo):
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1))
    await baseline(seen, dev(1), device="router2")
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2)), None)
    seen.alerts_sent([key(2)], T0 + 60)
    # in between: offline on A, online on B -- it never left
    await seen.observe("router2", T0 + 70, listing(dev(1), dev(2)), None)
    await seen.observe("router", T0 + 80, listing(dev(1), dev(2, online=False)), None)
    await seen.observe("router", T0 + 2 * DAY, listing(dev(1), dev(2, online=False)), None)
    await seen.observe("router2", T0 + 2 * DAY + 1, listing(dev(1)), None)  # offline on B too (not listed online)
    await seen.observe("router", T0 + 2 * DAY + 60, listing(dev(1), dev(2)), None)
    assert notifier.keys == [key(2), key(2)]  # exactly one return, the last


async def test_the_first_reading_after_a_start_counts_no_returns(repo):
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1))
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2)), None)
    seen.alerts_sent([key(2)], T0 + 60)
    await seen.aclose()
    again, notifier = await tracker(repo)
    await again.observe("router", T0 + 3 * DAY, listing(dev(1), dev(2)), None)  # online after the start: not a return
    assert notifier.batches == []
    await again.observe("router", T0 + 3 * DAY + 60, listing(dev(1)), None)
    await again.observe("router", T0 + 3 * DAY + 120, listing(dev(1), dev(2)), None)
    assert notifier.keys == [key(2)]


async def test_a_device_marked_known_never_alerts_again(repo):
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1))
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2)), None)
    row = await seen.mark_known(key(2), T0 + 70, None)
    assert row.state == "known" and row.known_at == T0 + 70 and not row.alert_pending
    assert notifier.dropped == [key(2)]
    await seen.observe("router", T0 + 80, listing(dev(1), dev(2, online=False)), None)
    await seen.observe("router", T0 + 3 * DAY, listing(dev(1), dev(2)), None)
    assert notifier.keys == [key(2)]
    assert seen.seen(key(2))["state"] == "known"


async def test_a_held_alert_lost_to_a_restart_is_sent_at_the_next_start_from_the_stored_row(repo):
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1))
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2)), None)  # queued, still held when the app stops
    await seen.aclose()
    assert [r.alert_pending for r in await repo.get_seen_devices() if r.key == key(2)] == [True]
    again, notifier = await tracker(repo)  # at once at the load: the device need not be online
    [[sighting]] = notifier.batches
    assert sighting.key == key(2) and sighting.first_seen == T0 + 60 and not sighting.returning
    assert sighting.stored and sighting.suffix == "0002" and sighting.client.mac is None and sighting.private
    assert sighting.client.vendor == "Example Corp" and sighting.client.ip is None and not sighting.client.label_parts
    # once it is seen online the held sighting is refreshed with the live details, not queued twice
    await again.observe("router", T0 + 660, listing(dev(1), dev(2)), None)
    assert len(notifier.batches) == 1 and [s.key for s in notifier.refreshed] == [key(2)]


async def test_a_pending_row_of_a_device_that_left_is_sent_at_load_and_pruned_after_90_days(repo):
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1))
    await seen.observe("router", T0 + 60, listing(dev(1), dev(9)), None)
    await seen.observe("router", T0 + 120, listing(dev(1)), None)  # it left; the alert was held
    await seen.aclose()
    again, notifier = await tracker(repo)
    assert notifier.keys == [key(9)]
    # a row older than 90 days goes with the prune, pending or not (a restart that never got to send it)
    await again.observe("router", T0 + 100 * DAY, listing(dev(1)), None)
    assert key(9) not in {r.key for r in await repo.get_seen_devices()}


@pytest.mark.parametrize("kwargs", [{"enabled": False}, {"notifier": FakeNotifier(channels=False)}])
async def test_pending_rows_are_not_queued_at_load_when_alerts_are_off_or_there_is_no_channel(repo, kwargs):
    seen, _ = await tracker(repo)
    await baseline(seen, dev(1))
    await seen.observe("router", T0 + 60, listing(dev(1), dev(9)), None)
    await seen.aclose()
    again, notifier = await tracker(repo, **kwargs)
    assert notifier.batches == []
    await again.aclose()
    assert [r.alert_pending for r in await repo.get_seen_devices() if r.key == key(9)] == [False]


async def test_a_failed_write_at_the_baseline_learns_nothing_and_the_next_reading_learns_everything(repo, monkeypatch):
    seen, notifier = await tracker(repo)
    real = repo.put_seen_devices
    calls = []

    async def flaky(rows, meta=None):
        calls.append(len(rows))
        if len(calls) == 1:
            raise OSError("database is locked")
        return await real(rows, meta)

    monkeypatch.setattr(repo, "put_seen_devices", flaky)
    await baseline(seen, dev(1), dev(2, online=False))  # the write fails: no rows, no marker, no memory
    assert seen.baseline("router") is None and await repo.get_seen_devices() == [] and await repo.get_meta(BASELINE_META.format("router")) is None
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2, online=False)), None)
    assert seen.baseline("router") == {"at": T0 + 60, "count": 2, "online": 1}
    again, notifier = await tracker(repo)  # a restart: nothing alerts, and the offline one is known
    await again.observe("router", T0 + 120, listing(dev(1), dev(2, online=False)), None)
    await again.observe("router", T0 + 180, listing(dev(1), dev(2)), None)
    assert notifier.batches == [] and again.baseline("router")["count"] == 2


async def test_a_failed_write_after_the_baseline_is_retried_with_the_next_reading(repo, monkeypatch):
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1))
    real = repo.put_seen_devices
    calls = []

    async def flaky(rows, meta=None):
        calls.append(len(rows))
        if len(calls) == 1:
            raise OSError("database is locked")
        return await real(rows, meta)

    monkeypatch.setattr(repo, "put_seen_devices", flaky)
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2)), None)  # alerted, but not stored
    assert notifier.keys == [key(2)] and key(2) not in {r.key for r in await repo.get_seen_devices()}
    await seen.observe("router", T0 + 120, listing(dev(1), dev(2)), None)
    assert [r.state for r in await repo.get_seen_devices() if r.key == key(2)] == ["new"] and notifier.keys == [key(2)]


async def test_at_the_cap_new_devices_of_one_reading_never_evict_each_other(repo, monkeypatch, caplog):
    monkeypatch.setattr(seen_module, "MAX_SEEN_DEVICES", 3)
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1), dev(2), dev(3, online=False))  # at the cap, all learned
    for i in range(1, 4):  # the same two strangers again and again: every reading keeps working
        await seen.observe("router", T0 + 60 * i, listing(dev(1), dev(2), dev(3, online=False), dev(4), dev(5)), None)
    assert sorted(notifier.keys) == sorted([key(4), key(5)]) and "KeyError" not in caplog.text
    # the offline learned row made room for one; no row of this reading is evicted, so the cap gives way for the other
    stored = {r.key: r for r in await repo.get_seen_devices()}
    assert set(stored) == {key(1), key(2), key(4), key(5)}
    assert all(stored[key(n)].state == "new" and stored[key(n)].alert_pending for n in (4, 5))


async def test_a_pending_new_row_is_never_evicted_even_when_every_row_is_new_or_pending(repo, monkeypatch):
    monkeypatch.setattr(seen_module, "MAX_SEEN_DEVICES", 2)
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1))
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2)), None)  # New, pending
    await seen.observe("router", T0 + 120, listing(dev(3)), None)         # one more, the others are offline now
    assert key(2) in seen._rows and seen._rows[key(2)].alert_pending and key(3) in seen._rows


async def test_a_reading_whose_every_entry_is_online_only_by_fallback_makes_no_transitions_and_no_alerts(repo):
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1))
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2)), None)
    seen.alerts_sent([key(2)], T0 + 60)
    await seen.observe("router", T0 + 70, listing(dev(1), dev(2, online=False)), None)
    unknown = ClientsReading((dev(1), dev(2), dev(3)), online_known=False)  # the router flagged nobody: all "online"
    await seen.observe("router", T0 + 3 * DAY, unknown, None)
    assert notifier.keys == [key(2)] and key(3) not in seen._rows  # no return of 2, no first sight of 3
    await seen.observe("router", T0 + 3 * DAY + 60, listing(dev(1), dev(2, online=False)), None)
    await seen.observe("router", T0 + 3 * DAY + 120, listing(dev(1), dev(2)), None)
    assert notifier.keys == [key(2), key(2)]  # a real return still alerts


async def test_a_baseline_from_a_reading_without_online_flags_learns_everything_and_alerts_nothing(repo):
    seen, notifier = await tracker(repo)
    await seen.observe("router", T0, ClientsReading((dev(1), dev(2)), online_known=False), None)
    assert notifier.batches == [] and {r.key for r in await repo.get_seen_devices()} == {key(1), key(2)}
    assert seen.baseline("router") == {"at": T0, "count": 2}  # a list that guesses who is online gives no online count
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2, online=False)), None)
    await seen.observe("router", T0 + 120, listing(dev(1), dev(2)), None)
    assert notifier.batches == []


async def test_devices_of_a_router_that_stopped_reporting_can_come_back_on_another(repo):
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1))
    await baseline(seen, dev(1), device="router2")
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2)), None)
    seen.alerts_sent([key(2)], T0 + 60)
    await seen.observe("router", T0 + 70, listing(dev(1)), None)           # offline here ...
    await seen.observe("router2", T0 + 80, listing(dev(1), dev(2)), None)  # ... online on the other one
    await seen.observe("router2", T0 + 100, listing(dev(1)), None)
    await seen.observe("router", T0 + 110, listing(dev(1), dev(2, online=False)), None)
    # router (A) says nothing for over 10 minutes (it errors or is disabled) while it last listed 2 online
    await seen.observe("router", T0 + 120, listing(dev(1), dev(2)), None)
    assert notifier.keys == [key(2)]
    await seen.observe("router2", T0 + 120 + 11 * 60 + DAY, listing(dev(1), dev(2)), None)
    assert notifier.keys == [key(2), key(2)]  # A's stale "online" no longer hides the return


async def test_forget_sources_drops_a_removed_or_disabled_router_at_once(repo):
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1))
    await baseline(seen, dev(1), device="router2")
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2)), None)
    seen.alerts_sent([key(2)], T0 + 60)
    seen.forget_sources(["router2"])
    assert "router" not in seen._online


async def test_the_prune_clock_follows_a_clock_that_steps_back(repo):
    seen, _ = await tracker(repo, enabled=False)
    await baseline(seen, dev(1))
    await seen.observe("router", T0 + 60, listing(dev(1), dev(9)), None)
    await seen.observe("router", T0 + 10 * 365 * DAY, listing(dev(1)), None)  # a bogus clock, 10 years ahead
    assert key(9) not in seen._rows
    await seen.observe("router", T0 + 2 * HOUR, listing(dev(1), dev(8)), None)  # the clock is right again
    assert seen._last_prune < T0 + 3 * HOUR


async def test_a_return_after_a_clock_step_back_is_not_blocked_by_the_future_alert_time(repo):
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1))
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2)), None)
    seen.alerts_sent([key(2)], T0 + 5 * DAY)  # stamped by a clock that was ahead
    await seen.observe("router", T0 + 120, listing(dev(1), dev(2, online=False)), None)
    await seen.observe("router", T0 + 180, listing(dev(1), dev(2)), None)
    assert notifier.keys == [key(2), key(2)]


async def test_an_alert_that_found_no_channel_is_not_stamped_as_sent(repo):
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1))
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2)), None)
    seen.alerts_dropped([key(2)])
    await seen.aclose()
    [row] = [r for r in await repo.get_seen_devices() if r.key == key(2)]
    assert row.alerted_at is None and not row.alert_pending


async def test_forget_deletes_the_row_and_the_device_alerts_as_new_only_after_it_left_and_joined_again(repo):
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1), dev(2))
    await seen.forget(key(2))
    assert key(2) not in {r.key for r in await repo.get_seen_devices()}
    assert seen.seen(key(2))["state"] == "forgotten" and not notifier.queue.holds(key(2))
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2)), None)  # still online: kept out
    assert notifier.batches == [] and seen.seen(key(2))["state"] == "forgotten"
    await seen.observe("router", T0 + 120, listing(dev(1), dev(2, online=False)), None)
    await seen.observe("router", T0 + 180, listing(dev(1), dev(2)), None)
    assert notifier.keys == [key(2)] and seen.seen(key(2))["state"] == "new"
    # forgotten while offline: the next time it is online it alerts
    await seen.mark_known(key(2), T0 + 200, None)
    await seen.observe("router", T0 + 240, listing(dev(1), dev(2, online=False)), None)
    await seen.forget(key(2))
    await seen.observe("router", T0 + 300, listing(dev(1), dev(2)), None)
    assert notifier.keys == [key(2), key(2)]


async def test_forget_refuses_a_new_device_and_an_unknown_key(repo):
    seen, _ = await tracker(repo)
    await baseline(seen, dev(1))
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2)), None)
    with pytest.raises(ValueError):
        await seen.forget(key(2))
    with pytest.raises(KeyError):
        await seen.forget("nonexistent0")
    assert key(2) in {r.key for r in await repo.get_seen_devices()}


async def test_mark_known_on_a_listed_device_without_a_row_makes_a_known_row(repo):
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1))
    with pytest.raises(KeyError):
        await seen.mark_known(key(3), T0 + 5, None)
    row = await seen.mark_known(key(3), T0 + 5, dev(3, online=False))
    assert (row.state, row.known_at, row.learned, row.last_seen, row.first_seen) == ("known", T0 + 5, False, None, T0 + 5)
    [stored] = [r for r in await repo.get_seen_devices() if r.key == key(3)]
    assert stored == row


async def test_alerts_switched_off_record_new_devices_without_queueing(repo):
    seen, notifier = await tracker(repo, enabled=False)
    await baseline(seen, dev(1))
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2)), None)
    assert notifier.batches == []
    [row] = [r for r in await repo.get_seen_devices() if r.key == key(2)]
    assert row.state == "new" and row.alerted_at is None and not row.alert_pending
    seen._config.alerts.new_devices.enabled = True
    await seen.observe("router", T0 + 120, listing(dev(1), dev(2, online=False)), None)
    await seen.observe("router", T0 + 180, listing(dev(1), dev(2)), None)  # its next return alerts
    assert notifier.keys == [key(2)] and notifier.batches[0][0].returning


async def test_no_channel_queues_nothing(repo):
    seen, notifier = await tracker(repo, notifier=FakeNotifier(channels=False))
    await baseline(seen, dev(1))
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2)), None)
    assert notifier.batches == []
    seen2, none = await tracker(repo, notifier=None)
    await seen2.observe("router", T0 + 120, listing(dev(1), dev(2, online=False)), None)  # (no notifier at all)
    assert none is None


async def test_the_cap_evicts_new_rows_first_then_learned_then_known_and_never_a_pending_or_protected_one(repo):
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1), dev(2), dev(3))  # three learned rows
    await seen.mark_known(key(2), T0 + 1, None)  # known by hand
    await seen.observe("router", T0 + 100, listing(dev(1), dev(2), dev(3, online=False), dev(4)), None)  # 4: New, pending
    assert seen._victim(set()) == key(3)  # learned and unmarked, the longest unseen (1 was seen at T0 + 100)
    seen.alerts_sent([key(4)], T0 + 100)  # sent: no longer pending, and a New row goes first
    assert seen._victim(set()) == key(4)
    assert seen._victim({key(4)}) == key(3)  # (a device of the reading in hand is never taken)
    for n in (3, 1, 4):
        await seen.mark_known(key(n), T0 + 200, None)
    assert seen._victim(set()) == key(3)  # all known: the longest unseen
    await seen.observe("router", T0 + 300, listing(dev(1), dev(2), dev(5)), None)  # 5: New, pending
    assert seen._victim({key(1), key(2)}) in (key(3), key(4)) and seen._victim(set(seen._rows) - {key(5)}) is None


async def test_a_cap_of_one_still_alerts_and_keeps_the_pending_row(repo, monkeypatch):
    monkeypatch.setattr(seen_module, "MAX_SEEN_DEVICES", 1)
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1))
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2)), None)
    assert notifier.keys == [key(2)] and key(2) in seen._rows


async def test_new_rows_unseen_for_90_days_are_pruned_and_known_rows_are_kept(repo):
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1))
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2), dev(3)), None)
    seen.alerts_sent([key(2), key(3)], T0 + 60)
    await seen.mark_known(key(3), T0 + 61, None)
    later = T0 + NEW_UNSEEN_DAYS * DAY + 1000
    await seen.observe("router", later - 10, listing(dev(1)), None)  # (prune ran at the first reading: not before an hour)
    await seen.observe("router", later + 2 * HOUR, listing(dev(1)), None)
    keys = {r.key for r in await repo.get_seen_devices()}
    assert key(2) not in keys and {key(1), key(3)} <= keys


# --- what is stored and logged ----------------------------------------------------------------------------------

def _identifiers(clients):
    found = set()
    for c in clients:
        mac = c.mac
        found |= {mac, mac.lower(), mac.replace(":", ""), mac.replace(":", "").lower(), mac.replace(":", "-"),
                  mac.replace(":", "-").lower(), c.ip, *c.label_parts}
    return found


async def _flows(seen, clients):
    """Baseline, a new device, a return, Mark as known without a name, an alert sent."""
    one, two, three = clients
    await baseline(seen, one)
    await seen.observe("router", T0 + 60, listing(one, two), None)
    seen.alerts_sent([key(2)], T0 + 60)
    await seen.observe("router", T0 + 120, listing(one, dev(2, online=False)), None)
    await seen.observe("router", T0 + 2 * DAY, listing(one, two), None)
    await seen.observe("router", T0 + 2 * DAY + 60, listing(one, two, three), None)
    await seen.mark_known(client_key(three.key), T0 + 2 * DAY + 70, three)
    await seen.aclose()


async def test_no_mac_ip_or_name_is_written_to_the_database(repo, tmp_path):
    seen, _ = await tracker(repo)
    clients = (dev(1), dev(2), dev(3, mac=PUBLIC % 3))
    await _flows(seen, clients)
    con = sqlite3.connect(str(tmp_path / "repo.db"))
    dump = "\n".join(con.iterdump())
    assert [r[0] for r in con.execute("SELECT length(mac_suffix) FROM seen_devices")] == [4, 4, 4]
    con.close()
    for identifier in _identifiers(clients):
        assert identifier not in dump, "an identifier reached the database"
    assert "seen_devices" in dump


async def test_a_name_given_at_mark_as_known_goes_to_client_names_only(repo, tmp_path):
    seen, _ = await tracker(repo)
    await baseline(seen, dev(1))
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2)), None)
    await seen._names.set(repo, PRIVATE % 2, "Test phone")
    await seen.mark_known(key(2), T0 + 70, dev(2))
    con = sqlite3.connect(str(tmp_path / "repo.db"))
    others = "\n".join(str(r) for t in ("seen_devices", "meta") for r in con.execute(f"SELECT * FROM {t}"))
    assert "Test phone" not in others and (PRIVATE % 2) not in others and "02005E" not in others
    assert con.execute("SELECT mac, name FROM client_names").fetchall() == [(PRIVATE % 2, "Test phone")]
    con.close()


async def test_no_identifier_reaches_the_logs(repo, caplog):
    caplog.set_level(logging.DEBUG)
    logging.getLogger("aiosqlite").setLevel(logging.DEBUG)
    try:
        seen, _ = await tracker(repo)
        clients = (dev(1), dev(2), dev(3, mac=PUBLIC % 3))
        await _flows(seen, clients)
    finally:
        logging.getLogger("aiosqlite").setLevel(logging.NOTSET)
    assert "devices the router knew were learned without alerts" in caplog.text  # the flows did log
    text = caplog.text
    secrets = _identifiers(clients) | {key(1), key(2), key(3, PUBLIC % 3), "Example Corp"}
    for identifier in secrets:
        assert identifier not in text, "an identifier reached the log"


# --- the monitor hook ----------------------------------------------------------------------------------------------

async def test_the_router_monitor_tells_the_tracker_after_a_client_list_read(repo):
    from device_helpers import Clock
    from test_clients import Router, make_router
    clock = Clock()
    device = make_router(Router(), clock, repository=repo)
    seen, notifier = await tracker(repo)
    device.monitor.watch_clients(seen.observe)
    await device.poll(force=True)
    assert seen.baseline("router")["count"] == 7 and notifier.batches == []
    told = []

    async def sink(*args):
        told.append(args)
    device.monitor.watch_clients(sink)
    clock.now += 10
    await device.poll(force=True)  # between client-list reads: no client list
    assert told == []
    clock.now += 100
    await device.poll(force=True)
    assert [t[0] for t in told] == ["router"]


async def test_a_failing_tracker_never_breaks_the_poll(repo):
    from device_helpers import Clock
    from test_clients import Router, make_router
    device = make_router(Router(), Clock(), repository=repo)

    async def sink(*args):
        raise RuntimeError("boom 192.0.2.99")
    device.monitor.watch_clients(sink)
    await device.poll(force=True)
    assert device.latest_snapshot is not None and len(device.monitor.latest_clients.clients) == 7


async def test_alert_details_follow_the_setting_and_the_password():
    assert alert_details("full", False) and alert_details("full", False) == "full"
    assert alert_details("masked", True) == "masked"
    assert alert_details("token", True) == "full" and alert_details("token", False) == "masked"


def test_the_asuswrt_parser_says_when_it_guessed_who_is_online():
    from pengumon.drivers.asuswrt_parse import _parse_client_list
    from test_clients import combined_body, entry
    a, b = PUBLIC % 1, PUBLIC % 2
    guessed = _parse_client_list(combined_body({a: entry(mac=a, isOnline="0"), b: entry(mac=b, isOnline="0")}))
    assert guessed.online_known is False and all(c.online for c in guessed.clients)
    flagged = _parse_client_list(combined_body({a: entry(mac=a, isOnline="1"), b: entry(mac=b, isOnline="0")}))
    assert flagged.online_known is True and [c.online for c in flagged.clients] == [True, False]


# --- what is written, and when -----------------------------------------------------------------------------------------

async def _stored_row(repo, k):
    return next(r for r in await repo.get_seen_devices() if r.key == k)


async def test_a_changed_maker_is_written_at_once_but_a_later_sighting_alone_waits_for_the_throttle(repo):
    """last_seen of an online device is stored at most every LAST_SEEN_WRITE_SECONDS (a Raspberry Pi's SD card); a changed
    maker (the router learned it) is not a sighting but a fact, so it is written now."""
    seen, _ = await tracker(repo)
    await baseline(seen, dev(1))
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2, vendor="First Maker")), None)
    first = await _stored_row(repo, key(2))
    assert (first.maker, first.last_seen) == ("First Maker", T0 + 60)

    await seen.observe("router", T0 + 120, listing(dev(1), dev(2, vendor="First Maker")), None)
    assert (await _stored_row(repo, key(2))).last_seen == T0 + 60  # seen again: kept in memory, not written yet
    assert seen.seen(key(2))["last_seen"] == T0 + 120

    await seen.observe("router", T0 + 180, listing(dev(1), dev(2, vendor="Second Maker")), None)
    changed = await _stored_row(repo, key(2))
    assert (changed.maker, changed.last_seen) == ("Second Maker", T0 + 180)  # written at once, with the sighting

    await seen.observe("router", T0 + 240, listing(dev(1), dev(2, vendor="Second Maker")), None)
    assert (await _stored_row(repo, key(2))).last_seen == T0 + 180
    await seen.observe("router", T0 + 180 + seen_module.LAST_SEEN_WRITE_SECONDS, listing(dev(1), dev(2, vendor="Second Maker")), None)
    assert (await _stored_row(repo, key(2))).last_seen == T0 + 180 + seen_module.LAST_SEEN_WRITE_SECONDS


async def test_a_listed_device_with_no_maker_never_erases_the_stored_one(repo):
    seen, _ = await tracker(repo)
    await baseline(seen, dev(1))
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2, vendor="Example Corp")), None)
    await seen.observe("router", T0 + 120, listing(dev(1), dev(2, vendor=None)), None)
    assert (await _stored_row(repo, key(2))).maker == "Example Corp"


@pytest.mark.parametrize("mac, expected", [
    ("02:00:5E:10:00:01", True), ("AC:DE:48:00:00:01", False), ("aa-bb-cc", True), ("0a:bb", True),
    (None, False), ("", False), ("zz:00:5e:10:00:01", False), ("g", False),
])
def test_a_mac_is_private_when_its_locally_administered_bit_is_set_and_anything_else_is_not(mac, expected):
    """Also for what is no MAC at all (a router that names a client by something else): not private, never an error."""
    assert seen_module._private(mac) is expected


async def test_a_device_without_a_usable_mac_is_recorded_as_not_private(repo):
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1))
    odd = Client(key="host-without-mac", mac=None, vendor="Example Corp", online=True, ip="192.0.2.77")
    await seen.observe("router", T0 + 60, listing(dev(1), odd), None)
    [[sighting]] = notifier.batches
    assert sighting.private is False
    row = await _stored_row(repo, sighting.key)
    assert row.private is False and row.mac_suffix == ""


async def test_an_alert_that_was_sent_or_dropped_is_no_longer_pending_in_the_row_or_the_queue(repo):
    seen, notifier = await tracker(repo)
    await baseline(seen, dev(1))
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2), dev(3)), None)
    assert notifier.queue.keys() == [key(2), key(3)] and notifier.scheduled == 1
    seen.alerts_sent([key(2)], T0 + 61)
    seen.alerts_dropped([key(3)])
    assert notifier.queue.keys() == []
    await seen.aclose()
    rows = {r.key: r for r in await repo.get_seen_devices()}
    assert not rows[key(2)].alert_pending and rows[key(2)].alerted_at == T0 + 61 and not rows[key(3)].alert_pending
    assert rows[key(3)].alerted_at is None
