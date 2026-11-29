"""What a request, or an alert, may show of the connected clients: the one home of the privacy rule
(`privacy.client_details`: "token" by default, "full" or "masked").

With "token" the names, IP and MAC addresses go only to a request that carries the access token, and only while a
password is set; a viewer without the token (PENGUMON_VIEW_WITHOUT_TOKEN) is shown the masked form. An alert has no
request: it carries the full form when a password is set, or when the owner chose "full".

Whether a password is set is read from the app's security guards (`app.state.security_config`, set in main.py), here and
nowhere else: `token_set(security)` for the guards, `app_token_set(app)` for the app that holds them.
"""

from typing import TYPE_CHECKING, Any, Optional

from fastapi import Request

from pengumon.security import can_edit

if TYPE_CHECKING:
    from pengumon.state import AppState

HINT = ("Names, IP and MAC addresses are hidden because no password is set. Set one under Settings > Sign-in, or choose "
        "Always for Connected clients' names and addresses under Settings > Privacy.")
MASKED_HINT = ("Names, IP and MAC addresses are hidden by a setting. To see them, change Connected clients' names and "
               "addresses under Settings > Privacy.")
VIEWER_HINT = "Names, IP and MAC addresses are hidden. Sign in with the password to see them."


def token_set(security: Any) -> bool:
    """Whether the guards (SecurityConfig, or None before main.py made them) have an access token, as text or as a hash."""
    return security is not None and bool(getattr(security, "token_set", False))


def app_token_set(app: Any) -> bool:
    """Whether the app has an access token (a password) set."""
    return token_set(getattr(app.state, "security_config", None))


def configured_details(state: "AppState") -> str:
    """The setting `privacy.client_details`: "token", "full" or "masked"."""
    return getattr(getattr(state.config, "privacy", None), "client_details", "token")


def privacy_mode(request: Request, state: "AppState") -> str:
    """"full" or "masked": what this request is shown of the clients. With "token", "full" needs a token to be set and
    this request to carry it (a viewer without the token, PENGUMON_VIEW_WITHOUT_TOKEN, gets "masked")."""
    configured = configured_details(state)
    if configured == "token":
        return "full" if app_token_set(request.app) and can_edit(request) else "masked"
    return configured


def privacy_hint(request: Request, state: "AppState", mode: str) -> Optional[str]:
    """Why the details are hidden, and how to see them; None when they are shown. A viewer without the token, under
    the default "token", is told to sign in."""
    if mode != "masked":
        return None
    if configured_details(state) == "masked":
        return MASKED_HINT
    return VIEWER_HINT if app_token_set(request.app) and not can_edit(request) else HINT


def alert_details(configured: str, password_set: bool) -> str:
    """"full" or "masked": what new-device alerts carry. "token": full only when a password (access token) is set."""
    return "full" if configured == "full" or (configured == "token" and password_set) else "masked"
