"""One answer for "this needs the password" (docs/api.md): the routes only someone who may change settings can use
(a backup, the storage figures, a kept settings version, a kept path version) refuse a viewer with 401 (signing in with
the password would let them in) and the read token with 403 (nothing it can do would), as the middleware does for the
routes in the viewer policy's deny list. The handler's own check (`require_editor`) is the second line for the ones in
that list and the only one for the kept versions."""

import pytest
from fastapi import HTTPException, Request
from httpx import ASGITransport, AsyncClient

from pengumon import security
from pengumon.api import backup, path, settings, storage
from pengumon.main import app, security_config
from pengumon.state import AppState

TOKEN, READ = "example-token-owner", "pgr_made-up-for-refusals"
BEARER, READER = {"Authorization": f"Bearer {TOKEN}"}, {"Authorization": f"Bearer {READ}"}
WHO = [("viewer", 401), ("public", 401), (None, 401), ("reader", 403)]  # what homeguard calls how a request got in


def _call(handler, auth):
    scope = {"type": "http", "method": "GET", "path": "/", "headers": [], "app": app,
             "homeguard": {"auth": auth} if auth else {}}
    return handler(Request(scope))


@pytest.mark.parametrize("auth, status", WHO)
@pytest.mark.parametrize("name, handler", [
    ("backup", lambda r: backup.get_backup(r, AppState())),
    ("storage", lambda r: storage.get_storage(r, AppState())),
    ("settings version", lambda r: settings.get_settings_version(1, r, AppState())),
    ("path version", lambda r: path.get_version(r, AppState(), 1)),
], ids=lambda v: v if isinstance(v, str) else "")
async def test_every_handler_refuses_a_viewer_with_401_and_the_read_token_with_403(name, handler, auth, status):
    with pytest.raises(HTTPException) as refused:
        await _call(handler, auth)
    assert refused.value.status_code == status, name
    assert refused.value.detail, name


async def test_over_http_a_viewer_gets_401_and_the_read_token_403_on_all_four(repo, app_state, monkeypatch):
    app_state.repository = repo
    monkeypatch.setattr(security_config, "access_token", TOKEN)
    monkeypatch.setattr(security_config, "read_token_hash", security.read_token_digest(READ))
    monkeypatch.setattr(security_config, "view_without_token", True)
    monkeypatch.setattr(security_config, "allowed_hosts", [])
    monkeypatch.setattr(security_config, "allowed_origins", [])
    routes = ["/api/backup", "/api/storage", "/api/settings/versions/1", "/api/path/versions/1"]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        viewer = [(await ac.get(r)).status_code for r in routes]
        reader = [(await ac.get(r, headers=READER)).status_code for r in routes]
    assert viewer == [401] * 4 and reader == [403] * 4


def test_the_helper_lets_whoever_may_edit_through():
    for auth in ("open", "bearer", "cookie"):
        request = Request({"type": "http", "method": "GET", "path": "/", "headers": [], "homeguard": {"auth": auth}})
        assert security.require_editor(request, "x") is None
