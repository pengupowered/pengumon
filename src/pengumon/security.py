"""Request guards for Pengumon: the shared homeguard guards plus this app's profile.

The guards themselves (Host allow-list, Origin/CSRF check, access token and session cookie, body caps, login
throttle, rate limits, websocket checks, security headers) live in the vendored `homeguard` package; edit them
upstream, not here. This module declares what is specific to Pengumon and re-exports the names the rest of the
app imports.
"""

import functools
import html
import ipaddress
import os
from types import SimpleNamespace
from typing import Optional

from fastapi import HTTPException, Request

from pengumon import paths
from pengumon._vendor.homeguard.security import (
    AppProfile,
    CacheRule,
    FileSessionStore,
    LoginThrottle,
    READER_REFUSED,
    ViewerPolicy,
    can_edit,
    check_token_hash,
    client_key,
    confirm_token,
    hash_token,
    host_allowed,
    origin_allowed,
    read_token_digest,
    reset_rate_limits,
    session_status,
)
from pengumon._vendor.homeguard.security import SecurityConfig as _BaseConfig
from pengumon._vendor.homeguard.security import SecurityMiddleware as _BaseMiddleware
from pengumon._vendor.homeguard.security import rate_limit as _rate_limit
from pengumon.observability import get_logger
from pengumon.observability.telemetry import api_rate_limited

_log = get_logger("pengumon.security")


def require_editor(request: Request, detail: str) -> None:
    """For a route that only someone who may change settings can use (a backup, the storage figures, a kept version).
    The viewer policy's deny list is the first check and the middleware answers it; this is the second, and answers the
    same way, whichever route: 401 `detail` for a viewer, who would get in by signing in with the password, and 403 for
    the read token, which can never do it. (The dashboard goes to its sign-in page only on the middleware's 401, which
    carries a WWW-Authenticate header; this one has none, so a stray call does not move the page.)"""
    if can_edit(request):
        return
    if (request.scope.get("homeguard") or {}).get("auth") == "reader":
        raise HTTPException(status_code=403, detail=READER_REFUSED)
    raise HTTPException(status_code=401, detail=detail)


TRUSTED_PROXIES_ENV = "PENGUMON_TRUSTED_PROXIES"


@functools.lru_cache(maxsize=8)
def _proxies(value: str) -> tuple:
    """The networks PENGUMON_TRUSTED_PROXIES names, as uvicorn reads them (main.proxy_options): what is neither an
    address nor a network names nothing."""
    networks = []
    for item in value.split(","):
        try:
            networks.append(ipaddress.ip_network(item.strip()))
        except ValueError:
            pass
    return tuple(networks)


def fair_share_key(host: Optional[str]) -> Optional[str]:
    """What one client's share of the connections is counted under: `client_key` (an IPv6 client by its /64). None for a
    reverse proxy named in PENGUMON_TRUSTED_PROXIES, whose one address stands for many clients, and for a client without
    an address: neither is held to a share."""
    if not host:
        return None
    try:
        ip = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return client_key(host)
    if any(ip in network for network in _proxies(os.environ.get(TRUSTED_PROXIES_ENV, ""))):
        return None
    return client_key(host)


def rate_limit(name: str, calls: int, per_seconds: float):
    """homeguard's rate limit as a FastAPI dependency, that counts each refusal (by bucket name: never by client).
    Clients are counted by `client_key`: an IPv6 client by its /64, so rotating addresses inside one gets no new bucket
    (homeguard's own limit counts the raw address; it only reads `request.client.host`, so it gets that key as the host.
    Move this upstream into homeguard's rate_limit when it is next vendored)."""
    inner = _rate_limit(name, calls, per_seconds)

    async def dependency(request: Request):
        try:
            await inner(SimpleNamespace(client=SimpleNamespace(host=client_key(request.client.host if request.client else None))))
        except HTTPException as e:
            if e.status_code == 429:
                api_rate_limited.add(1, {"bucket": name})
                _log.debug("Request refused by a rate limit", bucket=name, limit=f"{calls}/{per_seconds:g}s")
            raise

    return dependency


__all__ = ["CSP", "PROFILE", "PUBLIC_PATHS", "SESSION_COOKIE", "SESSIONS_PATH", "TRUSTED_PROXIES_ENV", "VIEWER_POLICY", "FileSessionStore",
           "LoginThrottle", "SecurityConfig", "SecurityMiddleware", "can_edit", "check_token_hash", "confirm_token",
           "fair_share_key", "hash_token", "host_allowed", "origin_allowed", "rate_limit", "read_token_digest", "require_editor", "reset_rate_limits",
           "session_cookie", "session_status"]

# Kept in one place. No inline scripts or handlers anywhere (the dashboard delegates events), so script-src
# stays strict; 'self' in connect-src covers the same-origin websocket in current browsers. The dashboard has
# no <object>, <base> or cross-origin forms, so those are shut off as well.
CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "font-src 'self'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'self'"
)

# Open even when a token is configured: container health check, the login page and its icon (and /static/).
PUBLIC_PATHS = ("/api/health", "/login", "/favicon.ico")

# Viewing without the password (Settings > Sign-in: access.allow_viewers, or PENGUMON_VIEW_WITHOUT_TOKEN=1; off by
# default; only with a password, pengumon.access): someone without the token may see the
# dashboard (the page, every GET of the API, /metrics and the live socket, which is receive-only for them) but change
# nothing: every POST/PUT/DELETE/PATCH needs the token, and so do the reads below, which give away more than the
# dashboard shows (the path and the settings as files to import elsewhere, a backup of the whole database; anything under a device's credentials). Client names, IP and
# MAC addresses are masked for viewers in the clients API itself (clients/privacy.py privacy_mode).
# The same policy says what the read token (Settings > Sign-in, pengumon.access) may do, whether or not viewing is on:
# what a viewer may, plus POST /mcp (the read-only MCP endpoint is a POST). It is never `can_edit`, so it sees what a
# viewer sees (client details masked).
VIEWER_POLICY = ViewerPolicy(
    allow=("/", "/api/**", "/metrics"),
    deny=("/api/path/export", "/api/settings/export", "/api/backup", "/api/storage", "/api/devices/*/credentials",
          "/api/devices/*/credentials/**"),
    websockets=("/ws",),
    reader_post=("/mcp", "/mcp/"),
)

PROFILE = AppProfile(
    slug="pengumon",
    title="Pengumon",
    env_prefix="PENGUMON",
    cookie_name="pg_session",
    session_purpose="pg-session-v1",  # part of the cookie's signing key: changing it signs every browser out
    csp=CSP,
    public_paths=PUBLIC_PATHS,
    referrer_policy="strict-origin-when-cross-origin",
    # Logged when the middleware is built, at the very start: before the password set on the Settings page is read
    # (pengumon.access logs the rule in force once the start is done).
    no_token_warning="PENGUMON_ACCESS_TOKEN is not set: the sign-in follows Settings > Sign-in (logged once the start is done)",
    cache_rules=(
        # content-addressed: the tree hash is part of the path, so the bytes behind it never change.
        # Errors are never cached: a 404 for an old hash must not outlive a rollback.
        CacheRule("/static/v/", "public, max-age=31536000, immutable", "no-store"),
    ),
    # Old ?v= URLs on /static/ are cached by the app's VersionedStaticFiles, so no other cache rules here.
    viewer_policy=VIEWER_POLICY,
)

SESSION_COOKIE = PROFILE.cookie_name

# "Sign out everywhere" (POST /logout?everywhere=1) is remembered here, next to secrets.json in the data directory
# (pengumon.paths): one time, after which earlier sign-ins are refused (homeguard's FileSessionStore).
SESSIONS_PATH = paths.sessions_path()


class SecurityConfig(_BaseConfig):
    PROFILE = PROFILE


def session_cookie(cfg: _BaseConfig) -> str:
    """A Set-Cookie value that signs a browser in with the current token, as homeguard's POST /login sets it (the same
    attributes: HttpOnly, SameSite=Strict, the maximum age, Secure with cookie_secure). For the browser that has just
    set the password (pengumon.access): it must not be locked out by its own choice."""
    return (f"{cfg.PROFILE.cookie_name}={cfg.issue_session()}; Path=/; HttpOnly; SameSite=Strict; "
            f"Max-Age={cfg.session_max_age_seconds}" + ("; Secure" if cfg.cookie_secure else ""))


def _host_page(host: str) -> bytes:
    """The page a browser gets when it reached Pengumon under a name that is not allowed. The name is the visitor's own
    Host header, so it is escaped and cut short: nothing a request sends can add markup to the page."""
    name = html.escape(host[:80], quote=True)
    return (
        "<!doctype html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        "<title>Pengumon: this address is not allowed</title></head>\n"
        "<body style=\"font-family: system-ui, sans-serif; max-width: 40rem; margin: 3rem auto; padding: 0 1rem; line-height: 1.5\">\n"
        "<h1>Pengumon does not know this address</h1>\n"
        f"<p>You opened Pengumon as <strong>{name}</strong>. Pengumon only answers to names it has been told about "
        "(this protects it against web pages that try to reach it through a name of their own). "
        "IP addresses, <code>localhost</code> and names ending in <code>.local</code>, <code>.lan</code> or "
        "<code>.home.arpa</code>, or with no dot, always work.</p>\n"
        "<p>To allow this name, whoever runs Pengumon sets <code>PENGUMON_ALLOWED_HOSTS</code> to it and restarts "
        "Pengumon. Several names are separated by commas, and a leading dot allows a name and everything under it, "
        "for example <code>PENGUMON_ALLOWED_HOSTS=pengumon.example.net,.example.org</code>. "
        "In a container, put the line in the <code>.env</code> file next to <code>compose.yaml</code> and run "
        "<code>docker compose up -d</code> again; "
        "for an installed service see <em>Opening the dashboard from other devices</em> in the install guide.</p>\n"
        "<p>Or open Pengumon by its IP address instead.</p>\n"
        "</body></html>\n"
    ).encode()


class SecurityMiddleware(_BaseMiddleware):
    """The shared guards, with one change: a browser (a request that accepts HTML) that is refused for its Host header
    gets a page that says what to do, not the bare JSON the API clients get. The vendored guard is not edited; its Host
    check runs first for every path, so answering here, before it, refuses exactly the same requests (421)."""

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = self._headers(scope)
            host = headers.get("host", "")
            if "text/html" in headers.get("accept", "") and not host_allowed(host, self.cfg):
                self.logger.warning(f"Rejected request with unexpected Host header: {host[:80]!r}")
                return await self._respond(send, 421, _host_page(host), scope["path"],
                                           content_type="text/html; charset=utf-8")
        return await super().__call__(scope, receive, send)
