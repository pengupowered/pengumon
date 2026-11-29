"""The client list and its history: GET /api/devices/{id}/clients and /api/devices/{id}/clients/history.

Both need a device offering CLIENT_INVENTORY (400 otherwise, 404 for an unknown id). The list (and the router's traffic
per client, api/traffic.py, which applies the same rule) is what in pengumon names people's devices, so what it
shows is decided here, on the server (`privacy.client_details`): with the default "token" the names, IP and MAC
addresses are sent only to a request that carries the access token (so not without one, and not to a viewer without
the token: PENGUMON_VIEW_WITHOUT_TOKEN); otherwise, or when "masked" is set, a client is its vendor and the last four
hex digits of its MAC. The answer says which applied. Client rows are never logged, and they are kept in memory only (the monitor's latest reading): not in
/metrics, reports, the dossier, the websocket or the database. The history and the live summary (devices.summary)
are counts only. The exceptions are the router's traffic per client (schema v19), stored by MAC so its history
exists, and the names the owner gives devices (v20, clients/names.py; shown, like the router's names, only in full);
the dossier and the AI pack describe a client only by its kind ("a game console"), never by name or MAC. The devices
seen on the network (schema v26, clients/seen.py) are stored by the clients' opaque key, with the maker and the last four
digits of the MAC: each row here carries its `seen` state, in every privacy mode (nothing in it identifies a device).

POST and DELETE /api/devices/{id}/clients/{client}/known mark a device as known (never alerted about again, with an
optional name in Pengumon) and forget a known one (it alerts as new when it next joins). `client` is the key, never a MAC.

PUT /api/devices/{id}/clients/{client}/name gives a client a name in Pengumon (or takes it away): only to a request
that may see names (privacy "full"), which also means one that may edit when a password is set.
"""

import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from pengumon.api.common import (StateDep, client_namer, device_or_404, name_client, require_repository,
                                 require_seen_devices, resolve_client)
from pengumon.state import AppState
from pengumon.capabilities import BAND_2G, BAND_5G, BAND_OTHER, Capability, Client, ClientsReading, MeshReading
from pengumon.devices.device import Device
from pengumon.grades import signal_grade
from pengumon.devices.samples import bucket_width
from pengumon.devices.summary import mesh_nodes, summarize_clients
from pengumon.devices.traffic import traffic_hints
from pengumon.clients.keys import client_key, mac_suffix
from pengumon.clients.names import NAME_MAX, clean_name
from pengumon.clients.privacy import privacy_hint, privacy_mode
from pengumon.security import rate_limit

router = APIRouter(prefix="/api")
_RATE = rate_limit("clients", 30, 60)  # the open modal asks once a minute; one bucket for both routes

MAX_HISTORY_POINTS = 300
DEFAULT_HISTORY_SECONDS = 24 * 3600


def _row(client: Client, full: bool, hint: Optional[str] = None, names: Optional[Dict[str, str]] = None,
         seen: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    suffix = mac_suffix(client.mac)
    vendor = client.vendor or "Device"
    masked_label = f"{vendor} {suffix}".strip()
    router_label = client.label_parts[0] if client.label_parts else masked_label
    given = (names or {}).get(client.mac or "") if full else None
    row: Dict[str, Any] = {
        "key": client_key(client.key),
        "label": (given or router_label) if full else masked_label,
        # with a name given in Pengumon: the router's own name for it (full only), else null
        "router_label": router_label if given else None,
        "vendor": client.vendor,
        "kind": client.kind,
        "connection": client.connection,
        "band": client.band,
        "node": client.node,
        "rssi_dbm": client.rssi_dbm,
        "signal": signal_grade(client.rssi_dbm),
        "link_tx_mbps": client.link_tx_mbps,
        "link_rx_mbps": client.link_rx_mbps,
        "connected_s": client.connected_s,
        "online": client.online,
        # the app the router counted at least 80 % of its last 24 hours' traffic as (devices/traffic.py), or null
        "traffic_hint": hint,
        # the device's state in the table of seen devices (clients/seen.py), or null; the same in every privacy mode
        "seen": seen,
    }
    if full:
        row["ip"], row["mac"] = client.ip, client.mac
    return row


def _monitor_readings(device: Device):
    monitor = device.monitor
    return (getattr(monitor, "latest_clients", None), getattr(monitor, "latest_mesh", None),
            getattr(monitor, "clients_at", None))


def _require_inventory(state: AppState, device_id: str, request: Request) -> Device:
    device = device_or_404(state, device_id, request)
    if Capability.CLIENT_INVENTORY not in device.driver.offers:
        raise HTTPException(status_code=400, detail="This device does not report its clients")
    return device


@router.get("/devices/{device_id}/clients", dependencies=[Depends(_RATE)])
async def get_clients(device_id: str, request: Request, state: StateDep):
    """The device's connected clients as of its last client-list read, with its mesh nodes and a summary. Offline
    clients the device still remembers are included (`online: false`). `ts` is null until a list has been read."""
    device = _require_inventory(state, device_id, request)
    await device.current()  # waits for a poll in flight; never starts one
    reading, mesh, read_at = _monitor_readings(device)
    mode = privacy_mode(request, state)
    reading = reading if reading is not None else ClientsReading()
    hints: Dict[str, str] = {}
    if Capability.TRAFFIC_USAGE in device.driver.offers and state.repository is not None:
        hints = await traffic_hints(state.repository, device.id)
    names = await state.client_names.load(state.repository) if mode == "full" else {}
    tracker = state.seen_devices
    rows = [_row(c, mode == "full", hints.get(c.mac or ""), names, tracker.seen(client_key(c.key)) if tracker else None)
            for c in reading.clients]
    body = {
        "ts": read_at,
        "nodes": mesh_nodes(mesh),
        "clients": rows,
        "summary": summarize_clients(reading),
        # null without the tracker; else how many rows are New, and the router's baseline ({"at", "count"}) or null
        "new_devices": None if tracker is None else {
            "new": sum(1 for r in rows if r["seen"] and r["seen"]["state"] == "new"),
            "baseline": tracker.baseline(device.id)},
        "privacy": {"configured": state.config.privacy.client_details if state.config else "token",
                    "applied": mode, "hint": privacy_hint(request, state, mode)},
    }
    return JSONResponse(body)  # /api answers are never cached (the security headers)


def bucket_seconds(start: float, end: float) -> int:
    """The bucket for a range: at most MAX_HISTORY_POINTS of them even when the range starts and ends part way into a
    bucket (one point to spare), whole seconds below a minute, whole minutes from there (the router history's rule)."""
    return bucket_width(end - start, max_points=MAX_HISTORY_POINTS - 1, sub_minute_unit=1)


@router.get("/devices/{device_id}/clients/history", dependencies=[Depends(_RATE)])
async def get_clients_history(
    device_id: str,
    request: Request,
    state: StateDep,
    start_time: Optional[float] = Query(None, allow_inf_nan=False),
    end_time: Optional[float] = Query(None, allow_inf_nan=False),
):
    """Client counts over time (default: the last 24 hours), bucketed on the server to at most 300 points: each point
    is the mean of the readings in its bucket. Counts only, no client. `nodes` lists the mesh nodes seen in the range
    (labeled as the device names them now) and each point has `by_node` counts."""
    device = _require_inventory(state, device_id, request)
    require_repository(state)
    now = time.time()
    end = end_time if end_time is not None else now
    start = start_time if start_time is not None else end - DEFAULT_HISTORY_SECONDS
    if not (start < end):
        raise HTTPException(status_code=400, detail="start_time must be before end_time")
    start = max(start, now - state.repository.router_history_days() * 86400)  # the longest tier (db/device_tiers.py)
    bucket = bucket_seconds(start, end)
    rows = await state.repository.get_client_counts(device.id, start, end, bucket)
    mesh_start = max(start, now - state.repository.mesh_history_days() * 86400)  # the mesh nodes' own retention
    node_rows = await state.repository.get_mesh_counts(device.id, mesh_start, end, bucket) if mesh_start < end else []
    points: List[Dict[str, Any]] = [
        {"ts": ts, "online": online, "wired": wired, "wifi": round(sum(v or 0 for v in bands), 1),
         "by_band": {BAND_2G: bands[0], BAND_5G: bands[1], BAND_OTHER: bands[2]}, "by_node": {}}
        for ts, online, wired, *bands in rows]
    index = {p["ts"]: p for p in points}
    seen: Dict[str, None] = {}
    for ts, node_id, clients in node_rows:
        seen[node_id] = None
        if ts in index:
            index[ts]["by_node"][node_id] = clients
    _, mesh, _ = _monitor_readings(device)
    labels = {n.id: n.label for n in (mesh.nodes if isinstance(mesh, MeshReading) else ())}
    return {"start_time": start, "end_time": end, "bucket_seconds": bucket,
            "nodes": [{"id": n, "label": labels.get(n, n)} for n in sorted(seen)], "points": points}


class KnownBody(BaseModel):
    """Mark as known: the name to give the device (null, empty or left out: its name stays as it is)."""
    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(None, max_length=NAME_MAX)


def _seen_tracker(state: AppState):
    return require_seen_devices(state)


@router.post("/devices/{device_id}/clients/{client}/known", dependencies=[Depends(rate_limit("client_known", 30, 60))])
async def post_client_known(device_id: str, client: str, request: Request, state: StateDep,
                            body: Optional[KnownBody] = None):
    """Marks the device (its key, as /clients gives it) as known: it never alerts as new again. With a `name` the device
    is also named in Pengumon (the name Internet use shows), which needs what the name routes need (403 where names are
    masked, 404 when the device is not in the client list now, 409 at the most names kept); a refused name changes
    nothing. A listed device with no row gets a known one. Answers its `key`, `seen`, `label` and `router_label`."""
    device = _require_inventory(state, device_id, request)
    tracker = _seen_tracker(state)
    reading, _, _ = _monitor_readings(device)
    listed = next((c for c in (reading.clients if reading is not None else ()) if client_key(c.key) == client), None)
    name = clean_name(body.name if body else None)
    mode = privacy_mode(request, state)
    if name:
        async def find_mac() -> str:
            if listed is None or not listed.mac:
                raise HTTPException(status_code=404, detail="Unknown client")
            return listed.mac

        await name_client(state, request, find_mac, name)
    try:
        row = await tracker.mark_known(client, time.time(), listed)
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown client")
    if listed is not None:
        shown = _row(listed, mode == "full", names=state.client_names.current() if mode == "full" else {})
        label, router_label = shown["label"], shown["router_label"]
    else:
        label, router_label = f"{row.maker or 'Device'} {row.mac_suffix}".strip(), None
    return {"key": client, "seen": tracker.seen(client), "label": label, "router_label": router_label}


@router.delete("/devices/{device_id}/clients/{client}/known", dependencies=[Depends(rate_limit("client_known", 30, 60))])
async def delete_client_known(device_id: str, client: str, request: Request, state: StateDep):
    """Forgets a known device (Mark as known undone, a name given in Pengumon stays): it alerts as new the next time it
    joins. 404 for an unknown client, 409 for one that is not marked known."""
    _require_inventory(state, device_id, request)
    tracker = _seen_tracker(state)
    try:
        await tracker.forget(client)
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown client")
    except ValueError:
        raise HTTPException(status_code=409, detail="Only a device marked as known can be forgotten")
    return {"key": client, "seen": tracker.seen(client)}



class ClientName(BaseModel):
    """The name to give a client; null or empty takes the name given before away (the router's is shown again)."""
    name: Optional[str] = Field(None, max_length=NAME_MAX)


@router.put("/devices/{device_id}/clients/{client}/name", dependencies=[Depends(rate_limit("client_name", 30, 60))])
async def put_client_name(device_id: str, client: str, body: ClientName, request: Request, state: StateDep):
    """Gives the client (its key, as /clients and /traffic give it) a name in Pengumon, or takes it away. 403 to a
    request that may not see names (it would not see the name it gave), 404 for an unknown client, 409 when the most
    names Pengumon keeps are kept. Answers the client's `key`, `label` and `router_label` as the traffic routes show
    them."""
    device = device_or_404(state, device_id)
    if not {Capability.CLIENT_INVENTORY, Capability.TRAFFIC_USAGE} & set(type(device.driver).offers):
        raise HTTPException(status_code=400, detail="This device does not list connected clients")
    require_repository(state)

    async def find_mac() -> str:
        return await resolve_client(state, device, client, True)

    mac = await name_client(state, request, find_mac, clean_name(body.name))
    row = (await client_namer(request, state, device)).row(mac)
    return {"key": row["key"], "label": row["label"], "router_label": row["router_label"]}
