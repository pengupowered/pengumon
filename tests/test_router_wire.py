"""The AsusWRT driver on the wire, over real loopback sockets against a stand-in for the router's web server (one
request at a time, as the router's httpd serves them). Pins the request pattern that keeps the router's web server well: one
kept connection, one request at a time, every answer read to its end, the ports page once every 15 minutes (never with
every client list), and nothing more asked of a router that left a page unanswered. Nothing leaves the machine."""

import asyncio
import json
from urllib.parse import parse_qs, urlsplit

import pytest

from pengumon.capabilities import Capability
from pengumon.drivers import asuswrt_traffic as stats

from asuswrt_fake import APPGET, T0, fixture
from device_helpers import Clock, build_router

# 300 clients on two mesh nodes: an answer of about 50 KB, more than one read of the socket.
CLIENTS = {f"02:00:00:00:{i // 256:02x}:{i % 256:02x}": {
    "mac": f"02:00:00:00:{i // 256:02x}:{i % 256:02x}", "isOnline": "1", "name": f"host-{i}", "isWL": "2",
    "rssi": "-50", "amesh_papMac": "02:00:00:00:aa:01" if i % 2 else "02:00:00:00:bb:01", "vendor": "Example"}
    for i in range(300)}
HOOKS = {**APPGET, "get_clientlist()": {"get_clientlist": {**CLIENTS, "maclist": list(CLIENTS)}},
         "get_cfg_clientlist()": {"get_cfg_clientlist": [
             {"mac": "02:00:00:00:aa:01", "alias": "Main", "online": "1", "ap5g": "02:00:00:00:aa:01"},
             {"mac": "02:00:00:00:bb:01", "alias": "Den", "online": "1", "ap5g": "02:00:00:00:bb:01"}]}}
PAGES = {"/ajax_ethernet_ports.asp": fixture("ajax_ethernet_ports.asp"),
         "/ajax_coretmp.asp": fixture("ajax_coretmp.asp"),
         "/getWanTraffic.asp": "﻿var array_statistics = new Array();\narray_statistics = ;\n",
         "/getAppTraffic.asp": "﻿var array_statistics = new Array();\narray_statistics = ;\n"}
CLIENT_LIST_HOOKS = "netdev();cpu_usage();memory_usage();get_clientlist();uptime()"
COUNTER_HOOKS = "netdev();cpu_usage();memory_usage()"


class Httpd:
    """Serves one request at a time over every connection (a lock), like the router's httpd. Records each connection
    and request, and how many connections were open at once. `stall`: a path whose answer waits for `release`."""

    def __init__(self, stall=None):
        self.stall = stall
        self.release = asyncio.Event()
        self.connections = 0
        self.open = 0
        self.max_open = 0
        self.requests = []  # (connection number, method, path, hooks or "", HTTP version, Connection header)
        self._one_at_a_time = asyncio.Lock()

    async def handle(self, reader, writer):
        self.connections += 1
        number = self.connections
        self.open += 1
        self.max_open = max(self.max_open, self.open)
        try:
            while True:
                head = await reader.readuntil(b"\r\n\r\n")
                lines = head.decode().split("\r\n")
                method, target, version = lines[0].split(" ")
                headers = {k.lower(): v for k, v in (line.split(": ", 1) for line in lines[1:] if ": " in line)}
                body = await reader.readexactly(int(headers.get("content-length", "0")))
                path = urlsplit(target).path
                hooks = parse_qs(body.decode()).get("hook", [""])[0] if path == "/appGet.cgi" else ""
                self.requests.append((number, method, path, hooks, version, headers.get("connection")))
                async with self._one_at_a_time:
                    if path == self.stall:
                        await self.release.wait()
                    writer.write(self.answer(path, hooks))
                    await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            self.open -= 1
            writer.close()

    @staticmethod
    def answer(path, hooks):
        extra = b""
        if path == "/login.cgi":
            text, extra = '{"asus_token":"tok"}', b"Set-Cookie: asus_token=tok; HttpOnly\r\n"
        elif path == "/appGet.cgi":
            out = {}
            for hook in hooks.split(";"):
                out.update(HOOKS[hook])
            text = json.dumps(out)
        elif path in PAGES:
            text = PAGES[path]
        else:
            data = fixture("not_found_404.html").encode()
            return b"HTTP/1.1 404 Not Found\r\nContent-Length: %d\r\n\r\n" % len(data) + data
        data = text.encode()
        head = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n" % len(data)
        return head + extra + b"\r\n" + data


async def serve(httpd):
    server = await asyncio.start_server(httpd.handle, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1]


def router(port, clock, wall, **options):
    """The driver as config.yaml builds it (its own HTTP client, the default options unless given)."""
    return build_router(password="p", url=f"http://127.0.0.1:{port}", clock=clock, wall_clock=wall,
                        options=options).driver


def requests_of(httpd, since=0):
    """(method, path, hooks) of the requests from number `since` on."""
    return [(m, p, h) for _, m, p, h, _, _ in httpd.requests[since:]]


async def test_steady_polling_is_one_kept_connection_one_request_at_a_time_every_answer_read_whole():
    """1000 s of polls at 10 s: everything goes over the one connection opened at the start, which is only possible
    when every answer was read to its end (a connection left with part of an answer unread is closed, and the next
    request opens another). The client-list polls ask what the 0.26 build asked plus uptime() and the temperature page;
    the ports page only every 15 minutes (polls 0 and 90), never with every client list."""
    httpd = Httpd()
    server, port = await serve(httpd)
    clock = Clock(1000.0)
    wall = Clock(T0 + 19 * 60)
    driver = router(port, clock, wall)
    polls, results = [], []
    try:
        for _ in range(100):
            since = len(httpd.requests)
            try:
                results.append(await driver.poll())
            except Exception as e:  # (kept: the connections are checked first)
                results.append(e)
            polls.append(requests_of(httpd, since))
            clock.now += 10
            wall.now += 10
    finally:
        await driver.aclose()
        server.close()
    assert httpd.connections == 1 and httpd.max_open == 1  # (checked first: a half-read answer shows here)
    assert {(version, connection) for _, _, _, _, version, connection in httpd.requests} == {("HTTP/1.1", "keep-alive")}
    lists = [("POST", "/appGet.cgi", CLIENT_LIST_HOOKS), ("POST", "/appGet.cgi", "get_cfg_clientlist()")]
    ports, temp = ("GET", "/ajax_ethernet_ports.asp", ""), ("GET", "/ajax_coretmp.asp", "")
    own = [[r for r in p if not r[1].startswith("/get")] for p in polls]  # (the Traffic Analyzer has its own tests)
    assert polls[0] == [("POST", "/login.cgi", "")] + lists + [ports, temp, ("GET", "/getWanTraffic.asp", "")]
    assert own[90] == lists + [ports, temp]
    assert all(own[i] == lists + [temp] for i in range(6, 100, 6) if i != 90)
    assert all(p == [("POST", "/appGet.cgi", COUNTER_HOOKS)] for i, p in enumerate(own) if i % 6)
    assert [i for i, p in enumerate(polls) if ports in p] == [0, 90]
    assert all(not isinstance(r, Exception) and Capability.WAN_COUNTERS in r.readings for r in results), results
    assert len(results[0].readings[Capability.CLIENT_INVENTORY].clients) == 300


async def test_a_page_left_unanswered_ends_the_polls_requests_and_is_not_asked_for_again(monkeypatch):
    """The router's web server stuck on a page (here the temperature page): the poll gives the page up after its
    timeout, asks for nothing more (the traffic round is due, and waits), keeps what appGet read, and the page is not
    asked for again: the following client-list polls leave it out."""
    monkeypatch.setattr(stats, "PAGE_TIMEOUT_SECONDS", 0.3)
    httpd = Httpd(stall="/ajax_coretmp.asp")
    server, port = await serve(httpd)
    clock = Clock(1000.0)
    wall = Clock(T0 + 19 * 60)
    driver = router(port, clock, wall)
    try:
        first = await driver.poll()
        assert requests_of(httpd) == [("POST", "/login.cgi", ""), ("POST", "/appGet.cgi", CLIENT_LIST_HOOKS),
                                      ("POST", "/appGet.cgi", "get_cfg_clientlist()"),
                                      ("GET", "/ajax_ethernet_ports.asp", ""), ("GET", "/ajax_coretmp.asp", "")]
        assert Capability.CLIENT_INVENTORY in first.readings
        await asyncio.sleep(0.2)  # nothing else is sent once the poll is over either
        assert len(httpd.requests) == 5
        httpd.release.set()
        since = len(httpd.requests)
        for _ in range(13):
            clock.now += 10
            wall.now += 10
            await driver.poll()
    finally:
        httpd.release.set()
        await driver.aclose()
        server.close()
    later = requests_of(httpd, since)
    assert ("POST", "/appGet.cgi", CLIENT_LIST_HOOKS) in later and ("GET", "/getWanTraffic.asp", "") in later
    assert not [r for r in later if r[1] in ("/ajax_coretmp.asp", "/ajax_ethernet_ports.asp")]


@pytest.mark.parametrize("asked", [False, True])
async def test_the_ports_page_goes_on_the_wire_only_when_asked_for(asked):
    """wan_link_interval_seconds: 0 never asks for it; the default asks at the first poll."""
    httpd = Httpd()
    server, port = await serve(httpd)
    driver = router(port, Clock(1000.0), Clock(T0), **({} if asked else {"wan_link_interval_seconds": 0}))
    try:
        result = await driver.poll()
    finally:
        await driver.aclose()
        server.close()
    assert [r[2] for r in httpd.requests].count("/ajax_ethernet_ports.asp") == (1 if asked else 0)
    assert result.readings[Capability.ROUTER_SYSTEM].wan_link_mbps == (2500 if asked else None)
