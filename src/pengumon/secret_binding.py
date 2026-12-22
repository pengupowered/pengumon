"""Where a stored secret may be sent: the place it was entered for.

A secret the owner typed (a device's password, a webhook's header secret, the ntfy token) goes only to the place it was
entered for. Anyone who may change settings (anyone on the network without a password, or a browser left signed in)
could otherwise move that place and receive the secret: point the router's address at their own server, name the
header secret from a new webhook of theirs, or point ntfy elsewhere.

Each stored secret has a binding in secrets.json under `bound` (one JSON text each, so a write replaces it whole and a
failed save can put it back like any other secret):

  bound.devices.<id>     ["<driver>", "<origin>", <tls verify>, "<ca file>" or null(, {<the driver's place options>})]:
                         the device's password and privacy password are used only while the device has exactly these.
                         ["enter_again", "<fingerprint>"] once a save moved or removed the device (the password was then
                         removed: the device says it needs the password again)
  bound.webhooks.<name>  [["<webhook id>", "<url>"], ...]: the webhooks (and their whole URLs) a header secret may be
                         sent to: the ones that named it when it was typed
  bound.ntfy             "<origin>" (or null): the ntfy URL origin the stored token was typed for
  bound.sources.<key>    {"fp": "<fingerprint>", "places": [...]}: a secret from the environment or a secret file
                         ("env:PENGUMON_DEVICE_<ID>_PASSWORD", "file:device:pengumon_<id>_password",
                         "env:privacy:PENGUMON_DEVICE_<ID>_PRIVACY_PASSWORD", ...: `source_key`): a salted
                         fingerprint of its value (never the value) and the places it may go (`SourcePins`)
  bound.salt             the random key of the fingerprints (HMAC-SHA256)

The rules that read these places are pure functions in pengumon.secret_rules.

An origin is scheme://host:port with the scheme's port filled in (`url_origin`). A driver can name options that change
how its secret travels (`place_options`: SNMP's version, security level and protocols): they are part of its place. The
previous release ignores `bound` and keeps it when it writes the file (it merges into what is there), so the file stays
readable by it.

A secret from the environment or a secret file cannot be removed by the page, and a restart is no proof that the owner
chose a new place (it happens without them: a reboot, an upgrade). Such a secret gets a new place only when the owner
types the same value on the page for it (Set up, or the header secret's or token's box), or when its value changes,
which only someone who can change the environment can do: a start that finds a new value binds it to the place it has
then. Until then it is held, and the device or webhook says so.

Secrets stored by a release from before bindings have none: the first start binds them to the settings in force then
(SettingsManager.load and CredentialSources), so nobody has to type a password again after an upgrade.
"""

import hashlib
import hmac
import json
import threading
import time
import secrets as random_secrets
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

from pengumon.secret_rules import may_go, same_value

BOUND = "bound"
ENTER_AGAIN = "enter_again"  # bound.devices.<id> after a save moved the device: its password was removed
CONFIRM = "confirm_in_setup"  # Device.password_hold: the environment's or a file's, held until typed for this place

DEFAULT_PORTS = {"http": 80, "https": 443, "snmp": 161}


def url_origin(url: Optional[str]) -> Optional[str]:
    """scheme://host:port of `url` (lower case, the scheme's default port written out, an IPv6 host in brackets), or
    None when it has no scheme or host or cannot be read. Two URLs with the same origin reach the same server."""
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        parts = urlsplit(url.strip())
        host, port = parts.hostname, parts.port
    except ValueError:
        return None
    scheme = (parts.scheme or "").lower()
    if not scheme or not host:
        return None
    if port is None:
        port = DEFAULT_PORTS.get(scheme)
    host = host.lower()
    shown = f"[{host}]" if ":" in host else host
    return f"{scheme}://{shown}" + (f":{port}" if port is not None else "")


def encode(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), sort_keys=True)


def decode(text: Any) -> Any:
    """The value of an encoded binding, or None for anything else (a missing or damaged entry binds nothing)."""
    if not isinstance(text, str):
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


# --- devices ---------------------------------------------------------------------------------------------------------

def device_place(cfg) -> str:
    """The encoded place of a device's credentials: its driver, URL origin, how its certificate is checked and the
    driver's `place_options` (how the secret travels: SNMP's version, security level and protocols)."""
    tls = getattr(cfg, "tls", None)
    place: list = [cfg.driver, url_origin(cfg.url), bool(getattr(tls, "verify", True)),
                   getattr(tls, "ca_file", None) or None]
    options = _place_options(cfg)
    if options:
        place.append(options)
    return encode(place)


def _place_options(cfg) -> Dict[str, Any]:
    from pengumon.drivers import DRIVERS  # (the drivers import the devices package: no module-level import)
    driver = DRIVERS.get(cfg.driver)
    names = getattr(driver, "place_options", ())
    if not names:
        return {}
    try:
        values = driver.options_model.model_validate(cfg.options or {}).model_dump(mode="json")
    except Exception:  # (a config the driver refuses never runs: any place it gets matches nothing)
        values = dict(cfg.options or {})
    return {name: values.get(name) for name in names}


def enter_again(fingerprint_: Optional[str], last_origin: Optional[str] = None) -> str:
    """bound.devices.<id> once a save removed the device's password: with the fingerprint of that password, so a start
    can tell a password typed again under an older release (bound to the device's place then) from the same one, and
    the origin it was last used at (Set up shows it next to the new address)."""
    return encode([ENTER_AGAIN, fingerprint_, last_origin])


def _enter_again_parts(value: Optional[str]) -> Optional[list]:
    if value == ENTER_AGAIN:
        return [ENTER_AGAIN, None, None]
    found = decode(value)
    if isinstance(found, list) and len(found) in (2, 3) and found[0] == ENTER_AGAIN:
        return (found + [None])[:3]
    return None


def is_enter_again(value: Optional[str]) -> bool:
    return _enter_again_parts(value) is not None


def enter_again_fingerprint(value: Optional[str]) -> Optional[str]:
    parts = _enter_again_parts(value)
    return parts[1] if parts else None


def enter_again_origin(value: Optional[str]) -> Optional[str]:
    """The origin the removed password was last used at, or None: also for a mark in which an earlier build stored the
    password's fingerprint as that origin (a fingerprint has no scheme and host)."""
    parts = _enter_again_parts(value)
    return parts[2] if parts and url_origin(parts[2]) is not None else None


def place_origin(place: Optional[str]) -> Optional[str]:
    """The URL origin in an encoded device place, or None (also for an "enter again" mark, which is no place: its second
    part is a fingerprint; `enter_again_origin` reads it)."""
    if is_enter_again(place):
        return None
    found = decode(place)
    return found[1] if isinstance(found, list) and len(found) >= 2 and isinstance(found[1], str) else None


def device_path(device_id: str) -> Tuple[str, ...]:
    return (BOUND, "devices", device_id)


def stored_device_place(data: dict, device_id: str) -> Optional[str]:
    """bound.devices.<id> as stored (an encoded place or ENTER_AGAIN), or None."""
    node = data.get(BOUND) if isinstance(data, dict) else None
    node = node.get("devices") if isinstance(node, dict) else None
    value = node.get(device_id) if isinstance(node, dict) else None
    return value if isinstance(value, str) and value else None


def stored_device_secret(data: dict, device_id: str) -> bool:
    """Whether secrets.json holds a password or privacy password for the device."""
    devices = data.get("devices") if isinstance(data, dict) else None
    entry = devices.get(device_id) if isinstance(devices, dict) else None
    return isinstance(entry, dict) and any(isinstance(entry.get(k), str) and entry.get(k)
                                           for k in ("password", "privacy_password"))


def device_binding_update(device_id: str, place: str) -> dict:
    return {BOUND: {"devices": {device_id: place}}}


# --- webhook header secrets ----------------------------------------------------------------------------------------

def header_path(name: str) -> Tuple[str, ...]:
    return (BOUND, "webhooks", name)


def webhook_place(webhook_id: Optional[str], url: Optional[str]) -> Tuple[str, Optional[str]]:
    """Where a header secret goes: the webhook and its whole URL (the URL itself is a secret here, and another path on
    the same server can belong to someone else)."""
    return (str(webhook_id), url.strip() if isinstance(url, str) and url.strip() else None)


def header_users(pairs: Iterable[Sequence[Optional[str]]]) -> str:
    """The encoded list of (webhook id, URL) pairs a header secret may go to (sorted, no duplicates)."""
    return encode(sorted({(str(w), o) for w, o in pairs}, key=lambda p: (p[0], p[1] or "")))


def stored_header_users(data: dict, name: str) -> Optional[List[Tuple[str, Optional[str]]]]:
    """The (webhook id, URL) pairs bound.webhooks.<name> allows, or None when it has no binding."""
    node = data.get(BOUND) if isinstance(data, dict) else None
    node = node.get("webhooks") if isinstance(node, dict) else None
    value = decode(node.get(name)) if isinstance(node, dict) else None
    if not isinstance(value, list):
        return None
    return [(p[0], p[1]) for p in value if isinstance(p, list) and len(p) == 2]


# --- the ntfy token --------------------------------------------------------------------------------------------------

NTFY_PATH: Tuple[str, ...] = (BOUND, "ntfy")


def stored_ntfy_origin(data: dict) -> Tuple[bool, Optional[str]]:
    """(whether the token has a binding, the origin it is bound to)."""
    node = data.get(BOUND) if isinstance(data, dict) else None
    if not isinstance(node, dict) or not isinstance(node.get("ntfy"), str):
        return False, None
    value = decode(node["ntfy"])
    return True, value if isinstance(value, str) else None


def nested(path: Tuple[str, ...], value: Any) -> dict:
    """{path[0]: {path[1]: ... value}}: an update for SecretStore.change."""
    out: Any = value
    for part in reversed(path):
        out = {part: out}
    return out


# --- secrets from the environment and secret files ------------------------------------------------------------------

SOURCES = "sources"
SALT_PATH: Tuple[str, ...] = (BOUND, "salt")


def source_path(key: str) -> Tuple[str, ...]:
    return (BOUND, SOURCES, key)


def env_key(variable: str, kind: str = "device") -> str:
    """The record key of an environment variable. A privacy password has its own kind: PENGUMON_DEVICE_<X>_PRIVACY_PASSWORD
    is device "x"'s privacy password and device "x_privacy"'s password, and the two must not share a record (review
    6, N5). The others keep the key they always had."""
    return f"env:privacy:{variable}" if kind == "privacy" else f"env:{variable}"


def file_key(name: str, kind: str = "device") -> str:
    """The record key of a secret file: by kind ("device", "privacy", "webhook"), since a device id `webhook_<x>` and a
    header secret `<x>_password` have the same file name (pengumon_webhook_<x>_password), and so do device `<x>`'s
    privacy password and device `<x>_privacy`'s password (pengumon_<x>_privacy_password): they must not share a record.
    The file names themselves are unchanged (docs/configuration.md)."""
    return f"file:{kind}:{name}"


def saved_key(slot: str) -> str:
    """ConfirmGuard's key for guesses of a header secret or the ntfy token saved in the settings (it has no record)."""
    return f"saved:{slot}"


def legacy_keys(key: str) -> List[str]:
    """The keys the same record had in earlier builds, newest first: before the kind was in a secret file's key (round 2
    to 3 builds before 1.0), and before a privacy password had a kind of its own (both kinds then shared one record)."""
    if key.startswith("env:privacy:"):
        return [f"env:{key[len('env:privacy:'):]}"]
    parts = key.split(":", 2)
    if len(parts) != 3 or parts[0] != "file":
        return []
    return ([f"file:device:{parts[2]}"] if parts[1] == "privacy" else []) + [f"file:{parts[2]}"]


def source_key(source: str, kind: str = "device") -> Optional[str]:
    """The record key of a credential source as CredentialSources names it ("environment X", a secret file's path), of
    `kind` ("device" for a device's password, "privacy" for its privacy password)."""
    if source.startswith("environment "):
        return env_key(source[len("environment "):], kind)
    if "/" in source or "\\" in source:
        return file_key(source.replace("\\", "/").rsplit("/", 1)[-1], kind)
    return None


# The fingerprint's work factor: scrypt with N = 2**14, r = 8 (16 MiB, about 50 ms a value on a small computer). A
# fingerprint is made at start for each secret from the environment or a secret file, and when a save removes a saved
# password; a guess from a stolen secrets.json or backup costs the same.
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 14, 8, 1
SCRYPT_PREFIX = "scrypt:"


def _salt(store) -> Optional[bytes]:
    text = store.get(SALT_PATH)
    try:
        salt = bytes.fromhex(text) if text else None
    except ValueError:
        return None
    return salt if salt and len(salt) >= 16 else None


def salt_for_write(store) -> Tuple[bytes, dict]:
    """(the salt, the update that writes it): the update is empty when secrets.json has one. Written in the same change
    as the fingerprints made with it, never on its own."""
    salt = _salt(store)
    if salt is not None:
        return salt, {}
    text = random_secrets.token_hex(32)
    return bytes.fromhex(text), nested(SALT_PATH, text)


def _scrypt(salt: bytes, value: str) -> str:
    digest = hashlib.scrypt(value.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P,
                            maxmem=64 * 1024 * 1024, dklen=32)
    return SCRYPT_PREFIX + digest.hex()


def fingerprint_with(store, value: str) -> Tuple[str, dict]:
    """(a salted, slow fingerprint of a secret's value, the update that writes a new salt if one was made). It tells a
    changed value from the same one and holds nothing to send. Never log it."""
    salt, update = salt_for_write(store)
    return _scrypt(salt, value), update


def same_fingerprint(store, value: str, fp: Optional[str]) -> bool:
    """Whether `value` has the fingerprint `fp` (an scrypt one, or an HMAC one from a build before 1.0)."""
    salt = _salt(store)
    if salt is None or not isinstance(fp, str):
        return False
    if fp.startswith(SCRYPT_PREFIX):
        return hmac.compare_digest(_scrypt(salt, value), fp)
    return hmac.compare_digest(hmac.new(salt, value.encode("utf-8"), hashlib.sha256).hexdigest(), fp)


def _write(store, updates: dict, removals: Sequence[Tuple[str, ...]] = ()) -> None:
    """A binding write that must not stop the app: when secrets.json cannot be written it holds for this run only."""
    from pengumon.secrets import SecretsFileUnusable  # (secrets imports this module)
    try:
        store.change(updates, list(removals))
    except (SecretsFileUnusable, OSError):
        store.remember(updates)
        for path in removals:
            store.forget(path)


def merge_updates(into: dict, update: dict) -> dict:
    from pengumon.secrets import _merge
    _merge(into, json.loads(json.dumps(update)))
    return into


def place_last(place: Optional[str]) -> Optional[str]:
    """The address (URL origin) in a place of any kind: a device's, a header secret's (webhook id, URL) or ntfy's."""
    found = decode(place)
    if isinstance(found, str):
        return found
    if isinstance(found, list) and len(found) == 2 and (found[1] is None or isinstance(found[1], str)) \
            and not (found and found[0] == ENTER_AGAIN):
        return url_origin(found[1])
    return place_origin(place)


def _record_text(fp: Optional[str], places: List[str], last: Optional[str]) -> str:
    record: Dict[str, Any] = {"fp": fp, "places": places}
    if last:
        record["last"] = last  # the address it was last sent to (kept when its places go: Set up shows it)
    return encode(record)


class SourcePins:
    """The places a secret from the environment or a secret file may go (bound.sources.<key>).

    `start_all` runs once per start for every such secret. A record keeps its places, whatever the value now: a new
    value (someone changed the variable or the file) and a lost salt only renew the fingerprint, since a restart or a
    new value is no proof that the owner chose where the device points now. A secret without a record gets the places
    it is used at now only at the first start of the secret bindings (the upgrade to 1.0, marked in the settings
    database, so a lost or replaced secrets.json does not count); otherwise none, until the owner types it on the page.
    After that a place is added only by `confirm` (the owner typed the same value for it) and removed by `drop`.
    Before `started` (tests, tools), a key without a record is pinned in memory to the first place it is asked for."""

    def __init__(self, store):
        self.store = store
        self.started = False
        self._lazy: Dict[str, List[str]] = {}

    def record(self, key: str) -> Optional[dict]:
        found = decode(self.store.get(source_path(key)))
        if not isinstance(found, dict) or not isinstance(found.get("places"), list):
            return None
        return found

    def places(self, key: str) -> Optional[List[str]]:
        found = self.record(key)
        return [p for p in found["places"] if isinstance(p, str)] if found else None

    def start_all(self, secrets: Dict[str, Tuple[str, Iterable[str]]], first: bool, log=None) -> Dict[str, List[str]]:
        """{key: places for this run} of {key: (value, the places it is used at now)} (see the class), written in one
        change with the salt when a fingerprint needed one."""
        salt, updates = salt_for_write(self.store) if secrets else (b"", {})
        salt_new = bool(updates)
        out: Dict[str, List[str]] = {}
        for key, (value, places_now) in sorted(secrets.items()):
            found = self.record(key)
            for older in legacy_keys(key) if found is None else ():
                found = self.record(older)  # (its record from an earlier build: kept, under the new key; one that was
                if found is not None:       # shared by two kinds is copied to each, with places that only fit one)
                    merge_updates(updates, nested(source_path(key), encode(found)))
                    break
            kind, name = key.split(":", 1)
            if found is not None:
                places = [p for p in found["places"] if isinstance(p, str)]
                fp = found.get("fp")
                same = (not salt_new and isinstance(fp, str) and fp.startswith(SCRYPT_PREFIX)
                        and same_fingerprint(self.store, value, fp))
                if not same:
                    legacy = not salt_new and isinstance(fp, str) and same_fingerprint(self.store, value, fp)
                    if log is not None and not legacy and not salt_new:
                        log.info(f"The secret in {kind} {name} has a new value: it goes where the old one went "
                                 f"({len(places)} place(s)); to send it elsewhere, type it on the page", source=key)
                    merge_updates(updates, nested(source_path(key), _record_text(
                        _scrypt(salt, value), places, found.get("last"))))
            else:
                places = sorted(set(places_now)) if first else []
                merge_updates(updates, nested(source_path(key), _record_text(
                    _scrypt(salt, value), places, place_last(places[-1]) if places else None)))
                if log is not None:
                    log.info(f"The secret in {kind} {name} " + (
                        f"is bound to the {len(places)} place(s) it is used at now (the first start with bindings)"
                        if first else "has no record: it goes nowhere until it is typed on the page (Set up, or its "
                                      "box in Settings > Alerts)"), source=key)
            out[key] = places
        if updates:
            _write(self.store, updates)
        return out

    def allows(self, key: str, place: str) -> bool:
        places = self.places(key)
        if places is None:
            if self.started:
                return False
            places = self._lazy.setdefault(key, [place])
        return may_go(place, places)

    def confirm(self, key: str, value: str, places: Iterable[str]) -> None:
        """The owner typed this secret's value for `places`: they are where it goes from now (replacing the others)."""
        places = list(places)
        _write(self.store, self.update(key, value, places, newest=places[-1] if places else None))

    def add(self, key: str, value: str, places: Iterable[str]) -> dict:
        """An update that adds `places` to the ones on record (the owner typed the same value for them)."""
        return self.update(key, value, sorted(set((self.places(key) or []) + list(places))))

    def drop(self, key: str, places: Iterable[str]) -> Optional[dict]:
        """The record of `key` without `places` (an update for SecretStore.change), or None when nothing changes."""
        found = self.record(key)
        if found is None:
            return None
        gone = set(places)
        kept = [p for p in found["places"] if p not in gone]
        if kept == found["places"]:
            return None
        dropped = [p for p in found["places"] if p in gone]
        last = found.get("last") or (place_last(dropped[-1]) if dropped else None)
        return nested(source_path(key), _record_text(found.get("fp"), kept, last))

    def last(self, key: str) -> Optional[str]:
        """The address the secret was last sent to (its most recent place, also after its places were removed)."""
        found = self.record(key)
        if found is None:
            return None
        if isinstance(found.get("last"), str):
            return found["last"]
        places = [p for p in found["places"] if isinstance(p, str)]
        return place_last(places[-1]) if places else None

    def update(self, key: str, value: str, places: Iterable[str], newest: Optional[str] = None) -> dict:
        """The record of `key` with `places` (`newest`: the one just added, its most recent), with the salt when one
        is made, as an update for SecretStore.change."""
        places = list(places)
        fp, update = fingerprint_with(self.store, value)
        last = place_last(newest) if newest else (place_last(places[-1]) if places else self.last(key))
        return merge_updates(update, nested(source_path(key), _record_text(fp, sorted(set(places)), last)))


def leaf_paths(tree: Any, prefix: Tuple[str, ...] = ()) -> List[Tuple[str, ...]]:
    """The paths of the values of a nested dict."""
    if not isinstance(tree, dict):
        return [prefix]
    out: List[Tuple[str, ...]] = []
    for key, value in tree.items():
        out += leaf_paths(value, prefix + (key,))
    return out


def leaves(tree: Any) -> List[Tuple[Tuple[str, ...], Any]]:
    """(path, value) of every value of a nested dict."""
    out = []
    for path in leaf_paths(tree):
        node = tree
        for part in path:
            node = node[part]
        out.append((path, node))
    return out


SAME, WRONG, LOCKED = "same", "wrong", "locked"  # ConfirmGuard.check


class ConfirmGuard:
    """Wrong confirmations of a secret from the environment or a secret file (a value typed on the page or in Set up
    that is not the same): each is a guess of that secret, made where no device's own lockout counts it. So is, with a
    password set, another value typed for a saved header secret or ntfy token without the current password
    (`saved_key`; SettingsManager counts it when the save is refused). After LIMIT
    wrong ones within WINDOW seconds, the secret takes no confirmation until the window has passed (logged once)."""

    LIMIT, WINDOW = 5, 3600.0

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._wrong: Dict[str, List[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str) -> List[float]:
        now = self._clock()
        kept = [t for t in self._wrong.get(key, []) if now - t < self.WINDOW]
        self._wrong[key] = kept
        return kept

    def check(self, key: str, typed: str, known: str, *, owner: bool = False, log=None) -> str:
        """The one place that compares a value typed for a secret from the environment or a secret file: SAME, WRONG
        (counted), or LOCKED (nothing compared, nothing counted), which the `owner` (the right current password came
        with it) is let past."""
        if self.locked(key) and not owner:
            return LOCKED
        if same_value(typed, known):
            return SAME
        self.wrong(key, log)
        return WRONG

    def locked(self, key: str) -> bool:
        with self._lock:
            return len(self._recent(key)) >= self.LIMIT

    def wrong(self, key: str, log=None) -> None:
        with self._lock:
            recent = self._recent(key)
            recent.append(self._clock())
            if len(recent) == self.LIMIT and log is not None:
                log.warning(f"{self.LIMIT} wrong confirmations of the secret in {key.split(':', 1)[0]} "
                            f"{key.split(':', 1)[1]} within an hour: it takes none for an hour. Someone may be "
                            "guessing it", source=key)

    def forget(self, key: str) -> None:
        """The owner replaced the secret: the guesses were of a value that is gone (one is the page's own first try,
        made before it asks for the current password)."""
        with self._lock:
            self._wrong.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self._wrong.clear()


CONFIRM_GUARD = ConfirmGuard()
TOO_MANY_WRONG = ("Too many wrong tries for this password: it takes no confirmation for an hour, or until Pengumon "
                  "restarts. Nothing was saved.")
# With a password set, the owner gets past the lock with the current password (the page then asks for it): someone
# else's guesses do not lock them out. In open mode there is nothing to tell the owner by (review 6, N4).
TOO_MANY_WRONG_ASK = ("Too many wrong tries for this password: it takes no confirmation for an hour, or until Pengumon "
                      "restarts. Enter the current password to confirm it anyway. Nothing was saved.")


def too_many_wrong(password_set: bool) -> str:
    return TOO_MANY_WRONG_ASK if password_set else TOO_MANY_WRONG
