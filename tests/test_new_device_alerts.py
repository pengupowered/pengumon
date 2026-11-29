"""New-device alerts, the notify half (notify/notifier.py, notify/messages.py, notify/webhook.py): when they go out, what
they say, and the webhook payload. Made-up data: MACs 02:00:5E:... (private) and AC:DE:48:... (not), IPs 192.0.2.x."""

import httpx
import pytest

import obs_helpers
from pengumon.capabilities import BAND_5G, Client
from pengumon.clients.alert_queue import DeviceAlertQueue
from pengumon.clients.privacy import alert_details
from pengumon.clients.seen import Sighting
from pengumon.notify import messages
from pengumon.notify.delivery import send_ntfy
from pengumon.notify.policy import AlertPolicy, Timing
from pengumon.notify.settings import AlertsConfig, NewDeviceAlerts
from test_notify_rules import BERLIN, QUIET, at, make
from test_webhooks import LINK, _sender

obs_helpers.install()
NOW = at(2026, 11, 23, 14, 40, BERLIN)


def test_new_devices_are_on_by_default_and_follow_quiet_hours():
    assert AlertsConfig().new_devices == NewDeviceAlerts(enabled=True, follow_quiet_hours=True)
    assert AlertPolicy(AlertsConfig(new_devices={"enabled": False}), "UTC").new_devices.enabled is False


def test_day_clock_text_names_the_day_only_when_it_is_not_today():
    policy = AlertPolicy(AlertsConfig(), BERLIN)
    now = at(2026, 11, 23, 15, 0, BERLIN)
    assert policy.day_clock_text(at(2026, 11, 23, 14, 32, BERLIN), now) == "14:32"
    assert policy.day_clock_text(at(2026, 11, 21, 9, 5, BERLIN), now) == "21 Nov 09:05"
    assert policy.day_clock_text(at(2026, 11, 22, 23, 59, BERLIN), now) == "22 Nov 23:59"


# --- the texts ------------------------------------------------------------------------------------------------------

def sighting(n=1, mac=None, vendor="Example Corp", seen=None, first=None, returning=False, node="Study", band=BAND_5G,
             connection="wifi", private=True, label=("Pixel",), ip=True):
    mac = mac or "02:00:5E:10:00:%02X" % n
    client = Client(key=mac, mac=mac, vendor=vendor, ip=f"192.0.2.{50 + n}" if ip else None, label_parts=label,
                    band=band, connection=connection)
    seen = seen if seen is not None else at(2026, 11, 23, 14, 32, BERLIN)
    return Sighting(mac, client, node, private, first if first is not None else seen, seen, returning)


class Listener(DeviceAlertQueue):
    """The tracker's queue (clients/alert_queue.py) with a recording owner: what the notifier reports is in `sent` and
    `dropped`."""

    def __init__(self, full=True, names=None):
        super().__init__()
        self.full, self.names, self.sent, self.dropped = full, names or {}, [], []
        self.bind(lambda: self.full, lambda: self.names, lambda keys, at: self.sent.append((list(keys), at)),
                  lambda keys: self.dropped.append(list(keys)))


def queue_up(notifier, sightings, queue):
    """What the tracker does for a new device: queue it and ask the notifier to send what waits."""
    queue.add(sightings)
    notifier.schedule_devices_new(queue)


def policy(**alerts):
    return AlertPolicy(AlertsConfig(**alerts), BERLIN)


def test_one_new_device_is_sent_at_once_with_full_details():
    n, t, sent = make(NOW, BERLIN)
    listener = Listener()
    queue_up(n, [sighting()], listener)
    [alert] = sent
    assert alert.title == "Pengumon: new device on your network"
    assert alert.message == ("Pixel \u00b7 Example Corp\n02:00:5E:10:00:01 (private address)\nIP 192.0.2.51 \u00b7 5 GHz\n"
                             "Node: Study\nFirst seen 14:32")
    assert (alert.page, alert.severity, alert.tags, alert.priority, alert.event) == (
        "#new-devices", "info", "new", "default", "device_new")
    assert alert.started_at == at(2026, 11, 23, 14, 32, BERLIN)
    assert listener.sent == [(["02:00:5E:10:00:01"], NOW)] and n.pending_count() == 0


def test_a_device_without_a_name_maker_ip_or_band_leaves_those_lines_out():
    full = messages.devices_new(policy(), [sighting(vendor=None, label=(), ip=False, band=None, connection="wired",
                                                    node=None, private=False, mac="AC:DE:48:00:00:09")],
                                True, {}, Timing(NOW), NOW)
    assert full.message == "Device (\u20260009)\nAC:DE:48:00:00:09\nWired\nFirst seen 14:32"


def test_devices_of_one_reading_go_out_as_one_message():
    n, t, sent = make(NOW, BERLIN)
    queue_up(n, [sighting(1), sighting(2, mac="AC:DE:48:00:00:02", vendor="Acme", label=(), private=False,
                                                band="2.4 GHz", node=None)], Listener())
    [alert] = sent
    assert alert.title == "Pengumon: 2 new devices on your network"
    assert alert.message == ("Pixel \u00b7 Example Corp, 14:32\n02:00:5E:10:00:01 (private address)\nIP 192.0.2.51 \u00b7 5 GHz\n"
                             "Node: Study\n\nAcme (\u20260002), 14:32\nAC:DE:48:00:00:02\nIP 192.0.2.52 \u00b7 2.4 GHz")
    assert [d["mac_suffix"] for d in alert.devices] == ["0001", "0002"]


def test_quiet_hours_hold_new_devices_and_send_one_digest_at_their_end():
    night = at(2026, 11, 23, 23, 14, BERLIN)
    n, t, sent = make(night, BERLIN, quiet_hours=QUIET)
    listener = Listener()
    queue_up(n, [sighting(1, seen=night)], listener)
    t.after(1000)
    queue_up(n, [sighting(2, mac="AC:DE:48:00:00:02", vendor="Acme", label=(), private=False, band="2.4 GHz",
                                   node=None, seen=night + 1000)], listener)
    assert sent == [] and n.pending_count() == 1 and listener.sent == []
    t.to(at(2026, 11, 24, 7, 0, BERLIN))
    [alert] = sent
    assert alert.title == "Pengumon: while quiet hours were on (22:00\u201307:00): 2 new devices joined"
    assert alert.message == ("Pixel \u00b7 Example Corp, 23:14\n02:00:5E:10:00:01 (private address)\nIP 192.0.2.51 \u00b7 5 GHz\n"
                             "Node: Study\n\nAcme (\u20260002), 23:30\nAC:DE:48:00:00:02\nIP 192.0.2.52 \u00b7 2.4 GHz")
    assert alert.started_at == night and len(listener.sent) == 1 and len(listener.sent[0][0]) == 2
    assert n.pending_count() == 0


def test_without_follow_quiet_hours_they_go_out_at_once_at_night():
    night = at(2026, 11, 23, 23, 14, BERLIN)
    n, t, sent = make(night, BERLIN, quiet_hours=QUIET, new_devices={"follow_quiet_hours": False})
    queue_up(n, [sighting(seen=night)], Listener())
    assert len(sent) == 1 and not sent[0].title.startswith("Pengumon: while")


def test_switching_follow_off_while_held_sends_the_digest_now():
    night = at(2026, 11, 23, 23, 14, BERLIN)
    n, t, sent = make(night, BERLIN, quiet_hours=QUIET)
    queue_up(n, [sighting(seen=night)], Listener())
    assert sent == []
    n.reconfigure(n.url, None, [], None, policy(quiet_hours=QUIET, new_devices={"follow_quiet_hours": False}))
    assert len(sent) == 1


def test_switching_alerts_off_while_held_drops_them_and_clears_pending():
    night = at(2026, 11, 23, 23, 14, BERLIN)
    n, t, sent = make(night, BERLIN, quiet_hours=QUIET)
    listener = Listener()
    queue_up(n, [sighting(seen=night)], listener)
    n.reconfigure(n.url, None, [], None, policy(quiet_hours=QUIET, new_devices={"enabled": False}))
    assert sent == [] and listener.dropped == [["02:00:5E:10:00:01"]] and n.pending_count() == 0
    assert not listener.holds("02:00:5E:10:00:01")


def test_a_device_marked_known_while_held_is_not_sent_and_the_last_one_ends_the_wait():
    night = at(2026, 11, 23, 23, 14, BERLIN)
    n, t, sent = make(night, BERLIN, quiet_hours=QUIET)
    listener = Listener()
    queue_up(n, [sighting(1, seen=night), sighting(2, seen=night)], listener)
    assert listener.discard("02:00:5E:10:00:01") and len(listener) == 1 and listener.holds("02:00:5E:10:00:02")
    assert listener.discard("02:00:5E:10:00:02") and len(listener) == 0
    n.cancel_devices_new()  # (the tracker does this when the last one is gone)
    assert n.pending_count() == 0 and sent == []


def test_a_held_device_seen_again_keeps_its_time_and_takes_the_newest_address():
    night = at(2026, 11, 23, 23, 14, BERLIN)
    n, t, sent = make(night, BERLIN, quiet_hours=QUIET)
    listener = Listener()
    queue_up(n, [sighting(1, seen=night)], listener)
    later = sighting(1, seen=night + 600, node="Hall")
    listener.refresh(later)
    queue_up(n, [later], listener)  # (a second queueing of the same key)
    t.to(at(2026, 11, 24, 7, 0, BERLIN))
    [alert] = sent
    assert "Node: Hall" in alert.message and "First seen 23 Nov 23:14" in alert.message
    assert alert.devices[0]["seen_at"] == "2026-11-23T22:14:00Z"


def test_masked_alerts_carry_the_maker_and_last_four_only():
    one = sighting(1)
    alert = messages.devices_new(policy(), [one], False, {one.client.mac: "Test phone"}, Timing(NOW), NOW)
    assert alert.message == "Example Corp device (\u20260001)\nFirst seen 14:32"
    two = messages.devices_new(policy(), [one, sighting(2, vendor=None)], False, {}, Timing(NOW), NOW)
    assert two.message == "Example Corp device (\u20260001), 14:32\n\nDevice (\u20260002), 14:32"
    for text in (alert.message, two.message, alert.title):
        for hidden in ("02:00:5E", "192.0.2", "Pixel", "Test phone", "Study", "private", "GHz"):
            assert hidden not in text
    for item in alert.devices + two.devices:
        assert item["name"] is item["mac"] is item["ip"] is item["band"] is item["node"] is None
        assert item["maker"] in ("Example Corp", None) and len(item["mac_suffix"]) == 4
    assert alert.devices[0]["private_address"] is True
    nomac = Client(key="k", vendor="Acme")
    odd = messages.devices_new(policy(), [Sighting("k", nomac, None, False, NOW, NOW, False)], False, {}, Timing(NOW), NOW)
    assert odd.message.splitlines()[0] == "Acme device" and odd.devices[0]["mac_suffix"] == ""


def test_token_mode_is_full_with_a_password_and_masked_without():
    assert alert_details("token", True) == "full" and alert_details("token", False) == "masked"
    assert alert_details("full", False) == "full" and alert_details("masked", True) == "masked"
    from pengumon.clients.names import ClientNames
    from pengumon.clients.seen import SeenDevices
    from pengumon.config import AppConfig
    for mode, token, expected in (("token", True, True), ("token", False, False), ("full", False, True),
                                  ("masked", True, False)):
        config = AppConfig(privacy={"client_details": mode})
        assert SeenDevices(None, None, config, ClientNames(), lambda t=token: t).alert_full() is expected


def test_full_mode_uses_the_name_given_in_pengumon():
    one = sighting(1)
    alert = messages.devices_new(policy(), [one], True, {one.client.mac: "Kitchen speaker"}, Timing(NOW), NOW)
    assert alert.message.splitlines()[0] == "Kitchen speaker \u00b7 Example Corp"
    assert alert.devices[0]["name"] == "Kitchen speaker"


def test_a_returning_device_says_when_it_came_back():
    back = sighting(1, first=at(2026, 11, 21, 9, 5, BERLIN), seen=at(2026, 11, 23, 14, 32, BERLIN), returning=True)
    alert = messages.devices_new(policy(), [back], True, {}, Timing(NOW), NOW)
    assert alert.message.splitlines()[-1] == "First seen 21 Nov 09:05 \u00b7 back at 14:32"
    masked = messages.devices_new(policy(), [back], False, {}, Timing(NOW), NOW)
    assert masked.message.splitlines()[-1] == "First seen 21 Nov 09:05 \u00b7 back at 14:32"
    digest = messages.devices_new(policy(), [back, sighting(2)], True, {}, Timing(NOW), NOW)
    assert "Pixel \u00b7 Example Corp, 14:32" in digest.message and "First seen 21 Nov 09:05" in digest.message
    assert alert.devices[0]["returning"] is True


# --- the payloads -----------------------------------------------------------------------------------------------

def test_the_json_payload_of_device_new():
    alert = messages.devices_new(policy(), [sighting(1)], True, {}, Timing(NOW), NOW)
    body = _sender("json").payload(alert)
    assert body["link"] == LINK + "/#new-devices" and body["event"] == "device_new" and body["severity"] == "info"
    assert body["devices"] == [{
        "name": "Pixel", "maker": "Example Corp", "mac": "02:00:5E:10:00:01", "mac_suffix": "0001", "ip": "192.0.2.51",
        "band": "5 GHz", "node": "Study", "private_address": True, "first_seen": "2026-11-23T13:32:00Z",
        "seen_at": "2026-11-23T13:32:00Z", "returning": False}]
    assert body["started_at"] == "2026-11-23T13:32:00Z" and body["incident_id"] is None
    wired = messages.devices_new(policy(), [sighting(2, band=None, connection="wired")], True, {}, Timing(NOW), NOW)
    assert wired.devices[0]["band"] == "wired"


async def test_slack_discord_and_ntfy_bodies_of_device_new():
    alert = messages.devices_new(policy(), [sighting(1, label=("A & B <c>",))], True, {}, Timing(NOW), NOW)
    slack = _sender("slack").payload(alert)["text"]
    assert slack.startswith("*Pengumon: new device on your network*\nA &amp; B &lt;c&gt; \u00b7 Example Corp") \
        and slack.endswith(f"<{LINK}/#new-devices|Open the dashboard>")
    discord = _sender("discord").payload(alert)
    assert discord["content"].startswith("**Pengumon: new device on your network**") and "A & B \\<c\\>" in discord["content"]
    seen = {}

    def handler(request):
        seen.update(request.headers)
        seen["body"] = request.content.decode()
        return httpx.Response(200)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert await send_ntfy(client, "http://ntfy.test/t", None, LINK, alert) is None
    assert seen["title"] == "Pengumon: new device on your network" and seen["priority"] == "default"
    assert seen["tags"] == "new" and seen["click"] == LINK + "/#new-devices" and "Example Corp" in seen["body"]


def test_device_new_is_counted_under_its_own_event():
    def count(outcome):
        return obs_helpers.total("pengumon.alerts", event="device_new", outcome=outcome)
    night = at(2026, 11, 23, 23, 14, BERLIN)
    held_before = count("held")
    n, t, sent = make(night, BERLIN, quiet_hours=QUIET)
    listener = Listener()
    queue_up(n, [sighting(seen=night)], listener)
    assert count("held") == held_before + 1
    queue_up(n, [sighting(2, seen=night)], listener)  # a second device joins the same digest
    assert n.pending_count() == 1


# --- review fixes ---------------------------------------------------------------------------------------------------

def test_an_alert_rebuilt_from_the_stored_row_is_masked_and_says_why():
    stored = Sighting("k", Client(key="k", vendor="Example Corp"), None, True, NOW - 3600, NOW - 3600, False,
                      stored=True, suffix="0001")
    live = sighting(2)
    alert = messages.devices_new(policy(), [stored, live], True, {}, Timing(NOW), NOW)
    first, second = alert.message.split("\n\n")
    assert first.startswith("Example Corp device (…0001), ") and "(Details are not available after a restart.)" in first
    assert "02:00:5E" in second and "not available" not in second  # the live one keeps its full details
    assert alert.devices[0]["mac"] is None and alert.devices[0]["mac_suffix"] == "0001" and alert.devices[1]["mac"]


def test_discord_does_not_turn_a_device_name_into_a_link_and_slack_does_not_either():
    evil = "[Pengumon: re-enter your router password](http://192.0.2.66/x) <http://192.0.2.66|click> *bold*"
    alert = messages.devices_new(policy(), [sighting(1, label=(evil,))], True, {}, Timing(NOW), NOW)
    content = _sender("discord").payload(alert)["content"]
    assert "](" not in content and "\\]\\(http://192.0.2.66/x\\)" in content and "\\<http" in content and "\\*bold\\*" in content
    assert "Pengumon: re-enter your router password" in content  # the text is there, as plain text
    slack = _sender("slack").payload(alert)["text"]
    assert "<http://192.0.2.66|click>" not in slack and "&lt;http://192.0.2.66|click&gt;" in slack
    # the other events are untouched
    plain = _sender("discord").payload(messages.service_up(type("S", (), {"id": "a", "name": "A_b*c"})(), 5, NOW))
    assert "A_b*c" in plain["content"]


def test_a_sighting_from_before_a_clock_step_back_does_not_delay_the_alert():
    n, t, sent = make(NOW, BERLIN)
    queue_up(n, [sighting(seen=NOW + 3 * 3600)], Listener())
    assert len(sent) == 1


def test_alerts_with_no_channel_left_are_dropped_not_stamped_as_sent():
    night = at(2026, 11, 23, 23, 14, BERLIN)
    n, t, sent = make(night, BERLIN, quiet_hours=QUIET)
    listener = Listener()
    queue_up(n, [sighting(seen=night)], listener)
    n.reconfigure(None, None, [], None, policy(quiet_hours=QUIET))  # still no channel: there never was one here
    t.to(at(2026, 11, 24, 7, 0, BERLIN))
    assert sent == [] and listener.sent == [] and listener.dropped == [["02:00:5E:10:00:01"]]


# --- one owner of "pending": the queue the tracker owns (clients/alert_queue.py) --------------------------------------

def test_the_queue_keeps_the_first_times_of_a_device_queued_twice():
    queue = DeviceAlertQueue()
    queue.add([sighting(1, seen=NOW)])
    queue.add([sighting(1, seen=NOW + 600, node="Hall", first=NOW + 600)])
    [held] = queue.take()
    assert (held.seen_at, held.first_seen, held.node_label) == (NOW, NOW, "Hall")
    assert len(queue) == 0 and queue.oldest_seen_at() is None and queue.take() == []


def test_the_queue_refreshes_only_a_device_that_waits_and_knows_its_oldest():
    queue = DeviceAlertQueue()
    queue.add([sighting(1, seen=NOW + 5), sighting(2, seen=NOW)])
    queue.refresh(sighting(3, seen=NOW + 9))
    assert queue.keys() == ["02:00:5E:10:00:01", "02:00:5E:10:00:02"] and queue.oldest_seen_at() == NOW
    assert queue.discard("02:00:5E:10:00:02") and not queue.discard("02:00:5E:10:00:02")
    assert queue.holds("02:00:5E:10:00:01") and queue.oldest_seen_at() == NOW + 5


async def test_a_new_device_goes_from_the_tracker_through_the_notifier_and_is_no_longer_pending(repo):
    """The loop the two used to run between them: queued and stored as pending, sent, then stored as sent."""
    from test_seen_devices import T0, baseline, dev, key, listing

    from pengumon.clients.names import ClientNames
    from pengumon.clients.seen import SeenDevices
    from pengumon.config import AppConfig

    n, t, sent = make(T0, "UTC")
    seen = SeenDevices(repo, n, AppConfig(), ClientNames(), token_set=lambda: True)
    await seen.load(["router"])
    await baseline(seen, dev(1))
    await seen.observe("router", T0 + 60, listing(dev(1), dev(2)), None)
    [alert] = sent  # no quiet hours: sent at once
    assert alert.devices[0]["mac_suffix"] == "0002"
    await seen.aclose()
    [row] = [r for r in await repo.get_seen_devices() if r.key == key(2)]
    assert not row.alert_pending and row.alerted_at is not None and len(seen._queue) == 0
    assert n.pending_count() == 0


async def test_a_held_alert_is_pending_in_the_row_and_the_queue_until_marked_known(repo):
    from test_seen_devices import T0, baseline, dev, key, listing

    from pengumon.clients.names import ClientNames
    from pengumon.clients.seen import SeenDevices
    from pengumon.config import AppConfig

    night = at(2026, 11, 23, 23, 14, BERLIN)
    n, t, sent = make(night, BERLIN, quiet_hours=QUIET)
    seen = SeenDevices(repo, n, AppConfig(), ClientNames(), token_set=lambda: True)
    await seen.load(["router"])
    await baseline(seen, dev(1), ts=night - 60)
    await seen.observe("router", night, listing(dev(1), dev(2)), None)
    stored = {r.key: r for r in await repo.get_seen_devices()}
    assert stored[key(2)].alert_pending and seen._queue.holds(key(2)) and sent == [] and n.pending_count() == 1
    await seen.mark_known(key(2), night + 10, None)
    stored = {r.key: r for r in await repo.get_seen_devices()}
    assert not stored[key(2)].alert_pending and not seen._queue.holds(key(2))
    assert n.pending_count() == 0  # the last one waiting was marked known: the wait ended
    t.to(at(2026, 11, 24, 7, 0, BERLIN))
    assert sent == []
