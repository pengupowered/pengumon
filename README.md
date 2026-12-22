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

## What it shows you

### Whose fault it was

<img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/inspector.png" alt="The incident inspector: when it started, which hops lost their probes before, during and after, and what happened when" width="640">

Every outage is placed at your home, the line, your provider or beyond, with the evidence: where loss first appeared, what
the modem's signal was, and how busy the line was. Lag while someone is downloading is marked as expected, not as a fault.

### When it breaks

<img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/drilldown.png" alt="Loss by hour of the week; one evening hour selected, and the incident list filtered to that hour" width="640">

Loss by hour of the week, and problems that come back at the same time of day. Click an hour to see what happened in it.

### What your modem and router were doing

<img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/modem.png" alt="The cable modem card: downstream power, SNR and upstream power against their good ranges, codeword errors and channel lock" width="640">

Cable signal levels against their good ranges, line errors, WAN traffic, and which devices use the internet. This needs
[a supported modem or router](https://github.com/pengupowered/pengumon/blob/main/docs/devices.md#supported-devices); everything else works with any equipment.

### Something to send your provider

<img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/dossier.png" alt="The dossier for the provider: how many outages, how long, and at which hop the loss starts" width="640">

One click makes a dossier of the outages that started on their side, to copy, print or save as a spreadsheet. Outages that
began in your own home are left out of the request.

### And also

- **Is the line as fast as you pay for?** [Scheduled speed tests](https://github.com/pengupowered/pengumon/blob/main/docs/speedtest.md), off until you turn them on.
- **Ask an AI.** [A summary to paste into any chat model](https://github.com/pengupowered/pengumon/blob/main/docs/ai-pack.md), anonymized if you like, or [a read-only MCP endpoint](https://github.com/pengupowered/pengumon/blob/main/docs/mcp.md).
- **Alerts** by [ntfy](https://ntfy.sh), Discord, Slack or [webhook](https://github.com/pengupowered/pengumon/blob/main/docs/webhooks.md).
- **Private.** One process and one database file on your own computer, and no account.

<p align="center">
  <img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/phone-live.png" width="180" alt="The dashboard on a phone: path health as a vertical chain">
  &nbsp;&nbsp;
  <img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/phone-incidents.png" width="180" alt="The incidents tab on a phone">
</p>

<p align="center">Twelve <a href="https://github.com/pengupowered/pengumon/blob/main/docs/themes.md">themes</a>, or make your own:</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/theme-starship.png" width="260" alt="Starship console theme">
  <img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/theme-mission-control.png" width="260" alt="Mission control theme">
  <img src="https://raw.githubusercontent.com/pengupowered/pengumon/main/docs/images/theme-synthwave.png" width="260" alt="Synthwave theme">
</p>

## Install

**Windows** 10/11, in PowerShell:

```powershell
irm https://github.com/pengupowered/pengumon/releases/latest/download/install.ps1 | iex
```

**macOS, Linux and Raspberry Pi** (64-bit):

```bash
curl -fsSL https://github.com/pengupowered/pengumon/releases/latest/download/install.sh | sh
```

**Docker or Podman** (Linux):

```bash
mkdir pengumon && cd pengumon
curl -fsSL https://raw.githubusercontent.com/pengupowered/pengumon/main/compose.release.yaml -o compose.yaml
curl -fsSL https://raw.githubusercontent.com/pengupowered/pengumon/main/config.example.yaml -o config.yaml
docker compose up -d
```

Then open `http://127.0.0.1:8000`. Pengumon finds your network path by itself and shows it to you to confirm.

> **Important:** Anyone who can reach port 8000 can read the data and change settings until you set a password. The
> install scripts listen on this computer only until you allow more. See [security](https://github.com/pengupowered/pengumon/blob/main/docs/security.md).

Not tested yet on real Windows, macOS or Raspberry Pi hardware: see
[what has been tested where](https://github.com/pengupowered/pengumon/blob/main/docs/install.md#what-has-been-tested-where). Upgrading, removing, pip and uv, and the
container's details are in the [install guide](https://github.com/pengupowered/pengumon/blob/main/docs/install.md).

## Learn more

[FAQ](https://github.com/pengupowered/pengumon/blob/main/docs/faq.md) ·
[Install](https://github.com/pengupowered/pengumon/blob/main/docs/install.md) ·
[The dashboard](https://github.com/pengupowered/pengumon/blob/main/docs/dashboard.md) ·
[How outages are judged](https://github.com/pengupowered/pengumon/blob/main/docs/diagnosis.md) ·
[Devices](https://github.com/pengupowered/pengumon/blob/main/docs/devices.md) ·
[Settings](https://github.com/pengupowered/pengumon/blob/main/docs/settings-reference.md) ·
[API](https://github.com/pengupowered/pengumon/blob/main/docs/api.md) ·
[All documentation](https://github.com/pengupowered/pengumon/blob/main/docs/README.md)

Contributions are welcome: see [CONTRIBUTING.md](https://github.com/pengupowered/pengumon/blob/main/CONTRIBUTING.md). Report a security problem
privately, as [SECURITY.md](https://github.com/pengupowered/pengumon/blob/main/SECURITY.md) describes. [MIT license](https://github.com/pengupowered/pengumon/blob/main/LICENSE); the bundled Chart.js is MIT-licensed too.
