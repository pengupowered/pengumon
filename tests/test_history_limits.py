"""Large answers (pengumon.large_answers) on GET /api/devices/{id}/history: built a few at a time, and not kept
uncompressed for a client that does not read; and the route's rate limit."""

import asyncio
import gzip
import json
import time
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from pengumon.api import devices as devices_api
from pengumon.api.router import ROUTERS
from pengumon.config import AppConfig
from pengumon.db.repository import DatabaseRepository
from pengumon.devices.registry import DeviceRegistry
from pengumon.devices.samples import RouterHistory
from pengumon.devices.snapshots import RouterMetricsSnapshot
from pengumon.large_answers import SendAfterApp, large_answer_turn
from pengumon.main import app, security_config
from pengumon.state import LARGE_ANSWERS

from device_helpers import build_router, router_config

PATH = "/api/devices/router/history"


@pytest.fixture
async def state(tmp_path, app_state, monkeypatch):
    monkeypatch.setattr(security_config, "access_token", "")
    repo = DatabaseRepository(db_path=str(tmp_path / "h.db"))
    await repo.initialize()
    app_state.config = AppConfig(targets=[], devices=[router_config()])
    app_state.repository = repo
    app_state.devices = DeviceRegistry([build_router(repo)])
    now = time.time()
    rows = [RouterMetricsSnapshot(timestamp=now - i * 30, status="healthy", cpu_usage_pct=5.0) for i in range(3000)]

    async def snapshots(self, start_time, end_time, padding_seconds=120.0):
        return rows

    monkeypatch.setattr(RouterHistory, "get_router_snapshots_in_range", snapshots)
    return app_state


def _url(hours: float) -> str:
    now = time.time()
    return f"{PATH}?start_time={now - hours * 3600}&end_time={now}"


def _client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


class _Reader:
    """One GET straight through ASGI from a client that takes the headers and then does not read the body."""

    def __init__(self, hours: float, address: str = "192.0.2.9", headers=()):
        now = time.time()
        self.scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"}, "http_version": "1.1",
                      "method": "GET", "scheme": "http", "path": PATH, "raw_path": PATH.encode(), "root_path": "",
                      "query_string": f"start_time={now - hours * 3600}&end_time={now}".encode(),
                      "headers": [(b"host", b"test"), *headers], "client": (address, 1234), "server": ("test", 80)}
        self.read = asyncio.Event()
        self.gone = False
        self.messages = []
        self.task = asyncio.create_task(app(self.scope, self.receive, self.send))

    async def receive(self):
        if self.gone:
            return {"type": "http.disconnect"}
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(self, message):
        self.messages.append(message)
        if message["type"] == "http.response.body":
            await self.read.wait()

    async def holding(self) -> None:
        """Returns when the first piece of the body has been offered."""
        async with asyncio.timeout(5):
            while len(self.messages) < 2:
                await asyncio.sleep(0.01)


class _Tracked(bytes):
    """An answer's uncompressed body that says when it is let go of."""
    freed = 0

    def __del__(self):
        type(self).freed += 1


async def test_large_answers_are_built_a_few_at_a_time_and_the_others_wait(state, monkeypatch):
    rows, go, building, most = [], asyncio.Event(), 0, 0

    async def snapshots(self, start_time, end_time, padding_seconds=120.0):
        nonlocal building, most
        building += 1
        most = max(most, building)
        await go.wait()
        building -= 1
        return rows

    monkeypatch.setattr(RouterHistory, "get_router_snapshots_in_range", snapshots)
    async with _client() as ac:
        asked = [asyncio.create_task(ac.get(_url(48))) for _ in range(3 * LARGE_ANSWERS)]
        async with asyncio.timeout(5):
            while building < LARGE_ANSWERS:
                await asyncio.sleep(0.01)
        await asyncio.sleep(0.1)
        go.set()
        assert [r.status_code for r in await asyncio.gather(*asked)] == [200] * len(asked)  # nobody is refused
    assert most == LARGE_ANSWERS and not state.large_answers.locked()


async def test_an_answer_nobody_reads_keeps_neither_its_turn_nor_its_uncompressed_body(state, monkeypatch):
    real = devices_api._ROUTER_SNAPSHOTS
    monkeypatch.setattr(devices_api, "_ROUTER_SNAPSHOTS",
                        SimpleNamespace(dump_json=lambda rows: _Tracked(real.dump_json(rows))))
    monkeypatch.setattr(_Tracked, "freed", 0)
    readers = [_Reader(48, headers=[(b"accept-encoding", b"gzip")]) for _ in range(3 * LARGE_ANSWERS)]
    for reader in readers:  # each has its first piece offered, though none before it was read
        await reader.holding()
    assert not state.large_answers.locked()
    assert _Tracked.freed == len(readers)
    for reader in readers:
        reader.read.set()
        await reader.task
        headers = dict(reader.messages[0]["headers"])
        body = b"".join(m.get("body", b"") for m in reader.messages)
        assert headers[b"content-encoding"] == b"gzip" and int(headers[b"content-length"]) == len(body)
        assert len(json.loads(gzip.decompress(body))) == 3000


async def test_a_request_whose_client_left_while_it_waited_is_not_built(state):
    for _ in range(LARGE_ANSWERS):
        await state.large_answers.acquire()
    reader = _Reader(48)
    await asyncio.sleep(0.05)
    reader.gone = True
    for _ in range(LARGE_ANSWERS):
        state.large_answers.release()
    await reader.holding()
    assert reader.messages[0]["status"] == 503
    reader.read.set()
    await reader.task


def test_the_routes_that_can_answer_megabytes_take_a_turn():
    waiting = {"/api" + route.path.removeprefix("/api") for router in ROUTERS for route in router.routes
               if any(d.dependency is large_answer_turn for d in route.dependencies)}
    assert waiting == {"/api/history", "/api/devices/{device_id}/history", "/api/devices/{device_id}/channels/history",
                       "/api/incidents", "/api/incidents/{incident_id}/inspect", "/api/outages"}


async def test_the_last_piece_is_sent_when_the_app_has_finished_and_the_others_at_once():
    events = []

    async def inner(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"1", "more_body": True})
        await send({"type": "http.response.body", "body": b"2"})
        events.append("finished")

    async def send(message):
        events.append(message.get("body", "start"))

    await SendAfterApp(inner)({"type": "http"}, None, send)
    assert events == ["start", b"1", "finished", b"2"]


async def test_a_failed_read_gives_its_turn_back(state, monkeypatch):
    async def broken(self, start_time, end_time, padding_seconds=120.0):
        raise RuntimeError("no database")

    monkeypatch.setattr(RouterHistory, "get_router_snapshots_in_range", broken)
    async with AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test") as ac:
        for _ in range(LARGE_ANSWERS + 1):
            assert (await ac.get(_url(48))).status_code == 500


async def test_the_route_is_rate_limited_far_above_what_the_dashboard_asks(state):
    async with _client() as ac:
        codes = [(await ac.get(_url(1) + "&max_points=60")).status_code for _ in range(121)]
    assert codes[:120] == [200] * 120 and codes[120] == 429
