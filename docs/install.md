# Install

Pengumon runs natively on Windows, macOS and Linux (including a 64-bit Raspberry Pi), or in a container. Pick the
section for your computer: [Windows](#windows), [macOS](#macos), [Linux](#linux), [Raspberry Pi](#raspberry-pi) or
[Container](#container). Every native install ends the same way: Pengumon runs in the background, starts by itself,
listens on this computer only (`http://127.0.0.1:8000`), and its page opens in your browser. What you do next is in
[Your first minutes](#your-first-minutes).

## System requirements

- **Systems:** Windows 10 or 11, macOS, Linux (x86-64 or arm64), a **64-bit** Raspberry Pi OS, or a container on a Linux
  host. What has been tested where is listed below.
- **Python:** 3.11, 3.12 or 3.13 (CI runs the unit tests on 3.11 and 3.13, and the container and the install scripts use
  3.12). The install scripts fetch their own Python through uv, so you need none; with `pip` you need 3.11 or newer.
- **Memory:** about 125 MB at rest, peaking near 260 MB for a minute or two during the nightly speed test (when it is on).
  The container is capped at 512 MB. Measured on a 14-target path probed every second, with a router and a modem polled.
- **Processor:** about 2.6 % of one core at 1 s probing with that path, nothing a Raspberry Pi 3 or later notices. Probing
  less often (Settings > Probing) lowers it.
- **Disk space:** the database grows for the first months and then stops, because every kind of data has a retention
  (Settings > Retention shows what each kind costs). One database measured 380 MB after 54 days with the default
  retention (180 days for the long-term data) and a 14-target path at 1 s. Plan for about 1 GB free; an extra copy of the
  database is needed in the data directory when you download a backup or upgrade ([storage.md](storage.md)).
- **Disk writes:** about 1.5 GB a day at 1 s probing, nearly all of it the probe samples, their rollups and the
  retention work. That matters on an SD card: a probe interval of 5 s writes about a fifth of the samples
  ([storage.md](storage.md#retention-by-kind-of-data)).
- **Network:** a computer that stays on, on the wired or Wi-Fi network you want to watch. Raw ICMP needs no root on
  Windows and macOS; on Linux see [probing.md](probing.md). Only the checks you switch on leave the network
  ([security.md](security.md#what-pengumon-reads-and-how-much)).

## What has been tested where

- Linux, x86-64: A real computer (Linux Mint): the service, the dashboard and the container. GitHub's Linux runner installs with `install.sh` (the system service) on every change
- Upgrades: on every change, GitHub's Linux, macOS and Windows runners first install the previous release (with its own install script), then upgrade it with the new one, as a user does, and check that the backup was made, the database was migrated to the new version, and the old release's settings history is kept; then they run the installer once more (a reinstall of the same version) and uninstall
- Linux, per-user service (`--user`): Not in CI; it is the same unit, run as you
- Raspberry Pi, 64-bit: Not on a Pi. It is the Linux arm64 install: GitHub's arm64 runner runs the unit tests natively, and the arm64 image is built on a native arm64 runner
- macOS: GitHub's macOS 14 runner installs the LaunchDaemon with `install.sh`, checks that it answers, upgrades from the previous release and uninstalls. The `--user` LaunchAgent and the Local Network permission are not tested. Not on a real Mac yet
- Windows: GitHub's Windows Server runner installs with `install.ps1`, checks that the logon task answers, upgrades from the previous release and uninstalls. Not on a real Windows 10 or 11 PC yet
- Container: The image is tested read-only, as uid 10001, on the Linux runner and on a real Linux host ([testing.md](testing.md)). Docker Desktop is not supported

If something differs on your macOS or Windows computer, that is a bug worth reporting.

The install scripts are small and readable: [`install.sh`](../scripts/install.sh) (Linux, macOS) and
[`install.ps1`](../scripts/install.ps1) (Windows). They:

1. download the wheel, the dependency lock and `SHA256SUMS` from the [GitHub release](https://github.com/pengupowered/pengumon/releases)
   and check the wheel and the lock against `SHA256SUMS`;
2. download [uv](https://docs.astral.sh/uv/) at a version and sha256 pinned in the script, and check it;
3. let uv install Python 3.12 (kept inside Pengumon's own folder, nothing is changed in your system Python) and create a
   virtual environment;
4. install every dependency from the lock with `uv pip install --require-hashes --only-binary :all:`, so each file must
   match its recorded hash and nothing is compiled, then install the wheel;
5. run `pengumon service install`, wait until `/api/health` answers, and open the browser.

The lock is the same file the container image is built from (`requirements.txt`, one lock for every operating
system, with markers for the packages only some systems need).

Options (`install.sh`; `install.ps1` has the same ones in `-Version` style, except `--user`, `--system` and `--yes`,
which Windows does not need): `--version X.Y.Z` (default: the latest release; the environment variable
`PENGUMON_VERSION` sets the same), `--port N`, `--no-service` (install only, start it yourself with `pengumon run`),
`--no-browser`, `--from DIR` (install from a folder with the release files, for a computer without internet access),
`--uninstall`, and on Linux and macOS `--user` (no sudo: the program and data under your home folder, a user
service), `--system` (the default as root), `--yes` / `-y` (answer the prompts with yes) and `-h` / `--help`.

## Windows

**Needs:** 64-bit Windows 10 or 11 with Windows PowerShell 5.1 or newer (already there), and internet access to GitHub for the download. No administrator rights. In PowerShell:

```powershell
irm https://github.com/pengupowered/pengumon/releases/latest/download/install.ps1 | iex
```

Or download `install.ps1` first, read it, and run `powershell -ExecutionPolicy Bypass -File install.ps1`.

What you get:

- The program in `%LOCALAPPDATA%\Programs\Pengumon`, your data (database, `config.yaml`, `secrets.json`, `pengumon.log`)
  in `%LOCALAPPDATA%\Pengumon`.
- A Task Scheduler task named `Pengumon` that starts Pengumon every time you sign in, without a console window
  (`pengumonw.exe`), and restarts it if it stops. It is not a Windows service: it runs while you are signed in, as you.
  Pengumon therefore does not run while nobody is signed in (after a restart, until someone signs in, or when everyone is signed out): there are no probes and no history for that time. For a computer that must monitor without anyone signed in, use Linux, macOS (the system service) or the container on another machine.
  Windows may show a firewall prompt only if you change the listen address from `127.0.0.1`.
- Probing uses Windows' own ICMP API, which needs no special rights. Time resolution is about 1 ms there.

Check it with `pengumon service status` (the scripts print the full path of `pengumon.exe`; add the folder
`%LOCALAPPDATA%\Programs\Pengumon\venv\Scripts` to your PATH if you want the short command). Windows keeps logs of the
windowless run in `%LOCALAPPDATA%\Pengumon\pengumon.log`.

## macOS

**Needs:** macOS on Apple silicon or Intel, the Terminal's `curl` and `sh` (both ship with macOS), internet access to GitHub, and for the default install an administrator account (for sudo). In Terminal:

```sh
curl -fsSL https://github.com/pengupowered/pengumon/releases/latest/download/install.sh | sh
```

By default this installs a **system service** and asks for your password once (sudo), after saying why: it puts the
program in `/usr/local/pengumon`, creates a hidden account `_pengumon` with no login, and adds a LaunchDaemon that runs
Pengumon as that account from boot, before anyone signs in. A service run by the system is not subject to macOS's
"find devices on your local network" permission, which a program run from your own session is. Data is in
`/Library/Application Support/Pengumon`, the log in `pengumon.log` next to it.

Without sudo: add `--user`. That installs a LaunchAgent under your own account (program in
`~/Library/Application Support/Pengumon/app`, data in `~/Library/Application Support/Pengumon`) that starts when you sign
in. macOS may ask once whether Pengumon may find devices on your local network; allow it. The script also links
`pengumon` into `~/.local/bin` (as `uv` does) so the short command works; if that folder is not on your PATH it says
so and shows the line to add to your shell profile.

The pings and trace probes use an unprivileged ICMP socket, so no root is needed to probe.

## Linux

**Needs:** a systemd-based distribution on x86-64 or arm64, `curl` and `sh`, internet access to GitHub, and for the default install `sudo`. In a terminal:

```sh
curl -fsSL https://github.com/pengupowered/pengumon/releases/latest/download/install.sh | sh
```

By default this installs a **system service** and asks for your password once (sudo), after saying why: it puts the
program in `/opt/pengumon` (owned by root, so the service cannot change its own code) and adds a systemd unit
`pengumon.service`. The unit runs Pengumon as a throw-away user (`DynamicUser`) with `CAP_NET_RAW` as its only
privilege, so it can send ICMP without changing the system's `ping_group_range` setting, and with the rest of the system
read-only or hidden (`ProtectSystem=strict`, `ProtectHome`, `NoNewPrivileges`, a system call filter, and more).
`systemd-analyze security pengumon.service` rates it about 1.5 ("OK"); CI fails if it rises above 2.0. Data is in
`/var/lib/pengumon`.

Without sudo: add `--user`. That installs a systemd *user* unit that runs as you (program in `~/.local/share/pengumon`,
data in `~/.local/state/pengumon`). The script also links `pengumon` into `~/.local/bin` (as `uv` does), so
`pengumon doctor` and `pengumon run` work in a new terminal; if that folder is not on your PATH it says so and shows
the line to add to your shell profile. Two things differ:

- Many distributions (Debian, Ubuntu, Raspberry Pi OS) do not let ordinary users send ICMP. The script runs
  `pengumon doctor` and, if probing does not work, shows the one fix and offers to run it with sudo:
  `echo 'net.ipv4.ping_group_range = 0 2147483647' | sudo tee /etc/sysctl.d/60-unprivileged-ping.conf && sudo sysctl --system`.
- A user service stops when you log out unless lingering is on: `sudo loginctl enable-linger $USER`.

## Raspberry Pi

**Needs:** a **64-bit** Raspberry Pi OS (Pi 3, 4, 5 and Zero 2 W). The 32-bit images are not supported: several dependencies
publish no 32-bit ARM wheels, and the scripts refuse to run there (`uname -m` says `aarch64` on a 64-bit system). Then
follow [Linux](#linux): the system service is the right choice on a Pi that stays on, and a Pi that you only reach over
SSH needs [the dashboard opened to other devices](#opening-the-dashboard-from-other-devices). Raspberry Pi OS needs the
ping setting only for `--user`; the system service does not.

## Container

Docker or Podman on a Linux host, x86-64 or arm64. The published image is built from the same wheel as the native
install, runs as an unprivileged user with a read-only root filesystem and writes only to its data volume and a small
`/tmp` tmpfs (64 MB: it is memory, counted against the container's limit, so large scratch files such as SQLite's
temporary files go to `<data volume>/.tmp` instead). It uses host networking so the probes measure the host's own path.

```bash
mkdir pengumon && cd pengumon
curl -fsSL https://raw.githubusercontent.com/pengupowered/pengumon/main/compose.release.yaml -o compose.yaml
curl -fsSL https://raw.githubusercontent.com/pengupowered/pengumon/main/config.example.yaml -o config.yaml
                                      # no targets in it: Pengumon finds your network path itself (see First run)
docker compose up -d                  # or: podman compose up -d
```

Open `http://<host>:8000` and press **Review** on the banner (see [Your first minutes](#your-first-minutes)).
Settings (devices, service checks, alerts, thresholds, your line's capacity) live on the dashboard's **Settings** page.
`config.yaml` holds only the listen address, the port, the database path and the bootstrap of the
first import: on the first start Pengumon copies what the file says into the Settings page, once. After that, edits to
the file are ignored and the log says so (`config.yaml is ignored for settings`). The container mounts it read-only
anyway. The example has no active `targets:` (the path is discovered); a `targets:` list there is an optional fixed list,
used on the first start only.

Optional environment variables (access token, device passwords, ntfy, OpenTelemetry) go in a `.env` file next to
`compose.yaml`; [`.env.example`](../.env.example) lists them. Only the container reads a `.env`; a native install sets
them on the service ([below](#environment-variables-for-a-native-install)). The sign-in password, ntfy, device passwords
and alerts can also be set on the Settings page. The container listens on all interfaces, so the first person to open
the dashboard is asked who may open it, and the first answer stands ([Security](security.md#who-can-open-the-dashboard)).
"Anyone on my home network" is pre-selected, as the first setup page of a new router would be: it suits a home where
everyone on the network is trusted. Choose **Only people with a password** if the host's network has guests, other
people's devices, or a Wi-Fi password you have given out widely, or if you will open the port to the internet. Answer
it yourself soon after the first start, because until someone does, whoever opens the page first decides.
`PENGUMON_ACCESS_TOKEN` in `.env` sets the password instead, and then the question is never asked.

- **Port**: the container listens on 8000. To change it, put `PENGUMON_PORT=8080` (for example) in `.env` next to
  `compose.yaml` and run `docker compose up -d` again, then open `http://<host>:8080`. `config.yaml`'s `server.port` does
  not work for the container, because the variable in `compose.yaml` always wins over it. The container uses the host's
  network, so the port must be free on the host. If it is not, the container stops and Docker restarts it again and
  again; `docker compose logs` shows `[Errno 98] error while attempting to bind on address ('0.0.0.0', 8000): address
  already in use`. Pick another port, or stop the program that has this one (`ss -ltnp | grep 8000` names it).
- **Names**: the container is named by Compose from the folder (`pengumon-pengumon-1` for a folder called `pengumon`),
  so it cannot clash with another container called `pengumon`. Run the commands here in the folder that holds
  `compose.yaml`: `docker compose logs -f`, `docker compose exec pengumon pengumon doctor`.
- **Time zone**: the image runs in UTC. Set `TZ` in `.env` to your zone (for example `TZ=America/New_York`; the
  host's is in `timedatectl` or the `/etc/localtime` link), so that quiet hours, the daily route check and the
  reports' days follow your clock; the Settings page (Display, Time zone) starts with it and can change it.
  `scripts/deploy.sh` sets it from the host by itself.
- **Rootless Podman** needs unprivileged ping allowed for your user, once:
  `echo 'net.ipv4.ping_group_range = 0 2147483647' | sudo tee /etc/sysctl.d/60-unprivileged-ping.conf && sudo sysctl --system`.
  `docker compose exec pengumon pengumon doctor` (or `podman compose exec`) says whether probing works.
- **Docker Desktop on macOS and Windows** is not supported: its containers run inside a virtual machine, so host
  networking attaches to that VM and the probes would measure the VM's path. Use the native install there.
- **Upgrade**: change the version in the `image:` line of `compose.yaml` to the newest
  [release](https://github.com/pengupowered/pengumon/releases) and run `docker compose up -d` again. The data lives in
  the `pengumon_data` volume. Pengumon backs the data up itself before it upgrades the database
  ([below](#automatic-backup-before-an-upgrade)); `docker compose exec pengumon pengumon backup` makes one whenever you like.
- **Remove**: `docker compose down` (the volume stays; `docker compose down -v` deletes it too).

### Building from source instead

```bash
git clone https://github.com/pengupowered/pengumon.git
cd pengumon
cp config.example.yaml config.yaml    # no targets in it: the path is discovered on the first visit
cp .env.example .env                  # optional: access token, device passwords, ntfy
docker compose up -d --build          # or: podman-compose up -d --build
```

`scripts/deploy.sh` is the maintainer's deploy: it adds a dependency audit, a rollback image and a database backup
before rebuilding. The one rollback point it keeps is the previous image tagged `pre-deploy-<stamp>` and a folder
`~/backups/pengumon/<stamp>/` holding the database and `secrets.json`, with `<stamp>` like `2026-11-11-143005`, to the
second (it refuses to reuse a stamp, so two deploys in one second stop instead of overwriting the first rollback point).
To roll back, restore both the database and `secrets.json` from that folder: the newer `secrets.json` holds the
password as a hash that an older version cannot read.

## Your first minutes

1. Open `http://127.0.0.1:8000` (on the same computer; the install script opens it for you). The first visit asks
   **Who can open this dashboard?**: "Anyone on my home network" (no password, the usual choice while it listens on
   this computer only) or "Only people with a password" (Pengumon proposes one and shows it once; this browser stays
   signed in). Settings > Sign-in changes it later ([Security](security.md#who-can-open-the-dashboard)).
2. ![The first-run dialog's second step, Check your network path](images/first-run-path.png)
   The dialog then goes on to **Check your network path**: it traces the way from this computer to the internet (a few
   seconds) and shows what it found as your home, your provider (collapsed) and beyond, each with how sure it is. Press
   **Use this path** to accept it, **Edit…** to change hops, roles or names first (the path editor opens with the same
   draft), or **Decide later**: **Path health** then shows "Pengumon found your network path" with **Review**, which opens
   the editor. Until you apply a path the default targets are probed. A stop that never answers ping is not a fault: once
   it is probed it shows gray as "No ping answer", and counts as no outage. What discovery sends where is in
   [discovery.md](discovery.md); the editor is in [path-editor.md](path-editor.md).
3. Open **Settings** (it opens at Devices and services) to add a router or modem, and to set up what you want to be told
   about: alerts, your own apps, your line's capacity. **Add a device** asks what kind it is first and says how well each
   kind has been tested. Changes apply at once and need no restart; none of it is edited in `config.yaml` (see
   [configuration.md](configuration.md)).
4. A week of history makes the charts and reports useful. Nothing leaves your computer unless you turn on alerts, the
   OpenTelemetry export ([telemetry.md](telemetry.md)) or the speed test ([speedtest.md](speedtest.md)).

## Opening the dashboard from other devices

By default Pengumon listens on `127.0.0.1`, this computer only, which is also why no firewall prompt appears. To open it
from a phone or another computer (the usual case on a Raspberry Pi or a server):

1. Set a password: **Settings > Sign-in > Set a password** on this computer (Pengumon proposes one, shows it with Copy,
   and keeps this browser signed in). Without one, anyone who can reach the port can read the data and change settings.
2. Listen on the network: `pengumon service install --host 0.0.0.0` (add `--system` or `--user` as the same install
   used), or `server.host: "0.0.0.0"` in `config.yaml` and a restart (the listen address is one of the few things that file still
   holds). Containers already do.
3. Open `http://<computer's address>:8000` and sign in with the password (the sign-in page calls it the access token).
   If you use a name that is not an IP address, a single word or `.lan`, `.local`, `.home.arpa` or `.internal`, add it
   to `PENGUMON_ALLOWED_HOSTS` ([Security](security.md)).
4. Your computer's firewall must allow the port; the install scripts do not open it.

HTTPS is optional: with your own certificate (`PENGUMON_TLS_CERT` and `PENGUMON_TLS_KEY`) or behind a reverse proxy
([Security](security.md#https)).

The password can also come from the service's environment, `PENGUMON_ACCESS_TOKEN` (it then wins over the Settings
page, which says so). Setting it for a native service: on Linux, `sudo systemctl edit pengumon` (system service) or
`systemctl --user edit pengumon`, add

```ini
[Service]
Environment=PENGUMON_ACCESS_TOKEN=put-your-token-here
```

and `sudo systemctl restart pengumon` (`systemctl --user restart pengumon`). On macOS the token goes in the
`EnvironmentVariables` of the LaunchDaemon or LaunchAgent plist, and on Windows in a per-user environment variable
(`setx PENGUMON_ACCESS_TOKEN ...`) followed by a sign-out and sign-in; these two have not been tried on a real computer.

### Environment variables for a native install

A native install has no `.env`. Any other `PENGUMON_*` variable (for example `PENGUMON_NOTIFY_URL`, or
`PENGUMON_ALLOWED_HOSTS`) is set the same way as the token above: another `Environment=` line in the systemd override,
another entry in the plist's `EnvironmentVariables`, another `setx`. A variable that is set wins over the same setting
on the Settings page, which shows it as set by the environment. Most of them are optional, because the Settings page
covers ntfy, webhooks and device passwords.

## Upgrade

Run the same install script again (it fetches the newest release, or pass `--version X.Y.Z`). It first runs
`pengumon backup` (a consistent copy of the database, `secrets.json` and `sessions.json` in `backups/` inside the data
directory; it runs as the service's own account, so it can read the data: on Linux through `systemd-run` with the service's DynamicUser identity, on macOS with `sudo -u _pengumon`) and stops if the backup fails, removes the old service, reinstalls the program from the new release, and
installs the service again. Your settings and data are not touched. Containers: see above, and for the program installed with uv, [the uv section](#quick-way-uv-tool-install).

Your database is changed for the new version on its first start, by itself: there is nothing to run. Before it does,
Pengumon backs the data up itself (below). Each change is one
step, all or nothing, so a stop part-way leaves the previous state and the next start does it again. Most take no time;
a few that reshape a big table take seconds to a minute on a large database, and the log says so (the list is in
[storage.md](storage.md#schema-versions)). The dashboard tabs that were open before notice the new version and offer to
reload.

### Automatic backup before an upgrade

Whenever a start finds a database that needs upgrading (an existing one with an older schema, not a new one), Pengumon
first backs up the database, `secrets.json` and `sessions.json` into `backups/<date-time>-before-v<old>-to-v<new>/` in
the data directory, and logs where. This is the same copy `pengumon backup` makes, and it happens in the container too:
the data directory is the `pengumon_data` volume, so the backup is inside it, not in the container's memory. The newest
three of these automatic folders are kept; older ones are deleted, except that the folder from the **lowest schema
version** is kept as well until a later upgrade shows that upgrade finished. (A migration that fails half way, with a
service that restarts by itself, makes a new backup at every start; without this the backup the older release can start
on would be pushed out after three restarts.) Folders you made with `pengumon backup` or that a restore made are never
deleted.

If the backup cannot be made (the disk is nearly full: the copy needs as much free space as the database and its log), **Pengumon does
not upgrade and does not start**; it says why and the database stays as it was. Free some space (delete old folders in
`backups/`) and start again. If there is room for the backup but perhaps not for the upgrade after it (about the size of
the database again, measured on the database's own disk), the log warns and the upgrade goes ahead. If you know you do not want the backup, set `PENGUMON_SKIP_UPGRADE_BACKUP=1` in the
environment (in `compose.yaml` or the `.env` next to it; for a service, in its environment). It stays in force for every
start for as long as it is set, so take it away again after that upgrade.

### Going back to an older version

A database a newer version has changed cannot be used by an older one. From this version on Pengumon **refuses to start**
on a database written by a newer version, with the message `This database was written by a newer Pengumon (schema vN);
this version understands up to vM`, and does not write to it (older builds only logged a warning and ran without your
stored settings). Going back is therefore always the older program **and** the backup the upgrade made:

1. Find the backup: `backups/<date-time>-before-v<old>-to-v<new>/` in the data directory (`pengumon paths`; for the
   Linux system service `sudo /opt/pengumon/venv/bin/pengumon paths --system`). The upgrade made it just before it
   changed anything. With a version that has `pengumon restore`, stop the service and run
   `pengumon restore <folder>` before installing the older one (see [Restoring a backup](#restoring-a-backup)); the
   steps below do the same by hand.
2. Install the older version: the same install line with `--version X.Y.Z` (Windows: `-Version X.Y.Z`).
3. Stop the service, keeping the data: `pengumon service uninstall` (for the Linux and macOS system service:
   `sudo /opt/pengumon/venv/bin/pengumon service uninstall --system`, on macOS from `/usr/local/pengumon/venv/bin/`).
4. Copy the backup's `pengumon.db`, `secrets.json` and `sessions.json` over the ones in the data directory (with `sudo`
   for a system service), and delete `pengumon.db-wal` and `pengumon.db-shm` there if they exist: they belong to the newer
   database. Restore `secrets.json` together with the database: a newer one can hold the password in a form an older
   version cannot read. On macOS give the files back to the service's account: `sudo chown _pengumon <the three files>`
   (on Linux the system service takes them over by itself when it starts).
5. Start it again: `pengumon service install` (system service: `sudo ... service install --system`), with the `--host`
   and `--port` you used before, if they were not the defaults.

Whatever was recorded between the upgrade and going back is lost (it is in the newer database only). Containers: stop it
(`docker compose stop`), restore the backup with the version you have now
(`docker compose run --rm pengumon pengumon restore /app/data/backups/<folder>`; the automatic backups are in the data
volume), then put the older version in the `image:` line and run `docker compose up -d`.

### Restoring a backup

`pengumon restore <folder>` puts a folder made by `pengumon backup` or by the automatic backup back in place of the
current data. Stop Pengumon first (`systemctl stop pengumon` for the Linux system service, `systemctl --user stop pengumon` for a user
one, `launchctl bootout system/<label>` on macOS, `schtasks /End /TN Pengumon` on Windows, `docker compose stop` for the container; in the container, with it stopped, use `docker compose run --rm pengumon pengumon restore /app/data/backups/<folder>`, which
runs the restore in a one-off container with the same image and data volume).
It checks the folder first: it must hold a `pengumon.db` that is a valid, undamaged SQLite database, and its schema must
not be newer than this version (it says what it found). It refuses to run while Pengumon has the database open, and when this account cannot open the current database at all
(owned by the service's account: run it with `sudo ... --system`); it
tests that by asking SQLite for an exclusive lock, which fails while any other process, even an idle Pengumon, still has
the database open. The current database (with its `-wal` and `-shm` files) and the `secrets.json` and `sessions.json` the
backup replaces are **kept**, never deleted, in `backups/<date-time>-before-restore/` (as hard links or copies, so
`pengumon.db` exists at every moment and a crash cannot leave none); then the backup's files are
copied in (mode 0600). A backup made without `secrets.json` leaves the current one in place. If the restored database is
older than this version, the next start upgrades it (after a new automatic backup). The files are written under
temporary names first and flushed to disk, and the in-use test is repeated right before the renames. A restored
`sessions.json` also brings back the sessions that were signed in when the backup was made, including ones signed out
since: use "Sign out everywhere" on the dashboard after a restore if that matters. `--system` restores the Linux or
macOS system service's data (run with `sudo`).

### Backing up the data

`pengumon backup [--to DIR]` copies the database, `secrets.json` and `sessions.json` to a timestamped folder (default
`backups/` inside the data directory). It works on the data directory that `pengumon paths` prints for the user running
it. That is the service's data for a `--user` install and for the container (`docker compose exec pengumon pengumon backup`).
For a **system service on Linux** the data belongs to the service's own account, so the plain command, run as you, looks
in your home directory and finds nothing (it says so, and points here). Use `--system`:
`sudo /opt/pengumon/venv/bin/pengumon backup --system --to ~/pengumon-backups` (`--to` is required), and
`sudo /opt/pengumon/venv/bin/pengumon paths --system` shows where the service keeps its data and its `config.yaml`
(`/var/lib/pengumon`; on macOS `/Library/Application Support/Pengumon`). An upgrade with the install script runs the
backup for you, as the service's account.
The previous program stays next to the new one as `venv.old` (in the app folder) until the next install; if the upgrade
fails before the new program has started once (or you interrupt it), the script puts it back and starts the old service again. On Linux and macOS a data folder inside the program folder is refused, and so is a system install's program folder that is not owned by root or can be written by others.

## Uninstall

```sh
curl -fsSL https://github.com/pengupowered/pengumon/releases/latest/download/install.sh | sh -s -- --uninstall
```

On Windows: `install.ps1 -Uninstall`. This removes the service and the program (installed with uv instead? see
[the uv section](#quick-way-uv-tool-install)); **your data stays** in the data
directory (each system's section above names it; `pengumon paths` prints it). Delete that folder yourself if you want
it gone. On macOS the hidden
`_pengumon` account also stays, because it owns the data. Without the script: `pengumon service uninstall` removes only
the service.

Also left behind on Linux: if you set the access token with `systemctl edit pengumon`, that file
(`/etc/systemd/system/pengumon.service.d/`) holds the token and stays. Delete it if you no longer want it on the disk.
The data directory also holds `secrets.json` (webhook addresses and device passwords) and your backups.

## The `pengumon service` command

The scripts use it, and you can use it directly from the installed program:

- `pengumon service install [--system | --user] [--host H] [--port N] [--dry-run]`: Writes the unit, plist or task for this system and starts it. As root the default is the system service, otherwise the per-user one; Windows has only the per-user task. `--dry-run` prints what it would do and the files, changing nothing.
- `pengumon service uninstall [--system | --user]`: Stops and removes the service, keeping the data.
- `pengumon service status`: Whether the service is installed, running and answering `/api/health`. Exit 0 yes, 1 installed but not answering, 3 not installed.

The other commands: `pengumon run [--host H] [--port N]` starts the server in this terminal (the default when you give
none), `pengumon version` prints the version, `pengumon paths [--system]` shows where the config, data and database are
and the listen address, `pengumon backup [--to DIR] [--system]` copies the database, `secrets.json` and
`sessions.json`, `pengumon restore FOLDER [--system]` puts such a folder back
([below](#restoring-a-backup)), `pengumon settings check-import --config C --db D [--secrets S] [--live]` rehearses the
one-time import of a `config.yaml` on copies and writes nothing ([configuration.md](configuration.md)), and
`pengumon doctor` says whether this computer can probe and what fixes it (exit 0 when it can). `pengumon service
uninstall` also takes `--dry-run`.

## Troubleshooting

First run `pengumon doctor` and `pengumon service status`. The script prints where `pengumon` is; if the short command is
not found, give its full path.

**Linux**

- Log: `journalctl -u pengumon -e` (system service) or `journalctl --user -u pengumon -e` (per-user).
- "ICMP not permitted" in doctor with `--user`: run the sysctl command above (Debian, Ubuntu, Mint, Raspberry Pi OS).
  The system service does not need it.
- A per-user service that stops when you log out: `sudo loginctl enable-linger $USER`.
- `systemd-analyze security pengumon.service` shows how locked down the system service is.
- Port in use: install with `--port N` or stop the other program.

**macOS**

- Log: `pengumon.log` in the data directory (`/Library/Application Support/Pengumon` for the daemon,
  `~/Library/Application Support/Pengumon` for `--user`). `sudo launchctl print system/com.pengupowered.pengumon` (or
  `launchctl print gui/$(id -u)/com.pengupowered.pengumon` for the agent) shows its state.
- Probes to your router fail in a per-user install: check System Settings > Privacy & Security > Local Network and allow
  Pengumon (or Terminal, if it was started from there), or reinstall as the system service, which is not subject to it.

**Windows**

- Log: `%LOCALAPPDATA%\Pengumon\pengumon.log`. The task is `Pengumon` in Task Scheduler (`schtasks /query /tn Pengumon`).
- It runs only while you are signed in. If `irm ... | iex` is blocked by your execution policy, download `install.ps1`
  and run `powershell -ExecutionPolicy Bypass -File install.ps1`.
- Security software that blocks the script: it only downloads from github.com and the uv release host, and the file
  hashes are checked ([Checking a download](#checking-a-download)).

**Everywhere**

- The page says "Not connected" or is empty right after start: the first probe round takes a few seconds; reload.
- `http://127.0.0.1:8000/api/health` answers 200 once the first round is done.
- Discovery finds fewer hops than you expect: some routers do not answer the trace at all; add them by address in the
  editor ([path-editor.md](path-editor.md)).

## Checking a download

Each release lists `SHA256SUMS` and the scripts check it themselves. The files also carry signed build provenance, which
proves they were built from this repository by the release workflow (needs the [GitHub CLI](https://cli.github.com/)):

```sh
gh attestation verify pengumon-X.Y.Z-py3-none-any.whl --repo pengupowered/pengumon
```

The container image has one too: `gh attestation verify oci://ghcr.io/pengupowered/pengumon:X.Y.Z --repo pengupowered/pengumon`.

What the `SHA256SUMS` check protects against: a corrupt or partial download, a file from another release mixed in, and
files swapped in a `--from` folder. What it does not: a compromised release, which replaces the files and `SHA256SUMS`
together, because both come from the same place. The download is protected by TLS, so never point `PENGUMON_RELEASE_URL`
at an `http://` address. The attestation above (optional, and it needs the GitHub CLI) is what proves who built the files.

## Quick way: pip install

With Python 3.11 or newer you can use plain pip, into a virtual environment of its own (do not install it into your
system Python):

```sh
python3 -m venv ~/pengumon-venv        # Windows: py -m venv %USERPROFILE%\pengumon-venv
~/pengumon-venv/bin/pip install pengumon     # Windows: %USERPROFILE%\pengumon-venv\Scripts\pip install pengumon
~/pengumon-venv/bin/pengumon version
~/pengumon-venv/bin/pengumon paths
~/pengumon-venv/bin/pengumon run             # stays in the foreground; Ctrl+C stops it
```

Like the uv route it does not check dependency hashes and does not set up the service: after `pengumon run` works, run
`pengumon service install --user` to start it automatically. Started without a `config.yaml` it uses defaults: it listens
on `127.0.0.1:8000`, and keeps its data (database, `secrets.json`, `sessions.json`, backups) in the data directory that
`pengumon paths` prints, and looks for `config.yaml` there (it is optional, and missing is fine). That directory is
`~/.local/state/pengumon` on Linux, `~/Library/Application Support/Pengumon` on macOS and
`%LOCALAPPDATA%\Pengumon` on Windows; `PENGUMON_DATA` moves it. To upgrade: `pip install --upgrade pengumon` in the same
environment (back up first with `pengumon backup`), then `pengumon service install --user` again if you use the service.

## Quick way: uv tool install

If you already have [uv](https://docs.astral.sh/uv/), `uv tool install pengumon` installs the same wheel from PyPI
into its own environment and puts `pengumon` on your PATH. It does **not** check dependency hashes (use the install
script for that), and it does not set up the service: run `pengumon service install --user`, or start it with
`pengumon run`. To keep the 7-day cooldown on new releases that this project applies to its own dependencies, use
`uv tool install --exclude-newer "7 days" --exclude-newer-package "pengumon=0 days" pengumon`: "7 days" holds back
dependencies, and Pengumon itself gets no delay (a plain `--exclude-newer "7 days ago"` would hide Pengumon's own new
release for a week). PyPI releases need the maintainer's approval, so PyPI can lag a GitHub release by a few minutes.

**Upgrade** with uv: back up first (`pengumon backup`), then `uv tool upgrade pengumon` (or
`uv tool install --force pengumon`; both skip the hash check, like the first install), then `pengumon service install
--user`. That restarts the service on the new program and keeps its listen address and port. Until you do, the service
keeps running the old program; `pengumon service status` says so when the two differ.

**Remove** in this order: `pengumon service uninstall --user` first, then `uv tool uninstall pengumon`. If you remove
the program first, the service stays registered but no longer starts, because the program it starts is gone (if you
did, run `systemctl --user disable --now pengumon` and delete `~/.config/systemd/user/pengumon.service`). Your data
stays either way; `pengumon paths` (run it before you uninstall) says where it is.
