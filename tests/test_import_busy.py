"""Imports (the Settings page's and the path editor's) are read in a thread, one at a time: PyYAML takes seconds for a
full size file, which on the event loop stopped the probes and the dashboard."""

import asyncio
import threading

import pytest
from httpx import ASGITransport, AsyncClient

from pengumon import yamlsafe
from pengumon.api import path as path_api
from pengumon.engine.path import PathManager
from pengumon.engine.prober import NetworkProber
from pengumon.main import app, security_config

from icmp_fakes import FakeBackend
from settings_helpers import make_manager

SETTINGS = ("/api/settings/import", b"pengumon_export: 1\nline:\n  down_mbps: 100\n")
PATH = ("/api/path/import", b"targets:\n  - {id: a, name: A, address: 192.0.2.1}\n")


@pytest.fixture
async def client(tmp_path, app_state, monkeypatch):
    monkeypatch.setattr(security_config, "access_token", "")
    manager, _ = await make_manager(tmp_path, "")
    prober = NetworkProber(backend=FakeBackend())
    path = PathManager(manager.config, manager.repository, prober)
    await path.load()
    app_state.config, app_state.repository, app_state.prober = manager.config, manager.repository, prober
    app_state.settings, app_state.secret_store, app_state.path = manager, manager.secrets, path
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac


class _Slow:
    """load_plain that waits until released, and notes the thread it ran in."""

    def __init__(self):
        self.started, self.release, self.threads = threading.Event(), threading.Event(), []
        self.real = yamlsafe.load_plain

    def __call__(self, text, what="path file"):
        self.threads.append(threading.get_ident())
        self.started.set()
        self.release.wait(5)  # (bounded: a parse on the event loop must fail this test, not hang it)
        return self.real(text, what)


@pytest.mark.parametrize("first, second", [(SETTINGS, PATH), (PATH, SETTINGS), (SETTINGS, SETTINGS), (PATH, PATH)])
async def test_one_import_is_read_at_a_time_off_the_event_loop(client, monkeypatch, first, second):
    slow = _Slow()
    monkeypatch.setattr(yamlsafe, "load_plain", slow)
    monkeypatch.setattr(path_api, "load_plain", slow)
    running = asyncio.create_task(client.post(first[0], content=first[1]))
    assert await asyncio.to_thread(slow.started.wait, 5)
    assert not running.done()  # the loop runs on while the file is read
    busy = await client.post(second[0], content=second[1])
    assert busy.status_code == 429 and busy.headers["retry-after"] == "5", busy.text
    assert busy.json()["detail"] == yamlsafe.IMPORT_BUSY
    slow.release.set()
    done = await running
    assert done.status_code == 200, done.text
    assert slow.threads and threading.get_ident() not in slow.threads
    assert (await client.post(second[0], content=second[1])).status_code == 200  # the turn was given back


async def test_a_refused_file_gives_the_turn_back(client):
    assert (await client.post(SETTINGS[0], content=b"a: [")).status_code == 422
    assert (await client.post(PATH[0], content=b"targets: [")).status_code == 422
    assert (await client.post(SETTINGS[0], content=SETTINGS[1])).status_code == 200


async def test_a_cancelled_request_keeps_the_turn_until_its_thread_is_done():
    started, release = threading.Event(), threading.Event()

    def read():
        started.set()
        release.wait(5)

    task = asyncio.create_task(yamlsafe.read_one_at_a_time(read))
    assert await asyncio.to_thread(started.wait, 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    with pytest.raises(yamlsafe.ImportBusy):
        await yamlsafe.read_one_at_a_time(lambda: None)
    release.set()
    for _ in range(500):
        if not yamlsafe._reading.locked():
            break
        await asyncio.sleep(0.01)
    assert await yamlsafe.read_one_at_a_time(lambda: 1) == 1
