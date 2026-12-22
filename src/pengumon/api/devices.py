"""Device and feature endpoints: /api/devices (list, status, credentials, history) and /api/features.

The dashboard reads the device list and the features first, then talks to each device by its id.

Credentials are written to data/secrets.json (the app's secrets.SecretStore) and never returned or logged.

Someone who may not change settings (a viewer, the read token) gets a device's address without its path, and a failed
poll in fixed words instead of the driver's own message, which can name the login it tried ("refused the login of
'admin'") or the address a socket dialed: the same words the MCP `devices` tool uses (mcp/tools.py), as
GET /api/settings keeps the user name and the URL path from them.
Every route here is under /api, so the security middleware's guards apply (same-origin for POST, the token, the
body limit), and every path ending in /credentials is left out of telemetry (observability.telemetry).
"""

import hmac
import math
import time
from dataclasses import asdict
from typing import Any, Awaitable, Callable, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import TypeAdapter

from pengumon.devices.events import events_between
from pengumon.devices.preview import BASIC_BUCKET_FIELDS, basic_snapshot, is_basic, viewer_registry
from pengumon.api.common import (StateDep, device_or_404, record_answer, record_capped, require_devices,
                                 require_repository)
from pengumon.api.settings import url_origin
from pengumon.large_answers import large_answer_turn
from pengumon.state import AppState
from pengumon.capabilities import Capability
from pengumon.capabilities.features import feature_status, host_services_status
from pengumon.lines import docsis
from pengumon.lines.docsis import CHANNEL_HISTORY_FIELDS
from pengumon.devices.device import Device
from pengumon.devices.samples import BUCKET_FIELDS, MAX_POINTS_LIMIT, RouterHistory, bucket_width, bucketed_router_history
from pengumon.api.payloads import CredentialsRequest
from pengumon.devices.snapshots import RouterMetricsSnapshot
from pengumon.devices.summary import device_label, viewer_error
from pengumon.observability import get_logger
from pengumon.secret_binding import CONFIRM_GUARD, LOCKED, SAME, device_place, source_key, too_many_wrong
from pengumon.secrets import RECORD_KIND, SECRETS_FILE_DAMAGED, SecretsFileUnusable, SecretStore, credential_updates
from pengumon.security import can_edit, rate_limit
from pengumon.timeofday import viewer_zone

router = APIRouter(prefix="/api")
_log = get_logger("pengumon.api")

_ROUTER_SNAPSHOTS = TypeAdapter(List[RouterMetricsSnapshot])
_HISTORY_CAPABILITIES = frozenset({Capability.WAN_COUNTERS, Capability.ROUTER_SYSTEM})
# The longest range the unbucketed history answers: the dashboard asks for at most 24 h (the chart's overlay) and an
# incident's window; 48 h leaves room for a long incident. A week is 55 000 snapshots, half a second in the repository.
UNBUCKETED_HISTORY_MAX_SECONDS = 48 * 3600
# Far above what the dashboard asks (about 2 a minute an open dashboard, and one or two per range or incident picked)
_HISTORY_RATE = rate_limit("device_history", 120, 60)
DEFAULT_EVENT_SECONDS = 7 * 86400
# The channel history: every reading is one row per channel (a 37 channel modem polled every 15 minutes gave 640,000
# rows, a 20 MB answer and about 220 MB of memory for 180 days), so an answer holds at most a week of raw readings
# or 1,000 buckets (the page asks for about 720).
UNBUCKETED_CHANNEL_HISTORY_MAX_SECONDS = 7 * 86400
CHANNEL_HISTORY_MAX_BUCKETS = 1000
_CREDENTIALS_RATE = rate_limit("credentials", 5, 60)  # one bucket for every credentials route
MOVED_WHILE_OPEN = ("The device's address, kind or certificate check changed while this was open, so nothing was saved. "
                    "Check the device in Settings > Devices and services, then set up its sign-in again.")


async def _latest(device: Device):
    """The latest snapshot. Never polls: a read by a person must not cost the device one (see Device.current)."""
    return await device.current()


def _for_viewer(snapshot):
    """A snapshot (or None) with its error message in fixed words (viewer_error)."""
    if snapshot is None or not getattr(snapshot, "error_message", None):
        return snapshot
    shown = viewer_error(snapshot.status, snapshot.error_kind, snapshot.error_message)
    return snapshot if shown == snapshot.error_message else snapshot.model_copy(update={"error_message": shown})


class ConfirmLocked(Exception):
    """The wrong-guess lock holds a confirmation back (429). `ask`: a password is set, so the owner can get past it
    with the current one, which the dialog then asks for; `detail` says why (the lock, or a wrong current password)."""

    def __init__(self, detail: str, ask: bool):
        super().__init__(detail)
        self.detail, self.ask = detail, ask


async def _set_credentials(state: AppState, device: Device, payload: CredentialsRequest, *,
                           owner: Optional[Callable[[], Awaitable[Optional[str]]]] = None,
                           password_set: bool = False) -> Dict[str, Any]:
    """Persists the credentials, hands them to the device and polls it once to test them. When a source that ranks
    above secrets.json (the environment, a secret file) supplies this device's credentials, the saved ones are used
    until the next start only: the answer says so in `overridden_by`."""
    device_id = device.id
    if not device.needs_sign_in:
        raise HTTPException(status_code=400, detail="This device has no sign-in: there is no password to set.")
    if payload.privacy_password is not None and not getattr(device.driver, "takes_privacy_password", False):
        raise HTTPException(status_code=400, detail="This device takes no privacy password (only an SNMPv3 device "
                                                    "with security level authPriv does).")
    # what the driver itself refuses (SNMPv3: a user name over 32 bytes, a password under 8 characters): said without
    # echoing anything that was sent
    problem = getattr(device.driver, "credentials_problem", None)
    why = problem(payload.username, payload.password, payload.privacy_password) if problem else None
    if why:
        raise HTTPException(status_code=400, detail=f"Not saved: {why}.")
    # the place the dialog showed: a device moved while it was open gets nothing (pengumon.secret_binding)
    if device.config is not None and not hmac.compare_digest(payload.place, device_place(device.config)):
        raise HTTPException(status_code=409, detail=MOVED_WHILE_OPEN)
    store = state.secret_store or SecretStore()
    # A password from the environment or a secret file can only be confirmed here: typed the same, it goes to this place
    # from now on (the owner showed they know it) and is not stored again. Anything else is refused and counted as a
    # guess (binding.CONFIRM_GUARD): stored, it would replace nothing the device uses and answer the guess anyway.
    above = state.credentials.above_store(device_id) if state.credentials is not None else {}
    typed = {"password": payload.password, "privacy_password": payload.privacy_password}
    for kind, (value, source) in above.items():
        if typed[kind] is None:
            continue
        key = source_key(source, RECORD_KIND[kind]) or source
        verdict = CONFIRM_GUARD.check(key, typed[kind], value, log=_log)
        if verdict == LOCKED:
            # the owner's current password, checked (and counted) only now that it is needed (review 6, N3, N4)
            why = await owner() if owner is not None and password_set and payload.current_password else None
            if not (password_set and payload.current_password and why is None):
                raise ConfirmLocked(why or too_many_wrong(password_set), password_set)
            verdict = CONFIRM_GUARD.check(key, typed[kind], value, owner=True, log=_log)
        if verdict != SAME:
            raise HTTPException(status_code=400, detail=(
                f"Not saved: this device's {kind.replace('_', ' ')} comes from {source}, and this is not it. Enter "
                "that one to use it at this address, or change it there."))
    confirmed = (state.credentials.confirm(device.config, payload.password, payload.privacy_password)
                 if state.credentials is not None and device.config is not None else {})
    updates = credential_updates(device_id, payload.username, payload.password, payload.privacy_password,
                                 device=device.config)
    entry = updates["devices"][device_id]
    for kind in confirmed:
        entry.pop(kind, None)
    if "password" not in entry and "privacy_password" not in entry:
        updates.pop("bound", None)
    try:
        store.write(updates)
    except SecretsFileUnusable:  # logged by the store, with what to do
        raise HTTPException(status_code=500, detail=SECRETS_FILE_DAMAGED) from None
    source = confirmed.get("password") or f"{store.path} (set in the dashboard)"
    device.set_credentials(payload.username, payload.password, source=source,
                           privacy_password=payload.privacy_password)
    snapshot = await device.poll(force=True, bypass_gate=True)
    success = snapshot.status not in ("error", "unconfigured")
    _log.info(f"Credentials for {device_id} saved; test poll {'succeeded' if success else 'failed'}",
              device=device_id, status=snapshot.status, error=getattr(snapshot, "error_kind", None))
    result: Dict[str, Any] = {"success": success, "snapshot": snapshot}
    if confirmed:  # the environment's or a secret file's password goes to this place from now on
        result["confirmed"] = sorted(confirmed.values())
    if snapshot.error_kind:  # the snapshot's own field is not serialized: the dashboard tells a refused sign-in from a silent device
        result["error_kind"] = snapshot.error_kind
    overriding = (state.credentials.outranking(device.config)
                  if state.credentials is not None and device.config is not None and not confirmed else None)
    if overriding:
        _log.warning(f"Credentials for {device_id} were saved to {store.path}, but {overriding} ranks above it: "
                     "they are in use until the next start, then that source's are", device=device_id,
                     overridden_by=overriding)
        result["overridden_by"] = overriding
    return result


def device_ranges(device: Device) -> Dict[str, Dict[str, Any]]:
    """The gauge scale and good zone of each metric the device's snapshot grades (pengumon.grades.Range.as_dict), keyed
    like the snapshot's `grades`. Empty for a device whose readings are not graded."""
    if Capability.ACCESS_LINE in device.driver.offers and getattr(device.driver, "line_technology", None) == docsis.TECHNOLOGY:
        return {name: r.as_dict() for name, r in docsis.ranges(getattr(device.monitor, "levels", None)).items()}
    ranges = getattr(device.monitor, "ranges", None)
    return {name: r.as_dict() for name, r in ranges.items()} if ranges else {}


def device_summary(device: Device, editor: bool = True) -> Dict[str, Any]:
    """A device as /api/devices lists it: what it is and how its last poll went. Never a credential. Not for an
    `editor`: the address without its path and a failed poll in fixed words (module docstring)."""
    snapshot = device.latest_snapshot if editor else _for_viewer(device.latest_snapshot)
    url = getattr(device.config, "url", None)
    offers = device.driver.offers
    entry: Dict[str, Any] = {
        "id": device.id,
        "driver": device.driver.name,
        "host": device.driver.host,
        "url": url if editor or not url else url_origin(url),  # validated to carry no credentials
        "model": getattr(device.config, "model", None),
        "label": device_label(device),
        "kind": getattr(device.driver, "label", None) or device.driver.name,  # what it is: "ASUS router"
        "enabled": device.enabled,
        "offers": sorted(c.value for c in offers),
        "line_technology": getattr(device.driver, "line_technology", None) if Capability.ACCESS_LINE in offers else None,
        "poll_interval_seconds": device.interval_seconds,
        "has_credentials": device.has_credentials,
        # why a password is not used here (pengumon.secret_binding): "enter_again" (a save moved the device, so its
        # saved password was removed) or "confirm_in_setup" (the environment's or a secret file's was never used at
        # this place: typed in Set up, it goes here too)
        "password_hold": device.password_hold,
        "needs_sign_in": device.needs_sign_in,
        # what the setup dialog asks for, when the driver says (snmp: community string, or the SNMPv3 fields); labels
        # only, never a value
        "sign_in": getattr(device.driver, "sign_in", None),
        "status": snapshot.status if snapshot else None,  # None: not polled yet
        "last_poll": snapshot.timestamp if snapshot else None,
        "ranges": device_ranges(device),
    }
    if editor and device.config is not None:  # the place a password is bound to; Set up sends it back (409 if moved)
        entry["place"] = device_place(device.config)
        # where the password was last sent, while it is held from this address (Set up shows both: is this new address
        # really the owner's device?)
        entry["password_last_used"] = getattr(device, "password_last_used", None)
    if snapshot is not None:
        if snapshot.error_kind:
            entry["error_kind"] = snapshot.error_kind
        if snapshot.error_message:
            entry["error_message"] = snapshot.error_message
    return entry


# --- generic --------------------------------------------------------------------------------------------------------

@router.get("/devices")
async def list_devices(request: Request, state: StateDep, configured: bool = False):
    """Every configured device, in config order, with the state of its last poll; as this browser's preview shows
    them (pengumon.devices.preview), unless `configured`: the editors (Settings, the path editor, a device's setup) work on the
    configuration as it is, which a preview does not change."""
    require_devices(state)
    editor = can_edit(request)
    registry = state.devices if configured else viewer_registry(state, request)
    return [device_summary(d, editor) for d in registry.all()]


@router.get("/devices/{device_id}")
async def get_device(device_id: str, request: Request, state: StateDep):
    """The device's latest snapshot (never polls the device)."""
    device = device_or_404(state, device_id, request)
    snapshot = await _latest(device)
    if is_basic(device):
        snapshot = basic_snapshot(snapshot)
    shown = snapshot if can_edit(request) else _for_viewer(snapshot)
    # live only, so not in the model's own serialization (devices/snapshots.py)
    live = {k: v for k, v in (("gaps", getattr(shown, "gaps", None)),
                              ("wan_link_read_at", getattr(shown, "wan_link_read_at", None))) if v}
    if Capability.ACCESS_LINE in device.driver.offers and getattr(device.driver, "line_technology", None) == docsis.TECHNOLOGY \
            and state.repository is not None:
        burst = await docsis.last_error_burst(state.repository, device.id, time.time(),
                                              getattr(device.monitor, "levels", None))
        if burst:
            live["last_error_burst"] = burst
    return {**shown.model_dump(mode="json"), **live} if live else shown


@router.post("/devices/{device_id}/credentials", dependencies=[Depends(_CREDENTIALS_RATE)])
async def set_device_credentials(device_id: str, payload: CredentialsRequest, request: Request, state: StateDep):
    """Stores the device's login in data/secrets.json and tests it with one poll. With a password set, the right
    `current_password` lets a confirmation through that wrong guesses of someone else have locked."""
    from pengumon.api.access import NEED_CURRENT_PLACES, unconfirmed

    checked: Dict[str, Optional[str]] = {}

    async def owner() -> Optional[str]:  # (once a request: a password and a privacy password may both be locked)
        if "why" not in checked:
            checked["why"] = await unconfirmed(request, payload.current_password, NEED_CURRENT_PLACES)
        return checked["why"]

    try:
        return await _set_credentials(state, device_or_404(state, device_id), payload, owner=owner,
                                      password_set=request.app.state.security_config.token_set)
    except ConfirmLocked as e:  # `ask_current`: the dialog shows its current-password field
        return JSONResponse(status_code=429, content={"detail": e.detail, "ask_current": e.ask})


@router.get("/features")
async def get_features(request: Request, state: StateDep):
    """Which features this installation can offer, and for each one that it cannot, why (as this browser's preview
    sees the devices: pengumon.devices.preview)."""
    require_devices(state)
    return [asdict(s) for s in (*feature_status(viewer_registry(state, request)), host_services_status(state.config))]


@router.get("/devices/{device_id}/history", dependencies=[Depends(_HISTORY_RATE), Depends(large_answer_turn)])
async def get_device_history(
    device_id: str,
    request: Request,
    state: StateDep,
    start_time: Optional[float] = Query(None, allow_inf_nan=False),
    end_time: Optional[float] = Query(None, allow_inf_nan=False),
    bucket_seconds: Optional[int] = Query(None, ge=1),
    max_points: Optional[int] = Query(None, ge=2, le=MAX_POINTS_LIMIT),
):
    """The device's stored polls for incident zoom inspection (RouterMetricsSnapshot rows, oldest first, padded by
    two minutes each side). 404 for an unknown id, 400 for a device that reports neither WAN counters nor router
    system figures. Without bucket_seconds and max_points a range longer than UNBUCKETED_HISTORY_MAX_SECONDS (48 h)
    is cut to its newest 48 h: every poll is one row (a week is 55 000 of them). 120 requests a minute.

    With bucket_seconds and/or max_points the answer is instead bucketed: {"bucket_seconds", "start_time",
    "end_time", "fields", "rows", "capacity"}, rows in field order (avg and max of WAN rx/tx Mbps, CPU %, memory %,
    clients and CPU temperature per bucket, then the lowest WAN link speed; no padding). The width is at least
    bucket_seconds and large enough for max_points (default 400) buckets; the range is clipped to the longest tier's retention (raw polls,
    then 1-minute and 15-minute rollups: db/device_tiers.py). `capacity` is the line capacity in Mbps
    ({"down_mbps", "up_mbps"}, null where unknown), for a reference line. A device previewed as a basic router
    (pengumon.devices.preview) answers its WAN rates only: the system, client, temperature and link figures are null."""
    device = device_or_404(state, device_id, request)
    basic = is_basic(device)
    if not device.driver.offers & _HISTORY_CAPABILITIES:
        raise HTTPException(status_code=400, detail="This device has no router history")
    require_repository(state)
    now = time.time()
    st = start_time if start_time is not None else (now - 3600)
    et = end_time if end_time is not None else now
    if bucket_seconds is None and max_points is None:
        if et - st > UNBUCKETED_HISTORY_MAX_SECONDS:
            record_capped("device_history", "range")
        st = max(st, et - UNBUCKETED_HISTORY_MAX_SECONDS)  # the newest part of a longer range
        snapshots = await RouterHistory(state.repository, device.id).get_router_snapshots_in_range(st, et)
        if basic:
            snapshots = [basic_snapshot(s) for s in snapshots]
        body = _ROUTER_SNAPSHOTS.dump_json(snapshots)
        record_answer("device_history", len(snapshots), len(body))
        return Response(body, media_type="application/json")
    st = max(st, now - state.repository.router_history_days() * 86400)  # raw, minute and quarter tiers
    width = bucket_width(et - st, bucket_seconds, max_points)
    rows = await bucketed_router_history(state.repository, device.id, st, et, width) if et >= st else []
    if basic:
        keep = [f in BASIC_BUCKET_FIELDS for f in BUCKET_FIELDS]
        rows = [[v if k else None for v, k in zip(row, keep)] for row in rows]
    record_answer("device_history_bucketed", len(rows))
    load = getattr(state.classifier, "load", None)
    return {"bucket_seconds": width, "start_time": st, "end_time": et, "fields": list(BUCKET_FIELDS), "rows": rows,
            "capacity": {"down_mbps": getattr(load, "down_mbps", None), "up_mbps": getattr(load, "up_mbps", None)}}


@router.get("/devices/{device_id}/channels/history", dependencies=[Depends(rate_limit("channel_history", 60, 60)), Depends(large_answer_turn)])
async def get_device_channels_history(
    device_id: str,
    request: Request,
    state: StateDep,
    start_time: Optional[float] = Query(None, allow_inf_nan=False),
    end_time: Optional[float] = Query(None, allow_inf_nan=False),
    channel_id: Optional[int] = Query(None),
    direction: Optional[Literal["downstream", "upstream"]] = Query(None),
    bucket_seconds: Optional[int] = Query(None, ge=1),
):
    """Per-channel history of a DOCSIS line: {"fields", "rows"} with rows [ts, direction ("d"/"u"), channel_id,
    power_dbmv, snr_db, uncorrectables_recent], oldest first; defaults to the last 24 hours, clipped to the
    retention; channel_id and direction narrow it. `bucket_seconds` keeps only the newest reading of each bucket
    (epoch-aligned), for a long range: 180 days of readings every 30 minutes are 330,000 rows without it. Without
    bucket_seconds a range longer than 7 days is cut to its newest 7 days; with it the buckets are widened to
    at most 1,000 of them (the answer never holds more). 404 for an unknown id, 400 for a device without an access line or whose line is not DOCSIS."""
    device = device_or_404(state, device_id, request)
    if Capability.ACCESS_LINE not in device.driver.offers:
        raise HTTPException(status_code=400, detail="This device reports no access line")
    if getattr(device.driver, "line_technology", None) != docsis.TECHNOLOGY:
        raise HTTPException(status_code=400, detail="This device's access line is not DOCSIS")
    require_repository(state)
    now = time.time()
    st = max(start_time if start_time is not None else now - 86400, now - state.repository.line_retention_days * 86400)
    et = end_time if end_time is not None else now
    if bucket_seconds is None:
        if et - st > UNBUCKETED_CHANNEL_HISTORY_MAX_SECONDS:
            record_capped("channel_history", "range")
            st = et - UNBUCKETED_CHANNEL_HISTORY_MAX_SECONDS  # the newest part of a longer range
    elif et > st and bucket_seconds * CHANNEL_HISTORY_MAX_BUCKETS < et - st:
        record_capped("channel_history", "range")
        bucket_seconds = math.ceil((et - st) / CHANNEL_HISTORY_MAX_BUCKETS)
    history = docsis.DocsisHistory(state.repository, device.id)
    rows = await history.get_channel_history(st, et, channel_id, direction, bucket_seconds) if et >= st else []
    return {"fields": list(CHANNEL_HISTORY_FIELDS), "rows": rows}


@router.get("/devices/{device_id}/events")
async def get_device_events(
    device_id: str,
    request: Request,
    state: StateDep,
    start_time: Optional[float] = Query(None, allow_inf_nan=False),
    end_time: Optional[float] = Query(None, allow_inf_nan=False),
):
    """The device's events (devices/events.py: `restarted`, `wan_link`) in [start_time, end_time] (default: the last
    7 days), oldest first, each with a short `text` in the zone set in Settings. None for a device previewed as a
    basic router (pengumon.devices.preview), which tells neither."""
    device = device_or_404(state, device_id, request)
    require_repository(state)
    now = time.time()
    end = end_time if end_time is not None else now
    start = start_time if start_time is not None else end - DEFAULT_EVENT_SECONDS
    if not start <= end:
        raise HTTPException(status_code=400, detail="start_time must not be after end_time")
    tz = viewer_zone(state.config)[0]
    events = [] if is_basic(device) else await events_between(state.repository, device.id, start, end)
    return {"start_time": start, "end_time": end, "events": [e.as_dict(tz) for e in events]}
