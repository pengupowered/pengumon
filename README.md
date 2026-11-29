<p align="center">
  <img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/logo.png" width="112" height="112" alt="">
</p>

<h1 align="center">Pengumon</h1>

<p align="center">
  <a href="https://pypi.org/project/pengumon/"><img src="https://img.shields.io/pypi/v/pengumon" alt="PyPI version"></a>
  <a href="https://github.com/pengupowered/pengumon/actions/workflows/release.yml"><img src="https://github.com/pengupowered/pengumon/actions/workflows/release.yml/badge.svg" alt="Release workflow status"></a>
  <a href="https://github.com/pengupowered/pengumon/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT license"></a>
</p>

<p align="center">
  <b>Find out where your internet actually breaks: your Wi-Fi, your modem, your provider, or the internet beyond.</b><br>
  A self-hosted network monitor that probes every hop once a second, explains each outage, and keeps the evidence.
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/overview-dark.png" alt="The Pengumon dashboard: path health from this host through the router, modem and three provider hops to the internet, a 24-hour latency chart and the cable modem's signal" width="100%">
</p>

## Why

"The internet is slow again" is hard to act on. Was it the Wi-Fi, the cable to the modem, a congested node at the
provider, or one far-away server? Pengumon watches each stage of the path all the time, so when something goes wrong
you can see where it started, how long it lasted and what the modem and router were doing at that moment, and hand your
provider a report instead of a hunch.

## Features

- **The whole path, live.** This host → router → modem → each provider hop → the internet, with the median latency,
  loss and jitter of every stage and how much each link adds.
- **Hops that ignore ping.** A hop can be probed by a TCP connection (judged like a ping hop) or an HTTP(S) request
  (charted, never blamed for an outage) instead ([probing](https://github.com/pengupowered/pengumon/blob/main/docs/probing.md#tcp-and-http-probes)).
- **Every outage explained.** A classifier places each problem in your home network, the line, the provider or beyond,
  and records an incident with per-hop evidence, the modem's signal and the line load at the time.
  Drops that belong together, such as a line that flaps for half an hour, are shown and alerted as one outage.
  Brief latency blips with no loss are counted per day as latency spikes instead of filling the incident list.
- **Busy is not broken.** Router WAN traffic is taken into account, so lag while someone is downloading is marked as
  expected rather than reported as a fault.
- **Patterns over time.** Loss by hour of the week, per-target uptime, a reliability report, and an ISP dossier to send
  to support. Click any hour or uptime block to see the incidents in it.
- **Ask an AI.** One Markdown document of Pengumon's own findings (where problems start, what is normal, what coincided,
  what it cannot see) with instructions, to paste into any chat model; nothing is sent anywhere by Pengumon. Full,
  Vague or Anonymized, from the dashboard (or `GET /api/ai-pack`): [the guide](https://github.com/pengupowered/pengumon/blob/main/docs/ai-pack.md).
- **Let an AI assistant ask.** An optional, read-only [MCP](https://github.com/pengupowered/pengumon/blob/main/docs/mcp.md) endpoint
  (`/mcp`, off by default, with a read-only token of its own that cannot change anything) answers "is the internet OK?" for Claude Code and other MCP clients.
- **Is the line as fast as you pay for?** An optional scheduled speed test (off by default, with hard limits on the data it
  uses) against Cloudflare, M-Lab or your own LibreSpeed server; with a router that reports WAN counters, the line's own
  rate during the test, read from the router. Latency under load (bufferbloat), a card, the reports and an alert when a
  test comes in slow: [the guide](https://github.com/pengupowered/pengumon/blob/main/docs/speedtest.md).
- **Your modem and router.** DOCSIS channel levels and codeword errors; router CPU, memory, uptime, WAN traffic, connected
  clients and mesh nodes; on an ASUS router, which devices used the internet and for what (the **Internet use** card
  reads the router's own Traffic Analyzer). Drivers are pluggable: [add your own device](https://github.com/pengupowered/pengumon/blob/main/docs/adding-a-device.md).
- **New devices on your network.** An alert when a device Pengumon has not seen before joins, with a router that lists its
  connected devices: an ASUS (AsusWRT) or OpenWrt router. Without one there is nothing to watch, and the switches are not
  shown ([details](https://github.com/pengupowered/pengumon/blob/main/docs/clients.md#new-devices)).
- **Your own apps too.** HTTP health checks for self-hosted services, with incidents and alerts by [ntfy](https://ntfy.sh) or webhook.
- **Small and private.** One process (installed natively or in a container) and one SQLite file. Nothing leaves your network unless you turn on
  notifications, the optional OpenTelemetry export or the optional speed test. Works on a phone.

## Install

Pengumon runs natively on Windows, macOS and Linux, or in a container. One command per system; each link goes to that
system's section in [docs/install.md](https://github.com/pengupowered/pengumon/blob/main/docs/install.md), with what it needs, what it sets up and how to remove it.

**Windows** 10/11 (no administrator rights), in PowerShell ([details](https://github.com/pengupowered/pengumon/blob/main/docs/install.md#windows)):

```powershell
irm https://github.com/pengupowered/pengumon/releases/latest/download/install.ps1 | iex
```

**macOS** (Apple silicon or Intel) ([details](https://github.com/pengupowered/pengumon/blob/main/docs/install.md#macos)), **Linux** (systemd, x86-64 or arm64)
([details](https://github.com/pengupowered/pengumon/blob/main/docs/install.md#linux)) and **Raspberry Pi** (64-bit OS only) ([details](https://github.com/pengupowered/pengumon/blob/main/docs/install.md#raspberry-pi)) use the
same line:

```bash
curl -fsSL https://github.com/pengupowered/pengumon/releases/latest/download/install.sh | sh
```

**Container** (Docker or Podman on Linux): `docker compose up -d` with the published image, as below
([details](https://github.com/pengupowered/pengumon/blob/main/docs/install.md#container)).

The scripts download the release, check every file against its hash, set up Pengumon's own Python, start it in the
background so it survives reboots, and open `http://127.0.0.1:8000` (this computer only until you allow more, with a
password). On Linux and macOS the script asks for sudo once, says why, and has a `--user` option to avoid it. Run
the same command again to upgrade (your data is backed up first, and the database is updated by itself on the first
start; [going back](https://github.com/pengupowered/pengumon/blob/main/docs/install.md#going-back-to-an-older-version)
needs that backup). Not tested yet on real Windows, macOS or Raspberry Pi
hardware: see [what has been tested where](https://github.com/pengupowered/pengumon/blob/main/docs/install.md#what-has-been-tested-where).

Already use uv? `uv tool install pengumon`; plain pip works too, in a virtual environment (`pip install pengumon`). Neither checks dependency hashes or sets up a background service; see [the uv section](https://github.com/pengupowered/pengumon/blob/main/docs/install.md#quick-way-uv-tool-install).

> **Important:** Anyone who can reach port 8000 can read the data and change settings until you set a password. The
> first visit asks who may open the dashboard ("Anyone on my home network" or "Only people with a password"), and
> Settings > Sign-in changes it later; `PENGUMON_ACCESS_TOKEN` sets it for containers and scripts. The default listens on
> this computer only. See [docs/security.md](https://github.com/pengupowered/pengumon/blob/main/docs/security.md).

**Container**, the short version (Linux host with Docker or Podman, x86-64 or arm64; host networking so the probes
measure the host's own path):

```bash
mkdir pengumon && cd pengumon
curl -fsSL https://raw.githubusercontent.com/pengupowered/pengumon/main/compose.release.yaml -o compose.yaml
curl -fsSL https://raw.githubusercontent.com/pengupowered/pengumon/main/config.example.yaml -o config.yaml
                                      # no targets in it: Pengumon finds your network path itself
docker compose up -d                  # or: podman compose up -d
```

Open `http://<host>:8000`. Rootless Podman needs unprivileged ping allowed once, and Docker Desktop (macOS, Windows) is
not supported for this: both are explained in [docs/install.md](https://github.com/pengupowered/pengumon/blob/main/docs/install.md#container), as is building from source.
`pengumon doctor` says whether probing works here and, if not, what fixes it.

**Upgrading the container**: put the new version in the `image:` line of `compose.yaml` and run
`docker compose up -d` again. The database is updated by itself on the first start, after Pengumon has backed the data up
into the volume (`docker compose exec pengumon pengumon backup` makes one any time); going back to an older version needs that
backup (`pengumon restore`) ([details](https://github.com/pengupowered/pengumon/blob/main/docs/install.md#upgrade)).

## First run

Nothing to configure. When you open the dashboard for the first time, Pengumon traces the path from this computer to the
internet by itself (it takes a few seconds; nothing about your path leaves your computer at this point). After the question
"Who can open this dashboard?" the dialog shows **Check your network path**: what it found as your home, your provider and
beyond, each with how sure it is (Sure, Likely or Unsure). **Use this path** applies it, **Edit…** opens the editor with
each hop's role and reasons first, and **Decide later** leaves a banner on **Path health**, "Pengumon found your network
path", with **Review**. Until you apply, the default targets keep being probed.

Later, **Path health > Edit** opens the same editor: rename, re-role, reorder, add, remove, or press **Rediscover** to
trace again and see what changed. Details: [docs/path-editor.md](https://github.com/pengupowered/pengumon/blob/main/docs/path-editor.md) and
[docs/discovery.md](https://github.com/pengupowered/pengumon/blob/main/docs/discovery.md), which lists exactly what discovery sends where.

## Telling it about your network

The probe path is edited in the dashboard, not in `config.yaml`: **Path health > Edit** shows the hops as cards in path
order (see [First run](#first-run) and [docs/path-editor.md](https://github.com/pengupowered/pengumon/blob/main/docs/path-editor.md)). **Export** and **Import** move a
path between installs as YAML.

Everything else is set on the **Settings** page of the dashboard: devices, service checks, alerts, thresholds, your
line's capacity. `config.yaml` is only for the listen address, the port, the database path and the one-time import
described next. The rest of it (the probe interval too) is read once, on the first start, and copied into the Settings
page; after that, edits to it are ignored (the startup log says so). Change settings on the page instead.

A fresh install leaves `targets:` out and discovers its path; the old `targets:` list is described in [docs/configuration.md](https://github.com/pengupowered/pengumon/blob/main/docs/configuration.md).

Each hop has a role (**category**) that places it on the path. Any number of each works, and none is required:

- `local`: shown as **Router**; your router or mesh nodes.
- `gateway`: shown as **Gateway**; the cable/fiber modem or the provider's box, probed on its home-side address (those
  pings never use the line, so loss there is the gateway's, not the line's).
- `isp`: shown as **ISP hop 1, 2…**; your provider's routers, in path order.
- `public`: shown as **Internet**; public resolvers, the figure is their median.
- `custom`: shown under its own name; anything else worth watching: a NAS, a VPN, a server.

The dashboard adapts to the shape of your network. A long path folds its provider hops into one node when space runs
out. A provider router that ignores ping while traffic passes through it is shown as such, not as down. Custom targets
are listed under the path. Hops can be IPv4 or IPv6 addresses, or host names probed over either; the IPv6 servers
discovery finds are their own node, "Internet (IPv6)", and on a host without IPv6 they say "IPv6 unavailable on this
host" instead of counting as down. Everything is in [docs/configuration.md](https://github.com/pengupowered/pengumon/blob/main/docs/configuration.md).

### Supported devices

| Driver | Devices | Status | What it reads |
|---|---|---|---|
| `xfinity_xb` | Xfinity / Comcast XB6, XB7, XB8 gateways | Real hardware (XB7) | DOCSIS downstream and upstream levels, SNR, codeword errors |
| `asuswrt` | AsusWRT routers (RT-AX and others), with AiMesh | Real hardware (ZenWiFi XT8) | WAN traffic, CPU, memory, clients by band, mesh nodes; uptime, WAN link, CPU temperature; traffic per client, hour and app |
| `openwrt` | OpenWrt routers (LuCI, or rpcd and uhttpd-mod-ubus) | Lab emulation (OpenWrt 24.10.4 image) | WAN traffic, CPU, memory, model, clients |
| `snmp` | Anything with an SNMPv2c or SNMPv3 agent: routers, switches, NAS boxes | Lab emulation (net-snmp 5.9.4); best effort on real devices | WAN (or uplink) traffic, CPU, memory, model |
| `upnp_igd` | Routers and gateways that answer UPnP's Internet Gateway Device profile | Real hardware (one ASUS router); best effort on others | WAN traffic |

**Real hardware** is the maintainer's own device. **Lab emulation** is real device software in a container (the device
lab), not a real device. **Best effort** means written from a standard, so it should work with any device that follows
it, but nobody has tried it on one and a particular device may differ. Probing works with any equipment; devices are an optional extra. Setting up each one is described in
[docs/devices.md](https://github.com/pengupowered/pengumon/blob/main/docs/devices.md#supported-devices). **Have a device that is not listed?** [Adding a device](https://github.com/pengupowered/pengumon/blob/main/docs/adding-a-device.md)
shows how to teach Pengumon to read it, with your own hardware and your own tools, and the
[Support for a new device](https://github.com/pengupowered/pengumon/issues/new/choose) form is the place to start.

## Alerts

Pengumon can tell you when an incident starts and ends, and when one of your own apps stops answering. Expected
conditions (busy line) never alert, a cause is not repeated within a set time ([when alerts go out](https://github.com/pengupowered/pengumon/blob/main/docs/webhooks.md#when-alerts-go-out)), and a slow receiver cannot delay the
probes. Two channels, either or both:

- **ntfy.** Enter the topic address (and the token for a protected server) on the **Settings** page, Alerts. The
  variables `PENGUMON_NOTIFY_URL` and `PENGUMON_NOTIFY_TOKEN` still win when set (for a container, put them in `.env`).
- **Webhooks.** Add them on the **Settings** page: Discord, Slack, or JSON for Home Assistant and your own scripts.
  Tokens go in headers, which may name a secret instead of holding it. The URL is kept out of the settings, in
  `secrets.json`.

The **Alerts** dialog lists the configured channels and has a **Send test** button. The payload, the three formats and
the Home Assistant recipe are in [docs/webhooks.md](https://github.com/pengupowered/pengumon/blob/main/docs/webhooks.md).

## A closer look

<img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/inspector.png" alt="The incident inspector: when it started, where loss first appeared, per-hop lanes before, during and after, and the modem's reading" width="640">

**Incident inspector.** Where loss first appeared, every hop before, during and after, the modem's signal and the line load.

<img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/drilldown.png" alt="Loss by hour of the week; one evening hour selected, and the incident list filtered to that hour" width="640">

**When it breaks.** Loss by hour of the week; click an hour to see its incidents.

<img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/router.png" alt="The router card: WAN traffic against the line capacity, CPU and memory, clients by band and the mesh nodes" width="640">

**Router.** WAN traffic against the line's capacity, CPU and memory, uptime and temperature, clients by band and per mesh node.

<img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/modem.png" alt="The cable modem card: downstream power, SNR and upstream power against their good ranges, codeword errors and channel lock" width="640">

**Cable modem.** Signal levels against their good ranges, codeword errors and channel lock, with history.

<img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/add-device.png" alt="Settings opened on Devices and services, with Add a device showing a card for each kind of device and how well it has been tested" width="640">

**Add a device.** Settings opens on Devices and services. Pick the kind of device first; each card says what it reads and how well it was tested.

<img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/first-run.png" alt="Path health on a first run: the banner 'Pengumon found your network path' with a Review button" width="640">

**First run.** Discovery runs by itself and offers the path it found; the defaults are probed until you apply it.

<img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/first-run-path.png" alt="The first-run dialog's second step, Check your network path: your home, your provider (collapsed) and beyond, each with how sure discovery is, and the buttons Decide later, Edit and Use this path" width="360">

**Check your network path.** After the first question the dialog shows what discovery found, grouped. Use it as it is, edit it first, or decide later.

<img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/path-editor.png" alt="The path editor with a draft from discovery: each hop with a role, a Sure or Likely badge and the reasons" width="640">

**Path editor.** Discovery's draft: every hop with a role, how sure it is and why. Edit, then Apply.

<p align="center">
  <img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/phone-live.png" width="180" alt="The dashboard on a phone: path health as a vertical chain">
  &nbsp;&nbsp;
  <img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/phone-incidents.png" width="180" alt="The incidents tab on a phone">
  &nbsp;&nbsp;
  <img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/overview-light.png" width="300" alt="The dashboard in the light theme">
</p>

## Themes

Twelve built in, picked per browser from the header's palette button (Settings > Display sets the one every browser starts
with). Some only change the colors; some restyle or redraw the cards, and four have a slow animated effect that stops in
a hidden tab and when the system asks for reduced motion. Every theme keeps every value, button and help link, and is
tested for readable contrast and chart colors that stay apart, also for color-blind eyes. Make your own by duplicating
one and changing its colors, or add one as a folder: [docs/themes.md](https://github.com/pengupowered/pengumon/blob/main/docs/themes.md).

<table>
<tr><td align="center"><img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/theme-starship.png" width="260" alt="Starship console: the cards in one flowing console frame, a colored rail sweeping into each card's header bar"><br><sub>Starship console</sub></td><td align="center"><img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/theme-mission-control.png" width="260" alt="Mission control: a wall display with a verdict banner in the status color and large figures"><br><sub>Mission control</sub></td><td align="center"><img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/theme-amber-crt.png" width="260" alt="Amber CRT: path health as terminal lines with text bars, amber on near-black"><br><sub>Amber CRT</sub></td></tr>
<tr><td align="center"><img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/theme-digital-rain.png" width="260" alt="Digital rain: path health as a route trace, green on black, with characters falling behind the cards"><br><sub>Digital rain</sub></td><td align="center"><img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/theme-synthwave.png" width="260" alt="Synthwave: neon hop tiles on a grid floor, pink and cyan on deep purple"><br><sub>Synthwave</sub></td><td align="center"><img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/theme-e-ink.png" width="260" alt="E-ink: near-monochrome paper white and ink black"><br><sub>E-ink</sub></td></tr>
</table>

## Documentation

- [FAQ](https://github.com/pengupowered/pengumon/blob/main/docs/faq.md): Short answers: a hop with 100 % loss, passwords, routers, the port, where the data is, backups
- [Install](https://github.com/pengupowered/pengumon/blob/main/docs/install.md): System requirements; Windows, macOS, Linux, Raspberry Pi and container: the install scripts, the background service, upgrading, removing, verifying a download
- [Configuration](https://github.com/pengupowered/pengumon/blob/main/docs/configuration.md): Where the files live, the listen address, the first-start import, the table of environment variables; the settings themselves are on the Settings page
- [Settings reference](https://github.com/pengupowered/pengumon/blob/main/docs/settings-reference.md): Every setting with its key, default, range and meaning; generated from the program
- [Probing](https://github.com/pengupowered/pengumon/blob/main/docs/probing.md): Ping and traceroute over IPv4 and IPv6 on Linux, macOS and Windows, TCP and HTTP probes for a hop that ignores ping, `pengumon doctor`, the Linux sysctl step
- [Path editor](https://github.com/pengupowered/pengumon/blob/main/docs/path-editor.md): Edit the probe path in the dashboard: hops, roles, groups, Test, Apply, Rediscover, Export and Import, upgrading from 0.17
- [Discovery](https://github.com/pengupowered/pengumon/blob/main/docs/discovery.md): Finding the path and who operates each hop: what is sent where, how roles are judged
- [Devices](https://github.com/pengupowered/pengumon/blob/main/docs/devices.md): Modems and routers on the Settings page: supported devices, drivers, capabilities, TLS, credentials
- [Adding a device](https://github.com/pengupowered/pengumon/blob/main/docs/adding-a-device.md): Teach Pengumon to read your own modem or router: the driver, tests from redacted recordings, the pack, the pull request checklist
- [Diagnosis](https://github.com/pengupowered/pengumon/blob/main/docs/diagnosis.md): How outages are classified: load-aware rules, incident kinds and causes
- [Dashboard](https://github.com/pengupowered/pengumon/blob/main/docs/dashboard.md): The panels, the path chain, layout, themes, the phone view
- [Speed test](https://github.com/pengupowered/pengumon/blob/main/docs/speedtest.md): The scheduled download and upload test: what it measures and how, what is sent where, data use, the schedule, the slow-line alert
- [Themes](https://github.com/pengupowered/pengumon/blob/main/docs/themes.md): Adding a theme: the folder, tokens, skins, effects, restyling or drawing a card, the checks every theme passes
- [Ask AI](https://github.com/pengupowered/pengumon/blob/main/docs/ai-pack.md): The troubleshooting pack for a chat assistant: what it holds, the three detail levels, device modules
- [MCP](https://github.com/pengupowered/pengumon/blob/main/docs/mcp.md): The read-only endpoint for AI assistants: how to turn it on, the read token, the tools and what each hides, security notes
- [Clients](https://github.com/pengupowered/pengumon/blob/main/docs/clients.md): Connected clients and mesh nodes, privacy settings, what is stored
- [Services](https://github.com/pengupowered/pengumon/blob/main/docs/services.md): Health checks for your own apps and their notifications
- [Webhooks](https://github.com/pengupowered/pengumon/blob/main/docs/webhooks.md): Alerts to Discord, Slack, Home Assistant or any URL: config, payload, secrets
- [Telemetry](https://github.com/pengupowered/pengumon/blob/main/docs/telemetry.md): What is stored and sent, logging, OpenTelemetry, ntfy
- [Security](https://github.com/pengupowered/pengumon/blob/main/docs/security.md): Threat model, sign-in password and read token, failed sign-in limits, HTTPS, request guard, what viewers can see, environment variables
- [Storage](https://github.com/pengupowered/pengumon/blob/main/docs/storage.md): Backups, database layout, retention, migrations, upgrade notes
- [API](https://github.com/pengupowered/pengumon/blob/main/docs/api.md): Data and operations endpoints
- [Compatibility promise](https://github.com/pengupowered/pengumon/blob/main/docs/compatibility.md): What stays stable within 1.x (config keys, environment variables, CLI, API, MCP tools, metrics, webhooks), what may change, how upgrades and deprecations work
- [Architecture](https://github.com/pengupowered/pengumon/blob/main/docs/architecture.md): Components, start-up order, the live message
- [Code map](https://github.com/pengupowered/pengumon/blob/main/docs/code-map.md): UML-like diagrams of how the code works: packages, classes, sequences, the data model, the front end
- [Testing](https://github.com/pengupowered/pengumon/blob/main/docs/testing.md): Unit tests, browser tests and lint
- [Supply chain](https://github.com/pengupowered/pengumon/blob/main/docs/supply-chain.md): Dependency policy, hash-locked requirements, vendored code

## Development

Contributions are welcome: [CONTRIBUTING.md](https://github.com/pengupowered/pengumon/blob/main/CONTRIBUTING.md) explains how, and the [code of conduct](https://github.com/pengupowered/pengumon/blob/main/CODE_OF_CONDUCT.md)
applies. Report a security problem privately, as [SECURITY.md](https://github.com/pengupowered/pengumon/blob/main/SECURITY.md) describes.

```bash
pip install -e ".[dev]"
PENGUMON_CONFIG=config.yaml PENGUMON_DATA=data python -m pengumon.main   # :8000 on 127.0.0.1, ./config.yaml
pytest                             # unit tests
scripts/test.sh                    # the same, in a container
tests/ui/runner/build.sh           # once: the browser test image
scripts/test-ui.sh                 # browser tests in headless Chromium, no network
```

Dependencies are hash-locked (`requirements*.txt`, generated from the `.in` files) and installed with
`--require-hashes`. `scripts/deploy.sh` is the maintainer's deploy: it adds a dependency audit (the separate `depguard`
tool, run when it is installed), a rollback image and a database backup before rebuilding. `docker compose` is all you need to run Pengumon. Releases are cut as described in [docs/releasing.md](https://github.com/pengupowered/pengumon/blob/main/docs/releasing.md).

## How accurate is it?

Pengumon sends its own ICMP (no `ping` or `traceroute` program). On Linux and macOS the probes use kernel receive
timestamps (`SO_TIMESTAMPNS` / `SO_TIMESTAMP`, as `ping` does) over one shared socket, started 25 ms apart; against a
continuous `ping` they agree within about 0.2 ms. Windows reports round trips in whole milliseconds, and the dashboard
says so. DNS timings are measured in Python and can read a few tenths of a millisecond high. Details per OS:
[docs/probing.md](https://github.com/pengupowered/pengumon/blob/main/docs/probing.md).

## License

[MIT](https://github.com/pengupowered/pengumon/blob/main/LICENSE). Chart.js, bundled in `src/pengumon/web/static/vendor/`, is also MIT-licensed.
