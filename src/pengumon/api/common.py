"""What the route modules share: the app-state dependency, the plain-JSON response, the device lookup and the one rule for
giving a client a name."""

import json
from typing import Annotated, Any, Awaitable, Callable, Optional

from fastapi import Depends, HTTPException, Request, Response

from pengumon.clients.keys import client_key
from pengumon.clients.privacy import privacy_mode
from pengumon.devices import traffic
from pengumon.devices.device import Device
from pengumon.devices.preview import viewer_registry
from pengumon.drivers.common import normal_mac
from pengumon.engine.path import path_manager
from pengumon.observability.telemetry import api_answer_capped, api_answer_rows, api_answer_size
from pengumon.state import AppState, get_state

StateDep = Annotated[AppState, Depends(get_state)]


def json_response(content: Any) -> Response:
    """Plain JSON data (dicts, lists, numbers, strings, None) serialized the way JSONResponse does it, but
    without FastAPI's jsonable_encoder walk, which costs ~8x more than json.dumps on the history payloads."""
    return Response(
        json.dumps(content, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8"),
        media_type="application/json",
    )


def _unready(detail: str) -> HTTPException:
    return HTTPException(status_code=503, detail=detail)


# What a route needs from the app before it can answer, and the one 503 each gives while it is missing. After the start
# the required ones are always there (components.py builds them in order); the optional components' parts are the ones
# that can really be None (the discovery runs, the seen-devices tracker).

def require_repository(state: AppState):
    if not state.repository:
        raise _unready("Repository not initialized")
    return state.repository


def require_devices(state: AppState):
    if state.devices is None:
        raise _unready("Devices not initialized")
    return state.devices


def require_prober(state: AppState):
    if not state.prober:
        raise _unready("Prober engine initializing")
    return state.prober


def require_path_manager(state: AppState):
    manager = path_manager(state)
    if manager is None:
        raise _unready("Engine not ready")
    return manager


def require_classifier(state: AppState):
    if not state.classifier:
        raise _unready("Classifier engine initializing")
    return state.classifier


def require_config(state: AppState):
    if state.config is None:
        raise _unready("Settings not initialized")
    return state.config


def require_settings(state: AppState):
    if state.settings is None:
        raise _unready("Settings not initialized")
    return state.settings


def require_preview_jobs(state: AppState):
    if state.config is None or state.repository is None or state.preview is None:
        raise _unready("Settings not initialized")
    return state.preview


def require_access(state: AppState):
    if state.access is None:
        raise _unready("The sign-in is not ready yet. Try again in a moment.")
    return state.access


def require_seen_devices(state: AppState):
    if state.seen_devices is None or state.repository is None:
        raise _unready("Seen devices are not available")
    return state.seen_devices


def require_discovery(state: AppState):
    if state.discovery is None:
        raise _unready("Discovery not initialized")
    return state.discovery


def device_or_404(state: AppState, device_id: str, request: Any = None) -> Device:
    """The configured device with this id; 503 before the registry exists, 404 for an unknown id. With the `request`,
    as its browser's preview shows it (pengumon.devices.preview): 404 for a device previewed as absent, a device that offers
    only its WAN counters for one previewed as basic."""
    devices = require_devices(state)
    device = (viewer_registry(state, request) if request is not None else devices).get(device_id)
    if device is None:
        raise HTTPException(status_code=404, detail="Unknown device")
    return device


def record_answer(endpoint: str, rows: int, size: Optional[int] = None) -> None:
    """A history answer's rows and (when it is built here) body bytes, for the telemetry."""
    attributes = {"endpoint": endpoint}
    api_answer_rows.record(rows, attributes)
    if size is not None:
        api_answer_size.record(size, attributes)


def record_capped(endpoint: str, cap: str) -> None:
    api_answer_capped.add(1, {"endpoint": endpoint, "cap": cap})


NAMES_NEED_FULL = ("Device names can be given only where names and addresses are shown (Settings > Privacy, and signed in "
                   "when a password is set)")


async def resolve_client(state: AppState, device: Device, client: str, full: bool) -> str:
    """The MAC of `client`: an opaque key from /clients or /traffic, or (to a request that may see MACs) a MAC."""
    mac = normal_mac(client)
    if mac is not None:
        if not full:
            raise HTTPException(status_code=404, detail="Unknown client")
        return mac
    for known in await traffic.stored_clients(state.repository, device.id):
        if client_key(known) == client:
            return known
    clients = getattr(device.monitor, "latest_clients", None)
    for c in (clients.clients if clients is not None else ()):
        if c.mac and client_key(c.key) == client:
            return c.mac
    raise HTTPException(status_code=404, detail="Unknown client")


async def client_namer(request: Request, state: AppState, device: Device) -> traffic.Namer:
    """How this request is shown the device's clients: their names and MACs, or the masked form (clients/privacy.py)."""
    clients = getattr(device.monitor, "latest_clients", None)
    mode = privacy_mode(request, state)
    names = await state.client_names.load(state.repository) if mode == "full" else None
    return traffic.Namer(mode, clients, key=client_key, names=names)


async def name_client(state: AppState, request: Request, find_mac: Callable[[], Awaitable[str]],
                      name: Optional[str]) -> str:
    """Gives a client a name in Pengumon (None takes it away) and answers its MAC. The one rule for both routes that name
    a client: 403 to a request that may not see names (it would not see the name it gave), then `find_mac` (which raises
    the 404 for an unknown client), then 409 when the most names Pengumon keeps are kept."""
    if privacy_mode(request, state) != "full":
        raise HTTPException(status_code=403, detail=NAMES_NEED_FULL)
    mac = await find_mac()
    try:
        await state.client_names.set(state.repository, mac, name)
    except ValueError as ex:
        raise HTTPException(status_code=409, detail=str(ex))
    return mac
