"""Server-side alert channels (ntfy and webhooks): which are configured, and a test message through all of them."""

from fastapi import APIRouter, Depends, HTTPException, Request

from pengumon.api.common import StateDep
from pengumon.capabilities.features import feature_status
from pengumon.clients.privacy import alert_details, app_token_set, configured_details
from pengumon.notify.settings import NewDeviceAlerts
from pengumon.devices.preview import viewer_registry
from pengumon.security import can_edit, rate_limit

router = APIRouter(prefix="/api")


def _clients_available(state, request: Request) -> bool:
    """Whether the dashboard's "clients" feature is available, as GET /api/features says for this browser: an enabled
    device whose driver lists the connected devices (AsusWRT, OpenWrt) and has its password. A disabled router, or
    one still waiting for its password, does not count."""
    if state.devices is None:
        return False
    return any(s.available for s in feature_status(viewer_registry(state, request)) if s.feature == "clients")


@router.get("/notifications")
async def get_notifications(request: Request, state: StateDep):
    """The configured channels: name, kind (ntfy or webhook), format and host. Never a URL path, query or header. For
    someone who may not change settings (a viewer, the read token) the host is null, as GET /api/settings keeps the
    host of a secret address from them: the names and kinds say what is set up."""
    channels = state.notifier.channels() if state.notifier else []
    if not can_edit(request):
        channels = [{**c, "host": None} for c in channels]
    new = state.config.alerts.new_devices if state.config is not None else NewDeviceAlerts()
    return {"channels": channels,
            # the New devices block of the alerts dialog: whether a router lists clients, its two switches, and how much
            # of a device the alerts carry (no secret in it: shown to viewers too)
            "new_devices": {"available": _clients_available(state, request),
                            "enabled": new.enabled, "follow_quiet_hours": new.follow_quiet_hours,
                            "details": alert_details(configured_details(state), app_token_set(request.app))}}


@router.post("/notifications/test", dependencies=[Depends(rate_limit("notify_test", 6, 60))])
async def send_test_notification(state: StateDep):
    """Sends a test message to every channel and returns how each went (the reason is a short word, not a URL)."""
    if state.notifier is None or not state.notifier.channels():
        raise HTTPException(status_code=409, detail="No ntfy topic or webhook is configured")
    return {"channels": await state.notifier.send_test()}
