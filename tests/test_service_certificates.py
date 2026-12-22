"""The certificates of host apps (services/certificates.py): what a real TLS check reads, one warning near the end and one when
it has expired, none twice (also after a restart), and never an incident of its own. The CA and certificates are made here."""

import asyncio
import datetime
import ipaddress
import json
import ssl

import httpx
import pytest

from pengumon.db.repository import DatabaseRepository
from pengumon.notify.policy import AlertPolicy
from pengumon.notify.settings import AlertsConfig
from pengumon.notify.webhook import json_payload
from pengumon.services import certificates
from pengumon.services.certificates import Certificate, CertificateWatch
from pengumon.services.checker import ServiceChecker
from pengumon.services.settings import ServiceCheckConfig, ServiceChecksConfig
from pengumon.services.summary import service_list

from test_notify_outbox import World

DAY = 86400.0
END = 100 * DAY
YEAR = Certificate(END - 365 * DAY, END, "old", "home-ca")
NEW = Certificate(90 * DAY, 455 * DAY, "new", "home-ca")


def app(n="a", **kw):
    return ServiceCheckConfig(id=f"app_{n}", name=f"App {str(n).upper()}", url="https://127.0.0.1:9443/health", **kw)


APP = app()


class Told:
    """The notifier's side: what was announced; `take` is a channel taking it at once, `refuse` one that will not."""

    def __init__(self, take=True, channels=True, refuse=False):
        self.said, self.take, self.channels, self.refuse, self.pointless, self.last = [], take, channels, refuse, [], None

    def __call__(self, services, key, expires_at, expired, authority, taken, lost, unanswered, without):
        if not self.channels:
            return False
        self.last, self.without = (taken, lost), without
        self.said.append(("+".join(s.id for s in services), "expired" if expired else "expiring", expires_at, authority))
        if self.refuse:
            lost()
        elif self.take:
            taken()
        return True

    @property
    def kinds(self):
        return [kind for _, kind, _, _ in self.said]


async def check(w, now, certificate=YEAR, services=(APP,), expired=False):
    """One round of checks."""
    for service in services:
        await w.seen(service, certificate, expired, now)
    await w.review(services, now)


async def refused(w, now, services=(APP,)):
    await check(w, now, None, services, expired=True)


def watcher(repo, told):
    return CertificateWatch(repo, told, told.pointless.append)


async def watch(repo, told, *days, **kw):
    w = watcher(repo, told)
    for day in days:
        await check(w, day * DAY, **kw)
    return w


async def test_one_warning_at_fourteen_days_and_one_when_it_expired(repo):
    told = Told()
    w = await watch(repo, told, 10, 85.9)
    assert told.said == []
    assert w.summary("app_a", 85.9 * DAY) == {"status": "ok", "expires_at": END, "days_left": 14, "authority": False}
    for day in (86.1, 87, 95, 99.9):
        await check(w, day * DAY)
    assert told.said == [("app_a", "expiring", END, False)]
    assert w.summary("app_a", 99.9 * DAY) == {"status": "expiring", "expires_at": END, "days_left": 0, "authority": False}
    for day in (100.1, 101, 150):  # the handshake fails now: no certificate, only the reason
        await refused(w, day * DAY)
    assert told.said[1:] == [("app_a", "expired", END, False)]
    assert w.summary("app_a", 101 * DAY)["status"] == "expired"


async def test_a_restart_repeats_nothing_that_a_channel_took(repo):
    told = Told()
    w = await watch(repo, told, 90, 90.1)
    await w.close()
    w = await watch(repo, told, 91, 99.9)
    assert len(told.said) == 1
    await refused(w, 101 * DAY)
    await w.close()
    w = watcher(repo, told)
    await refused(w, 102 * DAY)
    assert told.kinds == ["expiring", "expired"] and w.summary("app_a", 102 * DAY)["expires_at"] == END


async def test_a_warning_no_channel_took_is_said_again_after_a_restart(repo):
    told = Told(take=False)
    w = await watch(repo, told, 90, 91)
    assert len(told.said) == 1  # it waits for its channel: not said twice in one run
    await w.close()
    await watch(repo, told, 92)
    assert len(told.said) == 2


async def test_a_warning_a_channel_refused_is_said_again_a_day_later_without_a_restart(repo):
    told = Told(refuse=True)
    w = watcher(repo, told)
    for hour in range(60):
        await check(w, 90 * DAY + hour * 3600)
    assert len(told.said) == 3  # at 0, 24 and 48 hours
    told.refuse = False
    for hour in range(60, 200):
        await check(w, 90 * DAY + hour * 3600)
    assert len(told.said) == 4  # taken: that was it


async def test_a_warning_one_channel_took_is_not_said_again_because_another_refused_it(repo):
    told = Told(take=False)
    w = await watch(repo, told, 90)
    taken, lost = told.last
    lost()
    taken()
    for day in (91.5, 93):
        await check(w, day * DAY)
    assert len(told.said) == 1


async def _days(w, cw, days, certificate, service=APP):
    for _ in range(days * 24):
        await cw.seen(service, certificate, certificate is None, w.t.now)
        await cw.review([service], w.t.now)
        await w.wait(3600)


async def test_a_server_that_never_answers_gets_each_warning_three_times_in_all(repo):
    """Also over a restart; and when it expires that is news, with three tries of its own."""
    w = World(now=86.5 * DAY)
    seen = []

    def swallow(request):
        seen.append(request.headers["Title"])
        raise httpx.ReadTimeout("slow")
    w.net.answers["ntfy.example.com"] = swallow
    cw = CertificateWatch(repo, w.n.notify_certificate, w.n.forget_certificate)
    await _days(w, cw, 4, YEAR)
    assert len(seen) == 3
    await cw.close()
    cw = CertificateWatch(repo, w.n.notify_certificate, w.n.forget_certificate)
    await _days(w, cw, 4, YEAR)
    assert len(seen) == 3
    w.t.now = END + 3600
    await _days(w, cw, 5, None)
    assert len(seen) == 6 and all("expired" in t for t in seen[3:])
    await w.n.aclose()


async def test_only_the_channel_that_refused_is_asked_again_not_the_one_that_never_answered(repo):
    w = World(now=86.5 * DAY, home=True)

    def swallow(request):
        raise httpx.ReadError("cut")
    w.net.answers.update({"ntfy.example.com": swallow, "home.example.lan": 403})
    cw = CertificateWatch(repo, w.n.notify_certificate, w.n.forget_certificate)
    await _days(w, cw, 5, YEAR)
    assert w.net.attempts == {"ntfy.example.com": 3, "home.example.lan": 5}
    w.net.answers["home.example.lan"] = 200
    await _days(w, cw, 3, YEAR)
    assert w.net.attempts == {"ntfy.example.com": 3, "home.example.lan": 6} and len(w.net.home) == 1
    await w.n.aclose()


async def test_a_clock_that_was_far_ahead_does_not_silence_the_real_warnings(repo):
    told = Told()
    w = await watch(repo, told, 10)
    await refused(w, 410 * DAY)  # the clock is 400 days ahead for a minute
    assert told.kinds == ["expired"]
    for day in (10.1, 50, 86.1, 95):
        await check(w, day * DAY)
    await refused(w, 100.1 * DAY)
    await refused(w, 101 * DAY)
    assert told.kinds == ["expired", "expiring", "expired"]


async def test_a_clock_that_was_ahead_does_not_put_off_the_next_try_or_a_refusal(repo):
    told = Told(refuse=True)
    w = await watch(repo, told, 95)
    told.last[1]()
    w._warnings["old"].again_at = 500 * DAY  # refused while the clock was ahead
    await check(w, 95.1 * DAY)
    assert len(told.said) == 2
    told, other = Told(), app("z")
    w = watcher(repo, told)
    await refused(w, 700 * DAY, [other])
    await check(w, 10 * DAY, Certificate(0, 900 * DAY, "far", "ca"), [other])
    assert w._warnings == {}


async def test_with_no_channel_it_is_asked_again_later(repo):
    told = Told(channels=False)
    w = await watch(repo, told, 90)
    told.channels = True
    await check(w, 91 * DAY)
    assert len(told.said) == 1


async def test_one_certificate_on_many_apps_is_one_message(repo):
    told, apps = Told(), [app(k) for k in range(12)]
    w = await watch(repo, told, 90, 91, services=apps)
    assert told.said == [("+".join(a.id for a in apps), "expiring", END, False)]
    for hour in (1, 2):
        await refused(w, END + hour * 3600, apps)
    assert told.kinds == ["expiring", "expired"]  # (it was last seen nine days before: still the one it showed)


async def test_an_old_and_a_new_certificate_in_turn_warn_once(repo):
    told = Told()
    w = watcher(repo, told)
    for k in range(240):  # two backends, 30 s checks
        await check(w, 90 * DAY + k * 30, YEAR if k % 2 else NEW)
    assert told.kinds == ["expiring"]
    for k in range(240):
        await check(w, 99.99 * DAY + k * 30, YEAR if k % 2 else NEW)
    for k in range(240):  # the old one has expired: every other handshake fails
        now = END + 7200 + k * 30
        await (check(w, now, NEW) if k % 2 else refused(w, now))
    assert told.said == [("app_a", "expiring", END, False), ("app_a", "expired", END, False)]
    await w.close()
    w = await watch(repo, told, 101, certificate=NEW)
    await refused(w, 101.1 * DAY)
    assert len(told.said) == 2


async def test_two_that_take_turns_while_no_channel_answers_do_not_restart_the_warning(repo):
    told = Told(take=False)
    w = watcher(repo, told)
    for k in range(240):
        await check(w, 90 * DAY + k * 30, YEAR if k % 2 else NEW)
    assert len(told.said) == 1 and told.pointless == []


async def test_a_waiting_warning_is_dropped_when_the_certificate_was_renewed(repo):
    told = Told(take=False)
    w = await watch(repo, told, 90)
    for minutes in range(0, 90, 10):
        await check(w, 90.01 * DAY + minutes * 60, NEW)
    assert told.pointless == ["old"] and w.summary("app_a", 91 * DAY)["status"] == "ok"
    await check(w, 442 * DAY, NEW)
    assert told.said[1:] == [("app_a", "expiring", 455 * DAY, False)]


async def test_an_expired_ca_is_not_taken_for_the_certificate_of_the_app(repo):
    told, apps = Told(), [app("a"), app("b")]
    w = watcher(repo, told)
    for service, key in zip(apps, "xy"):
        await w.seen(service, Certificate(0, 300 * DAY, key, "home-ca"), False, 50 * DAY)
    await w.review(apps, 50 * DAY)
    for day in (51, 52):
        await refused(w, day * DAY, apps)
    assert told.said == [("app_a+app_b", "expired", None, True)]
    assert w.summary("app_a", 52 * DAY) == {"status": "expired", "expires_at": None, "days_left": None, "authority": True}
    for service, key in zip(apps, "xy"):  # the CA was renewed; the app's own warning still comes
        await w.seen(service, Certificate(0, 300 * DAY, key, "home-ca"), False, 290 * DAY)
    await w.review(apps, 290 * DAY)
    assert told.kinds == ["expired", "expiring", "expiring"]


async def test_apps_that_were_expired_from_the_start_are_one_message_that_does_not_guess(repo):
    told, apps = Told(), [app(k) for k in range(3)]
    w = watcher(repo, told)
    for day in (1, 2):
        await refused(w, day * DAY, apps)
    assert told.said == [("app_0+app_1+app_2", "expired", None, None)]


async def test_a_short_lived_certificate_does_not_warn_at_every_renewal(repo):
    told = Told()
    w = watcher(repo, told)
    for day in range(30):  # a home CA that renews a 3-day certificate daily
        await check(w, (day + 0.5) * DAY, Certificate(day * DAY, (day + 3) * DAY, f"day{day}"))
    assert told.said == []
    await check(w, 31.5 * DAY, Certificate(29 * DAY, 32 * DAY, "day29"))  # the renewal stopped
    assert len(told.said) == 1


async def test_notify_off_and_a_changed_address(repo):
    told = Told()
    await watch(repo, told, 90, services=(app(notify=False),))
    assert told.said == []
    w = await watch(repo, told, 90)
    await w.forget("app_a", 90 * DAY)
    assert w.summary("app_a", 90 * DAY) is None
    assert json.loads(await repo.get_meta(certificates.META_KEY)) == {"services": {}, "warnings": {}}


async def test_an_app_that_goes_leaves_the_warning_of_the_others(repo):
    told, apps = Told(take=False), [app("a"), app("b")]
    w = await watch(repo, told, 90, services=apps)
    await w.forget("app_a", 90 * DAY)
    assert told.pointless == []
    await w.forget("app_b", 90 * DAY)
    assert told.pointless == ["old"]


async def test_checks_side_by_side_read_what_was_stored_once(repo):
    await (await watch(repo, Told(), 90, services=[app("a"), app("b")])).close()
    told = Told()
    w = watcher(repo, told)
    await asyncio.gather(*(w.seen(s, YEAR, False, 91 * DAY) for s in (app("a"), app("b"))))
    await w.review([app("a"), app("b")], 91 * DAY)
    assert told.said == [] and w.summary("app_a", 91 * DAY) and w.summary("app_b", 91 * DAY)


async def test_unreadable_stored_state_only_costs_a_repeat(repo):
    for text in ("[]", "{", '{"services": {"app_a": [{}]}}', "null"):
        await repo.set_meta(certificates.META_KEY, text)
        told = Told()
        await watch(repo, told, 90)
        assert len(told.said) == 1


async def test_the_alerts_say_what_and_when_and_open_nothing():
    w = World(now=86 * DAY + 3600)
    log = []

    def warn(expired=False, services=(APP,), authority=False, ends=END, key="k"):
        kind = f"{key}:{'expired' if expired else 'expiring'}"
        return w.n.notify_certificate(services, key, ends, expired, authority, lambda: log.append(kind),
                                      lambda: log.append(f"lost {kind}"),
                                      lambda channel: log.append(f"unanswered {kind} {channel}"))
    assert warn()
    await w.drain()
    assert log == ["k:expiring"]
    w.net.cut()
    warn()
    await w.drain()
    warn(expired=True)
    await w.drain()
    assert w.waiting == 1 and log == ["k:expiring"]  # the newer news took the place of the older
    w.net.restore()
    await w.wait(30)
    assert w.net.public == ["Pengumon: the certificate of App A expires in 13 days",
                            "Pengumon: the certificate of App A has expired"] and log[1:] == ["k:expired"]
    assert "11 Apr 1970, 00:00" in w.net.got["ntfy.example.com"][0][1]
    w.net.cut()
    warn(expired=True)
    await w.drain()
    w.n.forget_certificate("k")
    assert w.waiting == 0
    w.net.restore()
    w.net.answers["ntfy.example.com"] = 403
    warn(key="m")
    await w.drain()
    assert log[2:] == ["lost m:expiring"]
    w.n.reconfigure(None, None, [], None, w.n.policy)
    assert warn() is False
    await w.n.aclose()


def test_the_json_payload():
    from pengumon.notify import messages
    policy = AlertPolicy(AlertsConfig(), "UTC")

    def body(services, expires_at, expired, authority, now=99.5 * DAY):
        return json_payload(messages.certificate(policy, services, "k", expires_at, expired, authority, now), None)
    soon = body([APP], END, False, False)
    assert (soon["event"], soon["severity"], soon["service_id"], soon["service_ids"], soon["expires_at"], soon["ended_at"],
            soon["incident_id"]) == ("certificate_expiring", "warning", "app_a", ["app_a"], "1970-04-11T00:00:00Z", None, None)
    assert "in less than a day" in soon["title"]
    many = body([app(k) for k in range(12)], END, False, False)
    assert "App 0 and 11 other apps" in many["title"] and "App 7, App 8" in many["message"] and len(many["service_ids"]) == 12
    assert "of App A and App B expires" in body([app("a"), app("b")], END, False, False)["title"]
    ca = body([APP], None, True, True)
    assert ca["event"] == "certificate_expired" and ca["expires_at"] is None and "CA certificate behind App A" in ca["title"]
    unsure = body([APP], None, True, None)
    assert "refused as expired" in unsure["title"] and "or the one of the authority" in unsure["message"]


# --- a real handshake -------------------------------------------------------------------------------------------------

def _home_ca(folder, days_left, ca_days=400):
    """(CA file, server context): a private CA and a certificate for 127.0.0.1 from it that ends in `days_left` days."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    now = datetime.datetime.now(datetime.timezone.utc)
    day = datetime.timedelta(days=1)

    def name(text):
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, text)])

    ca_key, key = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    ski = x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key())
    usage = dict.fromkeys(("digital_signature", "content_commitment", "key_encipherment", "data_encipherment", "key_agreement",
                           "encipher_only", "decipher_only"), False)
    ca = (x509.CertificateBuilder().subject_name(name("Example home CA")).issuer_name(name("Example home CA"))
          .public_key(ca_key.public_key()).serial_number(1).not_valid_before(now - 400 * day).not_valid_after(now + ca_days * day)
          .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
          .add_extension(x509.KeyUsage(key_cert_sign=True, crl_sign=True, **usage), critical=True)
          .add_extension(ski, critical=False).sign(ca_key, hashes.SHA256()))
    leaf = (x509.CertificateBuilder().subject_name(name("127.0.0.1")).issuer_name(ca.subject).public_key(key.public_key())
            .serial_number(2).not_valid_before(now - 300 * day).not_valid_after(now + days_left * day)
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ski), critical=False)
            .sign(ca_key, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    (folder / "ca.pem").write_bytes(ca.public_bytes(pem))
    (folder / "leaf.pem").write_bytes(leaf.public_bytes(pem) + key.private_bytes(
        pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(folder / "leaf.pem")
    return str(folder / "ca.pem"), context


@pytest.mark.parametrize("days_left, code, said, status", [
    (10.5, 200, "expiring", "expiring"), (10.5, 503, "expiring", "expiring"), (90, 200, None, "ok"),
    (-2, 200, "expired", "expired")])
async def test_a_check_reads_the_certificate_of_a_home_ca(tmp_path, days_left, code, said, status):
    ca, context = _home_ca(tmp_path, days_left)

    async def serve(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        writer.write(f"HTTP/1.1 {code} X\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok".encode())
        await writer.drain()
        writer.close()
    server = await asyncio.start_server(serve, "127.0.0.1", 0, ssl=context)
    port = server.sockets[0].getsockname()[1]
    repo = DatabaseRepository(db_path=str(tmp_path / "t.db"))
    await repo.initialize()
    told = Told()
    service = ServiceCheckConfig(id="app_a", name="App A", url=f"https://127.0.0.1:{port}/health", ca_file=ca)
    checker = ServiceChecker(ServiceChecksConfig(services=[service]), repo, on_certificate=told)
    try:
        await checker.poll()
        await checker.poll()
        assert told.kinds == ([said] if said else [])
        [shown] = await service_list(checker, repo)
        assert shown["certificate"]["status"] == status
        assert shown["certificate"]["days_left"] == (None if days_left < 0 else int(days_left) if days_left != 90 else 89)
        assert shown["status"] == ("degraded" if days_left < 0 or code != 200 else "up")
        assert await repo.service_incidents(limit=5) == []
    finally:
        await checker.aclose()
        server.close()
        await repo.close()


async def test_a_real_expired_ca_is_named_as_the_ca(tmp_path):
    """The same leaf, signed by a CA that was good for the first check and is not anymore."""
    ca, context = _home_ca(tmp_path, 200)
    repo = DatabaseRepository(db_path=str(tmp_path / "t.db"))
    await repo.initialize()

    async def serve(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 200 X\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
        await writer.drain()
        writer.close()
    server = await asyncio.start_server(serve, "127.0.0.1", 0, ssl=context)
    port = server.sockets[0].getsockname()[1]
    told = Told()
    service = ServiceCheckConfig(id="app_a", name="App A", url=f"https://127.0.0.1:{port}/health", ca_file=ca)
    checker = ServiceChecker(ServiceChecksConfig(services=[service]), repo, on_certificate=told)
    try:
        await checker.poll()
        assert told.said == []
        (tmp_path / "late").mkdir()
        expired_ca, late = _home_ca(tmp_path / "late", 200, ca_days=-1)
        server.close()
        server = await asyncio.start_server(serve, "127.0.0.1", port, ssl=late)
        service.ca_file = expired_ca
        checker._clients.pop("app_a")
        await checker.poll()
        assert told.said == [("app_a", "expired", None, True)]
        [shown] = await service_list(checker, repo)
        assert shown["certificate"]["authority"] is True and shown["certificate"]["days_left"] is None
    finally:
        await checker.aclose()
        server.close()
        await repo.close()


async def test_plain_http_has_no_certificate(repo):
    told = Told()
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200)))
    checker = ServiceChecker(ServiceChecksConfig(services=[APP]), repo, client_factory=lambda s: client, on_certificate=told)
    await checker.poll()
    [shown] = await service_list(checker, repo)
    assert shown["certificate"] is None and shown["status"] == "up" and told.said == []
    await checker.aclose()
