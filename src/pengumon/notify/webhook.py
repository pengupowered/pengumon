"""Webhook delivery of alerts: the same events ntfy gets, as JSON (Pengumon's own payload), Slack or Discord.

The Notifier (notify/notifier.py) decides what is announced (quiet rules, rate limits, dedup) and hands each alert to every
channel; this module builds the request body for a webhook and sends it. The URL comes from the owner's config, so it
is trusted, but only http(s) is spoken and a redirect is followed only within the same host. Header values and URLs
(a webhook id in the path or a token in the query is a secret) are never logged: a failure is logged as the webhook's
name and a short reason.
"""

import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Callable, Dict, FrozenSet, List, Optional, Sequence
from urllib.parse import urljoin, urlsplit

import httpx

from pengumon.drivers.http import CappedBody, total_deadline
from pengumon.notify.settings import WebhookConfig

if TYPE_CHECKING:
    from pengumon.clients.seen import Sighting

logger = logging.getLogger("pengumon.notify")

PAYLOAD_VERSION = 1
DISCORD_LIMIT = 2000  # characters in a Discord message's content
MAX_REDIRECTS = 3
RETRY_DELAY_SECONDS = 2.0
ANSWER_MAX_BYTES = 16 * 1024  # a webhook's answer is not used; read this far, decoded, and no further


class Unsure(str):
    """The reason of a failure that leaves open whether the alert was taken: the whole request went out and no answer came,
    or a gateway in front of the server gave up waiting for it. Sending it again may deliver it twice."""


_GATEWAY_GAVE_UP = (504, 524)


def failure_words(error: Exception) -> str:
    """Why a delivery failed, in plain words (the Alerts dialog shows it): no class names, and never the URL, which
    httpx puts into its messages."""
    status = getattr(getattr(error, "response", None), "status_code", None)
    if status:
        return status_words(status)
    if isinstance(error, (httpx.ReadTimeout, TimeoutError)):  # (TimeoutError: the deadline of the whole exchange)
        return Unsure("timed out")
    if isinstance(error, httpx.TimeoutException):
        return "timed out"
    if isinstance(error, (httpx.ReadError, httpx.RemoteProtocolError)):  # the server closed it without an answer
        return Unsure("the connection failed")
    if isinstance(error, httpx.ConnectError):
        return "could not connect"
    return "the connection failed"


def status_words(status: int) -> str:
    words = f"the server answered {status}"
    return Unsure(words) if status in _GATEWAY_GAVE_UP else words


@dataclass
class Alert:
    """One announcement, with everything any channel shows. `event`: incident_started, incident_resolved,
    service_down, service_up, certificate_expiring, certificate_expired, path_changed, speed_slow, device_new or test. `priority` and `tags` are ntfy's. `page` is the part of the
    dashboard the link should open ("#live": Path health), added to the configured public URL."""
    event: str
    severity: str  # info, warning or critical
    title: str
    message: str
    priority: str = "default"
    tags: str = ""
    incident_id: Optional[int] = None
    cause: Optional[str] = None
    started_at: Optional[float] = None  # epoch seconds
    ended_at: Optional[float] = None
    duration_seconds: Optional[float] = None
    load_pct: Optional[float] = None
    service_id: Optional[str] = None
    service_ids: Optional[List[str]] = None  # certificate_expiring, certificate_expired: every app that shows it
    page: Optional[str] = None
    outage_id: Optional[int] = None  # the outage a network incident alert is about (incidents.outages), with `drops`
    drops: Optional[int] = None      # how many incidents the outage joined so far
    devices: Optional[List[Dict[str, Any]]] = None  # device_new: the devices, as docs/webhooks.md lists them
    expires_at: Optional[float] = None  # certificate_expiring, certificate_expired: when it runs out, epoch seconds
    # For the outbox (outbox.py), in no message:
    subject: Optional[str] = None  # what it is about ("incident:7"): a newer alert replaces a waiting one on the subject
    rank: Optional[str] = None     # the severity quiet hours judge it by; None: they never hold it
    missed: Optional["Alert"] = None  # incident_resolved: what a channel that never took the start is sent instead
    sightings: Sequence["Sighting"] = ()  # device_new: the devices themselves, to write the text again
    on_taken: Optional[Callable[[], None]] = None  # called when a channel took it
    on_lost: Optional[Callable[[], None]] = None   # called when a channel will not get it
    on_unanswered: Optional[Callable[[str], None]] = None  # called with the channel that never answered: it may have it
    muted: FrozenSet[str] = frozenset()  # incident_started: the channels the repeat window keeps it (and its end) from
    only: Optional[FrozenSet[str]] = None  # the channels it is for; None: all
    window_at: Optional[float] = None    # incident_started: when the repeat window of the others begins, if they take it
    end_unknown: bool = False            # incident_started: nobody will say when it ended


def alert_link(alert: Alert, public_url: Optional[str]) -> Optional[str]:
    """The dashboard link of an alert: the public URL, with the alert's page when it names one."""
    if not public_url:
        return None
    return public_url.rstrip("/") + "/" + alert.page if alert.page else public_url


def iso(epoch: Optional[float]) -> Optional[str]:
    if epoch is None:
        return None
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def json_payload(alert: Alert, link: Optional[str]) -> dict:
    """The stable payload of format `json` (documented in docs/webhooks.md; new fields may be added, never changed)."""
    return {
        "version": PAYLOAD_VERSION,
        "source": "pengumon",
        "event": alert.event,
        "severity": alert.severity,
        "title": alert.title,
        "message": alert.message,
        "incident_id": alert.incident_id,
        "outage_id": alert.outage_id,
        "drops": alert.drops,
        "cause": alert.cause,
        "service_id": alert.service_id,
        "started_at": iso(alert.started_at),
        "ended_at": iso(alert.ended_at),
        "duration_seconds": alert.duration_seconds,
        "load_pct": alert.load_pct,
        "devices": alert.devices,
        "expires_at": iso(alert.expires_at),
        "service_ids": alert.service_ids,
        "link": link,
    }


def _slack_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def slack_payload(alert: Alert, link: Optional[str]) -> dict:
    text = f"*{_slack_escape(alert.title)}*\n{_slack_escape(alert.message)}"
    if link:
        text += f"\n<{link}|Open the dashboard>"
    return {"text": text}


_DISCORD_MARKDOWN = re.compile(r"([\\*_~`|>\[\]()#<])")


def discord_escape(text: str) -> str:
    """`text` with Discord's markdown switched off (a backslash before each of its characters): a device chooses its
    own name, and a name such as "[text](http://...)" would otherwise become a link in the message."""
    return _DISCORD_MARKDOWN.sub(r"\\\1", text)


def discord_payload(alert: Alert, link: Optional[str]) -> dict:
    tail = f"\n{link}" if link else ""
    message = discord_escape(alert.message) if alert.event == "device_new" else alert.message  # (device-supplied text)
    head = f"**{alert.title}**\n{message}"
    # allowed_mentions: nothing in a message (a service name, a description) can ping @everyone
    return {"content": _truncate(head, DISCORD_LIMIT - len(tail)) + tail, "allowed_mentions": {"parse": []}}


_BUILDERS = {"json": json_payload, "slack": slack_payload, "discord": discord_payload}


class WebhookSender:
    """One configured webhook, with its header values resolved (secrets looked up by the Notifier's factory)."""

    def __init__(self, config: WebhookConfig, headers: Dict[str, str], public_url: Optional[str] = None,
                 retry_delay: float = RETRY_DELAY_SECONDS):
        self.config = config
        self.name = config.name or "webhook"
        self.format = config.format
        self.host = urlsplit(config.url).hostname or ""  # the only part of the URL that is shown anywhere
        self._headers = headers
        self._public_url = public_url
        self._retry_delay = retry_delay

    def payload(self, alert: Alert) -> dict:
        return _BUILDERS[self.format](alert, alert_link(alert, self._public_url))

    async def send(self, client: httpx.AsyncClient, alert: Alert) -> Optional[str]:
        """Posts the alert; one retry when it could not connect, or after a 429 or a 5xx
        (an alert that may have arrived is the outbox's to send again, later and not often). Returns None when it was
        delivered, else a short reason (also logged). Never raises."""
        body = self.payload(alert)
        reason = "not sent"
        for attempt in (1, 2):
            reason = await self._post(client, body)
            if reason is None:
                return None
            if attempt == 1 and self._transient(reason):
                await asyncio.sleep(self._retry_delay)
                continue
            break
        logger.warning(f"Webhook {self.name} not delivered: {reason}")
        return reason

    @staticmethod
    def _transient(reason: str) -> bool:
        if isinstance(reason, Unsure):
            return False
        if reason.startswith("the server answered "):
            code = int(reason[20:23])
            return code == 429 or code >= 500
        return not reason.startswith("refused")

    async def _post(self, client: httpx.AsyncClient, body: dict) -> Optional[str]:
        url = self.config.url
        headers = {**self._headers, "Accept-Encoding": "identity"}  # (the answer is not used: asked for as it is)
        try:
            for _ in range(MAX_REDIRECTS + 1):
                # (httpx's timeouts are per read: the whole exchange has a deadline of its own)
                async with asyncio.timeout(total_deadline(self.config.timeout_seconds)):
                    async with client.stream("POST", url, json=body, headers=headers, follow_redirects=False,
                                             timeout=self.config.timeout_seconds) as response:
                        await CappedBody(response, ANSWER_MAX_BYTES).read()  # bounded, decoded only that far
                        status, location = response.status_code, response.headers.get("location", "")
                if status not in (301, 302, 303, 307, 308):
                    break
                target = urljoin(url, location)
                if not self._same_host(target):
                    return "refused: redirect to another host"
                if urlsplit(url).scheme == "https" and urlsplit(target).scheme != "https":
                    return "refused: redirect to plain HTTP"  # the header secrets would go out in clear
                url = target
            else:
                return "refused: too many redirects"
            if status >= 400:
                return status_words(status)
            return None
        except Exception as e:  # httpx messages can hold the URL, so only these words are kept
            return failure_words(e)

    def _same_host(self, target: str) -> bool:
        """Same host name and port as the configured URL (the scheme is checked separately: http to https on the same
        host and port is followed, since the port then stays the one written in the URL; https to http never is)."""
        a, b = urlsplit(self.config.url), urlsplit(target)
        return b.scheme in ("http", "https") and (b.hostname or "").lower() == (a.hostname or "").lower() \
            and b.port == a.port
