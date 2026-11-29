"""The router's metrics snapshot."""

from datetime import datetime
from typing import Any, Dict, Literal, Optional

from pydantic import BaseModel, Field


class RouterMetricsSnapshot(BaseModel):
    """Summary snapshot of the router's metrics (WAN rates, CPU, RAM, clients)."""
    timestamp: float = Field(default_factory=lambda: datetime.now().timestamp())
    wan_rx_bytes: Optional[int] = None
    wan_tx_bytes: Optional[int] = None
    wan_rx_rate_mbps: Optional[float] = None  # None: no rate this poll (first poll, counters unreadable or reset)
    wan_tx_rate_mbps: Optional[float] = None
    cpu_usage_pct: Optional[float] = None
    mem_usage_pct: Optional[float] = None
    client_count: Optional[int] = None
    # Read less often than every poll (AsusWRT: with the client list): the latest known value. The uptime counts on
    # from its reading. None: the device does not report it (or not yet).
    uptime_s: Optional[int] = None
    cpu_temp_c: Optional[float] = None
    wan_link_mbps: Optional[int] = None  # the WAN port's link speed; 0: no link
    # When that link speed was read (epoch seconds): it is read less often than the rest (AsusWRT: every 15 minutes by
    # default), so a change shows that much later. None with no link speed. Live only, like `gaps`: a stored history row
    # carries the link speed of the poll that read it, so it is not serialized; the live summary and GET
    # /api/devices/{id} add it.
    wan_link_read_at: Optional[float] = Field(default=None, exclude=True)
    wan_rx_load_pct: Optional[float] = None  # download / the line's capacity; None while the capacity is unknown
    wan_tx_load_pct: Optional[float] = None
    # cpu, mem, wan_rx, wan_tx -> good/warn/critical, decided in pengumon.devices.monitors
    grades: Dict[str, str] = Field(default_factory=dict)
    model_name: Optional[str] = None  # the device's `model` setting, else the model its driver reports (if any)
    # The readings the driver could not read, or read only roughly, and why (capabilities.Gap: kind, why, fix), with
    # `since` (epoch seconds) and `since_start`: reading name ("cpu", "mem", "clients", "wired") -> that. Live only: not
    # stored, so not serialized either (a history row would claim nothing was missing); the live summary and GET
    # /api/devices/{id} add it (devices/summary.py, api/devices.py).
    gaps: Dict[str, Dict[str, Any]] = Field(default_factory=dict, exclude=True)
    status: Literal["healthy", "warning", "critical", "unconfigured", "error"] = "unconfigured"
    error_message: Optional[str] = None
    error_kind: Optional[str] = Field(default=None, exclude=True)  # as on DocsisSignalSnapshot
