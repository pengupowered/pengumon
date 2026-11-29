"""The router's polls wait for the probe flush and are written in its transaction (db/devices.py buffer_device_sample):
one commit for the probes and the router instead of one more for every poll. Reads of the device's readings write what
waits first, a failing flush keeps both, and a poll the database refuses cannot cost the probes their commit."""

import sqlite3
import time

import pytest

from pengumon.db.repository import DatabaseRepository
from pengumon.db.samples import DeviceSample
from pengumon.models.probes import ProbeSample


@pytest.fixture
def repo_options():
    return {"sample_flush_seconds": 3600}  # a flush only when a test asks for one


def probes(now, n=3):
    return [ProbeSample(target_id="t", timestamp=now + i, success=True, latency_ms=5.0) for i in range(n)]


def polls(now, n=3, device="r"):
    return [DeviceSample(device_id=device, ts=now + 10 * i, status="healthy", cpu_pct=10.0 + i, wan_rx_mbps=1.0 + i,
                         wan_tx_mbps=0.5) for i in range(n)]


def rows(path, table):
    with sqlite3.connect(path) as con:
        return con.execute(f"SELECT * FROM {table}").fetchall()


async def commits_during(repo, action):
    """How many transactions `action` commits on the writer, counted from its statements: each COMMIT, and each RELEASE
    of a savepoint that began its transaction (SQLite commits at once then; PRAGMA data_version cannot tell, it only
    says that something changed)."""
    db = await repo._db.writer()
    seen = []
    await db.set_trace_callback(lambda statement: seen.append(statement.split()[0].upper()))
    try:
        await action()
    finally:
        await db.set_trace_callback(None)
    commits = 0
    for word in seen:
        if word == "COMMIT" or (word == "RELEASE" and "BEGIN" not in seen[:seen.index(word)]):
            commits += 1
    return commits


async def test_a_poll_waits_in_memory_and_goes_in_the_probe_flush_transaction(repo):
    now = time.time() - 600
    await repo.insert_samples(probes(now))
    for p in polls(now):
        await repo.buffer_device_sample(p)
    assert rows(repo.db_path, "device_samples") == [] and rows(repo.db_path, "samples") == []
    assert await commits_during(repo, repo.flush_samples) == 1  # the probes and the three polls: one commit
    assert len(rows(repo.db_path, "samples")) == 3 and len(rows(repo.db_path, "device_samples")) == 3
    assert rows(repo.db_path, "device_rollup_1m") and rows(repo.db_path, "device_rollup_15m")
    assert await commits_during(repo, repo.flush_samples) == 0  # nothing waits any more


async def test_the_stored_rows_and_rollups_are_those_of_insert_device_sample(tmp_path):
    now = time.time() - 600
    results = []
    for name, buffered in (("direct", False), ("buffered", True)):
        r = DatabaseRepository(db_path=str(tmp_path / f"{name}.db"), sample_flush_seconds=3600)
        await r.initialize()
        for p in polls(now, 5) + polls(now + 100, 2, device="other"):
            await (r.buffer_device_sample if buffered else r.insert_device_sample)(p)
        await r.flush_samples()
        results.append({t: sorted(rows(r.db_path, t)) for t in ("device_samples", "device_rollup_1m", "device_rollup_15m")})
        await r.close()
    assert results[0] == results[1] and results[0]["device_samples"] and results[0]["device_rollup_15m"]


async def test_every_read_of_the_devices_readings_writes_what_waits_first(repo):
    now = time.time() - 600
    for k, read in enumerate((
        lambda: repo.get_device_samples("r", now - 1, now + 100),
        lambda: repo.get_device_pack_samples("r", now - 1, now + 100),
        lambda: repo.get_device_samples_bucketed("r", now - 1, now + 100, 60),
        lambda: repo.get_wan_rates("r", now - 1, now + 100),
        lambda: repo.get_wan_rate_percentile("r", now - 1, 0.5),
        lambda: repo.get_client_counts("r", now - 1, now + 100, 60),
        lambda: repo.get_latest_router_extras("r"),
        lambda: repo.get_stored_device_ids(),
    )):
        await repo.buffer_device_sample(DeviceSample(device_id="r", ts=now + k, status="healthy", wan_rx_mbps=1.0, wan_tx_mbps=1.0))
        before = len(rows(repo.db_path, "device_samples"))
        await read()
        assert len(rows(repo.db_path, "device_samples")) == before + 1, k


async def test_a_repeated_poll_is_ignored_and_the_other_polls_are_kept(repo):
    now = time.time() - 600
    await repo.buffer_device_sample(DeviceSample(device_id="r", ts=now, status="healthy", cpu_pct=1.0))
    await repo.buffer_device_sample(DeviceSample(device_id="r", ts=now, status="healthy", cpu_pct=2.0))
    await repo.buffer_device_sample(DeviceSample(device_id="r", ts=now + 10, status="healthy", cpu_pct=3.0))
    await repo.insert_samples(probes(now))
    await repo.flush_samples()
    assert [r[1] for r in rows(repo.db_path, "device_samples")] == [now, now + 10]


async def test_a_failing_flush_keeps_the_probes_and_the_polls_and_the_next_one_writes_both(repo, monkeypatch):
    now = time.time() - 600
    await repo.insert_samples(probes(now))
    for p in polls(now):
        await repo.buffer_device_sample(p)

    def refuse(*a, **k):
        raise sqlite3.OperationalError("disk full")

    real = repo._write_device_batch
    monkeypatch.setattr(repo, "_write_device_batch", refuse)
    with pytest.raises(sqlite3.OperationalError):
        await repo.flush_samples()
    assert rows(repo.db_path, "samples") == [] and rows(repo.db_path, "device_samples") == []  # rolled back together
    assert repo.sample_buffer_size == 3 and len(repo._device_buffer) == 3
    monkeypatch.setattr(repo, "_write_device_batch", real)
    await repo.flush_samples()
    assert len(rows(repo.db_path, "samples")) == 3 and len(rows(repo.db_path, "device_samples")) == 3
    assert repo.sample_buffer_size == 0 and repo._device_buffer == []


async def test_polls_the_database_refuses_are_dropped_and_the_probes_still_commit(repo, monkeypatch, caplog):
    now = time.time() - 600
    await repo.insert_samples(probes(now))
    for p in polls(now):
        await repo.buffer_device_sample(p)

    async def poison(db, batch):
        await db.execute("INSERT INTO device_samples (device_id, ts, status) VALUES (NULL, 1, 'x')")  # NOT NULL

    monkeypatch.setattr(repo, "_write_device_batch", poison)
    await repo.flush_samples()  # does not raise
    assert len(rows(repo.db_path, "samples")) == 3 and rows(repo.db_path, "device_samples") == []
    assert repo._device_buffer == [] and "refused" in caplog.text
    assert await commits_during(repo, repo.flush_samples) == 0


async def test_without_a_flush_interval_a_poll_is_written_at_once(tmp_path):
    repo = DatabaseRepository(db_path=str(tmp_path / "now.db"), sample_flush_seconds=0)
    await repo.initialize()
    await repo.buffer_device_sample(DeviceSample(device_id="r", ts=1.0, status="healthy"))
    assert len(rows(repo.db_path, "device_samples")) == 1
    with pytest.raises(sqlite3.IntegrityError):  # as insert_device_sample: a repeat is refused
        await repo.buffer_device_sample(DeviceSample(device_id="r", ts=1.0, status="healthy"))
    await repo.close()


async def test_polls_that_wait_longer_than_two_flush_intervals_are_written_by_the_next_poll(tmp_path):
    repo = DatabaseRepository(db_path=str(tmp_path / "age.db"), sample_flush_seconds=30)
    await repo.initialize()
    await repo.buffer_device_sample(DeviceSample(device_id="r", ts=1.0, status="healthy"))
    repo._device_buffered_at -= 61  # probing stopped: nothing flushes
    await repo.buffer_device_sample(DeviceSample(device_id="r", ts=11.0, status="healthy"))
    assert [r[1] for r in rows(repo.db_path, "device_samples")] == [1.0]  # the old one is out; the new one waits
    await repo.close()
    assert [r[1] for r in rows(repo.db_path, "device_samples")] == [1.0, 11.0]  # a stop writes what waits


async def test_a_flush_with_no_probes_waiting_still_writes_the_polls(repo):
    await repo.buffer_device_sample(DeviceSample(device_id="r", ts=1.0, status="healthy"))
    await repo.flush_samples()
    assert len(rows(repo.db_path, "device_samples")) == 1
