"""Device credentials: where each device's username and password come from, and how new ones are stored.

Sources, highest first (the first one that has a value wins, separately for the username and the password):

  password                                          username
  1. env PENGUMON_DEVICE_<ID>_PASSWORD              1. env PENGUMON_DEVICE_<ID>_USERNAME
  2. file /run/secrets/pengumon_<id>_password       2. data/secrets.json devices.<id>.username
  3. data/secrets.json devices.<id>.password        3. `username` in the device's config (default "admin")

<ID> is the id upper-cased with '-' as '_'. An SNMPv3 device with security level authPriv also has a privacy password,
from the same kinds of sources: env PENGUMON_DEVICE_<ID>_PRIVACY_PASSWORD, file /run/secrets/pengumon_<id>_privacy_password,
data/secrets.json devices.<id>.privacy_password. Everything is read once, at startup (SecretStore keeps secrets.json; the
secret files are read when a device's credentials are resolved). Credentials entered in the dashboard are written
under devices.<id>.

Passwords are never logged or returned: only the name of the source that supplied them.

A password is used only at the place it was entered for (pengumon.secret_binding): secrets.json's only while the device
has the driver, URL origin, certificate check (and SNMP version and security) it was saved with; the environment's and a
secret file's only at the places on record for it (where it was first used, and where the owner typed it in Set up).
Otherwise the device has no password and says why (`Credentials.hold`).
"""

import json
import os
import re
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path
from secrets import token_hex
from typing import TYPE_CHECKING, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from pengumon import paths
from pengumon import secret_binding as binding
from pengumon.secret_rules import may_go, same_value
from pengumon.observability import get_logger

if TYPE_CHECKING:  # (annotations only: the credentials do not import the devices package)
    from pengumon.devices.settings import DeviceConfig

_log = get_logger("pengumon.secrets")

SECRETS_DIR = Path("/run/secrets")  # Podman / Docker secrets
SECRETS_PATH = paths.secrets_path()  # <data directory>/secrets.json
SECRET_FILE_MAX_BYTES = 4096  # a password file larger than this is a mistake (a key, a log), not a password


def credential_env_name(device_id: str) -> str:
    """The <ID> in PENGUMON_DEVICE_<ID>_PASSWORD: upper case, '-' as '_' (environment names allow no '-')."""
    return device_id.upper().replace("-", "_")


def password_env_var(device_id: str) -> str:
    return f"PENGUMON_DEVICE_{credential_env_name(device_id)}_PASSWORD"


def username_env_var(device_id: str) -> str:
    return f"PENGUMON_DEVICE_{credential_env_name(device_id)}_USERNAME"


def secret_file_name(device_id: str) -> str:
    return f"pengumon_{device_id}_password"


def privacy_password_env_var(device_id: str) -> str:
    return f"PENGUMON_DEVICE_{credential_env_name(device_id)}_PRIVACY_PASSWORD"


def privacy_secret_file_name(device_id: str) -> str:
    return f"pengumon_{device_id}_privacy_password"


# The record kind (pengumon.secret_binding.source_key) of each password a device has
RECORD_KIND = {"password": "device", "privacy_password": "privacy"}


def webhook_secret_env_var(name: str) -> str:
    return "PENGUMON_WEBHOOK_SECRET_" + "".join(c if c.isalnum() else "_" for c in name).upper()


def resolve_webhook_secret(name: str, *, env: Optional[Mapping[str, str]] = None,
                           secrets_dir: Optional[Path] = SECRETS_DIR,
                           store: Optional["SecretStore"] = None) -> Optional[str]:
    """The value of a secret a webhook header names ("secret:<name>" in config): the environment variable
    PENGUMON_WEBHOOK_SECRET_<NAME>, else the file <secrets dir>/pengumon_webhook_<name>, else data/secrets.json
    webhooks.<name>. None when none has it. Never logged."""
    env = os.environ if env is None else env
    if env.get(webhook_secret_env_var(name)):
        return env[webhook_secret_env_var(name)]
    if secrets_dir is not None:
        found = _read_secret_file(secrets_dir / f"pengumon_webhook_{name}", f"webhook:{name}")
        if found is not None:
            return found[0]
    hooks = (store or SecretStore()).data().get("webhooks")
    return _text(hooks.get(name)) if isinstance(hooks, dict) else None


@dataclass(frozen=True)
class Credentials:
    """A device's login and where each half came from. `password_source` is None when no source has a password."""

    username: str
    password: Optional[str] = field(repr=False)
    username_source: str = "config"
    password_source: Optional[str] = None
    # SNMPv3 authPriv only (every device has the sources; only the snmp driver reads it)
    privacy_password: Optional[str] = field(default=None, repr=False)
    privacy_password_source: Optional[str] = None
    # Why a password the sources have is not used here (pengumon.secret_binding): ENTER_AGAIN (the saved one was for
    # another address, kind or certificate check, and was removed) or CONFIRM (the environment's or a secret file's
    # was never used at this place: the owner types the same password in Set up to send it here); None when nothing
    # is held.
    hold: Optional[str] = None
    hold_source: Optional[str] = None  # CONFIRM: the source held back ("environment PENGUMON_DEVICE_...")
    last_used: Optional[str] = None  # with a hold: the address (URL origin) the password was last sent to

    @property
    def has_password(self) -> bool:
        return bool(self.password)

    def describe(self) -> str:
        """For logs: where the credentials came from, never what they are."""
        if self.password_source is None:
            return "no password configured"
        if self.username_source == self.password_source:
            return f"credentials from {self.password_source}"
        return f"password from {self.password_source}, username from {self.username_source}"


def credential_updates(device_id: str, username: str, password: str, privacy_password: Optional[str] = None,
                       device: Optional["DeviceConfig"] = None) -> dict:
    """What SecretStore.write merges in for new credentials (a privacy password only when one is given: the stored
    one is kept otherwise), bound to the place `device` has now (pengumon.secret_binding; none without one)."""
    entry = {"username": username, "password": password}
    if privacy_password is not None:
        entry["privacy_password"] = privacy_password
    updates: dict = {"devices": {device_id: entry}}
    if device is not None:
        updates.update(binding.device_binding_update(device_id, binding.device_place(device)))
    return updates


BOUND_DEVICES, BOUND_HEADERS, BOUND_NTFY = "devices", "webhooks", "ntfy"


def unbound_device_places(store: "SecretStore", devices) -> Dict[str, str]:
    """{device id: place} of the configured devices whose saved password has no binding (a release before bindings
    stored it), or whose binding says "enter again" for another password than the one stored now (one typed again
    under an older release, after this build removed the earlier one): bound to the device as it is now."""
    data = store.data()
    out = {}
    for cfg in devices:
        if not binding.stored_device_secret(data, cfg.id):
            continue
        bound = binding.stored_device_place(data, cfg.id)
        if bound is None:
            out[cfg.id] = binding.device_place(cfg)
        elif binding.is_enter_again(bound):
            old = binding.enter_again_fingerprint(bound)
            current = _stored_secret_text(data, cfg.id)
            if old is not None and current is not None and not binding.same_fingerprint(store, current, old):
                out[cfg.id] = binding.device_place(cfg)
    return out


def stored_device_fingerprint(store: "SecretStore", device_id: str) -> Tuple[Optional[str], dict]:
    """(the fingerprint of the device's saved password and privacy password, for its "enter again" mark; the update
    that writes a new salt, to go with it)."""
    text = _stored_secret_text(store.data(), device_id)
    return binding.fingerprint_with(store, text) if text is not None else (None, {})


def _stored_secret_text(data: dict, device_id: str) -> Optional[str]:
    devices = data.get("devices") if isinstance(data, dict) else None
    entry = devices.get(device_id) if isinstance(devices, dict) else None
    if not isinstance(entry, dict):
        return None
    parts = [entry.get(k) if isinstance(entry.get(k), str) else "" for k in ("password", "privacy_password")]
    return "\n".join(parts) if any(parts) else None


def bind_unbound(store: "SecretStore", places: Dict[str, object]) -> None:
    """Writes the bindings of secrets stored without one (a release before bindings): {"devices": {id: place},
    "webhooks": {name: users}, "ntfy": origin}. When the file cannot be written they hold for this run only (the next
    start tries again), logged."""
    updates = {binding.BOUND: places}
    try:
        store.change(updates)
    except (SecretsFileUnusable, OSError) as e:
        _log.error(f"The places of the stored secrets could not be written to secrets.json ({type(e).__name__}); they "
                   "hold until Pengumon stops")
        store.remember(updates)
        return
    count = sum(len(v) if isinstance(v, dict) else 1 for v in places.values())
    _log.info(f"Bound {count} stored secret(s) to the place they are used now: each is sent only there "
              "(a device's address, kind and certificate check; a webhook and its address; the ntfy address)")


class SecretStore:
    """data/secrets.json: read once (then kept), written atomically with mode 0600 (update_secrets), merged
    one device entry at a time. One instance per app (AppState.secret_store), so every reader and writer uses the
    same path, and tests point it elsewhere by passing a path."""

    def __init__(self, path: Optional[Path] = None, *, data: Optional[dict] = None):
        """`path` defaults to SECRETS_PATH (looked up now); `data` preloads the content instead of reading
        the file (tests)."""
        self.path = Path(path) if path is not None else SECRETS_PATH
        self._data = data
        self._problem: Optional[str] = None

    def data(self) -> dict:
        """The parsed file, read on first use; {} when it is missing or unusable (logged, without its content)."""
        if self._data is None:
            self._data, self._problem = _read_store(self.path)
        return self._data

    @property
    def problem(self) -> Optional[str]:
        """Why the file could not be used when it was read ("is not valid JSON"), else None (also for a missing file).
        The sign-in reads it: a damaged file must not open a dashboard that had a password (pengumon.access)."""
        self.data()
        return self._problem

    def write(self, updates: dict) -> None:
        """Merges `updates` into the file and into what data() returns. Raises SecretsFileUnusable (nothing
        written) when the file on disk cannot be read or parsed."""
        self.data()
        update_secrets(updates, self.path)
        _merge(self.data(), json.loads(json.dumps(updates)))

    def forget(self, path: Tuple[str, ...]) -> None:
        """Removes `path` from what data() returns only, not the file."""
        _remove_path(self.data(), tuple(path))

    def remember(self, updates: dict) -> None:
        """Merges `updates` into what data() returns only, not the file (a binding the file would not take)."""
        _merge(self.data(), json.loads(json.dumps(updates)))

    def label(self, key: str) -> str:
        """A source name for logs: "data/secrets.json devices.router.password"."""
        return f"{self.path} {key}"

    def get(self, path: Tuple[str, ...]) -> Optional[str]:
        """The text at `path` ("ntfy", "url"), or None when it is missing, empty or not text. Never log it."""
        node: object = self.data()
        for part in path:
            node = node.get(part) if isinstance(node, dict) else None
        return _text(node)

    def remove(self, path: Tuple[str, ...]) -> None:
        """Removes the entry at `path` from the file and from what data() returns (`write` can only merge)."""
        self.change({}, [path])

    def change(self, updates: dict, removals: Sequence[Tuple[str, ...]] = ()) -> None:
        """Merges `updates` and removes `removals` (paths; a parent left empty goes too) in one atomic write of the
        file, then updates what data() returns. Nothing is written when neither changes anything, nor when the file
        on disk cannot be read or parsed (SecretsFileUnusable)."""
        memory = json.loads(json.dumps(self.data()))  # converted before the change, as in write()
        _merge(memory, json.loads(json.dumps(updates)))
        for path in removals:
            _remove_path(memory, tuple(path))
        if memory == self.data():
            return
        on_disk = _read_for_write(self.path)
        _merge(on_disk, json.loads(json.dumps(updates)))
        for path in removals:
            _remove_path(on_disk, tuple(path))
        write_secrets(on_disk, self.path)
        self._data = memory


class CredentialSources:
    """The credential sources of one process: the environment, the secrets directory and the SecretStore.
    `resolve` picks each device's credentials from them; `outranking` says which source would override credentials
    saved to the store."""

    def __init__(self, *, env: Optional[Mapping[str, str]] = None, secrets_dir: Optional[Path] = SECRETS_DIR,
                 secrets_file: Optional[Path] = None, store: Union["SecretStore", dict, None] = None):
        """`env` defaults to os.environ; `secrets_dir` None skips the secret files; `store` is the app's SecretStore
        (or, for tests, the parsed content as a dict); without one, `secrets_file` (default SECRETS_PATH)."""
        self._env = os.environ if env is None else env
        self._dir = secrets_dir
        if isinstance(store, SecretStore):
            self.store = store
        else:
            self.store = SecretStore(secrets_file, data=store)
        self._files: Dict[str, Optional[Tuple[str, str]]] = {}  # secret file name -> (secret, source): read once
        # Where the environment's and the secret files' passwords may go (pengumon.secret_binding.SourcePins)
        self.pins = binding.SourcePins(self.store)
        self._stored_pins: Dict[str, str] = {}  # before `start`: unbound saved passwords, pinned at first use

    @property
    def _started(self) -> bool:
        return self.pins.started

    def start(self, devices, *, first: bool = True) -> None:
        """At start: every password and privacy password from the environment or a secret file keeps the places on
        record for it, whatever its value now (pengumon.secret_binding.SourcePins). One without a record is bound to
        the place its device has now only at the `first` start with bindings (the upgrade to 1.0, which the settings
        database marks: SettingsManager.binding_first_start); otherwise it goes nowhere until the owner types it in Set
        up. Saved passwords without a binding (from a release before bindings) are bound to the device as it is now
        (SettingsManager.load does this already; this is for a store it did not see)."""
        devices = list(devices)
        places: Dict[str, List[str]] = {}
        for cfg in devices:
            place = binding.device_place(cfg)
            for key in self._keys(cfg.id):
                places.setdefault(key, []).append(place)
        present = self._present_sources(devices)
        self.pins.start_all({key: (value, places.get(key, [])) for key, value in present.items()}, first, _log)
        self.pins.started = True
        unbound = unbound_device_places(self.store, devices)
        if unbound:
            bind_unbound(self.store, {BOUND_DEVICES: unbound})

    def _keys(self, device_id: str) -> List[str]:
        return [binding.env_key(password_env_var(device_id)),
                binding.env_key(privacy_password_env_var(device_id), "privacy"),
                binding.file_key(secret_file_name(device_id), "device"),
                binding.file_key(privacy_secret_file_name(device_id), "privacy")]

    def _present_sources(self, devices) -> Dict[str, str]:
        """{record key: value} of every device password in the environment and the secrets folder now, also of devices
        that are not configured (their record says they go nowhere yet)."""
        found: Dict[str, str] = {}
        for name, value in self._env.items():
            if name.startswith("PENGUMON_DEVICE_") and name.endswith("_PASSWORD") and value:
                found[binding.env_key(name)] = value  # (a device's password; one named *_PRIVACY_PASSWORD may also
                if name.endswith("_PRIVACY_PASSWORD"):  # be another device's privacy password: a record of each kind)
                    found[binding.env_key(name, "privacy")] = value
        names = set()
        for cfg in devices:
            names |= {secret_file_name(cfg.id), privacy_secret_file_name(cfg.id)}
        if self._dir is not None:
            try:
                names |= {n for n in os.listdir(self._dir) if n.startswith("pengumon_") and n.endswith("_password")
                          and not n.startswith("pengumon_webhook_")}
            except OSError:
                pass
        for name in sorted(names):
            got = self._secret_file(name[len("pengumon_"):-len("_password")], name)
            if got is not None:
                found[binding.file_key(name, "device")] = got[0]
                if name.endswith("_privacy_password"):
                    found[binding.file_key(name, "privacy")] = got[0]
        return found

    @classmethod
    def none(cls) -> "CredentialSources":
        """No sources at all: every device has the username of its config and no password (tests, tools)."""
        return cls(env={}, secrets_dir=None, store={})

    def resolve(self, device: "DeviceConfig") -> Credentials:
        """The device's credentials, from the first source that has each half, as far as they may go to the place the
        device has now (module docstring): a password held back is left out and `hold` says why."""
        place = binding.device_place(device)
        hold = hold_source = None
        above = self._password_above_store(device.id)
        privacy_above = self._privacy_above_store(device.id)
        for kind, found in (("device", above), ("privacy", privacy_above)):
            if found is not None and not self._source_allows(found[1], place, kind):
                hold, hold_source = binding.CONFIRM, found[1]
        if hold is not None:
            _log.warning(f"Device {device.id}: the password from {hold_source} is not sent to it: it was not used at "
                         "this address, kind or certificate check before. Enter the same password with Set up to "
                         "send it there", device=device.id)
            above = privacy_above = None
        stored_ok = self._stored_place_ok(device.id, place)
        password, password_source = above or (self._stored(device.id, "password") if stored_ok else (None, None))
        privacy, privacy_source = privacy_above or (self._stored(device.id, "privacy_password") if stored_ok
                                                    else (None, None))
        if hold is None and not stored_ok and (
                binding.stored_device_secret(self.store.data(), device.id)
                or binding.is_enter_again(binding.stored_device_place(self.store.data(), device.id))):
            hold = binding.ENTER_AGAIN
        username, username_source = (self._from_env(username_env_var(device.id))
                                     or self._stored(device.id, "username"))
        if not username:
            username, username_source = device.username, "config"
        return Credentials(username=username, password=password, username_source=username_source,
                           password_source=password_source, privacy_password=privacy,
                           privacy_password_source=privacy_source,
                           hold=hold if password is None else None,
                           hold_source=hold_source if password is None else None,
                           last_used=self.last_used(device) if password is None and hold is not None else None)

    def _source_allows(self, source: str, place: str, kind: str = "device") -> bool:
        key = binding.source_key(source, kind)
        return key is not None and self.pins.allows(key, place)

    def confirm(self, device: "DeviceConfig", password: str, privacy_password: Optional[str] = None) -> Dict[str, str]:
        """Set up typed `password` (and `privacy_password`) for the place `device` has now: each one equal to the
        environment's or a secret file's value makes this place the one it goes to (the owner showed they know it).
        {"password" / "privacy_password": the source confirmed, by name (never a value)}."""
        place = binding.device_place(device)
        confirmed: Dict[str, str] = {}
        for kind, found, typed in (("password", self._password_above_store(device.id), password),
                                   ("privacy_password", self._privacy_above_store(device.id), privacy_password)):
            if found is None or typed is None:
                continue
            key = binding.source_key(found[1], RECORD_KIND[kind])
            if key is not None and same_value(typed, found[0]):
                self.pins.confirm(key, found[0], [place])
                confirmed[kind] = found[1]
        return confirmed

    def held_sources(self, device: "DeviceConfig") -> List[str]:
        """The environment's or secret files' sources of the device's passwords that do not go to its place now."""
        place = binding.device_place(device)
        return [found[1] for kind, found in (("device", self._password_above_store(device.id)),
                                             ("privacy", self._privacy_above_store(device.id)))
                if found is not None and not self._source_allows(found[1], place, kind)]

    def above_store(self, device_id: str) -> Dict[str, Tuple[str, str]]:
        """{"password" / "privacy_password": (value, source)} from the environment or a secret file. Never log a value."""
        out = {}
        for kind, found in (("password", self._password_above_store(device_id)),
                            ("privacy_password", self._privacy_above_store(device_id))):
            if found is not None:
                out[kind] = found
        return out

    def last_used(self, device: "DeviceConfig") -> Optional[str]:
        """The address (URL origin) the device's password was last sent to, when that is not where it points now; also
        after its places were removed (a removed device added back). None when Pengumon has no record of one."""
        place = binding.device_place(device)
        stored = binding.stored_device_place(self.store.data(), device.id)
        if binding.is_enter_again(stored):
            return binding.enter_again_origin(stored)
        for kind, found in (("device", self._password_above_store(device.id)),
                            ("privacy", self._privacy_above_store(device.id))):
            key = binding.source_key(found[1], kind) if found is not None else None
            if key is None:
                continue
            places = self.pins.places(key) or []
            if place not in places:
                last = self.pins.last(key)
                if last is not None:
                    return last
        return None

    def forget(self, device_id: str, place: Optional[str] = None) -> List[dict]:
        """Updates that take every place (or `place`) from the environment's and the secret files' passwords of a
        device (a removed device keeps none: added back, it needs the password typed in Set up)."""
        updates = []
        for key in self._keys(device_id):
            found = self.pins.record(key)
            if found is None:
                continue
            update = self.pins.drop(key, found["places"] if place is None else [place])
            if update is not None:
                updates.append(update)
        return updates

    def _stored_place_ok(self, device_id: str, place: str) -> bool:
        """Whether secrets.json's password of the device may go to `place`: it was saved for it. Before `start`, a
        saved password without a binding is pinned to the first place it is used for."""
        stored = binding.stored_device_place(self.store.data(), device_id)
        if stored is None and not self._started:
            stored = self._stored_pins.setdefault(device_id, place)
        return may_go(place, (stored,))

    def has_any(self, device_id: str) -> bool:
        """Whether any source has a password or privacy password for the device (wherever it may go)."""
        return bool(self._password_above_store(device_id) or self._privacy_above_store(device_id)
                    or binding.stored_device_secret(self.store.data(), device_id))

    def outranking(self, device: "DeviceConfig") -> Optional[str]:
        """The source that ranks above secrets.json and supplies the password (else the username, else the privacy
        password) of `device`: when there is one, credentials saved to the store are overridden by it at the next
        start."""
        found = (self._password_above_store(device.id) or self._from_env(username_env_var(device.id))
                 or self._privacy_above_store(device.id))
        return found[1] if found is not None else None

    def _from_env(self, name: str) -> Optional[Tuple[str, str]]:
        return (self._env[name], f"environment {name}") if self._env.get(name) else None

    def _password_above_store(self, device_id: str) -> Optional[Tuple[str, str]]:
        return self._from_env(password_env_var(device_id)) or self._secret_file(device_id, secret_file_name(device_id))

    def _privacy_above_store(self, device_id: str) -> Optional[Tuple[str, str]]:
        return (self._from_env(privacy_password_env_var(device_id))
                or self._secret_file(device_id, privacy_secret_file_name(device_id)))

    def _secret_file(self, device_id: str, name: str) -> Optional[Tuple[str, str]]:
        if self._dir is None:
            return None
        if name not in self._files:
            self._files[name] = _read_secret_file(self._dir / name, device_id)
        return self._files[name]

    def _stored(self, device_id: str, key: str) -> Tuple[Optional[str], Optional[str]]:
        devices = self.store.data().get("devices")
        entry = devices.get(device_id) if isinstance(devices, dict) else None
        value = _text(entry.get(key)) if isinstance(entry, dict) else None
        return (value, self.store.label(f"devices.{device_id}.{key}")) if value else (None, None)


def _read_secret_file(path: Path, device_id: str) -> Optional[Tuple[str, str]]:
    """(password, source) from a Podman/Docker secret file, or None. Only a regular file of at most
    SECRET_FILE_MAX_BYTES is read (a FIFO would block the start, a huge file is not a password); exactly one trailing
    "\n" or "\r\n" is removed (the one `echo` or an editor adds). Problems are logged with the path, never the
    content."""
    def skip(problem: str) -> None:
        _log.warning(f"Secret file {problem}; trying the next credential source", device=device_id, path=str(path))

    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    except OSError as e:
        _log.warning("Secret file could not be read; trying the next credential source", device=device_id,
                     path=str(path), error=type(e).__name__)
        return None
    if not stat.S_ISREG(info.st_mode):
        skip("is not a regular file")
        return None
    if info.st_size > SECRET_FILE_MAX_BYTES:
        skip(f"is larger than {SECRET_FILE_MAX_BYTES} bytes")
        return None
    try:
        # O_NONBLOCK: if the file was swapped for a FIFO since the stat, opening it must not hang the start.
        # O_BINARY (Windows): no newline translation, so the file is read as written.
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_BINARY", 0))
        with os.fdopen(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                skip("is not a regular file")
                return None
            raw = f.read(SECRET_FILE_MAX_BYTES + 1)
    except OSError as e:
        _log.warning("Secret file could not be read; trying the next credential source", device=device_id,
                     path=str(path), error=type(e).__name__)
        return None
    if len(raw) > SECRET_FILE_MAX_BYTES:
        skip(f"is larger than {SECRET_FILE_MAX_BYTES} bytes")
        return None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        skip("is not UTF-8 text")
        return None
    if text.endswith("\r\n"):
        text = text[:-2]
    elif text.endswith("\n"):
        text = text[:-1]
    if not text:
        skip("is empty")
        return None
    return text, str(path)


def _text(value) -> Optional[str]:
    return value if isinstance(value, str) and value else None


# What the page says when a save is refused for that reason (the log line names the path and the problem).
SECRETS_FILE_DAMAGED = ("The secrets file (secrets.json) is damaged, so it was not overwritten and nothing was saved. "
                        "Fix the file, or move it away to start over, then save again.")


class SecretsFileUnusable(OSError):
    """secrets.json exists but cannot be read or parsed, so a write would erase what it holds: nothing was written.
    An OSError, so every caller that handles a failed write refuses the save; the message never holds the content."""

    def __init__(self, path: Path, problem: str):
        super().__init__(f"{path} {problem}; it was not overwritten")
        self.path, self.problem = path, problem


def _read_store(path: Path) -> Tuple[Dict, Optional[str]]:
    """(secrets.json parsed, None), or ({}, problem) when the file exists but cannot be read or parsed ("is not valid
    JSON"); ({}, None) when it is missing. The one reader of the file: the store's first read and every write use it.
    Problems are logged with the path, never the content."""
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}, None
    except (OSError, UnicodeDecodeError) as e:
        _log.warning("Credentials file could not be read; credentials stored there are not used", path=str(path),
                     error=type(e).__name__)
        return {}, "could not be read"
    try:
        data = json.loads(raw)
    except ValueError as e:
        _log.warning("Credentials file is not valid JSON; credentials stored there are not used", path=str(path),
                     error=f"{type(e).__name__} at line {getattr(e, 'lineno', '?')}")
        return {}, "is not valid JSON"
    if not isinstance(data, dict):
        _log.warning("Credentials file is not a JSON object; credentials stored there are not used", path=str(path))
        return {}, "is not a JSON object"
    try:
        # Windows has no permission bits (st_mode is 0o666 or 0o444); the profile's ACL protects the file there
        mode = stat.S_IMODE(path.stat().st_mode) if sys.platform != "win32" else 0
    except OSError:
        mode = 0
    if mode & 0o077:
        _log.warning(f"Credentials file is readable by other users (mode {mode:04o}); pengumon writes it 0600",
                     path=str(path))
    return data, None


def _read_for_write(path: Path) -> Dict:
    """secrets.json as it is on disk now, to merge a change into ({} when missing). Raises SecretsFileUnusable when
    the file exists but cannot be read or parsed: a write would replace every credential in it."""
    data, problem = _read_store(path)
    if problem is not None:
        _log.error(f"Credentials file {problem}: nothing was saved, so the credentials in it are kept. Fix the file "
                   "(or move it away to start over), then save again", path=str(path))
        raise SecretsFileUnusable(path, problem)
    return data


# --- the Settings page's secret slots ----------------------------------------------------------------------------------
#
# A slot is a named place in secrets.json that the Settings page writes and never reads back (pengumon.settings.registry
# SECRET_SLOTS): "ntfy.url" and "ntfy.token" (PENGUMON_NOTIFY_URL / _TOKEN win while set), "webhook.<id>.url" (a
# webhook's address; it can hold a token) and "webhook_header.<name>" (a header secret, the existing webhooks.<name>;
# PENGUMON_WEBHOOK_SECRET_<NAME> and /run/secrets/pengumon_webhook_<name> win, as resolve_webhook_secret reads them).

SLOT_NAME = re.compile(r"[A-Za-z0-9_.-]{1,64}")  # a header secret's name (notify.settings._SECRET_NAME)
WEBHOOK_SLOT_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")  # a webhook id (notify.settings.WEBHOOK_ID)


def slot_path(slot: str) -> Optional[Tuple[str, ...]]:
    """Where a slot lives in secrets.json, or None for a name that is no slot."""
    if slot in ("ntfy.url", "ntfy.token"):
        return tuple(slot.split("."))
    if slot.startswith("webhook.") and slot.endswith(".url"):
        webhook = slot[len("webhook."):-len(".url")]
        return ("webhook_urls", webhook) if WEBHOOK_SLOT_ID.fullmatch(webhook) else None
    if slot.startswith("webhook_header."):
        name = slot[len("webhook_header."):]
        return ("webhooks", name) if SLOT_NAME.fullmatch(name) else None
    return None


def slot_env_var(slot: str) -> Optional[str]:
    """The variable that wins over a slot while it is set (and refuses a write to it), or None."""
    from pengumon.settings.env import SECRET_ENV
    if slot in SECRET_ENV:
        return SECRET_ENV[slot]
    if slot.startswith("webhook_header."):
        return webhook_secret_env_var(slot[len("webhook_header."):])
    return None


def resolve_slot(slot: str, store: "SecretStore", *, env: Optional[Mapping[str, str]] = None,
                 secrets_dir: Optional[Path] = SECRETS_DIR) -> Tuple[Optional[str], Optional[str]]:
    """(value, source) of a slot: source "env", "secret_file" or "secrets_file", or (None, None) when no source
    has it. Never log the value."""
    from pengumon.settings.env import env_value
    variable = slot_env_var(slot)
    if variable is not None:
        value = env_value(variable, env)
        if value is not None:
            return value, "env"
    if slot.startswith("webhook_header.") and secrets_dir is not None:
        name = slot[len("webhook_header."):]
        found = _read_secret_file(secrets_dir / f"pengumon_webhook_{name}", f"webhook:{name}")
        if found is not None:
            return found[0], "secret_file"
    path = slot_path(slot)
    value = store.get(path) if path is not None else None
    return (value, "secrets_file") if value is not None else (None, None)


def _remove_path(data: dict, path: Tuple[str, ...]) -> None:
    """Deletes data[path...]; a mapping left empty by it is removed too."""
    if not path:
        return
    parent = data.get(path[0]) if len(path) > 1 else data
    if len(path) == 1:
        data.pop(path[0], None)
        return
    if isinstance(parent, dict):
        _remove_path(parent, path[1:])
        if not parent:
            data.pop(path[0], None)


# --- writing the credentials file -----------------------------------------------------------------------------------

def _merge(into: dict, updates: dict) -> None:
    """Merges `updates` into `into`, recursing into mappings present in both (so one device's entry under
    "devices" leaves the others alone); any other value is replaced."""
    for key, value in updates.items():
        if isinstance(value, dict) and isinstance(into.get(key), dict):
            _merge(into[key], value)
        else:
            into[key] = value


def update_secrets(updates: dict, path: Optional[Path] = None) -> None:
    """Merges `updates` into the credentials file (write_secrets). Raises SecretsFileUnusable, writing nothing, when
    the file exists but cannot be read or parsed."""
    path = Path(path) if path else SECRETS_PATH
    data = _read_for_write(path)
    _merge(data, updates)
    write_secrets(data, path)


def write_secrets(data: dict, path: Optional[Path] = None) -> None:
    """Replaces the credentials file with `data`. Written to a new temp file in the same folder (a unique name, created
    with O_EXCL and O_NOFOLLOW, mode 0600: a file or link planted under that name is never written through), flushed to
    disk and moved into place, so a crash never leaves a half-written file and the passwords are never
    world-readable."""
    path = Path(path) if path else SECRETS_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = (os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
             | getattr(os, "O_BINARY", 0))
    for _ in range(100):
        tmp = path.with_name(f"{path.name}.{token_hex(8)}.tmp")
        try:
            fd = os.open(tmp, flags, 0o600)
            break
        except FileExistsError:
            continue
    else:
        raise FileExistsError(f"no free temp file name next to {path}")
    moved = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as sf:
            json.dump(data, sf, indent=2)
            sf.flush()
            os.fsync(sf.fileno())
        os.replace(tmp, path)
        moved = True
        _sync_folder(path.parent)
    finally:
        if not moved:
            try:
                tmp.unlink()
            except FileNotFoundError:
                pass


def _sync_folder(folder: Path) -> None:
    """Flushes the folder entry of a file just moved into it (POSIX; Windows has no folder handle to sync)."""
    if sys.platform == "win32":
        return
    try:
        fd = os.open(folder, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


read_secret_file = _read_secret_file  # (for the settings manager's start: the header secrets in the secrets folder)
