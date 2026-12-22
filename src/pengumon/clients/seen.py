"""The devices Pengumon has seen on the network (schema v26, table seen_devices), and the alerts about new ones.

Every client list a router reads (devices/monitors.py `RouterMonitor.watch_clients`) comes here. The first usable list of a
router is its baseline: every device in it, online or an offline entry the router remembers, is learned without an
alert. After that a device that is not in the table and is online is New and alerts once; a New device that goes
offline everywhere and comes back alerts again, at most once in 24 hours, until someone marks it known (api/clients.py).

What is stored, by the clients' opaque key (clients/keys.py): the maker, the last four hex digits of the MAC, whether the
address is locally administered, the times and the state. Never a MAC, an IP address, a host name or a name. The MAC, IP and
router name needed for the alert text live in memory, in the Sighting handed to the notifier. Nothing here logs an
identifier: only counts and the configured device id.
"""

import asyncio
import json
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Set

from pengumon.capabilities import Client, ClientsReading, MeshReading, maker_name
from pengumon.clients.alert_queue import DeviceAlertQueue
from pengumon.clients.keys import client_key, mac_suffix
from pengumon.clients.names import ClientNames
from pengumon.clients.privacy import alert_details
from pengumon.db.clients import SeenDevice
from pengumon.observability import StateLog, get_logger
from pengumon.clients.repository_views import SeenRepository

MAX_SEEN_DEVICES = 4096
NEW_UNSEEN_DAYS = 90
REALERT_SECONDS = 86400.0
LAST_SEEN_WRITE_SECONDS = 300.0  # an online device's last_seen is stored at most this often (memory is exact)
PRUNE_EVERY_SECONDS = 3600.0
STALE_ONLINE_SECONDS = 600.0     # a router that has told nothing for this long no longer shows anyone online
BASELINE_META = "seen_devices.baseline.{}"

_log = get_logger("pengumon.clients")


@dataclass(frozen=True)
class Sighting:
    """A device to alert about, as the live reading showed it (memory only, never stored): `client` carries the MAC,
    IP and router name for the alert text; `node_label` is its mesh node's name, if any."""
    key: str
    client: Client
    node_label: Optional[str]
    private: bool
    first_seen: float
    seen_at: float          # when it joined (first seen) or came back
    returning: bool         # True: an unmarked device that came back; False: first seen (or a held alert re-queued)
    stored: bool = False    # built from the stored row after a restart: only the maker, the last four digits and the
    suffix: str = ""        # private flag are known (`suffix` is those digits), so the alert carries the masked form


def _private(mac: Optional[str]) -> bool:
    """Whether the MAC is locally administered (a phone's private Wi-Fi address)."""
    try:
        return bool(int((mac or "")[0:2], 16) & 0x02)
    except ValueError:
        return False


def _age(row: SeenDevice) -> float:
    return row.last_seen if row.last_seen is not None else row.first_seen


class SeenDevices:
    def __init__(self, repository: "SeenRepository", notifier, config, names: ClientNames, token_set: Callable[[], bool],
                 queue: Optional[DeviceAlertQueue] = None):
        self._repository = repository
        self._notifier = notifier
        # The one owner of "pending": a device's alert is pending while it is in `_queue` and its row says
        # `alert_pending` (the row says so until a channel took the alert); `_enqueue` and `_unqueue` (and alerts_sent / alerts_dropped) change both together.
        self._queue = queue if queue is not None else DeviceAlertQueue()
        self._queue.bind(self.alert_full, self.given_names, self.alerts_sent, self.alerts_dropped)
        self._config = config
        self._names = names
        self._token_set = token_set
        self._rows: Dict[str, SeenDevice] = {}
        self._online: Dict[str, Set[str]] = {}
        self._baselines: Dict[str, dict] = {}       # device id -> {"at", "count"[, "online"]}: the ones that have a baseline
        self._forgotten: Dict[str, bool] = {}       # key -> has stayed online since it was forgotten
        self._stored_last_seen: Dict[str, float] = {}
        self._dirty: Dict[str, SeenDevice] = {}      # rows changed in memory whose write failed: written again next time
        self._read_at: Dict[str, float] = {}         # device id -> the time of its latest usable list
        self._evicted: List[str] = []
        self._last_prune: Optional[float] = None
        self._cap_warned = False
        self._lock = asyncio.Lock()
        self._tasks: Set[asyncio.Task] = set()
        self._log = StateLog(get_logger("pengumon.clients"), "Remembering the devices seen")

    # --- loading -----------------------------------------------------------------------------------------------

    async def load(self, device_ids: Iterable[str] = ()) -> None:
        """Reads the names (for the alert text), the rows and the baselines of `device_ids` (others are read when
        their first list arrives). An alert that was queued and not sent when the app stopped is queued again at once,
        from the stored row, so a stranger who joined at night is not lost to a restart even when it has left since; the
        details of the device are gone with the restart, so that alert carries the masked form."""
        await self._names.load(self._repository)
        if self._repository is None:
            return
        pending: List[SeenDevice] = []
        for row in await self._repository.get_seen_devices():
            row.maker = maker_name(row.maker)  # (rows written before DHCP client strings were left out)
            self._rows[row.key] = row
            if row.last_seen is not None:
                self._stored_last_seen[row.key] = row.last_seen
            if row.alert_pending and row.state == "new":
                pending.append(row)
        for device_id in device_ids:
            await self._read_baseline(device_id)
        if not pending:
            return
        notifier = self._notifier
        if self._config.alerts.new_devices.enabled and notifier is not None and notifier.channels():
            self._enqueue([self._stored_sighting(r) for r in pending])
        else:
            for row in pending:
                row.alert_pending = False
            self._store_later(pending)

    @staticmethod
    def _stored_sighting(row: SeenDevice) -> Sighting:
        seen_at = row.last_seen if row.last_seen is not None else row.first_seen
        return Sighting(row.key, Client(key=row.key, vendor=row.maker), None, row.private, row.first_seen, seen_at,
                        row.alerted_at is not None, stored=True, suffix=row.mac_suffix)

    async def _read_baseline(self, device_id: str) -> bool:
        if device_id in self._baselines:
            return True
        if self._repository is None:
            return False
        stored = await self._repository.get_meta(BASELINE_META.format(device_id))
        if stored is None:
            return False
        try:
            value = json.loads(stored)
            found = {"at": float(value["at"]), "count": int(value["count"])}
            if value.get("online") is not None:  # (a baseline stored before the online count was kept has none)
                found["online"] = int(value["online"])
            self._baselines[device_id] = found
        except (ValueError, KeyError, TypeError, AttributeError):
            self._baselines[device_id] = {"at": 0.0, "count": 0}  # unreadable, but there: never a second baseline
        return True

    # --- what the API and the notifier ask ---------------------------------------------------------------------

    def baseline(self, device_id: str) -> Optional[dict]:
        found = self._baselines.get(device_id)
        return dict(found) if found else None

    def seen(self, key: str) -> Optional[dict]:
        row = self._rows.get(key)
        if row is not None:
            return {"state": row.state, "first_seen": row.first_seen, "last_seen": row.last_seen,
                    "learned": row.learned, "known_at": row.known_at, "private_address": row.private}
        if key in self._forgotten:
            return {"state": "forgotten", "first_seen": None, "last_seen": None, "learned": None, "known_at": None,
                    "private_address": None}
        return None

    def forget_sources(self, keep: Iterable[str]) -> None:
        """A removed or disabled router no longer counts as showing anyone online."""
        keep = set(keep)
        for device_id in [d for d in self._online if d not in keep]:
            del self._online[device_id]
            self._read_at.pop(device_id, None)

    def _is_online(self, key: str) -> bool:
        return any(key in keys for keys in self._online.values())

    def alert_full(self) -> bool:
        return alert_details(self._config.privacy.client_details, bool(self._token_set())) == "full"

    def given_names(self) -> Mapping[str, str]:
        return self._names.current()

    def _enqueue(self, sightings: List[Sighting]) -> None:
        """Queues the alerts: the devices are pending (stored with the row, so a restart queues them again) and the
        notifier is asked to send them."""
        for sighting in sightings:
            row = self._rows.get(sighting.key)
            if row is not None:
                row.alert_pending = True
        self._queue.add(sightings)
        self._notifier.schedule_devices_new(self._queue)

    def _unqueue(self, key: str) -> None:
        """The device is no longer waiting for an alert (marked known, or forgotten); the last one ends the wait."""
        if self._queue.discard(key) and not len(self._queue) and self._notifier is not None:
            self._notifier.cancel_devices_new()

    def alerts_sent(self, keys: Iterable[str], at: float) -> None:
        """A channel took the alert. Until then the rows stay pending, so a restart queues the devices again. (With no
        channel left, or none that takes it, the notifier calls alerts_dropped instead.)"""
        rows = []
        for key in keys:
            self._queue.discard(key)
            row = self._rows.get(key)
            if row is not None:
                row.alerted_at, row.alert_pending = at, False
                rows.append(row)
        self._store_later(rows)

    def alerts_dropped(self, keys: Iterable[str]) -> None:
        """The notifier will not send the alert (switched off while it waited, refused or too old)."""
        rows = []
        for key in keys:
            self._queue.discard(key)
            row = self._rows.get(key)
            if row is not None:
                row.alert_pending = False
                rows.append(row)
        self._store_later(rows)

    def _store_later(self, rows: List[SeenDevice]) -> None:
        if not rows or self._repository is None:
            return
        try:
            task = asyncio.get_running_loop().create_task(self._store_rows(rows))
        except RuntimeError:
            return
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _store_rows(self, rows: List[SeenDevice]) -> None:
        try:
            # the rows as they are now; one forgotten or evicted meanwhile is not brought back
            await self._repository.put_seen_devices([r for r in rows if self._rows.get(r.key) is r])
        except Exception as ex:
            self._log.failure(type(ex).__name__)
        else:
            self._log.success()

    async def aclose(self) -> None:
        await asyncio.gather(*list(self._tasks), return_exceptions=True)

    # --- changes by the owner ----------------------------------------------------------------------------------

    async def mark_known(self, key: str, ts: float, client: Optional[Client]) -> SeenDevice:
        """Marks the device known: it never alerts again. A listed client with no row gets a known one. KeyError when
        there is neither."""
        async with self._lock:
            row = self._rows.get(key)
            if row is None:
                if client is None:
                    raise KeyError(key)
                row = self._make(key, client, ts, "known", False)
                row.last_seen = ts if client.online else None
                self._add(row, {key})
            row.state, row.known_at, row.alert_pending = "known", ts, False
            self._unqueue(key)
            self._forgotten.pop(key, None)
            await self._flush([row])
            return row

    async def forget(self, key: str) -> None:
        """Deletes a known device's row: it alerts as new the next time it joins (not at the next poll, if it is
        online now). KeyError without a row, ValueError for a New one."""
        async with self._lock:
            row = self._rows.get(key)
            if row is None:
                raise KeyError(key)
            if row.state == "new":
                raise ValueError("only a known device can be forgotten")
            if self._repository is not None:
                await self._repository.delete_seen_devices([key])
            del self._rows[key]
            self._stored_last_seen.pop(key, None)
            self._unqueue(key)
            self._forgotten[key] = self._is_online(key)

    # --- the readings ------------------------------------------------------------------------------------------

    async def observe(self, device_id: str, ts: float, reading: ClientsReading, mesh: Optional[MeshReading]) -> None:
        """One client list of the client-inventory device `device_id`. Never raises."""
        async with self._lock:
            try:
                await self._observe(device_id, ts, reading, mesh)
            except Exception as ex:
                self._log.failure(type(ex).__name__)
            else:
                self._log.success()

    def _make(self, key: str, client: Client, ts: float, state: str, learned: bool) -> SeenDevice:
        return SeenDevice(key, client.vendor, mac_suffix(client.mac), _private(client.mac), ts,
                          ts if client.online else None, state, learned)

    def _add(self, row: SeenDevice, protect: Iterable[str] = ()) -> None:
        """Puts a new row in, first evicting while MAX_SEEN_DEVICES are kept. Rows in `protect` (the devices of the
        reading being handled) are never evicted, so the cap gives way when nothing else can go."""
        protect = set(protect)
        while len(self._rows) >= MAX_SEEN_DEVICES:
            victim = self._victim(protect)
            if victim is None:
                break
            del self._rows[victim]
            self._dirty.pop(victim, None)
            self._stored_last_seen.pop(victim, None)
            self._evicted.append(victim)
            if not self._cap_warned:
                self._cap_warned = True
                _log.warning(f"Pengumon remembers at most {MAX_SEEN_DEVICES} devices: the longest unseen ones are "
                             "forgotten")
        self._rows[row.key] = row

    def _victim(self, protect: Set[str]) -> Optional[str]:
        """The row to evict: the oldest New one without an alert pending, else the oldest learned and unmarked one, else
        the oldest known one. Never one in `protect`, and never a New one with an alert pending."""
        rows = [r for r in self._rows.values() if r.key not in protect]
        for tier in (lambda r: r.state == "new" and not r.alert_pending,
                     lambda r: r.state == "known" and r.learned and r.known_at is None,
                     lambda r: r.state == "known"):
            found = [r for r in rows if tier(r)]
            if found:
                return min(found, key=_age).key
        return None

    async def _flush(self, rows: Iterable[SeenDevice]) -> None:
        """Stores the rows (and those whose earlier write failed) and deletes the evicted ones. When the database
        refuses, the rows stay in `_dirty` and go with the next reading; the failure reaches the caller."""
        for row in rows:
            self._dirty[row.key] = row
        for key in [k for k, r in self._dirty.items() if self._rows.get(k) is not r]:
            del self._dirty[key]  # forgotten or evicted meanwhile
        if self._repository is not None:
            if self._evicted:
                await self._repository.delete_seen_devices(self._evicted)
            self._evicted = []
            await self._repository.put_seen_devices(list(self._dirty.values()))
        for key, row in self._dirty.items():
            if row.last_seen is not None:
                self._stored_last_seen[key] = row.last_seen
        self._dirty.clear()

    def _drop_stale(self, ts: float, current: str) -> None:
        """A router that has told nothing for STALE_ONLINE_SECONDS (it fails, or is switched off) no longer shows its
        devices online: they may come back on another one."""
        for device_id in [d for d, at in self._read_at.items() if d != current and ts - at > STALE_ONLINE_SECONDS]:
            self._online.pop(device_id, None)
            del self._read_at[device_id]

    async def _observe(self, device_id: str, ts: float, reading: ClientsReading, mesh: Optional[MeshReading]) -> None:
        if not reading.clients:
            return
        listed: Dict[str, Client] = {}
        for client in reading.clients:
            listed.setdefault(client_key(client.key), client)
        online_now = [k for k, c in listed.items() if c.online]
        labels = {n.id: n.label for n in mesh.nodes} if isinstance(mesh, MeshReading) else {}

        if not await self._read_baseline(device_id):
            await self._learn(device_id, ts, listed, reading.online_known)
            return
        if not reading.online_known:
            return  # the router flagged nobody online: its "all online" is a guess, so no transitions and no alerts
        self._read_at[device_id] = ts
        self._drop_stale(ts, device_id)

        before = set().union(*self._online.values()) if self._online else set()
        first_after_start = device_id not in self._online
        self._online[device_id] = set(online_now)
        after = set().union(*self._online.values())
        for key in self._forgotten:
            if key not in after:
                self._forgotten[key] = False

        touched: Dict[str, SeenDevice] = {}
        significant: Set[str] = set()
        sightings: List[Sighting] = []
        notifier = self._notifier
        protect = set(online_now)
        for key in online_now:
            client = listed[key]
            node = labels.get(client.node) if client.node else None
            row = self._rows.get(key)
            if row is None:
                if self._forgotten.get(key):
                    continue  # forgotten while online, still online
                row = self._make(key, client, ts, "new", False)
                self._add(row, protect)
                self._forgotten.pop(key, None)
                touched[key] = row
                significant.add(key)
                sightings.append(Sighting(key, client, node, row.private, ts, ts, False))
                continue
            row.last_seen = ts
            touched[key] = row
            if client.vendor and client.vendor != row.maker:
                row.maker = client.vendor
                significant.add(key)
            if (row.state == "new" and not first_after_start and key not in before
                    and (row.alerted_at is None or ts < row.alerted_at or ts - row.alerted_at >= REALERT_SECONDS)
                    and not row.alert_pending):
                sightings.append(Sighting(key, client, node, row.private, row.first_seen, ts, True))
            elif row.alert_pending and self._queue.holds(key):
                self._queue.refresh(Sighting(key, client, node, row.private, row.first_seen, ts, False))

        if sightings:
            if self._config.alerts.new_devices.enabled and notifier is not None and notifier.channels():
                for sighting in sightings:
                    significant.add(sighting.key)
                self._enqueue(sightings)
            # (else nothing is queued and no row is pending: a sighting is made only for a row that is not pending, and a
            # pending flag restored from the database is cleared in load() when alerts are off or no channel is set up)

        rows = [r for k, r in touched.items() if self._rows.get(k) is r and (
            k in significant or ts - self._stored_last_seen.get(k, float("-inf")) >= LAST_SEEN_WRITE_SECONDS)]
        await self._flush(rows)
        await self._prune(ts)

    async def _learn(self, device_id: str, ts: float, listed: Dict[str, Client], online_known: bool) -> None:
        """The baseline: every device of the first usable list is learned, without an alert. The rows and the marker are
        written in one transaction, and memory follows only once it is committed: a refused write leaves no baseline, so
        the next list is the baseline."""
        rows = [self._make(key, client, ts, "known", True) for key, client in listed.items() if key not in self._rows]
        info = {"at": ts, "count": len(rows)}
        if online_known:  # how many of them were online; the rest are offline entries the router remembered
            info["online"] = sum(1 for row in rows if listed[row.key].online)
        if self._repository is not None:
            await self._repository.put_seen_devices(rows, (BASELINE_META.format(device_id), json.dumps(info)))
        for row in rows:
            self._add(row, listed)
        self._baselines[device_id] = info
        if online_known:  # (a list that guesses who is online says nothing about it)
            self._online[device_id] = {k for k, c in listed.items() if c.online}
            self._read_at[device_id] = ts
        await self._flush([])  # the rows evicted to make room
        online = f" ({info['online']} online, the rest offline ones the router remembered)" if "online" in info else ""
        _log.info(f"{device_id}: {len(rows)} devices the router knew were learned without alerts{online}")

    async def _prune(self, ts: float) -> None:
        if self._last_prune is not None and 0 <= ts - self._last_prune < PRUNE_EVERY_SECONDS:
            return  # (a clock that stepped back starts the hour again)
        self._last_prune = ts
        limit = ts - NEW_UNSEEN_DAYS * 86400
        old = [k for k, r in self._rows.items() if r.state == "new" and _age(r) < limit]  # (an alert pending that long is stale)
        for key in old:
            del self._rows[key]
            self._dirty.pop(key, None)
            self._stored_last_seen.pop(key, None)
            self._unqueue(key)
        if old and self._repository is not None:
            await self._repository.delete_seen_devices(old)
