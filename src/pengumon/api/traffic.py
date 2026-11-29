"""The router's traffic statistics: GET /api/devices/{id}/traffic, /traffic/span and
/api/devices/{id}/traffic/clients/{client}.

The traffic routes need a device that offers TRAFFIC_USAGE (400 otherwise, 404 for an unknown id). They name clients
by the rule of /clients (clients/privacy.py `privacy_mode`): with the names and MACs to a request that may see them, else
as the client's maker and the last four hex digits of its MAC. A client is addressed by the opaque `key` /clients
gives it (the same key in both answers until the next start); a request that may see MACs may also use the MAC.
The figures are computed on read (devices/traffic.py); nothing here asks the router for anything. Naming a client
(PUT .../clients/{client}/name) is in api/clients.py.
"""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from pengumon.api.common import StateDep, client_namer, device_or_404, require_repository, resolve_client
from pengumon.capabilities import Capability
from pengumon.devices import traffic
from pengumon.devices.device import Device
from pengumon.devices.preview import class_offers
from pengumon.security import rate_limit
from pengumon.state import AppState
from pengumon.timeofday import viewer_zone

router = APIRouter(prefix="/api")
_RATE = rate_limit("traffic", 60, 60)  # the panel asks once a minute at most; one bucket for both traffic routes
# the card asks for the hour or day picked on its chart, once per pick (stepping through hours, kept in the page)
_SPAN_RATE = rate_limit("traffic_span", 120, 60)
HOURLY_MAX_HOURS = 90 * 24  # `hourly` gives the hours of a range up to 90 days (the card's line, a point per hour)


def _require_traffic(state: AppState, device_id: str, request: Request) -> Device:
    device = device_or_404(state, device_id, request)
    if Capability.TRAFFIC_USAGE not in class_offers(device.driver):
        raise HTTPException(status_code=400, detail="This device does not report traffic per client")
    require_repository(state)
    return device


def _status(device: Device) -> dict:
    s = traffic.status_of(device)
    return {"available": s.available, "reason": s.reason, "read_at": s.read_at, "interval_seconds": s.interval_seconds}


@router.get("/devices/{device_id}/traffic", dependencies=[Depends(_RATE)])
async def get_traffic(
    device_id: str,
    request: Request,
    state: StateDep,
    hours: int = Query(traffic.DEFAULT_HOURS, ge=1, le=traffic.MAX_HOURS),
    days: Optional[int] = Query(None, ge=1, le=traffic.MAX_DAYS),
    top: Optional[int] = Query(None, ge=1, le=500),
    hourly: bool = Query(False),
):
    """The last `hours` hours of the router's traffic (`days` N means 24 * N hours and wins over `hours`): a rolling
    window ending at the newest hour the router published (or the current hour when that is older than an hour):
    hourly WAN totals (left out over 7 days, unless `hourly` asks for them, up to 90 days), `daily` totals per
    calendar day inside the window (the first and last `partial`, with the `hours` they hold), clients ranked by
    download (with their top apps and hint) and the apps of every client together ranked by download. The apps are
    the router's 24-hour windows that lie inside the window (`apps_covered`); `apps_unattributed` is the rest of the
    total, not broken down by app. `available`/`reason` say whether the router gives these figures at all."""
    device = _require_traffic(state, device_id, request)
    namer = await client_namer(request, state, device)
    span = days * 24 if days else hours
    body = await traffic.summary(state.repository, device.id, hours, namer, top=top, days=days,
                                 tz=viewer_zone(state.config)[0],
                                 with_hours=True if hourly and span <= HOURLY_MAX_HOURS else None)
    return {**_status(device), **body, "privacy": namer.mode}


@router.get("/devices/{device_id}/traffic/span", dependencies=[Depends(_SPAN_RATE)])
async def get_traffic_span(
    device_id: str,
    request: Request,
    state: StateDep,
    start: int = Query(..., ge=0),
    end: int = Query(..., ge=0),
    top: int = Query(traffic.SPAN_TOP, ge=1, le=traffic.SPAN_MAX_TOP),
):
    """One hour or one calendar day of the router's traffic, [start, end) in epoch seconds (at most 26 hours): its
    download and upload (null when none of it is stored), `stored` hours, and its `top` clients by download (3 by
    default, at most 50), named as /traffic names them. The Internet use card asks for the hour or day picked on its
    chart, whose devices it then lists."""
    device = _require_traffic(state, device_id, request)
    if not 0 < end - start <= traffic.SPAN_MAX_SECONDS:
        raise HTTPException(status_code=400, detail="end must be after start, by at most 26 hours")
    namer = await client_namer(request, state, device)
    body = await traffic.span_summary(state.repository, device.id, start, end, namer, top=top)
    return {**body, "privacy": namer.mode}


@router.get("/devices/{device_id}/traffic/clients/{client}", dependencies=[Depends(_RATE)])
async def get_client_traffic(
    device_id: str,
    client: str,
    request: Request,
    state: StateDep,
    hours: int = Query(168, ge=1, le=traffic.MAX_HOURS),
    days: Optional[int] = Query(None, ge=1, le=traffic.MAX_DAYS),
):
    """One client over the same rolling window as /traffic (`hours`, or `days` * 24): its hourly series (left out over
    7 days), `daily` totals, its apps over the window as /traffic counts them (`apps_covered`, `apps_unattributed`) and
    its apps by whole day. 404 for a client with no stored traffic and not in the client list."""
    device = _require_traffic(state, device_id, request)
    namer = await client_namer(request, state, device)
    mac = await resolve_client(state, device, client, namer.mode == "full")
    body = await traffic.client_detail(state.repository, device.id, mac, hours, namer, tz=viewer_zone(state.config)[0],
                                       days=days)
    return {**_status(device), **body, "privacy": namer.mode}
