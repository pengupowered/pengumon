# 🛠️ Configuration

**Settings live on the Settings page of the dashboard**, not in a file. Devices, service checks, alerts, thresholds, your
line's capacity and the rest are edited there, take effect at once and need no restart. Settings > Export writes them as
YAML; Import reads such a file back.

`config.yaml` still exists, with a narrow job:

- It holds the **listen address, the port and the database path** (`server.host`, `server.port`, `database.db_path`);
  these are read at every start.
- **The probe interval is a setting** (Settings > Probing > Probe every: 1, 2, 5, 10, 30 or 60 s). The first
  start stores the `prober.interval_seconds` that `config.yaml` sets, once, moved to the nearest of those choices
  (the log says so when it moved); after that the file's value is ignored and the log says that too. In Settings >
  Import it is a normal setting.
- It is the **bootstrap of the first import**: on the first start, Pengumon copies the other
  sections of the file into the Settings page, once.
- After that, **edits to any other part of `config.yaml` are ignored**, and the startup log says so
  (`config.yaml is ignored for settings (managed in the dashboard since <date>)`, with the number of keys that differ).
  Change them on the Settings page. Details: [The other settings](#the-other-settings-managed-in-the-dashboard).
  Every setting, with its key, default, range and meaning: [settings-reference.md](settings-reference.md).

A new install needs no `config.yaml` at all. `config.example.yaml` is the tracked template for the first import; copy it
to `config.yaml` (git-ignored) only if you want to start with devices or service checks already listed. Devices,
service checks and clients have their own pages: [devices.md](devices.md), [services.md](services.md),
[clients.md](clients.md). The YAML reference blocks further down show the syntax of the file and of Export and Import.

## Where files live, and the listen address

Everything one `pengumon paths` prints (it also says where each value came from):

- **Data directory** (the database, `secrets.json`, `sessions.json`, `backups/`): set with `PENGUMON_DATA`. The
  default is `%LOCALAPPDATA%\Pengumon` on Windows, `~/Library/Application Support/Pengumon` on macOS, otherwise
  `$XDG_STATE_HOME/pengumon` or `~/.local/state/pengumon` (created with mode 0700).
- **Config file**: set with `PENGUMON_CONFIG`. The default is `<data directory>/config.yaml`; a missing file means
  the defaults.
- **Database**: set with `database.db_path`. The default is `<data directory>/pengumon.db`. A relative `db_path` is
  relative to the working directory (the old meaning: the container's `data/pengumon.db` with working directory
  `/app`); new configs leave it out.
- **Listen address**: set with `PENGUMON_HOST` and `PENGUMON_PORT`, then `server.host` and `server.port`. The
  default is `127.0.0.1`, port `8000`.

The container image sets `PENGUMON_DATA=/app/data`, `PENGUMON_CONFIG=/app/config.yaml` and `PENGUMON_HOST=0.0.0.0`, so
the compose files behave as before. Outside a container the default is this computer only; set `PENGUMON_HOST=0.0.0.0`
(and a password: Settings > Sign-in) to reach it from the LAN.

`pengumon doctor` checks that this host can probe: the ICMP backend, an echo to 127.0.0.1, a TTL=1 probe, the gateway,
the data directory and the listen address, and the fix when ICMP is not permitted ([probing.md](probing.md)).

`pengumon backup [--to DIR]` copies the database (a consistent snapshot, safe while Pengumon runs), `secrets.json` and
`sessions.json` into a timestamped folder (default `<data directory>/backups/`). `pengumon restore <folder>` puts such a
folder back ([install.md](install.md#restoring-a-backup)). Before it upgrades a database Pengumon makes a backup of its
own; `PENGUMON_SKIP_UPGRADE_BACKUP=1` turns that off ([install.md](install.md#automatic-backup-before-an-upgrade)).
`pengumon version` prints the version.

## Environment variables

Every `PENGUMON_*` variable Pengumon reads, in one table. A variable that is empty counts as unset. "In compose" says
whether `docker-compose.yml` and `compose.release.yaml` pass it into the container from your shell or the `.env` file
next to them; for the others, add a line to the `environment:` list of an override file
([security.md](security.md#settings)). Variables that only the maintainer's scripts and the tests read
(`scripts/deploy.sh`, `scripts/test.sh`, `scripts/install.sh`) are not listed.

| Variable | Default | What it does | In compose |
|---|---|---|---|
| `PENGUMON_DATA` | per system (see above) | The data directory: database, `secrets.json`, `sessions.json`, `backups/`. | set by the image |
| `PENGUMON_CONFIG` | `<data directory>/config.yaml` | The config file read for the bootstrap keys and the one-time import. | set by the image |
| `PENGUMON_HOST` | `127.0.0.1` | Listen address; wins over `server.host`. `0.0.0.0` reaches the dashboard from the LAN (set a password). | yes (`0.0.0.0`) |
| `PENGUMON_PORT` | `8000` | Listen port; wins over `server.port`. | yes |
| `PENGUMON_ACCESS_TOKEN` | none | The dashboard password; wins over the one set on the Settings page ([security.md](security.md)). | yes |
| `PENGUMON_VIEW_WITHOUT_TOKEN` | the Settings page decides (off) | `1`: others may look but not change anything; `0`: off. Does nothing without a password. | yes |
| `PENGUMON_SESSION_MAX_AGE_DAYS` | `30` | How long a sign-in lasts; 1 hour (0.0417) to 400 days. | yes |
| `PENGUMON_ALLOWED_HOSTS` | none | Extra host names the dashboard may be reached under, comma separated (`.example.net` matches subdomains). | yes |
| `PENGUMON_ALLOWED_ORIGINS` | none | Extra origins allowed to send state-changing requests and open the websocket. | yes |
| `PENGUMON_MAX_BODY_BYTES` | `262144` | The request body limit. | yes |
| `PENGUMON_COOKIE_SECURE` | off | `1` when a reverse proxy serves the dashboard over HTTPS: marks the session cookie `Secure`. | yes |
| `PENGUMON_TRUSTED_PROXIES` | none (headers ignored) | Addresses or networks of a reverse proxy whose `X-Forwarded-For` and `X-Forwarded-Proto` are believed. | yes |
| `PENGUMON_TLS_CERT`, `PENGUMON_TLS_KEY` | none | HTTPS with your own certificate: a PEM certificate and its key, both or neither ([security.md](security.md#https)). | yes |
| `PENGUMON_LOG_LEVEL` | `info` | Root log level; wins over `server.log_level`. | no |
| `PENGUMON_LOG_LEVELS` | none | Per-logger levels, for example `pengumon.drivers=debug`; wins over `server.log_levels`. | no |
| `PENGUMON_LOG_FORMAT` | `text` | `json`: one JSON object per line ([telemetry.md](telemetry.md)). | no |
| `PENGUMON_NOTIFY_URL`, `PENGUMON_NOTIFY_TOKEN` | none | The ntfy topic address and access token; win over the ones saved on the Settings page ([webhooks.md](webhooks.md)). | yes |
| `PENGUMON_WEBHOOK_SECRET_<NAME>` | none | The value of the webhook header secret `<name>` (upper case, other characters as `_`; [webhooks.md](webhooks.md)). | no |
| `PENGUMON_DEVICE_<ID>_USERNAME`, `_PASSWORD`, `_PRIVACY_PASSWORD` | none | A device's sign-in, read once at start; `<ID>` is the device id in upper case with `-` as `_` ([devices.md](devices.md)). | `MODEM` and `ROUTER` only |
| `PENGUMON_GRAFANA_URL` | none | Adds Grafana links to the page header; wins over `display.grafana_url`. | yes |
| `PENGUMON_SKIP_UPGRADE_BACKUP` | off | `1` skips the backup made before an upgrade changes the database ([install.md](install.md#automatic-backup-before-an-upgrade)). | yes |

OpenTelemetry export uses the standard `OTEL_*` variables ([telemetry.md](telemetry.md#opentelemetry-export)).

## Running from the wheel by hand

The supported ways to install are in [install.md](install.md) (a script per system, or the container). To run it from a
wheel yourself you need Python 3.11 or newer. On Linux, ICMP without root needs `net.ipv4.ping_group_range` covering your
user (one `sudo` step on Debian, Ubuntu, Mint and Raspberry Pi OS: [probing.md](probing.md)); macOS and Windows need
nothing. Run `pengumon doctor` to check.

```bash
python3 -m venv ~/.venvs/pengumon
~/.venvs/pengumon/bin/pip install pengumon-X.Y.Z-py3-none-any.whl     # the wheel from a build or a release
~/.venvs/pengumon/bin/pengumon paths
~/.venvs/pengumon/bin/pengumon doctor                                  # can it probe? (exit 0 when it can)
~/.venvs/pengumon/bin/pengumon run                                     # http://127.0.0.1:8000
```

Build the wheel from a checkout with `pip wheel --no-deps --no-build-isolation -w dist .` (needs the locked
`requirements-build.txt`). A `config.yaml` goes in the data directory shown by `pengumon paths` (only if you want one; see the top of this page).

## The probe path (targets): edited in the dashboard

The targets are stored in the database and edited in the dashboard (**Path health > Edit**), not in config.yaml. The
editor, Rediscover, the first-run view, Export and Import and the upgrade from 0.17 are described in
[path-editor.md](path-editor.md); how discovery works is in [discovery.md](discovery.md).

What config.yaml still does with `targets:`: a first start of a database that has no path yet imports the list once (a
new install can leave it out and have the path discovered instead); after that the list is ignored and the startup log
says so. It is an optional fixed list, used on the first start only; `config.example.yaml` has none, so a copy of it gives you discovery. A first import of more than 64 targets keeps the first 64 as the path and the extras as removed hops that you can restore in the editor. The syntax is the one in [Export and import](path-editor.md#export-and-import) (a `targets:` list, in path order, with an
optional `dns_probes:` list: left out, two default lookups; `[]`, none).
A target or DNS lookup may also set `color: "#rrggbb"` for its chart line (default: the next of eight series colors, then
one no other target of its category has).

Categories place a target on the path: `local` (router or mesh), `gateway` (modem or the provider's box), `isp` (the
provider's hops, in path order), `public` (servers on the internet; the Internet figure is their median). Any number of
each works, none included. `custom` targets (a NAS, a VPN endpoint, a server) are probed and charted but are no stage of
the path: Path health lists them under the chain. The editor's fields are optional keys of a target: `group` (adjacent
hops of one role with the same group are one node), `device_id` (an id from `devices:`; set by itself for a hop of
your network or the line at a device's address) and `device_unlinked` (`true`: the owner chose "No device", so no
automatic link is made). Whether a hop ignores ping is observed, never set: an `ignores_ping`
key is ignored.

**IPv4 and IPv6.** An `address` can be an IPv4 or an IPv6 address; it is probed over ICMPv4 or ICMPv6 accordingly. A
link-local IPv6 address needs its interface, `fe80::1%eth0`. A host name is looked up before every probe and probed at
its first address of `family`: `4` (the default, as before 0.17) or `6`. `family` does nothing for an address. The
add-target dialog and `POST /api/targets` take the same field. When the host has no IPv6 (no route to the internet, or
none in the operating system), an IPv6 target records no samples and shows **IPv6 unavailable on this host**, a neutral
state like a hop that ignores ping: no loss, no outage, no incident. Pengumon checks every five minutes (and as soon as
a send fails for lack of a route), so a network that gains or loses IPv6 is followed. Loopback (`::1`) and link-local
targets need no route to the internet. [probing.md](probing.md) has the details.

## The other settings: managed in the dashboard

**The settings below are edited on the Settings page, not in `config.yaml`.**
At the first start (of a database that has no stored settings yet) Pengumon imports `config.yaml` once, value for value: every key the file sets is
stored (even one equal to its default), and every list it has (`devices:`, `service_checks: services:`,
`notifications: webhooks:`, `dns_probes:`; an empty one too) is stored as set. A value the new ranges refuse is left
out, keeps its default, and is named in the startup log and on the page's About box (by key, never by value); the start
goes on. Webhook URLs and plain header values move to `secrets.json` at that import (a header becomes
`secret:<id>_<header>`), so the store holds no credential. `prober.ping_count_per_probe` did nothing and is dropped.

After that the file is read at every start only for the **bootstrap keys**: `server.host`, `server.port`,
and `database.db_path` (strictly: a bad one stops the start), and the probe path's one-time
import (`targets:`). Everything else in it is ignored, and the startup log says how many of its keys differ from the
dashboard ("config.yaml is ignored for settings (managed in the dashboard since <date>); 3 keys differ: ..."). Settings
> Export writes the stored settings as YAML in this syntax (no secrets), and Settings > Import reads such a file (or a
whole `config.yaml`) into a draft. An export starts with two lines that are not settings, `pengumon_export: 1` (the
format of the file, a whole number) and `pengumon_version: <the Pengumon that wrote it>`. Import reads a file with or
without them (a file from before they existed, or a `config.yaml`, has none and is read as format 1) and refuses one whose
format is newer than this Pengumon reads, saying so.

Variables still win while they are set and not empty, and the page shows those values as "from environment":

- `PENGUMON_LOG_LEVEL` and `PENGUMON_LOG_LEVELS` over `server.log_level` and `server.log_levels`;
- `PENGUMON_GRAFANA_URL` over `display.grafana_url`;
- `PENGUMON_NOTIFY_URL` and `PENGUMON_NOTIFY_TOKEN` over the ntfy topic and token.

A secret entered on the page (a device's password, a webhook's header secret, the ntfy token) is only sent where it was
entered: a new device address, kind, certificate check or SNMP security, a new URL for that webhook, or a new ntfy
server makes it be entered again. One from the environment or a secret file goes only where it was used before;
neither a restart nor a new value of the variable moves it, and typing the same value on the page sends it to a new
place ([security.md](security.md#stored-secrets-go-only-where-they-were-entered)).
Webhooks, the ntfy address and service checks refuse link-local addresses (169.254.x.x, `fe80::`, in any numeric
spelling); this computer's `127.0.0.1` is allowed.

Before an upgrade to this version, `pengumon settings check-import --config C --db D [--secrets S]` runs the import on
copies of the database and secrets.json (the originals are never written) and prints, per key, `same`, `differs` or
`skipped (<reason>)`, and per list its items: names and counts only, no values. `--live` compares an already
imported database.

`mcp:` has two settings (Settings > Sign-in > AI assistants (MCP)), both applied at once: `enabled` (default `false`) turns on the
read-only `/mcp` endpoint ([mcp.md](mcp.md)); `real_names` (default `true`, "Answers use real names and addresses") lets its
answers use the names, host names and home addresses the dashboard shows, instead of role words.

Access (the token, sign-in, view only, allowed host names) is set with environment variables, not in `config.yaml`:
see [Security](security.md).

What the first import reads, in `config.yaml` syntax (start from `config.example.yaml`; Settings > Export writes the same syntax):

```yaml
prober:
  interval_seconds: 1       # one of 1, 2, 5, 10, 30, 60 (imported once, on the first start)
  dns_interval_seconds: 5   # optional: the DNS lookups' own interval (a whole multiple of interval_seconds, not shorter)
  timeout_seconds: 1.0
  hop_status:                    # when a single target turns amber / red on the dashboard (all optional)
    degraded_loss_fraction: 0.1  # share of the judged probes (classifier.window_probes) lost, strictly above: degraded
    down_loss_fraction: 0.4      # strictly above: down
    local_latency_ms: 20         # average latency / jitter of the last 60 probes above these turn a target amber:
    local_jitter_ms: 10          #   local_*, gateway_*, public_* and dns_* (ISP hops are judged on loss only)
    gateway_latency_ms: 30
    gateway_jitter_ms: 15
    public_latency_ms: 60
    public_jitter_ms: 25
    dns_latency_ms: 100
    dns_jitter_ms: 40
```

Other keys the first import reads (all optional, shown with example values; the defaults are noted):

```yaml
database:
  # What is kept past the fixed full detail, one number per kind of data (Settings > Retention). Days, at least 30.
  latency_retention_days: 180    # probes' 15-minute history (was long_rollup_retention_days, still read as this)
  router_retention_days: 180     # the router's load, speeds and client counts, 15-minute steps
  mesh_retention_days: 180       # clients per mesh node, 15-minute steps
  line_retention_days: 180       # the cable line's per-channel readings
  traffic_retention_days: 180    # the router's traffic per client and hour, and its app windows
  speedtest_retention_days: 180  # speed tests (never under 32 days) and device events (router restarts, WAN link changes)
  incident_retention_days: 180   # resolved incidents and their evidence; 0 keeps them forever, else at least 30;
                                 # an open incident is never deleted
  # Full detail, the same for every kind of data (Settings > Advanced): change only if you know why.
  retention_days: 7              # raw 1 s samples and the router, mesh and line readings (1-90); line-capacity learning
                                 # and the rules preview need 7, an incident's evidence is written ~16 minutes after it (>= 1)
  slot_retention_days: 7         # the 10-second rollups; at least retention_days (unset: 7 or retention_days, the longer)
  rollup_retention_days: 30      # per-minute rollups of the probes and the router; 30-1000, at least slot_retention_days

line:                            # internet line capacity; unset = learned from the router history
  down_mbps: 1000
  up_mbps: 40
  isp_name: "Acme"               # optional; names the dossier ("Acme Outage & Escalation Dossier", acme_outage_dossier_24h.md); default "ISP"

classifier:
  busy_load_pct: 60              # WAN load (% of capacity) from which latency / ISP-hop loss counts as "busy"
  window_probes: 10              # each target's last N probes (3-60): loss, median latency and jitter judged over them
  loss_incident_after_seconds: 15  # 0-600: loss that ends sooner is a brief loss, not an incident (0: at once)
  latency_incident_after_seconds: 120  # 0-3600: shorter latency-only problems are latency spikes, not incidents
```

### Outages (`incidents:`)

How drops of the line are joined into one outage, and the hours in which an outage at the provider is labeled likely
maintenance ([diagnosis.md](diagnosis.md#outages)). On the Settings page it is the **Outages** group of Outage rules;
both apply at once, and changing them regroups the history (incidents are not changed). The defaults:

```yaml
incidents:
  group_gap_minutes: 10      # 0 to 120: drops this close (and at neighboring places) are one outage; 0: no grouping
  maintenance_start: "00:00" # "HH:MM" in general.timezone, may cross midnight; both or neither (empty: never a label)
  maintenance_end: "06:00"   # the window runs up to, not including, this minute
```

### New-device alerts (`alerts.new_devices:`)

An alert when a device Pengumon has not seen before joins the network, or an unmarked one comes back (at most once in
24 hours), needs a router that lists its clients: an `asuswrt` or `openwrt` device, enabled and with its password
([clients.md](clients.md#new-devices) has what differs between them). On the Settings page it is Alerts > **New devices**,
and the Alerts dialog edits the same two switches; both are shown only while such a router is there. Both apply at once.
The defaults:

```yaml
alerts:
  new_devices:
    enabled: true             # false: devices are still remembered, but nothing is sent
    follow_quiet_hours: true  # held until quiet hours end, then one message; false: sent at once, even at night
```

How much an alert says of a device follows `privacy.client_details` (with the default `token`, full details only when a
password is set); with full details the MAC and IP addresses and names go to the ntfy server and webhooks you configured
([webhooks.md](webhooks.md#device_new)).

### The speed test (`speedtest:`)

Off by default. A scheduled download and upload test against Cloudflare, M-Lab or your own LibreSpeed server, with hard
limits on the data it may use ([docs/speedtest.md](speedtest.md): what is sent where, the schedule rules). On the Settings
page it is the **Speed test** section, after Your line; every value applies at once, without a restart. The defaults:

```yaml
speedtest:
  enabled: false           # on: tests run on the schedule below (and Run now works)
  provider: cloudflare     # cloudflare | mlab (publishes your IP address with each result) | librespeed
  librespeed_url: null     # the folder with garbage.php and empty.php; for the official Docker image http://<host>/backend
                           # (not http://<host>, which answers 404); required for provider: librespeed
  interval_hours: 24       # any whole number of hours, 1 to 8760 (365 days): 168 weekly, 720 every 30 days
  window_start: null       # "HH:MM": scheduled tests run only from here ...
  window_end: null         # ... until here, in general.timezone; both or neither; may cross midnight
  download_mb: 25          # hard cap per test: 10, 25, 50, 100, 250, 500 or 1000 (decimal megabytes); a direction
                           # stops after about 8 s of data in any case (1000 measures a gigabit line for those 8 s)
  upload_mb: 10            # hard cap per test: 5, 10, 25 or 50
  monthly_cap_mb: 0        # scheduled tests are skipped once this calendar month's tests moved this much; 0: no limit
  busy_load_pct: 20        # a scheduled test waits (10 minutes, up to 3 times) while the line's load is at or above this
  slow_alert_pct: 0        # 1-100: a notification when a test measures under this share of your plan speed (the line's
                           # rate your router measured during the test, else the test's own); 0: off
```

Your plan's speed is the **Your line** setting (`line.down_mbps`, `line.up_mbps`); the speed test adds none of its own.
`slow_alert_pct` needs it: with no plan speed set there is nothing to compare with, and no alert (see the
[slow-line alert](speedtest.md#the-slow-line-alert)).

### Route-change checks (`discovery:`)

Pengumon reruns discovery quietly once a day, and about ten minutes after an incident ends, and tells you when the
route no longer matches the applied path ("Your path changed · Review" on Path health, and one
notification through ntfy or your webhooks). Both settings are optional; these are the defaults:

```yaml
discovery:
  background: true     # false: no background checks (Rediscover in the path editor still works)
  asn_lookup: false    # true: background runs also ask Team Cymru who operates each public hop
  # daily_check_time: "03:30"   # optional "HH:MM" in the general.timezone time zone; left out: a random minute picked at each start
```

A background run sends the traces, the reverse-DNS queries and one ping and one front-page request to each of the
common gateway addresses that are not on the traced path; nothing else (no device pages, UPnP or SNMP). With
`asn_lookup: false` nothing about your path leaves your computer. Details: [discovery.md](discovery.md).
