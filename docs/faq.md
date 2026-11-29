# Frequently asked questions

Short answers, with a link to where the details are.

## Why does one hop show 100 % loss when the internet works?

Many routers, especially at your provider, do not answer ping when it is aimed at them, but pass the traffic on. If a hop
never answers while a later hop does, Pengumon shows it gray as **No ping answer** ("doesn't answer ping — normal for some
routers"): its loss counts nowhere, and it opens no incident. Pengumon works this out by itself; you do not set it. A hop that really is down looks different: the
hops after it fail too. To watch a hop that ignores ping anyway, probe it by TCP or HTTP instead
([probing.md](probing.md#tcp-and-http-probes), [path-editor.md](path-editor.md)).

## Does it need a password?

No. On a computer that only you use, Pengumon listens on that computer alone and needs none. The first time you open the
dashboard it asks **Who can open this dashboard?**; choose a password if other people or devices can reach the port.
With a password you can also let others look without changing anything. Details: [security.md](security.md).

## Does it need root or administrator rights?

No for the program. The installer's default on Linux and macOS is a system service, which asks for `sudo` once; `--user`
installs a per-user service without it. On Linux, ping without root needs one system setting that
`pengumon doctor` checks and the installer offers to apply ([install.md](install.md), [probing.md](probing.md)).

## Which routers and modems does it work with?

Probing works with any equipment: it pings the hops between you and the internet. Reading a modem or router (traffic,
signal levels, connected devices) is an optional extra with its own drivers: Xfinity/Comcast gateways, AsusWRT, OpenWrt,
anything with SNMP, and routers that answer UPnP. The table with how each was tested is in the
[README](../README.md#supported-devices) and [devices.md](devices.md). In the dashboard, Settings > Devices and services >
**Add a device** shows a card for each kind with how well it was tested; **My router isn't listed** explains the generic
UPnP and SNMP options. Neither reads yours? [adding-a-device.md](adding-a-device.md).

## How do I change the port?

The default is 8000. Natively, run the installer again with `--port N`, or `pengumon service install --port N`
([install.md](install.md#the-pengumon-service-command)); to run it by hand use `pengumon run --port N`. For the container
set `PENGUMON_PORT=N` in the `.env` file next to the compose file and run `docker compose up -d`. The variable always wins
over `server.port` in `config.yaml` ([configuration.md](configuration.md#environment-variables)).

## How do I reach the dashboard from my phone or another computer?

By default it listens on `127.0.0.1`, this computer only, on purpose. Opening it to your network means setting the
listen address to `0.0.0.0` and a password first: [install.md](install.md#opening-the-dashboard-from-other-devices).

## Where is my data?

In the data directory. `pengumon paths` prints where it is: the database `pengumon.db`, `secrets.json` (device passwords,
webhook addresses and the sign-in hash), `sessions.json` and `backups/`. In the container it is the `pengumon_data`
volume. Nothing is sent to the authors or any other service; what does leave the computer, and when, is listed in
[security.md](security.md#threat-model), [discovery.md](discovery.md) and [telemetry.md](telemetry.md).

## How do I back up and restore?

Back up: Settings > About this install > **Download a backup of the database**, or `pengumon backup`, which also copies
`secrets.json` and `sessions.json`. Restore: stop Pengumon and run `pengumon restore <folder>`. Pengumon also makes its
own backup before it upgrades the database. Details and what a backup misses: [storage.md](storage.md#backups) and
[install.md](install.md#restoring-a-backup).

## How do I upgrade, or go back?

Run the installer again (or pull the newer image tag); the data stays and the database is upgraded at the start, after a
backup. Going back to an older version needs the backup from before the upgrade, because the database only moves
forward: [install.md](install.md#going-back-to-an-older-version).

## Why not Docker Desktop on Windows or macOS?

Its containers run inside a virtual machine, so the probes would measure the machine's path, not yours. Use the native
install there ([install.md](install.md#container)).

## How much does it cost to run?

About 125 MB of memory, a few percent of one core and, at 1 s probing, about 1.5 GB of disk writes a day.
[install.md](install.md#system-requirements) has the figures, and [storage.md](storage.md) what each kind of data
costs and how to keep less.

## Why did it say the line is "busy" and not blame my provider?

When the line is full (a download or a backup using it all), loss and delay are expected, and Pengumon marks the
incident as expected instead of blaming the provider. The load comes from your router's counters, so it needs a router
with a driver ([diagnosis.md](diagnosis.md)).

## How do I get alerts on my phone?

Point Pengumon at an [ntfy](https://ntfy.sh) topic, or at a webhook (Home Assistant, Slack, Discord), on the Settings
page under Alerts: [webhooks.md](webhooks.md).

## Where do I report a problem?

For a bug or a device that does not work, open an issue on GitHub (the templates ask for what helps). For a security
problem, do not use a public issue: [SECURITY.md](../SECURITY.md).
