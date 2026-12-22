"""What an incident can be: one row per kind and one per cause code.

A new diagnosis is one row in KINDS. IncidentKind, LOAD_EXPLAINABLE_KINDS, ISP_LINE_KINDS and incident_cause are derived
from the tables, so a kind cannot be left out of the cause mapping (tests/test_incident_cause.py checks every row).
Control flow (load backfills, the intermediate-hop rule) keys off the kind, never off the display title. This module
imports nothing from pengumon, so engine.load can use it without importing the classifier (which imports engine.load).

The network classifier's kinds are the rows below. A feature that raises incidents of its own registers its kind with
register_kind (the services feature does, for service_down); such a kind has scope "service" and stays out of the
network incident list and counts.
"""

from dataclasses import dataclass
from typing import Dict, FrozenSet, Literal, Optional, Tuple

# The small, stable set of causes the timeline lanes group incidents by, in the words of the dashboard's path health:
#   router (the local router or mesh: the "local" probe category), gateway (the gateway / modem answering on its home
#   side: the "gateway" category; those pings never use the provider's line), line (loss starting at the provider's
#   first hop while the gateway answers: the access line or the provider's first router), isp (the provider's network
#   beyond that: the backbone, latency across upstream routes), internet (public targets only), dns, load (explained by
#   a busy line), service (an app on this host) or unknown.
CAUSE_CATEGORIES = ("router", "gateway", "line", "isp", "internet", "dns", "load", "service", "unknown")

Scope = Literal["network", "service"]


@dataclass(frozen=True)
class Kind:
    name: str
    cause: Optional[str]  # a CAUSE_CATEGORIES value; None: the incident's cause code decides (rows from before kinds)
    load_explainable: bool = False  # heavy line load explains it: latency or jitter only, or loss seen only at ISP hops
    isp_line: bool = False  # loss diagnosed at the ISP hops (the intermediate-hop rule applies to these)
    scope: Scope = "network"
    # raised on latency or jitter with no loss: one that ends before classifier.latency_incident_after_seconds is a
    # latency spike (incidents.spikes), not an incident
    latency_only: bool = False
    # part of the internet fails while the rest of it answers (one server, or IPv6 only): recorded, but no fault of the
    # line. Never announced, never down time, in no outage, and never in the way of a real incident
    # (engine.classifier.ClassifierCore keeps a tracker of its own for these)
    minor: bool = False


_ROWS = (
    Kind("nominal", "unknown"),
    Kind("local_down", "router"),
    Kind("local_loss", "router"),
    Kind("local_latency", "router", load_explainable=True, latency_only=True),
    Kind("gateway_down", "gateway"),
    Kind("gateway_loss", "gateway"),
    Kind("gateway_latency", "gateway", load_explainable=True, latency_only=True),
    # the cause code decides: access_line_drop (the provider's first hop times out: line) or
    # internet_backbone_transit_loss (it answers, the internet does not: isp); see incident_cause for older rows
    Kind("isp_outage", None, isp_line=True),
    Kind("isp_loss", "line", load_explainable=True, isp_line=True),
    Kind("backbone_loss", "isp"),
    Kind("upstream_latency", "isp", load_explainable=True, latency_only=True),
    Kind("dns_outage", "dns"),
    Kind("dns_loss", "dns"),
    Kind("dns_slow", "dns"),
    Kind("busy_latency", "load", load_explainable=True, latency_only=True),
    Kind("busy_isp_hops", "load"),
    Kind("busy_speedtest", "load", load_explainable=True),  # a speed test fills the line on purpose (pengumon.speedtest)
    Kind("hop_deprioritized", "isp"),
    Kind("legacy_latency", None, load_explainable=True, latency_only=True),  # only from the schema v6 backfill of older incidents
    Kind("legacy_other", None),
    Kind("internet_outage", "internet"),  # public targets fail while no LAN target is configured: not attributable
    Kind("internet_loss", "internet"),
    Kind("server_outage", "internet", minor=True),  # a minority of the public servers fails, the others answer
    Kind("ipv6_outage", "internet", minor=True),  # the IPv6 public servers fail while IPv4 works
)

KINDS: Dict[str, Kind] = {k.name: k for k in _ROWS}

# Cause code -> cause category. The codes an incident or a diagnosis can carry.
CAUSE_CODES: Dict[str, str] = {
    "nominal": "unknown",
    "local_wifi_mesh_drop": "router",
    "local_switch_cable_fault": "router",
    "gateway_unreachable": "gateway",  # loss at the gateway's home-side address while the router answers
    "double_nat_congestion": "gateway",  # delay at the gateway (gateway_latency); older builds also raised it for its loss
    "access_line_drop": "line",  # loss from the provider's first hop on, the gateway answering: line or first router
    "dns_resolver_failure": "dns",
    "internet_backbone_transit_loss": "isp",
    "target_specific_outage": "internet",
    "unknown_outage": "unknown",
    "load_induced_latency": "load",
    "speed_test": "load",  # the delay a speed test causes (rules.apply_speedtest)
    "service_unavailable": "service",  # an app on this host stopped answering its health check (services/checker.py)
}
# Older builds recorded an isp_outage whose first provider hop still answered (the public targets timed out) as
# access_line_drop too. Its description, written by the classifier, says so in these words; such a row is read as the
# provider's network (isp), not the line. Stored rows keep their cause code.
LEGACY_BACKBONE_OUTAGE_TEXT = "but public internet traffic is timing out"

# The cause codes a webhook or ntfy alert can carry (`cause` in docs/webhooks.md): the ones of a fault, which opens a
# network incident. They are public: 1.x never renames or removes one without a deprecation (docs/compatibility.md), and
# tests/contracts/alerts.json lists them. The other codes of CAUSE_CODES are internal and never reach `cause`: "nominal"
# (a healthy diagnosis), "load_induced_latency" and "speed_test" (the "busy" verdicts, which are not incidents) and
# "service_unavailable" (an app check; its alerts are service_down and service_up, with `cause` null).
ALERT_CAUSES: Tuple[str, ...] = (
    "local_wifi_mesh_drop", "local_switch_cable_fault", "gateway_unreachable", "double_nat_congestion",
    "access_line_drop", "dns_resolver_failure", "internet_backbone_transit_loss", "target_specific_outage",
    "unknown_outage",
)

# What the classifier can diagnose. Fixed when this module loads: kinds that features register are not in it.
IncidentKind = Literal[tuple(KINDS)]
CauseCode = Literal[tuple(CAUSE_CODES)]

LOAD_EXPLAINABLE_KINDS: FrozenSet[str] = frozenset(k.name for k in _ROWS if k.load_explainable)
ISP_LINE_KINDS: FrozenSet[str] = frozenset(k.name for k in _ROWS if k.isp_line)
LATENCY_ONLY_KINDS: FrozenSet[str] = frozenset(k.name for k in _ROWS if k.latency_only)
MINOR_KINDS: FrozenSet[str] = frozenset(k.name for k in _ROWS if k.minor)


def register_kind(kind: Kind) -> None:
    """Adds a kind a feature raises incidents of. Registering the same row again is harmless."""
    existing = KINDS.get(kind.name)
    if existing is not None and existing != kind:
        raise ValueError(f"incident kind {kind.name!r} is already registered differently")
    KINDS[kind.name] = kind


def kinds_in_scope(scope: Scope) -> Tuple[str, ...]:
    """The registered kinds of one scope (the repository filters its network and service lists by these)."""
    return tuple(k.name for k in KINDS.values() if k.scope == scope)


def is_service_kind(kind: Optional[str]) -> bool:
    k = KINDS.get(kind or "")
    return k is not None and k.scope == "service"


def is_minor_kind(kind: Optional[str]) -> bool:
    """Whether an incident of this kind is a minor one (Kind.minor)."""
    return kind in MINOR_KINDS


def incident_cause(kind: Optional[str], cause_code: str, description: Optional[str] = None) -> str:
    """The cause category of an incident, from its kind where that says enough, from its cause code otherwise.
    `description`: the stored one, which tells an older isp_outage of the provider's network from one of the line
    (LEGACY_BACKBONE_OUTAGE_TEXT); without it such a row counts as the line."""
    k = KINDS.get(kind or "")
    code = cause_code
    if kind == "isp_outage" and code == "access_line_drop" and description and LEGACY_BACKBONE_OUTAGE_TEXT in description:
        return "isp"
    return (k.cause if k else None) or CAUSE_CODES.get(code, "unknown")
