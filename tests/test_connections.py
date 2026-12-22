"""The connection limits (pengumon.connections), with real sockets on loopback against the real server class and a small app.
Clients of different addresses are sockets bound to different 127.0.0.x. The time limits are the real ones, scaled down."""

import asyncio
import contextlib
import dataclasses
import logging
import random
import shutil
import socket
import ssl
import struct
import sys
import threading
import time

import pytest
from websockets.sync.client import connect as ws_connect

from pengumon import connections
from pengumon.connections import FREE_BYTES, GuardedServer, Limits
from pengumon.security import TRUSTED_PROXIES_ENV, fair_share_key
from test_access import _self_signed

T = 0.6  # each time limit in these tests
QUICK = Limits(close_seconds=T, header_seconds=T, body_stall_seconds=T, body_grace_seconds=T, body_min_rate=50_000)
BIG = b"b" * 8_000_000  # as the largest answers
BODY = 250_000  # just under PENGUMON_MAX_BODY_BYTES' default (262,144)

pytestmark = pytest.mark.skipif(sys.platform == "darwin", reason="macOS has only 127.0.0.1 on loopback")


@pytest.fixture(autouse=True)
def _one_local_address_and_no_log_line(monkeypatch):
    """Only 127.0.0.1 is this computer itself; the other 127.0.0.x stand for other computers. The log line, which empties
    the counts these tests read, comes later than any of them ends."""
    monkeypatch.setattr(connections, "_LOG_DELAY_SECONDS", 60)
    monkeypatch.setattr(connections, "_is_loopback", lambda host: host == "127.0.0.1")


async def app(scope, receive, send):
    if scope["type"] == "lifespan":
        while True:
            message = await receive()
            await send({"type": message["type"] + ".complete"})
            if message["type"] == "lifespan.shutdown":
                return
    if scope["type"] == "websocket":
        await receive()
        await send({"type": "websocket.accept"})
        while (message := await receive())["type"] == "websocket.receive":
            await send({"type": "websocket.send", "text": message["text"]})
        return
    path, size, more = scope["path"], 0, True
    if path == "/unread":  # an app that answers late, without looking at the body
        await asyncio.sleep(2 * T)
        more = False
    if path == "/late":  # an app that does not take the body at once
        await asyncio.sleep(3 * T)
    while more and path != "/early":
        message = await receive()
        if message["type"] == "http.disconnect":
            return
        size, more = size + len(message.get("body", b"")), message.get("more_body", False)
    parts = [str(size).encode()]
    if path == "/stream":
        parts = [b"."] * 8
    if path == "/big":
        parts = [BIG]
    if path == "/pieces":  # a longer answer, as a backup: begun, and its large piece a little later
        parts = [b".", BIG]
    await send({"type": "http.response.start", "status": 200,
                "headers": [(b"content-length", str(sum(map(len, parts))).encode())]})
    for i, part in enumerate(parts):
        if path == "/stream" or (path == "/pieces" and i):
            await asyncio.sleep(T / 2)
        await send({"type": "http.response.body", "body": part, "more_body": i < len(parts) - 1})


@contextlib.contextmanager
def serving(limits=QUICK, **options):
    server = GuardedServer(app, limits, host="127.0.0.1", port=0, log_config=None, **options)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    wait_for(lambda: server.started)
    server.port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield server
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        assert not thread.is_alive()


def wait_for(true, seconds=5.0):
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end
        time.sleep(0.01)


@pytest.fixture(scope="module")
def certificate(tmp_path_factory):
    """(the server's options, the client's context) for HTTPS with a throwaway certificate."""
    if shutil.which("openssl") is None:
        pytest.skip("needs the openssl tool to make a test certificate")
    cert, key = _self_signed(tmp_path_factory.mktemp("certificate"))
    return {"ssl_certfile": str(cert), "ssl_keyfile": str(key)}, ssl.create_default_context(cafile=str(cert))


@pytest.fixture(params=["http", "https"])
def scheme(request):
    """(the server's options, the client's context) for each of the two."""
    return ({}, None) if request.param == "http" else request.getfixturevalue("certificate")


def dial(server, data=b"", address="127.0.0.1", context=None, receive_buffer=None):
    """`receive_buffer`: a fixed size for the system's buffer on this side, which otherwise grows with the machine's settings."""
    s = socket.socket()
    s.settimeout(5)
    if receive_buffer is not None:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, receive_buffer)
    s.bind((address, 0))
    s.connect(("127.0.0.1", server.port))
    if context is not None:
        s = context.wrap_socket(s, server_hostname="127.0.0.1")
    if data:
        s.sendall(data)
    return s


def read_all(s):
    """What the server sends until it closes (b"" when it just closes)."""
    data = b""
    with contextlib.suppress(ConnectionError):
        while chunk := s.recv(65536):
            data += chunk
    return data


def read_answer(s):
    """One whole answer of the app (head and body), on a connection that may stay open."""
    data = b""
    while b"\r\n\r\n" not in data:
        data += s.recv(1000) or pytest.fail(f"closed after {data!r}")
    head, body = data.split(b"\r\n\r\n", 1)
    length = int(head.lower().split(b"content-length: ")[1].split(b"\r\n")[0])
    while len(body) < length:
        body += s.recv(1000) or pytest.fail("closed inside the body")
    return head + b"\r\n\r\n" + body


def read_start(s):
    return s.recv(len(BUSY)).decode()


def get(server, address="127.0.0.1", path="/"):
    """The first line of the answer to a plain GET."""
    with contextlib.suppress(ConnectionError), dial(server, address=address) as s:
        s.sendall(f"GET {path} HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n".encode())
        return read_all(s).split(b"\r\n")[0].decode()
    return ""


def post(length, path="/"):
    return f"POST {path} HTTP/1.1\r\nHost: x\r\nContent-Length: {length}\r\n\r\n".encode()


OK = "HTTP/1.1 200 OK"
BUSY = "HTTP/1.1 503 Service Unavailable"


# --- deadlines ----------------------------------------------------------------------------------------------------

def test_unfinished_headers_are_ended_even_when_they_trickle():
    with serving() as server:
        started = time.monotonic()
        s = dial(server, b"GET / HTTP/1.1\r\n")
        with contextlib.suppress(OSError):
            for _ in range(int(6 * T / 0.1)):
                s.sendall(b"X-A: b\r\n")
                time.sleep(0.1)
                s.setblocking(False)
                try:
                    if s.recv(1000, socket.MSG_PEEK) is not None:
                        break
                except BlockingIOError:
                    pass
                finally:
                    s.settimeout(5)
        assert T * 0.9 < time.monotonic() - started < 3 * T
        assert read_all(s).startswith(b"HTTP/1.1 408 ")
        assert server.gate.open == 0 and get(server) == OK


def test_a_connection_that_sends_nothing_is_closed_without_a_word():
    with serving() as server, dial(server) as s:
        assert read_all(s) == b""
        assert not server.gate._refused


@pytest.mark.parametrize("sent, trickle", [(BODY - 1000, b""), (10, b"x")], ids=["stops", "trickles"])
def test_a_body_that_stops_or_trickles_is_ended_and_what_it_held_is_free(sent, trickle):
    with serving() as server:
        s = dial(server, post(BODY) + b"x" * sent)
        started = time.monotonic()
        if sent > FREE_BYTES:
            wait_for(lambda: server.gate.received.held > 0)
        s.settimeout(0.1)
        while True:
            try:
                answer = s.recv(1000)
                break
            except TimeoutError:
                assert time.monotonic() - started < 4 * T
                if trickle:
                    s.sendall(trickle)
        assert answer.startswith(b"HTTP/1.1 408 ") and time.monotonic() - started > T * 0.9
        wait_for(lambda: (server.gate.open, server.gate.received.held) == (0, 0))
        assert not server.gate.open_by and not server.gate.received.by


def test_the_rest_of_an_answered_request_is_not_awaited_for_ever():
    with serving() as server:
        s = dial(server, post(10**9, "/early"))
        assert read_answer(s).startswith(b"HTTP/1.1 200 ")
        started = time.monotonic()
        with pytest.raises(OSError):
            while time.monotonic() - started < 4 * T:
                s.sendall(b"x" * 1000)
                time.sleep(0.05)
        assert server.gate.received.held == 0


def test_a_large_upload_over_a_slow_link_gets_through():
    with serving() as server, dial(server, post(BODY)) as s:
        started = time.monotonic()
        for i in range(0, BODY, 5000):  # about 90 KB a second: many times the time limits, above the least rate
            s.sendall(b"x" * min(5000, BODY - i))
            time.sleep(0.055)
        assert time.monotonic() - started > 3 * T
        assert read_answer(s).endswith(str(BODY).encode())


def test_an_app_slow_to_take_the_body_or_to_answer_is_not_the_clients_fault():
    with serving() as server:
        with dial(server, post(BODY, "/late") + b"x" * BODY) as s:
            assert read_answer(s).endswith(str(BODY).encode())
        with dial(server, b"GET /stream HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n") as s:
            assert read_all(s).endswith(b"." * 8)


def test_keep_alive_stays_uvicorns_and_the_next_request_has_its_own_deadline():
    with serving(timeout_keep_alive=3) as server, dial(server) as s:
        for _ in range(3):  # idle for longer than the header limit between requests
            s.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
            assert read_answer(s).startswith(b"HTTP/1.1 200 ")
            time.sleep(1.5 * T)
        started = time.monotonic()
        s.sendall(b"GET / HT")
        assert read_all(s).startswith(b"HTTP/1.1 408 ") and time.monotonic() - started < 3 * T


def test_a_websocket_outlives_every_deadline_and_keeps_its_place_until_it_closes():
    with serving() as server:
        with ws_connect(f"ws://127.0.0.1:{server.port}/ws") as ws:
            time.sleep(4 * T)
            ws.send("still here")
            assert ws.recv(timeout=5) == "still here"
            assert server.gate.open == 1
        wait_for(lambda: server.gate.open == 0)


# --- caps ---------------------------------------------------------------------------------------------------------

def patient(**changes):
    return dataclasses.replace(QUICK, header_seconds=30, **changes)


def hold(server, count, address):
    before = server.gate.open
    held = [dial(server, b"GET /", address) for _ in range(count)]
    wait_for(lambda: server.gate.open == before + count)
    return held


def test_one_address_at_its_cap_is_refused_and_the_others_are_not():
    with serving(patient(per_address=3)) as server:
        held = hold(server, 3, "127.0.0.2")
        assert get(server, "127.0.0.2") in (BUSY, "")  # ("": reset before the answer was read)
        assert get(server, "127.0.0.3") == OK and get(server) == OK
        held.pop().close()
        wait_for(lambda: server.gate.open == 2)
        assert get(server, "127.0.0.2") == OK


def test_the_total_is_capped_and_this_computer_still_gets_in():
    with serving(patient(connections=6, loopback_reserve=2, per_address=3)) as server:
        held = hold(server, 3, "127.0.0.2") + hold(server, 1, "127.0.0.3")
        assert get(server, "127.0.0.4") in (BUSY, "")
        assert get(server) == OK
        held += hold(server, 2, "127.0.0.1")
        assert get(server) in (BUSY, "")  # the reserve is part of the total


def test_a_websocket_counts_towards_its_address():
    with serving(patient(per_address=1)) as server:
        with ws_connect(f"ws://127.0.0.1:{server.port}/ws", sock=dial(server, address="127.0.0.2")):
            assert get(server, "127.0.0.2") in (BUSY, "")
        wait_for(lambda: server.gate.open == 0)
        assert get(server, "127.0.0.2") == OK


def test_this_computer_itself_has_no_cap_of_its_own():
    """A local health check beside a local reverse proxy (or a tunnel) that nobody named and that holds many."""
    with serving(patient(per_address=2)) as server:
        held = hold(server, 6, "127.0.0.1")
        assert get(server) == OK and len(held) == 6


def test_a_trusted_proxy_is_held_to_the_total_only(monkeypatch):
    monkeypatch.setenv(TRUSTED_PROXIES_ENV, "127.0.0.2, 127.1.0.0/16")
    monkeypatch.setattr(connections, "_is_loopback", lambda host: False)
    with serving(patient(connections=8, loopback_reserve=0, per_address=2)) as server:
        held = hold(server, 5, "127.0.0.2") + hold(server, 1, "127.1.2.3")
        assert get(server, "127.0.0.2") == OK
        held += hold(server, 2, "127.0.0.2")
        assert get(server, "127.0.0.2") in (BUSY, "")


@pytest.mark.parametrize("changes", [{"held_per_address": 300_000}, {"held_bytes": 300_000}], ids=["address", "total"])
def test_the_bytes_held_for_unfinished_requests_are_bounded_and_small_requests_go_on(changes):
    with serving(patient(body_stall_seconds=30, body_grace_seconds=30, **changes)) as server:
        first = dial(server, post(BODY) + b"x" * (BODY - 1), "127.0.0.2")
        wait_for(lambda: server.gate.received.held > BODY - FREE_BYTES)
        other = "127.0.0.2" if "held_per_address" in changes else "127.0.0.3"
        with dial(server, address=other) as second:
            with contextlib.suppress(ConnectionError):
                second.sendall(post(BODY) + b"x" * BODY)
            assert read_all(second).split(b"\r\n")[0].decode() in (BUSY, "")
        assert server.gate._refused == {"memory": 1} and server.gate.received.held <= 300_000
        assert get(server, other) == OK
        first.sendall(b"x")  # and the one that was there first is served
        assert read_answer(first).endswith(str(BODY).encode())


def test_a_raised_body_limit_raises_the_bytes_held():
    assert Limits.for_body(256 * 1024) == Limits()
    raised = Limits.for_body(50_000_000)
    assert raised.held_per_address == 100_000_000 and raised.held_bytes == 400_000_000


def test_what_counts_as_one_client(monkeypatch):
    monkeypatch.setenv(TRUSTED_PROXIES_ENV, "192.0.2.1,2001:db8:1::/48,nonsense")
    assert fair_share_key("192.0.2.1") is None and fair_share_key("2001:db8:1::5") is None
    assert fair_share_key(None) is None
    assert fair_share_key("192.0.2.2") == "192.0.2.2"
    assert fair_share_key("2001:db8:2::5") == fair_share_key("2001:db8:2::6") != fair_share_key("2001:db8:3::5")


# --- headers ------------------------------------------------------------------------------------------------------

LARGE = "HTTP/1.1 431 Request Header Fields Too Large"


def with_headers(count, size=2, start=b"GET / HTTP/1.1"):
    return start + b"\r\nHost: x\r\n" + b"".join(b"a:" + b"c" * (size - 2) + b"\r\n" for _ in range(count)) + b"\r\n"


def test_too_many_or_too_large_headers_are_refused_before_they_are_parsed():
    with serving() as server:
        for request in (with_headers(20_000), with_headers(110), with_headers(1, 40_000), with_headers(20_000)[:-2],
                        with_headers(1, 100_000)[:-2]):
            with dial(server, request) as s:
                assert read_all(s).split(b"\r\n")[0].decode() in (LARGE, "")  # ("": reset before it was read)
        assert server.gate._refused == {"large_headers": 5}
        with dial(server, with_headers(110)) as s:  # small enough to be read whole, so its answer always arrives
            assert read_all(s).startswith(LARGE.encode())


def test_a_browsers_large_cookies_and_a_proxys_headers_are_fine():
    with serving() as server, dial(server) as s:
        for request in (with_headers(90, 20), with_headers(3, 9_000)):
            s.sendall(request)
            assert read_answer(s).startswith(OK.encode())


def test_the_header_limit_holds_for_a_waiting_next_request_and_for_trailers():
    chunked = b"POST / HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n1\r\nx\r\n0\r\n"
    with serving() as server:
        with dial(server, b"GET / HTTP/1.1\r\nHost: x\r\n\r\n" + with_headers(200)) as s:
            answers = read_all(s)
            assert answers.startswith(OK.encode()) and LARGE.encode() in answers
        with dial(server, chunked + b"a:\r\n" * 200 + b"\r\n") as s:
            assert read_all(s).startswith(LARGE.encode())
        with dial(server, chunked + b"a: b\r\n\r\n" + b"GET / HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n") as s:
            assert read_all(s).count(OK.encode()) == 2
        wait_for(lambda: server.gate.open == 0)


# --- answers nobody takes, and connections that do not end ----------------------------------------------------------

BIG_GET = b"GET /big HTTP/1.1\r\nHost: x\r\n\r\n"


def test_an_answer_that_nobody_takes_is_cut_and_a_slow_one_is_not(scheme):
    options, context = scheme
    with serving(dataclasses.replace(QUICK, answer_stall_seconds=2 * T), timeout_keep_alive=0.2, **options) as server:
        idle = dial(server, BIG_GET, context=context)
        wait_for(lambda: server.gate.unsent.held > 5_000_000)
        time.sleep(0.2)  # it is handed to the system in parts, not all at once: no second copy of 8 MB
        assert all(c._to_send() < 1_000_000 for c in list(server.server_state.connections))
        started, size = time.monotonic(), 0
        with dial(server, BIG_GET, context=context) as s:
            while size < len(BIG):
                data = s.recv(100_000)
                assert data, f"cut after {size} bytes"
                size += len(data)
                time.sleep(max(0, started + size / 1_600_000 - time.monotonic()))
        assert time.monotonic() - started > 7 * T  # far longer than any limit, and after uvicorn's close()
        assert server.gate._refused == {"unread_answer": 1}
        wait_for(lambda: (server.gate.open, server.gate.unsent.held) == (0, 0))
        idle.close()


def test_the_end_of_an_https_answer_still_arrives_when_the_server_has_closed(certificate):
    """asyncio's TLS gives a closing connection a limit of its own, which must not cut a client that pauses."""
    options, context = certificate
    with serving(dataclasses.replace(QUICK, answer_stall_seconds=30), **options) as server:
        with dial(server, BIG_GET.replace(b"\r\n\r\n", b"\r\nConnection: close\r\n\r\n"), context=context,
                  receive_buffer=65536) as s:  # (small: the answer's end is still here when the server closes)
            wait_for(lambda: server.server_state.connections)
            connection, size = next(iter(server.server_state.connections)), 0
            while not connection.transport.is_closing():
                size += len(s.recv(20_000))
                time.sleep(0.001)
            assert connection._to_send() > 0
            time.sleep(3 * T)
            assert size + len(read_all(s)) > len(BIG)


@pytest.mark.parametrize("changes", [{"unsent_per_address": 20_000_000}, {"unsent_bytes": 20_000_000}], ids=["address", "total"])
def test_the_bytes_of_answers_waiting_are_bounded(changes, scheme):
    options, context = scheme
    with serving(patient(**changes), **options) as server:
        waiting = [dial(server, BIG_GET, "127.0.0.2", context) for _ in range(5)]
        wait_for(lambda: server.gate._refused == {"memory": 3})
        assert sum(read_start(s) == BUSY for s in waiting) == 3
        assert 10_000_000 < server.gate.unsent.held <= 20_000_000 and len(waiting) == 5
        if "unsent_per_address" in changes:
            with dial(server, BIG_GET, "127.0.0.3", context) as s:
                size = 0
                while size < len(BIG):
                    size += len(s.recv(1_000_000)) or pytest.fail("cut")


def test_an_answer_already_begun_waits_for_room_instead_of_being_dropped(scheme):
    options, context = scheme
    with serving(patient(unsent_bytes=len(BIG) + 1000), **options) as server:
        backup = dial(server, b"GET /pieces HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n", context=context)
        other = dial(server, b"GET /big HTTP/1.1\r\nHost: x\r\n\r\n", "127.0.0.2", context)
        wait_for(lambda: server.gate.unsent.held == len(BIG))
        time.sleep(2 * T)  # the backup's large piece is due and finds no room
        assert server.gate.open == 2 and not server.gate._refused
        other.close()
        assert read_all(backup).endswith(b"\r\n\r\n." + BIG)
        wait_for(lambda: server.gate.unsent.held == 0)


def test_what_requests_held_is_free_after_each_answer(scheme):
    """Many requests on one connection. Fails when uvicorn no longer calls on_response_complete."""
    options, context = scheme
    with serving(patient(held_per_address=300_000), **options) as server, dial(server, context=context) as s:
        for _ in range(30):
            s.sendall(post(100_000) + b"x" * 100_000)
            assert read_answer(s).endswith(b"100000")
            wait_for(lambda: server.gate.received.held == 0)
        s.sendall(BIG_GET)
        assert len(read_answer(s)) > len(BIG)
        wait_for(lambda: server.gate.unsent.held == 0)
        assert server.gate.open == 1 and not server.gate._refused


def test_a_client_gone_before_an_answer_that_closes_leaves_nothing_behind(scheme):
    """Over HTTPS asyncio never ends such a connection by itself (reading was paused when the client left)."""
    options, context = scheme
    request = b"GET /unread HTTP/1.1\r\nHost: x\r\nConnection: close\r\nContent-Length: 100000\r\n\r\n" + b"x" * 100_000
    with serving(patient(body_stall_seconds=30, body_grace_seconds=30), **options) as server:
        for _ in range(3):
            dial(server, request, context=context).close()
        wait_for(lambda: server.gate.open == 0, 10)
        assert not server.server_state.connections and not server.gate._refused


def test_the_places_are_all_free_after_clients_that_leave_at_any_point(scheme):
    options, context = scheme
    requests = [post(BODY, path) + b"x" * BODY for path in ("/", "/early", "/unread", "/late")] + [
        BIG_GET, BIG_GET * 5, b"GET /stream HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n", with_headers(300),
        b"GET /ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
        b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n\x81\x85\0\0\0\0hello"]
    limits = dataclasses.replace(QUICK, answer_stall_seconds=2 * T, held_bytes=2_000_000, unsent_bytes=40_000_000)

    def client(seed):
        rnd, end = random.Random(seed), time.monotonic() + 4
        while time.monotonic() < end:
            with contextlib.suppress(OSError), dial(server, address=f"127.0.0.{2 + seed % 4}") as raw:
                raw.settimeout(1)
                if rnd.random() < 0.3:  # leave with a reset
                    raw.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                if rnd.random() < 0.1:
                    raw.sendall(rnd.randbytes(200))
                    continue
                s = raw if context is None else context.wrap_socket(raw, server_hostname="127.0.0.1")
                with s:
                    for _ in range(rnd.randint(0, 3)):
                        data = rnd.choice(requests)
                        s.sendall(data if rnd.random() < 0.6 else data[:rnd.randrange(len(data))])
                        if rnd.random() < 0.6:
                            s.recv(rnd.choice([1, 100_000]))

    with serving(limits, timeout_keep_alive=1, **options) as server:
        threads = [threading.Thread(target=client, args=(seed,)) for seed in range(24)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(15)
        gate = server.gate
        wait_for(lambda: gate.open == 0, 12)
        assert (gate.received.held, gate.unsent.held) == (0, 0)
        assert not gate.open_by and not gate.received.by and not gate.unsent.by and not gate.handshakes


def test_a_stop_waits_neither_for_an_answer_nobody_takes_nor_for_a_silent_handshake(certificate):
    options, context = certificate
    limits = patient(answer_stall_seconds=30)
    for given, held in ((options, [None, context]), ({}, [None])):
        with serving(limits, **given) as server:
            silent = [dial(server, BIG_GET if c or not given else b"", context=c) for c in held]
            wait_for(lambda: server.gate.unsent.held > 5_000_000 and server.gate.open == len(held))
            started = time.monotonic()
            server.should_exit = True
            wait_for(lambda: server.gate.open == 0, 10)
            assert time.monotonic() - started < 5 * T and len(silent) == len(held)


# --- the log ------------------------------------------------------------------------------------------------------

def test_a_flood_of_refusals_is_one_log_line_with_the_counts(monkeypatch, caplog):
    monkeypatch.setattr(connections, "_LOG_DELAY_SECONDS", 0.3)
    with caplog.at_level(logging.INFO), serving(patient(per_address=2)) as server:
        held = hold(server, 2, "127.0.0.2")
        for _ in range(50):
            get(server, "127.0.0.2")
        time.sleep(0.5)
        for _ in range(20):
            get(server, "127.0.0.2")
        time.sleep(0.5)
        lines = [r for r in caplog.records if r.levelno >= logging.WARNING]
        assert len(lines) == 1 and lines[0].name == "pengumon.connections", [r.getMessage() for r in lines]
        assert "127.0.0" not in lines[0].getMessage() + repr(lines[0].__dict__.get("pengumon_context"))
        assert server.gate._refused["too_many_from_address"] >= 20  # counted, for the next line
        assert len(held) == 2


# --- HTTPS --------------------------------------------------------------------------------------------------------

def test_https_has_the_same_limits_and_an_unfinished_handshake_counts(certificate, caplog):
    options, context = certificate

    def secure(server, data=b"", address="127.0.0.1"):
        return dial(server, data, address, context)

    with caplog.at_level(logging.INFO), serving(dataclasses.replace(QUICK, per_address=3), **options) as server:
        assert any("https://127.0.0.1" in r.getMessage() for r in caplog.records)
        silent = [dial(server, address="127.0.0.2") for _ in range(3)]  # never begin the handshake
        wait_for(lambda: server.gate.open == 3)
        with pytest.raises(OSError):
            secure(server, address="127.0.0.2")
        with secure(server, post(BODY) + b"x" * BODY) as s:
            assert read_answer(s).startswith(b"HTTP/1.1 200 ")
        assert read_all(silent[0]) == b""
        wait_for(lambda: server.gate.open == 0)
        with secure(server, b"GET / HT") as s:
            assert read_answer(s).startswith(b"HTTP/1.1 408 ")
        with dial(server, b"GET / HTTP/1.1\r\nHost: x\r\n\r\n") as s:  # plain HTTP on the HTTPS port
            assert b"200" not in read_all(s)
        with ws_connect(f"wss://127.0.0.1:{server.port}/ws", ssl=context) as ws:
            time.sleep(3 * T)
            ws.send("still here")
            assert ws.recv(timeout=5) == "still here" and server.gate.open == 1
        wait_for(lambda: server.gate.open == 0)
