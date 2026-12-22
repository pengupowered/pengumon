"""A device (or whoever answers in its place) names the charset of its reply. Only a few cheap ones are taken: Python's
punycode decoder is quadratic (256 KiB took 12 s on the event loop, which no timeout can stop), so every reply's text
is made with pengumon.drivers.http's helper."""

import codecs
import json

import httpx
import pytest

from pengumon.capabilities import Capability
from pengumon.drivers.asuswrt import AsusWrtDriver
from pengumon.drivers.http import DeviceHttp, decode_text, text_encoding
from pengumon.engine.discovery import devices

from device_helpers import Clock
from test_docsis import _collector, _status_page
from test_openwrt import FakeUbus, build

EXPENSIVE = ["punycode", "Punycode", '"punycode"', "idna", "raw_unicode_escape", "utf-7", "rot13", "nonsense", ""]


def _type(charset: str, kind: str = "text/html") -> dict:
    return {"content-type": f"{kind}; charset={charset}"}


@pytest.mark.parametrize("charset", EXPENSIVE)
def test_a_charset_off_the_list_is_read_as_utf8(charset):
    headers = httpx.Headers(_type(charset))
    assert text_encoding(headers) == "utf-8"
    assert decode_text(headers, "caf\u00e9-abc".encode()) == "caf\u00e9-abc"


@pytest.mark.parametrize("charset", ["UTF-8", "us-ascii", "ISO-8859-1", "latin1", "windows-1252", '"cp1250"'])
def test_the_usual_charsets_are_taken(charset):
    name = text_encoding(httpx.Headers(_type(charset)))
    assert name == charset.strip('"').lower() and codecs.lookup(name)


def test_no_charset_and_bad_bytes():
    assert text_encoding(httpx.Headers()) == "utf-8"
    assert decode_text(httpx.Headers(), b"a\xffb") == "a\ufffdb"


@pytest.mark.parametrize("charset", ["punycode", "utf-7", "rot13"])
async def test_a_device_answers_text_never_uses_the_charset_it_names(charset):
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, content=b"<b>a+AOk-b</b>", headers=_type(charset))))
    http = DeviceHttp("http://192.0.2.1", lambda: client, driver="x")
    res = await http.get("page")
    assert res.encoding == "utf-8" and res.text == "<b>a+AOk-b</b>"


async def test_the_modem_reads_its_page_whatever_charset_it_names():
    collector = _collector()
    collector.driver.http.client._transport = httpx.MockTransport(
        lambda request: httpx.Response(200, content=_status_page().encode(), headers=_type("punycode")))
    snap = await collector.poll(force=True)
    assert snap.status == "healthy" and len(snap.channels) == 3


async def test_openwrt_reads_its_json_whatever_charset_it_names():
    ubus = FakeUbus()

    def punycode(request):
        answer = ubus(request)
        return httpx.Response(answer.status_code, content=answer.content, headers=_type("punycode", "application/json"))

    snap = await build(punycode).poll(force=True)
    assert snap.status == "healthy", snap.error_message


async def test_the_asus_login_reads_its_token_whatever_charset_it_names():
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(
        200, content=json.dumps({"asus_token": "t-1"}).encode(), headers=_type("punycode", "application/json"))))
    driver = AsusWrtDriver("http://192.168.1.1", "u", "p", client=client, clock=Clock())
    await driver._login()
    assert driver._token == "t-1"


async def test_discovery_reads_a_page_whatever_charset_it_names():
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(
        200, content=b"<title>Router-1</title>", headers=_type("punycode"))))
    async with client:
        page = await devices.fetch_page("192.168.1.1", client)
    assert page.title == "Router-1"
