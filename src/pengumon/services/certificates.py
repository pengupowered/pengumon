"""When the certificates of the checked HTTPS services run out, and which warnings about them were sent.

The checker hands over what each check saw (services/checker.py), then asks for a review once per round. The warnings belong
to the certificate, not to the service: one when its end is near and one when it has expired, each naming every service that
shows it, however many do and however often a server swaps it with another one. A warning that no channel would take is said
again a day later; one that a channel got as often as may be without answering counts as said there. What was said is stored (`meta`), so a restart does not repeat it. Nothing here opens an incident.

A handshake that fails because "a certificate has expired" does not say which one: the service's own, or the one of the CA
that signed it. What the service showed before tells them apart: one that is still valid cannot be the one."""

import hashlib
import json
import math
import ssl
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Optional, Sequence, Tuple

import httpx

from pengumon.services.repository_views import CertificatesRepository
from pengumon.services.settings import ServiceCheckConfig

DAY = 86400.0
WARN_SECONDS = 14 * DAY
# A certificate made for a short life (an own CA may renew them daily) is always near its end: warned in its last quarter.
WARN_SHARE = 0.25
META_KEY = "service_certificates"
AGAIN_SECONDS = DAY       # a warning no channel would take is said again after this
UNSEEN_SECONDS = 3600.0   # a warning that waits is dropped when no check saw its cause for this long (it was renewed)
KEEP_SECONDS = 90 * DAY   # how long a certificate nobody shows anymore is remembered
KEEP_REFUSED_SECONDS = 7 * DAY  # the same for a refusal, which has no certificate of its own: it may come again
KNOWN_PER_SERVICE = 4     # certificates remembered per service (a server may swap an old and a new one)
SAVE_SEEN_SECONDS = DAY / 2  # how exactly "last seen" is stored

EXPIRING, EXPIRED = "expiring", "expired"
REFUSALS = ("ca:", "refused:")  # how the keys of refusals begin; the others are certificates

# (services that show it, its key, when it expires or None, whether it has, whether it is the CA's (None: not known), called
# when a channel took the alert, called when one will not get it, called with a channel that never answered, the channels to
# leave out for that) -> whether it was accepted
Announce = Callable[[Sequence[ServiceCheckConfig], str, Optional[float], bool, Optional[bool], Callable[[], None],
                     Callable[[], None], Callable[[str], None], FrozenSet[str]], bool]


@dataclass(frozen=True)
class Certificate:
    """A certificate that passed verification: its validity, a fingerprint, and one of its issuer's name."""
    starts_at: float
    expires_at: float
    key: str = ""
    issuer: str = ""

    @property
    def warn_from(self) -> float:
        return self.expires_at - min(WARN_SECONDS, (self.expires_at - self.starts_at) * WARN_SHARE)


def _fingerprint(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:32]


def certificate_of(response: httpx.Response) -> Optional[Certificate]:
    """The certificate the server showed for this answer; None over plain HTTP."""
    stream = response.extensions.get("network_stream")
    tls = stream.get_extra_info("ssl_object") if stream is not None else None
    found = tls.getpeercert() if tls is not None else None
    if not found:
        return None
    try:
        return Certificate(ssl.cert_time_to_seconds(found["notBefore"]), ssl.cert_time_to_seconds(found["notAfter"]),
                           _fingerprint(tls.getpeercert(binary_form=True) or b""),
                           _fingerprint(repr(found.get("issuer")).encode()))
    except (KeyError, ValueError):
        return None


@dataclass
class _Known:
    """A certificate a service showed, and when it last did."""
    certificate: Certificate
    seen_at: float


@dataclass(frozen=True)
class _Finding:
    """What the last check of a service that reached it says about its certificate."""
    key: str                      # which certificate, or which refusal, a warning is about
    due: Optional[str]            # EXPIRING or EXPIRED: what there is to say; None: nothing
    expires_at: Optional[float]   # None: not known
    authority: Optional[bool] = False  # the expired one is the CA's; None: the CA's or the service's


@dataclass
class _Service:
    known: List[_Known] = field(default_factory=list)  # oldest first
    now: Optional[_Finding] = None                     # None: not checked since the start


@dataclass
class _Warning:
    """The last warning handed out about one certificate."""
    said: str
    last_seen: float                  # when a check last saw its cause
    taken: bool = False               # a channel took it
    again_at: Optional[float] = None  # no channel would: when to say it again
    unanswered: FrozenSet[str] = frozenset()  # channels that got it and never answered: they may have it


class CertificateWatch:
    def __init__(self, repository: CertificatesRepository, announce: Optional[Announce] = None,
                 pointless: Optional[Callable[[str], None]] = None):
        """`pointless(key)`: a warning that may still wait for its channel has lost its reason."""
        self._repository = repository
        self._announce = announce
        self._pointless = pointless
        self._services: Dict[str, _Service] = {}
        self._warnings: Dict[str, _Warning] = {}
        self._clock_now = 0.0   # the time of the last review, for a channel's answer that comes later
        self._loaded = False
        self._dirty = False

    # --- what was stored ---------------------------------------------------------------------------------------

    async def _load(self, now: float) -> None:
        if self._loaded:
            return
        text = await self._repository.get_meta(META_KEY)
        if self._loaded:  # (the checks run side by side: another one was faster)
            return
        self._loaded = True
        try:
            stored = json.loads(text or "{}")
            services = {sid: _Service([_Known(Certificate(**k["certificate"]), float(k["seen_at"])) for k in known])
                        for sid, known in stored.get("services", {}).items()}
            warnings = {key: _Warning(str(w["said"]), now, taken=bool(w.get("taken", True)), again_at=now,
                                      unanswered=frozenset(map(str, w.get("unanswered", ())))) for key, w in stored.get("warnings", {}).items()}
        except (ValueError, KeyError, TypeError, AttributeError):
            return  # unreadable: warned again at worst
        self._services, self._warnings = services, warnings

    async def _save(self) -> None:
        if not self._dirty:
            return
        self._dirty = False
        value = json.dumps({
            "services": {sid: [asdict(k) for k in s.known] for sid, s in self._services.items() if s.known},
            "warnings": {key: {"said": w.said, "taken": w.taken, "unanswered": sorted(w.unanswered)}
                         for key, w in self._warnings.items() if w.taken or w.unanswered}})
        try:
            await self._repository.set_meta(META_KEY, value)
        except Exception:
            self._dirty = True  # with the next round
            raise

    # --- the checks --------------------------------------------------------------------------------------------

    async def seen(self, service: ServiceCheckConfig, certificate: Optional[Certificate], expired: bool, now: float) -> None:
        """One check: the certificate it saw (None: no answer over TLS), or that one has `expired`, the service's or its
        CA's. Without either it says nothing new."""
        if certificate is None and not expired:
            return
        await self._load(now)
        state = self._services.setdefault(service.id, _Service())
        if certificate is not None:
            self._remember(state, certificate, now)
            # (a connection that was open before can outlive the certificate)
            due = EXPIRED if now >= certificate.expires_at else EXPIRING if now >= certificate.warn_from else None
            state.now = _Finding(certificate.key, due, certificate.expires_at)
        else:
            state.now = self._refused(service, state, now)

    def _remember(self, state: _Service, certificate: Certificate, now: float) -> None:
        old = next((k for k in state.known if k.certificate == certificate), None)
        if old is None or now // SAVE_SEEN_SECONDS != old.seen_at // SAVE_SEEN_SECONDS:  # (not a write per check)
            self._dirty = True
        if old is not None:
            state.known.remove(old)
        state.known.append(_Known(certificate, now))
        del state.known[:-KNOWN_PER_SERVICE]

    @staticmethod
    def _refused(service: ServiceCheckConfig, state: _Service, now: float) -> _Finding:
        """The handshake failed: a certificate has expired. The one the service showed until its end, or, when what it
        showed last is still valid, the CA's."""
        for known in reversed(state.known):
            end = known.certificate.expires_at
            if end <= now and known.seen_at >= end - DAY:
                return _Finding(known.certificate.key, EXPIRED, end)
        last = state.known[-1].certificate if state.known else None
        if last is not None and last.expires_at > now:
            return _Finding(f"ca:{last.issuer}", EXPIRED, None, authority=True)
        if last is not None:  # it ran out while the service could not be reached
            return _Finding(last.key, EXPIRED, last.expires_at)
        return _Finding(f"refused:{service.id}", EXPIRED, None, authority=None)

    # --- the warnings ------------------------------------------------------------------------------------------

    async def review(self, services: Iterable[ServiceCheckConfig], now: float) -> None:
        """After a round of checks: says what is new, once per certificate, and stores what a channel took."""
        self._clock_now = now
        if not self._loaded:
            return  # nothing was seen yet
        found: Dict[str, Tuple[_Finding, List[ServiceCheckConfig]]] = {}
        unknown: List[ServiceCheckConfig] = []  # refused, and never seen before: most likely for one and the same reason
        self._take_back(now)
        for service in services:
            state = self._services.get(service.id)
            if state is None or state.now is None or not service.notify:
                continue
            warning = self._warnings.get(state.now.key)
            if warning is not None:
                warning.last_seen = now
            if state.now.due is None:
                continue
            if state.now.authority is None:
                if self._to_say(state.now, now):
                    unknown.append(service)
                continue
            found.setdefault(state.now.key, (state.now, []))[1].append(service)
        for key, (finding, shown_by) in found.items():
            if self._to_say(finding, now):
                self._say([key], finding, shown_by, now)
        if unknown:
            first = self._services[unknown[0].id].now
            if first is not None:
                self._say([f"refused:{s.id}" for s in unknown], first, unknown, now)
        self._clean(now)
        await self._save()

    def _take_back(self, now: float) -> None:
        """What was said while the clock was wrong and far ahead: a certificate that is by its own dates more than a day
        away from it was not due, and its real warning must still come."""
        for state in self._services.values():
            for known in state.known:
                warning = self._warnings.get(known.certificate.key)
                if warning is None:
                    continue
                since = known.certificate.expires_at if warning.said == EXPIRED else known.certificate.warn_from
                if now < since - DAY:
                    self._drop(known.certificate.key)
        for key, warning in list(self._warnings.items()):
            if warning.last_seen > now + DAY:  # (a refusal, or a certificate nobody shows now)
                if key.startswith(REFUSALS):
                    self._drop(key)
                else:
                    warning.last_seen = now

    def _to_say(self, finding: _Finding, now: float) -> bool:
        old = self._warnings.get(finding.key)
        if old is None:
            return True
        if old.said == finding.due:
            return not old.taken and old.again_at is not None and not 0 < old.again_at - now <= AGAIN_SECONDS
        return finding.due == EXPIRED  # ("expires soon" is no news after "has expired")

    def _say(self, keys: List[str], finding: _Finding, services: List[ServiceCheckConfig], now: float) -> None:
        if self._announce is None or finding.due is None:
            return
        before = {key: self._warnings.get(key) for key in keys}
        # (what is said again leaves out the channels that never answered; "has expired" is new to them)
        silent = [old.unanswered if old is not None and old.said == finding.due else frozenset() for old in before.values()]
        without: FrozenSet[str] = frozenset.intersection(*silent)
        warnings = [_Warning(finding.due, now, unanswered=without) for _ in keys]

        def taken() -> None:
            for w in warnings:
                w.taken = self._dirty = True

        def lost() -> None:
            for w in warnings:
                w.again_at = self._clock_now + AGAIN_SECONDS

        def unanswered(channel: str) -> None:
            for w in warnings:
                w.unanswered |= {channel}
            self._dirty = True

        self._warnings.update(zip(keys, warnings))
        if not self._announce(services, keys[0], finding.expires_at, finding.due == EXPIRED, finding.authority, taken, lost,
                              unanswered, without):
            for key, old in before.items():  # there is no channel: asked again at the next round
                if old is None:
                    del self._warnings[key]
                else:
                    self._warnings[key] = old

    def _clean(self, now: float) -> None:
        for key, warning in list(self._warnings.items()):
            unseen = now - warning.last_seen
            if unseen > (KEEP_REFUSED_SECONDS if key.startswith(REFUSALS) else KEEP_SECONDS):
                self._drop(key)
            elif not warning.taken and unseen > UNSEEN_SECONDS:
                if warning.unanswered:  # it was said: only what still waits for another channel goes
                    warning.taken = self._dirty = True
                    if self._pointless is not None:
                        self._pointless(key)
                else:
                    self._drop(key)

    def _drop(self, key: str) -> None:
        warning = self._warnings.pop(key)
        if warning.taken or warning.unanswered:
            self._dirty = True
        if not warning.taken and self._pointless is not None:
            self._pointless(key)

    async def close(self) -> None:
        await self._save()

    async def forget(self, service_id: str, now: float) -> None:
        """The service was removed, or has another address: what was known is about another certificate."""
        await self._load(now)
        state = self._services.pop(service_id, None)
        if state is None:
            return
        self._dirty = True
        keys = {k.certificate.key for k in state.known} | ({state.now.key} if state.now is not None else set())
        others = {k.certificate.key for s in self._services.values() for k in s.known}
        others |= {s.now.key for s in self._services.values() if s.now is not None}
        for key in (keys - others) & set(self._warnings):
            self._drop(key)
        await self._save()

    def summary(self, service_id: str, now: float) -> Optional[Dict[str, Any]]:
        """`certificate` of GET /api/services: None until one was seen."""
        state = self._services.get(service_id)
        if state is None or state.now is None:
            return None
        finding = state.now
        last = state.known[-1].certificate if state.known else None
        near = finding.due != EXPIRED and last is not None and now >= last.warn_from
        days = None if finding.expires_at is None else max(0, math.floor((finding.expires_at - now) / DAY))
        return {"status": EXPIRED if finding.due == EXPIRED else EXPIRING if near else "ok",
                "expires_at": finding.expires_at, "days_left": days, "authority": finding.authority}
