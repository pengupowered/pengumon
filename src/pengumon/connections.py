"""Limits on the connections the server holds: uvicorn's HTTP/1.1 protocol with a cap on open connections (in all and per
client address), a deadline for receiving a request, a cap on its headers, and bounds on the bytes held for requests not
answered yet and for answers not taken yet.

uvicorn itself keeps an unfinished request, and an answer nobody reads, for ever, and the first before any guard of the app
runs: whoever reaches the port could fill the memory. The deadlines are for *receiving* a request. An answer may take as
long as it likes while the client takes some of it now and then; an idle keep-alive connection is uvicorn's own timer's; a
websocket keeps its place and has no deadline.

Memory. The bounds, for all connections together: 16 MiB of requests (MAX_HELD_BYTES), 96 MiB of answers (MAX_UNSENT_BYTES).
On top come each connection's own costs: headers as Python objects, the system's socket buffers (they count as ours), and
over HTTPS asyncio's 256 KB read buffer and OpenSSL's state. Measured with a small app in a 512 MB container that uses 43 MiB
idle, 240 connections from 6 addresses, peaks in MiB:              HTTP   HTTPS
    unfinished uploads with 31 KB of headers each                    63     143
    8 MB answers that nobody reads                                  148     217
    both (200 uploads, 40 answers with the next request waiting)    172     244
    an 8 MB answer taken by each, then kept alive                    54     143
So about 130 MiB over HTTP and 200 MiB over HTTPS on top of the app's own use. What the app itself needs while it works
out an answer is not in it (large_answers.py bounds that, and drops the uncompressed body before the answer is sent). PENGUMON_MAX_BODY_BYTES above 2 MiB raises the first bound with it (Limits.for_body).

Expect: 100-continue: a client that waits for the go-ahead is timed as if it were sending, so an app that does not ask for the
body within BODY_STALL_SECONDS costs it a 408. Every route here that takes a body asks for it at once."""

import asyncio
import contextlib
import ipaddress
import re
import socket
import ssl
from collections import Counter
from dataclasses import dataclass
from typing import Any, List, Optional, Tuple, Type

import h11
import uvicorn
from h11._receivebuffer import ReceiveBuffer
from uvicorn.protocols.http.flow_control import service_unavailable
from uvicorn.protocols.http.h11_impl import H11Protocol
from uvicorn.protocols.utils import get_remote_addr

from pengumon.observability import get_logger
from pengumon.observability.telemetry import http_connections_refused
from pengumon.security import fair_share_key

logger = get_logger("pengumon.connections")

# Open connections, websockets included. A browser opens up to 6 plus one websocket for each dashboard tab.
MAX_CONNECTIONS = 256
# Of those, kept for this computer itself: a local check of /api/health gets in when other addresses hold all the rest.
LOOPBACK_RESERVE = 16
# From one address (an IPv6 /64 counts as one: often the whole home). Room for several browsers with several dashboards
# each. A reverse proxy named in PENGUMON_TRUSTED_PROXIES and this computer itself are not held to it.
MAX_PER_ADDRESS = 64
# Connections the system queues for us, and the most asyncio accepts in one go, before any of them can be refused: with
# MAX_CONNECTIONS it stays below the usual limit of 1024 open files.
ACCEPT_BACKLOG = 256
# From the connection (or the first byte of the next request) to the end of the headers; also for the TLS handshake.
HEADER_SECONDS = 15.0
# A body may pause this long, and must arrive at BODY_MIN_BYTES_PER_SECOND on average after its first BODY_GRACE_SECONDS.
BODY_STALL_SECONDS = 15.0
BODY_GRACE_SECONDS = 15.0
BODY_MIN_BYTES_PER_SECOND = 4096
# Bytes held for requests not answered yet, in all and from one address. A connection's first FREE_BYTES are not counted,
# so a request without a large body is never refused for what others hold.
MAX_HELD_BYTES = 16 * 1024 * 1024
MAX_HELD_PER_ADDRESS = 4 * 1024 * 1024
FREE_BYTES = 16 * 1024
# One request's headers: far above what browsers send (about 20 headers; cookies are most of the bytes), with a reverse
# proxy's added. h11 and uvicorn keep each header as several objects, so many tiny ones cost some 30 times their bytes.
MAX_HEADERS = 100
MAX_HEADER_BYTES = 32 * 1024
# Memory held for answers the clients have not taken yet, in all and from one address. The largest answers are 7 to 8 MB, and
# a browser asks for at most 6 at once. An answer that would pass a limit becomes a 503.
MAX_UNSENT_BYTES = 96 * 1024 * 1024
MAX_UNSENT_PER_ADDRESS = 48 * 1024 * 1024
# A larger piece of an answer is handed over in parts of this size, each when the client has taken most of the one before.
# (uvicorn hands it over whole. The app's bytes are then freed only at the end, but there are copies: over HTTPS OpenSSL's
# buffer grows to the size of the answer, and keeps it until the connection ends.)
PART_BYTES = 64 * 1024
# How often an answer already begun looks for room for its next piece.
ROOM_SECONDS = 0.25
# An answer of which the client takes nothing for this long is cut; a slow one that moves goes on.
ANSWER_STALL_SECONDS = 60.0
# The system's send buffer for a connection (Linux doubles it). Left alone, Linux lets it grow to 4 MB, which counts as our
# memory, and a slow client's progress would show only every megabyte or so.
SEND_BUFFER_BYTES = 128 * 1024
# A closing connection with nothing left to send (asyncio's TLS can stay in that state for ever), and any that does not
# take its answer while the server stops, is cut after this long.
CLOSE_SECONDS = 5.0
# At most one log line about refused connections in this time, with the counts since the last.
LOG_SECONDS = 60.0
_LOG_DELAY_SECONDS = 1.0  # the first line waits this long, to hold the counts of a burst
_MAX_LOGGED_ADDRESSES = 1000  # (a count of addresses needs them remembered)


@dataclass(frozen=True)
class Limits:
    connections: int = MAX_CONNECTIONS
    loopback_reserve: int = LOOPBACK_RESERVE
    per_address: int = MAX_PER_ADDRESS
    header_seconds: float = HEADER_SECONDS
    body_stall_seconds: float = BODY_STALL_SECONDS
    body_grace_seconds: float = BODY_GRACE_SECONDS
    body_min_rate: float = BODY_MIN_BYTES_PER_SECOND
    held_bytes: int = MAX_HELD_BYTES
    held_per_address: int = MAX_HELD_PER_ADDRESS
    unsent_bytes: int = MAX_UNSENT_BYTES
    unsent_per_address: int = MAX_UNSENT_PER_ADDRESS
    answer_stall_seconds: float = ANSWER_STALL_SECONDS
    close_seconds: float = CLOSE_SECONDS

    @classmethod
    def for_body(cls, max_body_bytes: int) -> "Limits":
        """The limits with room for bodies of this size (PENGUMON_MAX_BODY_BYTES): always two at once from one address."""
        per_address = max(MAX_HELD_PER_ADDRESS, 2 * max_body_bytes)
        return cls(held_per_address=per_address, held_bytes=max(MAX_HELD_BYTES, 4 * per_address))


def _is_loopback(host: Optional[str]) -> bool:
    try:
        ip = ipaddress.ip_address((host or "").split("%", 1)[0])
    except ValueError:
        return False
    return (getattr(ip, "ipv4_mapped", None) or ip).is_loopback


class Pool:
    """Bytes held for all connections together and for each address, each with its limit."""

    def __init__(self, most: int, most_per_address: int):
        self.most, self.most_per_address = most, most_per_address
        self.held = 0
        self.by: Counter = Counter()  # address key -> bytes

    def change(self, key: Optional[str], more: int) -> bool:
        """Adds to what is held; False (unchanged) when that would pass a limit. `key` None: no limit per address."""
        if more > 0 and (self.held + more > self.most
                         or (key is not None and self.by[key] + more > self.most_per_address)):
            return False
        self.held += more
        if key is not None:
            self.by[key] += more
        return True


class Slot:
    """One open connection's place at the gate, and the bytes it holds. `key` None: not held to the per-address limits."""

    def __init__(self, gate: "Gate", key: Optional[str]):
        self._gate, self.key, self._held, self._unsent, self._open = gate, key, 0, 0, True

    def hold(self, size: int) -> bool:
        """Sets the bytes received and held for this connection; False (unchanged) when the limits do not allow it."""
        size = max(0, size - FREE_BYTES) if self._open else 0
        if not self._gate.received.change(self.key, size - self._held):
            return False
        self._held = size
        return True

    def unsent(self, size: int) -> bool:
        """The same for the bytes of the answer being sent."""
        size = size if self._open else 0
        if not self._gate.unsent.change(self.key, size - self._unsent):
            return False
        self._unsent = size
        return True

    def release(self) -> None:
        if not self._open:
            return
        self._open = False
        self.hold(0)
        self.unsent(0)
        gate = self._gate
        gate.open -= 1
        if self.key is not None:
            gate.open_by[self.key] -= 1
            if not gate.open_by[self.key]:
                del gate.open_by[self.key], gate.received.by[self.key], gate.unsent.by[self.key]


class Gate:
    """What all open connections hold together, and the count of those refused or cut. Used on the event loop only."""

    def __init__(self, limits: Limits = Limits()):
        self.limits = limits
        self.open = 0
        self.open_by: Counter = Counter()  # address key -> connections
        self.received = Pool(limits.held_bytes, limits.held_per_address)  # for requests not answered yet
        self.unsent = Pool(limits.unsent_bytes, limits.unsent_per_address)  # of answers the client has not taken yet
        self.handshakes: set = set()  # transports whose TLS handshake is under way
        self.stopping = False
        self._refused: Counter = Counter()  # reason -> since the last log line
        self._addresses: set = set()
        self._log_timer: Optional[asyncio.TimerHandle] = None
        self._logged_at: Optional[float] = None

    def admit(self, host: Optional[str]) -> Optional[Slot]:
        """A place for a connection from this address, None when there is none (counted). This computer itself has no limit
        per address: a local health check must get in beside a local reverse proxy that nobody named."""
        local = _is_loopback(host)
        key = None if local else fair_share_key(host)
        if self.open >= self.limits.connections - (0 if local else self.limits.loopback_reserve):
            self.refused("too_many", key)
            return None
        if key is not None and self.open_by[key] >= self.limits.per_address:
            self.refused("too_many_from_address", key)
            return None
        self.open += 1
        if key is not None:
            self.open_by[key] += 1
        return Slot(self, key)

    def stop(self) -> None:
        """The server stops: who has not finished the handshake is not waited for, who does not take an answer not for long."""
        self.stopping = True
        for transport in list(self.handshakes):
            transport.abort()

    def refused(self, reason: str, key: Optional[str]) -> None:
        http_connections_refused.add(1, {"reason": reason})
        self._refused[reason] += 1
        if len(self._addresses) < _MAX_LOGGED_ADDRESSES:
            self._addresses.add(key)
        if self._log_timer is None:
            loop = asyncio.get_running_loop()
            at = loop.time() + _LOG_DELAY_SECONDS
            if self._logged_at is not None:
                at = max(at, self._logged_at + LOG_SECONDS)
            self._log_timer = loop.call_at(at, self._log)

    def _log(self) -> None:
        # No address in the line: log lines may be sent to a collector (observability/export.py).
        self._log_timer, self._logged_at = None, asyncio.get_running_loop().time()
        logger.warning("Connections refused or closed by the connection limits", addresses=len(self._addresses), **self._refused)
        self._refused.clear()
        self._addresses.clear()


def _plain_answer(status: str) -> bytes:
    return (f"HTTP/1.1 {status}\r\ncontent-type: text/plain; charset=utf-8\r\ncontent-length: {len(status)}\r\n"
            f"connection: close\r\n\r\n{status}").encode("ascii")


_TIMEOUT, _BUSY = _plain_answer("408 Request Timeout"), _plain_answer("503 Service Unavailable")
_HEADERS_TOO_LARGE = _plain_answer("431 Request Header Fields Too Large")
_BLANK_LINE = re.compile(rb"\n\r?\n")
_NO_TLS_SHUTDOWN_LIMIT = 24 * 3600.0  # asyncio's own would cut a slow download: GuardedProtocol._sweep looks at the progress


class HeadersTooLarge(Exception):
    """A request's headers (or a chunked body's trailers) pass MAX_HEADERS or MAX_HEADER_BYTES."""


class _HeaderLimit(ReceiveBuffer):
    """h11's receive buffer, which refuses a block of headers over the limits before h11 makes objects of it. (h11's own
    limit is for headers that are still incomplete after a read, and one read can bring 256 KB.)"""

    def maybe_extract_lines(self) -> Any:
        if self._data[:1] != b"\n" and self._data[:2] != b"\r\n":
            blank = _BLANK_LINE.search(self._data, self._multiple_lines_search)
            end = blank.end() if blank else len(self._data)
            if end > MAX_HEADER_BYTES or self._data.count(b"\n", 0, end) > MAX_HEADERS + 2:  # (first and blank line)
                raise HeadersTooLarge
        return super().maybe_extract_lines()


class GuardedProtocol(H11Protocol):
    """uvicorn's protocol behind a Gate. `tls` set: it does the TLS handshake itself, once the connection has its place,
    because asyncio's own (create_server(ssl=...)) allocates 256 KB for each connection before any protocol hears of it."""

    gate: Gate
    tls: Optional[ssl.SSLContext] = None

    def __init__(self, *args: Any, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self.conn._receive_buffer = _HeaderLimit()
        self._whole_app, self.app = self.app, self._send_in_parts
        self._slot: Optional[Slot] = None
        self._raw: Any = None  # the socket's transport; over HTTPS self.transport is asyncio's TLS one on top of it
        self._received = 0  # bytes of the requests not answered yet
        self._handed_over = False  # to the websocket protocol, or the connection is ending: nothing more to watch
        self._lost = False
        self._early: List[bytes] = []  # sent together with the end of the TLS handshake
        self._handshake: Optional[asyncio.Task] = None
        self._watched: Tuple[Optional[str], Any] = (None, None)  # (what is being received, for which request)
        self._since = self._last = 0.0  # when that began, when its last bytes came
        self._progress = 0  # bytes since then
        self._deadline: Optional[asyncio.TimerHandle] = None
        self._sweeper: Optional[asyncio.TimerHandle] = None
        self._waiting = 0  # bytes of answers not sent at the last sweep
        self._moved: Optional[float] = None  # when the client last took some, or there was nothing to take

    # --- opening and closing

    def connection_made(self, transport: asyncio.Transport) -> None:  # type: ignore[override]
        client = get_remote_addr(transport)
        self._raw = transport
        self._slot = self.gate.admit(client[0] if client else None)
        if self._slot is None:
            if self.tls is None:
                transport.write(_BUSY)
            transport.close()
            return
        with contextlib.suppress(OSError):  # (gone already)
            transport.get_extra_info("socket").setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, SEND_BUFFER_BYTES)
        if self.tls is None:
            self._opened(transport)
        else:
            transport.pause_reading()  # until start_tls has put its own protocol in place
            self._handshake = self.loop.create_task(self._start_tls(transport, self.tls))

    async def _start_tls(self, transport: asyncio.Transport, context: ssl.SSLContext) -> None:
        secured = None
        self.gate.handshakes.add(transport)
        try:
            secured = await self.loop.start_tls(transport, self, context, server_side=True,
                                                ssl_handshake_timeout=self.gate.limits.header_seconds,
                                                ssl_shutdown_timeout=_NO_TLS_SHUTDOWN_LIMIT)
        except OSError:  # no TLS, a refused certificate, the timeout, a reset: the client's affair, as in asyncio
            pass
        finally:
            self.gate.handshakes.discard(transport)
            if secured is None or self._lost:  # (None too when the client left during the handshake)
                self._release()
        if secured is None or self._lost:
            return
        secured.set_write_buffer_limits(high=PART_BYTES)  # (512 KB, and OpenSSL keeps a buffer as large as it ever was)
        self._opened(secured)
        early, self._early = self._early, []
        for data in early:
            self.data_received(data)

    def _opened(self, transport: asyncio.Transport) -> None:
        super().connection_made(transport)
        self._watch()
        self._sweep()

    def connection_lost(self, exc: Optional[Exception]) -> None:
        self._lost = True
        self._release()
        if self.transport is not None:  # (None: refused, or lost before the handshake was over)
            super().connection_lost(exc)

    def _release(self) -> None:
        self._handed_over = True
        self._stop_deadline()
        if self._sweeper is not None:
            self._sweeper.cancel()
            self._sweeper = None
        if self._slot is not None:
            self._slot.release()

    def _stop_deadline(self) -> None:
        if self._deadline is not None:
            self._deadline.cancel()
            self._deadline = None

    def handle_websocket_upgrade(self, event: h11.Request) -> None:
        """The websocket protocol takes the transport over: no more deadlines for receiving, but the connection keeps its
        place, and the sweep goes on."""
        super().handle_websocket_upgrade(event)
        self._handed_over = True
        self._stop_deadline()
        if self._slot is not None:
            self._slot.hold(0)
        protocol: Any = self.transport.get_protocol()
        lost = protocol.connection_lost

        def connection_lost(exc: Optional[Exception]) -> None:
            self._lost = True
            self._release()
            lost(exc)

        protocol.connection_lost = connection_lost

    def _end(self, reason: str, answer: bytes = b"") -> None:
        """Closes the connection on a limit, with a short answer when none was begun."""
        slot, cycle = self._slot, self.cycle
        self.gate.refused(reason, slot.key if slot else None)
        self._handed_over = True
        answering = cycle is not None and not cycle.response_complete
        if answer and not (answering and cycle.response_started):
            self.transport.write(answer)
        if answering:  # the app, waiting for the rest of the body, hears that the client is gone
            cycle.disconnected = True
            cycle.message_event.set()
        self.transport.close()

    # --- sending

    async def _send_in_parts(self, scope: Any, receive: Any, send: Any) -> None:
        """The app, with its large answers counted at the gate and sent in parts; the client's pace is the app's (uvicorn's
        `send` waits while the transport's buffer is full). An answer the gate has no room for becomes a 503; one already begun waits."""
        start: Any = None
        refused = False

        async def in_parts(message: Any) -> None:
            nonlocal start, refused
            if message["type"] == "http.response.start":
                start = message  # goes out with the first bytes of the body: until then it can still be a 503
                return
            body = message.get("body", b"") if message["type"] == "http.response.body" else b""
            if refused:
                return
            while len(body) > PART_BYTES and self._slot is not None and not self._slot.unsent(len(body)):
                if start is None:  # the next piece of a longer answer (a backup) waits for room; it is not counted meanwhile
                    await asyncio.sleep(ROOM_SECONDS)  # (once the connection is lost there is always room)
                    continue
                self.gate.refused("memory", self._slot.key)
                refused, start = True, None
                await service_unavailable(scope, receive, send)
                return
            if start is not None:
                first, start = start, None
                await send(first)
            if len(body) <= PART_BYTES:
                await send(message)
                return
            more, view = message.get("more_body", False), memoryview(body)
            for at in range(0, len(body), PART_BYTES):
                if self._lost:
                    return
                last = at + PART_BYTES >= len(body)
                await send({**message, "body": bytes(view[at:at + PART_BYTES]), "more_body": more or not last})
            if self._slot is not None:
                self._slot.unsent(0)

        await self._whole_app(scope, receive, in_parts)

    def _to_send(self) -> int:
        """The bytes waiting in the transports' buffers. The TLS transport has let go of its part (AttributeError) once it
        was closed twice; the socket's is read in any case."""
        waiting = self._raw.get_write_buffer_size()
        if self.transport is not self._raw:
            with contextlib.suppress(AttributeError):
                waiting += self.transport.get_write_buffer_size()
        return waiting

    def _cut(self, reason: str) -> None:
        """Drops the connection with what it has not sent. The socket's transport: the TLS one may ignore it."""
        self.gate.refused(reason, self._slot.key if self._slot else None)
        self._handed_over = True
        self._raw.abort()

    def _sweep(self) -> None:
        """Every few seconds while the connection is open: cuts it when the client takes nothing of its answer, or when it is
        closing, has nothing left to send and still does not end. A closing connection that has something to send, and
        whose client takes it, is not cut."""
        self._sweeper = None
        if self._lost:
            return
        limits, now, waiting = self.gate.limits, self.loop.time(), self._to_send()
        closing = self.transport.is_closing()
        if self._moved is None or waiting < self._waiting or not (waiting or closing):
            self._moved = now
        self._waiting = waiting
        patience = limits.answer_stall_seconds if waiting and not self.gate.stopping else limits.close_seconds
        if now - self._moved > patience:
            if waiting:
                self._cut("unread_answer")
            else:
                self._raw.abort()
        self._sweeper = self.loop.call_later(limits.close_seconds / 2, self._sweep)

    def resume_writing(self) -> None:
        super().resume_writing()
        self._moved = self.loop.time()

    # --- receiving

    def handle_events(self) -> None:
        try:
            super().handle_events()
        except HeadersTooLarge:
            self._end("large_headers", _HEADERS_TOO_LARGE)

    def data_received(self, data: bytes) -> None:
        if self.transport is None:
            self._early.append(data)
            return
        if self._handed_over or self._slot is None:
            return
        if self._receiving() != "rest":  # (what follows an answered request's headers is read and dropped)
            self._received += len(data)
            if not self._slot.hold(self._received):
                self._end("memory", _BUSY)
                return
        super().data_received(data)
        self._watch(len(data))

    def on_response_complete(self) -> None:
        if self._slot is not None:
            self._received = len(self.conn.trailing_data[0])  # what came for the next request already
            self._slot.hold(self._received)
        super().on_response_complete()
        self._watch()

    def _receiving(self) -> Optional[str]:
        """What the client still has to send: "headers", "body", the "rest" of a request answered before its end; None when
        it is not the client's turn (its request is being answered) or uvicorn's keep-alive timer is running."""
        cycle, unfinished = self.cycle, self.conn.their_state is h11.SEND_BODY
        if cycle is not None and not cycle.response_complete:
            return "body" if unfinished and not cycle.response_started else None
        if unfinished:
            return "rest"
        return "headers" if self.timeout_keep_alive_task is None else None

    def _due(self) -> float:
        limits, what = self.gate.limits, self._watched[0]
        if what == "headers":
            return self._since + limits.header_seconds
        if what == "rest":  # the client has its answer: no longer for more bytes
            return self._since + limits.body_grace_seconds
        return min(self._last + limits.body_stall_seconds,
                   self._since + limits.body_grace_seconds + self._progress / limits.body_min_rate)

    def _watch(self, received: int = 0) -> None:
        """Notes what is being received now, and sees that a timer runs for it."""
        if self._handed_over or self.transport.is_closing():
            return
        now, watched = self.loop.time(), (self._receiving(), self.cycle)
        if watched != self._watched:
            self._watched, self._since, self._last, self._progress = watched, now, now, 0
        if received:
            self._last = now
            self._progress += received
        if watched[0] is None:
            return  # (a timer still running finds nothing to do)
        due = self._due()
        if self._deadline is not None and self._deadline.when() > due:
            self._deadline.cancel()
            self._deadline = None
        if self._deadline is None:
            self._deadline = self.loop.call_at(due, self._check)

    def _check(self) -> None:
        self._deadline = None
        if self._handed_over or self.transport.is_closing():
            return
        what = self._receiving()
        if what == "body" and self.flow.read_paused:  # the app has not taken what came: the client is not the slow one
            self._watched = (None, None)
        elif what is not None and (what, self.cycle) == self._watched and self.loop.time() >= self._due():
            if what == "headers" and not self.conn.trailing_data[0]:
                self._handed_over = True  # nothing was sent: a browser's spare connection. Not worth a word
                self.transport.close()
            else:
                self._end({"headers": "slow_headers", "body": "slow_body", "rest": "slow_body"}[what],
                          b"" if what == "rest" else _TIMEOUT)
            return
        self._watch()


def guarded_protocol(limits: Limits) -> Type[GuardedProtocol]:
    """The protocol class for one server (uvicorn's `http` option), with a gate of its own."""
    return type("GuardedProtocol", (GuardedProtocol,), {"gate": Gate(limits)})


class GuardedServer(uvicorn.Server):
    """uvicorn's server with the limits. The protocol does the TLS handshake (GuardedProtocol.tls), so the listening
    socket is a plain one."""

    def __init__(self, app: Any, limits: Limits = Limits(), **options: Any):
        protocol = guarded_protocol(limits)
        super().__init__(uvicorn.Config(app, http=protocol, backlog=ACCEPT_BACKLOG,
                                        h11_max_incomplete_event_size=MAX_HEADER_BYTES, **options))
        self.config.load()
        self.gate = protocol.gate
        self._tls = protocol.tls = self.config.ssl
        self.config.ssl = None

    def _log_started_message(self, listeners: Any) -> None:
        self.config.ssl = self._tls  # only so that the line says https
        super()._log_started_message(listeners)

    async def shutdown(self, sockets: Any = None) -> None:
        self.gate.stop()
        await super().shutdown(sockets)
