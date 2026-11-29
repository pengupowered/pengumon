"""The new-device routes (api/clients.py): `seen` and `new_devices` in the client list, Mark as known and Forget, who may
call them, and what /api/notifications tells the alerts dialog. Made-up data (MACs 02:00:5E:..., IPs 192.0.2.x)."""

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

import pengumon.clients.keys
from pengumon import secrets as secrets_module
from pengumon import security
from pengumon.capabilities import Client, ClientsReading
from pengumon.clients.keys import client_key
from pengumon.clients.seen import SeenDevices
from pengumon.clients.settings import PrivacyConfig
from pengumon.config import AppConfig
from pengumon.devices.registry import DeviceRegistry
from pengumon.main import app, security_config

from device_helpers import Clock, build_modem
from test_clients import TOKEN, Router, make_router

MAC = "02:00:5E:10:00:%02X"
T0 = 1_800_000_000.0
BODY = {"name": "Test speaker"}


@pytest.fixture(autouse=True)
def _guards(monkeypatch, app_state):
    monkeypatch.setattr(security_config, "access_token", "")
    monkeypatch.setattr(security_config, "allowed_hosts", [])
    monkeypatch.setattr(security_config, "allowed_origins", [])
    monkeypatch.setattr(secrets_module, "SECRETS_PATH", "/nonexistent/secrets.json")
    security.reset_rate_limits()
    yield
    security.reset_rate_limits()


def api():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def dev(n, online=True):
    return Client(key=MAC % n, mac=MAC % n, vendor="Example Corp", ip=f"192.0.2.{n}", label_parts=(f"host-{n}",),
                  online=online)


def key(n):
    return client_key(MAC % n)


async def state_with_new_device(app_state, repo, privacy="full", tracker=True):
    """A router whose baseline held devices 1 and 2 (2 offline), and on whose next list device 3 is New."""
    router = make_router(Router(), Clock(), repository=repo)
    modem = build_modem(password="pw", client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500))))
    app_state.devices = DeviceRegistry([modem, router])
    app_state.config = AppConfig(privacy=PrivacyConfig(client_details=privacy))
    app_state.repository = repo
    seen = None
    if tracker:
        seen = SeenDevices(repo, None, app_state.config, app_state.client_names, token_set=lambda: False)
        await seen.load(["router"])
        app_state.seen_devices = seen
        router.monitor.watch_clients(seen.observe)
    await router.monitor.take_clients(T0, ClientsReading((dev(1), dev(2, online=False))), None)
    await router.monitor.take_clients(T0 + 60, ClientsReading((dev(1), dev(2), dev(3))), None)
    return seen


async def stored_state(repo, n):
    return [r.state for r in await repo.get_seen_devices() if r.key == key(n)]


async def test_the_clients_answer_carries_seen_and_new_devices(app_state, repo):
    await state_with_new_device(app_state, repo, privacy="masked")
    async with api() as ac:
        body = (await ac.get("/api/devices/router/clients")).json()
    seen = {c["key"]: c["seen"] for c in body["clients"]}
    assert seen[key(3)]["state"] == "new" and seen[key(3)]["first_seen"] == T0 + 60 and not seen[key(3)]["learned"]
    assert seen[key(1)]["state"] == "known" and seen[key(1)]["learned"] and seen[key(1)]["private_address"] is True
    assert body["new_devices"] == {"new": 1, "baseline": {"at": T0, "count": 2, "online": 1}}
    assert body["privacy"]["applied"] == "masked"  # the same in every mode, with no identifier in it


async def test_the_clients_answer_has_nulls_without_a_tracker(app_state, repo):
    await state_with_new_device(app_state, repo, tracker=False)
    async with api() as ac:
        body = (await ac.get("/api/devices/router/clients")).json()
    assert body["new_devices"] is None and all(c["seen"] is None for c in body["clients"])


async def test_mark_known_with_a_name_names_the_device_and_marks_it(app_state, repo):
    seen = await state_with_new_device(app_state, repo)
    async with api() as ac:
        res = await ac.post(f"/api/devices/router/clients/{key(3)}/known", json=BODY)
        after = (await ac.get("/api/devices/router/clients")).json()
    body = res.json()
    assert res.status_code == 200 and body["key"] == key(3) and body["seen"]["state"] == "known"
    assert body["label"] == "Test speaker" and body["router_label"] == "host-3"
    assert await stored_state(repo, 3) == ["known"] and await repo.get_client_names() == {MAC % 3: "Test speaker"}
    assert after["new_devices"]["new"] == 0 and seen.seen(key(3))["state"] == "known"


async def test_mark_known_without_a_name_keeps_the_name_it_has(app_state, repo):
    await state_with_new_device(app_state, repo)
    await app_state.client_names.set(repo, MAC % 3, "Old name")
    async with api() as ac:
        for body in ({}, {"name": ""}, {"name": None}):
            await ac.delete(f"/api/devices/router/clients/{key(3)}/known")  # (a no-op the first time: it is New)
            res = await ac.post(f"/api/devices/router/clients/{key(3)}/known", json=body)
            assert res.status_code == 200 and res.json()["label"] == "Old name"
        assert (await ac.post(f"/api/devices/router/clients/{key(3)}/known")).status_code == 200  # no body at all
    assert await repo.get_client_names() == {MAC % 3: "Old name"}


async def test_a_name_is_refused_where_names_are_masked_and_nothing_changes(app_state, repo):
    await state_with_new_device(app_state, repo, privacy="masked")
    async with api() as ac:
        res = await ac.post(f"/api/devices/router/clients/{key(3)}/known", json=BODY)
        without = await ac.post(f"/api/devices/router/clients/{key(2)}/known", json={})
    assert res.status_code == 403 and await stored_state(repo, 3) == ["new"] and await repo.get_client_names() == {}
    assert without.status_code == 200 and without.json()["label"] == "Example Corp 0002"  # masked label, no name asked


async def test_forget_answers_forgotten_and_404_409_as_specified(app_state, repo):
    seen = await state_with_new_device(app_state, repo)
    async with api() as ac:
        assert (await ac.delete(f"/api/devices/router/clients/{key(3)}/known")).status_code == 409  # New
        assert (await ac.delete("/api/devices/router/clients/nonexistent0/known")).status_code == 404
        res = await ac.delete(f"/api/devices/router/clients/{key(1)}/known")
        body = (await ac.get("/api/devices/router/clients")).json()
    assert res.status_code == 200 and res.json()["seen"]["state"] == "forgotten" and res.json()["key"] == key(1)
    assert await stored_state(repo, 1) == []
    assert {c["key"]: c["seen"]["state"] for c in body["clients"]}[key(1)] == "forgotten"
    assert seen.seen(key(1))["state"] == "forgotten"


async def test_unknown_device_404_device_without_clients_400_and_a_mac_is_not_a_key(app_state, repo):
    await state_with_new_device(app_state, repo)
    async with api() as ac:
        for method in ("post", "delete"):
            assert (await getattr(ac, method)(f"/api/devices/nope/clients/{key(3)}/known")).status_code == 404
            assert (await getattr(ac, method)(f"/api/devices/modem/clients/{key(3)}/known")).status_code == 400
            assert (await getattr(ac, method)(f"/api/devices/router/clients/{MAC % 3}/known")).status_code == 404
        assert (await ac.post(f"/api/devices/router/clients/{key(9)}/known", json=BODY)).status_code == 404
    assert await stored_state(repo, 3) == ["new"]


async def test_without_a_tracker_the_routes_answer_503(app_state, repo):
    await state_with_new_device(app_state, repo, tracker=False)
    async with api() as ac:
        assert (await ac.post(f"/api/devices/router/clients/{key(3)}/known")).status_code == 503
        assert (await ac.delete(f"/api/devices/router/clients/{key(3)}/known")).status_code == 503


ROUTES = ("post", "delete")


@pytest.mark.parametrize("method", ROUTES)
async def test_the_new_routes_need_the_token(app_state, repo, monkeypatch, method):
    await state_with_new_device(app_state, repo)
    await app_state.seen_devices.mark_known(key(3), T0 + 70, None)  # (so that Forget is valid)
    monkeypatch.setattr(security_config, "access_token", TOKEN)
    url = f"/api/devices/router/clients/{key(3)}/known"
    async with api() as ac:
        assert (await ac.request(method, url)).status_code == 401
        assert (await ac.request(method, url, headers={"Authorization": "Bearer wrong"})).status_code == 401
        assert await stored_state(repo, 3) == ["known"]
        assert (await ac.request(method, url, headers={"Authorization": f"Bearer {TOKEN}"})).status_code == 200


@pytest.mark.parametrize("method", ROUTES)
async def test_the_new_routes_are_same_origin_only(app_state, repo, method):
    await state_with_new_device(app_state, repo)
    await app_state.seen_devices.mark_known(key(3), T0 + 70, None)
    url = f"/api/devices/router/clients/{key(3)}/known"
    async with api() as ac:
        assert (await ac.request(method, url, headers={"Origin": "http://evil.example"})).status_code == 403
        assert (await ac.request(method, url, headers={"Sec-Fetch-Site": "cross-site"})).status_code == 403
        assert await stored_state(repo, 3) == ["known"]
        assert (await ac.request(method, url, headers={"Origin": "http://test"})).status_code == 200


async def test_a_viewer_and_the_read_token_cannot_mark_or_forget(app_state, repo, monkeypatch):
    monkeypatch.setattr(pengumon.clients.keys, "_KEY_SALT", b"\x00" * 16)  # a fixed key for the pinned read-token path
    await state_with_new_device(app_state, repo)
    read_token = "pgr_made-up-read-token-for-new-devices"
    monkeypatch.setattr(security_config, "access_token", TOKEN)
    monkeypatch.setattr(security_config, "view_without_token", True)
    monkeypatch.setattr(security_config, "read_token_hash", security.read_token_digest(read_token))
    url = f"/api/devices/router/clients/{key(3)}/known"
    async with api() as ac:
        for headers in ({}, {"Authorization": f"Bearer {read_token}"}):
            for method in ROUTES:
                res = await ac.request(method, url, headers=headers)
                assert res.status_code in (401, 403), (method, headers)
            assert (await ac.get("/api/devices/router/clients", headers=headers)).status_code == 200
    assert await stored_state(repo, 3) == ["new"] and await repo.get_client_names() == {}


async def test_the_new_routes_share_one_rate_limit(app_state, repo):
    await state_with_new_device(app_state, repo)
    async with api() as ac:
        codes = [(await ac.post(f"/api/devices/router/clients/{key(3)}/known", json={})).status_code for _ in range(30)]
        assert set(codes) == {200}
        assert (await ac.delete(f"/api/devices/router/clients/{key(3)}/known")).status_code == 429


@pytest.mark.parametrize("configured, token, details", [
    ("token", "", "masked"), ("token", TOKEN, "full"), ("full", "", "full"), ("masked", TOKEN, "masked")])
async def test_notifications_tell_the_dialog_about_new_device_alerts(app_state, repo, monkeypatch, configured, token, details):
    await state_with_new_device(app_state, repo, privacy=configured)
    monkeypatch.setattr(security_config, "access_token", token)
    headers = {"Authorization": f"Bearer {TOKEN}"} if token else {}
    async with api() as ac:
        body = (await ac.get("/api/notifications", headers=headers)).json()
    assert body["new_devices"] == {"available": True, "enabled": True, "follow_quiet_hours": True, "details": details}
    app_state.config.alerts.new_devices.enabled = False
    app_state.devices = DeviceRegistry([])
    async with api() as ac:
        body = (await ac.get("/api/notifications", headers=headers)).json()
    assert body["new_devices"]["available"] is False and body["new_devices"]["enabled"] is False


@pytest.mark.parametrize("why", ["disabled", "no password"])
async def test_the_dialogs_new_devices_block_needs_an_enabled_router_with_its_password(app_state, repo, monkeypatch, why):
    """As GET /api/features says for "clients": a router switched off, or one still waiting for its password, lists no
    devices, so the Alerts dialog leaves the block out (and Settings its two switches, test_settings_schema)."""
    await state_with_new_device(app_state, repo)
    router = app_state.devices.get("router")
    if why == "disabled":
        router.enabled = False
    else:
        monkeypatch.setattr(router.driver, "missing_configuration", lambda: "a password")
    async with api() as ac:
        body = (await ac.get("/api/notifications")).json()
        features = {f["feature"]: f["available"] for f in (await ac.get("/api/features")).json()}
    assert body["new_devices"]["available"] is False and features["clients"] is False


async def test_the_mark_known_body_refuses_unknown_fields(app_state, repo):
    await state_with_new_device(app_state, repo)
    async with api() as ac:
        res = await ac.post(f"/api/devices/router/clients/{key(3)}/known", json={"name": "x", "mac": MAC % 3})
    assert res.status_code == 422 and await stored_state(repo, 3) == ["new"]
