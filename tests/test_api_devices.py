"""/api/devices (list, status, credentials, history), /api/features and the removal of the old /api/modem and
/api/router endpoints; the security guards and the telemetry exclusion on the credentials routes."""

import json
import os
import stat

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from pengumon import secrets as secrets_module
from pengumon import security
from pengumon.config import AppConfig
from pengumon.devices.settings import DeviceConfig
from pengumon.devices.registry import DeviceRegistry, build_device
from pengumon.main import app, security_config
from pengumon.devices.snapshots import RouterMetricsSnapshot
from pengumon.capabilities.docsis import DocsisSignalSnapshot
from pengumon.observability.telemetry import exclude_from_telemetry
from pengumon.secrets import CredentialSources

from device_helpers import place_of, build_modem, build_router, router_config
from platform_helpers import assert_mode

SECRET = "pw-never-shown"
TOKEN = "tok-123"


@pytest.fixture(autouse=True)
def _open_guards(monkeypatch, tmp_path):
    monkeypatch.setattr(security_config, "access_token", "")
    monkeypatch.setattr(security_config, "allowed_hosts", [])
    monkeypatch.setattr(security_config, "allowed_origins", [])
    monkeypatch.setattr(secrets_module, "SECRETS_PATH", tmp_path / "secrets.json")


def _client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


class RecordingStore:
    """Stands in for the app's SecretStore: records what would be written."""

    path = "secrets.json"

    def __init__(self, written):
        self.written = written

    def write(self, updates):
        self.written.append(updates)


def _router_transport():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/login.cgi":
            return httpx.Response(200, json={"asus_token": "tok"})
        if request.url.path == "/appGet.cgi":
            return httpx.Response(200, text="INTERNET_rx: 1000, INTERNET_tx: 2000")
        return httpx.Response(404)
    return httpx.MockTransport(handler)


def _refusing_transport():
    def handler(request):
        raise httpx.ConnectError("refused")
    return httpx.MockTransport(handler)


def _generic_registry():
    """Devices with ids other than modem and router: nothing may depend on the owner's ids."""
    sources = CredentialSources(env={"PENGUMON_DEVICE_WIFI_PASSWORD": SECRET}, secrets_dir=None, store={})
    cable = build_device(DeviceConfig(id="cable", driver="xfinity_xb", url="http://192.168.100.1"),
                         client=httpx.AsyncClient(transport=_refusing_transport()))
    wifi = build_device(DeviceConfig(id="wifi", driver="asuswrt", url="http://192.168.1.1", model="RT-AX88U"),
                        secrets=sources, client=httpx.AsyncClient(transport=_router_transport()))
    return DeviceRegistry([cable, wifi])


# --- /api/devices ---------------------------------------------------------------------------------------------------

async def test_device_endpoints_answer_503_before_startup(app_state):
    async with _client() as ac:
        for path in ("/api/devices", "/api/devices/router", "/api/features"):
            res = await ac.get(path)
            assert (res.status_code, res.json()["detail"]) == (503, "Devices not initialized")
        res = await ac.post("/api/devices/router/credentials", json={"place": place_of(app_state, "router"), "password": "x"})
        assert res.status_code == 503
        res = await ac.get("/api/devices/router/history")
        assert (res.status_code, res.json()["detail"]) == (503, "Devices not initialized")
    assert not secrets_module.SECRETS_PATH.exists()


async def test_the_device_list_describes_each_device_and_its_last_poll(app_state):
    app_state.devices = _generic_registry()
    cable, wifi = app_state.devices.all()
    wifi.monitor.latest_snapshot = RouterMetricsSnapshot(timestamp=123.0, status="healthy")
    async with _client() as ac:
        await ac.get("/api/devices/cable")  # polls once: the gateway refuses the connection
        res = await ac.get("/api/devices")
    assert res.status_code == 200
    listed = res.json()
    assert set(listed[1].pop("ranges")) == {"cpu", "mem", "wan_rx", "wan_tx"}  # the good zones: tests/test_grades.py
    assert set(listed[0]["ranges"]) == {"ds_power", "ds_snr", "us_power", "uncorrectables"}
    assert listed[1] == {
        "id": "wifi", "driver": "asuswrt", "host": "192.168.1.1", "url": "http://192.168.1.1", "model": "RT-AX88U",
        "label": "ASUS router · RT-AX88U", "kind": "ASUS router", "enabled": True,
        "offers": ["client_inventory", "mesh", "router_system", "traffic_usage", "wan_counters"], "line_technology": None, "poll_interval_seconds": 10.0,
        "has_credentials": True, "password_hold": None, "needs_sign_in": True, "sign_in": None, "status": "healthy", "last_poll": 123.0,
        "place": '["asuswrt","http://192.168.1.1:80",true,null]',  # (an editor's: Set up sends it back)
        "password_last_used": None,  # (an editor's: where a held password was last sent)
    }
    assert listed[0]["id"] == "cable" and listed[0]["line_technology"] == "docsis"
    assert listed[0]["label"] == "Xfinity gateway · cable"  # no model: its id, never only an address
    assert listed[0]["has_credentials"] is False and listed[0]["status"] == "unconfigured"
    assert listed[0]["error_message"].startswith("Password for cable not configured")
    assert "error_kind" not in listed[0]
    assert SECRET not in res.text and "password\"" not in res.text


async def test_an_error_snapshot_carries_its_kind_in_the_list(app_state):
    modem = build_modem(password="pw", client=httpx.AsyncClient(transport=_refusing_transport()))
    app_state.devices = DeviceRegistry([modem])
    await modem.poll(force=True)  # the schedule's first poll; the API itself never polls
    async with _client() as ac:
        snapshot = (await ac.get("/api/devices/modem")).json()
        (entry,) = (await ac.get("/api/devices")).json()
    assert snapshot["status"] == "error" and "error_kind" not in snapshot  # the snapshot itself never sends it
    assert entry["error_kind"] == "unreachable"
    assert entry["error_message"] == "Failed to communicate with modem: refused"


class _OneFailedPoll:
    """A repository whose router history is one failed poll, with the driver's own words."""

    async def get_device_samples(self, device_id, start_time, end_time, padding_seconds=0.0):
        from pengumon.db.samples import DeviceSample
        return [DeviceSample(device_id=device_id, ts=100.0, status="error", error_kind="auth",
                             error_message="Router at 192.168.1.1 refused the login of 'admin'")]


@pytest.mark.parametrize("who", ["viewer", "reader"])
async def test_a_viewer_or_the_read_token_gets_no_url_path_nor_the_drivers_own_error_text(app_state, monkeypatch, who):
    """As /api/settings does for them, the list keeps a device's URL path to the owner, and a failed poll is told
    in fixed words (the driver's text can name the login it tried), in the list and the snapshot. (The history never
    carries a poll's message: devices/samples.router_snapshot.)"""
    read_token = "pgr_made-up-read-token-for-devices"
    monkeypatch.setattr(security_config, "access_token", TOKEN)
    monkeypatch.setattr(security_config, "view_without_token", who == "viewer")
    monkeypatch.setattr(security_config, "read_token_hash", security.read_token_digest(read_token))
    router = build_router(password="pw", url="http://192.168.1.1:8443/cgi-bin/luci")
    router.monitor.latest_snapshot = RouterMetricsSnapshot(
        timestamp=123.0, status="error", error_kind="auth", error_message="Router at 192.168.1.1 refused the login of 'admin'")
    app_state.devices = DeviceRegistry([router])
    app_state.repository = _OneFailedPoll()
    them = {"Authorization": f"Bearer {read_token}"} if who == "reader" else {}
    owner = {"Authorization": f"Bearer {TOKEN}"}
    async with _client() as ac:
        theirs = [await ac.get(path, headers=them) for path in
                  ("/api/devices", "/api/devices/router", "/api/devices/router/history?start_time=10&end_time=200")]
        mine = [await ac.get(path, headers=owner) for path in
                ("/api/devices", "/api/devices/router", "/api/devices/router/history?start_time=10&end_time=200")]
    assert [r.status_code for r in theirs + mine] == [200] * 6
    for res in theirs:
        assert "admin" not in res.text and "cgi-bin" not in res.text, res.request.url
    for res in theirs[:2]:
        assert "refused Pengumon's sign-in" in res.text and "Sign in to see the device's own message" in res.text
    listed = theirs[0].json()[0]
    assert (listed["url"], listed["host"], listed["error_kind"]) == ("http://192.168.1.1:8443", "192.168.1.1", "auth")
    for res in mine[:2]:  # the owner gets the device's own words and the whole address
        assert "refused the login of 'admin'" in res.text
    assert mine[0].json()[0]["url"] == "http://192.168.1.1:8443/cgi-bin/luci"


async def test_a_viewer_keeps_the_messages_of_a_device_that_is_not_set_up(app_state, monkeypatch):
    """Pengumon's own words for a device without a password name the device id only: a viewer gets them as they are."""
    monkeypatch.setattr(security_config, "access_token", TOKEN)
    monkeypatch.setattr(security_config, "view_without_token", True)
    app_state.devices = _generic_registry()
    async with _client() as ac:
        snapshot = (await ac.get("/api/devices/cable")).json()
        listed = (await ac.get("/api/devices")).json()
    assert snapshot["error_message"].startswith("Password for cable not configured")
    assert listed[0]["error_message"].startswith("Password for cable not configured")


async def test_a_device_snapshot_is_the_latest_one_and_never_a_poll(app_state):
    app_state.devices = _generic_registry()
    wifi = app_state.devices.get("wifi")
    reads, real_poll = [], wifi.driver.poll

    async def counting_poll():
        reads.append(1)
        return await real_poll()

    wifi.driver.poll = counting_poll
    async with _client() as ac:
        first = await ac.get("/api/devices/wifi")  # before the first poll: a waiting snapshot, not a request
        assert first.status_code == 200 and first.json()["status"] == "unconfigured"
        assert "Waiting for the first reading" in first.json()["error_message"]
        assert reads == [] and wifi.monitor.latest_snapshot is None
        await wifi.poll(force=True)
        assert (await ac.get("/api/devices/wifi")).json()["status"] == "healthy"
        assert (await ac.get("/api/devices/wifi")).json()["status"] == "healthy" and len(reads) == 1
        wifi.monitor.latest_snapshot = RouterMetricsSnapshot(timestamp=5.0, status="warning")
        assert (await ac.get("/api/devices/wifi")).json()["timestamp"] == 5.0  # no new poll
        res = await ac.get("/api/devices/nope")
        assert (res.status_code, res.json()["detail"]) == (404, "Unknown device")


async def test_device_credentials_are_stored_under_the_device_and_tested(app_state):
    app_state.devices = _generic_registry()
    async with _client() as ac:
        res = await ac.post("/api/devices/wifi/credentials", json={"place": place_of(app_state, "wifi"), "username": "root", "password": "new-pw"})
    body = res.json()
    assert res.status_code == 200 and body["success"] is True and body["snapshot"]["status"] == "healthy"
    assert "new-pw" not in res.text
    path = secrets_module.SECRETS_PATH
    # bound to the place the device has (pengumon.secret_binding): its password is only ever sent there
    assert json.loads(path.read_text()) == {"devices": {"wifi": {"username": "root", "password": "new-pw"}},
                                            "bound": {"devices": {"wifi": '["asuswrt","http://192.168.1.1:80",true,null]'}}}
    assert_mode(path, 0o600)
    wifi = app_state.devices.get("wifi")
    assert wifi.driver._username == "root" and wifi.driver._password == "new-pw"
    assert wifi.credentials_source == f"{path} (set in the dashboard)"


async def test_a_device_with_no_password_takes_none(app_state):
    written = []
    app_state.secret_store = RecordingStore(written)
    app_state.devices = DeviceRegistry([build_device(DeviceConfig(id="gw", driver="upnp_igd", url="http://192.168.88.1"))])
    async with _client() as ac:
        listed = (await ac.get("/api/devices")).json()[0]
        res = await ac.post("/api/devices/gw/credentials", json={"place": place_of(app_state, "gw"), "password": "pw"})
    assert (listed["needs_sign_in"], listed["has_credentials"]) == (False, True)
    assert res.status_code == 400 and written == []


def _snmp_device(device_id, port, **options):
    cfg = DeviceConfig(id=device_id, driver="snmp", url=f"snmp://127.0.0.1:{port}", username="monitor",
                       options={"timeout_seconds": 0.3, "retries": 0, **options})
    return build_device(cfg, secrets=CredentialSources(env={}, secrets_dir=None, store={}))


async def test_an_snmpv3_device_takes_and_stores_a_privacy_password(app_state):
    from test_snmp import router_mib
    from test_snmp_v3 import AUTH_PW, PRIV_PW, User, start_v3_agent
    agent, port = await start_v3_agent(router_mib(), users={"monitor": User("authPriv", "SHA-256")})
    v3 = _snmp_device("core-sw", port, version="3", auth_protocol="SHA-256")
    v2c = _snmp_device("edge-sw", port)
    app_state.devices = DeviceRegistry([v3, v2c, *_generic_registry().all()])
    async with _client() as ac:
        await ac.get("/api/devices/core-sw")  # no privacy password yet: says what to set, without a poll
        listed = {d["id"]: d for d in (await ac.get("/api/devices")).json()}
        res = await ac.post("/api/devices/core-sw/credentials",
                            json={"place": place_of(app_state, "core-sw"), "username": "monitor", "password": AUTH_PW, "privacy_password": PRIV_PW})
        again = await ac.post("/api/devices/core-sw/credentials", json={"place": place_of(app_state, "core-sw"), "username": "monitor", "password": AUTH_PW})
        refused = [await ac.post(f"/api/devices/{device}/credentials",
                                 json={"place": place_of(app_state, device), "password": "community-1", "privacy_password": "private-1"})
                   for device in ("edge-sw", "wifi")]
    assert listed["core-sw"]["sign_in"] == {"username": "SNMPv3 user name", "password": "Authentication password",
                                            "privacy_password": "Privacy password"}
    assert listed["edge-sw"]["sign_in"]["password"] == "Community string"
    assert listed["core-sw"]["error_message"].startswith("Password or privacy password for core-sw not configured")
    body = res.json()
    assert res.status_code == 200 and body["success"] is True and body["snapshot"]["status"] == "healthy"
    assert AUTH_PW not in res.text and PRIV_PW not in res.text
    assert again.json()["success"] is True  # left out: the stored privacy password stays
    stored = json.loads(secrets_module.SECRETS_PATH.read_text())["devices"]
    assert stored == {"core-sw": {"username": "monitor", "password": AUTH_PW, "privacy_password": PRIV_PW}}
    assert [r.status_code for r in refused] == [400, 400] and "privacy password" in refused[0].json()["detail"]
    agent.transport.close()


@pytest.mark.parametrize("value", ["", "Echo-Me-" * 40, 987654321])
async def test_an_invalid_privacy_password_is_refused_and_not_echoed(app_state, value):
    written = []
    app_state.secret_store = RecordingStore(written)
    app_state.devices = DeviceRegistry([_snmp_device("core-sw", 161, version="3")])
    async with _client() as ac:
        res = await ac.post("/api/devices/core-sw/credentials", json={"place": place_of(app_state, "core-sw"), "password": "auth-pw-1",
                                                                      "privacy_password": value})
    assert res.status_code == 422 and written == []
    assert res.json()["detail"][0]["loc"] == ["body", "privacy_password"]
    assert (value == "" or str(value) not in res.text) and "auth-pw-1" not in res.text


@pytest.mark.parametrize("body, why", [
    ({"username": "monitor", "password": "Echo-Me-1", "privacy_password": "Seven-7"}, "privacy password is shorter"),
    ({"username": "monitor", "password": "Seven-7", "privacy_password": "Echo-Me-1"}, "authentication password is"),
    ({"username": "monitor", "password": "Seven-7"}, "authentication password is shorter"),
    ({"username": "Echo-Me-" * 4 + "x", "password": "Echo-Me-1", "privacy_password": "Echo-Me-2"}, "1 to 32 bytes"),
])
async def test_snmpv3_credentials_an_agent_would_refuse_are_not_saved_nor_echoed(app_state, body, why):
    # saved, they left the device's SNMPv3 configuration incomplete while a poll could be under way
    written = []
    app_state.secret_store = RecordingStore(written)
    device = _snmp_device("core-sw", 161, version="3")
    device.set_credentials("monitor", "stored-auth-1", privacy_password="stored-priv-1")
    keys = device.driver.snmp.security
    app_state.devices = DeviceRegistry([device])
    async with _client() as ac:
        res = await ac.post("/api/devices/core-sw/credentials", json={**body, "place": place_of(app_state, "core-sw")})
    assert res.status_code == 400 and why in res.json()["detail"] and written == []
    assert "Echo-Me" not in res.text and "Seven-7" not in res.text
    assert device.driver.snmp.security is keys and device.driver._community == "stored-auth-1"  # nothing changed


async def test_a_failed_credential_test_says_so(app_state):
    app_state.devices = _generic_registry()
    async with _client() as ac:
        body = (await ac.post("/api/devices/cable/credentials", json={"place": place_of(app_state, "cable"), "password": "pw"})).json()
    assert body["success"] is False and body["snapshot"]["status"] == "error"
    assert body["error_kind"]  # the dashboard tells a refused sign-in from a silent device by it


async def test_credentials_for_an_unknown_device_write_nothing(app_state, monkeypatch):
    written = []
    app_state.secret_store = RecordingStore(written)
    app_state.devices = _generic_registry()
    async with _client() as ac:
        assert (await ac.post("/api/devices/nope/credentials", json={"place": place_of(app_state, "nope"), "password": "pw"})).status_code == 404
        assert (await ac.post("/api/devices/wifi/credentials", json={"place": place_of(app_state, "wifi"), "password": ""})).status_code == 422
    assert written == []


async def test_the_device_route_says_when_the_wan_link_speed_was_read(app_state):
    """The link speed is read every 15 minutes: the route gives its read time (live only), the card says how old it is."""
    router = build_router(client=httpx.AsyncClient(transport=_router_transport()))
    router.monitor.latest_snapshot = RouterMetricsSnapshot(timestamp=111.0, status="healthy", wan_link_mbps=2500,
                                                           wan_link_read_at=41.0)
    app_state.devices = DeviceRegistry([router])
    async with _client() as ac:
        shown = (await ac.get("/api/devices/router")).json()
    assert (shown["wan_link_mbps"], shown["wan_link_read_at"]) == (2500, 41.0)


async def test_the_device_routes_answer_for_the_owners_devices(app_state):
    """A disabled modem still shows its "disabled" text; credentials go to devices.<id>."""
    app_state.devices = DeviceRegistry([build_modem(enabled=False),
                                        build_router(client=httpx.AsyncClient(transport=_router_transport()))])
    async with _client() as ac:
        modem = (await ac.get("/api/devices/modem")).json()
        assert (modem["status"], modem["error_message"]) == ("unconfigured", "Device modem is disabled in configuration.")
        router = (await ac.get("/api/devices/router")).json()
        assert router["error_message"] == ("Password for router not configured. Set PENGUMON_DEVICE_ROUTER_PASSWORD, "
                                           "add /run/secrets/pengumon_router_password, or enter it in the settings.")
        res = await ac.post("/api/devices/router/credentials", json={"place": place_of(app_state, "router"), "username": "root", "password": "pw"})
        assert res.json()["success"] is True
        modem_res = (await ac.post("/api/devices/modem/credentials", json={"place": place_of(app_state, "modem"), "password": "pw2"})).json()
        assert modem_res["success"] is False and modem_res["snapshot"]["status"] == "unconfigured"
    assert json.loads(secrets_module.SECRETS_PATH.read_text()) == {
        "devices": {"router": {"username": "root", "password": "pw"}, "modem": {"username": "admin", "password": "pw2"}},
        "bound": {"devices": {"router": '["asuswrt","http://192.168.1.1:80",true,null]',
                              "modem": '["xfinity_xb","http://192.168.100.1:80",true,null]'}},
    }


async def test_info_reports_the_isp_name_and_no_device_urls(app_state):
    app_state.config = AppConfig(devices=[
        {"id": "modem", "driver": "xfinity_xb", "url": "http://10.1.0.1"},
        {"id": "router", "driver": "asuswrt", "url": "http://192.168.1.1"}], line={"isp_name": "Acme Cable"})
    app_state.devices = DeviceRegistry([build_device(d) for d in app_state.config.devices])
    async with _client() as ac:
        info = (await ac.get("/api/info")).json()
    assert "modem_url" not in info and "router_url" not in info  # the devices panels link to their own devices
    assert info["isp_name"] == "Acme Cable"


async def test_info_has_no_isp_name_unless_configured(app_state):
    app_state.config = AppConfig()
    async with _client() as ac:
        assert (await ac.get("/api/info")).json()["isp_name"] is None


async def test_info_names_the_zone_settings_sets_and_not_utc(app_state):
    async with _client() as ac:
        for setting, want in (("Asia/Tokyo", "Asia/Tokyo"), ("UTC", None), ("+01:00", None)):
            app_state.config = AppConfig(general={"timezone": setting})
            assert (await ac.get("/api/info")).json()["timezone"] == want


# --- /api/features --------------------------------------------------------------------------------------------------

async def test_features_endpoint(app_state):
    app_state.devices = DeviceRegistry([build_modem(password="pw"), build_router()])
    async with _client() as ac:
        res = await ac.get("/api/features")
    assert res.status_code == 200
    assert res.json() == [
        {"feature": "line_load", "available": False, "reason_kind": "not_configured", "provided_by": [],
         "reason": "router (asuswrt) provides wan_counters but is not configured: no password"},
        {"feature": "line_health", "available": True, "reason_kind": "available", "reason": None,
         "provided_by": ["modem"]},
        {"feature": "router_system", "available": False, "reason_kind": "not_configured", "provided_by": [],
         "reason": "router (asuswrt) provides router_system but is not configured: no password"},
        {"feature": "clients", "available": False, "reason_kind": "not_configured", "provided_by": [],
         "reason": "router (asuswrt) provides client_inventory but is not configured: no password"},
        {"feature": "mesh", "available": False, "reason_kind": "not_configured", "provided_by": [],
         "reason": "router (asuswrt) provides mesh but is not configured: no password"},
        {"feature": "traffic", "available": False, "reason_kind": "not_configured", "provided_by": [],
         "reason": "router (asuswrt) provides traffic_usage but is not configured: no password"},
        {"feature": "host_services", "available": False, "reason_kind": "none", "provided_by": [],
         "reason": "no service_checks.services are configured"},
    ]


async def test_the_metrics_collector_status_follows_the_devices_by_capability(app_state):
    app_state.devices = _generic_registry()
    cable, wifi = app_state.devices.all()
    cable.monitor.latest_snapshot = DocsisSignalSnapshot(status="warning")
    wifi.monitor.latest_snapshot = RouterMetricsSnapshot(status="healthy")
    async with _client() as ac:
        text = (await ac.get("/metrics")).text
    assert 'pengumon_collector_status{device="cable",status="warning"} 1.0' in text
    assert 'pengumon_collector_status{device="wifi",status="healthy"} 1.0' in text


# --- security -------------------------------------------------------------------------------------------------------

CREDENTIAL_PATHS = ("/api/devices/wifi/credentials", "/api/devices/cable/credentials")


@pytest.mark.parametrize("path", CREDENTIAL_PATHS)
async def test_credentials_posts_must_be_same_origin(app_state, path, monkeypatch):
    written = []
    app_state.secret_store = RecordingStore(written)
    app_state.devices = _generic_registry()
    body = {"password": "pw", "place": place_of(app_state, path.split("/")[3])}
    async with _client() as ac:
        assert (await ac.post(path, json=body, headers={"Origin": "http://evil.example"})).status_code == 403
        assert (await ac.post(path, json=body, headers={"Sec-Fetch-Site": "cross-site"})).status_code == 403
        assert (await ac.post(path, json=body, headers={"Origin": "http://test"})).status_code == 200
    assert len(written) == 1


@pytest.mark.parametrize("path", ("/api/devices", "/api/devices/wifi", "/api/features", *CREDENTIAL_PATHS))
async def test_the_token_applies_to_the_device_routes(app_state, monkeypatch, path):
    monkeypatch.setattr(security_config, "access_token", TOKEN)
    app_state.secret_store = RecordingStore([])
    app_state.devices = _generic_registry()
    method = "post" if path.endswith("/credentials") else "get"
    kwargs = {"json": {"password": "pw", "place": place_of(app_state, path.split("/")[3])}} if method == "post" else {}
    async with _client() as ac:
        assert (await getattr(ac, method)(path, **kwargs)).status_code == 401
        authed = await getattr(ac, method)(path, headers={"Authorization": f"Bearer {TOKEN}"}, **kwargs)
        assert authed.status_code == 200


async def test_the_body_limit_applies_to_device_credentials(app_state, monkeypatch):
    monkeypatch.setattr(security_config, "max_body_bytes", 100)
    app_state.devices = _generic_registry()
    async with _client() as ac:
        res = await ac.post("/api/devices/wifi/credentials", content=b'{"password": "' + b"x" * 500 + b'"}',
                            headers={"Content-Type": "application/json"})
    assert res.status_code == 413


async def test_every_credentials_route_shares_one_rate_limit(app_state, monkeypatch):
    app_state.secret_store = RecordingStore([])
    app_state.devices = _generic_registry()
    security.reset_rate_limits()
    async with _client() as ac:
        codes = [(await ac.post(CREDENTIAL_PATHS[i % 2], json={"password": "pw", "place": place_of(
            app_state, CREDENTIAL_PATHS[i % 2].split("/")[3])})).status_code for i in range(6)]
    assert codes == [200] * 5 + [429]


# --- telemetry ------------------------------------------------------------------------------------------------------

def _credential_routes():
    """Every credentials path the app serves (from its OpenAPI schema: included routers are not flattened into
    app.routes)."""
    return [path for path in app.openapi()["paths"] if path.endswith("/credentials")]


def test_every_credentials_route_of_the_app_is_excluded_from_telemetry():
    paths = _credential_routes()
    assert set(paths) == {"/api/devices/{device_id}/credentials"}
    for path in paths:
        concrete = path.replace("{device_id}", "upstairs-ap")
        assert exclude_from_telemetry({"type": "http", "path": concrete})
        assert exclude_from_telemetry({"type": "http", "path": concrete + "/"})
    assert not exclude_from_telemetry({"type": "http", "path": "/api/devices/upstairs-ap"})
    assert not exclude_from_telemetry({"type": "http", "path": "/api/devices"})


def test_fastapi_never_observes_a_device_credentials_request():
    """As test_observability's check for the old route, with the new route's own path template."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from opentelemetry import trace
    from pydantic import BaseModel

    seen = []

    def exclude(scope):
        excluded = exclude_from_telemetry(scope)
        if scope.get("type") == "http":
            seen.append((scope["path"], excluded))
        return excluded

    class Body(BaseModel):
        password: str

    mini = FastAPI(telemetry={"exclude": exclude, "tracer_provider": trace.NoOpTracerProvider()})

    @mini.post("/api/devices/{device_id}/credentials")
    async def creds(device_id: str, body: Body):
        return {}

    @mini.get("/api/devices/{device_id}")
    async def device(device_id: str):
        return {}

    with TestClient(mini) as client:
        assert client.post("/api/devices/wifi/credentials", json={"password": 5}).status_code == 422
        assert client.get("/api/devices/wifi").status_code == 200
    assert seen == [("/api/devices/wifi/credentials", True), ("/api/devices/wifi", False)]


# --- saving credentials that a higher source overrides --------------------------------------------------------------

async def test_saved_credentials_that_a_higher_source_overrides_say_so(app_state, caplog):
    """A user name from the environment outranks the saved one: the answer says so. (A password from the environment
    is never replaced by Set up: tests/test_secret_binding.py.)"""
    import logging
    env = {"PENGUMON_DEVICE_ROUTER_USERNAME": "env-user"}
    sources = CredentialSources(env=env, secrets_dir=None, store={})
    router = build_device(router_config(), secrets=sources,
                          client=httpx.AsyncClient(transport=_router_transport()))
    app_state.devices, app_state.credentials = DeviceRegistry([router]), sources
    written = []
    app_state.secret_store = RecordingStore(written)
    with caplog.at_level(logging.WARNING, logger="pengumon.api"):
        async with _client() as ac:
            body = (await ac.post("/api/devices/router/credentials", json={"place": place_of(app_state, "router"), "password": "typed-in"})).json()
    assert body["success"] is True and body["overridden_by"] == "environment PENGUMON_DEVICE_ROUTER_USERNAME"
    assert set(body) == {"success", "snapshot", "overridden_by"}
    assert len(written) == 1
    (record,) = [r for r in caplog.records if r.name == "pengumon.api"]
    assert "ranks above it" in record.getMessage() and record.pengumon_context["overridden_by"] == \
        "environment PENGUMON_DEVICE_ROUTER_USERNAME"
    assert "typed-in" not in caplog.text


async def test_saved_credentials_without_a_higher_source_keep_the_old_answer(app_state):
    app_state.devices = _generic_registry()
    app_state.credentials = CredentialSources(env={}, secrets_dir=None, store={})
    app_state.secret_store = RecordingStore([])
    async with _client() as ac:
        body = (await ac.post("/api/devices/wifi/credentials", json={"place": place_of(app_state, "wifi"), "password": "pw"})).json()
    assert set(body) == {"success", "snapshot"}


@pytest.mark.parametrize("path", CREDENTIAL_PATHS)
async def test_an_invalid_credentials_body_is_not_echoed(app_state, path):
    app_state.devices = _generic_registry()
    app_state.secret_store = RecordingStore([])
    async with _client() as ac:
        long = await ac.post(path, json={"password": "Echo-Me-" * 40})
        wrong_type = await ac.post(path, json={"password": 987654321})
    assert long.status_code == wrong_type.status_code == 422
    assert "Echo-Me-" not in long.text and "987654321" not in wrong_type.text
    assert long.json()["detail"][0]["loc"] == ["body", "password"]  # still says what is wrong


async def test_other_validation_errors_keep_fastapis_answer():
    async with _client() as ac:
        res = await ac.get("/api/incidents?limit=99999")
    assert res.status_code == 422 and res.json()["detail"][0]["input"] == "99999"


async def test_the_endpoints_write_through_the_apps_store(app_state, tmp_path):
    from pengumon.secrets import SecretStore
    store = SecretStore(tmp_path / "own.json", data={})
    app_state.devices, app_state.secret_store = _generic_registry(), store
    async with _client() as ac:
        await ac.post("/api/devices/wifi/credentials", json={"place": place_of(app_state, "wifi"), "password": "pw"})
    assert json.loads((tmp_path / "own.json").read_text()) == {
        "devices": {"wifi": {"username": "admin", "password": "pw"}},
        "bound": {"devices": {"wifi": '["asuswrt","http://192.168.1.1:80",true,null]'}}}
    assert app_state.devices.get("wifi").credentials_source == f"{tmp_path / 'own.json'} (set in the dashboard)"
    assert not secrets_module.SECRETS_PATH.exists()


async def test_a_reading_the_router_would_not_give_comes_with_its_reason_live_and_never_in_a_stored_form(app_state):
    """The snapshot's `gaps` (capabilities.Gap, with since) are live only: GET /api/devices/{id} carries them, a
    serialized snapshot (the history, the incident inspector) does not, as no stored row knows them."""
    router = build_router(client=httpx.AsyncClient(transport=_router_transport()))
    gap = {"kind": "refused", "why": "The router lets root sign in, but root's permissions leave out /proc/stat.",
           "fix": "Give Pengumon the read-only login.", "since": 100.0, "since_start": True}
    router.monitor.latest_snapshot = RouterMetricsSnapshot(timestamp=110.0, mem_usage_pct=40.0, status="healthy",
                                                           gaps={"cpu": gap})
    app_state.devices = DeviceRegistry([router])
    async with _client() as ac:
        shown = (await ac.get("/api/devices/router")).json()
    assert shown["gaps"] == {"cpu": gap} and shown["mem_usage_pct"] == 40.0 and shown["cpu_usage_pct"] is None
    assert "gaps" not in router.monitor.latest_snapshot.model_dump() and "error_kind" not in shown
