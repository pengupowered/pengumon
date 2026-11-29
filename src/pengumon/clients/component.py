"""The clients component: the client list of a router that reports one (api/clients.py), and with services the
pattern for an optional feature. It also puts the clients' row-key salt in force at start (clients/keys.py).

Its routes (GET /api/devices/{id}/clients and .../history) are always mounted; for a device that offers no client
inventory it answers 400. The readings themselves are the router monitor's (devices/monitors.py), kept in memory
only; `register` hands each client list to the tracker of new devices (clients/seen.py), and keeps doing so for routers
rebuilt or added later. It returns None, unless a configured device offers the client inventory, and then a component
with only a stop (the client rows never ride the live stream).
"""

from typing import Optional

from pengumon.capabilities import Capability
from pengumon.clients.keys import load_key_salt
from pengumon.clients.privacy import app_token_set
from pengumon.clients.seen import SeenDevices
from pengumon.components import Component, Context

__all__ = ["OPTIONAL", "register"]

OPTIONAL = True


async def register(ctx: Context) -> Optional[Component]:
    # the clients' row keys (clients/keys.py), the same across restarts: loaded whatever is configured now, since a
    # router added later in Settings (no restart) and the traffic routes key their rows the same way
    await load_key_salt(ctx.state.repository)
    seen = SeenDevices(ctx.state.repository, ctx.notifier, ctx.config, ctx.state.client_names,
                       token_set=lambda: app_token_set(ctx.app))
    await seen.load(d.id for d in ctx.state.devices)
    ctx.state.seen_devices = seen

    def rewire() -> None:
        """Every router monitor tells the tracker its client lists (a rebuilt device has a new monitor)."""
        for device in ctx.state.devices:
            if hasattr(device.monitor, "watch_clients"):
                device.monitor.watch_clients(seen.observe)
        seen.forget_sources(d.id for d in ctx.state.devices if d.enabled)  # a disabled router shows no one online

    rewire()
    hub = getattr(ctx, "settings", None)
    if hub is not None:
        @hub.on(events=["devices_rebuilt"], name="clients.seen")
        def _devices_rebuilt(change) -> None:
            rewire()  # (the subscription stays when nothing offers the inventory yet: a router added later is watched)
    if not ctx.state.devices.offering(Capability.CLIENT_INVENTORY):
        return None
    return Component("clients", stop=seen.aclose)
