"""Pengumon's security wiring (the guards themselves are tested in homeguard): the real app's Host/Origin/token
guards, /ws, secrets file hardening and the credential rate limit."""

import hashlib
import hmac
import json
import os
import stat
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from pengumon import secret_binding as binding
from pengumon import secrets as secrets_module
from pengumon import security
from pengumon.devices.registry import DeviceRegistry
from pengumon.main import app, security_config
from pengumon import paths
from pengumon.security import SESSION_COOKIE, SESSIONS_PATH, FileSessionStore, SecurityConfig

from device_helpers import place_of, build_modem, build_router
from platform_helpers import assert_mode

TOKEN = "s3cret-token"


@pytest.fixture(autouse=True)
def _reset(monkeypatch, app_state):
    """app_state: an empty AppState (no config, no devices)."""
    monkeypatch.setattr(security_config, "access_token", "")
    monkeypatch.setattr(security_config, "allowed_hosts", [])
    monkeypatch.setattr(security_config, "allowed_origins", [])
    monkeypatch.setattr(security_config, "view_without_token", False)
    security.reset_rate_limits()
    _clear_login_throttle()
    yield
    security.reset_rate_limits()
    _clear_login_throttle()


def _middleware():
    """The app's homeguard middleware, found in the built middleware stack (built here when no request has been made
    yet, as Starlette builds it at the first one: this file run alone)."""
    if app.middleware_stack is None:
        app.middleware_stack = app.build_middleware_stack()
    layer = app.middleware_stack
    while layer is not None:
        if isinstance(layer, security.SecurityMiddleware):
            return layer
        layer = getattr(layer, "app", None)
    raise AssertionError("no SecurityMiddleware in the app's middleware stack")


def _clear_login_throttle():
    """The app's throttle of failed sign-ins (5 a minute per address) is one object for the process, so a test's failed
    sign-ins would count against the next test's: emptied (reset_rate_limits does it too; this says so here)."""
    _middleware().throttle.clear()


def _client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def _owner_devices():
    """The modem and the router, behind a transport that refuses every connection (the test poll fails fast)."""
    def refuse(request):
        raise httpx.ConnectError("refused")
    return DeviceRegistry([build_modem(client=httpx.AsyncClient(transport=httpx.MockTransport(refuse))),
                           build_router(client=httpx.AsyncClient(transport=httpx.MockTransport(refuse)))])


@pytest.mark.asyncio
async def test_dns_rebinding_host_rejected():
    async with _client() as ac:
        res = await ac.get("/api/health", headers={"Host": "evil.example"})
        assert res.status_code == 421
        assert (await ac.get("/api/health", headers={"Host": "127.0.0.1:8000"})).status_code != 421


@pytest.mark.asyncio
async def test_wrong_host_gets_a_page_in_a_browser_and_json_for_api_clients():
    """A browser (Accept: text/html) that used a name that is not allowed is told in words how to allow it, still with
    421; a client that does not ask for HTML keeps the JSON. The name it used is escaped in the page."""
    async with _client() as ac:
        page = await ac.get("/", headers={"Host": "pengumon.example.net", "Accept": "text/html,application/xhtml+xml"})
        assert page.status_code == 421
        assert page.headers["content-type"].startswith("text/html")
        assert "pengumon.example.net" in page.text and "PENGUMON_ALLOWED_HOSTS" in page.text
        assert page.headers["cache-control"] == "no-store"
        assert "content-security-policy" in page.headers  # the guard's own headers are on it too
        api = await ac.get("/api/health", headers={"Host": "pengumon.example.net"})
        assert api.status_code == 421
        assert api.headers["content-type"] == "application/json"
        assert "PENGUMON_ALLOWED_HOSTS" in api.json()["detail"]
        ok = await ac.get("/api/health", headers={"Host": "127.0.0.1:8000", "Accept": "text/html"})
        assert ok.status_code != 421


@pytest.mark.asyncio
async def test_wrong_host_page_escapes_the_host_name():
    evil = "<script>alert(1)</script>.example"
    async with _client() as ac:
        res = await ac.get("/", headers={"Host": evil, "Accept": "text/html"})
    assert res.status_code == 421
    assert "<script>alert" not in res.text and "&lt;script&gt;alert(1)&lt;/script&gt;.example" in res.text


@pytest.mark.asyncio
async def test_cross_origin_post_rejected_same_origin_allowed():
    async with _client() as ac:
        body = {"target_host": "x"}
        bad = await ac.post("/api/mtr/trace", json=body, headers={"Origin": "http://evil.example"})
        assert bad.status_code == 403
        ok = await ac.post("/api/mtr/trace", json=body, headers={"Origin": "http://test"})
        assert ok.status_code != 403
        site = await ac.post("/api/mtr/trace", json=body, headers={"Sec-Fetch-Site": "cross-site"})
        assert site.status_code == 403


@pytest.mark.asyncio
async def test_token_required_when_set(monkeypatch):
    monkeypatch.setattr(security_config, "access_token", TOKEN)
    async with _client() as ac:
        assert (await ac.get("/api/status")).status_code == 401
        assert (await ac.get("/metrics")).status_code == 401
        assert (await ac.get("/api/health")).status_code != 401
        page = await ac.get("/", headers={"Accept": "text/html"})
        assert page.status_code == 303 and page.headers["location"] == "/login"
        assert "token" in (await ac.get("/login")).text
        assert (await ac.get("/api/status", headers={"Authorization": f"Bearer {TOKEN}"})).status_code != 401
        assert (await ac.get("/api/status", headers={"Authorization": "Bearer wrong"})).status_code == 401


@pytest.mark.asyncio
async def test_login_sets_cookie_and_wrong_token_does_not(monkeypatch):
    monkeypatch.setattr(security_config, "access_token", TOKEN)
    async with _client() as ac:
        bad = await ac.post("/login", data={"token": "nope"})
        assert bad.status_code == 401 and "set-cookie" not in bad.headers
        good = await ac.post("/login", data={"token": TOKEN})
        assert good.status_code == 303
        assert SESSION_COOKIE in good.headers["set-cookie"] and "HttpOnly" in good.headers["set-cookie"]
        cookie = good.headers["set-cookie"].split(";")[0]
        assert (await ac.get("/api/status", headers={"Cookie": cookie})).status_code != 401


@pytest.mark.asyncio
async def test_wrong_bearer_tokens_are_throttled_and_a_signed_in_browser_is_not(monkeypatch):
    """The app's wiring of homeguard's throttle: 5 failed tokens a minute from one address, then 429 without checking
    (the guards themselves are tested in homeguard)."""
    monkeypatch.setattr(security_config, "access_token", TOKEN)
    cookie = {"Cookie": f"{SESSION_COOKIE}={security_config.issue_session()}"}
    async with _client() as ac:
        codes = [(await ac.get("/api/status", headers={"Authorization": "Bearer wrong"})).status_code for _ in range(6)]
        assert codes == [401] * 5 + [429]
        assert (await ac.get("/api/status", headers={"Authorization": f"Bearer {TOKEN}"})).status_code == 429
        assert (await ac.get("/api/status", headers=cookie)).status_code not in (401, 429)


@pytest.mark.asyncio
async def test_a_cross_site_page_cannot_lock_the_read_token_or_new_sign_ins_out(monkeypatch):
    """Through the real app: another site's page submits wrong tokens to /login in a loop. Refused before
    anything is counted, so the read token (an assistant on this machine) and a new sign-in keep working; and a
    correct read token works even from an address that is throttled."""
    read_token = "pgr_made-up-read-token-for-the-throttle"
    monkeypatch.setattr(security_config, "access_token", TOKEN)
    monkeypatch.setattr(security_config, "read_token_hash", security.read_token_digest(read_token))
    reader = {"Authorization": f"Bearer {read_token}"}
    async with _client() as ac:
        for headers in ({"Origin": "http://evil.example"}, {"Sec-Fetch-Site": "cross-site"}) * 15:
            res = await ac.post("/login", data={"token": "a-guess"}, headers=headers)
            assert res.status_code == 403 and "set-cookie" not in res.headers
        assert (await ac.get("/api/status", headers=reader)).status_code not in (401, 403, 429)  # 503: an empty state
        signed_in = await ac.post("/login", data={"token": TOKEN}, headers={"Origin": "http://test"})  # the page's form
        assert signed_in.status_code == 303 and SESSION_COOKIE in signed_in.headers["set-cookie"]
        ac.cookies.clear()
        for _ in range(5):  # guesses from this address itself (not a browser): counted
            assert (await ac.post("/login", data={"token": "a-guess"})).status_code == 401
        assert (await ac.post("/login", data={"token": TOKEN})).status_code == 429
        assert (await ac.get("/api/status", headers=reader)).status_code not in (401, 403, 429)


def _serve(tmp_path, port, extra_env):
    """The real entry point (pengumon.main.main, as the image runs it) on 127.0.0.1:<port> with a password from the
    environment; returns the process once it serves."""
    import subprocess
    import sys
    import threading

    config = tmp_path / "config.yaml"
    config.write_text("database:\n  db_path: " + repr(str(tmp_path / "pengumon.db")) + "\n"
                      "targets:\n  - {id: lo, name: Loopback, address: 127.0.0.1, category: local}\n", encoding="utf-8")
    src = Path(__file__).resolve().parents[1] / "src"
    env = {**os.environ, "PYTHONPATH": str(src), "PENGUMON_CONFIG": str(config), "PENGUMON_HOST": "127.0.0.1",
           "PENGUMON_PORT": str(port), "PENGUMON_ACCESS_TOKEN": TOKEN, "PENGUMON_DATA": str(tmp_path / "data"),
           **extra_env}
    for name in ("PENGUMON_TRUSTED_PROXIES", "FORWARDED_ALLOW_IPS", "PENGUMON_LOG_FORMAT", "PENGUMON_LOG_LEVEL",
                 "OTEL_EXPORTER_OTLP_ENDPOINT"):
        if name not in extra_env:
            env.pop(name, None)
    server = subprocess.Popen([sys.executable, "-c", "from pengumon.main import main; main()"], cwd=tmp_path, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    lines = []
    threading.Thread(target=lambda: lines.extend(server.stdout), daemon=True).start()
    deadline = time.monotonic() + 30
    while not any("Application startup complete" in line for line in lines):
        if server.poll() is not None or time.monotonic() > deadline:
            server.kill()
            raise AssertionError("".join(lines))
        time.sleep(0.1)
    return server, lines


def _wrong_tokens_from(port, forwarded_for):
    """The status of a wrong Bearer token sent from 127.0.0.1 with each X-Forwarded-For in turn."""
    import http.client
    codes = []
    for address in forwarded_for:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request("GET", "/api/status", headers={"Authorization": "Bearer wrong", "X-Forwarded-For": address})
        codes.append(conn.getresponse().status)
        conn.close()
    return codes


@pytest.mark.parametrize("trusted", [None, "127.0.0.1"])
def test_a_forged_x_forwarded_for_does_not_choose_the_throttle_key(tmp_path, trusted):
    """Every process on this host connects from 127.0.0.1, which uvicorn trusts by default to say who the client
    is. Pengumon switches that off: the 6th wrong token from 127.0.0.1 is refused whatever address each one claims.
    PENGUMON_TRUSTED_PROXIES (a reverse proxy) turns it back on, for the addresses it names only."""
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server, lines = _serve(tmp_path, port, {"PENGUMON_TRUSTED_PROXIES": trusted} if trusted else {})
    try:
        codes = _wrong_tokens_from(port, [f"192.0.2.{n}" for n in range(1, 7)])
        if trusted is None:
            assert codes == [401] * 5 + [429], "".join(lines)
        else:  # the proxy's word is taken: six clients, one failure each
            assert codes == [401] * 6, "".join(lines)
            assert _wrong_tokens_from(port, ["192.0.2.9"] * 6) == [401] * 5 + [429]
    finally:
        server.kill()
        server.wait(timeout=10)


def test_trusting_every_proxy_is_refused():
    from pengumon.main import proxy_options
    assert proxy_options({}) == {"proxy_headers": False}
    assert proxy_options({"PENGUMON_TRUSTED_PROXIES": " 10.0.0.2, 192.0.2.0/24 "}) == {
        "proxy_headers": True, "forwarded_allow_ips": "10.0.0.2, 192.0.2.0/24"}
    with pytest.raises(SystemExit, match="every client"):
        proxy_options({"PENGUMON_TRUSTED_PROXIES": "*"})


def test_the_read_token_may_call_mcp_but_change_nothing():
    """Pengumon's reader paths: MCP is a POST but read-only; nothing else that is a POST."""
    policy = security.VIEWER_POLICY
    assert policy.permits_reader("POST", "/mcp") and policy.permits_reader("POST", "/mcp/")
    assert policy.permits_reader("GET", "/api/status") and not policy.permits_reader("GET", "/api/settings/export")
    for method, path in (("POST", "/api/mtr/trace"), ("PUT", "/mcp"), ("POST", "/api/access/read-token"),
                         ("POST", "/mcp/x"), ("DELETE", "/api/access/password")):
        assert not policy.permits_reader(method, path), (method, path)
    assert not policy.permits("POST", "/mcp")  # a viewer without any token still cannot


@pytest.mark.asyncio
async def test_security_headers_present():
    async with _client() as ac:
        res = await ac.get("/api/health")
    assert "script-src" in res.headers["content-security-policy"]
    assert res.headers["x-content-type-options"] == "nosniff"


@pytest.mark.asyncio
async def test_oversized_body_rejected(monkeypatch):
    monkeypatch.setattr(security_config, "max_body_bytes", 100)
    async with _client() as ac:
        res = await ac.post("/api/mtr/trace", content=b"x" * 500, headers={"Content-Type": "application/json"})
    assert res.status_code == 413


# -- websocket ----------------------------------------------------------------------------------

def _ws_rejected(client, **kw):
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/ws", **kw):
            pass
    return exc.value.code


def test_websocket_origin_checks():
    client = TestClient(app)
    assert _ws_rejected(client, headers={"Origin": "http://evil.example"}) == 1008
    assert _ws_rejected(client) == 1008  # no Origin at all
    assert _ws_rejected(client, headers={"Origin": "http://testserver", "Host": "evil.example"}) == 1008
    with client.websocket_connect("/ws", headers={"Origin": "http://testserver"}) as ws:
        ws.close()


def test_websocket_requires_token_when_set(monkeypatch):
    monkeypatch.setattr(security_config, "access_token", TOKEN)
    client = TestClient(app)
    origin = {"Origin": "http://testserver"}
    assert _ws_rejected(client, headers=origin) == 1008
    assert _ws_rejected(client, headers=origin, params={"token": TOKEN}) == 1008  # URL tokens are not accepted
    with client.websocket_connect("/ws", headers={**origin, "Authorization": f"Bearer {TOKEN}"}) as ws:
        ws.close()
    cookie = f"{SESSION_COOKIE}={SecurityConfig(access_token=TOKEN).issue_session()}"
    with client.websocket_connect("/ws", headers={**origin, "Cookie": cookie}) as ws:
        ws.close()


# -- secrets file -------------------------------------------------------------------------------

def test_secrets_file_mode_and_merge(tmp_path):
    path = tmp_path / "data" / "secrets.json"
    secrets_module.update_secrets({"devices": {"modem": {"password": "a"}}}, path)
    secrets_module.update_secrets({"devices": {"router": {"password": "b"}}}, path)
    assert_mode(path, 0o600)
    assert json.loads(path.read_text()) == {"devices": {"modem": {"password": "a"}, "router": {"password": "b"}}}
    assert not list(path.parent.glob("*.tmp"))


@pytest.mark.asyncio
async def test_credentials_endpoint_writes_secrets_0600(tmp_path, monkeypatch, app_state):
    path = tmp_path / "secrets.json"
    monkeypatch.setattr(secrets_module, "SECRETS_PATH", path)
    app_state.devices = _owner_devices()
    async with _client() as ac:
        res = await ac.post("/api/devices/modem/credentials", json={"place": place_of(app_state, "modem"), "password": "pw"})
    assert res.status_code == 200
    assert_mode(path, 0o600)


# -- rate limits --------------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_credentials_rate_limited(tmp_path, monkeypatch, app_state):
    monkeypatch.setattr(secrets_module, "SECRETS_PATH", tmp_path / "secrets.json")
    app_state.devices = _owner_devices()
    async with _client() as ac:
        codes = [(await ac.post("/api/devices/router/credentials", json={"place": place_of(app_state, "router"), "password": "pw"})).status_code for _ in range(6)]
    assert codes[:5] == [200] * 5 and codes[5] == 429


# -- credential payloads ------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize("body", [
    {"password": 12345},
    {"password": ""},
    {"password": "x" * 257},
    {},
    {"password": "pw", "username": "u" * 65},
], ids=["non-string", "empty", "oversized", "missing", "long-username"])
async def test_credentials_payload_is_validated_before_anything_is_written(body, app_state):
    written = []
    app_state.secret_store = SimpleNamespace(path="secrets.json", write=written.append)
    async with _client() as ac:
        codes = [(await ac.post(path, json=body)).status_code
                 for path in ("/api/devices/modem/credentials", "/api/devices/router/credentials")]
    assert codes == [422, 422]
    assert written == []


@pytest.mark.asyncio
async def test_valid_credentials_reach_the_handler(app_state):
    written = []
    app_state.secret_store = SimpleNamespace(path="secrets.json", write=written.append)
    app_state.devices = _owner_devices()
    async with _client() as ac:
        modem = await ac.post("/api/devices/modem/credentials", json={"place": place_of(app_state, "modem"), "password": "pw"})
        router = await ac.post("/api/devices/router/credentials", json={"place": place_of(app_state, "router"), "username": "root", "password": "pw2"})
    assert modem.status_code == 200 and router.status_code == 200
    assert written == [
        {"devices": {"modem": {"username": "admin", "password": "pw"}},
         "bound": {"devices": {"modem": binding.device_place(app_state.devices.get("modem").config)}}},
        {"devices": {"router": {"username": "root", "password": "pw2"}},
         "bound": {"devices": {"router": binding.device_place(app_state.devices.get("router").config)}}},
    ]


# -- profile --------------------------------------------------------------------------------------

def test_session_cookie_is_pengumons_and_the_old_format_is_refused():
    """The cookie name and signing purpose are this app's own; the cookie from before signed sessions (a fixed HMAC
    of the token) no longer signs anyone in."""
    assert SESSION_COOKIE == "pg_session" and security.PROFILE.session_purpose == "pg-session-v1"
    cfg = SecurityConfig(access_token="tok")
    assert cfg.session_valid(cfg.issue_session())
    assert not cfg.session_valid(hmac.new(b"tok", b"pg-session-v1", hashlib.sha256).hexdigest())


def test_sign_out_everywhere_is_kept_in_the_data_directory():
    assert isinstance(security_config.session_store, FileSessionStore)
    assert security_config.session_store.path == SESSIONS_PATH == paths.sessions_path()


@pytest.fixture
def sessions(monkeypatch, tmp_path):
    """The real app with a token, its sign-out-everywhere file in tmp_path."""
    store = FileSessionStore(tmp_path / "data" / "sessions.json")
    monkeypatch.setattr(security_config, "access_token", TOKEN)
    monkeypatch.setattr(security_config, "session_store", store)
    return store


def _signed_in(seconds_ago: float = 1.0) -> str:
    """A cookie the app issued `seconds_ago` (made directly: the app's login throttle is shared by every test here)."""
    return security_config.issue_session(now_ms=int((time.time() - seconds_ago) * 1000))


def _cookie(value: str) -> dict:
    return {"Cookie": f"{SESSION_COOKIE}={value}"}


@pytest.mark.asyncio
async def test_info_tells_the_page_whether_to_offer_sign_out(sessions, monkeypatch):
    async with _client() as ac:
        value = _signed_in()
        by_cookie = (await ac.get("/api/info", headers=_cookie(value))).json()
        assert by_cookie["session"] == {"sign_out": True, "sign_out_everywhere": True}
        by_bearer = (await ac.get("/api/info", headers={"Authorization": f"Bearer {TOKEN}"})).json()
        assert by_bearer["session"] == {"sign_out": False, "sign_out_everywhere": False}
        monkeypatch.setattr(security_config, "access_token", "")
        assert (await ac.get("/api/info")).json()["session"] == {"sign_out": False, "sign_out_everywhere": False}


@pytest.mark.asyncio
async def test_sign_out_and_sign_out_everywhere(sessions):
    async with _client() as ac:
        mine, other = _signed_in(2), _signed_in(1)
        out = await ac.post("/logout", headers={"Origin": "http://test", **_cookie(mine)})
        assert out.status_code == 303 and out.headers["location"] == "/login" and "Max-Age=0" in out.headers["set-cookie"]
        assert (await ac.get("/api/status", headers=_cookie(mine))).status_code == 401  # a copy of it is refused too
        assert (await ac.get("/api/status", headers=_cookie(other))).status_code != 401
        everywhere = await ac.post("/logout?everywhere=1", headers={"Origin": "http://test", **_cookie(other)})
        assert everywhere.status_code == 303
        assert (await ac.get("/api/status", headers=_cookie(other))).status_code == 401
        assert (await ac.get("/api/status", headers={"Authorization": f"Bearer {TOKEN}"})).status_code != 401
        assert json.loads(sessions.path.read_text())["not_before_ms"] > 0
        assert_mode(sessions.path, 0o600)
        cross = await ac.post("/logout?everywhere=1", headers={"Origin": "http://evil.example", **_cookie(other)})
        assert cross.status_code == 403


def test_websocket_refuses_a_cookie_signed_out_everywhere(sessions):
    client = TestClient(app)
    origin = {"Origin": "http://testserver"}
    value = _signed_in()
    with client.websocket_connect("/ws", headers={**origin, **_cookie(value)}) as ws:
        ws.close()
    sessions.revoke_all(int(time.time() * 1000))
    assert _ws_rejected(client, headers={**origin, **_cookie(value)}) == 1008


def test_env_prefix_is_pengumon(monkeypatch):
    monkeypatch.setenv("PENGUMON_ACCESS_TOKEN", "abc")
    monkeypatch.setenv("PENGUMON_MAX_BODY_BYTES", "99")
    cfg = SecurityConfig.from_env()
    assert cfg.access_token == "abc" and cfg.max_body_bytes == 99


@pytest.mark.asyncio
async def test_sign_in_page_and_rejections_carry_the_security_headers(monkeypatch):
    monkeypatch.setattr(security_config, "access_token", TOKEN)
    async with _client() as ac:
        responses = [await ac.get("/login"), await ac.get("/api/status"),
                     await ac.get("/api/status", headers={"Host": "evil.example"})]
    assert [r.status_code for r in responses] == [200, 401, 421]
    for res in responses:
        assert "frame-ancestors 'self'" in res.headers["content-security-policy"]
        assert res.headers["x-frame-options"] == "SAMEORIGIN"
        assert res.headers["referrer-policy"] == "strict-origin-when-cross-origin"
        assert res.headers.get_list("cache-control") == ["no-store"]
        assert "x-xss-protection" not in res.headers
    assert "Pengumon - sign in" in responses[0].text


@pytest.mark.asyncio
async def test_non_ascii_credentials_are_unauthorized_not_an_error(monkeypatch):
    monkeypatch.setattr(security_config, "access_token", TOKEN)
    async with _client() as ac:
        res = await ac.get("/api/status", headers={"Authorization": "Bearer caf\u00e9".encode("latin-1")})
        assert res.status_code == 401
        assert (await ac.post("/login", data={"token": "caf\u00e9"})).status_code == 401


@pytest.mark.asyncio
async def test_a_request_path_cannot_forge_a_log_line_or_fill_the_log(caplog):
    """Anyone may choose the path of a request that is refused: in the log it is one short line, with nothing raw in it."""
    async with _client() as ac:
        for path in ("/x%0A2026-01-01 [ERROR] forged%1B[31m", "/" + "a" * 5000):
            res = await ac.post(path, headers={"Origin": "http://evil.example"})
            assert res.status_code == 403
    lines = [r.getMessage() for r in caplog.records if "cross-origin" in r.getMessage()]
    assert len(lines) == 2
    assert all("\n" not in line and "\x1b" not in line and len(line) < 400 for line in lines)


# -- viewing without the token (PENGUMON_VIEW_WITHOUT_TOKEN) -------------------------------------------------------

@pytest.fixture
def viewers(monkeypatch):
    """The real app with a token and viewing without it on."""
    monkeypatch.setattr(security_config, "access_token", TOKEN)
    monkeypatch.setattr(security_config, "view_without_token", True)


BEARER = {"Authorization": f"Bearer {TOKEN}"}


def _routes(methods):
    """Every route of the real app (its OpenAPI schema) with one of `methods`, its path parameters filled in."""
    fill = {"device_id": "modem", "target_id": "t1", "job_id": "j1", "incident_id": "1", "preview_id": "p1", "client": "k1", "repeat": "292-2"}
    found = []
    for path, operations in app.openapi()["paths"].items():
        for method in operations:
            if method.upper() in methods:
                for name, value in fill.items():
                    path = path.replace("{%s}" % name, value)
                assert "{" not in path, f"fill in the parameter of {path}"
                found.append((method.upper(), path))
    return found


def test_viewing_is_off_by_default(monkeypatch):
    monkeypatch.delenv("PENGUMON_VIEW_WITHOUT_TOKEN", raising=False)
    assert SecurityConfig.from_env().view_without_token is False
    monkeypatch.setenv("PENGUMON_VIEW_WITHOUT_TOKEN", "1")
    monkeypatch.setenv("PENGUMON_ACCESS_TOKEN", "abc")
    cfg = SecurityConfig.from_env()
    assert cfg.view_without_token is True and cfg.describe()["view_without_token"] is True


@pytest.mark.asyncio
async def test_with_viewing_off_a_token_still_protects_every_read(monkeypatch):
    monkeypatch.setattr(security_config, "access_token", TOKEN)
    async with _client() as ac:
        for path in ("/api/status", "/api/info", "/api/path", "/api/targets", "/metrics"):
            assert (await ac.get(path)).status_code == 401, path


@pytest.mark.asyncio
async def test_a_viewer_sees_the_dashboard(viewers):
    async with _client() as ac:
        page = await ac.get("/", headers={"Accept": "text/html"})
        assert page.status_code == 200 and "<html" in page.text.lower()
        for path in ("/api/status", "/api/info", "/api/path", "/api/targets", "/api/incidents", "/api/outages",
                     "/api/devices", "/api/features", "/api/notifications", "/metrics"):
            assert (await ac.get(path)).status_code != 401, path
        info = (await ac.get("/api/info")).json()
        assert info["can_edit"] is False and info["session"] == {"sign_out": False, "sign_out_everywhere": False}
        assert (await ac.get("/api/info", headers=BEARER)).json()["can_edit"] is True


@pytest.mark.asyncio
async def test_info_says_everyone_can_edit_without_a_token():
    async with _client() as ac:
        assert (await ac.get("/api/info")).json()["can_edit"] is True


@pytest.mark.asyncio
async def test_a_viewer_cannot_change_anything(viewers, tmp_path, monkeypatch, app_state):
    """Every POST/PUT/DELETE/PATCH route of the app (found from the app itself, so a new one is covered too) refuses a
    viewer, from the page (same origin) or not; nothing is written."""
    monkeypatch.setattr(secrets_module, "SECRETS_PATH", tmp_path / "secrets.json", raising=False)
    changing = _routes({"POST", "PUT", "DELETE", "PATCH"})
    assert ("POST", "/api/devices/modem/credentials") in changing and ("PUT", "/api/path") in changing
    assert ("POST", "/api/targets") in changing and ("POST", "/api/notifications/test") in changing
    async with _client() as ac:
        for method, path in changing:
            for headers in ({"Origin": "http://test"}, {}):
                res = await ac.request(method, path, json={}, headers=headers)
                assert res.status_code == 401, (method, path, res.status_code)
                assert res.headers["www-authenticate"] == 'Bearer realm="pengumon"'
        # the same requests with the token get past the guard (whatever the route makes of an empty body)
        for method, path in changing:
            res = await ac.request(method, path, json={}, headers={"Origin": "http://test", **BEARER})
            assert res.status_code != 401, (method, path)
    assert not (tmp_path / "secrets.json").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/path/export", "/api/path/export/", "//api/path/export", "/API/PATH/EXPORT",
                                  "/api/devices/modem/credentials", "/api/devices/router/credentials/",
                                  "/docs", "/openapi.json", "/redoc"])
async def test_a_viewer_cannot_read_the_export_or_credentials(viewers, path):
    async with _client() as ac:
        res = await ac.get(path)
        assert res.status_code == 401, (path, res.status_code)
        assert "targets:" not in res.text
        page = await ac.get(path, headers={"Accept": "text/html"})
        assert page.status_code == 303 and page.headers["location"] == "/login"


@pytest.mark.asyncio
async def test_the_token_still_reads_the_export(viewers, app_state):
    async with _client() as ac:
        assert (await ac.get("/api/path/export", headers=BEARER)).status_code != 401


def test_a_viewer_gets_the_live_stream_but_cannot_send(viewers, monkeypatch):
    """The live socket accepts a viewer; what a viewer sends never reaches the app (homeguard drops it). The app's
    socket reads client text but acts on one thing only (api/live.py): {"resync": true} makes the server send that
    connection a full message; no other message changes anything."""
    from pengumon.live.ws import ws_manager

    client = TestClient(app)
    origin = {"Origin": "http://testserver"}
    received = []
    from pengumon.api import live

    original = live.WebSocket.receive_text

    async def spy(self):
        text = await original(self)
        received.append(text)
        return text

    monkeypatch.setattr(live.WebSocket, "receive_text", spy)
    with client.websocket_connect("/ws", headers=origin) as ws:
        assert len(ws_manager.active_connections) >= 1
        ws.send_text("anything")
        ws.close()
    with client.websocket_connect("/ws", headers={**origin, **BEARER}) as ws:
        ws.send_text("from the owner")
        ws.close()
    assert received == ["from the owner"]
    assert _ws_rejected(client, headers={"Origin": "http://evil.example"}) == 1008


def test_the_viewer_policy_keeps_the_writes_and_secrets_out():
    policy = security.VIEWER_POLICY
    assert security.PROFILE.viewer_policy is policy
    assert set(policy.methods) <= {"GET", "HEAD"} and policy.websockets == ("/ws",)
    for path in ("/api/path/export", "/api/devices/x/credentials", "/api/devices/x/credentials/test"):
        assert not policy.permits("GET", path), path
    for method in ("POST", "PUT", "DELETE", "PATCH"):
        assert not policy.permits(method, "/api/path")


@pytest.mark.asyncio
async def test_an_endpoint_rate_limit_counts_an_ipv6_client_by_its_slash_64():
    """Rotating addresses inside one /64 gave a new bucket each time; an IPv4 client is still counted per address."""
    from fastapi import HTTPException

    def request(host):
        return SimpleNamespace(client=SimpleNamespace(host=host))

    limit = security.rate_limit("test_v6", 3, 60)
    for i in range(3):
        await limit(request(f"2001:db8:1:2::{i + 1}"))           # three addresses of one /64: three calls
    with pytest.raises(HTTPException) as e:
        await limit(request("2001:db8:1:2:aaaa:bbbb:cccc:dddd"))  # a fourth address of the same /64
    assert e.value.status_code == 429
    await limit(request("2001:db8:1:3::1"))                      # another /64 has its own bucket
    await limit(request("192.0.2.1"))
    await limit(request("192.0.2.2"))                            # IPv4: per address
    await limit(request("192.0.2.3"))
    with pytest.raises(HTTPException):
        for _ in range(3):
            await limit(request("192.0.2.1"))
    await limit(request("::ffff:198.51.100.7"))                  # an IPv4-mapped address counts as the IPv4 one
    await limit(request("198.51.100.7"))
    await limit(request("::ffff:198.51.100.7"))
    with pytest.raises(HTTPException):
        await limit(request("198.51.100.7"))
