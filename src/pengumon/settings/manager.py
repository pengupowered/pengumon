"""The settings manager: the settings store at run time (state.settings).

At start (`load`): the one-time import of config.yaml when the store was never initialized, then the stored document
over the model defaults, the environment overrides on top, copied into the live config (`state.config`) in place.
After that config.yaml is only read for the bootstrap keys (pengumon.config.BOOTSTRAP_KEYS); one log line says how many
of its settings keys differ from the store.

A save (`apply`): validate the change as a whole candidate config (settings/validate.py), write the secret slots to secrets.json, commit the
document as the next revision (db/settings.py, with its version), then go live: copy the new effective config into
the live objects in one synchronous block (so no probe round sees half a change) and call the hub's appliers for
what running parts keep a copy of. An applier that fails leaves its parts "applies after a restart": the store is the
truth and the next start reads it.

The document, its versions, the export and every API answer hold no secret: the slots (ntfy URL and token, webhook
URLs, header secrets) live in secrets.json and only their state (set or not, where from, a URL's host) goes out.

A stored secret is only sent where it was entered (pengumon.secret_binding). A save that moves a device with a saved
password (its address, kind or certificate check) removes that password; one that points the ntfy topic at another
server removes the token; a webhook may use a header secret only if the secret was typed for that webhook at that
address. While a password is in force, a save that moves a device with credentials or adds or re-points an alert
destination also needs the current password (`apply`'s `confirm`): a browser left signed in cannot plant a channel
that outlives a password change. The first start of this build binds the secrets an older release stored.
"""

import asyncio
import copy
import hmac
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Mapping, Optional, Set, Tuple
from urllib.parse import urlsplit

from pengumon import yamlsafe
from pengumon.config import AppConfig, read_config_file
from pengumon.db.settings import SettingsConflict
from pengumon.observability import get_logger
from pengumon.observability.telemetry import settings_imports, settings_saves
from pengumon.probe_interval import INTERVAL_CHOICES
from pengumon import secret_binding as binding
from pengumon.notify.settings import SECRET_PREFIX
from pengumon.secrets import (
    SECRETS_DIR, SECRETS_FILE_DAMAGED, CredentialSources, SecretsFileUnusable, SecretStore, bind_unbound,
    read_secret_file, resolve_slot, slot_env_var, stored_device_fingerprint, unbound_device_places,
)
from pengumon.settings import env as settings_env
from pengumon.settings import lenient, registry
from pengumon.settings.candidate import candidate_data, copy_into, document_slots
from pengumon.settings.describe import describe, list_item_id
from pengumon.settings.document import SettingsDocument
from pengumon.settings.dotted import set_dotted
from pengumon.settings.hub import Change, SettingsHub
from pengumon.settings.importer import export_format_problem, get_path, jsonable, read_settings, secret_names
from pengumon.settings.repository_views import ManagerRepository
from pengumon.settings.transfer import draft_from_import, export_yaml
from pengumon.settings.validate import Validation, ValidationContext
from pengumon.settings.validate import validate as validate_change

_log = get_logger("pengumon.settings")

SOURCES = ("save", "restore", "yaml_import")
INTERVAL_KEY = "prober.interval_seconds"


class SettingsInvalid(Exception):
    """A change the validation refused. `errors`: [{"where", "message"}]; `status` 422, or 400 for a write to a
    part an environment variable pins."""

    def __init__(self, errors: List[Dict[str, str]], status: int = 422,
                 detail: str = "The settings were not saved: fix the marked values"):
        super().__init__(detail)
        self.errors, self.status, self.detail = errors, status, detail


class SecretsWriteFailed(Exception):
    """secrets.json could not be written; nothing was committed. `detail` says why, in words for the page."""

    def __init__(self, detail: str = "The secrets file could not be written; nothing was saved"):
        super().__init__(detail)
        self.detail = detail


@dataclass
class Applied:
    revision: int
    summary: str
    applied: List[str]
    restart_needed: List[str]
    live_failed: List[str]
    tags: Dict[str, str] = field(default_factory=dict)  # every URL slot's tag as this save committed it (review 6, N1)


# What the page says about a save the current password must confirm (api/access.py asks for it)
MOVES_NEED_PASSWORD = "needs the current password: it changes where a password or the alerts are sent"
# A secret typed on the page for an address that changed since the page showed it (review 5, R1)
STALE_ADDRESS = ("The address this secret goes to changed since the page showed it, so nothing was saved. Check the "
                 "webhook's or ntfy's address, then type the secret again.")
PUBLIC_URL_KEY = "notifications.public_url"  # every alert's link: a change needs the current password too
GRAFANA_URL_KEY = "display.grafana_url"  # the header's Dashboard, Logs and Traces links: the same


def _named_headers(document: SettingsDocument,
                   url_of: Callable[[str], Optional[str]]) -> Dict[str, List[Tuple[str, Optional[str]]]]:
    """{header secret name: [(webhook id, URL), ...]} of the webhooks of `document` that name it."""
    out: Dict[str, List[Tuple[str, Optional[str]]]] = {}
    for item in document.lists.get("webhooks") or []:
        hook_id = list_item_id(item)
        headers = item.get("headers")
        place = binding.webhook_place(hook_id, url_of(f"webhook.{hook_id}.url"))
        for text in (headers.values() if isinstance(headers, dict) else ()):
            if isinstance(text, str) and text.startswith(SECRET_PREFIX):
                out.setdefault(text[len(SECRET_PREFIX):], []).append(place)
    return out


def _pair_place(pair: Tuple[str, Optional[str]]) -> str:
    """A (webhook id, URL) pair as a place of an environment's or a secret file's header secret."""
    return binding.encode(list(pair))


def _host(url: Optional[str]) -> Optional[str]:
    try:
        return urlsplit(url).hostname if url else None
    except ValueError:
        return None


# --- the manager ---------------------------------------------------------------------------------------------------

class SettingsManager:
    def __init__(self, config: AppConfig, repository: ManagerRepository, secret_store: SecretStore,
                 hub: Optional[SettingsHub] = None,
                 *, config_path: Optional[Path] = None, file_raw: Optional[dict] = None,
                 environ: Optional[Mapping[str, str]] = None, secrets_dir: Optional[Path] = SECRETS_DIR,
                 token_set: Callable[[], bool] = lambda: False):
        """`config` is the live config (state.config): every apply copies into it. `config_path` / `file_raw`: the
        config.yaml read for the one-time import and the start-up comparison. `environ`: the variables that override
        settings (default os.environ). `token_set` tells whether an access token is configured (a warning)."""
        self.config = config
        self.repository = repository
        self.secrets = secret_store
        self.hub = hub or SettingsHub()
        self._config_path = config_path
        self._raw = file_raw
        self._environ = environ
        self._secrets_dir = secrets_dir
        self._token_set = token_set
        self.revision = 0
        self._document = SettingsDocument()
        self._live_failed: Set[str] = set()
        self._start_values: Dict[str, Any] = {}
        self._import_info: Dict[str, Any] = {"report": [], "imported_at": None}
        self._differing: List[str] = []
        self._lock = asyncio.Lock()
        # Where the environment's and the secret files' header secrets and ntfy token may go (pengumon.secret_binding):
        # the places on record; started by load()
        self.pins = binding.SourcePins(secret_store)
        self._tag_key = os.urandom(32)  # slot_tag: tags of the URL slots, new each start
        self.binding_first_start = True  # load() reads it from the database

    # --- reading ------------------------------------------------------------------------------------------------

    def file_raw(self) -> dict:
        if self._raw is None:
            try:
                self._raw = read_config_file(self._config_path) if self._config_path is not None else {}
            except ValueError as e:
                _log.warning(f"config.yaml could not be read for the settings: {e}")
                self._raw = {}
        return self._raw

    def document(self) -> SettingsDocument:
        return self._document

    def values(self) -> Dict[str, Any]:
        """{registry key: effective value} (env > stored > default)."""
        return {s.key: jsonable(get_path(self.config, s.key)) for s in registry.SETTINGS}

    def list_items(self, name: str) -> List[dict]:
        """The items of a list as the store has them (webhooks without a URL), or its default items."""
        items = self._document.lists.get(name)
        return copy.deepcopy(items) if items is not None else jsonable(registry.LISTS[name].default())

    def env_overrides(self) -> Dict[str, str]:
        return settings_env.setting_overrides(self._environ)

    def secret_value(self, slot: str) -> Optional[str]:
        """The value of a secret slot (env, a secret file, then secrets.json), for the parts that send with it.
        Never log or return it from the API."""
        return resolve_slot(slot, self.secrets, env=self._environ, secrets_dir=self._secrets_dir)[0]

    def _resolve(self, slot: str) -> Tuple[Optional[str], Optional[str]]:
        return resolve_slot(slot, self.secrets, env=self._environ, secrets_dir=self._secrets_dir)

    def _source_key(self, slot: str, source: Optional[str]) -> Optional[str]:
        """The record key of an environment's or a secret file's slot value (pengumon.secret_binding.SourcePins)."""
        if source == "env":
            return binding.env_key(slot_env_var(slot))
        if source == "secret_file" and slot.startswith("webhook_header."):
            return binding.file_key(f"pengumon_webhook_{slot[len('webhook_header.'):]}", "webhook")
        return None

    def _source_allows(self, slot: str, source: Optional[str], place: str) -> bool:
        key = self._source_key(slot, source)
        return key is not None and self.pins.allows(key, place)

    def ntfy_token_for(self, url: Optional[str]) -> Optional[str]:
        """The ntfy token, when it may go to `url`: the stored one only to the URL origin it was typed for, the
        environment's only to the origins on record for it (pengumon.secret_binding). Never log or return it."""
        value, source = self._resolve("ntfy.token")
        if value is None:
            return None
        origin = binding.url_origin(url)
        if source == "secrets_file":
            bound, to = binding.stored_ntfy_origin(self.secrets.data())
            allowed = bound and to == origin
        else:
            allowed = self._source_allows("ntfy.token", source, binding.encode(origin))
        if not allowed:
            _log.warning("The ntfy token is not sent: it was entered for another ntfy address"
                         + (" (enter it again in Settings > Alerts)" if source == "secrets_file" else
                            f" ({slot_env_var('ntfy.token')} goes only where it was used before: type the same token "
                            "in Settings > Alerts to send it to this one)"))
            return None
        return value

    def header_secret_for(self, name: str, webhook_id: Optional[str], url: Optional[str]) -> Optional[str]:
        """A header secret's value, when it may go to this webhook at `url`: the stored one only to the webhooks (and
        their whole URLs) it was typed for, the environment's or a secret file's only to those on record for it."""
        slot = f"webhook_header.{name}"
        value, source = self._resolve(slot)
        if value is None:
            return None
        pair = binding.webhook_place(webhook_id, url)
        if source == "secrets_file":
            allowed = pair in set(binding.stored_header_users(self.secrets.data(), name) or ())
        else:
            allowed = self._source_allows(slot, source, _pair_place(pair))
        if not allowed:
            _log.warning(f"Header secret {name!r} is not sent to webhook {webhook_id}: it was entered for another "
                         "webhook or address (enter it again in Settings > Alerts)")
            return None
        return value

    def secret_state(self, slot: str) -> Dict[str, Any]:
        value, source = resolve_slot(slot, self.secrets, env=self._environ, secrets_dir=self._secrets_dir)
        state: Dict[str, Any] = {"set": value is not None, "source": source}
        if slot.endswith(".url") and value is not None:
            state["host"] = _host(value)
        if slot.endswith(".url"):
            state["tag"] = self.slot_tag(slot, value)  # (sent back with a secret typed for this address)
        if value is not None and source in ("env", "secret_file"):
            # an environment's or a secret file's value held from where the settings point it: typed the same on the
            # page, it goes there (pengumon.secret_binding)
            state["held"] = self._held(slot, source)
            if state["held"]:  # where it was last sent: the page shows it next to Confirm (review 5, R2)
                key = self._source_key(slot, source)
                state["last_used"] = self.pins.last(key) if key is not None else None
        if value is not None and slot.startswith("webhook_header."):
            state["sent_to"] = self._sent_to(slot[len("webhook_header."):], source)
        return state

    def _sent_to(self, name: str, source: Optional[str]) -> List[str]:
        """The names of the webhooks a header secret goes to now (those that name it and may get it)."""
        names = {list_item_id(i): (i.get("name") or list_item_id(i)) for i in self._document.lists.get("webhooks") or []}
        users = _named_headers(self._document, self.secret_value).get(name, [])
        slot = f"webhook_header.{name}"
        if source == "secrets_file":
            allowed = set(binding.stored_header_users(self.secrets.data(), name) or ())
            ok = [u for u in users if u in allowed]
        else:
            ok = [u for u in users if self._source_allows(slot, source, _pair_place(u))]
        return sorted({names.get(u[0], u[0]) for u in ok})

    def _held(self, slot: str, source: str) -> bool:
        if slot == "ntfy.token":
            url = self.secret_value("ntfy.url")
            return url is not None and not self._source_allows(slot, source, binding.encode(binding.url_origin(url)))
        if slot.startswith("webhook_header."):
            users = _named_headers(self._document, self.secret_value).get(slot[len("webhook_header."):], [])
            return any(not self._source_allows(slot, source, _pair_place(u)) for u in users)
        return False

    def slots(self, document: Optional[SettingsDocument] = None) -> List[str]:
        """The slots the document uses: ntfy's, each webhook's URL and every header secret it names."""
        return document_slots(document or self._document)

    def secret_states(self) -> Dict[str, Dict[str, Any]]:
        return {slot: self.secret_state(slot) for slot in self.slots()}

    def value_states(self) -> Dict[str, Dict[str, Any]]:
        overrides = self.env_overrides()
        values = self.values()
        out = {}
        for setting in registry.SETTINGS:
            stored = self._document.values.get(setting.key)
            if setting.key in overrides:
                source = "env"
            else:
                source = "stored" if setting.key in self._document.values else "default"
            failed = setting.key in self._live_failed
            pending = failed or (not setting.live and values[setting.key] != self._start_values.get(setting.key))
            out[setting.key] = {"value": values[setting.key], "stored": stored, "source": source,
                                "pending_restart": pending, "live_failed": failed}
        return out

    def list_states(self) -> Dict[str, Dict[str, Any]]:
        return {name: {"set": self._document.lists.get(name) is not None, "items": self.list_items(name),
                       "errors": {}} for name in registry.LISTS}

    def import_report(self) -> List[Dict[str, str]]:
        return list(self._import_info.get("report") or [])

    def config_yaml_state(self) -> Dict[str, Any]:
        return {"ignored_since": self._import_info.get("imported_at"), "differing_keys": len(self._differing)}

    @property
    def differing_keys(self) -> List[str]:
        return list(self._differing)

    # --- the effective config -------------------------------------------------------------------------------------

    def _data(self, document: SettingsDocument, secret: Callable[[str], Optional[str]],
              problems: Optional[List[Dict[str, str]]] = None) -> dict:
        """The candidate config as a mapping (settings/candidate.py)."""
        return candidate_data(self.config, document, secret, problems)

    def _with_defaults(self, config: AppConfig, document: SettingsDocument) -> AppConfig:
        if document.lists.get("dns_probes") is None:
            config.dns_probes = registry.LISTS["dns_probes"].default()
        return config

    def effective(self, document: Optional[SettingsDocument] = None,
                  secret: Optional[Callable[[str], Optional[str]]] = None) -> Tuple[AppConfig, List[Tuple[str, str]]]:
        """(the effective config of `document`, what had to be left out of it): the document over the defaults and
        the environment overrides on top, read leniently, so a stored value this build refuses (or a bad variable)
        costs that value only."""
        document = document if document is not None else self._document
        data = self._data(document, secret or self.secret_value)
        for key, text in self.env_overrides().items():
            set_dotted(data, key, text)
        config, dropped = lenient.validate_leniently(AppConfig, data)
        return self._with_defaults(config, document), dropped

    def _go_live_copy(self, config: AppConfig) -> None:
        copy_into(self.config, config)

    # --- start -------------------------------------------------------------------------------------------------------

    async def _hop_ids(self) -> Set[str]:
        ids = {t.id for t in self.config.targets}
        try:
            _, hops = await self.repository.load_path()
            ids |= {t.id for t in hops} | set(await self.repository.removed_path_ids())
        except Exception as e:  # the path store is optional for this check
            _log.warning(f"Could not read the probe path's ids for the settings import: {type(e).__name__}")
        return ids

    async def _import_once(self) -> None:
        raw = self.file_raw()
        taken = self.secrets.data().get("webhooks")
        result = read_settings(raw, hop_ids=await self._hop_ids(), move_secrets=True,
                               taken_secrets=taken.keys() if isinstance(taken, dict) else ())
        if result.secret_updates:
            # secrets.json first: a crash before the commit re-runs the import, which writes the same entries
            self.secrets.change(result.secret_updates)
            _log.info(f"Moved {len(secret_names(result.secret_updates))} webhook secret(s) from config.yaml to "
                      f"{self.secrets.path}")
        if await self.repository.initialize_settings(result.document, result.summary(), result.report):
            line = result.summary().replace("Imported from config.yaml", "Imported settings from config.yaml")
            if result.report:
                line += (f"; {len(result.report)} left out (defaults kept): "
                         + ", ".join(r["key"] for r in result.report))
            _log.info(line)
            for note in result.notes:
                _log.info(f"Settings import: {note}")

    def _file_interval(self) -> Optional[Tuple[Any, int]]:
        """(the value config.yaml sets for prober.interval_seconds, the choice nearest to it), or None when the file
        sets none that is a number."""
        part = self.file_raw().get("prober")
        value = part.get(INTERVAL_KEY.split(".")[1]) if isinstance(part, dict) else None
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value < float("inf"):
            return None
        return value, min(INTERVAL_CHOICES, key=lambda c: (abs(c - value), c))

    async def _import_interval(self) -> None:
        """0.28: prober.interval_seconds was a config.yaml-only key (a bootstrap key) and is a setting now. The first
        start that finds the store without it stores the file's value once, snapped to the nearest of the choices
        (with a note when it moved); after that the file's value is ignored, and the log says so."""
        found = self._file_interval()
        if await self.repository.probe_interval_imported():
            if found is not None:
                _log.info(f"config.yaml sets {INTERVAL_KEY}: ignored, the probe interval is a setting now "
                          "(Settings > Probing)")
            return
        chosen = found[1] if found else None
        summary = f"Probe every {chosen} s, from config.yaml" if chosen else "Probe interval left at its default"
        revision = await self.repository.import_probe_interval(INTERVAL_KEY, chosen, summary)
        if revision is not None:
            note = ""
            if found and found[0] != chosen:
                note = (f" (config.yaml sets {found[0]:g} s; the choices are "
                        f"{', '.join(str(c) for c in INTERVAL_CHOICES)} s, so it moved to {chosen} s)")
            _log.info(f"Imported {INTERVAL_KEY} from config.yaml: {chosen} s{note}; it is a setting now, "
                      "and the file's value is ignored from here on")

    async def load(self) -> None:
        """The one-time import (first start of the store), then the stored document into the live config."""
        if not await self.repository.settings_initialized():
            await self._import_once()
        await self._import_interval()
        revision, stored = await self.repository.load_settings()
        unknown_keys = sorted(k for k in stored.values if k not in registry.BY_KEY)
        unknown_lists = sorted(n for n in stored.lists if n not in registry.LISTS)
        if unknown_keys or unknown_lists:
            _log.info(f"Stored settings this build does not know are kept and ignored: "
                      f"{', '.join(unknown_keys + unknown_lists)}")
        self.revision = revision
        self._document = SettingsDocument(
            values={k: v for k, v in stored.values.items() if k in registry.BY_KEY},
            lists={n: v for n, v in stored.lists.items() if n in registry.LISTS})
        config, dropped = self.effective()
        if dropped:
            _log.warning(f"Stored settings refused by this build (their defaults are used): "
                         f"{', '.join(lenient.removed_paths(dropped))}")
        self._go_live_copy(config)
        self._start_values = self.values()
        self._import_info = await self.repository.settings_import_info()
        self._compare_file()
        # The first start with secret bindings (the upgrade to 1.0, or a new install): the environment's and the secret
        # files' secrets without a record are bound to where they are used now. Marked in the database at once, so a
        # crash, or a lost or replaced secrets.json later, is no first start (pengumon.secret_binding.SourcePins).
        self.binding_first_start = not await self.repository.secret_bindings_started()
        if self.binding_first_start:
            await self.repository.mark_secret_bindings_started()
        self._bind_stored_secrets()

    def _bind_stored_secrets(self) -> None:
        """At start: every header secret and ntfy token from the environment or a secret file keeps the places on record
        for it, or, when its value is new or changed, is bound to where it is used now (SourcePins.start). The stored
        secrets that have no place yet (an upgrade from a release before bindings) are bound to the settings in force
        now, so nobody types them again (pengumon.secret_binding)."""
        named = _named_headers(self._document, self.secret_value)
        ntfy_url, url_source = self._resolve("ntfy.url")
        ntfy_origin = binding.url_origin(ntfy_url)
        places_now: Dict[str, List[str]] = {}
        for name, users in named.items():
            slot = f"webhook_header.{name}"
            key = self._source_key(slot, self._resolve(slot)[1])
            if key is not None:
                places_now.setdefault(key, []).extend(_pair_place(u) for u in users)
        token_key = self._source_key("ntfy.token", self._resolve("ntfy.token")[1])
        if token_key is not None and ntfy_url is not None:
            places_now.setdefault(token_key, []).append(binding.encode(ntfy_origin))
        present = self._present_sources()
        self.pins.start_all({key: (value, places_now.get(key, [])) for key, value in present.items()},
                            self.binding_first_start, _log)
        self.pins.started = True
        data = self.secrets.data()
        places: Dict[str, Any] = {}
        devices = unbound_device_places(self.secrets, self.config.devices)
        if devices:
            places["devices"] = devices
        stored = data.get("webhooks")
        headers = {name: binding.header_users(named.get(name, [])) for name in
                   (stored if isinstance(stored, dict) else {}) if binding.stored_header_users(data, name) is None}
        if headers:
            places["webhooks"] = headers
        if self.secrets.get(("ntfy", "token")) is not None:
            bound, origin = binding.stored_ntfy_origin(data)
            # (an address from PENGUMON_NOTIFY_URL is the owner's: the stored token follows it)
            if not bound or (url_source == "env" and origin != ntfy_origin):
                places["ntfy"] = binding.encode(ntfy_origin)
        if places:
            bind_unbound(self.secrets, places)

    def _present_sources(self) -> Dict[str, str]:
        """{record key: value} of every header secret and ntfy token in the environment and the secrets folder now,
        named by a webhook or not (one that is not goes nowhere until typed for a webhook)."""
        environ = os.environ if self._environ is None else self._environ
        found: Dict[str, str] = {}
        for name in list(environ):
            if name.startswith("PENGUMON_WEBHOOK_SECRET_") or name == slot_env_var("ntfy.token"):
                value = settings_env.env_value(name, environ)
                if value is not None:
                    found[binding.env_key(name)] = value
        if self._secrets_dir is not None:
            try:
                names = sorted(n for n in os.listdir(self._secrets_dir) if n.startswith("pengumon_webhook_"))
            except OSError:
                names = []
            for name in names:
                got = read_secret_file(self._secrets_dir / name, f"webhook:{name[len('pengumon_webhook_'):]}")
                if got is not None:
                    found[binding.file_key(name, "webhook")] = got[0]
        return found

    def _compare_file(self) -> None:
        """One line when config.yaml's settings keys differ from the store: key names only, never values."""
        raw = self.file_raw()
        file_doc = read_settings(raw).document
        differing = []
        for key, value in file_doc.values.items():
            stored = self._document.values.get(key, jsonable(registry.get(key).default()))
            if value != stored:
                differing.append(key)
        for name, items in file_doc.lists.items():
            if items is not None and items != self.list_items(name):
                differing.append(registry.LISTS[name].path)
        self._differing = differing = sorted(differing)
        if differing:
            since = self._import_info.get("imported_at")
            date = datetime.fromtimestamp(since, timezone.utc).strftime("%Y-%m-%d") if since else "the import"
            _log.info(f"config.yaml is ignored for settings (managed in the dashboard since {date}); "
                      f"{len(differing)} key{'s' if len(differing) != 1 else ''} differ: {', '.join(differing)}")

    # --- validating a change (settings/validate.py) --------------------------------------------------------------

    async def validate(self, values: Mapping[str, Any], lists: Mapping[str, Optional[List[dict]]],
                       secrets: Mapping[str, str] = None, targets: Optional[Mapping[str, List[str]]] = None,
                       *, compare: bool = False, shown: Optional[Mapping[str, str]] = None,
                       owner: bool = False) -> Validation:
        """Checks a change against the current state as a whole candidate config; nothing is applied. Adds what the
        save does to the stored secrets' places (`_check_places`). A value typed for a secret from the environment or
        a secret file is compared with it only when `compare` (a save): validation answers no guesses of it; nor does
        it compare a typed header secret with the stored one. `shown`: {URL slot: its `tag` as the page showed it}, for
        every webhook or ntfy address a typed header secret or token goes to (a save whose address changed since is
        refused with 409; None, from a caller that is no page, checks nothing). `owner`: the save came with the right current password (a locked confirmation is let through)."""
        checked = await validate_change(self.validation_context(compare, owner), values, lists, secrets)
        if checked.document is not None:
            self._check_places(checked, values, lists, secrets or {}, targets or {}, compare=compare,
                               shown=shown)
        return checked

    def slot_tag(self, slot: str, value: Optional[str] = None) -> str:
        """An opaque tag of a URL slot's value as it is now (`secret_state`'s `tag`): the page sends back the tag it
        showed, so a secret typed for that address is refused when the address changed meanwhile (the address itself
        is never sent to the page)."""
        value = self.secret_value(slot) if value is None else value
        return hmac.new(self._tag_key, f"{slot}\n{value or ''}".encode("utf-8"), "sha256").hexdigest()[:24]

    def _check_places(self, checked: Validation, values: Mapping[str, Any], lists: Mapping[str, Any],
                      secrets: Mapping[str, Any], targets: Mapping[str, List[str]] = None, *, compare: bool = True,
                      shown: Mapping[str, str] = None) -> None:
        """What the change does to where the stored secrets go (pengumon.secret_binding), into `checked`:

        - a device whose driver, URL origin, certificate check or SNMP security changes loses its saved password
          (removed after the commit, its binding marked "enter again"; a warning says so before the save); so does a
          removed device, whose environment and secret-file passwords also lose their places (added back, it gets
          them only when the owner types the password in Set up);
        - a header secret typed now goes to the webhooks whose box it was typed in (`targets`) and those this save
          adds or changes, at their whole URLs; typed the same as the value stored now, it keeps the webhooks it went
          to as well (never every webhook that names it: one planted next to the owner's would get the owner's token).
          One that is not typed now may be named only by the webhooks (and URLs) it was typed for: else it must be
          typed again (an error). One from the environment or a secret file goes to a new webhook or URL only when
          typed the same on the page, by the same rule. A removed webhook leaves no place behind;
        - a new ntfy URL origin removes the stored token unless the token is typed with it;
        - `moves`: the parts that need the current password while one is in force: a device with credentials that
          moves or comes back after being removed, a webhook or ntfy URL that is new or different (an alert
          destination added or re-pointed), a header secret that goes to a webhook it did not go to, a stored header
          secret or ntfy token replaced by another value, and a new link of the alerts or the header
          (notifications.public_url, display.grafana_url)."""
        document, config = checked.document, checked.config
        data = self.secrets.data()
        pending = {slot: value.strip() for slot, value in secrets.items() if isinstance(value, str)}

        def current(slot: str) -> Optional[str]:
            if slot in checked.confirmed:
                return self.secret_value(slot)
            return (pending[slot] or None) if slot in pending else self.secret_value(slot)

        def record(key: str, slot: str, places: List[str]) -> None:
            binding.merge_updates(checked.secret_updates,
                                  self.pins.update(key, self.secret_value(slot) or "", places))

        targets = targets or {}
        stale: List[str] = []  # (shown None: a caller that is no page, such as a test or a tool, is not asked)

        def address_shown(url_slot: str) -> None:
            """A secret typed (or confirmed) for the address in `url_slot` goes there only when the page showed that
            address: it was not changed since (by someone else) without being in this save (review 5, R1)."""
            if url_slot in pending or not compare or shown is None:
                return
            if not hmac.compare_digest(str(shown.get(url_slot, "")), self.slot_tag(url_slot)):
                stale.append(url_slot)
        stored_hooks = {list_item_id(i): i for i in self._document.lists.get("webhooks") or []}
        edited = {slot[len("webhook."):-len(".url")] for slot in pending
                  if slot.startswith("webhook.") and slot.endswith(".url")}
        if "webhooks" in lists:  # (a webhook this save adds or changes: its submitter chose its headers)
            edited |= {list_item_id(i) for i in document.lists.get("webhooks") or []
                       if stored_hooks.get(list_item_id(i)) != i}

        if config is not None and "devices" in lists:
            sources = CredentialSources(env=self._environ, secrets_dir=self._secrets_dir, store=self.secrets)
            sources.pins = self._device_pins(sources)
            live = {d.id: d for d in self.config.devices}
            for index, cfg in enumerate(config.devices):
                place = binding.device_place(cfg)
                where = f"lists.devices[{index}].url"
                old = live.get(cfg.id)
                if (old is None or binding.device_place(old) != place) and sources.has_any(cfg.id):
                    checked.moves.append({"where": where, "message": f"Device {cfg.id} {MOVES_NEED_PASSWORD}"})
                    held = sources.held_sources(cfg)
                    if held:
                        checked.warnings.append({"where": where, "message": (
                            f"The password of {cfg.id} comes from {held[0]}, which goes only where it was used before: "
                            "after saving, it is not sent to this address, kind or certificate check until you enter "
                            "the same password with Set up.")})
                if binding.stored_device_secret(data, cfg.id) and binding.stored_device_place(data, cfg.id) != place:
                    self._drop_device_password(checked, cfg.id)
                    checked.warnings.append({"where": where, "message": (
                        f"Saving removes the saved password of {cfg.id}: its address, kind or certificate check "
                        "changed, and a password is only sent where it was entered. Enter it again with Set up.")})
            kept = {cfg.id for cfg in config.devices}
            for device_id in sorted(set(live) - kept):  # removed: its passwords keep no place
                if binding.stored_device_secret(data, device_id):
                    self._drop_device_password(checked, device_id)
                for update in sources.forget(device_id):
                    for path, text in binding.leaves(update):
                        set_dotted(checked.secret_updates, path, text)
        for slot, value in pending.items():
            if (slot == "ntfy.url" or (slot.startswith("webhook.") and slot.endswith(".url"))) and value \
                    and value != self.secret_value(slot):
                checked.moves.append({"where": f"secrets.{slot}",
                                      "message": f"A new alert address {MOVES_NEED_PASSWORD}"})
        for key, what in ((PUBLIC_URL_KEY, "A new link in every alert"), (GRAFANA_URL_KEY, "A new link in the header")):
            if key in values and values[key] != self.values().get(key):
                checked.moves.append({"where": f"values.{key}", "message": f"{what} {MOVES_NEED_PASSWORD}"})
        if "webhooks" in lists or any(slot.startswith("webhook") for slot in pending):
            named = _named_headers(document, current)
            for name, users in named.items():
                slot = f"webhook_header.{name}"
                value, source = self._resolve(slot)
                key = self._source_key(slot, source)
                chosen = [u for u in users if u[0] in set(targets.get(slot, [])) | edited]
                if slot in checked.confirmed or (slot in pending and pending[slot]):
                    for u in chosen:
                        address_shown(f"webhook.{u[0]}.url")
                if slot in checked.confirmed and key is not None:  # typed the same as the environment's
                    on_record = set(self.pins.places(key) or [])
                    gained = [_pair_place(u) for u in chosen if _pair_place(u) not in on_record]
                    if gained:
                        checked.moves.append({"where": f"secrets.{slot}",
                                              "message": f"A header secret for another webhook {MOVES_NEED_PASSWORD}"})
                    record(key, slot, [_pair_place(u) for u in users if _pair_place(u) in on_record] + gained)
                    self._warn_left_out(checked, slot, name, users, chosen, on_record={
                        tuple(binding.decode(p)) for p in on_record if isinstance(binding.decode(p), list)})
                    continue
                if slot in pending:
                    if pending[slot]:  # typed now: for the webhooks it was typed for, where they point
                        existing = set(binding.stored_header_users(data, name) or ()) & set(users)
                        # (compared at a save only: validation answers no guesses of the stored value, review 5 R3)
                        same = compare and value is not None and source == "secrets_file" and hmac.compare_digest(
                            value.encode("utf-8"), pending[slot].encode("utf-8"))
                        pairs = (existing | set(chosen)) if same else set(chosen)
                        if value is not None and source == "secrets_file" and not same:
                            checked.moves.append({"where": f"secrets.{slot}",
                                                  "message": f"Another value for a header secret {MOVES_NEED_PASSWORD}"})
                        elif pairs - existing:
                            checked.moves.append({"where": f"secrets.{slot}",
                                                  "message": f"A header secret for another webhook {MOVES_NEED_PASSWORD}"})
                        set_dotted(checked.secret_updates, binding.header_path(name), binding.header_users(pairs))
                        # (worded without knowing whether the value is the same: validation does not compare it)
                        self._warn_left_out(checked, slot, name, users, list(chosen), on_record=set(),
                                            kept_if_same=existing - set(chosen))
                    continue  # (cleared while a webhook names it: refused by the validation)
                if value is None:
                    continue  # ("not set": refused by the validation)
                if source == "secrets_file":
                    allowed = set(binding.stored_header_users(data, name) or ())
                    if not all(user in allowed for user in users):
                        checked.errors.append({"where": f"secrets.{slot}", "message": (
                            "Enter this header secret again: it was entered for another webhook or address, and is "
                            "only sent there.")})
                elif not all(self._source_allows(slot, source, _pair_place(u)) for u in users):
                    checked.warnings.append({"where": f"secrets.{slot}", "message": (
                        f"The header secret {name} comes from "
                        f"{slot_env_var(slot) if source == 'env' else 'a secret file'}, which goes only to the "
                        "webhooks and addresses it was used at before. To send it to this one too, type the same "
                        "value in the header's box.")})
            self._prune_header_places(checked, document, named)
            removed = {path[1] for path in checked.secret_removals if len(path) == 2 and path[0] == "webhooks"}
            checked.secret_removals += [binding.header_path(name) for name in sorted(removed)]
        if "ntfy.token" in checked.confirmed or pending.get("ntfy.token"):
            address_shown("ntfy.url")
        if "ntfy.token" in checked.confirmed:
            key = self._source_key("ntfy.token", self._resolve("ntfy.token")[1])
            if key is not None:
                place = binding.encode(binding.url_origin(current("ntfy.url")))
                if place not in (self.pins.places(key) or []):
                    checked.moves.append({"where": "secrets.ntfy.token",
                                          "message": f"The ntfy token for another server {MOVES_NEED_PASSWORD}"})
                record(key, "ntfy.token", [place])
        elif "ntfy.token" in pending:
            stored, stored_source = self._resolve("ntfy.token")
            if pending["ntfy.token"] and stored is not None and stored_source == "secrets_file" \
                    and not hmac.compare_digest(stored.encode("utf-8"), pending["ntfy.token"].encode("utf-8")):
                checked.moves.append({"where": "secrets.ntfy.token",
                                      "message": f"Another ntfy token {MOVES_NEED_PASSWORD}"})
            if pending["ntfy.token"]:
                origin = binding.url_origin(current("ntfy.url"))
                set_dotted(checked.secret_updates, binding.NTFY_PATH, binding.encode(origin))
            else:
                checked.secret_removals.append(binding.NTFY_PATH)
        elif "ntfy.url" in pending:
            value, source = self._resolve("ntfy.token")
            origin = binding.url_origin(current("ntfy.url"))
            if value is not None and source == "secrets_file":
                bound, to = binding.stored_ntfy_origin(data)
                if not bound or to != origin:
                    checked.secret_removals += [("ntfy", "token"), binding.NTFY_PATH]
                    checked.slots.add("ntfy.token")
                    checked.warnings.append({"where": "secrets.ntfy.token", "message": (
                        "Saving removes the ntfy token: it was entered for another ntfy address, and is only sent "
                        "there. Enter it again with the new address.")})
            elif value is not None and origin is not None and not self._source_allows(
                    "ntfy.token", source, binding.encode(origin)):
                checked.warnings.append({"where": "secrets.ntfy.token", "message": (
                    f"The ntfy token comes from {slot_env_var('ntfy.token')}, which goes only to the ntfy servers it was "
                    "used at before. To send it to the new address, type the same token in its box.")})
        if stale:
            checked.errors += [{"where": f"secrets.{slot}", "message": STALE_ADDRESS} for slot in sorted(set(stale))]
            checked.status, checked.detail = 409, STALE_ADDRESS
        checked.summary = describe(self._document, document, checked.slots)

    def _warn_left_out(self, checked: Validation, slot: str, name: str, users, chosen, on_record,
                       kept_if_same=frozenset()) -> None:
        """A warning naming the webhooks that name a header secret but will not get it after this save (those in
        `kept_if_same` keep it only if the value typed is the one stored now: said so, never checked here)."""
        names = {list_item_id(i): (i.get("name") or list_item_id(i)) for i in checked.document.lists.get("webhooks") or []}
        maybe = sorted({names.get(u[0], u[0]) for u in users if u in set(kept_if_same)})
        left = sorted({names.get(u[0], u[0]) for u in users if u not in set(chosen) and tuple(u) not in on_record
                       and u not in set(kept_if_same)})
        if left:
            checked.warnings.append({"where": f"secrets.{slot}", "message": (
                f"The header secret {name} goes only to the webhooks it was typed for: {', '.join(left)} "
                f"{'names' if len(left) == 1 else 'name'} it too but will not get it. Type it in that webhook's box "
                "to send it there.")})
        if maybe:
            checked.warnings.append({"where": f"secrets.{slot}", "message": (
                f"The header secret {name} also goes to {', '.join(maybe)} now: {'it keeps' if len(maybe) == 1 else 'they keep'} "
                "it only if you typed the same value. Type it in that webhook's box to be sure.")})

    def _device_pins(self, sources: CredentialSources) -> binding.SourcePins:
        """The devices' environment and secret-file places as the running devices use them (the store's records)."""
        sources.pins.started = self.pins.started
        return sources.pins

    def _drop_device_password(self, checked: Validation, device_id: str) -> None:
        """Removes a device's saved password and privacy password after the commit; its binding says "enter again"
        (written before it, with the fingerprint of what was removed)."""
        fp, salt = stored_device_fingerprint(self.secrets, device_id)
        binding.merge_updates(checked.secret_updates, salt)
        last = binding.stored_device_place(self.secrets.data(), device_id)
        mark = binding.enter_again(fp, binding.place_origin(last) or binding.enter_again_origin(last))
        set_dotted(checked.secret_updates, binding.device_path(device_id), mark)
        checked.secret_removals += [("devices", device_id, "password"), ("devices", device_id, "privacy_password")]

    def _prune_header_places(self, checked: Validation, document: SettingsDocument,
                             named: Mapping[str, List[Tuple[str, Optional[str]]]]) -> None:
        """A webhook that is gone (or no longer names a header secret) leaves no place behind in its binding, nor in
        the record of an environment's or a secret file's header secret."""
        data = self.secrets.data()
        node = data.get(binding.BOUND, {}).get("webhooks") if isinstance(data.get(binding.BOUND), dict) else None
        typed = {path[2] for path in binding.leaf_paths(checked.secret_updates)
                 if len(path) == 3 and path[:2] == (binding.BOUND, "webhooks")}
        for name in (node if isinstance(node, dict) else {}):
            if name in typed:
                continue
            pairs = binding.stored_header_users(data, name)
            if pairs is None:
                continue
            kept = [p for p in pairs if p in set(named.get(name, []))]
            if kept != pairs:
                set_dotted(checked.secret_updates, binding.header_path(name), binding.header_users(kept))
        sources = data.get(binding.BOUND, {}).get(binding.SOURCES) if isinstance(data.get(binding.BOUND), dict) else None
        for key in (sources if isinstance(sources, dict) else {}):
            if key in {p[2] for p in binding.leaf_paths(checked.secret_updates) if len(p) == 3
                       and p[:2] == (binding.BOUND, binding.SOURCES)}:
                continue
            if not key.startswith(("env:PENGUMON_WEBHOOK_SECRET_", binding.file_key("pengumon_webhook_", "webhook"))):
                continue
            found = self.pins.record(key)
            if found is None:
                continue
            wanted = {_pair_place(u) for users in named.values() for u in users}
            gone = [p for p in found["places"] if p not in wanted]
            update = self.pins.drop(key, gone) if gone else None
            if update is not None:
                for path, text in binding.leaves(update):
                    set_dotted(checked.secret_updates, path, text)

    def validation_context(self, compare: bool = False, owner: bool = False) -> ValidationContext:
        """What validation may read of this manager (settings/validate.py)."""
        return ValidationContext(
            config=self.config, document=self.document, env_overrides=self.env_overrides, environ=self._environ,
            token_set=self._token_set, hop_ids=self._hop_ids, candidate=self._data, secret_value=self.secret_value,
            slots=self.slots, secret_source=lambda slot: self._resolve(slot)[1], compare_confirmations=compare,
            source_key=lambda slot: self._source_key(slot, self._resolve(slot)[1]), owner_confirmed=owner)

    # --- saving ------------------------------------------------------------------------------------------------------

    async def apply(self, base_revision: int, values: Mapping[str, Any], lists: Mapping[str, Optional[List[dict]]],
                    secrets: Optional[Mapping[str, str]] = None, source: str = "save",
                    confirm: Optional[Callable[[], Awaitable[Optional[str]]]] = None,
                    targets: Optional[Mapping[str, List[str]]] = None, shown: Optional[Mapping[str, str]] = None,
                    owner: Optional[Callable[[], Awaitable[bool]]] = None) -> Applied:
        """Validates, writes the secrets, commits and goes live. Raises SettingsInvalid, SettingsConflict or
        SecretsWriteFailed (nothing committed for any of them). Each save is counted by its source and outcome.
        `confirm`: asked when the save moves a device with credentials or adds or re-points an alert destination
        (Validation.moves); it answers None (go on) or why not, which refuses the save (SettingsInvalid, 403, at
        "current_password"). The API passes the current-password check while a password is in force. `owner`: asked
        only when the wrong-guess lock holds a confirmation back (and nothing else is wrong): True (the right current
        password, with a password set) lets it through."""
        outcome = "saved"
        try:
            return await self._apply(base_revision, values, lists, secrets, source, confirm, targets, shown, owner)
        except SettingsInvalid:
            outcome = "invalid"
            raise
        except SettingsConflict:
            outcome = "conflict"
            raise
        except SecretsWriteFailed:
            outcome = "secrets_failed"
            raise
        finally:
            settings_saves.add(1, {"source": source if source in SOURCES else "unknown", "outcome": outcome})

    async def _apply(self, base_revision: int, values: Mapping[str, Any], lists: Mapping[str, Optional[List[dict]]],
                     secrets: Optional[Mapping[str, str]], source: str,
                     confirm: Optional[Callable[[], Awaitable[Optional[str]]]] = None,
                     targets: Optional[Mapping[str, List[str]]] = None, shown: Optional[Mapping[str, str]] = None,
                     owner: Optional[Callable[[], Awaitable[bool]]] = None) -> Applied:
        if source not in SOURCES:
            raise SettingsInvalid([{"where": "source", "message": f"must be one of {', '.join(SOURCES)}"}], 400)
        async with self._lock:
            checked = await self.validate(values, lists, secrets, targets, compare=True, shown=shown)
            # held back only by the lock (nothing was compared, so nothing counted): the owner's current password,
            # asked only now, lets it through; a save that does not need it never checks it (review 6, N3)
            if (checked.locked and len(checked.errors) == len(checked.locked) and owner is not None
                    and await owner()):
                checked = await self.validate(values, lists, secrets, targets, compare=True, shown=shown,
                                              owner=True)
            if not checked.ok:
                raise SettingsInvalid(checked.errors, checked.status,
                                      checked.detail or "The settings were not saved: fix the marked values")
            if checked.moves and confirm is not None:
                why = await confirm()
                if why is not None:
                    raise SettingsInvalid([{"where": "current_password", "message": why}], 403, why)
            touched_values = [k for k in values]
            touched_lists = [n for n in lists]
            current, conflicts = await self.repository.settings_conflicts(base_revision, touched_values,
                                                                          touched_lists)
            if conflicts:
                raise SettingsConflict(current, conflicts)
            written: Optional[Dict[Tuple[str, ...], Optional[str]]] = None  # path -> the value it had (None: none)
            if checked.secret_updates:  # written before the commit (a crash between the two loses no secret) ...
                paths = _leaf_paths(checked.secret_updates)
                written = {path: self.secrets.get(path) for path in paths}
                try:
                    self.secrets.change(checked.secret_updates, [])
                except SecretsFileUnusable:  # logged by the store, with what to do
                    raise SecretsWriteFailed(SECRETS_FILE_DAMAGED) from None
                except OSError as e:
                    _log.error(f"secrets.json could not be written: {type(e).__name__}; the settings were not saved")
                    raise SecretsWriteFailed() from None
            document = checked.document
            change_values = {k: document.values.get(k) for k in touched_values}
            change_lists = {n: document.lists.get(n) for n in touched_lists}
            try:
                revision, old, new, summary = await self.repository.save_settings(
                    base_revision, change_values, change_lists, source,
                    lambda before, after: describe(before, after, checked.slots))
            except BaseException:  # ... and a failed commit puts back what it replaced (a failed save changes nothing)
                if written:
                    self._restore_secrets(written)
                raise
            if checked.secret_removals:
                try:
                    self.secrets.change({}, checked.secret_removals)
                except (SecretsFileUnusable, OSError) as e:  # committed: the secrets of a removed webhook stay unused
                    _log.error(f"Secrets of removed items could not be deleted from secrets.json: {type(e).__name__}")
            applied = await self._go_live(revision, summary, checked.slots)
            # (still under the lock: the addresses this save left, which the page keeps for its next Save)
            applied.tags = {slot: self.slot_tag(slot) for slot in self.slots() if slot.endswith(".url")}
            return applied

    def _restore_secrets(self, before: Mapping[Tuple[str, ...], Optional[str]]) -> None:
        """Puts the secrets of `before` (path -> value it had, None for none) back, after a commit that failed."""
        updates: dict = {}
        for path, value in before.items():
            if value is not None:
                node = updates
                for part in path[:-1]:
                    node = node.setdefault(part, {})
                node[path[-1]] = value
        try:
            self.secrets.change(updates, [path for path, value in before.items() if value is None])
        except (SecretsFileUnusable, OSError) as e:
            _log.error(f"Secrets could not be put back after a failed save: {type(e).__name__}")

    async def _go_live(self, revision: int, summary: str, slots: Set[str]) -> Applied:
        old_document = self._document
        old_values = self.values()
        old_lists = {name: jsonable(list(get_path(self.config, spec.path))) for name, spec in registry.LISTS.items()}
        _, stored = await self.repository.load_settings()
        self._document = SettingsDocument(
            values={k: v for k, v in stored.values.items() if k in registry.BY_KEY},
            lists={n: v for n, v in stored.lists.items() if n in registry.LISTS})
        self.revision = revision
        config, dropped = self.effective()
        if dropped:
            _log.warning(f"Settings left at their defaults: {', '.join(lenient.removed_paths(dropped))}")
        self._go_live_copy(config)  # one synchronous block: no probe round sees half of it
        new_values = self.values()
        changed_keys = [k for k in new_values if new_values[k] != old_values.get(k)]
        changed_lists = [name for name, spec in registry.LISTS.items()
                         if jsonable(list(get_path(self.config, spec.path))) != old_lists[name]
                         or old_document.lists.get(name) != self._document.lists.get(name)]
        change = Change.of(keys=changed_keys, lists=changed_lists, slots=slots, old=old_document,
                           new=self._document)
        failed: List[str] = []
        if not change.empty:
            ran = self.hub.subscribers(change)
            broke = await self.hub.publish(change)
            for name in broke:
                failed += self.hub.touched_by(name, change)
            for name in ran:  # what applied this time is no longer waiting for a restart
                if name not in broke:
                    self._live_failed -= set(self.hub.touched_by(name, change))
        self._live_failed |= set(failed)
        restart = sorted(k for k in changed_keys if not registry.get(k).live)
        _log.info(f"Settings saved as revision {revision}: {summary}", revision=revision)
        return Applied(revision=revision, summary=summary, applied=sorted(changed_keys) + sorted(changed_lists),
                       restart_needed=restart, live_failed=sorted(set(failed)))

    # --- versions, export, import --------------------------------------------------------------------------------

    async def versions(self) -> List[Dict[str, Any]]:
        return await self.repository.settings_versions()

    async def version_draft(self, revision: int) -> Optional[Dict[str, Any]]:
        """A kept version as a draft against the current document: every value it sets, null for a value stored now
        and not then, and each list (null: back to its default). Saving it restores that version."""
        document = await self.repository.settings_version(revision)
        if document is None:
            return None
        values: Dict[str, Any] = {k: None for k in self._document.values}
        values.update({k: v for k, v in document.values.items() if k in registry.BY_KEY})
        for key in self.env_overrides():
            values.pop(key, None)  # pinned: a restore leaves it alone
        lists = {name: document.lists.get(name) for name in registry.LISTS}
        return {"revision": revision, "values": values, "lists": lists}

    def export_yaml(self) -> str:
        """The stored values (those marked for export) and the set lists, in config.yaml syntax (settings/transfer.py)."""
        return export_yaml(self._document)

    async def import_yaml(self, text: str) -> Dict[str, Any]:
        """An export (or a whole config.yaml) read into a draft {values, lists, notes}. Nothing is applied and no
        secret comes in. Raises ValueError with a plain message."""
        try:
            raw = yamlsafe.load_plain(text, "settings file")
            if not isinstance(raw, dict):
                raise ValueError("A settings file is a YAML mapping (as Export writes it)")
            problem = export_format_problem(raw)
            if problem:
                raise ValueError(problem)
        except ValueError:
            settings_imports.add(1, {"outcome": "invalid"})
            raise
        settings_imports.add(1, {"outcome": "ok"})
        result = await asyncio.to_thread(read_settings, raw, hop_ids=await self._hop_ids())
        return draft_from_import(result, self.env_overrides())


def _leaf_paths(tree: Mapping[str, Any], prefix: Tuple[str, ...] = ()) -> List[Tuple[str, ...]]:
    """The paths of the values (leaves) of a nested dict."""
    paths: List[Tuple[str, ...]] = []
    for key, value in tree.items():
        if isinstance(value, Mapping):
            paths += _leaf_paths(value, prefix + (key,))
        else:
            paths.append(prefix + (key,))
    return paths
