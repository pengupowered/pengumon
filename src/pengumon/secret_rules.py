"""The rules about where a stored secret may be sent. Pure functions: they read no store and no settings, and write
nothing. What a place is (a device's driver, origin and certificate check; a webhook and its whole URL; ntfy's origin),
and how places are stored, is pengumon.secret_binding.

There is one rule: a secret goes only to a place on record for it (`may_go`), and a place gets on record only when the
owner types the secret for it. Everybody asks here: the senders (SettingsManager.ntfy_token_for, header_secret_for;
CredentialSources.resolve), the page's "sent to" and "held" (SettingsManager.secret_state), and the check of a save
(SettingsManager._check_places), which turns the answers below into errors, warnings, "needs the current password" and
the places it writes.
"""

import hmac
from dataclasses import dataclass
from typing import Any, Callable, Collection, Iterable, List, Optional, Sequence, Tuple

SAVED = "secrets_file"  # the source of a secret saved in the settings (pengumon.secrets.resolve_slot); the page may remove it

# Why a save needs the current password while one is in force (Decision.password)
ANOTHER_PLACE = "another place"
ANOTHER_VALUE = "another value"

# What becomes of a secret nobody typed, whose place changed (`not_typed`)
KEEP, ENTER_AGAIN, HOLD = "keep", "enter again", "hold"


def may_go(place: Any, places: Optional[Collection[Any]]) -> bool:
    """Whether a secret may be sent to `place`: only when it is one of the `places` on record for it."""
    return places is not None and place in places


def split(places: Iterable[Any], goes: Callable[[Any], bool]) -> Tuple[List[Any], List[Any]]:
    """(the places a secret goes to, the places it is held from) of `places`, by `goes` (`may_go` with its record)."""
    sent: List[Any] = []
    held: List[Any] = []
    for place in places:
        (sent if goes(place) else held).append(place)
    return sent, held


def same_value(typed: str, known: str) -> bool:
    """Whether a typed secret is the known one, in constant time. Where a wrong one is a guess of a secret the page
    cannot replace, ask binding.ConfirmGuard.check, which counts it."""
    return hmac.compare_digest(typed.encode("utf-8"), known.encode("utf-8"))


@dataclass(frozen=True)
class Decision:
    """What typing a secret does. `places`: where it goes from now on, all of them. `password`: why the current
    password is needed (ANOTHER_PLACE, ANOTHER_VALUE), or None. `left_out`: the places that name it and do not get it.
    `if_same`: the places that keep it only when the value typed is the one saved now (a check that may not compare the
    two says so)."""
    places: List[Any]
    password: Optional[str] = None
    left_out: Sequence[Any] = ()
    if_same: Sequence[Any] = ()


# --- webhook header secrets (a place: (webhook id, URL)) --------------------------------------------------------------

def typed_for(users: Iterable[Any], targets: Iterable[str], edited: Iterable[str]) -> List[Any]:
    """The places a typed header secret is meant for, of the `users` that name it: the webhooks in whose box it was
    typed (`targets`) and those the save adds or changes (`edited`). Never every webhook that names it: one planted next
    to the owner's would get the owner's token."""
    wanted = set(targets) | set(edited)
    return [user for user in users if user[0] in wanted]


def header_confirmed(users: Sequence[Any], chosen: Sequence[Any], sharing: Sequence[Any],
                     record: Collection[Any]) -> Decision:
    """A header secret from the environment or a secret file, typed the same: it goes to the `chosen` webhooks too, and
    keeps those on `record` that still name it, by this name or by another one that reads the same variable (`sharing`:
    the users of all of them, as they are after the save). The newest places come last."""
    kept = [user for user in sharing if may_go(user, record)]
    gained = [user for user in chosen if not may_go(user, record)]
    goes = kept + gained
    return Decision(goes, ANOTHER_PLACE if gained else None, left_out=[user for user in users if user not in goes])


def header_typed(users: Sequence[Any], chosen: Sequence[Any], record: Collection[Any], *, saved: bool,
                 same: bool) -> Decision:
    """A header secret typed to be saved: it goes to the `chosen` webhooks; when it is the `same` as the one `saved` now,
    also to those on `record` that still name it."""
    kept = [user for user in users if may_go(user, record)]
    goes = [user for user in users if user in chosen or (same and user in kept)]
    if saved and not same:
        password = ANOTHER_VALUE
    else:
        password = ANOTHER_PLACE if any(user not in kept for user in goes) else None
    return Decision(goes, password, left_out=[user for user in users if user not in chosen and user not in kept],
                    if_same=[user for user in kept if user not in chosen])


# --- the ntfy token (a place: the ntfy URL's origin) --------------------------------------------------------------------

def token_confirmed(place: Any, record: Optional[Collection[Any]]) -> Decision:
    """The environment's token, typed the same: it goes to `place`, and only there."""
    return Decision([place], None if may_go(place, record) else ANOTHER_PLACE)


def token_typed(place: Any, *, saved: bool, same: bool) -> Decision:
    """A token typed to be saved: it goes to `place`, and only there."""
    return Decision([place], ANOTHER_VALUE if saved and not same else None)


# --- a secret nobody typed ----------------------------------------------------------------------------------------------

def not_typed(places: Iterable[Any], source: Optional[str], goes: Callable[[Any], bool]) -> str:
    """What becomes of a header secret or token that is not typed, when the save points it at `places`: KEEP when it may go
    to all of them. Else a saved one must be entered again (ENTER_AGAIN; it is never sent there), and one from the
    environment or a secret file, which the page cannot remove, is held back from the new ones (HOLD)."""
    if not split(places, goes)[1]:
        return KEEP
    return ENTER_AGAIN if source == SAVED else HOLD


# --- devices (a place: secret_binding.device_place) -----------------------------------------------------------------------

def device_moved(before: Optional[str], place: str, has_password: bool) -> bool:
    """Whether a device with a password (from any source) goes somewhere else (`before` None: it is added, or added
    back): that needs the current password."""
    return has_password and before != place


def device_password_removed(place: str, bound: Optional[str], saved: bool) -> bool:
    """Whether a save that leaves the device at `place` removes its `saved` password: it was entered for another place."""
    return saved and not may_go(place, (bound,))


# --- alert addresses ----------------------------------------------------------------------------------------------------

def new_destination(value: Optional[str], now: Optional[str]) -> bool:
    """Whether a save points an alert address somewhere else: that needs the current password. Clearing it sends
    nothing anywhere."""
    return bool(value) and value != now
