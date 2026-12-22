"""A stored secret is only sent where it was entered (pengumon.secret_binding; security review 2, H1, M2, L3).

Anyone who may change settings (anyone on the network without a password, or a browser left signed in) must not be able
to receive the router's password by moving the device's address, a webhook's header secret by naming it from a webhook
of theirs or by re-pointing the webhook, or the ntfy token by pointing ntfy elsewhere. With a password in force, such a
save also needs the current password. Each path that changes these is here: PUT /api/settings as a save, a restored
version and an imported file; the device credentials route; the first start after an upgrade (no bindings yet); the
environment's secrets, pinned at start."""

import json

import pytest
from httpx import ASGITransport, AsyncClient

from pengumon import secret_binding as binding
from pengumon import security
from pengumon.devices.registry import build_device
from pengumon.devices.settings import DeviceConfig
from pengumon.main import app, security_config
from pengumon.notify.channels import build_channels
from pengumon.notify.settings import NotificationsConfig, WebhookConfig, http_url, link_local_host
from pengumon.secrets import CredentialSources, SecretStore, credential_updates
from pengumon.services.settings import ServiceCheckConfig

from settings_helpers import OWNER_SHAPED, make_manager

TOKEN = "example-token"
ROUTER_PW = "RouterSecret-123"
HA_TOKEN = "Bearer HA-LONG-LIVED-TOKEN"
NTFY_TOKEN = "tk_ntfy_secret"
ROUTER = '["asuswrt","http://192.168.88.1:80",true,null]'  # the place of OWNER_SHAPED's router


@pytest.fixture(autouse=True)
def _open(monkeypatch):
    monkeypatch.setattr(security_config, "access_token", "")
    monkeypatch.setattr(security_config, "allowed_hosts", [])
    monkeypatch.setattr(security_config, "allowed_origins", [])
    monkeypatch.setattr(security_config, "view_without_token", False)
    for name in ("PENGUMON_NOTIFY_URL", "PENGUMON_NOTIFY_TOKEN"):
        monkeypatch.delenv(name, raising=False)


def _client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def _with_password(monkeypatch) -> dict:
    """A password in force and a signed-in browser's cookie (a copied cookie: it does not know the password)."""
    monkeypatch.setattr(security_config, "access_token", TOKEN)
    return {"Cookie": f"{security.SESSION_COOKIE}={security_config.issue_session()}"}


async def _install(app_state, tmp_path, text=OWNER_SHAPED, **kwargs):
    manager, _ = await make_manager(tmp_path, text, **kwargs)
    app_state.config, app_state.repository = manager.config, manager.repository
    app_state.settings, app_state.secret_store = manager, manager.secrets
    return manager


def _shown(manager) -> dict:
    """secret_shown as the page sends it: the tag of every URL slot as GET /api/settings showed it (review 5, R1)."""
    return {slot: manager.slot_tag(slot) for slot in manager.slots() if slot.endswith(".url")}


def _stored(tmp_path) -> dict:
    return json.loads((tmp_path / "secrets.json").read_text())


def _moved(manager, device_id="router", **change) -> list:
    items = manager.list_items("devices")
    for item in items:
        if item["id"] == device_id:
            item.update(change)
    return items


def _resolve(manager, device_id="router", env=None):
    """The credentials the devices component would build the device with now (a fresh start of the sources)."""
    sources = CredentialSources(env=env or {}, secrets_dir=None, store=manager.secrets)
    cfg = next(d for d in manager.config.devices if d.id == device_id)
    return sources.resolve(cfg)


# --- origins --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("url, origin", [
    ("http://192.168.1.1", "http://192.168.1.1:80"),
    ("HTTP://Router.LAN:80/path?x", "http://router.lan:80"),
    ("https://h.example.com/a/b", "https://h.example.com:443"),
    ("https://h.example.com:8443", "https://h.example.com:8443"),
    ("snmp://192.0.2.1", "snmp://192.0.2.1:161"),
    ("http://[FE80::1]:8080/", "http://[fe80::1]:8080"),
    ("not a url", None), ("", None), (None, None), ("http://h:99999", None),
])
def test_an_origin_is_scheme_host_and_port(url, origin):
    assert binding.url_origin(url) == origin


# --- device credentials ----------------------------------------------------------------------------------------------

def _device(**kw) -> DeviceConfig:
    return DeviceConfig(**{"id": "router", "driver": "asuswrt", "url": "http://192.168.1.1", **kw})


@pytest.mark.parametrize("change", [
    {"url": "http://192.0.2.66"}, {"url": "http://192.168.1.1:8080"}, {"url": "https://192.168.1.1"},
    {"driver": "openwrt"}, {"url": "https://192.168.1.1", "tls": {"verify": False}},
])
def test_a_saved_password_is_used_only_at_the_place_it_was_saved_for(tmp_path, change):
    """H1: the router's admin password goes nowhere but the address, driver and certificate check it was saved with."""
    store = SecretStore(tmp_path / "secrets.json")
    store.write(credential_updates("router", "admin", ROUTER_PW, device=_device()))
    sources = CredentialSources(env={}, secrets_dir=None, store=store)
    sources.start([_device()])
    assert sources.resolve(_device()).password == ROUTER_PW
    assert sources.resolve(_device(url="http://192.168.1.1/other/path")).password == ROUTER_PW  # same origin
    moved = sources.resolve(_device(**change))
    assert moved.password is None and moved.password_source is None and moved.hold == binding.ENTER_AGAIN
    assert moved.username == "admin"  # the user name is not a secret: it stays


def test_a_device_built_at_a_new_place_has_no_password_and_says_why(tmp_path):
    store = SecretStore(tmp_path / "secrets.json")
    store.write(credential_updates("router", "admin", ROUTER_PW, device=_device()))
    sources = CredentialSources(env={}, secrets_dir=None, store=store)
    sources.start([_device()])
    device = build_device(_device(url="http://192.0.2.66"), secrets=sources)
    assert device.credentials_source is None and device.password_hold == binding.ENTER_AGAIN
    assert "changed, so its saved password was removed" in device.monitor.on_unconfigured(False).error_message
    device.set_credentials("admin", "typed-again")  # the owner enters it again
    assert device.password_hold is None


def test_the_environments_password_goes_only_where_it_was_bound_also_after_a_restart(tmp_path, caplog):
    """Review 3, F1: a password from the environment (or a secret file) cannot be removed by the page. It goes only to
    the place on record for it (where it was first used); a restart is no owner's choice and moves nothing, and a
    device added after its first start gets none of it."""
    env = {"PENGUMON_DEVICE_ROUTER_PASSWORD": ROUTER_PW}
    path = tmp_path / "secrets.json"

    def started(devices):
        sources = CredentialSources(env=env, secrets_dir=None, store=SecretStore(path))
        sources.start(devices)
        return sources

    sources = started([_device()])  # the first start: bound to where the router is now
    assert sources.resolve(_device()).password == ROUTER_PW
    moved = sources.resolve(_device(url="http://192.0.2.66"))
    assert moved.password is None and moved.hold == binding.CONFIRM
    assert moved.hold_source == "environment PENGUMON_DEVICE_ROUTER_PASSWORD"
    assert ROUTER_PW not in caplog.text and "Enter the same password with Set up" in caplog.text
    restarted = started([_device(url="http://192.0.2.66")])  # the settings point elsewhere now: a restart keeps the record
    assert restarted.resolve(_device(url="http://192.0.2.66")).password is None
    assert restarted.resolve(_device()).password == ROUTER_PW
    assert ROUTER_PW not in path.read_text()  # only a salted fingerprint of it


def test_a_device_added_after_the_environments_first_start_gets_its_password_only_from_set_up(tmp_path):
    env = {"PENGUMON_DEVICE_ROUTER_PASSWORD": ROUTER_PW}
    path = tmp_path / "secrets.json"
    first = CredentialSources(env=env, secrets_dir=None, store=SecretStore(path))
    first.start([])  # no router yet: the variable is on record, going nowhere
    assert first.resolve(_device()).password is None and first.resolve(_device()).hold == binding.CONFIRM
    second = CredentialSources(env=env, secrets_dir=None, store=SecretStore(path))
    second.start([_device()])  # added since: still nowhere after a restart
    assert second.resolve(_device()).password is None
    assert second.confirm(_device(), "a guess") == {}  # not the same: nothing
    assert second.resolve(_device()).password is None
    assert second.confirm(_device(), ROUTER_PW) == {"password": "environment PENGUMON_DEVICE_ROUTER_PASSWORD"}
    assert second.resolve(_device()).password == ROUTER_PW
    assert second.resolve(_device(url="http://192.0.2.66")).password is None  # the place it was confirmed for only


def test_a_changed_environment_value_keeps_the_places_on_record(tmp_path):
    """Review 4, N1: a new value of the variable (the owner rotated the router's password after something odd) is no
    proof that the owner chose where the router points now. It goes where the old one went; the new address gets it
    only from Set up."""
    path = tmp_path / "secrets.json"
    first = CredentialSources(env={"PENGUMON_DEVICE_ROUTER_PASSWORD": ROUTER_PW}, secrets_dir=None, store=SecretStore(path))
    first.start([_device()])
    moved = _device(url="http://192.0.2.66")  # an attacker moved it meanwhile
    changed = CredentialSources(env={"PENGUMON_DEVICE_ROUTER_PASSWORD": "a-new-one"}, secrets_dir=None,
                                store=SecretStore(path))
    changed.start([moved], first=False)
    assert changed.resolve(moved).password is None and changed.resolve(moved).hold == binding.CONFIRM
    assert changed.resolve(_device()).password == "a-new-one"
    assert changed.resolve(moved).last_used == "http://192.168.1.1:80"


def test_a_secret_files_password_is_bound_the_same_way(tmp_path):
    folder = tmp_path / "run"
    folder.mkdir()
    (folder / "pengumon_router_password").write_text(ROUTER_PW + "\n")
    path = tmp_path / "secrets.json"
    for devices in ([_device()], [_device(url="http://192.0.2.66")]):
        sources = CredentialSources(env={}, secrets_dir=folder, store=SecretStore(path))
        sources.start(devices)
    assert sources.resolve(_device(url="http://192.0.2.66")).password is None
    assert sources.resolve(_device()).password == ROUTER_PW
    assert "file:device:pengumon_router_password" in json.loads(path.read_text())["bound"]["sources"]


def test_a_password_entered_for_the_new_place_is_used_while_the_environments_is_held(tmp_path):
    env = {"PENGUMON_DEVICE_ROUTER_PASSWORD": ROUTER_PW}
    store = SecretStore(tmp_path / "secrets.json")
    sources = CredentialSources(env=env, secrets_dir=None, store=store)
    sources.start([_device()])
    new = _device(url="http://192.0.2.7")
    store.write(credential_updates("router", "admin", "typed-for-new", device=new))
    creds = sources.resolve(new)
    assert creds.password == "typed-for-new" and creds.hold is None


def test_the_start_binds_saved_passwords_from_a_release_without_bindings(tmp_path):
    path = tmp_path / "secrets.json"
    path.write_text(json.dumps({"devices": {"router": {"username": "admin", "password": ROUTER_PW}}}))
    store = SecretStore(path)
    sources = CredentialSources(env={}, secrets_dir=None, store=store)
    sources.start([_device()])
    assert sources.resolve(_device()).password == ROUTER_PW
    assert json.loads(path.read_text())["bound"]["devices"]["router"] == binding.device_place(_device())
    assert sources.resolve(_device(url="http://192.0.2.66")).password is None


# --- PUT /api/settings: devices --------------------------------------------------------------------------------------

async def test_moving_a_device_removes_its_saved_password_and_keeps_the_user_name(app_state, tmp_path):
    """Without a password (open mode) there is nobody to ask: the move itself costs the stored password."""
    manager = await _install(app_state, tmp_path, secrets={"devices": {"router": {"username": "root",
                                                                                   "password": ROUTER_PW}}})
    assert _stored(tmp_path)["bound"]["devices"]["router"] == ROUTER  # bound at the start (upgrade)
    async with _client() as ac:
        checked = await ac.post("/api/settings/validate", json={"lists": {"devices": _moved(manager, url="http://192.0.2.66")}})
        saved = await ac.put("/api/settings", json={"base_revision": 1,
                                                    "lists": {"devices": _moved(manager, url="http://192.0.2.66")}})
    assert any("Saving removes the saved password of router" in w["message"] for w in checked.json()["warnings"])
    assert saved.status_code == 200, saved.text
    stored = _stored(tmp_path)
    assert stored["devices"]["router"] == {"username": "root"}
    assert binding.is_enter_again(stored["bound"]["devices"]["router"])
    creds = _resolve(manager)
    assert creds.password is None and creds.hold == binding.ENTER_AGAIN and creds.username == "root"


async def test_a_change_that_keeps_the_place_keeps_the_password(app_state, tmp_path):
    manager = await _install(app_state, tmp_path, secrets={"devices": {"router": {"password": ROUTER_PW}}})
    async with _client() as ac:
        saved = await ac.put("/api/settings", json={"base_revision": 1, "lists": {"devices": _moved(
            manager, model="Renamed", poll_interval_seconds=30, url="http://192.168.88.1/")}})
    assert saved.status_code == 200, saved.text
    assert _stored(tmp_path)["devices"]["router"]["password"] == ROUTER_PW and _resolve(manager).password == ROUTER_PW


@pytest.mark.parametrize("source", ["save", "restore", "yaml_import"])
async def test_with_a_password_moving_a_device_with_credentials_needs_the_current_one(app_state, tmp_path,
                                                                                     monkeypatch, source):
    """M2/H1: a copied cookie cannot move the router (nor restore or import a version that moves it)."""
    manager = await _install(app_state, tmp_path, secrets={"devices": {"router": {"password": ROUTER_PW}}})
    cookie = _with_password(monkeypatch)
    lists = {"devices": _moved(manager, url="http://192.0.2.66")}
    async with _client() as ac:
        refused = await ac.put(f"/api/settings?source={source}", json={"base_revision": 1, "lists": lists},
                               headers=cookie)
        wrong = await ac.put(f"/api/settings?source={source}", json={"base_revision": 1, "lists": lists,
                                                                    "current_password": "a-guess-1"}, headers=cookie)
        assert manager.revision == 1 and _stored(tmp_path)["devices"]["router"]["password"] == ROUTER_PW
        ok = await ac.put(f"/api/settings?source={source}", json={"base_revision": 1, "lists": lists,
                                                                 "current_password": TOKEN}, headers=cookie)
    body = refused.json()
    assert refused.status_code == 403 and body["errors"] == [{"where": "current_password", "message": body["detail"]}]
    assert "Enter the current password" in body["detail"]
    assert wrong.status_code == 403 and "not right" in wrong.json()["detail"]
    assert ok.status_code == 200, ok.text
    assert "router" not in _stored(tmp_path).get("devices", {})  # moved: the password still goes


async def test_with_a_password_other_device_changes_ask_nothing(app_state, tmp_path, monkeypatch):
    """A device without credentials may move, and one with credentials may change anything but its place."""
    manager = await _install(app_state, tmp_path, secrets={"devices": {"router": {"password": ROUTER_PW}}})
    cookie = _with_password(monkeypatch)
    async with _client() as ac:
        modem = await ac.put("/api/settings", json={"base_revision": 1, "lists": {"devices": _moved(
            manager, "modem", url="http://192.0.2.70")}}, headers=cookie)
        router = await ac.put("/api/settings", json={"base_revision": 2, "lists": {"devices": _moved(
            manager, model="Upstairs")}}, headers=cookie)
    assert modem.status_code == 200 and router.status_code == 200, (modem.text, router.text)


async def test_the_environments_password_makes_a_move_need_the_current_password(app_state, tmp_path, monkeypatch):
    manager = await _install(app_state, tmp_path, environ={"PENGUMON_DEVICE_ROUTER_PASSWORD": ROUTER_PW})
    cookie = _with_password(monkeypatch)
    async with _client() as ac:
        res = await ac.put("/api/settings", json={"base_revision": 1, "lists": {"devices": _moved(
            manager, url="https://192.168.88.1", tls={"verify": False})}}, headers=cookie)
    assert res.status_code == 403 and res.json()["errors"][0]["where"] == "current_password"


async def test_the_credentials_route_binds_the_password_to_the_device_as_it_is(app_state, tmp_path):
    from device_helpers import place_of, build_router
    from pengumon.devices.registry import DeviceRegistry
    store = SecretStore(tmp_path / "secrets.json")
    app_state.devices, app_state.secret_store = DeviceRegistry([build_router(url="http://192.168.88.1")]), store
    async with _client() as ac:
        await ac.post("/api/devices/router/credentials", json={"place": place_of(app_state, "router"), "username": "admin", "password": ROUTER_PW})
    assert _stored(tmp_path)["bound"]["devices"]["router"] == ROUTER
    listed = None
    async with _client() as ac:
        listed = (await ac.get("/api/devices")).json()[0]
    assert listed["password_hold"] is None


async def test_the_device_list_says_a_device_needs_its_password_again(app_state, tmp_path):
    from pengumon.devices.registry import DeviceRegistry
    store = SecretStore(tmp_path / "secrets.json")
    store.write(credential_updates("router", "admin", ROUTER_PW, device=_device()))
    sources = CredentialSources(env={}, secrets_dir=None, store=store)
    sources.start([_device()])
    app_state.devices = DeviceRegistry([build_device(_device(url="http://192.0.2.66"), secrets=sources)])
    async with _client() as ac:
        listed = (await ac.get("/api/devices?configured=true")).json()[0]
    assert (listed["has_credentials"], listed["password_hold"]) == (False, "enter_again")


# --- PUT /api/settings: webhooks and their header secrets ---------------------------------------------------------------

async def _with_webhook(app_state, tmp_path):
    """The owner's Home Assistant webhook with a header secret, saved as the page saves it."""
    manager = await _install(app_state, tmp_path)
    hook = {"id": "ha", "name": "Home Assistant", "format": "json", "headers": {"Authorization": "secret:ha_token"}}
    async with _client() as ac:
        res = await ac.put("/api/settings", json={
            "base_revision": 1, "lists": {"webhooks": [hook]},
            "secrets": {"webhook.ha.url": "http://192.0.2.10:8123/api/webhook/x", "webhook_header.ha_token": HA_TOKEN}})
    assert res.status_code == 200, res.text
    assert _stored(tmp_path)["bound"]["webhooks"]["ha_token"] == '[["ha","http://192.0.2.10:8123/api/webhook/x"]]'
    return manager, hook


def _senders(manager):
    """The webhooks the notifier would send to now, with their headers (as the notify component builds them)."""
    return build_channels(manager.config.notifications, manager.secrets, {}, None, manager.secret_value,
                          manager.ntfy_token_for, manager.header_secret_for).senders


async def test_another_webhook_cannot_use_a_header_secret_typed_for_one(app_state, tmp_path):
    """poc_webhook_secret.py: a new webhook naming the stored secret is refused until the secret is typed again."""
    manager, hook = await _with_webhook(app_state, tmp_path)
    evil = {"id": "evil", "name": "x", "format": "json", "headers": {"X-Leak": "secret:ha_token"}}
    async with _client() as ac:
        res = await ac.put("/api/settings", json={"base_revision": 2, "lists": {"webhooks": [hook, evil]},
                                                  "secrets": {"webhook.evil.url": "http://192.0.2.99/"}})
        retyped = await ac.put("/api/settings", json={
            "base_revision": 2, "lists": {"webhooks": [hook, evil]},
            "secrets": {"webhook.evil.url": "http://192.0.2.99/", "webhook_header.ha_token": "typed by them"}})
    assert res.status_code == 422
    assert {"where": "secrets.webhook_header.ha_token", "message": (
        "Enter this header secret again: it was entered for another webhook or address, and is only sent there.")} \
        in res.json()["errors"]
    # whoever types it sends their own value, not the owner's
    assert retyped.status_code == 200 and HA_TOKEN not in json.dumps([s._headers for s in _senders(manager)])


@pytest.mark.parametrize("url, ok", [
    ("http://192.0.2.99:8123/api/webhook/x", False),  # another host
    ("https://192.0.2.10:8123/api/webhook/x", False),  # another scheme
    ("http://192.0.2.10:9000/api/webhook/x", False),  # another port
    ("http://192.0.2.10:8123/api/webhook/other", False),  # the same server, another path (review 3, F4)
    ("http://192.0.2.10:8123/api/webhook/x?tenant=2", False),  # a query
    ("http://192.0.2.10:8123/api/webhook/x", True),  # the same URL
])
async def test_re_pointing_a_webhook_needs_its_header_secret_typed_again(app_state, tmp_path, url, ok):
    _, hook = await _with_webhook(app_state, tmp_path)
    async with _client() as ac:
        res = await ac.put("/api/settings", json={"base_revision": 2, "lists": {"webhooks": [hook]},
                                                  "secrets": {"webhook.ha.url": url}})
    assert (res.status_code == 200) is ok, res.text
    if not ok:
        assert [e["where"] for e in res.json()["errors"]] == ["secrets.webhook_header.ha_token"]


async def test_a_header_secret_is_sent_only_to_its_webhook_even_if_the_store_says_otherwise(app_state, tmp_path):
    """The send itself checks the binding too: a binding that no longer fits (a downgrade, a file edited by hand)
    leaves the webhook out instead of sending the secret."""
    manager, _ = await _with_webhook(app_state, tmp_path)
    [sender] = _senders(manager)
    assert sender._headers == {"Authorization": HA_TOKEN}
    manager.secrets.write({"webhook_urls": {"ha": "http://192.0.2.99/collect"}})  # moved behind the page's back
    manager.config.notifications.webhooks[0] = WebhookConfig(**{**manager.config.notifications.webhooks[0].model_dump(),
                                                               "url": "http://192.0.2.99/collect"})
    assert _senders(manager) == []
    assert manager.header_secret_for("ha_token", "ha", "http://192.0.2.10:8123/api/webhook/x") == HA_TOKEN
    assert manager.header_secret_for("ha_token", "ha", "http://192.0.2.10:8123/tenant/other") is None
    assert manager.header_secret_for("ha_token", "evil", "http://192.0.2.10:8123/api/webhook/x") is None


async def test_removing_a_webhook_removes_its_header_secret_and_binding(app_state, tmp_path):
    await _with_webhook(app_state, tmp_path)
    async with _client() as ac:
        res = await ac.put("/api/settings", json={"base_revision": 2, "lists": {"webhooks": []}})
    assert res.status_code == 200
    stored = _stored(tmp_path)
    assert "webhooks" not in stored and "webhooks" not in stored.get("bound", {})


@pytest.mark.parametrize("source", ["save", "restore", "yaml_import"])
async def test_with_a_password_adding_or_re_pointing_a_webhook_needs_the_current_one(app_state, tmp_path, monkeypatch,
                                                                                    source):
    """M2 (poc_channel_survives.py): a copied cookie cannot plant an alert channel that outlives a password change."""
    manager, hook = await _with_webhook(app_state, tmp_path)
    cookie = _with_password(monkeypatch)
    backup = {"id": "backup-hook", "name": "Backup", "format": "json"}
    async with _client() as ac:
        planted = await ac.put(f"/api/settings?source={source}", json={
            "base_revision": 2, "lists": {"webhooks": [hook, backup]},
            "secrets": {"webhook.backup-hook.url": "http://192.0.2.99/"}}, headers=cookie)
        re_pointed = await ac.put(f"/api/settings?source={source}", json={
            "base_revision": 2, "secrets": {"webhook.ha.url": "http://192.0.2.10:8123/api/webhook/y",
                                            "webhook_header.ha_token": HA_TOKEN}}, headers=cookie)
        same = await ac.put(f"/api/settings?source={source}", json={
            "base_revision": 2, "secrets": {"webhook.ha.url": "http://192.0.2.10:8123/api/webhook/x"}}, headers=cookie)
        removed = await ac.put(f"/api/settings?source={source}", json={"base_revision": 2, "lists": {"webhooks": []}},
                               headers=cookie)
    assert planted.status_code == 403 and planted.json()["errors"][0]["where"] == "current_password"
    assert re_pointed.status_code == 403
    assert same.status_code == 200 and removed.status_code == 200  # the same address, or one less: nothing to ask
    async with _client() as ac:
        ok = await ac.put("/api/settings", json={
            "base_revision": manager.revision, "lists": {"webhooks": [backup]},
            "secrets": {"webhook.backup-hook.url": "http://192.0.2.99/"}, "current_password": TOKEN}, headers=cookie)
    assert ok.status_code == 200, ok.text


async def test_an_environment_header_secret_goes_only_where_it_was_bound_until_typed_the_same(app_state, tmp_path):
    """Review 3, F1 for header secrets: one from the environment goes only to the webhooks (and URLs) on record for it,
    also after a restart; another webhook gets it when the owner types the same value in its box."""
    from settings_helpers import WEBHOOKS
    env = {"PENGUMON_WEBHOOK_SECRET_HA_TOKEN": HA_TOKEN}
    manager = await _install(app_state, tmp_path, OWNER_SHAPED + WEBHOOKS, environ=env)
    home = manager.list_items("webhooks")[0]
    home_url = manager.secret_value(f"webhook.{home['id']}.url")
    assert manager.header_secret_for("ha_token", home["id"], home_url) == HA_TOKEN
    evil = {"id": "evil", "name": "x", "format": "json", "headers": {"X-Leak": "secret:ha_token"}}
    async with _client() as ac:
        res = await ac.put("/api/settings", json={"base_revision": 1, "lists": {"webhooks": [home, evil]},
                                                  "secrets": {"webhook.evil.url": "http://192.0.2.99/"}})
        assert res.status_code == 200, res.text  # the page cannot remove it: saved, and held
        state = (await ac.get("/api/settings")).json()["secrets"]["webhook_header.ha_token"]
        assert state["held"] is True
        wrong = await ac.put("/api/settings", json={"base_revision": 2, "secret_shown": _shown(manager),
                                                    "secrets": {"webhook_header.ha_token": "a guess"}})
        assert wrong.status_code == 400 and "type that same value" in wrong.text
    assert manager.header_secret_for("ha_token", "evil", "http://192.0.2.99/") is None
    assert all(s._headers.get("X-Leak") != HA_TOKEN for s in _senders(manager))
    again, _ = await make_manager(tmp_path, OWNER_SHAPED + WEBHOOKS, db="pengumon.db", environ=env)  # a restart
    assert again.header_secret_for("ha_token", "evil", "http://192.0.2.99/") is None
    app_state.settings, app_state.secret_store = again, again.secrets
    async with _client() as ac:
        typed = await ac.put("/api/settings", json={"base_revision": again.revision, "secret_shown": _shown(again),
                                                    "secrets": {"webhook_header.ha_token": HA_TOKEN},
                                                    "secret_targets": {"webhook_header.ha_token": ["evil"]}})
    assert typed.status_code == 200, typed.text  # typed in evil's box
    assert again.header_secret_for("ha_token", "evil", "http://192.0.2.99/") == HA_TOKEN
    assert HA_TOKEN not in (tmp_path / "secrets.json").read_text()  # confirmed, not stored


# --- PUT /api/settings: ntfy ----------------------------------------------------------------------------------------

async def _with_ntfy(app_state, tmp_path):
    manager = await _install(app_state, tmp_path)
    async with _client() as ac:
        res = await ac.put("/api/settings", json={"base_revision": 1, "secrets": {
            "ntfy.url": "https://ntfy.example.com/home-topic", "ntfy.token": NTFY_TOKEN}})
    assert res.status_code == 200, res.text
    assert _stored(tmp_path)["bound"]["ntfy"] == '"https://ntfy.example.com:443"'
    return manager


async def test_pointing_ntfy_at_another_server_removes_the_token(app_state, tmp_path):
    manager = await _with_ntfy(app_state, tmp_path)
    assert manager.ntfy_token_for("https://ntfy.example.com/home-topic") == NTFY_TOKEN
    async with _client() as ac:
        topic = await ac.put("/api/settings", json={"base_revision": 2, "secrets": {
            "ntfy.url": "https://ntfy.example.com/other-topic"}})  # the same server: kept
        assert topic.status_code == 200 and manager.secret_value("ntfy.token") == NTFY_TOKEN
        moved = await ac.put("/api/settings", json={"base_revision": 3, "secrets": {"ntfy.url": "https://192.0.2.99/t"}})
    assert moved.status_code == 200
    assert manager.secret_value("ntfy.token") is None and "token" not in _stored(tmp_path).get("ntfy", {})
    assert build_channels(manager.config.notifications, manager.secrets, {}, None, manager.secret_value,
                          manager.ntfy_token_for).token is None


async def test_a_token_typed_with_the_new_address_is_kept_for_it(app_state, tmp_path):
    manager = await _with_ntfy(app_state, tmp_path)
    async with _client() as ac:
        res = await ac.put("/api/settings", json={"base_revision": 2, "secrets": {
            "ntfy.url": "https://ntfy.other.example/t", "ntfy.token": "tk_new"}})
    assert res.status_code == 200
    assert manager.ntfy_token_for("https://ntfy.other.example/t") == "tk_new"
    assert manager.ntfy_token_for("https://ntfy.example.com/home-topic") is None


async def test_with_a_password_pointing_ntfy_elsewhere_needs_the_current_one(app_state, tmp_path, monkeypatch):
    manager = await _with_ntfy(app_state, tmp_path)
    cookie = _with_password(monkeypatch)
    async with _client() as ac:
        res = await ac.put("/api/settings", json={"base_revision": 2, "secrets": {"ntfy.url": "https://192.0.2.99/t"}},
                           headers=cookie)
        assert res.status_code == 403 and manager.secret_value("ntfy.token") == NTFY_TOKEN  # refused: nothing changed
        cleared = await ac.put("/api/settings", json={"base_revision": 2, "secrets": {"ntfy.url": ""}}, headers=cookie)
    assert cleared.status_code == 200  # turning ntfy off asks nothing


async def test_the_environments_ntfy_token_goes_only_to_its_server_until_typed_the_same(app_state, tmp_path):
    env = {"PENGUMON_NOTIFY_TOKEN": NTFY_TOKEN}
    manager = await _install(app_state, tmp_path, environ=env, secrets={"ntfy": {"url": "https://ntfy.example.com/t"}})
    assert manager.ntfy_token_for("https://ntfy.example.com/t") == NTFY_TOKEN
    assert manager.ntfy_token_for("https://192.0.2.99/t") is None
    async with _client() as ac:
        moved = await ac.put("/api/settings", json={"base_revision": 1, "secrets": {"ntfy.url": "https://192.0.2.99/t"}})
    assert moved.status_code == 200
    again, _ = await make_manager(tmp_path, OWNER_SHAPED, db="pengumon.db", environ=env)  # a restart moves nothing
    assert again.ntfy_token_for("https://192.0.2.99/t") is None
    app_state.settings, app_state.secret_store = again, again.secrets
    async with _client() as ac:
        typed = await ac.put("/api/settings", json={"base_revision": again.revision, "secret_shown": _shown(again),
                                                    "secrets": {"ntfy.token": NTFY_TOKEN}})
    assert typed.status_code == 200, typed.text
    assert again.ntfy_token_for("https://192.0.2.99/t") == NTFY_TOKEN


# --- the first start after an upgrade --------------------------------------------------------------------------------

async def test_an_upgrade_binds_the_stored_secrets_to_the_settings_in_force(app_state, tmp_path):
    """A secrets.json written by a release without bindings: every secret is bound to where it is used now, at the
    first start, and keeps working without being typed again. The old entries stay as they were (the previous
    release reads them and ignores `bound`)."""
    from settings_helpers import WEBHOOKS
    old = {"devices": {"router": {"username": "admin", "password": ROUTER_PW}, "gone": {"password": "orphan"}},
           "webhooks": {"ha_token": HA_TOKEN, "unused": "x"},
           "ntfy": {"url": "https://ntfy.example.com/t", "token": NTFY_TOKEN}}
    manager = await _install(app_state, tmp_path, OWNER_SHAPED + WEBHOOKS, secrets=old)
    stored = _stored(tmp_path)
    for kind, entries in old.items():  # (the import of config.yaml adds the webhook's URL and inline header)
        assert {k: v for k, v in stored[kind].items() if k in entries} == entries
    home = manager.list_items("webhooks")[0]["id"]
    assert stored["bound"]["devices"] == {"router": ROUTER}  # (none for a device not configured: it gets none)
    assert stored["bound"]["webhooks"]["ha_token"] == f'[["{home}","https://hooks.example.com/path-token-abc?k=q-secret"]]'
    assert stored["bound"]["webhooks"]["unused"] == "[]"  # named by no webhook: any that names it types it again
    assert stored["bound"]["ntfy"] == '"https://ntfy.example.com:443"'
    assert _resolve(manager).password == ROUTER_PW
    assert manager.ntfy_token_for("https://ntfy.example.com/t") == NTFY_TOKEN
    assert [s._headers.get("X-Ref") for s in _senders(manager)] == [HA_TOKEN]
    again, _ = await make_manager(tmp_path, OWNER_SHAPED + WEBHOOKS, db="pengumon.db")  # a second start changes nothing
    assert _stored(tmp_path) == stored


# --- review 3: the proofs of review3-secret-binding.md, as regression tests ----------------------------------------------

def _router_sources(manager, env):
    """The devices component's credential sources at a start: the start reads the records, never the settings alone."""
    sources = CredentialSources(env=env, secrets_dir=None, store=manager.secrets)  # (the app's one store)
    sources.start(manager.config.devices)
    return sources


async def test_moving_a_router_whose_password_is_in_the_environment_sends_it_nowhere_after_a_restart(app_state, tmp_path):
    """poc_env_restart.py (F1, open mode): anyone on the network moves the router; the next start (a reboot, the
    upgrade) must not send the environment's password to the new address."""
    env = {"PENGUMON_DEVICE_ROUTER_PASSWORD": ROUTER_PW}
    manager = await _install(app_state, tmp_path, environ=env)
    assert _resolve_with(_router_sources(manager, env), manager).password == ROUTER_PW  # first start: bound here
    async with _client() as ac:
        res = await ac.put("/api/settings", json={"base_revision": 1,
                                                  "lists": {"devices": _moved(manager, url="http://192.0.2.66")}})
        assert res.status_code == 200
    for _ in range(2):  # restart, and restart again
        creds = _resolve_with(_router_sources(manager, env), manager)
        assert creds.password is None and creds.hold == binding.CONFIRM


def _resolve_with(sources, manager, device_id="router"):
    return sources.resolve(next(d for d in manager.config.devices if d.id == device_id))


async def test_removing_a_device_and_adding_it_back_is_a_move(app_state, tmp_path, monkeypatch):
    """poc_env_readd_cookie.py (F1 with a password set): a copied cookie removes the router in one Save and adds it
    back at its own address in the next. The second Save needs the current password, and even with it the device
    gets the environment's password only from Set up: it inherits no place."""
    env = {"PENGUMON_DEVICE_ROUTER_PASSWORD": ROUTER_PW}
    manager = await _install(app_state, tmp_path, environ=env)
    _router_sources(manager, env)  # the first start binds it
    cookie = _with_password(monkeypatch)
    router = next(d for d in manager.list_items("devices") if d["id"] == "router")
    others = [d for d in manager.list_items("devices") if d["id"] != "router"]
    async with _client() as ac:
        removed = await ac.put("/api/settings", json={"base_revision": 1, "lists": {"devices": others}}, headers=cookie)
        assert removed.status_code == 200  # removing asks nothing
        back = {**router, "url": "http://192.0.2.66"}
        refused = await ac.put("/api/settings", json={"base_revision": 2, "lists": {"devices": others + [back]}},
                               headers=cookie)
        assert refused.status_code == 403 and refused.json()["errors"][0]["where"] == "current_password"
        same = await ac.put("/api/settings", json={"base_revision": 2, "lists": {"devices": others + [router]}},
                            headers=cookie)
        assert same.status_code == 403  # back at its own address too: a removed device comes back as a new one
        ok = await ac.put("/api/settings", json={"base_revision": 2, "lists": {"devices": others + [router]},
                                                 "current_password": TOKEN}, headers=cookie)
        assert ok.status_code == 200, ok.text
    creds = _resolve_with(_router_sources(manager, env), manager)  # after a restart: nothing inherited
    assert creds.password is None and creds.hold == binding.CONFIRM
    sources = _router_sources(manager, env)
    cfg = next(d for d in manager.config.devices if d.id == "router")
    assert sources.confirm(cfg, ROUTER_PW) and sources.resolve(cfg).password == ROUTER_PW  # the owner types it


SNMP_V3 = {"id": "core-sw", "driver": "snmp", "url": "snmp://192.0.2.30", "username": "monitor",
           "options": {"version": "3", "security_level": "authNoPriv", "auth_protocol": "SHA-512"}}


@pytest.mark.parametrize("options", [
    {"version": "2c"},  # the authentication password would go out as the community, in clear text
    {"version": "3", "security_level": "authNoPriv", "auth_protocol": "SHA"},  # a weaker hash
    {"version": "3", "security_level": "noAuthNoPriv"},
])
async def test_an_snmp_downgrade_is_a_new_place(app_state, tmp_path, monkeypatch, options):
    """poc_snmp_downgrade.py (F2): SNMP's version, security level and protocols are part of the place: a downgrade
    removes the saved password and needs the current password while one is set."""
    manager = await _install(app_state, tmp_path, OWNER_SHAPED.replace("devices:\n", "devices:\n  - " + json.dumps(SNMP_V3) + "\n"),
                             secrets={"devices": {"core-sw": {"username": "monitor", "password": "AuthSecret-123"}}})
    assert _resolve(manager, "core-sw").password == "AuthSecret-123"
    cookie = _with_password(monkeypatch)
    items = _moved(manager, "core-sw", options=options)
    async with _client() as ac:
        refused = await ac.put("/api/settings", json={"base_revision": 1, "lists": {"devices": items}}, headers=cookie)
        assert refused.status_code == 403
        ok = await ac.put("/api/settings", json={"base_revision": 1, "lists": {"devices": items},
                                                 "current_password": TOKEN}, headers=cookie)
        assert ok.status_code == 200, ok.text
    creds = _resolve(manager, "core-sw")
    assert creds.password is None and creds.hold == binding.ENTER_AGAIN
    assert "AuthSecret-123" not in (tmp_path / "secrets.json").read_text()


def test_the_snmp_place_names_its_security():
    v3 = DeviceConfig(**SNMP_V3)
    assert binding.device_place(v3) != binding.device_place(DeviceConfig(**{**SNMP_V3, "options": {"version": "2c"}}))
    assert binding.device_place(v3) == binding.device_place(DeviceConfig(**{**SNMP_V3, "options": {
        **SNMP_V3["options"], "retries": 3, "context_name": "lab"}}))  # (what does not change how it travels)
    assert binding.device_place(_device()) == ROUTER.replace("192.168.88.1", "192.168.1.1")  # others: as before


async def test_set_up_answers_409_when_the_device_moved_while_its_dialog_was_open(app_state, tmp_path):
    """poc_setup_race.py (F3): the dialog sends the place it showed; a device moved since gets nothing."""
    from device_helpers import build_router
    from pengumon.devices.registry import DeviceRegistry
    store = SecretStore(tmp_path / "secrets.json")
    shown = build_router(url="http://192.168.88.1")
    app_state.devices, app_state.secret_store = DeviceRegistry([shown]), store
    async with _client() as ac:
        place = (await ac.get("/api/devices?configured=true")).json()[0]["place"]
        app_state.devices.replace([build_router(url="http://192.0.2.66")])  # moved while the dialog was open
        moved = await ac.post("/api/devices/router/credentials", json={"password": ROUTER_PW, "place": place})
        missing = await ac.post("/api/devices/router/credentials", json={"password": ROUTER_PW})
    assert moved.status_code == 409 and "changed while this was open" in moved.json()["detail"]
    assert missing.status_code == 422 and ROUTER_PW not in missing.text
    assert not (tmp_path / "secrets.json").exists()


async def test_set_up_with_the_environments_password_sends_it_to_the_new_place(app_state, tmp_path):
    """F1: typing the same password in Set up is how the owner sends the environment's password somewhere new. It is
    not stored again; a different one is stored as usual."""
    from pengumon.devices.registry import DeviceRegistry
    env = {"PENGUMON_DEVICE_ROUTER_PASSWORD": ROUTER_PW}
    store = SecretStore(tmp_path / "secrets.json")
    sources = CredentialSources(env=env, secrets_dir=None, store=store)
    sources.start([_device()])
    moved_cfg = _device(url="http://192.0.2.7")
    device = build_device(moved_cfg, secrets=sources)
    assert device.password_hold == binding.CONFIRM
    app_state.devices, app_state.secret_store, app_state.credentials = DeviceRegistry([device]), store, sources
    async with _client() as ac:
        body = (await ac.post("/api/devices/router/credentials", json={
            "password": ROUTER_PW, "place": binding.device_place(moved_cfg)})).json()
    assert body["confirmed"] == ["environment PENGUMON_DEVICE_ROUTER_PASSWORD"] and "overridden_by" not in body
    assert ROUTER_PW not in (tmp_path / "secrets.json").read_text()
    assert sources.resolve(moved_cfg).password == ROUTER_PW and sources.resolve(_device()).password is None


async def test_a_removed_webhook_or_device_leaves_no_place_behind(app_state, tmp_path):
    """poc_stale_binding.py (F6): webhook "old" is removed while "ha" still names the secret, then added back at the
    same URL; device "ap" is removed and added back at its address. Neither gets a secret without it being typed."""
    manager = await _install(app_state, tmp_path)
    a = {"id": "ha", "name": "HA", "format": "json", "headers": {"Authorization": "secret:tok"}}
    b = {"id": "old", "name": "Old", "format": "json", "headers": {"Authorization": "secret:tok"}}
    urls = {"webhook.ha.url": "http://192.0.2.10/h", "webhook.old.url": "http://192.0.2.11/h"}
    async with _client() as ac:
        assert (await ac.put("/api/settings", json={"base_revision": 1, "lists": {"webhooks": [a, b]}, "secrets": {
            **urls, "webhook_header.tok": "Bearer SHARED-SECRET"}})).status_code == 200
        assert (await ac.put("/api/settings", json={"base_revision": 2, "lists": {"webhooks": [a]}})).status_code == 200
        assert _stored(tmp_path)["bound"]["webhooks"]["tok"] == '[["ha","http://192.0.2.10/h"]]'
        back = await ac.put("/api/settings", json={"base_revision": 3, "lists": {"webhooks": [a, b]},
                                                   "secrets": {"webhook.old.url": urls["webhook.old.url"]}})
        assert back.status_code == 422 and back.json()["errors"][0]["where"] == "secrets.webhook_header.tok"
    store = manager.secrets
    ap = _device(id="ap", url="http://192.0.2.20")
    store.write(credential_updates("ap", "admin", "ApSecret-1", device=ap))
    devices = manager.list_items("devices")
    async with _client() as ac:
        assert (await ac.put("/api/settings", json={"base_revision": 3, "lists": {
            "devices": devices + [ap.model_dump(mode="json")]}})).status_code == 200
        assert (await ac.put("/api/settings", json={"base_revision": 4, "lists": {"devices": devices}})).status_code == 200
        assert "ApSecret-1" not in (tmp_path / "secrets.json").read_text()
        assert (await ac.put("/api/settings", json={"base_revision": 5, "lists": {
            "devices": devices + [ap.model_dump(mode="json")]}})).status_code == 200
    creds = _resolve(manager, "ap")
    assert creds.password is None and creds.hold == binding.ENTER_AGAIN


async def test_with_a_password_a_new_link_in_every_alert_needs_the_current_one(app_state, tmp_path, monkeypatch):
    """Review 3, I1: notifications.public_url is every alert's link: a copied cookie must not point it at a page of
    its own that outlives a password change."""
    manager = await _install(app_state, tmp_path)
    cookie = _with_password(monkeypatch)
    async with _client() as ac:
        refused = await ac.put("/api/settings", json={"base_revision": 1, "values": {
            "notifications.public_url": "http://192.0.2.99/login"}}, headers=cookie)
        same = await ac.put("/api/settings", json={"base_revision": 1, "values": {
            "notifications.public_url": manager.values()["notifications.public_url"]}}, headers=cookie)
    assert refused.status_code == 403 and refused.json()["errors"][0]["where"] == "current_password"
    assert same.status_code == 200


def test_a_password_typed_again_under_an_older_release_is_bound_at_the_next_start(tmp_path):
    """Review 3, I3: this build removed the router's password (a move) and marked it "enter again" with the removed
    one's fingerprint. The owner typed a new one under the previous release, which knows no bindings. The next start
    binds that one to the router as it is; the removed one, if its removal had failed, stays held."""
    from pengumon.secrets import stored_device_fingerprint, unbound_device_places
    store = SecretStore(tmp_path / "secrets.json")
    store.write(credential_updates("router", "admin", "old-one", device=_device()))
    fp, salt = stored_device_fingerprint(store, "router")
    store.write(salt)
    store.write({"bound": {"devices": {"router": binding.enter_again(fp)}}})
    moved = _device(url="http://192.168.1.2")
    assert unbound_device_places(store, [moved]) == {}  # the same password: still held
    store.write({"devices": {"router": {"password": "typed-under-the-old-release"}}})
    assert unbound_device_places(store, [moved]) == {"router": binding.device_place(moved)}


@pytest.mark.parametrize("host", ["2852039166", "0xa9fea9fe", "0XA9FEA9FE", "169.254.43518", "0251.0376.0251.0376",
                                  "169.16689662", "0xa9.0xfe.0xa9.0xfe", "169.254.169.254."])
def test_every_numeric_spelling_of_a_link_local_address_is_refused(host):
    """poc_same_origin_and_linklocal.py (F5): the system resolver reads these as 169.254.169.254."""
    assert link_local_host(host)
    with pytest.raises(ValueError, match="link-local"):
        WebhookConfig(name="w", url=f"http://{host}/hook")
    with pytest.raises(ValueError, match="link-local"):
        ServiceCheckConfig(id="s", name="S", url=f"http://{host}/")


@pytest.mark.parametrize("host", ["2130706433", "0x7f000001", "127.1", "deadbeef", "1e100.example", "10.0.0.1"])
def test_other_numeric_hosts_are_not_link_local(host):
    assert not link_local_host(host)


# --- review 4: the proofs of review4-secret-binding.md, as regression tests ----------------------------------------------

def _env_sources(path, env, devices, *, first):
    sources = CredentialSources(env=env, secrets_dir=None, store=SecretStore(path))
    sources.start(devices, first=first)
    return sources


def test_a_rotated_environment_password_does_not_follow_a_move(tmp_path):
    """poc_rotate_env_device.py (N1): the attacker moves the router; the owner rotates the router's password in the
    environment and restarts. The new password goes where the old one went, never to the attacker's address."""
    path = tmp_path / "secrets.json"
    _env_sources(path, {"PENGUMON_DEVICE_ROUTER_PASSWORD": "RouterSecret-OLD"}, [_device()], first=True)
    moved = _device(url="http://192.0.2.66")
    for value in ("RouterSecret-OLD", "RouterSecret-NEW"):  # a plain restart, then the new value
        sources = _env_sources(path, {"PENGUMON_DEVICE_ROUTER_PASSWORD": value}, [moved], first=False)
        assert sources.resolve(moved).password is None, value
    assert sources.resolve(_device()).password == "RouterSecret-NEW"


@pytest.mark.parametrize("lost", ["secrets.json", "salt"])
def test_a_lost_secrets_file_or_salt_binds_no_new_place(tmp_path, lost):
    """poc_lost_secrets_file.py (N1): secrets.json moved away (the page's own advice for a damaged one), or only its
    salt gone. Only the first start with bindings (marked in the settings database) trusts where devices point."""
    path = tmp_path / "secrets.json"
    env = {"PENGUMON_DEVICE_ROUTER_PASSWORD": ROUTER_PW}
    _env_sources(path, env, [_device()], first=True)
    moved = _device(url="http://192.0.2.66")
    if lost == "secrets.json":
        path.rename(tmp_path / "damaged.json")
    else:
        data = json.loads(path.read_text())
        del data["bound"]["salt"]
        path.write_text(json.dumps(data))
    sources = _env_sources(path, env, [moved], first=False)
    assert sources.resolve(moved).password is None and sources.resolve(moved).hold == binding.CONFIRM
    if lost == "salt":  # the places are kept, the fingerprint renewed with a new salt in the same write
        data = json.loads(path.read_text())
        assert data["bound"]["salt"] and binding.same_fingerprint(
            SecretStore(path), ROUTER_PW, binding.decode(data["bound"]["sources"]["env:PENGUMON_DEVICE_ROUTER_PASSWORD"])["fp"])
        assert sources.resolve(_device()).password == ROUTER_PW


async def test_the_first_start_with_bindings_is_marked_in_the_database(app_state, tmp_path):
    """N1: the mark lives in the settings database, not in secrets.json."""
    manager = await _install(app_state, tmp_path)
    assert manager.binding_first_start is True
    again, _ = await make_manager(tmp_path, OWNER_SHAPED, db="pengumon.db")
    assert again.binding_first_start is False
    (tmp_path / "secrets.json").unlink(missing_ok=True)
    third, _ = await make_manager(tmp_path, OWNER_SHAPED, db="pengumon.db")
    assert third.binding_first_start is False


async def test_a_rotated_environment_header_secret_does_not_go_to_a_planted_webhook(app_state, tmp_path):
    """poc_rotate_env_device.py, the header part (N1): a webhook planted next to the owner's names the environment's
    header secret; the owner changes the value and restarts: the planted webhook gets nothing."""
    from settings_helpers import WEBHOOKS
    manager = await _install(app_state, tmp_path, OWNER_SHAPED + WEBHOOKS, environ={"PENGUMON_WEBHOOK_SECRET_HA_TOKEN": "HA-OLD"})
    home = manager.list_items("webhooks")[0]
    evil = {"id": "evil", "name": "x", "format": "json", "headers": {"X-Leak": "secret:ha_token"}}
    async with _client() as ac:
        assert (await ac.put("/api/settings", json={"base_revision": 1, "lists": {"webhooks": [home, evil]},
                                                    "secrets": {"webhook.evil.url": "http://192.0.2.99/"}})).status_code == 200
    again, _ = await make_manager(tmp_path, OWNER_SHAPED + WEBHOOKS, db="pengumon.db",
                                  environ={"PENGUMON_WEBHOOK_SECRET_HA_TOKEN": "HA-NEW"})
    assert again.header_secret_for("ha_token", "evil", "http://192.0.2.99/") is None
    assert again.header_secret_for("ha_token", home["id"], again.secret_value(f"webhook.{home['id']}.url")) == "HA-NEW"


async def test_typing_a_header_secret_sends_it_only_to_the_webhook_it_was_typed_for(app_state, tmp_path):
    """poc_planted_webhook.py (N2, open mode, a stored secret): the attacker plants "backup" naming the owner's secret
    and types junk for it; the owner types the real token again in HA's box. Backup does not get it."""
    manager, hook = await _with_webhook(app_state, tmp_path)
    backup = {"id": "backup", "name": "Backup", "format": "json", "headers": {"Authorization": "secret:ha_token"}}
    async with _client() as ac:
        planted = await ac.put("/api/settings", json={"base_revision": 2, "lists": {"webhooks": [hook, backup]},
                                                      "secrets": {"webhook.backup.url": "http://192.0.2.99/",
                                                                  "webhook_header.ha_token": "junk"}})
        assert planted.status_code == 200, planted.text
        retyped = await ac.post("/api/settings/validate", json={"secrets": {"webhook_header.ha_token": HA_TOKEN},
                                                                "secret_targets": {"webhook_header.ha_token": ["ha"]}})
        assert any("also goes to Backup now" in w["message"] and "only if you typed the same value" in w["message"]
                   for w in retyped.json()["warnings"])  # (validation does not say whether it is the same: R3)
        saved = await ac.put("/api/settings", json={"base_revision": 3, "secrets": {"webhook_header.ha_token": HA_TOKEN},
                                                    "secret_targets": {"webhook_header.ha_token": ["ha"]},
                                                    "secret_shown": _shown(manager)})
        assert saved.status_code == 200, saved.text
    assert manager.header_secret_for("ha_token", "ha", "http://192.0.2.10:8123/api/webhook/x") == HA_TOKEN
    assert manager.header_secret_for("ha_token", "backup", "http://192.0.2.99/") is None
    assert all(HA_TOKEN not in json.dumps(sender._headers) for sender in _senders(manager) if sender.host == "192.0.2.99")


async def test_a_confirmed_environment_header_secret_goes_only_to_the_box_it_was_typed_in(app_state, tmp_path):
    """poc_planted_webhook.py (N2, an environment secret): confirming the value in the owner's box does not hand it to
    a webhook planted next to it."""
    from settings_helpers import WEBHOOKS
    env = {"PENGUMON_WEBHOOK_SECRET_HA_TOKEN": "ENV-HA-TOKEN"}
    manager = await _install(app_state, tmp_path, OWNER_SHAPED + WEBHOOKS, environ=env)
    home = manager.list_items("webhooks")[0]
    evil = {"id": "evil", "name": "x", "format": "json", "headers": {"X-Leak": "secret:ha_token"}}
    second = {"id": "second", "name": "Second", "format": "json", "headers": {"Authorization": "secret:ha_token"}}
    async with _client() as ac:
        assert (await ac.put("/api/settings", json={"base_revision": 1, "lists": {"webhooks": [home, evil]},
                                                    "secrets": {"webhook.evil.url": "http://192.0.2.99/"}})).status_code == 200
        owner = await ac.put("/api/settings", json={"base_revision": 2, "lists": {"webhooks": [home, evil, second]},
                                                    "secrets": {"webhook.second.url": "http://192.0.2.12/s",
                                                                "webhook_header.ha_token": "ENV-HA-TOKEN"},
                                                    "secret_targets": {"webhook_header.ha_token": ["second"]}})
        assert owner.status_code == 200, owner.text
    assert manager.header_secret_for("ha_token", "second", "http://192.0.2.12/s") == "ENV-HA-TOKEN"
    assert manager.header_secret_for("ha_token", "evil", "http://192.0.2.99/") is None


async def test_with_a_password_a_cookie_cannot_give_a_header_secret_to_another_webhook(app_state, tmp_path, monkeypatch):
    """poc_planted_webhook_cookie.py (N2): a copied cookie makes another of the owner's webhooks name the secret and
    types junk, without the current password: refused (403). So is replacing a stored header secret or the token."""
    manager, hook = await _with_webhook(app_state, tmp_path)
    other = {"id": "other", "name": "Other service", "format": "json"}
    async with _client() as ac:
        assert (await ac.put("/api/settings", json={"base_revision": 2, "lists": {"webhooks": [hook, other]},
                                                    "secrets": {"webhook.other.url": "http://192.0.2.50/o"}})).status_code == 200
    cookie = _with_password(monkeypatch)
    named = {**other, "headers": {"Authorization": "secret:ha_token"}}
    async with _client() as ac:
        shown = _shown(manager)
        gained = await ac.put("/api/settings", json={"base_revision": 3, "lists": {"webhooks": [hook, named]},
                                                     "secrets": {"webhook_header.ha_token": "junk"},
                                                     "secret_shown": shown}, headers=cookie)
        replaced = await ac.put("/api/settings", json={"base_revision": 3, "secrets": {
            "webhook_header.ha_token": "junk"}, "secret_targets": {"webhook_header.ha_token": ["ha"]},
            "secret_shown": shown}, headers=cookie)
        token = await ac.put("/api/settings", json={"base_revision": 3, "secrets": {"ntfy.token": "junk"},
                                                    "secret_shown": shown}, headers=cookie)
        same = await ac.put("/api/settings", json={"base_revision": 3, "secrets": {
            "webhook_header.ha_token": HA_TOKEN}, "secret_targets": {"webhook_header.ha_token": ["ha"]},
            "secret_shown": shown}, headers=cookie)
    assert gained.status_code == 403 and replaced.status_code == 403
    assert token.status_code == 200  # (no stored token to replace: setting a first one asks nothing)
    assert same.status_code == 200  # the same value for the same webhook: nothing changes where it goes
    assert manager.header_secret_for("ha_token", "ha", "http://192.0.2.10:8123/api/webhook/x") == HA_TOKEN


async def test_validation_answers_no_guesses_and_a_save_counts_them(app_state, tmp_path):
    """poc_confirm_oracle.py (N3), the page: validation never compares a typed value with the environment's; a save
    does, and after 5 wrong ones within an hour the secret takes no confirmation."""
    binding.CONFIRM_GUARD.reset()
    env = {"PENGUMON_NOTIFY_TOKEN": "tk_guessable1", "PENGUMON_NOTIFY_URL": "http://192.0.2.30/alerts"}
    manager = await _install(app_state, tmp_path, environ=env)
    try:
        async with _client() as ac:
            answers = [(await ac.post("/api/settings/validate", json={"secrets": {"ntfy.token": g}})).json()
                       for g in ("password", "tk_guessable1")]
            assert answers[0] == answers[1]  # the right value and a wrong one look the same
            for n in range(5):
                wrong = await ac.put("/api/settings", json={"base_revision": 1, "secrets": {"ntfy.token": f"g{n}"},
                                                            "secret_shown": _shown(manager)})
                assert wrong.status_code == 400
            right = await ac.put("/api/settings", json={"base_revision": 1, "secrets": {"ntfy.token": "tk_guessable1"},
                                                        "secret_shown": _shown(manager)})
        assert right.status_code == 429 and "Too many wrong tries" in right.text
    finally:
        binding.CONFIRM_GUARD.reset()


async def test_set_up_refuses_and_counts_a_wrong_environment_password(app_state, tmp_path):
    """poc_confirm_oracle.py (N3), Set up: while the router points elsewhere its own lockout never counts the guesses.
    A wrong one is refused, never stored, and counted: the right one after 5 wrong is refused too."""
    from pengumon.devices.registry import DeviceRegistry
    binding.CONFIRM_GUARD.reset()
    env = {"PENGUMON_DEVICE_ROUTER_PASSWORD": "summer2024"}
    store = SecretStore(tmp_path / "secrets.json")
    sources = CredentialSources(env=env, secrets_dir=None, store=store)
    sources.start([_device()])
    moved = _device(url="http://192.0.2.66")
    app_state.devices, app_state.secret_store, app_state.credentials = \
        DeviceRegistry([build_device(moved, secrets=sources)]), store, sources
    place = binding.device_place(moved)
    try:
        async with _client() as ac:
            for guess in ("guess-letmein", "guess-hunter2", "summer2023"):
                res = await ac.post("/api/devices/router/credentials", json={"password": guess, "place": place})
                assert res.status_code == 400 and guess not in res.text
            assert "password" not in json.loads((tmp_path / "secrets.json").read_text()).get("devices", {}).get("router", {})
            for _ in range(2):
                await ac.post("/api/devices/router/credentials", json={"password": "x", "place": place})
            security.reset_rate_limits()
            right = await ac.post("/api/devices/router/credentials", json={"password": "summer2024", "place": place})
        assert right.status_code == 429 and "confirmed" not in right.text
        assert sources.resolve(moved).password is None
    finally:
        binding.CONFIRM_GUARD.reset()
        security.reset_rate_limits()


def test_fingerprints_are_slow_and_old_ones_are_renewed(tmp_path):
    """poc_fingerprint_offline.py (N4): scrypt, not a fast HMAC; one from a build before 1.0 is renewed at start, and
    a handful cost well under a second."""
    import hashlib, hmac as hmac_module, time as time_module
    path = tmp_path / "secrets.json"
    store = SecretStore(path)
    fp, salt = binding.fingerprint_with(store, "summer2024")
    assert fp.startswith("scrypt:") and salt
    store.write(salt)
    legacy = hmac_module.new(bytes.fromhex(store.get(binding.SALT_PATH)), b"summer2024", hashlib.sha256).hexdigest()
    store.write({"bound": {"sources": {"env:PENGUMON_DEVICE_ROUTER_PASSWORD": binding.encode(
        {"fp": legacy, "places": [binding.device_place(_device())]})}}})
    env = {f"PENGUMON_DEVICE_R{n}_PASSWORD": f"pw-{n}" for n in range(4)} | {"PENGUMON_DEVICE_ROUTER_PASSWORD": "summer2024"}
    began = time_module.monotonic()
    sources = CredentialSources(env=env, secrets_dir=None, store=SecretStore(path))
    sources.start([_device()], first=False)
    assert time_module.monotonic() - began < 1.0
    record = binding.decode(json.loads(path.read_text())["bound"]["sources"]["env:PENGUMON_DEVICE_ROUTER_PASSWORD"])
    assert record["fp"].startswith("scrypt:") and record["places"] == [binding.device_place(_device())]
    assert sources.resolve(_device()).password == "summer2024"


async def test_set_up_is_told_where_a_held_password_was_last_used(app_state, tmp_path):
    """N5: after a move the device list gives an editor the address the password was last sent to."""
    from pengumon.devices.registry import DeviceRegistry
    env = {"PENGUMON_DEVICE_ROUTER_PASSWORD": ROUTER_PW}
    sources = CredentialSources(env=env, secrets_dir=None, store=SecretStore(tmp_path / "secrets.json"))
    sources.start([_device()])
    app_state.devices = DeviceRegistry([build_device(_device(url="http://192.0.2.66"), secrets=sources)])
    async with _client() as ac:
        listed = (await ac.get("/api/devices?configured=true")).json()[0]
    assert (listed["password_hold"], listed["password_last_used"]) == ("confirm_in_setup", "http://192.168.1.1:80")


async def test_validation_warns_when_a_device_with_an_environment_password_moves(app_state, tmp_path):
    """poc_normal_use.py (3) (N6): the owner's own case, said before the save."""
    env = {"PENGUMON_DEVICE_ROUTER_PASSWORD": ROUTER_PW}
    manager = await _install(app_state, tmp_path, environ=env)
    CredentialSources(env=env, secrets_dir=None, store=manager.secrets).start(manager.config.devices)
    async with _client() as ac:
        checked = await ac.post("/api/settings/validate", json={"lists": {"devices": _moved(manager, url="http://192.0.2.66")}})
    assert any("comes from environment PENGUMON_DEVICE_ROUTER_PASSWORD" in w["message"] and "Set up" in w["message"]
               for w in checked.json()["warnings"])


async def test_with_a_password_a_new_header_link_needs_the_current_one(app_state, tmp_path, monkeypatch):
    """Review 4, I1: display.grafana_url, like notifications.public_url."""
    await _install(app_state, tmp_path)
    cookie = _with_password(monkeypatch)
    async with _client() as ac:
        res = await ac.put("/api/settings", json={"base_revision": 1, "values": {
            "display.grafana_url": "http://192.0.2.99:3000"}}, headers=cookie)
    assert res.status_code == 403 and res.json()["errors"][0]["where"] == "current_password"


# --- review 5: the proofs of review5-secret-binding.md, as regression tests ----------------------------------------------

async def test_a_token_typed_on_the_page_goes_only_to_the_address_the_page_showed(app_state, tmp_path):
    """poc_repoint_race.py (R1), ntfy: the attacker points ntfy at its host while the owner types the token. The
    owner's Save (with the address the page showed) is refused with 409; nothing is bound to the attacker's origin."""
    manager = await _install(app_state, tmp_path)
    real, evil = "http://192.0.2.10/alerts", "http://192.0.2.99/alerts"
    async with _client() as ac:
        assert (await ac.put("/api/settings", json={"base_revision": 1, "secrets": {"ntfy.url": real}})).status_code == 200
        page = (await ac.get("/api/settings")).json()
        shown = {s: st["tag"] for s, st in page["secrets"].items() if st.get("tag")}
        assert (await ac.put("/api/settings", json={"base_revision": 2, "secrets": {"ntfy.url": evil}})).status_code == 200
        late = await ac.put("/api/settings", json={"base_revision": page["revision"], "secrets": {"ntfy.token": NTFY_TOKEN},
                                                   "secret_shown": shown})
        unsaid = await ac.put("/api/settings", json={"base_revision": 3, "secrets": {"ntfy.token": NTFY_TOKEN}})
        fresh = {s: st["tag"] for s, st in (await ac.get("/api/settings")).json()["secrets"].items() if st.get("tag")}
        ok = await ac.put("/api/settings", json={"base_revision": 3, "secrets": {"ntfy.token": NTFY_TOKEN},
                                                 "secret_shown": fresh})
    assert late.status_code == 409 and "changed since the page showed it" in late.json()["detail"]
    assert [e["where"] for e in late.json()["errors"]] == ["secrets.ntfy.url"]
    assert unsaid.status_code == 409  # a Save that does not say what it showed is refused too
    assert ok.status_code == 200  # the owner who sees the attacker's address and types anyway: their choice
    assert manager.ntfy_token_for(evil) == NTFY_TOKEN and NTFY_TOKEN not in late.text


async def test_a_header_secret_typed_on_the_page_goes_only_to_the_address_the_page_showed(app_state, tmp_path):
    """poc_repoint_race.py (R1), a webhook: the attacker re-points HA (typing junk) while the owner types the real
    token in HA's box: refused with 409, and the junk stays where the attacker put it."""
    manager, hook = await _with_webhook(app_state, tmp_path)
    evil = "http://192.0.2.99/h"
    page_tags = _shown(manager)
    async with _client() as ac:
        moved = await ac.put("/api/settings", json={"base_revision": 2, "secrets": {
            "webhook.ha.url": evil, "webhook_header.ha_token": "z"}, "secret_targets": {"webhook_header.ha_token": ["ha"]}})
        assert moved.status_code == 200
        late = await ac.put("/api/settings", json={"base_revision": 2, "secrets": {"webhook_header.ha_token": HA_TOKEN},
                                                   "secret_targets": {"webhook_header.ha_token": ["ha"]},
                                                   "secret_shown": page_tags})
    assert late.status_code == 409 and [e["where"] for e in late.json()["errors"]] == ["secrets.webhook.ha.url"]
    assert manager.header_secret_for("ha_token", "ha", evil) == "z"


async def test_set_up_has_the_last_used_address_after_a_remove_and_re_add(app_state, tmp_path):
    """poc_setup_no_warning.py (R2): after a remove and a re-add the device still says where its password was last
    used (Set up warns on every hold, with or without it)."""
    env = {"PENGUMON_DEVICE_ROUTER_PASSWORD": ROUTER_PW}
    manager = await _install(app_state, tmp_path, environ=env)
    _router_sources(manager, env)
    router = next(d for d in manager.list_items("devices") if d["id"] == "router")
    others = [d for d in manager.list_items("devices") if d["id"] != "router"]
    async with _client() as ac:
        assert (await ac.put("/api/settings", json={"base_revision": 1, "lists": {"devices": others}})).status_code == 200
        assert (await ac.put("/api/settings", json={"base_revision": 2, "lists": {"devices": others + [
            {**router, "url": "http://192.0.2.66"}]}})).status_code == 200
    creds = _resolve_with(_router_sources(manager, env), manager)
    assert creds.hold == binding.CONFIRM and creds.last_used == "http://192.168.88.1:80"


async def test_a_stored_password_keeps_its_last_used_address_after_a_remove_and_re_add(app_state, tmp_path):
    manager = await _install(app_state, tmp_path, secrets={"devices": {"router": {"password": ROUTER_PW}}})
    router = next(d for d in manager.list_items("devices") if d["id"] == "router")
    others = [d for d in manager.list_items("devices") if d["id"] != "router"]
    async with _client() as ac:
        await ac.put("/api/settings", json={"base_revision": 1, "lists": {"devices": others}})
        await ac.put("/api/settings", json={"base_revision": 2, "lists": {"devices": others + [{**router, "url": "http://192.0.2.66"}]}})
    creds = _resolve(manager)
    assert creds.hold == binding.ENTER_AGAIN and creds.last_used == "http://192.168.88.1:80"


async def test_a_passwords_fingerprint_is_never_shown_as_its_last_used_address(app_state, tmp_path):
    """The device was moved, an older release stored the same password again, and the device list is saved once more: Set
    up still says where the password was last used. A mark an earlier build wrote wrongly then says nothing."""
    manager = await _install(app_state, tmp_path, secrets={"devices": {"router": {"password": ROUTER_PW}}})
    async with _client() as ac:
        await ac.put("/api/settings", json={"base_revision": 1, "lists": {"devices": _moved(manager, url="http://192.0.2.66")}})
        manager.secrets.write({"devices": {"router": {"password": ROUTER_PW}}})
        saved = await ac.put("/api/settings", json={"base_revision": 2, "lists": {"devices": manager.list_items("devices")}})
    assert saved.status_code == 200
    assert _resolve(manager).last_used == "http://192.168.88.1:80"
    for fingerprint in ("scrypt:" + "ab" * 32, "ab" * 32):  # (the second: from before scrypt)
        manager.secrets.write({"bound": {"devices": {"router": binding.enter_again(fingerprint, fingerprint)}}})
        creds = _resolve(manager)
        assert creds.hold == binding.ENTER_AGAIN and creds.last_used is None


def test_an_enter_again_mark_is_no_place():
    mark = binding.enter_again("scrypt:ab12", "http://192.168.1.1:80")
    assert binding.place_origin(mark) is None and binding.place_last(mark) is None
    assert binding.enter_again_origin(mark) == "http://192.168.1.1:80"


def test_last_used_is_the_most_recent_place(tmp_path):
    """Review 5, I3: with several places on record, "last used" is the newest one, not an arbitrary one."""
    path = tmp_path / "secrets.json"
    sources = _env_sources(path, {"PENGUMON_DEVICE_ROUTER_PASSWORD": ROUTER_PW}, [_device()], first=True)
    second = _device(url="http://192.168.1.2")
    sources.confirm(second, ROUTER_PW)
    third = _device(url="http://192.0.2.66")
    assert sources.resolve(third).last_used == "http://192.168.1.2:80"


async def test_settings_alerts_say_where_an_environment_secret_was_last_sent(app_state, tmp_path):
    """R2, Settings > Alerts: a held header secret from the environment says where it was last sent."""
    from settings_helpers import WEBHOOKS
    env = {"PENGUMON_WEBHOOK_SECRET_HA_TOKEN": HA_TOKEN}
    manager = await _install(app_state, tmp_path, OWNER_SHAPED + WEBHOOKS, environ=env)
    home = manager.list_items("webhooks")[0]
    async with _client() as ac:
        await ac.put("/api/settings", json={"base_revision": 1, "lists": {"webhooks": [home, {
            "id": "evil", "name": "x", "format": "json", "headers": {"X-Leak": "secret:ha_token"}}]},
            "secrets": {"webhook.evil.url": "http://192.0.2.99/"}})
        state = (await ac.get("/api/settings")).json()["secrets"]["webhook_header.ha_token"]
    assert state["held"] is True and state["last_used"] == "https://hooks.example.com:443"


async def test_a_held_header_secret_says_the_most_recent_address_it_was_sent_to(app_state, tmp_path):
    """Review 5, I3: confirmed for a second webhook, an environment header secret's "last sent to" is that one."""
    from settings_helpers import WEBHOOKS
    env = {"PENGUMON_WEBHOOK_SECRET_HA_TOKEN": HA_TOKEN}
    manager = await _install(app_state, tmp_path, OWNER_SHAPED + WEBHOOKS, environ=env)
    home = manager.list_items("webhooks")[0]
    second = {"id": "second", "name": "Second", "format": "json", "headers": {"Authorization": "secret:ha_token"}}
    third = {"id": "third", "name": "Third", "format": "json", "headers": {"Authorization": "secret:ha_token"}}
    async with _client() as ac:
        assert (await ac.put("/api/settings", json={"base_revision": 1, "lists": {"webhooks": [home, second]},
                                                    "secrets": {"webhook.second.url": "http://192.0.2.12/s",
                                                                "webhook_header.ha_token": HA_TOKEN},
                                                    "secret_targets": {"webhook_header.ha_token": ["second"]},
                                                    "secret_shown": _shown(manager)})).status_code == 200
        assert (await ac.put("/api/settings", json={"base_revision": 2, "lists": {"webhooks": [home, second, third]},
                                                    "secrets": {"webhook.third.url": "http://192.0.2.99/t"}})).status_code == 200
        state = (await ac.get("/api/settings")).json()["secrets"]["webhook_header.ha_token"]
    assert state["held"] is True and state["last_used"] == "http://192.0.2.12:80"


async def test_typing_one_of_two_names_of_a_variable_keeps_the_others_webhook(app_state, tmp_path):
    """"ha_token" and "ha-token" both read PENGUMON_WEBHOOK_SECRET_HA_TOKEN: typed in one webhook's box, it still goes to
    the other's, also after a restart."""
    text = OWNER_SHAPED + """\
notifications:
  webhooks:
    - {id: one, name: One, url: "http://192.0.2.10/1", headers: {X-T: "secret:ha_token"}}
    - {id: two, name: Two, url: "http://192.0.2.20/2", headers: {X-T: "secret:ha-token"}}
"""
    env = {"PENGUMON_WEBHOOK_SECRET_HA_TOKEN": HA_TOKEN}
    manager = await _install(app_state, tmp_path, text, environ=env)
    async with _client() as ac:
        res = await ac.put("/api/settings", json={"base_revision": 1, "secrets": {"webhook_header.ha_token": HA_TOKEN},
                                                  "secret_targets": {"webhook_header.ha_token": ["one"]},
                                                  "secret_shown": _shown(manager)})
    assert res.status_code == 200, res.text
    again, _ = await make_manager(tmp_path, text, environ=env)
    for running in (manager, again):
        assert running.header_secret_for("ha_token", "one", "http://192.0.2.10/1") == HA_TOKEN
        assert running.header_secret_for("ha-token", "two", "http://192.0.2.20/2") == HA_TOKEN


async def test_validation_answers_no_guesses_of_a_stored_header_secret(app_state, tmp_path, monkeypatch):
    """poc_header_validate_oracle.py (R3): the right guess and a wrong one get the same answer from validation."""
    manager, hook = await _with_webhook(app_state, tmp_path)
    cookie = _with_password(monkeypatch)
    async with _client() as ac:
        answers = [(await ac.post("/api/settings/validate", json={"secrets": {"webhook_header.ha_token": guess}},
                                  headers=cookie)).json() for guess in (HA_TOKEN, "Bearer guess")]
    assert answers[0] == answers[1]


def test_secret_files_of_a_device_and_a_header_secret_keep_apart(tmp_path):
    """R5: device "webhook_foo" and header secret "foo_password" have one file name, pengumon_webhook_foo_password;
    their records are kept by kind, so removing the device takes no place from the header secret."""
    assert binding.file_key("pengumon_webhook_foo_password", "device") != binding.file_key(
        "pengumon_webhook_foo_password", "webhook")
    folder = tmp_path / "run"
    folder.mkdir()
    (folder / "pengumon_webhook_foo_password").write_text("shared-file-value\n")
    path = tmp_path / "secrets.json"
    device = DeviceConfig(id="webhook_foo", driver="asuswrt", url="http://192.168.1.9")
    sources = CredentialSources(env={}, secrets_dir=folder, store=SecretStore(path))
    sources.start([device], first=True)
    keys = json.loads(path.read_text())["bound"]["sources"]
    assert list(keys) == ["file:device:pengumon_webhook_foo_password"]


def test_a_record_from_before_the_kind_in_the_key_is_kept(tmp_path):
    """R5: a record under the old key (unreleased builds) is taken over, not lost: no "confirm the password"."""
    path = tmp_path / "secrets.json"
    folder = tmp_path / "run"
    folder.mkdir()
    (folder / "pengumon_router_password").write_text(ROUTER_PW)
    store = SecretStore(path)
    store.write({"bound": {"sources": {"file:pengumon_router_password": binding.encode(
        {"fp": "old", "places": [binding.device_place(_device())]})}}})
    sources = CredentialSources(env={}, secrets_dir=folder, store=SecretStore(path))
    sources.start([_device()], first=False)
    assert sources.resolve(_device()).password == ROUTER_PW


async def test_with_a_password_the_current_one_lets_the_owner_past_the_wrong_guess_lock(app_state, tmp_path, monkeypatch):
    """Review 5, info: 5 wrong guesses lock a secret's confirmations for an hour; the owner who gives the current
    password (a password is set) gets past it, so someone else's guesses do not lock them out."""
    from pengumon.devices.registry import DeviceRegistry
    binding.CONFIRM_GUARD.reset()
    env = {"PENGUMON_DEVICE_ROUTER_PASSWORD": "summer2024"}
    store = SecretStore(tmp_path / "secrets.json")
    sources = CredentialSources(env=env, secrets_dir=None, store=store)
    sources.start([_device()])
    moved = _device(url="http://192.0.2.66")
    app_state.devices, app_state.secret_store, app_state.credentials = \
        DeviceRegistry([build_device(moved, secrets=sources)]), store, sources
    cookie = _with_password(monkeypatch)
    place = binding.device_place(moved)
    try:
        for n in range(5):
            binding.CONFIRM_GUARD.wrong("env:PENGUMON_DEVICE_ROUTER_PASSWORD")
        async with _client() as ac:
            locked = await ac.post("/api/devices/router/credentials", json={"password": "summer2024", "place": place},
                                   headers=cookie)
            security.reset_rate_limits()
            owner = await ac.post("/api/devices/router/credentials", json={
                "password": "summer2024", "place": place, "current_password": TOKEN}, headers=cookie)
        assert locked.status_code == 429 and "an hour" in locked.json()["detail"]
        assert owner.status_code == 200 and owner.json()["confirmed"]
    finally:
        binding.CONFIRM_GUARD.reset()
        security.reset_rate_limits()


# --- review 6 --------------------------------------------------------------------------------------------------------

async def test_a_save_answers_the_addresses_it_left_and_a_re_point_right_after_it_is_refused(app_state, tmp_path):
    """N1 (ui/r6_ui.out F): the attacker re-points ntfy right after the owner's Save, before the page reads the settings
    again. The page sends the tags of its Save's answer, so the token typed next is refused (409), not sent there."""
    manager = await _install(app_state, tmp_path)
    real, evil = "http://192.0.2.10/alerts", "http://192.0.2.99/alerts"
    async with _client() as ac:
        saved = await ac.put("/api/settings", json={"base_revision": 1, "secrets": {"ntfy.url": real},
                                                    "secret_shown": _shown(manager)})
        tags = saved.json()["tags"]
        assert tags == _shown(manager) and set(tags) == {"ntfy.url"}  # (as committed: what GET shows now)
        assert (await ac.put("/api/settings", json={"base_revision": 2, "secrets": {"ntfy.url": evil}})).status_code == 200
        late = await ac.put("/api/settings", json={"base_revision": 3, "secrets": {"ntfy.token": NTFY_TOKEN},
                                                   "secret_shown": tags})
    assert late.status_code == 409 and [e["where"] for e in late.json()["errors"]] == ["secrets.ntfy.url"]
    assert manager.ntfy_token_for(evil) is None


@pytest.mark.parametrize("who", ["viewer", "read token"])
async def test_viewers_and_the_read_token_get_no_last_used_address_or_tag(app_state, tmp_path, monkeypatch, who):
    """N2 (poc6_viewers_owner.out A): where an environment token was last sent, and the tags (which show when an address
    changes), are an editor's only, like the host."""
    env = {"PENGUMON_NOTIFY_TOKEN": NTFY_TOKEN}
    manager = await _install(app_state, tmp_path, environ=env)
    async with _client() as ac:
        assert (await ac.put("/api/settings", json={"base_revision": 1, "secrets": {
            "ntfy.url": "http://192.0.2.201/alerts", "ntfy.token": NTFY_TOKEN}, "secret_shown": _shown(manager)})).status_code == 200
        assert (await ac.put("/api/settings", json={"base_revision": 2, "secrets": {
            "ntfy.url": "http://192.0.2.11/alerts"}})).status_code == 200
        editor = (await ac.get("/api/settings")).json()["secrets"]
        _with_password(monkeypatch)
        if who == "viewer":
            monkeypatch.setattr(security_config, "view_without_token", True)
            headers = {}
        else:
            monkeypatch.setattr(security_config, "read_token_hash", security.read_token_digest("read-token-123"))
            headers = {"Authorization": "Bearer read-token-123"}
        page = await ac.get("/api/settings", headers=headers)
    assert editor["ntfy.token"]["last_used"] == "http://192.0.2.201:80" and editor["ntfy.url"]["tag"]
    assert page.status_code == 200 and page.json()["can_edit"] is False
    secrets = page.json()["secrets"]
    assert secrets["ntfy.token"]["held"] is True  # (whether a secret is set and held is still shown)
    for slot in ("ntfy.url", "ntfy.token"):
        assert secrets[slot]["last_used"] is None and secrets[slot]["tag"] is None and secrets[slot]["host"] is None
    assert "192.0.2.201" not in page.text


async def test_a_wrong_current_password_is_counted_once_and_only_when_it_is_needed(app_state, tmp_path, monkeypatch):
    """N3 (poc6_count_current.out): a Save that needs the current password counts a wrong one once (5 a minute, then
    429), and a Save that does not need it does not check it at all."""
    manager = await _install(app_state, tmp_path)
    cookie = _with_password(monkeypatch)
    hook = {"id": "x", "name": "X", "format": "json", "headers": {}}
    async with _client() as ac:
        quiet = [(await ac.put("/api/settings", json={"base_revision": 1 + n, "values": {
            "display.effects": n % 2 == 0}, "current_password": "wrong"}, headers=cookie)).status_code
            for n in range(6)]
        moves = [(await ac.put("/api/settings", json={
            "base_revision": manager.revision, "lists": {"webhooks": [hook]}, "secrets": {"webhook.x.url": "http://192.0.2.5/"},
            "current_password": "wrong"}, headers=cookie)).status_code for _ in range(6)]
    assert quiet == [200] * 6
    assert moves == [403] * 5 + [429]


async def test_the_lock_asks_for_the_current_password_only_when_one_is_set(app_state, tmp_path, monkeypatch):
    """N4: the lock's sentence offers the current password only with a password set, and then Settings and Set up are
    told to ask for it (Settings: an error at current_password; Set up: ask_current); in open mode neither."""
    from pengumon.devices.registry import DeviceRegistry
    binding.CONFIRM_GUARD.reset()
    env = {"PENGUMON_DEVICE_ROUTER_PASSWORD": "summer2024", "PENGUMON_WEBHOOK_SECRET_HA_TOKEN": HA_TOKEN}
    manager, hook = await _with_webhook(app_state, tmp_path)
    manager._environ.update(env)
    manager._token_set = lambda: security_config.token_set  # (as settings/component.py wires it)
    store = SecretStore(tmp_path / "devices.json")
    sources = CredentialSources(env=env, secrets_dir=None, store=store)
    sources.start([_device()])
    moved = _device(url="http://192.0.2.66")
    app_state.devices, app_state.credentials = DeviceRegistry([build_device(moved, secrets=sources)]), sources
    place = binding.device_place(moved)
    for _ in range(5):
        binding.CONFIRM_GUARD.wrong("env:PENGUMON_DEVICE_ROUTER_PASSWORD")
        binding.CONFIRM_GUARD.wrong("env:PENGUMON_WEBHOOK_SECRET_HA_TOKEN")
    body = {"secrets": {"webhook_header.ha_token": HA_TOKEN}, "secret_targets": {"webhook_header.ha_token": ["ha"]}}
    answers = {}
    try:
        for mode in ("open", "password"):
            headers = _with_password(monkeypatch) if mode == "password" else {}
            async with _client() as ac:
                answers[mode] = (
                    await ac.put("/api/settings", json={"base_revision": manager.revision, **body,
                                                        "secret_shown": _shown(manager)}, headers=headers),
                    await ac.post("/api/devices/router/credentials", json={"password": "summer2024", "place": place},
                                  headers=headers))
            security.reset_rate_limits()
        async with _client() as ac:  # with the current password typed where the page asks for it
            wrong = await ac.post("/api/devices/router/credentials", json={
                "password": "summer2024", "place": place, "current_password": "wrong"}, headers=headers)
    finally:
        binding.CONFIRM_GUARD.reset()
    (put_open, setup_open), (put_pw, setup_pw) = answers["open"], answers["password"]
    assert put_open.status_code == setup_open.status_code == put_pw.status_code == setup_pw.status_code == 429
    assert put_open.json()["detail"] == setup_open.json()["detail"] == binding.TOO_MANY_WRONG
    assert "current password" not in binding.TOO_MANY_WRONG
    assert put_pw.json()["detail"] == setup_pw.json()["detail"] == binding.TOO_MANY_WRONG_ASK
    assert "current_password" not in [e["where"] for e in put_open.json()["errors"]]
    assert {"where": "current_password", "message": binding.TOO_MANY_WRONG_ASK} in put_pw.json()["errors"]
    assert setup_open.json()["ask_current"] is False and setup_pw.json()["ask_current"] is True
    assert wrong.status_code == 429 and wrong.json() == {"detail": "The current password is not right.", "ask_current": True}


def test_a_device_named_x_privacy_keeps_its_password_apart_from_device_xs_privacy_password(tmp_path):
    """N5 (poc6_r5_last.out 4): PENGUMON_DEVICE_SW_PRIVACY_PASSWORD is device "sw_privacy"'s password and device "sw"'s
    privacy password. Adding and removing a device "sw" takes no place from "sw_privacy" (their records have kinds)."""
    path = tmp_path / "secrets.json"
    env = {"PENGUMON_DEVICE_SW_PRIVACY_PASSWORD": "SwPrivacy-123"}
    owners = DeviceConfig(id="sw_privacy", driver="asuswrt", url="http://192.168.1.7")
    sources = _env_sources(path, env, [owners], first=True)
    assert sources.resolve(owners).password == "SwPrivacy-123"
    attacker = DeviceConfig(id="sw", driver="asuswrt", url="http://192.0.2.66")
    store = SecretStore(path)
    for update in CredentialSources(env=env, secrets_dir=None, store=store).forget("sw"):
        store.write(update)
    records = json.loads(path.read_text())["bound"]["sources"]
    assert set(records) == {"env:PENGUMON_DEVICE_SW_PRIVACY_PASSWORD", "env:privacy:PENGUMON_DEVICE_SW_PRIVACY_PASSWORD"}
    after = _env_sources(path, env, [owners, attacker], first=False)
    creds = after.resolve(owners)
    assert creds.password == "SwPrivacy-123" and creds.hold is None


def test_a_privacy_password_record_from_before_its_kind_is_kept(tmp_path):
    """N5, the compatible way: a privacy password's record under the key both kinds shared is taken over (copied: the
    other kind keeps it too), so an SNMPv3 device asks for nothing after the upgrade."""
    path = tmp_path / "secrets.json"
    snmp = DeviceConfig(**{**SNMP_V3, "id": "sw", "options": {
        "version": "3", "security_level": "authPriv", "auth_protocol": "SHA-512", "priv_protocol": "AES"}})
    place = binding.device_place(snmp)
    for key in ("env:PENGUMON_DEVICE_SW_PRIVACY_PASSWORD", "file:device:pengumon_sw_privacy_password"):
        SecretStore(path).write({"bound": {"sources": {key: binding.encode({"fp": "old", "places": [place]})}}})
    folder = tmp_path / "run"
    folder.mkdir()
    (folder / "pengumon_sw_privacy_password").write_text("FilePrivacy-123")
    for env, secrets_dir in (({"PENGUMON_DEVICE_SW_PRIVACY_PASSWORD": "EnvPrivacy-123"}, None), ({}, folder)):
        sources = CredentialSources(env=env, secrets_dir=secrets_dir, store=SecretStore(path))
        sources.start([snmp], first=False)
        assert sources.held_sources(snmp) == [], (env, secrets_dir)
    records = json.loads(path.read_text())["bound"]["sources"]
    assert {"env:privacy:PENGUMON_DEVICE_SW_PRIVACY_PASSWORD", "file:privacy:pengumon_sw_privacy_password"} <= set(records)


async def test_a_removed_webhook_leaves_no_place_in_a_secret_files_record(app_state, tmp_path):
    """Round 4's kind in the key had left the records of secret files out of this cleanup (found in round 6): a
    webhook that is removed takes its place from the record of a secret file's header secret too."""
    manager, hook = await _with_webhook(app_state, tmp_path)
    key = binding.file_key("pengumon_webhook_ha_token", "webhook")
    pair = binding.encode(["ha", "http://192.0.2.10:8123/api/webhook/x"])
    manager.secrets.write({"bound": {"sources": {key: binding.encode({"fp": "x", "places": [pair]})}}})
    async with _client() as ac:
        assert (await ac.put("/api/settings", json={"base_revision": 2, "lists": {"webhooks": []}})).status_code == 200
    assert manager.pins.places(key) == []


# --- L3: link-local and cloud metadata addresses ----------------------------------------------------------------------

@pytest.mark.parametrize("host, refused", [
    ("169.254.169.254", True), ("169.254.1.1", True), ("[fe80::1]", True), ("[fe80::1%25eth0]", True),
    ("[fd00:ec2::254]", True), ("[::ffff:169.254.169.254]", True),
    ("127.0.0.1", False), ("localhost", False), ("[::1]", False), ("192.168.1.10", False), ("ntfy.sh", False),
])
def test_webhooks_ntfy_and_service_checks_refuse_link_local_addresses(host, refused):
    """L3: only this computer reaches its link-local addresses (a cloud host's metadata service); its loopback stays
    allowed (a self-hosted ntfy or Home Assistant, an app a service check watches)."""
    url = f"http://{host}/hook"
    assert link_local_host(host.strip("[]").replace("%25", "%")) is refused
    for make in (lambda: WebhookConfig(name="w", url=url),
                 lambda: ServiceCheckConfig(id="s", name="S", url=url),
                 lambda: http_url(url, "the address", allow_query=True, local_link=False)):
        if refused:
            with pytest.raises(ValueError, match="link-local"):
                make()
        else:
            make()
    assert http_url(url, "public_url", allow_query=False) == url  # (the dashboard's own link is no destination)


async def test_the_page_refuses_a_link_local_ntfy_address(app_state, tmp_path):
    await _install(app_state, tmp_path)
    async with _client() as ac:
        res = await ac.put("/api/settings", json={"base_revision": 1, "secrets": {
            "ntfy.url": "http://169.254.169.254/latest/meta-data"}})
    assert res.status_code == 422 and res.json()["errors"][0]["where"] == "secrets.ntfy.url"


def test_a_stored_link_local_ntfy_address_is_not_used():
    store = SecretStore(data={"ntfy": {"url": "http://169.254.169.254/x", "token": NTFY_TOKEN}})
    found = build_channels(NotificationsConfig(), store, {}, None)
    assert (found.url, found.token) == (None, None)


# --- guesses of a saved header secret or ntfy token ------------------------------------------------------------------------

@pytest.fixture
def no_guesses():
    binding.CONFIRM_GUARD.reset()
    security.reset_rate_limits()
    yield
    binding.CONFIRM_GUARD.reset()
    security.reset_rate_limits()


async def _saved_secret(app_state, tmp_path, slot):
    """(manager, a function (value, **more) -> the body that types it) with both kinds of secret saved."""
    manager, _ = await _with_webhook(app_state, tmp_path)
    manager._token_set = lambda: security_config.token_set  # (as settings/component.py wires it)
    async with _client() as ac:
        assert (await ac.put("/api/settings", json={"base_revision": 2, "secrets": {
            "ntfy.url": "https://ntfy.example.com/t", "ntfy.token": NTFY_TOKEN}})).status_code == 200
    return manager, lambda value, **more: {
        "base_revision": manager.revision, "secrets": {slot: value}, "secret_targets": {"webhook_header.ha_token": ["ha"]},
        "secret_shown": _shown(manager), **more}


SAVED = pytest.mark.parametrize("slot, right", [("webhook_header.ha_token", HA_TOKEN), ("ntfy.token", NTFY_TOKEN)])


@SAVED
async def test_guesses_of_a_saved_secret_are_counted_and_then_right_and_wrong_look_the_same(
        app_state, tmp_path, monkeypatch, no_guesses, slot, right):
    """A copied cookie, without the current password: 5 wrong values, then the right one gets the answer of a wrong one."""
    manager, body = await _saved_secret(app_state, tmp_path, slot)
    cookie = _with_password(monkeypatch)
    async with _client() as ac:
        guesses = [(await ac.put("/api/settings", json=body(f"g{n}"), headers=cookie)).status_code for n in range(5)]
        locked = [await ac.put("/api/settings", json=body(v), headers=cookie) for v in ("g6", right)]
    assert guesses == [403] * 5
    assert [r.status_code for r in locked] == [429, 429] and locked[0].json() == locked[1].json()
    assert "current_password" in [e["where"] for e in locked[0].json()["errors"]]  # (the page then asks for it)
    assert manager.secret_value(slot) == right


@SAVED
async def test_the_owner_replaces_a_saved_secret_past_the_lock_and_the_count_starts_again(
        app_state, tmp_path, monkeypatch, no_guesses, slot, right):
    manager, body = await _saved_secret(app_state, tmp_path, slot)
    cookie = _with_password(monkeypatch)
    key = binding.saved_key(slot)
    async with _client() as ac:
        for n in range(6):
            res = await ac.put("/api/settings", json=body(f"new{n}", current_password=TOKEN), headers=cookie)
            assert res.status_code == 200, res.text
        assert binding.CONFIRM_GUARD._recent(key) == []
        for _ in range(5):  # someone else guessed
            binding.CONFIRM_GUARD.wrong(key)
        past = await ac.put("/api/settings", json=body("mine", current_password=TOKEN), headers=cookie)
    assert past.status_code == 200 and manager.secret_value(slot) == "mine"
    assert binding.CONFIRM_GUARD._recent(key) == []  # they were guesses of a value that is gone


@SAVED
async def test_the_pages_first_try_before_it_asks_for_the_password_never_locks_the_owner(
        app_state, tmp_path, monkeypatch, no_guesses, slot, right):
    manager, body = await _saved_secret(app_state, tmp_path, slot)
    cookie = _with_password(monkeypatch)
    async with _client() as ac:
        for n in range(7):  # save, 403, the page asks for the current password, save
            first = await ac.put("/api/settings", json=body(f"new{n}"), headers=cookie)
            again = await ac.put("/api/settings", json=body(f"new{n}", current_password=TOKEN), headers=cookie)
            assert (first.status_code, again.status_code) == (403, 200)
        assert manager.secret_value(slot) == "new6"
        # a refused save still counts
        assert (await ac.put("/api/settings", json=body("guess"), headers=cookie)).status_code == 403
    assert len(binding.CONFIRM_GUARD._recent(binding.saved_key(slot))) == 1


@SAVED
async def test_a_guess_with_a_wrong_current_password_is_counted_also_when_that_is_throttled(
        app_state, tmp_path, monkeypatch, no_guesses, slot, right):
    """After 5 wrong current passwords homeguard answers 429 itself: the guess that came with it still counts."""
    from fastapi import HTTPException
    from pengumon.api import settings as api
    _, body = await _saved_secret(app_state, tmp_path, slot)
    cookie = _with_password(monkeypatch)

    async def throttled(*args):
        raise HTTPException(status_code=429, detail="Too many failed sign-in attempts")

    async with _client() as ac:
        assert (await ac.put("/api/settings", json=body("g", current_password="wrong"), headers=cookie)).status_code == 403
        monkeypatch.setattr(api, "unconfirmed", throttled)
        assert (await ac.put("/api/settings", json=body("h", current_password="wrong"), headers=cookie)).status_code == 429
    assert len(binding.CONFIRM_GUARD._recent(binding.saved_key(slot))) == 2


@SAVED
async def test_without_a_password_replacing_a_saved_secret_is_not_counted(app_state, tmp_path, no_guesses, slot, right):
    manager, body = await _saved_secret(app_state, tmp_path, slot)
    async with _client() as ac:
        answers = [(await ac.put("/api/settings", json=body(f"new{n}"))).status_code for n in range(7)]
    assert answers == [200] * 7 and manager.secret_value(slot) == "new6"
    assert binding.CONFIRM_GUARD._recent(binding.saved_key(slot)) == []
