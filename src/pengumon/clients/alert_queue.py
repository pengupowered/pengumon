"""The new-device alerts that are waiting: the one place that says which devices are pending.

`SeenDevices` (clients/seen.py) owns one queue. A device is pending from the moment its alert is queued until the alert is
sent or dropped, and two things say so, changed by `SeenDevices`: the device's stored row (`alert_pending`, so a restart
queues it again) and its place in this queue (the text of the alert, in memory only). It leaves the queue when the alert
goes to the channels; the row stays pending until one of them took it.

The notifier does not hold devices. It arms a timer (`Notifier.schedule_devices_new`) whose time and message it works out
from the queue, takes the waiting devices out when the time comes, sends them, and says through `sent` or `dropped`
what became of them. Pure: no clock, no database, no notifier import.
"""

import dataclasses
from typing import TYPE_CHECKING, Callable, Dict, Iterable, List, Mapping, Optional, Sequence

if TYPE_CHECKING:
    from pengumon.clients.seen import Sighting


class DeviceAlertQueue:
    """The waiting sightings by client key, and the four things the notifier asks of whoever owns them: whether the text
    carries the details (`full`), the names the owner gave (`names`), and what to do once a channel took the
    alert (`sent(keys, at)`) or will not be sent (`dropped(keys)`). `SeenDevices` supplies them with `bind`."""

    def __init__(self) -> None:
        self._waiting: Dict[str, "Sighting"] = {}
        self._full: Callable[[], bool] = lambda: False
        self._names: Callable[[], Mapping[str, str]] = dict
        self._sent: Callable[[Iterable[str], float], None] = lambda keys, at: None
        self._dropped: Callable[[Iterable[str]], None] = lambda keys: None

    def bind(self, full: Callable[[], bool], names: Callable[[], Mapping[str, str]],
             sent: Callable[[Iterable[str], float], None], dropped: Callable[[Iterable[str]], None]) -> None:
        self._full, self._names, self._sent, self._dropped = full, names, sent, dropped

    # --- the waiting devices -----------------------------------------------------------------------------------

    def add(self, sightings: Sequence["Sighting"]) -> None:
        """Queues the devices. One already waiting keeps its first times and takes the new reading."""
        for s in sightings:
            held = self._waiting.get(s.key)
            self._waiting[s.key] = s if held is None else dataclasses.replace(
                s, seen_at=held.seen_at, first_seen=held.first_seen)

    def refresh(self, sighting: "Sighting") -> None:
        """A waiting device was seen again: the newest address and node, with its earlier times. Nothing if it is not
        waiting."""
        held = self._waiting.get(sighting.key)
        if held is not None:
            self._waiting[sighting.key] = dataclasses.replace(sighting, seen_at=held.seen_at, first_seen=held.first_seen)

    def discard(self, key: str) -> bool:
        """Takes one device out (marked known, or forgotten, while it waited); whether it was waiting."""
        return self._waiting.pop(key, None) is not None

    def holds(self, key: str) -> bool:
        return key in self._waiting

    def __len__(self) -> int:
        return len(self._waiting)

    def keys(self) -> List[str]:
        return list(self._waiting)

    def oldest_seen_at(self) -> Optional[float]:
        """When the longest-waiting device joined; None when none waits."""
        return min((s.seen_at for s in self._waiting.values()), default=None)

    def take(self) -> List["Sighting"]:
        """Everything that waits, now taken out: the batch the notifier sends."""
        batch = list(self._waiting.values())
        self._waiting.clear()
        return batch

    # --- the owner's answers to the notifier -------------------------------------------------------------------

    def details_full(self) -> bool:
        return self._full()

    def given_names(self) -> Mapping[str, str]:
        return self._names()

    def report_sent(self, keys: Iterable[str], at: float) -> None:
        self._sent(keys, at)

    def report_dropped(self, keys: Iterable[str]) -> None:
        self._dropped(keys)
