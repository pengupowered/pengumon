# Alerts by webhook

Webhooks are a second alert channel next to [ntfy](telemetry.md#-notifications). They receive exactly the alerts ntfy
does, after the same rules, so you can use either, both, or several webhooks:

- an incident starts (not for expected `busy` conditions), at most one message per cause within the repeat window (see
  [When alerts go out](#when-alerts-go-out));
- an announced incident resolves;
- one of your [own apps](services.md) has failed for `notify_after_seconds`, and when it answers again;
- the certificate of one of them is about to expire, or has ([`certificate_expiring`](#certificate_expiring-and-certificate_expired));
- your network path changed ([discovery](discovery.md));
- a device Pengumon has not seen before joins the network, or an unmarked one comes back ([`device_new`](#device_new)).

Delivery runs in a background task with a timeout (5 s, `timeout_seconds`). A webhook is tried again once after
2 seconds when the cause looks temporary (timeout, connection error, HTTP 429 or 5xx); what still fails is logged as
`Webhook <name> not delivered: <reason>` and then waits ([below](#when-a-channel-cannot-be-reached)). It never stops the
monitor. Logs never contain the URL (a webhook id or token
is often part of it) or a header value.

## Configuration

Add webhooks on the **Settings** page (Alerts, Channels): name, URL, format, headers and timeout. The settings are shown below as YAML,
the syntax that **Settings > Export** writes and **Import** reads. A `config.yaml` is read only for a one-time import on
the first start; after that, edits to it are ignored (see [configuration.md](configuration.md)).

```yaml
notifications:
  public_url: "http://pengumon.example:8000"   # optional: where people open the dashboard (http or https, no query)
  webhooks:
    - id: home_assistant                # optional: 1-64 letters, digits, "_" or "-"; made from the name when left out
      name: "home-assistant"            # optional: shown in the Alerts dialog and the log
      url: "http://homeassistant.lan:8123/api/webhook/pengumon-alerts"
      format: json                      # json (default), slack or discord
      headers:                          # optional
        Authorization: "secret:ha_token"
      timeout_seconds: 5                # optional; above 0, up to 60 (default 5)
```

- `url` must be `http` or `https` and carry no `user:password@`; put credentials in `headers`. It may not be a
  link-local address (169.254.x.x, `fe80::`, the cloud metadata service); this computer's own `127.0.0.1` is fine, for a
  Home Assistant or ntfy on the same computer ([security.md](security.md#what-webhooks-and-service-checks-can-reach)). Redirects are followed
  only within the same host (at most 3); one to another host fails the delivery, and so does one from `https` to plain `http` (the header secrets would go out in clear). `http` to `https` on the same host and port is followed.
- A header value is sent as written, or, when it is `secret:<name>`, replaced by the secret `<name>`, looked up in
  this order: the environment variable `PENGUMON_WEBHOOK_SECRET_<NAME>` (upper case, other characters as `_`), the file
  `/run/secrets/pengumon_webhook_<name>` (Podman or Docker secret), then `webhooks.<name>` in `data/secrets.json`
  (`{"webhooks": {"ha_token": "Bearer ..."}}`, keep it mode 0600). `docker-compose.yml` passes none of the secret
  variables on, so use the secrets file or a secret mount. A webhook whose secret cannot be found is not used, and
  the log names the webhook and the secret (never a value).
- **A header secret goes only to the webhooks it was typed for, at their whole URLs** (another path or query on the
  same server can belong to someone else). Typed in a webhook's header box, it goes to that webhook (and to a webhook
  added or changed in the same Save), not to every webhook that names it; the row lists the webhooks it goes to, and
  the save warns about one that names it but will not get it. Another webhook that names it, or any change of that
  webhook's URL, needs the secret typed again in its box: Settings > Alerts says so under the header, and nothing is
  saved until it is. A secret from `PENGUMON_WEBHOOK_SECRET_<NAME>` or `/run/secrets` goes only to the webhooks and URLs
  on record (where it was named at the first start of this version); its header row says "not sent here yet" for
  another one, and **Confirm** there, typing the same value, sends it there too. Neither a restart nor a new value moves
  it, and a wrong value is refused and counted. Removing a webhook leaves it no place: added back, it needs the secret
  again. With a password set, sending a header secret to another webhook, or replacing it, needs the current password. Without this, anyone who may change settings could add a webhook of their own that
  names your secret and press Send test ([security.md](security.md#stored-secrets-go-only-where-they-were-entered)).
- Names must be unique. `public_url` is the "link" of a `json` message and a last line of Slack and Discord messages;
  without it there is no link.
- The URL and the secret header values are entered on the Settings page. They are kept in
  `data/secrets.json` (`webhook_urls.<id>` and `webhooks.<name>`), never shown again, and a webhook added, changed
  or removed there is in use at once, without a restart. A webhook with no URL set is not used.
- The ntfy topic address and token are the secrets `ntfy.url` and `ntfy.token` (`PENGUMON_NOTIFY_URL` and
  `PENGUMON_NOTIFY_TOKEN` still win when set and not empty). The token goes only to the server it was typed for: a new
  address on another server removes it unless you type it again with the address (a new topic on the same server
  keeps it). `PENGUMON_NOTIFY_TOKEN` goes only to the ntfy servers it was used at; a new one gets it when you type the
  same token in its box.
- With a password set, adding a webhook, giving one a new URL, setting a new ntfy address, or changing `public_url`
  (every alert's link) also needs the current password: Settings asks for it in a small bar above Save. Removing one
  asks nothing.

The **Alerts** dialog lists every configured channel (name, format and host; no path, query or header) and **Send
test** sends one message through all of them and shows what each answered. The same is `GET /api/notifications` and
`POST /api/notifications/test`.

## When alerts go out

The `alerts:` rules decide when a message leaves, for ntfy and every webhook alike (Settings, Alerts):

```yaml
alerts:
  min_severity: warning        # warning (default) or critical: send only critical network incidents
  delay_seconds: 0             # wait this long (0-3600) before announcing a network incident
  repeat_window_seconds: 300   # the same cause is announced at most once in this time (0: every one); default 5 minutes (Settings, Alerts)
  quiet_hours:
    enabled: false
    start: "22:00"             # in general.timezone; may be later than end, which crosses midnight
    end: "07:00"
    critical_still: true       # a critical network incident goes out at once even in quiet hours
  new_devices:
    enabled: true              # alert about new devices (needs an asuswrt or openwrt router that lists its clients)
    follow_quiet_hours: true   # held until quiet hours end, then one message; false: sent at once, even at night
general:
  timezone: Europe/Berlin      # defaults to the server's time zone
```

- **Only critical** (`min_severity: critical`) applies to **network incidents** only. A warning incident is not
  announced when it starts; if it later turns critical it is considered then, as if it had started at that moment.
  Messages about your own apps and route changes are not filtered by severity (an app has its own `notify` switch).
- **Delay** counts from the start of the incident, which is dated to its first bad probe round, so "5 minutes" means
  an outage that lasted 5 minutes. An incident that ends first sends nothing, no start message and no "resolved".
- **Brief losses** (`classifier.loss_incident_after_seconds`, 15 s by default). Loss that is over sooner is not an incident
  and sends nothing, unless the line keeps dropping: after 3 drops within 30 minutes the next one is an incident at once
  ([diagnosis.md](diagnosis.md)). For longer loss the start message comes up to that much later, and still names the true start.
- **Outages** (`incidents.group_gap_minutes`, 10 by default, 0 turns it off). A line that drops, comes back for a few
  minutes and drops again is one outage: it sends one start message, when the first drop is announced, and no message for
  the drops that join it (a drop starts no later than the gap after the last one ended, at a neighboring place of the
  path). One "resolved" message follows once the gap has passed with no new drop, so it comes that long after the line
  came back; a new drop in that time cancels it. It says the span, the drops, the down time and, for an outage at the
  provider that began in the maintenance hours, "likely maintenance" (a label only). If the first drop was filtered by
  `min_severity`, a later critical drop that joins the outage announces it, as an escalation does. Quiet hours hold the
  resolved message as they hold any. The notifier keeps the live outage in memory: after a restart the next drop starts a
  new outage (and a new start message). With the gap at 0 every incident is announced and resolved on its own, as before.
- **Quiet hours** hold a message until they end. What is still going on at that moment goes out once, with "Ongoing since 03:12:"
  after "Pengumon:" in the title (the time the incident or outage began, in your time zone). Something that ended in
  the meantime is dropped: an incident that resolved, an app that came back (both its messages). A route-change message is
  sent at the end (a newer one replaces one still waiting). A "resolved" message for an incident you were told about waits too, unless the incident was critical and
  `critical_still` let it through. The **Send test** message is never held or filtered.
- The window follows the wall clock of `general.timezone`, also on the days the clocks change: "22:00-07:00" ends at
  07:00 on the clock whether the night had 23, 24 or 25 hours. A time that does not exist (the skipped hour in spring)
  counts from the moment the clock passes it; one that happens twice (autumn) counts at both.
- Changes made on the Settings page apply at once. A message that is waiting is timed again under the new rules
  (switching quiet hours off sends what they held), and what was announced before stays known, so its "resolved"
  still goes out.

The time zone is read from the system's zone data (`/usr/share/zoneinfo`, present in the container image; on Windows,
which has none, from the `tzdata` package that is installed with Pengumon there); `UTC` and
fixed offsets such as `+01:00` always work.

## When a channel cannot be reached

An alert about the internet being down cannot leave while it is down. It is kept, for each channel on its own, and sent
later:

- **Tried again** after 30 seconds, 1, 2 and 5 minutes, then every 15 minutes, and at once when the public servers that
  Pengumon probes answer again after an outage. A channel that works meanwhile, such as Home Assistant in your home, gets
  every alert at once, as always.
- **One message per outage.** A channel that did not get the start message gets no late start and end, but one message when
  the outage is over: "Pengumon: your connection was down 08:35-08:43, line" ("had trouble" when it was never critical). As
  any "resolved" message it comes once the [outage gap](#when-alerts-go-out) has passed with no new drop. Its `event` is
  `incident_resolved`, with the usual fields, so a program can get an `incident_resolved` with no `incident_started` before
  it. Is the channel reachable again while the outage still goes on, it gets the start message ("Ongoing since 08:35"): once
  the line has held for about two minutes, or ten minutes after the first answer when it comes and goes.
- **Nothing stale.** An app that came back sends only "is back"; a newer route change or slow speed test replaces the one that
  waits; new devices are joined into one message, each with its own age. A message sent late says when it was written.
- **Bounded.** At most 10 alerts that failed wait per channel, for at most 24 hours. A channel that works gets every alert,
  however many come at once. The next message that arrives says how many older ones
  were left out.
- **A refusal is final.** When the server answers 4xx (a wrong topic, token or URL; not 408, 425 or 429), that alert is not
  sent again to that channel.
- **No answer is not "unreachable".** When a server took the whole request but closed the connection, answered too late, or a
  gateway answered 504, the alert may have arrived. It is sent three times at most, so in the worst case you see it three
  times, never all day.
- **One after the other.** Alerts to one channel are sent in order, so a server that hangs delays the ones behind it by its timeout
  each.
- **An alert counts as sent only when a channel took it.** Only a start message that arrived begins the repeat window, for that channel
  alone (an outage it kept quiet is judged again when it turns critical, and told once if the window has passed), and only then is a new device noted
  as announced.
- The rules below still hold: quiet hours are asked again before each attempt, and "Only critical" drops a waiting start; the
  end of that incident is not sent either, but if it turns critical its start is. What
  waits goes to the channel as it is set up at that time, with the token and header secrets entered for that address.
- **A restart loses what waits,** and the log says how many alerts that were. The list is in memory: a stored start message
  would be about an outage the restarted Pengumon no longer follows. New devices are the exception: they are announced after
  the restart ([`device_new`](#device_new)).

## Formats

### `json`

A POST with `Content-Type: application/json`. Fields are stable ([compatibility.md](compatibility.md)): new ones may be
added, none is renamed or changes meaning (`version` rises if that ever has to happen). The exception is the text meant for
people, `title` and `message`: its wording may change in any release (0.25.0's US spelling did change it), so match on
`event`, `severity` and `cause`, not on the text.

```json
{
  "version": 1,
  "source": "pengumon",
  "event": "incident_started",
  "severity": "critical",
  "title": "Pengumon: ISP Outage",
  "message": "Cause: Internet Backbone Transit Loss\nHub unreachable\nLine load: 72%",
  "incident_id": 42,
  "outage_id": 42,
  "drops": 1,
  "cause": "internet_backbone_transit_loss",
  "service_id": null,
  "service_ids": null,
  "started_at": "2026-11-02T18:04:11Z",
  "ended_at": null,
  "duration_seconds": null,
  "load_pct": 72.0,
  "devices": null,
  "expires_at": null,
  "link": "http://pengumon.example:8000"
}
```

- `event`: `incident_started`, `incident_resolved`, `service_down`, `service_up`, `certificate_expiring`, `certificate_expired`, `path_changed`, `speed_slow`, `device_new`, `test`
- `severity`: `info`, `warning` or `critical` (the incident's; resolved, back and test are `info`, an app that is down and a certificate `warning`)
- `title`, `message`: The text ntfy shows. Written for people: the wording is not promised
- `outage_id`, `drops`: The [outage](diagnosis.md#outages) a network incident message is about: the id of its first incident and how many drops it had when the message was written (one start message and one resolved message per outage; `null` for an incident that is never grouped, and for the other events). With `incidents.group_gap_minutes: 0` every incident is an outage of one.
- `incident_id`, `cause`: The incident (network incidents only; `null` otherwise; for an outage, its first incident). The same id is in the dashboard.
  The cause is [judged again](diagnosis.md#the-cause-is-judged-again-at-the-end) when an incident ends, so `incident_resolved` can carry another one than `incident_started`.
  `cause` is one of these codes (more may be added; none changes meaning, and from 1.0 none is renamed or removed without a deprecation):
  - `local_wifi_mesh_drop`, `local_switch_cable_fault`: the router or mesh, Wi-Fi or cabling at home
  - `gateway_unreachable`: the gateway (modem) stopped answering on its home-side address while the router answered;
    those probes do not use the line, so it is the gateway itself or the link to it (older versions sent
    `double_nat_congestion` for this)
  - `double_nat_congestion`: delay at the gateway
  - `access_line_drop`: loss from the provider's first hop on while the gateway answers: the line or the provider's
    first router; also latency across the provider's hops
  - `internet_backbone_transit_loss`: the provider's first hop answers, the internet does not: its network beyond
  - `target_specific_outage`, `unknown_outage`: internet servers only, or a fault that cannot be placed (a [minor incident](diagnosis.md#part-of-the-internet-fails) has the
    first and sends no alert)
  - `dns_resolver_failure`: name lookups fail while pings work

  These nine are all of them. The dashboard and the API know a few more cause codes (`nominal`, `load_induced_latency`,
  `speed_test`, `service_unavailable`), but they belong to things that are not incidents (a healthy line, a busy line, a
  speed test, an app check) and are never sent as `cause`.
- `service_id`: The `service_checks` id, for `service_down`, `service_up`, `certificate_expiring` and `certificate_expired`
- `service_ids`: `null` except for the certificate events: a list of every app that shows the certificate (`service_id` is the first)
- `started_at`, `ended_at`: UTC, ISO 8601; `ended_at` is `null` until it has ended. For services, the start is when the checks began failing
- `duration_seconds`, `load_pct`: When known, else `null`
- `devices`: `null` except for `device_new`: a list with one item per device (see [`device_new`](#device_new))
- `expires_at`: `null` except for the certificate events: when the certificate runs out (UTC, ISO 8601), `null` there too when
  it is not known (it had expired before Pengumon first saw it, or the CA's has expired)
- `link`: `notifications.public_url`, or `null`; may end in a page (`#live`, `#new-devices`)

### `slack`

`{"text": "*Title*\nmessage\n<link|Open the dashboard>"}`. `&`, `<` and `>` are escaped as Slack requires.

### `discord`

`{"content": "**Title**\nmessage\nlink", "allowed_mentions": {"parse": []}}`. The content is cut to Discord's limit of
2000 characters (the link is kept), and `allowed_mentions` stops anything in a message from pinging @everyone.

### `certificate_expiring` and `certificate_expired`

About the HTTPS certificate of one of your [own apps](services.md#certificates), a home CA's as well. `certificate_expiring` is
sent once, 14 days before the end (a certificate made for less than 56 days: in the last quarter of its life), and
`certificate_expired` once when it has expired. Both are about the certificate, not the app: several apps behind one get one
message that names them (`service_ids`), and a server that shows an old and a new one in turn gets one per certificate. A new
certificate starts afresh, and a restart repeats neither. When every channel refused a warning or could not take it for a day,
it is sent again, at most daily; a channel that never answered it three times is left out of that. When the certificate of the CA has expired and not the app's own, the text says so; when the
app was refused from the first check on, it says that it can be either. `severity` is
`warning`, `service_id` names the first app, `expires_at` is the end, and `incident_id` and `cause` are `null`: no incident is
opened. Quiet hours hold them, and `notify: false` on the app switches them off.

### `path_changed`

Sent once per set of changes when the background route check (discovery rerun daily and after an incident ends) finds
that the route differs from the applied path (your own hops, the line or your provider's). `severity` is `info`, `incident_id`, `cause` and `service_id`
are `null`, and `message` lists the changes in plain words, one per line (at most six, then "...and N more"). `link`
is `notifications.public_url` followed by `#live`, which opens Path health with its "Your path changed · Review"
notice; ntfy gets the same link as its click action.

### `speed_slow`

Sent when a speed test measured under `speedtest.slow_alert_pct` percent of your plan speed (`line.down_mbps` /
`line.up_mbps`), download or upload. Off by default (the setting is 0), and it needs the plan speed. `severity` is `info`,
`incident_id`, `cause` and `service_id` are `null`, no incident is opened, and `message` gives the measured and the plan
speed per direction, and whether the speed is the line's rate your router measured during the test or the test's own
(and, when the test itself got far less than the line carried, that the rest was other traffic). It is sent once: the next slow test sends nothing until a test has been above the line, and then
the next slow one sends again. Quiet hours hold it like the other `info` events. `link` is `notifications.public_url`.

### `device_new`

Sent when a device Pengumon has not seen before joins the network, and when a device nobody has marked as known comes
back (it was offline on every router and is online again), at most once in any 24 hours per device. It needs a router that
lists its clients: an `asuswrt` or `openwrt` device, enabled and with its password ([clients.md](clients.md#new-devices));
without one it is never sent. It is on by default (`alerts.new_devices.enabled`, Settings >
Alerts > New devices or the Alerts dialog). The devices already on the network when Pengumon first reads a router's client
list are learned without an alert, so switching it on, or upgrading, sends nothing for them.

`severity` is `info`, `incident_id`, `cause` and `service_id` are `null`, the ntfy priority is the default and its tag is
`new`. The devices of one client list are one message. With `alerts.new_devices.follow_quiet_hours` on (the default), a
device that joins in quiet hours is held and the end of quiet hours sends one message for all of them ("Pengumon: while
quiet hours were on (22:00-07:00): 2 new devices joined"); off, it is sent at once. `link` is `notifications.public_url`
followed by `#new-devices`, which opens Local network on the New devices (ntfy's click action is the same link).

`devices` has one item per device: `name` (the name given in Pengumon, else the router's), `maker`, `mac`, `mac_suffix`
(the last four hex digits), `ip`, `band` (`"2.4 GHz"`, `"5 GHz"`, ..., `"wired"` for a cable), `node` (the mesh node's name),
`private_address` (a locally administered MAC, as a phone's private Wi-Fi address is), `first_seen` and `seen_at` (UTC,
ISO 8601) and `returning` (true for a device that came back). A value the router does not report is `null`.

```json
{
  "version": 1, "source": "pengumon", "event": "device_new", "severity": "info",
  "title": "Pengumon: new device on your network",
  "message": "Pixel · Example Corp\n02:00:5E:10:00:01 (private address)\nIP 192.0.2.58 · 5 GHz\nNode: Study\nFirst seen 14:32",
  "devices": [{"name": "Pixel", "maker": "Example Corp", "mac": "02:00:5E:10:00:01", "mac_suffix": "0001",
               "ip": "192.0.2.58", "band": "5 GHz", "node": "Study", "private_address": true,
               "first_seen": "2026-11-23T13:32:00Z", "seen_at": "2026-11-23T13:32:00Z", "returning": false}],
  "link": "http://pengumon.example:8000/#new-devices"
}
```

**What leaves the network.** How much of a device an alert carries follows `privacy.client_details`, decided when the alert is
sent: `full` always sends the full details, `masked` never does, and the default `token` sends them only when a password is
set (Settings > Sign-in). Full details are the name, MAC address, IP address and mesh node, and they go to whatever ntfy
server and webhooks are configured. On the public ntfy.sh server the topic name is the only protection: anyone who knows
or guesses it can read the alerts, so use a long random topic or your own server. Masked, an alert has only the maker and the
last four characters of the address ("Example Corp device (…0001)"), and `name`, `mac`, `ip`, `band` and `node` are `null`.
Without a password anyone on your network can add a webhook in Settings, which is why `token` masks until one is set.

An alert that was held (quiet hours, or no channel could be reached) when Pengumon restarted is sent at the next start from what is stored of the device: the maker and the last four characters of its address, whatever the privacy setting, with the line "(Details are not available after a restart.)"; a device seen again while it is held gets the live details. In Discord messages the characters of its markdown in a device's name are escaped.

## The ntfy request

ntfy gets the same alerts. Each one is a `POST` to the topic address (`ntfy.url`) with the message text as the body (UTF-8)
and these headers. Compatibility promises the header names and the `Priority` and `Tags` values below
([compatibility.md](compatibility.md)); the words of `Title` and the body may be reworded.

| Header | Value |
|---|---|
| `Title` | The alert's title. Text with characters outside ASCII is sent as RFC 2047 encoded words, which ntfy decodes. |
| `Priority` | See the table. |
| `Tags` | See the table. |
| `Click` | Only when `notifications.public_url` is set and the alert names a page: `public_url` followed by the page. Today that is `path_changed` (`#live`) and `device_new` (`#new-devices`); the other events send no `Click`. |
| `Authorization` | `Bearer <token>`, only when an ntfy token is set. |

| Event | `Priority` | `Tags` |
|---|---|---|
| `incident_started` | `high` for a critical incident or outage, else `default` | `rotating_light` |
| `incident_resolved` | `default` | `white_check_mark` |
| `service_down` | `default` | `warning` |
| `service_up` | `default` | `white_check_mark` |
| `certificate_expiring`, `certificate_expired` | `default` | `lock` |
| `path_changed` | `default` | `world_map` |
| `speed_slow` | `default` | `turtle` |
| `device_new` | `default` | `new` |
| `test` (Send test) | `default` | `white_check_mark` |

## Examples

### Home Assistant

1. In Home Assistant, create an automation whose trigger is **Webhook**, with a webhook id such as
   `pengumon-alerts` and "Allow … only from local network" left on. Its URL is
   `http://<home-assistant>:8123/api/webhook/pengumon-alerts`.
2. In Pengumon:

   ```yaml
   notifications:
     webhooks:
       - { name: home-assistant, url: "http://homeassistant.lan:8123/api/webhook/pengumon-alerts", format: json }
   ```

3. In the automation, the payload is `trigger.json`. For example, a notification action with
   `title: "{{ trigger.json.title }}"` and `message: "{{ trigger.json.message }}"`, or a condition
   `{{ trigger.json.event == 'incident_started' and trigger.json.severity == 'critical' }}` to flash a light.

The webhook id is the secret: it is in the URL, so it is kept out of logs and the dialog. A Home Assistant REST
endpoint that needs a token works too, with `headers: { Authorization: "secret:ha_token" }`.

### Discord

Server settings, Integrations, Webhooks, New Webhook, Copy Webhook URL:

```yaml
notifications:
  webhooks:
    - { name: discord, url: "https://discord.com/api/webhooks/<id>/<token>", format: discord }
```

### Slack

Create an app with Incoming Webhooks and copy the webhook URL:

```yaml
notifications:
  webhooks:
    - { name: slack, url: "https://hooks.slack.com/services/<T>/<B>/<token>", format: slack }
```

### Trying it without a receiver

```bash
python3 - <<'PY'
import http.server
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        print(self.rfile.read(int(self.headers["Content-Length"])).decode(), flush=True)
        self.send_response(204); self.end_headers()
http.server.HTTPServer(("0.0.0.0", 9099), H).serve_forever()
PY
```

Point a webhook at `http://<this host>:9099/`, open the Alerts dialog and press **Send test**.
