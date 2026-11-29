"""The request and response bodies of the Settings API (api/settings.py, api/settings_preview.py): the one place
their shapes are written down. docs/api.md describes them; the frontend and the store code against these.

Conventions:
- A key is a registry key ("classifier.down_loss_pct"); a list name is one of devices, services, webhooks,
  dns_probes, themes; a slot is a secret slot ("ntfy.url", "webhook.<id>.url", "webhook_header.<name>").
- Values are stored units (rounds, fractions, seconds); the page converts with the schema's scale and rounds.
- A secret's value is only ever sent *to* the server (PUT `secrets`), never back.
"""

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

Source = Literal["default", "stored", "env"]
SecretSource = Literal["env", "secrets_file", "secret_file"]
# "upgrade": a version a schema migration stored (v18 resets an old default); never sent by a client
VersionSource = Literal["import", "save", "restore", "yaml_import", "upgrade"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---- errors (every non-2xx answer of a settings endpoint) ----

class FieldError(_Model):
    """`where`: "values.<key>", "lists.<name>[<index>].<field>" or "secrets.<slot>". `message` never repeats the
    submitted value."""
    where: str
    message: str


class SettingsError(_Model):
    detail: str
    errors: List[FieldError] = Field(default_factory=list)


class ConflictError(_Model):
    """409 from PUT: parts this request touched changed since `base_revision`."""
    detail: str
    revision: int
    conflicts: List[str]  # keys and list names


# ---- GET /api/settings/schema ----

class SectionSpec(_Model):
    id: str
    title: str
    order: int


FieldType = Literal["number", "integer", "boolean", "text", "choice", "time", "timezone", "layout", "theme", "hours", "list",
                    "object", "map"]


class Constraints(_Model):
    type: FieldType
    nullable: bool
    min: Optional[float] = None
    max: Optional[float] = None
    exclusive_min: bool = False
    exclusive_max: bool = False
    max_length: Optional[int] = None
    step: Optional[float] = None  # 1 for integers; None: any
    choices: Optional[List[Any]] = None


class SettingSpec(Constraints):
    key: str
    section: str
    group: Optional[str]
    label: str
    effect: str
    unit: Optional[str]
    scale: float
    rounds: bool  # counted in probes: the page shows the time they mean at the current probe interval beside it
    live: bool
    env: Optional[str]
    advanced: bool
    export: bool
    order: int
    related: Optional[str]
    also_in: List[str]
    choice_labels: Optional[Dict[str, str]] = None  # stored choice -> the words shown for it
    empty: Optional[str] = None  # what an empty value means, in words
    feature: Optional[str] = None  # shown only while this feature (GET /api/features) is available
    default: Any


class ItemFieldSpec(Constraints):
    name: str
    required: bool
    default: Any
    fields: Optional[List["ItemFieldSpec"]] = None  # a nested model's fields (a device's tls)
    # shown on the page only while each named sibling has the given value (an snmp device's SNMPv3 options: version "3")
    shown_when: Optional[Dict[str, Any]] = None


class DriverPicker(_Model):
    """What Settings > Add a device says about a kind of device: the status words of docs/devices.md, shortened."""
    order: int = 99  # in its list (the named kinds, or the generic page)
    icon: str = "router"
    models: str = ""
    gives: str = ""
    gets: str = ""  # a generic kind: what it gives and does not give
    tested: str = ""
    tested_level: Literal["", "good"] = ""  # "good": tried on real hardware
    generic: bool = False  # a standard many devices follow: offered on the "My router isn't listed" page


class DriverSpec(_Model):
    label: str
    offers: List[str] = []  # the capabilities the driver can offer (Display > "Preview without a device" reads it)
    default_poll_seconds: float
    min_poll_seconds: float
    default_username: str
    username_hint: Optional[str] = None  # what the user name is for this driver (snmp: the SNMPv3 user)
    needs_sign_in: bool = True
    url_schemes: List[str]
    options: List[ItemFieldSpec]  # mesh_node_labels is type "map" (MAC -> label)
    # the options that change how the device's password travels (snmp: version, security level, protocols): part of
    # the place a saved password is bound to (pengumon.secret_binding)
    place_options: List[str] = []
    picker: Optional[DriverPicker] = None  # how the "Add a device" picker describes it; null for a driver with no text


class ListSchema(_Model):
    label: str
    section: str
    path: str  # where it lives in config.yaml / an export ("service_checks.services")
    item_fields: List[ItemFieldSpec]
    default_items: List[Dict[str, Any]]
    drivers: Optional[Dict[str, DriverSpec]] = None  # devices only


class SecretSpec(_Model):
    slot: str  # "ntfy.url"; a pattern: "webhook.{id}.url", "webhook_header.{name}"
    label: str
    kind: Literal["url", "token"]
    section: str
    env: Optional[str]
    pattern: bool


class SettingsSchema(_Model):
    sections: List[SectionSpec]
    settings: List[SettingSpec]
    lists: Dict[str, ListSchema]
    secrets: List[SecretSpec]


# ---- GET /api/settings ----

class ValueState(_Model):
    value: Any  # the effective value (env > stored > default)
    stored: Any = None  # the stored value; None when the key is not stored
    source: Source
    pending_restart: bool = False
    live_failed: bool = False


class ListState(_Model):
    set: bool  # False: the list's default (`items` are then the defaults)
    items: List[Dict[str, Any]]  # webhooks without url; header values are "secret:<name>"
    errors: Dict[str, str] = Field(default_factory=dict)  # item id -> problem (a device that could not be built)


class SecretState(_Model):
    set: bool
    source: Optional[SecretSource] = None
    host: Optional[str] = None  # URL slots only
    # a value from the environment or a secret file that is not sent where the settings point it (a new webhook, URL
    # or ntfy server): typed the same on the page, it goes there (pengumon.secret_binding)
    held: bool = False
    tag: Optional[str] = None  # URL slots: an opaque tag of the address now; a secret typed for it sends it back
    # a held value from the environment or a secret file: the address (origin) it was last sent to, or None
    last_used: Optional[str] = None
    # a header secret: the names of the webhooks it is sent to now (to the editor only, with the header secrets)
    sent_to: List[str] = Field(default_factory=list)


class ConfigYamlState(_Model):
    ignored_since: Optional[float] = None
    differing_keys: int = 0


class About(_Model):
    """Sent only when can_edit."""
    listen: str
    data_dir: str
    config_path: str
    db_path: Optional[str]
    token_set: bool
    view_without_token: bool
    otlp_host: Optional[str]
    config_yaml: Optional[ConfigYamlState] = None
    import_report: List[Dict[str, Any]] = Field(default_factory=list)  # [{key, reason}], never a value
    version: str


class ProbingCost(_Model):
    """What the probe interval costs, per round of the path (the page divides by the interval it is showing)."""
    hops: int  # enabled hops of the path: every one is probed each round
    hop_bytes_per_round: int  # internet traffic of one round of the path's hops past the gateway, both ways, framing included
    dns_lookup_bytes: int  # traffic of one DNS lookup, both ways
    sample_bytes: float  # stored bytes per probe row (measured: the samples table's pages over its rows)


class SettingsState(_Model):
    revision: int  # 0: no settings store yet (the W0 stub)
    probing: Optional[ProbingCost] = None
    values: Dict[str, ValueState]
    lists: Dict[str, ListState]
    secrets: Dict[str, SecretState]
    learned: Dict[str, Optional[float]]  # {"down_mbps", "up_mbps"}: the learned line capacity, None while unknown
    about: Optional[About] = None
    can_edit: bool


class SettingsValues(_Model):
    """GET /api/settings/values: the effective values only, for help texts and the page template."""
    revision: int
    values: Dict[str, Any]


# ---- POST /api/settings/validate, PUT /api/settings ----

class SettingsChange(_Model):
    """A change against the current state: values[key] = None resets the key, lists[name] = None resets the list."""
    values: Dict[str, Any] = Field(default_factory=dict)
    lists: Dict[str, Optional[List[Dict[str, Any]]]] = Field(default_factory=dict)


class ValidateResponse(_Model):
    ok: bool
    errors: List[FieldError] = Field(default_factory=list)
    warnings: List[FieldError] = Field(default_factory=list)  # not refusals ("retention under 7 days: ...")
    summary: str = ""  # the version line the save would write


class SettingsValidate(SettingsChange):
    secrets: Dict[str, str] = Field(default_factory=dict)  # slot -> value typed but not saved; "" clears the slot
    # header secret slot -> the webhook ids whose box it was typed in: a typed header secret goes to those (and to the
    # webhooks this save adds or changes), not to every webhook that names it (pengumon.secret_binding)
    secret_targets: Dict[str, List[str]] = Field(default_factory=dict, max_length=200)
    # URL slot -> its `tag` (GET /api/settings, secrets[slot].tag) as the page showed it, for every webhook or ntfy
    # address a typed header secret or token goes to: a save whose address changed since is refused with 409
    secret_shown: Dict[str, str] = Field(default_factory=dict, max_length=200)


class SettingsPut(SettingsValidate):
    base_revision: int


class PutResponse(_Model):
    revision: int
    summary: str
    applied: List[str]  # keys and list names
    restart_needed: List[str] = Field(default_factory=list)
    live_failed: List[str] = Field(default_factory=list)  # committed, applies at the next start
    # {URL slot: tag} as this save committed them: the page sends these back with its next Save (review 6, N1)
    tags: Dict[str, str] = Field(default_factory=dict)


# ---- versions, export, import ----

class VersionInfo(_Model):
    revision: int
    applied_at: float
    source: VersionSource
    summary: str


class VersionDraft(_Model):
    """GET /api/settings/versions/{n}: the document of that version, as a draft (saving it restores it)."""
    revision: int
    values: Dict[str, Any]
    lists: Dict[str, Optional[List[Dict[str, Any]]]]


class ImportDraft(_Model):
    """POST /api/settings/import: a draft from YAML; nothing is applied."""
    values: Dict[str, Any]
    lists: Dict[str, Optional[List[Dict[str, Any]]]]
    notes: List[str] = Field(default_factory=list)
    kept: List[str] = Field(default_factory=list)  # settings whose value in the file was refused: keep the current one


# ---- the outage-rules preview (api/settings_preview.py; its answer, PreviewJob, is in settings/rules_preview.py) ----

class PreviewRequest(_Model):
    values: Dict[str, Any] = Field(default_factory=dict)  # classifier.*, line.down_mbps / up_mbps, alerts.* only
    days: Optional[int] = Field(None, ge=1)  # default min(7, retention_days)
