"""The texts of the alerts: what each announcement says, built from the incident, the outage or the service it is about.

The Notifier (notifier.py) decides whether and when an alert goes out and calls these when its time has come; nothing
here sends or schedules anything."""

import dataclasses
from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Optional, Sequence

from pengumon.clients.keys import mac_suffix
from pengumon.incidents.model import Incident
from pengumon.incidents.outages import drop_of, place_of
from pengumon.notify.policy import AlertPolicy, Timing
from pengumon.notify.webhook import Alert, iso

if TYPE_CHECKING:
    from pengumon.clients.seen import Sighting


def duration_text(seconds: Optional[float]) -> str:
    seconds = seconds or 0
    if seconds < 90:
        return f"{seconds:.0f} s"
    return f"{seconds / 60:.1f} min"


def ongoing_title(policy: AlertPolicy, title: str, timing: Timing, since: float) -> str:
    """An alert that quiet hours held says since when it has been going on."""
    if not timing.held:
        return title
    return title.replace("Pengumon: ", f"Pengumon: Ongoing since {policy.clock_text(since)}: ", 1)


def late(policy: AlertPolicy, alert: Alert, created: float, now: float) -> Alert:
    """An alert sent long after it was written: what still goes on says since when, and the text says why it is late."""
    title = alert.title
    if alert.event in ("incident_started", "service_down") and not alert.end_unknown and alert.started_at is not None \
            and not title.startswith("Pengumon: Ongoing since "):
        title = title.replace("Pengumon: ", f"Pengumon: Ongoing since {policy.clock_text(alert.started_at)}: ", 1)
    return dataclasses.replace(alert, title=title, message=f"{alert.message}\nSent late: written "
                               f"{policy.day_clock_text(created, now)}, when this channel could not be reached.")


def with_left_out(alert: Alert, count: int) -> Alert:
    """The first alert that arrives after others had to be dropped (too many or too old) says how many."""
    others = "1 older alert was" if count == 1 else f"{count} older alerts were"
    return dataclasses.replace(alert, message=f"{alert.message}\n{others} left out: this channel could not be reached for too long.")


def span_text(policy: AlertPolicy, start: float, end: float) -> str:
    """"08:35-08:43", or "4 May 23:50-5 May 00:10" when it ended on another day."""
    first, last = policy.clock_text(start), policy.day_clock_text(end, start)
    return f"{first}-{last}" if policy.clock_text(end) == last else f"{policy.day_clock_text(start, end)}-{last}"


_PLACE_WORDS = {"router": "router or Wi-Fi", "gateway": "modem", "line": "line", "isp": "provider",
                "internet": "internet servers", "dns": "name lookups"}


def missed(policy: AlertPolicy, resolved: Alert, place: str, down: bool, worst: str) -> Alert:
    """`resolved` for a channel that never heard of the start: one message with what happened, from when to when.
    `down`: it was critical at some time (the line was down), else it was slow or lossy.
    `worst`: its highest severity, which the severity filter judges it by."""
    what = "was down" if down else "had trouble"
    start, end = resolved.started_at, resolved.ended_at
    if start is None or end is None:
        when = "for a while"
    else:
        when = span_text(policy, start, end)
    where = f", {_PLACE_WORDS[place]}" if place in _PLACE_WORDS else ""
    return dataclasses.replace(resolved, title=f"Pengumon: your connection {what} {when}{where}", missed=None, rank=worst,
                               message=f"{resolved.message}\nIt is over. No alert could be sent here while it lasted.")


def _subject(incident: Incident) -> Optional[str]:
    return f"incident:{incident.id}" if incident.id is not None else None


def _alone(incident: Incident) -> Dict[str, Any]:
    """The outage fields of an alert about an incident that is its own outage (grouping off)."""
    return {"outage_id": incident.id, "drops": 1} if drop_of(incident) is not None else {}


def incident_started(policy: AlertPolicy, incident: Incident, timing: Timing) -> Alert:
    load = f"\nLine load: {incident.load_pct:.0f}%" if incident.load_pct is not None else ""
    return Alert(
        event="incident_started", severity=incident.severity,
        title=ongoing_title(policy, f"Pengumon: {incident.title}", timing, incident.start_time),
        message=f"Cause: {incident.title}\n{incident.description}{load}",
        priority="high" if incident.severity == "critical" else "default",
        tags="rotating_light",
        incident_id=incident.id, cause=incident.cause_code, started_at=incident.start_time,
        load_pct=incident.load_pct, subject=_subject(incident), rank=incident.severity, **_alone(incident),
    )


def outage_started(policy: AlertPolicy, first: Incident, severity: str, drops: int, timing: Timing,
                   outage_id: int) -> Alert:
    load = f"\nLine load: {first.load_pct:.0f}%" if first.load_pct is not None else ""
    more = f"\nDrops so far: {drops}" if drops > 1 else ""
    return Alert(
        event="incident_started", severity=severity,
        title=ongoing_title(policy, f"Pengumon: {first.title}", timing, first.start_time),
        message=f"Cause: {first.title}\n{first.description}{load}{more}",
        priority="high" if severity == "critical" else "default",
        tags="rotating_light",
        incident_id=first.id, cause=first.cause_code, started_at=first.start_time, load_pct=first.load_pct,
        outage_id=outage_id, drops=drops, subject=f"incident:{outage_id}", rank=severity,
    )


def incident_resolved(policy: AlertPolicy, incident: Incident, worst: str) -> Alert:
    """`worst`: the highest severity it had while it was open (its cause and severity are judged again at its end)."""
    load = f"\nPeak line load: {incident.load_pct:.0f}%" if incident.load_pct is not None else ""
    alert = Alert(
        event="incident_resolved", severity="info",
        title=f"Pengumon: resolved, {incident.title}",
        message=f"Cause: {incident.title}\nDuration: {duration_text(incident.duration_seconds)}{load}",
        priority="default",
        tags="white_check_mark",
        incident_id=incident.id, cause=incident.cause_code, started_at=incident.start_time,
        ended_at=incident.end_time, duration_seconds=incident.duration_seconds, load_pct=incident.load_pct,
        subject=_subject(incident), rank=incident.severity, **_alone(incident),
    )
    alert.missed = missed(policy, alert, place_of(incident), worst == "critical", worst)
    return alert


def outage_resolved(policy: AlertPolicy, summary: Dict[str, Any], outage_id: int, load_pct: Optional[float],
                    severity: str, place: str) -> Alert:
    """`summary` is OutageBuilder.summary: the span, the drops and the downtime of the whole outage. `severity`: its
    worst, which quiet hours judge the alert by. `place`: where its main drop was."""
    span = f"{span_text(policy, summary['start_time'], summary['end_time'])} ({duration_text(summary['duration_seconds'])})"
    lines = [f"Cause: {summary['title']}", f"Span: {span}"]
    if summary["drops"] > 1:
        lines.append(f"Drops: {summary['drops']} ({summary['critical_drops']} critical)")
        lines.append(f"Down: {duration_text(summary['down_seconds'])}")
    if summary["likely_maintenance"]:
        lines.append("Likely maintenance (a guess from the hour: provider hops, in the maintenance hours). "
                     "The downtime counts in full.")
    if load_pct is not None:
        lines.append(f"Peak line load: {load_pct:.0f}%")
    alert = Alert(
        event="incident_resolved", severity="info",
        title=f"Pengumon: resolved, {summary['title']}",
        message="\n".join(lines),
        priority="default",
        tags="white_check_mark",
        incident_id=outage_id, cause=summary["cause_code"], started_at=summary["start_time"],
        ended_at=summary["end_time"], duration_seconds=summary["duration_seconds"], load_pct=load_pct,
        outage_id=outage_id, drops=summary["drops"], subject=f"incident:{outage_id}", rank=severity,
    )
    alert.missed = missed(policy, alert, place, summary["critical_drops"] > 0, severity)
    return alert


def service_down(policy: AlertPolicy, service, error, timing: Timing, created: float, seconds_down: float,
                 down_for: float) -> Alert:
    return Alert(
        event="service_down", severity="warning",
        title=ongoing_title(policy, f"Pengumon: {service.name} not responding", timing, created - seconds_down),
        message=f"{service.name} not responding: {error.message}\nDown for {duration_text(down_for)}",
        priority="default",
        tags="warning",
        started_at=created - seconds_down, duration_seconds=down_for, service_id=service.id,
        subject=f"service:{service.id}", rank="warning",
    )


def service_up(service, seconds_down: float, now: float) -> Alert:
    return Alert(
        event="service_up", severity="info",
        title=f"Pengumon: {service.name} is back",
        message=f"{service.name} is responding again after {duration_text(seconds_down)}",
        priority="default",
        tags="white_check_mark",
        started_at=now - seconds_down, ended_at=now, duration_seconds=seconds_down, service_id=service.id,
        subject=f"service:{service.id}", rank="info",
    )


def _names(services: Sequence[Any]) -> str:
    """"App A", "App A and App B", "App A and 11 other apps"."""
    first = services[0].name
    if len(services) == 1:
        return first
    return f"{first} and {services[1].name}" if len(services) == 2 else f"{first} and {len(services) - 1} other apps"


def certificate(policy: AlertPolicy, services: Sequence[Any], key: str, expires_at: Optional[float], expired: bool,
                authority: Optional[bool], now: float) -> Alert:
    """One certificate that `services` show is near its end, or has `expired` (`expires_at` None: when is not known).
    `authority`: it is the one of the CA that signed theirs; None: theirs or the CA's, which is not known."""
    names = _names(services)
    day = policy.day_text(expires_at) if expires_at is not None else None
    since = f" on {day}" if day else ""
    listed = "\nApps: " + ", ".join(s.name for s in services) if len(services) > 2 else ""
    shared = dict(severity="warning", priority="default", tags="lock", expires_at=expires_at, service_id=services[0].id,
                  service_ids=[s.id for s in services], subject=f"certificate:{key}", rank="warning")
    if not expired:
        days = max(0, int((expires_at - now) // 86400))
        left = "in less than a day" if days == 0 else "in 1 day" if days == 1 else f"in {days} days"
        return Alert(event="certificate_expiring", title=f"Pengumon: the certificate of {names} expires {left}",
                     message=f"The certificate of {names} is valid until {day}. Renew it before then.{listed}", **shared)
    if authority:
        title = f"Pengumon: the CA certificate behind {names} has expired"
        text = (f"The certificate of the authority (CA) that signed the one of {names} expired{since}. Browsers and apps "
                "refuse what it signed until it is renewed.")
    elif authority is None:
        title = f"Pengumon: the certificate of {names} is refused as expired"
        text = f"The certificate of {names}, or the one of the authority (CA) that signed it, has expired."
    else:
        title = f"Pengumon: the certificate of {names} has expired"
        text = f"The certificate of {names} expired{since}. Browsers and apps refuse it until it is renewed."
    return Alert(event="certificate_expired", title=title, message=text + listed, **shared)


def path_changed(changes: Sequence[str], created: float) -> Alert:
    lines = list(changes[:6]) + ([f"...and {len(changes) - 6} more"] if len(changes) > 6 else [])
    return Alert(
        event="path_changed", severity="info",
        title="Pengumon: your network path changed",
        message="\n".join(lines) + "\nReview it on Path health (Your path changed · Review).",
        priority="default",
        tags="world_map",
        started_at=created,
        page="#live", subject="path_changed", rank="info",
    )


def speed_slow(down_mbps: Optional[float], up_mbps: Optional[float], plan_down: Optional[float],
               plan_up: Optional[float], alert_pct: float, measured_by: Optional[str], note: Optional[str],
               created: float) -> Alert:
    def line(label: str, value: Optional[float], plan: Optional[float]) -> Optional[str]:
        if value is None or not plan:
            return None
        share = value / plan * 100.0
        return f"{label}: {value:.0f} of {plan:.0f} Mbps ({share:.0f} %)" + (" - under the alert level" if share < alert_pct else "")

    lines = [x for x in (line("Download", down_mbps, plan_down), line("Upload", up_mbps, plan_up)) if x]
    if measured_by == "router":
        lines.append("Measured by your router: what the line carried during the test.")
    elif measured_by == "test":
        lines.append("Measured by the test alone (one server; your router gave no reading of the line).")
    if note:
        lines.append(note)
    return Alert(
        event="speed_slow", severity="info",
        title="Pengumon: your line measured slow",
        message="\n".join(lines) + f"\nThe alert level is {alert_pct:.0f} % of your plan speed.",
        priority="default",
        tags="turtle",
        started_at=created, subject="speed_slow", rank="info",
    )


def _device_name(s: "Sighting", names: Mapping[str, str]) -> Optional[str]:
    """The name given in Pengumon, else the router's (full details only)."""
    c = s.client
    return names.get(c.mac or "") or (c.label_parts[0] if c.label_parts else None)


def _last4(s: "Sighting") -> str:
    """The last four digits of the address: from the MAC, or kept (a sighting rebuilt from the stored row has no MAC)."""
    return s.suffix or mac_suffix(s.client.mac)


def _device_block(policy: AlertPolicy, s: "Sighting", full: bool, names: Mapping[str, str], now: float,
                  digest: bool) -> str:
    """One device's lines. `digest`: the first line ends with the time it was seen, and First seen is only there for a
    device that came back (it differs from that time)."""
    c, last4 = s.client, _last4(s)
    full = full and not s.stored
    first = f"First seen {policy.day_clock_text(s.first_seen, now)}"
    if s.returning:
        first += f" · back at {policy.clock_text(s.seen_at)}"
    if full:
        name = _device_name(s, names)
        who = name or f"{c.vendor or 'Device'} (…{last4})"
        head = f"{who} · {c.vendor}" if name and c.vendor else who
        lines = [head]
        if c.mac:
            lines.append(c.mac + (" (private address)" if s.private else ""))
        where = [p for p in (f"IP {c.ip}" if c.ip else None,
                             c.band or ("Wired" if c.connection == "wired" else None)) if p]
        if where:
            lines.append(" · ".join(where))
        if s.node_label:
            lines.append(f"Node: {s.node_label}")
    else:
        lines = [(f"{c.vendor} device" if c.vendor else "Device") + (f" (…{last4})" if last4 else "")]
        if s.stored:
            lines.append("(Details are not available after a restart.)")
    if digest:
        lines[0] += f", {policy.clock_text(s.seen_at)}"
        if s.returning:
            lines.append(f"First seen {policy.day_clock_text(s.first_seen, now)}")
    else:
        lines.append(first)
    return "\n".join(lines)


def _device_item(s: "Sighting", full: bool, names: Mapping[str, str]) -> Dict[str, Any]:
    c = s.client
    full = full and not s.stored
    return {
        "name": _device_name(s, names) if full else None,
        "maker": c.vendor,
        "mac": c.mac if full else None,
        "mac_suffix": _last4(s),
        "ip": c.ip if full else None,
        "band": (c.band or ("wired" if c.connection == "wired" else None)) if full else None,
        "node": s.node_label if full else None,
        "private_address": s.private,
        "first_seen": iso(s.first_seen),
        "seen_at": iso(s.seen_at),
        "returning": s.returning,
    }


def devices_new(policy: AlertPolicy, sightings: Sequence["Sighting"], full: bool, names: Mapping[str, str],
                timing: Timing, now: float) -> Alert:
    """New devices (clients/seen.py): `full` carries name, MAC, IP, band and node, otherwise only the maker and the last
    four digits of the address. Several devices are one message, a block each."""
    n = len(sightings)
    if timing.held:
        quiet = policy.quiet
        title = (f"Pengumon: while quiet hours were on ({quiet.start}\u2013{quiet.end}): "
                 f"{n} new device{'s' if n > 1 else ''} joined")
    else:
        title = "Pengumon: new device on your network" if n == 1 else f"Pengumon: {n} new devices on your network"
    blocks: List[str] = [_device_block(policy, s, full, names, now, digest=n > 1) for s in sightings]
    return Alert(
        event="device_new", severity="info", title=title, message="\n\n".join(blocks), priority="default",
        tags="new", started_at=min(s.seen_at for s in sightings), page="#new-devices",
        devices=[_device_item(s, full, names) for s in sightings],
        subject="device_new", rank="info" if policy.new_devices.follow_quiet_hours else None, sightings=tuple(sightings),
    )

