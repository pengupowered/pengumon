# Changelog

All notable changes to Pengumon are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.1.0] - 2026-12-22
### Added
- **The last 24 hours, under the headline:** "Last 24 h: 1 outage, 8 min, at 04:52, on the line or provider" (or "No outages"),
  with a button that shows it in the Incidents card. A page that is green now no longer hides this morning's outage.
- **Good for calls:** the Reliability card, `GET /api/report` (`calls`) and the MCP `report` say how much of the time the line
  was good enough for a voice call, with a score. An estimate from delay, jitter and loss (the E-model, docs/diagnosis.md).
- **ISP dossier: Download CSV and Print.** The CSV has one row per outage of the dialog's window (no device names or
  addresses; `GET /api/incidents/dossier.csv`). Print gives the document alone on light paper, also for "Save as PDF".
- **Brief losses.** Loss that is over within 15 seconds is counted per day and by stage, with how many came during an upload or
  download burst, in the Reliability report's data, the dossier, the AI pack and the MCP `incidents` tool (new fields, and
  `GET /api/brief-losses`), instead of filling the incident list (schema v27). The Incidents and Reliability cards show them
  beside the latency spikes, and the rules preview in Settings counts them.
- **Alerts survive the outage.** An alert that cannot leave because the internet is down is kept and sent when the line is back,
  as one message per outage ("your connection was down 08:35-08:43, line"), not a late start and end. Each channel has its
  own list (10 alerts, 24 hours); one in the home still hears at once. A server that never answers gets an alert three times
  at most. The repeat window now counts for each channel on its own. An alert counts as sent only when a channel took it
  ([webhooks.md](docs/webhooks.md#when-a-channel-cannot-be-reached)). A restart loses what waits, except new devices.
- **Certificates of your own apps.** The Host services card shows how many days an HTTPS app's certificate is still valid, and an
  alert goes out once 14 days before the end and once when it has expired (new events `certificate_expiring` and
  `certificate_expired`, new fields `expires_at` and `service_ids`; `certificate` in `GET /api/services`). Works with a home CA, and
  says when it is the CA's that expired; several apps with one certificate get one alert; opens no incident.
- **Times that repeat.** When loss keeps coming back at the same time of day (daily, every few days or weekly), the Incidents card
  says so above the list, with the device at home whose traffic fits, when one clearly does: "04:52, every second day: a short
  loss while a device at home (Speaker) uploads and downloads heavily; probably not your provider". Its incidents get a
  "repeats" tag; "Show" lists them, "Hide this" puts the note away until the pattern changes. Also in the AI pack (never with a
  name), the MCP `incidents` tool and `GET /api/repeats`.
- **Minor incidents look minor:** gray, named plainly ("One internet server is not answering", "IPv6 is not working; IPv4
  is"), with no red or amber hop in Path health; the Reliability card and the dossier say how many they leave out.

### Changed
- **Hop details starts folded.** Its header says in one line whether every target answers, or names the one in trouble; Show opens
  the table, and each browser remembers the choice.
- **Settings > Advanced is split into nine groups** (Hop colors, Line signal levels, Router levels, ...), each with its own entry in the
  menu. No setting was removed or renamed. The parts you opened stay open after a Save.
- The banner on an install without a router or modem says what one is good for: telling a busy line from a provider fault.
- A shorter README; the list of all documentation is now [docs/README.md](docs/README.md).
- **Loss becomes an incident only after 15 seconds,** and then starts where it began. Alerts about a real outage come at most
  15 seconds later. A line that keeps dropping is not let off: after 3 drops within 30 minutes the next one is an incident at
  once, however short. Set `classifier.loss_incident_after_seconds` (Settings > Outage rules) to 0 for an incident at once, as
  before. Incidents already stored stay as they are.

### Fixed
- **Hop details' options menu** (move, hide, colors) was missing on a wide screen.
- **ISP dossier:** it leads with the outages and shows each hop's loss during them, instead of saying no failing hop was
  isolated because a week's average hides short outages. The support ticket lists only outages at the line or in the
  provider's network; short ones at a time that repeats while your home loads the line (the CSV's `repeats_at`), those that
  started at the router or modem, or were short and came right after a restart of your own router or modem,
  are counted and left out.
- **Webhook header secrets from the environment:** when two names read the same variable (`my-token` and `my_token`), typing the
  secret for one webhook no longer stops it for the webhooks that use the other name.
- **Cable modem card:** a burst of uncorrectable errors no longer disappears with the next reading: for a day the card says
  when it was and on how many channels. A channel or two outside the good range are named (number, frequency and why), not
  only counted. `GET /api/devices/{id}` has `last_error_burst` for this.
- **Client lists:** a DHCP client string ("android-dhcp-14", "MSFT 5.0") is no longer shown as a device's maker, and an
  Android device whose own name says it is a TV or a watch is no longer called a phone.
- **Internet use:** app names that say nothing about the app (SSL/TLS, General, QUIC) are one "Other / encrypted" row, which
  opens to its parts. A device's line names its biggest named app. The API keeps the router's own figures.
- **Dossier and AI pack:** building them no longer holds up the live feed for up to half a second; the heavy part runs
  beside it.
- **Path health with many stages:** names no longer get cut to "ISP ho…". Where there is no room, every card takes a short one
  ("ISP 1", "IPv6"); the full name is in the tooltip and read to screen readers.
- **When it breaks:** its sentence no longer blames the provider for loss that began at your own router or gateway, counts a day
  only with a real share of the loss, and says "worth naming" only for 3 days or more. The loss grid has a new `lost_past_home`.
- **Settings import:** a large file no longer stops the probes and the dashboard while it is read. One import (settings or path)
  is read at a time; a second one is told to try again.
- **Router history:** the route is rate limited (120 a minute).
- **Device replies:** only the usual charsets (UTF-8, ASCII, Latin-1, Windows-125x) are taken from a reply's Content-Type; anything
  else is read as UTF-8. A reply naming a slow codec (punycode) could stop the whole app for minutes.
- **Bad figures from a modem or router:** infinite or impossible numbers are now missing readings. Before, they could make the
  modem, clients and dossier pages fail, or one client could fail the router's whole poll. Ones already stored are skipped.
- **Network discovery:** one malformed UPnP answer no longer stops the UPnP step for every device.
- **A card that fails to start** no longer takes the cards after it, the menus and the tabs with it: only that card says it
  failed.
- **Uptime and When it breaks:** a refresh that fails keeps what is shown and says it is out of date, instead of replacing
  the card with an error.
- **Starship theme:** the device chips in the card headers ("+ ASUS router") can be read.
- **Every chart on a phone:** the times and dates under a chart no longer run into each other in a monospaced theme (Amber CRT,
  Digital Rain); when there is no room for all of them, every second or third is named. It showed most on the Speed card's week.
- **Speed card:** "All" names the days while the stored tests cover less than 90 days, as the other charts do, not one lone month.
- **One silent server is not an internet outage.** Public servers are judged one by one: the line or the provider is blamed only
  when most of the IPv4 servers fail. One silent server, or IPv6 failing while IPv4 works, is recorded as a minor incident of its
  own: no alert, no down time, no outage, and it never hides a real one. With a single public server nothing changes.
- **A setup without a public server** (provider hops only) no longer misses a total outage: the hop's loss counts when nothing beyond
  it is probed. The metric `pengumon_incidents_total` leaves minor incidents out.
- **The cause of an incident is judged again when it ends:** what failed first is the cause, what failed later is not. A
  modem or router restart that began by looking like a line outage is now recorded as what it was, and the "resolved" alert says so.
- **Latency chart:** the router's download behind it was missing for everything older than 48 hours on the 7, 30 and 90 day
  views and "All". It now comes as averages of the same width as the chart's points, in a much smaller answer.
- **AI pack, Anonymized and Vague:** figures in a table were read as an address (`0.11 % | 11.3 ms` as 1.1.1.1), which
  removed a number and a column. An address is now looked for only as addresses are written.

### Security
- **Guesses of a saved webhook header secret or ntfy token are counted.** With a password set, a browser left signed in could try
  values in Settings and see from the answer whether one was right. After 5 wrong ones within an hour, a Save that types that
  secret needs the current password, as for secrets from the environment.
- **Set up** never shows the salted fingerprint of a saved password as the address it was last used at. It could after a
  downgrade and an upgrade.
- **The log:** the address of a refused request is written as one short, escaped line. Before, anyone who could reach the port
  could put line breaks in it to forge log lines, or fill the log with very long ones (homeguard 29c8d68).
- **`pengumon restore`** creates the copy of `secrets.json` readable by its owner only from the first byte. Before, another
  account on the same computer could open it for a moment. On a new computer the data folder is private too.
- **Unfinished requests and unread answers can no longer fill the memory.** Any device that could reach the port, signed in
  or not, could open connections, never finish its requests or never read the answers, and so stop Pengumon. There are now
  limits on open connections (256, and 64 from one address), on the time to send a request, on its headers (100, and 32 KB),
  and on the memory held for unfinished requests and unread answers; an answer of which nothing is read for a minute is cut.
  Answers that can be megabytes (histories, incidents, outages) are built four at a time while the others wait, and are not
  kept uncompressed while they are sent. A backup being downloaded waits when there is no room; it is not dropped.
  One address can hold 16 of the 64 live connections. Normal use does not come near them. If you use Pengumon through a
  reverse proxy, name it in `PENGUMON_TRUSTED_PROXIES`, or all who use it share one address's limits
  ([security.md](docs/security.md#what-pengumon-reads-and-how-much)).
  New metric: `pengumon_http_connections_refused_total`.
- The systemd and launchd services allow 65,536 open files instead of the system's default (often 1,024). An installed
  service gets this when you run the install script again.
- **HTTPS:** a stop no longer hangs on a connection whose client left at the wrong moment.

## [1.0.1] - 2026-12-19
### Fixed
- **Reliability card:** the downtime no longer runs over the number of incidents in the Amber CRT and Digital Rain themes, and in
  Mission Control on a phone.
- **Line card:** with a count of errors in the millions, the word after it no longer runs off the card in Mission Control on a
  phone.
- **Latency and Clients charts:** past 90 days the first month's name is no longer printed over the second's, and no month in
  between goes missing for it.
- **Charts over months on a phone:** the month names no longer touch each other in a monospaced theme (every second or third
  month is named when there is no room for all).

### Security
- **Test tooling only, never part of an install:** the browser tests' ESLint is 10.17.0, with minimatch 11.0.12 (GHSA-c859-jr93-m5j4)
  and cross-spawn 7.1.2 (GHSA-m6qr-m48x-3xhh, GHSA-w3gc-668g-rf8f), and ws is 8.23.2. Pengumon itself was not affected.

### Changed
- **Test tooling only:** the browser tests take less than half the time. What needs no browser is tested in plain Node, and every card
  is checked in every theme and width on one loaded page. `scripts/test-ui.sh --quick` runs only those small tests.

## [1.0.0] - 2026-11-29
### Added
- **New-device alerts.** Pengumon tells you when a device it has not seen before joins your network, and again (at most once
  a day) when a device you have not marked as known comes back. It is on by default, needs a router that lists its clients,
  and sends nothing for the devices already there: each router's first client list, online devices and the offline ones it
  remembers, is learned silently, so upgrading does not start an alert burst. The alert goes to your ntfy topic and webhooks
  as a new `device_new` event (the `json` payload gains a `devices` list, `null` for the other events; the link ends in
  `#new-devices`). Local network shows New devices with a badge and a filter, and **Mark as known** (with an optional name)
  and **Forget** buttons; the Alerts dialog and Settings > Alerts have the two switches (`alerts.new_devices.enabled`,
  `alerts.new_devices.follow_quiet_hours`: held until quiet hours end, then one message, or sent at once).
  **Privacy:** with full details an alert carries the device's name, MAC address and IP address, and they go to whatever ntfy
  server and webhooks you configured. On the public ntfy.sh server the topic name is the only protection, so use a long
  random topic or your own server. Full details are sent when `privacy.client_details` is `full`, or `token` (the default)
  with a password set; `masked`, and `token` without a password, send only the maker and the last four characters of the
  address. Pengumon stores for each device only an opaque key, the maker, those four characters and the times (schema v26),
  never a MAC, an IP address or a name (a name you give at Mark as known is stored like the other device names); to switch
  the alerts off, turn off "Alert me about new devices". Details: [clients.md](docs/clients.md#new-devices),
  [webhooks.md](docs/webhooks.md#device_new).
- **Pengumon backs your data up itself before it upgrades the database, in the container too.** When a start finds an
  existing database with an older schema, it first copies the database, `secrets.json` and `sessions.json` into
  `backups/<date-time>-before-v<old>-to-v<new>/` in the data directory (the data volume in the container), and keeps the
  newest three of those. If the backup cannot be made (the disk is full), Pengumon says why and does not upgrade, so the
  database stays as it was. `PENGUMON_SKIP_UPGRADE_BACKUP=1` skips it. Until now only the install scripts backed up.
- **`pengumon restore <folder>` puts a backup back.** It checks the folder (a valid database, not from a newer
  Pengumon), refuses while Pengumon is running on the data, keeps what it replaces in
  `backups/<date-time>-before-restore/` instead of deleting it, and puts the backup in place. `--system` does it for the
  system service. Restoring used to be copying files by hand.
- **A compatibility promise for 1.0** ([docs/compatibility.md](docs/compatibility.md)): from 1.0 the `config.yaml` keys, the
  `PENGUMON_*` variables, the `pengumon` commands, the settings export, the documented `/api` routes and fields, the MCP
  tools, the metrics and the webhook and ntfy alerts stay stable within 1.x. A rename or removal is a deprecation first
  (the old name keeps working, with a warning, until 2.0, and is listed under "Deprecated"), upgrades go straight from any
  1.x to a later one, and downgrades are done with the backup the upgrade made. The text of an alert (`title`,
  `message`) is not part of it: match on `event`, `severity` and `cause`. Logger names are not part of it either, except
  `pengumon.drivers` (the one the docs tell you to set; a test keeps every driver logging under it). Until 1.0 these may
  still change, with a note here.
- **The public surfaces are now checked in CI.** Snapshots in `tests/contracts/` fail the build when something promised is
  removed or changed, and when anything is added without the snapshot being updated on purpose: the API routes and
  parameters, the response fields api.md names (the key paths and JSON types of 16 public routes, read from a seeded app),
  the MCP tools, the metrics, the `PENGUMON_*` variables, the CLI, the `config.yaml` keys, and the alert vocabulary (the
  `event` and `severity` values, the `cause` codes, the fields of the `json` payload and the ntfy headers). The nine
  `cause` codes of docs/webhooks.md are the public ones; `nominal`, `load_induced_latency`, `speed_test` and
  `service_unavailable` are internal and are never sent, which webhooks.md now says. api.md and compatibility.md also list
  the dashboard's own routes (the settings schema and previews, the path editor's preview and route-check notice, the
  themes list, the oldest stored times, the storage figures, the latency spikes): they are documented but not promised, so
  their paths and fields (such as the `feature` of each setting in `/api/settings/schema`) may change in any release.
- **The settings export has a format marker.** A file from Settings > Export now starts with `pengumon_export: 1` (the
  format) and `pengumon_version`, so a later Pengumon knows which rules the file was written under. Import reads files
  with and without the marker, so exports from older versions keep importing (a frozen old export is in the tests), and
  refuses a file with a newer format number with a message that says so.
- **Each card names the devices its data comes from**, as chips in its header: a solid chip when the card needs the
  device, a dashed "+" chip when the device only adds a part and the card works without it (the Speed card's line
  measured by your router, the load under the Latency chart). A chip says what that device feeds there, with Preview
  without it. The Cable modem card's subtitle names its device, as the Router card's does.
- **The Router card says why a reading is missing.** Where it showed a bare "–", a reading the router refuses to
  Pengumon's login (CPU and memory on OpenWrt as root, whose permissions leave them out) now shows "Not read", one the
  router does not report at all (an SNMP agent without its host tables) "Not given", and a count that is only a guess
  (OpenWrt's wired count without its ARP table) "≈ About". The chip says why, how to fix it and since when; the
  device's card in Settings lists the same. The reasons used to be only in the log.
- **Upgrades are tested from 0.25.2 and from the previous release**, for the container image as well as the install
  scripts: each starts the older release on its data, starts this build on the same data, and checks that it runs, its
  database is migrated and nothing was lost.
### Changed
- **The Reliability card's outage line reads "8 outages, longest 3h 00m, fully down 6 min in all"** instead of "down 6 min
  in all, longest 3h 00m", which looked like a contradiction: "longest" includes an outage's partial-loss drops, "fully
  down" only its critical ones. The API fields are unchanged An outage shorter than half a minute says "under 1 min", not "0 min".
- **First run has three clearer screens.** After "Who can open this dashboard?" the first-run dialog now has a second step,
  **Check your network path**: what discovery found, grouped as your home, your provider (collapsed) and beyond, each with
  how sure it is, and three buttons: **Use this path** (applies the draft as found), **Edit…** (opens the path editor with
  it) and **Decide later** (the banner on Path health stays as the reminder). If discovery is still running the step shows
  it running; if it failed the step says so. **Settings** now opens scrolled to Devices and services (the rail, and a link
  to one section, still go where they say). **Add a device** asks the kind of device first: a card per driver with what it
  reads and how well it was tested (the words of docs/devices.md, sent by the server as the driver's `picker` in
  `GET /api/settings/schema`), nothing pre-selected, and **My router isn't listed** explains the generic UPnP and SNMP
  options and links to docs/adding-a-device.md. A new device card nobody has typed into shows no error and is not saved. A
  hop that never answers ping reads **No ping answer** ("doesn't answer ping — normal for some routers, not counted as an
  outage") instead of "Ignores ping" on the dashboard; nothing about how it is counted changed. The screenshots in
  docs/images are retaken from the test server's made-up data.
- **The test, deploy and device-lab scripts clean up their podman images and containers.** Test images record their work
  tree, and the next build removes those of work trees that no longer exist. The builder stages of the multi-stage
  image (in `scripts/deploy.sh`, `test-container.sh`, `test-upgrade.sh`) are tagged per work tree, so a build leaves no
  untagged orphan. The device lab removes its Pengumon image and container (also after a failure) and its old SNMP agent
  tags, and the test containers run at a low CPU weight, so they give way to the live apps. Details in
  [testing.md](docs/testing.md#test-images-and-containers-clean-up-after-themselves).
- **Pengumon refuses to start on a database written by a newer version**, with a message saying so and how to go back
  (install the newer version again, or `pengumon restore` a backup made before the upgrade). It used to log a warning and
  run without your stored settings, which could write to a database it did not understand. `pengumon doctor`, `paths`,
  `version` and `backup` still work on such a database.
- **The per-request web log is off by default.** Pengumon no longer writes a line for every HTTP request it answers
  (the caller's address and the full URL). Errors are logged as before. To get the lines back, set
  `PENGUMON_LOG_LEVELS=uvicorn.access=info` (or Settings > Logging).
- **New-device alerts are offered only where they can work.** They need a router that lists its connected devices (an
  ASUS or OpenWrt router, switched on and with its password). Without one, the Alerts dialog no longer shows the New
  devices block (it did with a router switched off) and Settings no longer shows the two New devices switches; the
  values are kept. The docs now say which drivers support the alerts and what differs between them
  ([clients.md](docs/clients.md#new-devices)). The settings schema gains `feature` per setting.
- **The Local network window's first-start note says how many devices were online.** It now says how many of the
  devices learned without alerts were online and how many were offline ones the router remembered ("60 devices the
  router knew on 23 Nov (36 online, 24 offline that it remembered)"). The router's list includes offline devices, which
  the table hides until Show offline is ticked, so the old "60 devices were already here" read as wrong next to a table
  of 34.
- **One answer when a route needs the password.** A backup, the storage figures and a kept version of the settings or of
  the path now refuse a viewer (someone not signed in, with viewing on) with 401 and the read token with 403, as the
  middleware already did for the backup and the storage. Before, the two kept-version routes answered the read token 401
  and the backup and storage handlers answered everyone 403 when the middleware had not already refused. The dashboard
  is not affected: it hides these controls for a viewer and goes to the sign-in page only on the middleware's 401, which
  carries a `WWW-Authenticate` header; these do not. api.md and security.md say so.
- **A custom theme that lacks a color is no longer refused.** The server filled nothing in: a theme saved without every
  color token was refused, which would have made each new color token in a later version break every custom theme. A
  missing color is now the default theme's of that mode (the saved theme is not rewritten; the log says so once). Built-in
  themes must still give every color. docs/themes.md says so; a frozen custom theme in the tests must keep loading.
- **Fewer disk writes.** Probe results are written every 30 seconds instead of every 10, about 40 % less written on the
  probe path, which matters for a Raspberry Pi's SD card. The router's polls now wait for the same write and go in its
  transaction instead of one transaction for every poll: half the commits (8 to 4 a minute) and 18 % fewer bytes (4.66 to
  3.80 KB/s, counted from the write-ahead log and the pages its checkpoints write) in a ten minute test that polls 14
  targets a second and a router every 10 seconds. A crash or power cut can now lose up to 30 seconds of results and of
  the router's polls; a normal stop or restart loses none, and every read of them writes them first. The backup download
  writes the waiting results first too.
- **The hourly clean-up writes a third less.** It no longer moves the newest pages of the database file into the holes it
  just made: fewer than 5,000 free pages (20 MB) stay in the file, where the next hour's rows reuse them, and the vacuum
  runs only above that (a lowered retention still gives its space back). On a copy of the live database one hour's
  clean-up (62,000 rows) wrote 7.9 MB (5.4 MB of write-ahead log, 2.4 MB when it was checkpointed) and now writes 5.2 MB
  (3.1 + 2.1). The file no longer shrinks and grows by 2 MB every hour.
- **A 30, 90 or 180 day chart, or a 90 day report, no longer makes temporary files.** Each view built a 2.3 to 3.3 MB sort
  file in the data folder (1 MB for the report), because the database's page cache (2 MB) was too small for the grouping.
  SQLite deleted the file again before the system wrote it out, so it never reached the disk, but it cost the writes and the
  memory copies. Every connection now has an 8 MB cache: the same views make no file and take the same time (measured on a
  copy of a live database). The price is up to 8 MB of memory for each connection that has run such a view.
- **The 24-hour latency chart loads faster.** It draws a point every 2 minutes instead of every minute (720 a line, as
  the 7- and 30-day ranges): half the data to send and draw, and about 40 % less time for the request (250 to 155 ms
  measured). The line is a little smoother.
- **The dashboard left open does about a fifth less work.** On a phone-speed CPU (Chromium, 4x slower) the page used 1.21 s of
  script a minute and now uses 0.96 s (a profile of the steady state: 1,304 to 975 ms of script a minute). The
  path health sparklines are redrawn in place instead of rebuilt, and the page no longer copies every target several times
  for each message.
- **The live message is half the size.** The dashboard now asks for `/ws?delta=1&slim=1`: a target's fixed fields (name,
  address, colour, labels) are sent once and again only when one changes, so a message at 14 targets is 3.7 KB instead of
  7.7 KB. Without `slim` the stream is as before ([api.md](docs/api.md)).
- **A busy event loop stalls less.** Building an AI pack stalled the loop 4 to 9 times by 20 to 70 ms; it now stalls it
  1 to 3 times, by at most about 40 ms. Reading a very large client list from the router (2,000 clients) stalled the loop for
  up to 86 ms once a minute; it now takes 17 ms.
- **The container's memory grows ten times slower under load.** The image sets `MALLOC_ARENA_MAX=2` (glibc keeps a memory
  arena per thread and holds on to what a big answer left in it). In a test with three dashboards open and a heavy request
  every 8 seconds the app was at 337 MB after 1 hour 53 minutes and growing 118 MB an hour with the default; with two arenas
  it was at 162 MB and growing 14 MB an hour, using the same CPU. Installs outside the container are unchanged.
- **Long paths keep their round.** A round's probes start 25 ms apart; on a path of more than 20 hops (at a 1 s round)
  the gap now shrinks so the last probe still starts by half the round. A path of more than about 35 hops could not
  finish a 1 s round before, though the path editor allows 64.
- **The container is no longer named `pengumon`** in `compose.release.yaml`: Compose names it from the folder, so it can
  no longer clash with another container of that name. Commands in the guides are now `docker compose logs` and
  `docker compose exec pengumon ...`, run in the folder of `compose.yaml`.
- **The container log has a size limit:** 3 files of 10 MB in both compose files. Docker's default log driver never
  trims it, and with the per-request log turned on the web server writes a line for every request (about 1.4 MB a day
  for each dashboard left open). `docker-compose.yml` takes the driver from `PENGUMON_LOG_DRIVER` (default
  `json-file`); `scripts/deploy.sh` sets it to Podman's own default, so a Podman host keeps logging to journald.
  `compose.release.yaml` names `json-file`, so with Podman it now logs to a file (`docker compose logs` / `podman
  logs` still show it) instead of journald; its comment says how to keep journald.
- **The device list says how each driver was tested.** "Tested by the maintainer" is replaced by real hardware (the
  maintainer's ASUS ZenWiFi XT8 and Xfinity gateway), lab emulation (OpenWrt 24.10.4 image, net-snmp 5.9.4) and best
  effort (anything else), in the README and docs/devices.md.
- **The schema migrations are frozen.** Each one now carries the SQL and helpers it needs (`db/migrations/frozen_*.py`)
  instead of importing the running code's schema, settings store, DOCSIS encoder and incident-evidence writer, so a later
  change to those cannot change what an old migration does. Tests check that a database from the oldest supported
  release upgrades to the same schema as a new one, and that no migration imports live code. No change for users.
- **CI runs the unit tests on Python 3.11 and 3.13 as well** as 3.12.
- **The device lab runs in CI.** Every CI run (each release candidate and each pull request) now runs Pengumon
  against real OpenWrt and net-snmp in containers, so a change that breaks a router driver or the read-only login in
  the docs fails the build. The lab is also faster (about 15 s instead of a minute or more) and no longer fails now
  and then because an OpenWrt container was configured during its first boot. Its SNMP agent no longer crashes and
  dumps core when it stops (a net-snmp bug in the disk module, which the lab leaves out), and every lab container
  runs under a memory cap.
- **The browser tests take about a third less CPU, and never more than 8 cores.** The browsers run with reduced
  motion, so the page's endless animations no longer repaint every frame for the whole run (the steps that test motion
  turn it back on), and the test container has a CPU cap of two cores per worker (`PENGUMON_TEST_CPUS`). They no
  longer fail when a run passes the top of an hour: the test router publishes the next hour of traffic then, as a real
  one does. With a fake clock (`scripts/test-clock.sh --ui`) the browser is no longer preloaded with libfaketime, which
  made it about four times slower and lost page loads at random: Node and the page move `Date` by the same offset
  instead, and the run checks that the page's clock agrees with the app's. The browser steps no longer assume the
  server runs in UTC, that a day has 24 hours, or that the run stays inside one hour, and wait for a card's range control
  instead of racing the app's answer.
- **Internal: the code is laid out more clearly.** Nothing you use changes. A test now holds the layer rules between packages; the privacy rule for client names has one home; the routes share one answer for "not ready"; the new-device alerts have one owner for what is pending; a few modules moved or got clearer names (`incidents/inspector.py`, `time_windows.py`, `system_service.py`). The unused `scripts/diagnostics/pengumon-ws-size.py` is gone.
### Removed
- **Code that only served a downgrade is gone.** A 1.x build refuses a database written by a newer one, so it no longer
  fills in the incident kind on every start, nor reads the old cause code `xfinity_last_mile_coax_drop` as
  `access_line_drop` (schema v8 already renamed the stored incidents). No setting or export is affected.
### Fixed
- **A time span in the incident list never reads "1m 60s" or "1h 60m" any more.** A span such as 119.7 seconds was cut into minutes
  before the seconds were rounded, so it showed "1m 60s". Spans are now rounded once, then cut: "2m 00s". Uptime and the time a device
  has been connected use the same function, so the two can no longer differ.
- **A device whose web server hangs is no longer asked every 10 seconds.** Pengumon's ASUS router stops answering HTTP for
  about 7 minutes a few times a day, and every 10 second poll in that time waited out its timeout. After the second
  timeout or failed connection in a row a device is now polled after 20, 40, 80 and then 120 seconds, and back to its
  interval on the first poll that works; the log and the card still say it is failing and since when. All drivers
  (ASUS, OpenWrt, Xfinity gateway, UPnP, SNMP) follow the rule ([devices.md](docs/devices.md#when-a-device-stops-answering)).
- **Pengumon no longer makes the ASUS router's web server hang.** Since 0.27 the `asuswrt` driver read the router's
  Ethernet ports page (`ajax_ethernet_ports.asp`, for the WAN link speed) with every client list. On an AiMesh router
  that page now and then never answered, and the router's web server then answered nothing for about 7 minutes, one
  to four times a day: every such hang in two weeks of traces began with that page. The page is now read every 15
  minutes (new device option `wan_link_interval_seconds`, at least 300; 0 turns it off), 15 times less often. So a
  change of the WAN link shows on the router card and as an event up to 15 minutes late; the card says when the speed
  was read and marks it *Not current* after an hour. A status page that does not answer in 2 s is not asked for again
  for a day, and that poll asks the router for nothing more
  ([devices.md](docs/devices.md#asuswrt-traffic-uptime-wan-link-and-temperature)).
- **A wrong address in the browser now explains itself.** Opening Pengumon under a name it does not allow (a host name
  that is not an IP address, `localhost`, a single word or `.lan` / `.local`) showed raw JSON. A browser now gets a short
  page that names what you typed and says how to allow it (`PENGUMON_ALLOWED_HOSTS`, with an example); scripts still get
  the JSON, and both still answer 421.
- **The container's port can be changed.** `compose.release.yaml` fixed the port at 8000 and ignored `config.yaml`. It
  now reads `PENGUMON_PORT` from `.env`, and the install guide says how and what the log says when the port is taken.
- **Freed database space is returned in full on Python 3.11** (Debian 12 and Raspberry Pi OS bookworm). After an
  upgrade that dropped tables, or a retention run, 3.11 gave back one page at a time, so the database file stayed large
  and cleaning up took very long; it now returns them all, as 3.12 and later always did.
- **Large temporary files no longer use the container's memory.** SQLite's temporary files (a big sort, VACUUM's copy
  of the database) and `pengumon settings check-import`'s copy of the database went to `/tmp` or `/var/tmp`, which in
  the container are memory counted against its 512 MB limit: with a large database that could end in an
  out-of-memory kill of the app. They now go to `.tmp` in the data volume (the image sets `SQLITE_TMPDIR`), and the
  compose files cap `/tmp` at 64 MB, so a misuse fails as a full disk instead. Update your `compose.yaml` from
  `compose.release.yaml` to get the cap.
- **The incident timeline's labels no longer overlap on a phone.** When the window began shortly before a day or month
  change, the label for that first part ("Sun", "May") was written over the next one ("Mon", "Jun"). It is now left out
  when the lane has no room for it.
- **The Internet use card no longer gets stuck on Last hour.** Choosing Last hour before the router had published that
  hour showed "No traffic has been read yet" and hid the range control, so only a reload brought it back. The range
  control now stays, and you can pick another range.
- **Debug logging no longer writes what Pengumon stores.** With the log level at debug, the database library logged
  every statement with its values (client names, MAC addresses, settings), into the console and Grafana. Its logger
  now stays at warning, and named at debug on purpose it logs the statements with their values hidden.
### Security
- **A stored password or token is only sent where it was entered.** Anyone who may change settings (anyone on your
  network without a password, or a browser left signed in) could get the router's password back by giving the router a
  new address on their own computer, a webhook's header secret by naming it from a webhook of their own, or the ntfy
  token by pointing ntfy at their server. Each stored secret is now tied to its place (in `secrets.json`, `bound`):
  a device's password to its address, kind and certificate check; a header secret to the webhook and address it was
  typed for; the ntfy token to its server. A Save that moves a device removes its saved password (Settings says so
  first, and the device then says **Needs the password again**); a new ntfy server removes the token unless you type it
  again; another webhook, or any new URL for it, needs the header secret typed again. For SNMP the version, security
  level and protocols are part of the place too (SNMPv2c would send the v3 password in clear text). Removing a device or
  a webhook leaves it no place: added back, it needs its secret again. A password, header secret or token from the
  environment or a secret file goes only to the place on record for it: where it was used at the first start of 1.0
  (marked in the settings database, so a lost `secrets.json` is not one), or the last place you typed the same value
  for on the page (Set up, the header's or token's box). Neither a restart nor a new value of the variable moves it; a
  device elsewhere says **Confirm the password**, and Set up shows where the password was last used next to the new
  address, or that it has no record of it (also after the device was removed and added back). A wrong value typed
  there is refused, never saved, and counted (5 within an hour lock that secret's confirmations for an hour, until a
  restart; with a password set, Set up and Settings ask for the current password, which lets the right one through);
  validation never compares a typed secret, from the environment or stored. A header secret or ntfy token typed in
  Settings goes only to the address the page showed: a Save whose webhook or ntfy address changed meanwhile is refused
  (409), and the page shows the new address under Alerts. After a Save the page keeps the addresses that Save left
  (`PUT /api/settings` answers their `tags`), so one changed by someone else right after it is refused too, or shown
  with a note. Viewers and the read token get no address tags and no "last used" address. Only a slow salted
  fingerprint (scrypt) of such a value
  is kept. A header secret typed in a webhook's box goes to that webhook, not to every webhook that names it.
  Upgrading keeps every password: the first start binds them to the settings in force, and the previous release can
  still read `secrets.json`. `GET /api/devices` has new fields, `password_hold` and (for an editor) `place` and
  `password_last_used`; `POST /api/devices/{id}/credentials` now requires `place`, the device's place as the Set up
  dialog showed it, and answers 409 when the device was moved while the dialog was open; `PUT /api/settings` takes `secret_shown` (the address tags the page showed, from the new `tag` of each URL slot in
  `GET /api/settings`) and
  `secret_targets`. Details:
  [security.md](docs/security.md#stored-secrets-go-only-where-they-were-entered).
- **With a password set, a new alert destination needs the current password.** Adding a webhook, giving one a new URL,
  setting a new ntfy address, changing the dashboard link every alert carries (`notifications.public_url`) or the
  header's Grafana links (`display.grafana_url`), moving a device that has a password, adding one back under its id,
  sending a header secret to another webhook, or replacing a stored header secret or ntfy token asks for it (a small bar above Save; `PUT
  /api/settings` answers 403 at `current_password`), as turning on Others may look already did. A browser left signed
  in can no longer plant an alert channel that keeps getting incidents and new-device details after you change the
  password.
- **Webhooks, the ntfy address and service checks refuse link-local addresses** (169.254.x.x, `fe80::`, the cloud
  metadata service), in every numeric spelling the system reads as one (`2852039166`, `0xa9fea9fe`, `169.254.43518`). This computer's loopback stays allowed, for a self-hosted ntfy or Home Assistant and the apps a
  service check watches.
- **The Xfinity gateway's login is never followed to another port** of its host, only to https on the same one.
- **`secrets.json` is written through a temp file of its own.** It had a fixed name (`secrets.json.tmp`), so a link
  planted there got the secrets written into its target; the temp file now has a random name and is never followed.
- **Memory use of the static files is bounded.** `/static/v/...` kept a compressed copy for every spelling of a file's
  path (`x/../`, `//`, `./`), so anyone who could reach the port, with or without a password, could grow Pengumon's
  memory until it was killed. Paths not in their one normal form now answer 404, and the copies are kept per file. The same
  rule closes a side door to the panel templates (`js/../panels/...`), which answered 200.
- **Rate limits count an IPv6 client by its /64.** The limits on the incident dossier, AI pack, traceroute, backup and
  other endpoints counted every IPv6 address separately, so a client could rotate addresses to get past them. IPv4
  clients are still counted per address. (The sign-in limit already did this.)
- **The cable channel history has a size limit.** A request for a long range could return 640,000 rows (20 MB, about 220 MB
  of memory to build) for a 37 channel modem. Without `bucket_seconds` a range longer than 7 days is cut to its newest 7
  days; with it, the buckets are widened to at most 1,000. The page asks for about 720, so it is not affected. The route
  is also limited to 60 requests a minute.
- **A viewer no longer sees why a device could not be started.** Settings sent everyone the device errors, and the one
  for a bad CA file names its path on the host, which a viewer's lists hide elsewhere. Only someone who may edit gets
  them now.
- **The compose files set `no-new-privileges`.** The container already ran as an unprivileged user with every
  capability dropped but `NET_RAW`; it now also cannot gain more. Probes and traceroute were checked with it on Podman.
  If your runtime refuses to start the container, remove the `security_opt` lines and tell us.
### Documentation
- The install guide has a plain `pip install pengumon` route (in a virtual environment) and says where the data lives
  when Pengumon starts without a config. It also says that on Windows Pengumon runs only while you are signed in, and
  describes the first-run question and when a password is the better answer.
- New pages and sections: a FAQ (docs/faq.md), System requirements in the install guide (measured memory, processor,
  disk and disk writes), a threat model in docs/security.md, a settings reference generated from the program
  (docs/settings-reference.md, kept in step by a test and `scripts/settings-reference.py --check`), and one table of every
  `PENGUMON_*` environment variable in docs/configuration.md (also checked by a test).
- docs/webhooks.md lists the ntfy request: its headers, and the priority and tag of every event.
- Corrected: the probe interval in `config.yaml` is imported once, like the other settings (the example file, both compose
  files and the README said it was read at every start); incidents are kept 180 days by default, not forever; the
  retention settings are under Settings > Retention; the channel history is clipped to the 180-day line retention; the
  host app status before the first answer is `unknown`; the schema version and anchor in storage.md; the list of drivers
  in the adding-a-device sample; CLI commands, `service status` exit code 3 and the webhook `id` and `timeout_seconds`
  range; and what CI runs on which system. A backup made with `pengumon backup` while Pengumon runs can miss the last
  30 seconds of probe results; the download button includes them.
- The agent build brief for the new-device alerts is no longer in docs/.

## [0.30.0] - 2026-11-18
### Added
- **Preview the dashboard without a device** (Settings > Display, "Preview without a device"): this browser shows the
  dashboard as a household without your router or modem would see it, or with the router as a basic UPnP one (internet
  byte counts only). The cards and parts of cards that need the device go, and so does what the server writes from it
  (the incident inspector, the ISP report, the AI pack, router-measured speed tests). A bar across the top says a
  preview is on, with Change and End preview. Pengumon keeps reading every device and keeping its history, other
  browsers see everything, and Settings and the path editor keep working on the configuration as it is. The choice is
  the cookie `pengumon_preview`; `GET /api/devices?configured=1` lists the devices as configured.
- **Each card says which device capabilities its parts use** (`uses` in its `panel.json`): docs/dashboard.md's table
  "Without a router or a modem" is made from those declarations, and a test fails when a card uses a capability it does
  not declare. The settings schema's drivers say what they offer.
- **Pick an hour on the Internet use chart**: a strip under the chart shows that hour's download, upload and average
  speed, with ‹ › to step, and the device list below becomes that hour's (`GET /api/devices/{id}/traffic/span`, new: an
  hour or a day with its top devices). ✕ Whole range, or the same point again, goes back. Past 90 days a point is a day.
- **Last hour** is a range of the Internet use card: the newest hour's figures and devices, with a sentence on why
  there are no apps (the router counts them per 24 hours).
- **The device lab** (`scripts/device-lab.sh`, docs/testing.md): OpenWrt 24.10 and net-snmp in containers, and the
  LAN's router over UPnP, read by Pengumon and checked device by device. The OpenWrt read-only login of docs/devices.md
  is checked as the docs give it.
- **CI tests a real upgrade**: on Linux, macOS and Windows the install job first installs the previous release with its
  own install script, then upgrades it, and checks the backup, the database migrated to the new schema and the old
  release's settings history kept.

### Changed
- **The Internet use chart is a line**, drawn as the Speed card's history: a point per hour up to 90 days, a point per
  day past that (it was bars, per day past 7 days and per week past 90). Its big figures are always the range you chose,
  with their average speed; when the next hour comes is in the footer. A device's dialog draws its traffic the same
  way. `GET /api/devices/{id}/traffic` gives the hours up to 90 days with `hourly=true`.
- **A router that only counts its internet traffic (UPnP) gets a narrow card** whose last-hour chart fills it; it was a
  wide card, mostly empty, with a small chart in its middle. The full router card's hour chart now spans its block.
- **A gateway that stops answering its probes while the internet answers is no outage.** Pengumon raised a critical
  "… Not Answering" incident (and "Packet Loss" warnings) for a gateway hop whose pings were lost even though the
  provider's hops and the public servers behind it answered normally: a modem's management address, a box in bridge
  mode, a gateway off the traced path. Now that is no fault (Path health already shows the hop as "Ignores ping");
  when the internet fails too, it is still the gateway's outage.
- **The Latency chart no longer names its lines at their right end.** The names moved with every reading, were hard to
  tie to a line, and took 70 px of the chart; the legend above names every line.
- **The Internet use card is faster**: the server works out the apps of the devices it shows only, and adds up a long
  range's days in one pass (on a real household's data: 30 days 57 → 19 ms, 180 days 145 → 12 ms).
- Docs: how an upgrade changes the database (by itself, on the first start), **going back to an older version** step by
  step, and upgrading the container in the README.

### Fixed
- **Discovery no longer adds a "Cable modem" that may not be one.** A box answering at a common gateway address off the
  traced path (192.168.100.1 is a cable modem's, but also a satellite dish's or a fiber box's) is proposed paused, named
  Gateway, and, when it served its web page but gave no echo reply, probed by a TCP connection to port 80 instead of a
  ping it never answers. A background route check does not report such a hop as a route change.
- **OpenWrt: a router whose root has no password is read.** A fresh OpenWrt's root has no password, which the router
  accepts; Pengumon said "no password" and never tried. If the router has one after all, the card says so. The user-name
  field says the account is root even where the router's login page asks only for a password.
- **A device of the Internet use card opens after a restart.** It said "The router has no traffic stored for this
  device": the devices' keys changed at every start. They now stay the same across restarts (still opaque).

## [0.29.0] - 2026-11-15
### Changed
- **Brief latency spikes are counted, not recorded as incidents.** Latency or jitter with no packet loss that ends within
  2 minutes is stored as a latency spike, counted per day and by part of the path, and never alerted; one that lasts
  longer becomes an incident from its start, and any loss during it makes it an incident at once. Outages and partial
  loss are incidents as before. The wait is a setting ("Latency becomes an incident after", Settings > Outage rules;
  0 = an incident at once, as before). The ISP dossier, the AI pack and the MCP `incidents` tool give the counts per day
  and by stage, and the rules preview counts spikes.
- **The Incidents card counts latency spikes** in a block under the timeline: the count for the card's range, today's
  count, where on the path most were, and a bar per day. The reliability report has a "Latency spikes per day" row (per
  week past 31 days) with the daily average. Every theme shows both.
- Settings > Probing's estimate says a latency incident opens after the larger of the start rule and the wait above
  ("latency incidents after about 2 min"), and "Latency incident starts after" says so too. The AI pack says probes go
  out each probe round (once a second by default).
- **The Incidents card loads its range in one request**, plus one for the outages (it used 7 + 7, one after another),
  and the timeline at 90 d and All shows every incident of the range: the most the list holds goes from 500 to 5000.
- **Charts at All ask their history once**, starting at the oldest stored data (latency, target history, channel
  history, router history, client counts, Internet use), instead of asking twice when the data is younger than the
  retention.
- **Raw probe rows are smaller**: latency and jitter are stored as whole hundredths of a millisecond instead of 8-byte
  numbers. On a week of a 14-target path that is 214 MB instead of 336 MB (the file shrinks by about a quarter). Every
  chart, report and incident view gives the same numbers. Settings > Probing's storage estimate uses the new size
  (about 26 bytes a probe).
- The limit on hops probed by TCP or HTTP, the add-target, trace and path-editor dialogs, the matrix help and the MCP
  instructions no longer say probes go out "every second" (the interval is a setting since 0.28).
### Added
- **MCP: "Answers use real names and addresses"** (Settings > AI assistants (MCP), on by default). On, the AI assistant
  sees hops and devices by the names, host names and home addresses the dashboard shows; connected clients' names follow
  "Show connected clients' names and addresses" for that caller. Off, role words and hidden home addresses, as before.
  Passwords and secrets in URLs are never shown.
- `GET /api/latency-spikes`; `/api/report` gains `latency_spikes` and `availability.latency_spikes`.
- `GET /api/incidents` answers a range in one request (`since`, `until`, up to 5000, then `offset`) and has a lighter
  field set (`fields=list`, no path trace); `GET /api/outages` allows `limit` up to 5000 and `hours` up to 90000.
- `GET /api/oldest`: the oldest stored time of each kind of data.
- docker-compose.yml and compose.release.yaml pass PENGUMON_TRUSTED_PROXIES, PENGUMON_ALLOWED_ORIGINS,
  PENGUMON_COOKIE_SECURE and PENGUMON_MAX_BODY_BYTES (empty means unset).
- Tests at chosen clock times: `scripts/test-clock.sh` runs the unit suite at 12 instants (a quarter hour, midnights in
  UTC and New York, month and year end, US and EU daylight-saving days) with libfaketime in the test image only, and
  `--ui` runs three browser variants at chosen instants (docs/testing.md, "Tests at other clock times").
### Fixed
- `scripts/deploy.sh` never removed old database backups (its `find -regex` used `{n}` counts that GNU find's default
  regular expressions do not know, and said nothing): it now keeps the newest three (`PENGUMON_KEEP_BACKUPS`).
- `scripts/deploy.sh` gives the container docker-compose.yml's process limit (podman-compose 1.0.6 left podman's 2048).
- Settings > Retention on a SQLite without `dbstat` (an estimate) counted each stored integer by its digits and left
  out the indexes: with 0.29's integer probe rows it showed the probe history about half again too large. Each value
  now counts at its stored size, indexes included (on a live database: within 1% in all). The per-minute history
  setting gives its cost per probed hop (about 0.1 MB a day) instead of "about 1 MB a day".
- Tests no longer assume the server's time zone is UTC (traffic days, the time zone default, the browser seed's night
  event) or that they run after the first hour of the UTC day.
### Upgrade notes
- Schema v24 turns the stored latency-only incidents under 2 minutes with no lost probe into latency spikes (removed
  from the incident list with their evidence); on a reference database 108 of 476 incidents, in 0.2 s. Spikes are kept as
  long as incidents.
- Schema v25 converts the stored probes once: about 10-15 s for a week of probes, during which the API does not answer,
  with temporary disk room of about twice the probe table. An interrupted start converts again on the next one.

## [0.28.0] - 2026-11-15
### Changed
- **Every range is a window that ends now.** "24 h", "7 d" and "30 d" mean the last 24 hours, 7 × 24 hours and
  30 × 24 hours, on every card, in the API and in the MCP tools: never "since a midnight" or "whole days". A longer range
  always holds the shorter one, so its figures are never smaller (0.27's Internet use could show less over 30 days than
  over 7). Day cells that the window cuts at either end (uptime strips, "When it breaks", Internet use's 30-day bars,
  the report's days) are drawn narrower in proportion to their hours, and their tooltip says which hours they hold.
- **Internet use: the apps add up to the total.** The router counts apps only per 24 hours; the apps of a range are
  the router's 24-hour counts that lie inside it, and what they do not cover is shown as **Not broken down by app**, so
  a device's or the network's apps always add up to its total. Pengumon now keeps the router's app list of every hour
  (31 days), so over any range the counts cover it fully once a month of lists is stored.
- **The same ranges on every chart, in one drop-down: 1 h, 24 h, 7 d, 30 d, 90 d and All** (latency also Live and
  15 m), leaving out a range finer than the data (the cable line is read every 30 minutes, Internet use per hour) and
  90 d where that kind of data is kept for less. **All** is everything that kind of data keeps, labelled with its
  retention ("All · 180 d"), from the oldest stored data on. The control is a native drop-down ("Last 7 days"), the
  same on every card, by keyboard, on phones and with screen readers. Router history drops 6 h; the speed card gains
  24 h; the Ask AI pack keeps 1 h to 30 d. The MCP tools' `period` adds `1h`, `90d` and `all`.
- **Long ranges have views of their own.** Every chart draws about 400-800 points a line at any range, its axis in clock
  times, dates or (past 90 days) months, and its tooltips name the bucket ("Nov 3, 12:00 · 6 h average"). Past 90
  days the uptime strips are drawn in weeks starting Monday ("week of Nov 3"); past 31 days "When it breaks" folds into
  one row per weekday, the hour-of-day pattern over the range; past 30 days the incidents timeline marks weeks and
  labels months; past 31 days the report's bars, and past 90 days Internet use's, are weeks. The API's
  `/api/uptime` takes `window=90d|all` (with `cell`: `15m`, `day` or `week`) and `/api/report/loss-grid` takes
  `days` up to the retention (`fold: "weekday"` past 31).
- **The probe interval is a setting:** Settings > Probing > Probe every: 1, 2, 5, 10, 30 or 60 seconds, applied without
  a restart (it was `prober.interval_seconds` in config.yaml, read at start; a value there is imported once, snapped to
  the nearest choice, then ignored). DNS lookups can run less often than the path's pings (a whole multiple of the
  interval; a lookup not due in a round is not probed, never lost). Every hop of the path, whatever its probe method,
  stays in the same round, so a fault is still placed by comparing hops probed together. Settings shows what the
  interval costs (internet traffic a month, storage a day), how much later the rules act, and that drops shorter than
  about the interval may go unseen. The outage and hop rules are counted in probes, as before, and now say so, with
  the time they mean at the current interval.
- **Retention by kind of data, with its disk cost.** Settings > Retention has one "keep for" number per kind: latency,
  router, mesh, cable line, Internet use, speed tests and router events, and incidents ("Delete incidents older
  than"). Each is at least 30 days, **180 days by default**; incidents can still be kept forever (0). A table under them
  shows each kind's size now, when full at the chosen number and the change, and the disk's free space, from the
  database itself (`GET /api/storage`); Save asks first when a lower number would delete data. Full detail is the same
  for every kind (every second and 10 seconds for 7 days, every minute for 30), so every range up to 30 days keeps its
  detail; those three are under Settings > Advanced. A value you set before is kept; `long_rollup_retention_days` is
  now `latency_retention_days`.
### Added
- **Router and mesh history past 7 days.** Their readings are rolled up into minutes and quarter hours, as the probes
  are (schema v21), so their charts reach 30 days and their history is kept by the retention above.
- **Each incident keeps its own evidence.** When an incident has closed, the probes, router readings and modem readings
  its details show are copied with it (schema v22), so an incident months old opens with the same per-second charts,
  hop table and line readings as yesterday's, and they go only when the incident does.
- **An open tab offers to reload after an upgrade:** "Pengumon was updated to 0.28.0. Reload to use it." A tab
  opened before an upgrade went on running the old page.
### Fixed
- The live latency chart could miss a round where the stored history it opens with meets the live feed.
- A chart whose range could not be loaded (the latency and client count charts) went on drawing the previous range
  under the new range's name; it is now emptied and says why.
- Latency chart on a phone in the Amber CRT and Digital Rain themes: the time labels ran into each other (their
  monospaced labels are wider); as many labels are drawn as fit.
- Internet use: 30 days could show less than 7 days, and a device's apps over 7 days could be smaller than over 24
  hours (the ranges and the app counts covered different days).
- A minute in which every probe was lost counted as down only with at least 10 probes, so above a 6-second interval no
  outage reached the uptime strips; the rule now follows the interval (unchanged at 1 and 2 seconds).
- Uptime strips at phone width: a long target name ran over its strip; and beside the names a strip was about 150 px
  wide, so 90 days or 96 quarter hours were under 2 px a block, too thin to tell apart or tap. On a phone each name and
  its availability now sit over the strip, a block is at least 7 px, and when the blocks don't fit the strips scroll
  sideways together with their dates, opening at now, the names staying in view.
### Security
- dnspython 2.9.2 (CVE-2026-128089, high) and opentelemetry-api 1.45.2 (CVE-2026-126360, moderate), with the
  OpenTelemetry packages that move with it and patch releases of anyio, click, fastapi, pydantic, pydantic-settings,
  tzdata and websockets (each out at least 7 days).
### Upgrade notes
- Schema v21 (router and mesh tiers, hourly app lists), v22 (incident evidence) and v23 (the renamed retention setting)
  run at the first start; on a database of about 450 MB they took about 2 seconds together.
- The new 180-day defaults apply only where no value was set. No install holds data older than that yet.
- Incidents older than 180 days are deleted unless "Delete incidents older than" is set (0 keeps them forever).

## [0.27.0] - 2026-11-11
### Added
- **Device names in Pengumon.** A device whose router name is unhelpful (a game console the router calls "EXAMPLE
  NETWORK TECHNOLOGY CO") can be given a name with the pencil in its traffic dialog. It is shown instead of the
  router's name on the Internet use card, in the dialog, in Local network and in the incident inspector, wherever names
  are shown (never when Settings > Privacy hides them, and never in the ISP dossier, the Ask AI pack or MCP). Schema v20
  (`client_names`); `PUT /api/devices/{id}/clients/{key}/name`.
- **Internet use: which devices used the internet, and for what.** On an ASUS router with its Traffic Analyzer on,
  Pengumon reads the router's own counts of download and upload per device and hour, and per app over 24-hour windows
  (the router keeps app figures no finer). A new **Internet use** card shows the last 24 hours or 7 days per hour, or
  the last 30 whole days per day, the top devices with their main app ("mostly Sony PlayStation") and the top apps of
  the same range (over 7 and 30 days, the sum of the router's count for each whole day, midnight to midnight, that
  Pengumon read); a device opens to its own traffic over the same 24 hours, 7 days or 30 days (buttons for the others),
  with its apps over that range and its apps day by day. Hours the router has not published yet (it publishes each hour shortly after it ends) are
  marked as such, not drawn as zero. An incident's details say which devices were using the internet in its hours, so a
  slow evening caused by a game download is told from a provider problem. The router is asked once an hour by default
  (device option `traffic_interval_seconds`, from 60 s; a read that finds nothing new costs one request); Settings >
  Retention > Keep router traffic for (400 days). `GET /api/devices/{id}/traffic`, `.../traffic/clients/{key}`, and an
  MCP `traffic` tool. The ISP dossier, the Ask AI pack and MCP describe a device by its kind and maker only.
- **Router uptime, CPU temperature and WAN link speed** on the router card and in its history (ASUS), with **router
  events**: a restart (from the uptime) and a WAN link that changed speed or went down. Events are listed on the router
  card and in the details of incidents around them (`GET /api/devices/{id}/events`). The client list says which app a
  device mostly uses.
- **SNMPv3** for the `snmp` driver, beside SNMPv2c: noAuthNoPriv, authNoPriv and authPriv with HMAC-SHA-1 or SHA-224 to
  SHA-512 and AES-128 (no MD5 or DES). The privacy password is a new device secret (dashboard, environment or secret
  file), never shown again. Tested against net-snmp 5.9. Adds the `cryptography` package, pinned to an exact version.
- **Probe a hop by TCP or HTTP(S), not only ping.** For a server or router that drops ping, a hop's **Probe by** in the
  path editor can be **TCP connect** (a handshake to a port, no data sent; judged like a ping hop) or an **HTTP(S)
  request** (one `HEAD` or `GET`, only the status line is read; the hop is always **Other**, charted and never blamed
  for an outage). Test and Preview use the hop's own method, Path health and Hop details say how each hop is probed,
  changing a method is kept as an event on the hop's history, and the reports, the Ask AI pack, MCP and the metrics
  (a new `probe` label) name the method. Limits: at most 8 such hops; no loopback, link-local or other special
  destinations (checked again at every probe, so a name pointed at this computer is refused); ports on the browsers'
  bad-port list are refused; TLS is always verified; no redirect is followed. docs/probing.md,
  docs/security.md.
- **Download a backup of the database** (Settings > About this install, `GET /api/backup`): a consistent copy of the
  history and settings, without any password, token or webhook address. Only for someone who may change settings; two
  in 10 minutes, one at a time.
- **A read token for AI assistants and scripts** (Settings > Sign-in > Read token). It reads what a viewer may read
  and may call the read-only MCP endpoint, and can change nothing. Make, replace and remove it with the current
  password; it is shown once. Use it instead of the password in an assistant's configuration
  (docs/mcp.md).
- `database.incident_retention_days` (Settings > Retention > Keep resolved incidents for): resolved incidents can be
  deleted after that many days; 0, the default, keeps them forever, and an open incident is never deleted.
- `database.slot_retention_days` (Keep 10-second history for): the latency chart's 10-second history now has its own
  setting, 7 days by default, instead of following the raw samples.
- Every list in Settings has a longest length (50 devices, 100 host app checks, 20 webhooks, 50 DNS lookups, 30 custom
  themes); more is refused with "too many".
- `PENGUMON_TRUSTED_PROXIES` for a reverse proxy whose `X-Forwarded-For` should be believed (see Upgrade notes).
### Changed
- **Faster dashboard.** Opening the page fired a dozen reads that waited for each other on one database connection
  (300-500 ms each behind the slowest); reads now run on up to three connections. Long ranges are read from new
  10-second and quarter-hour summaries instead of minutes or raw samples: a 6-hour latency history answers in about a
  fifth of the time, the 30-day report and loss grid in about a twentieth, and a year-long report stays fast as history
  grows. The report, loss grid and uptime strips are also kept for the rest of the minute.
- **The live stream sends only what changed**: each second's message to the dashboard carries the new probes, not the
  last 60 of every target, so each message is much smaller, and the latency chart redraws less.
- **History is kept at two levels**: per-minute history for 90 days by default (was 400) and quarter-hour history for
  400 days (Settings > Retention > Keep quarter-hour history for); charts and reports older than the per-minute history
  use 15-minute detail. A per-minute setting stored at the old default of 400 days goes to 90 at the upgrade (any other
  stored value stays); nothing is deleted then. Speed tests follow the quarter-hour setting. A database ends up much smaller than it
  would have after a year at the old default.
- The upgrade builds the new summaries from what is stored, once: about half a minute for a week of samples, during
  which the dashboard does not answer.
- **Sign-in is stricter.** The password is stored as a scrypt hash, never as text, and the sign-in cookies are signed
  with a random server secret. Changing or removing the password, making, replacing or removing the read token, and
  turning on "Others may look, but not change anything" now ask for the current password (also when the password comes
  from `PENGUMON_ACCESS_TOKEN`), so a browser left signed in cannot leave access behind. A new password or removing it
  removes the read token. Failed sign-ins are counted per address (an IPv6 address by its /64) and for all addresses
  together: 5 a minute from one address, 20 a minute from all, and an address that has signed in recently is exempt from
  the 20 (docs/security.md). With HTTPS, every answer carries `Strict-Transport-Security`.
- **Viewers and the read token see less.** The settings a viewer opens come without a device's user name and options, a
  check's path and query, a webhook's headers and secret hosts; kept versions of the settings and of the path, and the
  backup, need the password; alert channels come without their hosts, a device's address without its path, and a failed
  device poll in fixed words instead of the device's own message.
- **MCP tools show less.** Hops are named by role, not by name or address, and every text in a tool's answer is scanned
  for home addresses, MAC addresses, home host names and passwords in addresses. The Ask AI pack's final scan finds a
  MAC address in every written form, any host name at Anonymized, and secrets in address queries.
- The incident dossier is limited to 20 a minute and one at a time, the incident inspector to 60 a minute, and the
  backup to 2 in 10 minutes. The live connection takes at most 64 dashboards, and a page can send at most 4096 bytes on it.
- The compose files drop every capability but `NET_RAW` and limit memory (512 MB) and processes (256). The image no
  longer contains `libcap2-bin` (the tool that sets the raw-socket capability is installed and removed again in the build).
- Everything a device, a discovery target, a host app check, ntfy, a webhook or a speed test server answers is read
  with a size limit and a total time limit, with no compression asked for; a webhook redirected from `https` to `http`
  is refused, and the cable modem driver follows redirects only on its own host.
- A device's address and login name no longer appear in logs and traces that are exported (OpenTelemetry); the page
  and the API still show the full error text.
- **Faster dashboard start.** The page lists its start's modules for the browser to fetch together, the panels' and
  dialogs' stylesheets come as one file, and text files are compressed once and kept: a cold load on localhost made 117
  requests instead of 146. A large history answer is shaped off the main loop, a history read writes the sample buffer
  only when its window reaches it, the retention cleanup and the deletion of a removed hop's history run in bounded
  batches so the probes' writes get in between, and the DNS probe no longer reads the resolver configuration every time.
- Dialogs, the Back button and Settings: every dialog (Settings and the path editor too) pushes one history entry that
  is marked spent when the dialog closes, so Back never lands on a dead entry and a close followed by a reload or a
  link is not undone.
- Several built-in themes have more readable text; a custom theme with unreadable colors gets a warning in Settings
  (never a refusal), and two custom themes cannot share an id.
- A probe round in Settings must be above 0 and at most 60 seconds; Infinity and NaN are refused in settings, the
  line capacity and the history time parameters; a URL with a port that is not a port is refused.
- The install scripts keep the working program aside (as `venv.old`) while the new one is installed and put it back if
  anything fails or you interrupt them; on Linux and macOS they refuse a data folder inside the program folder and, for a
  system install, a program folder that is not owned by root or can be written by others. `scripts/deploy.sh`
  names its rollback point to the second and refuses to reuse one. The release workflow puts the version and `latest`
  tags on the image only after its provenance attestation exists.
### Fixed
- The latency chart no longer shows short gaps in the Router and Gateway lines after the page loads. The stored probes
  it starts from were grouped by whole second, and a probe round (its probes 25 ms apart, drifting slowly against the
  clock) put a target in the next second whenever its place crossed a half second; they are now grouped by probe
  round, and a round only partly stored at either end of the window is left out.
- Upstream and downstream DOCSIS channels with the same number no longer share an error baseline, which counted
  the whole error history of a downstream channel as new errors.
- ntfy alerts with a title that is not plain ASCII are delivered.
- The uptime strips count a drop that began before the window and reaches into it.
- An incident is stored before it is active, so a busy database no longer leaves an incident that was never recorded;
  it starts at its first faulty round and never ends before it started.
- A dashboard whose live connection died silently now notices and reconnects; a sign-in change no longer leaves a page
  stuck after the server closes its connection.
- Settings: a setting that applies live is no longer shown as failed; a failed save puts back the secrets it replaced;
  the secrets of removed items are deleted only after the save succeeded; a value is stored as it is read, not as it was
  sent; a list item of the wrong shape is refused with a message instead of an error; the focused field survives the
  redraw after a sign-in change; and many smaller dialog problems (the generated password and typed passwords no longer
  stay in a closed dialog, Escape clears the Add target form, an older, slower answer no longer replaces the dossier
  window you picked, and others).
- The MCP report's worst hours of the day were shown as 1970 dates; the incident inspector looked at only the first 10
  seconds of an incident that was still open; the Ask AI pack and the MCP incident tool leave out a reverse host name
  that is not shaped like a host name.
- Discovery: an address that answers at two hop counts is one hop; a hop probed by TCP or HTTP is never reported as gone;
  a route-change notice can be dismissed during a check; a clock set back no longer runs the daily check early.
- A raw ICMP socket that keeps failing to read pauses its reader instead of spinning the event loop.
- Speed test: a direction cut off at its time limit counts what it moved.
- The ASUS driver keeps at most 2048 clients and 32 mesh nodes from one answer; the SNMPv2c driver drops a datagram that
  does not decode instead of failing the request; UPnP control addresses longer than 100 characters are read whole.
### Security
- An SNMPv3 device whose settings were being changed could, for one poll, fall back to SNMPv2c and send its password in
  clear text; a v3 device now never speaks v2c, and settings an agent would refuse (a password under 8 characters, a user
  name over 32 bytes) are refused when saved.
- A dashboard connection could make the server resend the full state to every open dashboard as fast as it asked; a
  resync now goes to that connection only, at most once every 2 s.
- Malformed datagrams from someone spoofing an SNMPv3 agent no longer fail a request; the report routes build at most
  two answers at a time and are rate limited, so they cannot hold every database connection.
- A broken or hostile router (or something answering in its place) could freeze Pengumon for seconds to minutes per
  poll with a large, malformed answer: some of the ASUS driver's text patterns took time that grew with the square of
  the answer's size. The router's answers are now read up to a size limit (4 MiB for the status
  answer, 1 MiB for the other pages) and parsed in linear time; absurdly long numbers, deep nesting and impossible
  uptimes are treated as no value instead of failing the poll or the event list.
- Names a device reports can no longer put fake time markers into the Ask AI pack (braces in names become
  parentheses).
- Failed sign-ins are throttled, the password is stored only as a hash, cookies are signed with a server secret, a page
  on another site can no longer submit sign-in guesses from your browser (`Origin` is checked on `POST /login`), and
  `X-Forwarded-For` is ignored unless `PENGUMON_TRUSTED_PROXIES` names the proxy.
- A device or other server that answered with a huge or endlessly slow reply, or a compressed answer that expands
  enormously, could hold or exhaust Pengumon; every such answer is now bounded in size and in total time, and the parsers of the
  Xfinity status page, the page titles discovery reads and the redaction rules take time in proportion to the text.
- Path probes cannot be aimed at this computer's loopback or link-local addresses (a cloud metadata service, for
  example), also through a name that resolves there, nor at NAT64 and IPv4-compatible forms of them.
- The backup's temporary folder is opened without following a link, refused unless it is ours, and set to mode 0700.
- Theme files: ASCII digits only in value patterns, a stricter lint with its limits stated.
### Upgrade notes
Everyone signs in once more after the upgrade (the cookies have a new format). At the first start the stored password
is converted to a hash in `secrets.json`; to roll back to an earlier version afterwards, restore `secrets.json` from the
backup taken before the upgrade, along with the database (the converted file holds a placeholder an older version
cannot use, so it would keep the dashboard locked). Hops saved from now on carry the new probe keys (`probe`, `port`
and, for HTTP, `http_scheme`, `http_path`, `http_verb`); an older version ignores them and probes the hop by ping.
`X-Forwarded-For` is no longer trusted by default: behind a reverse proxy, set `PENGUMON_TRUSTED_PROXIES` to the
proxy's address (in the compose files, in the `environment:` list of an override file) or every client counts as the
proxy.

## [0.26.0] - 2026-11-08
### Added
- **Outages: drops that belong together are one event.** A line that drops, comes back for a few minutes and drops again
  used to make one incident per drop (one 25-minute night at the provider made 7). Drops at the same or neighboring
  places of the path that start within 10 minutes of the last one ending are now one **outage**: the Incidents card shows one row ("7 drops ·
  down 14 min") that opens to the drops, and the report card, the ISP dossier, the Ask AI pack and the MCP `incidents`
  tool count outages and their total down time. Incidents stay the record underneath, unchanged; the recovery rule is
  not changed. Settings > Outage rules > Outages sets the gap (0 turns grouping off); a change regroups the history.
- **"Likely maintenance"**: an outage at the line or the provider's hops (nothing else) that starts from 00:00 up to
  06:00 (a setting) is labeled as likely planned work. Only a label: the downtime counts in full.
- `GET /api/outages`; `outage_id` on every incident in `GET /api/incidents`; `outage_id` and `drops` in webhook payloads.
- **Back closes a dialog.** With a dialog open on the dashboard (Dossier, an incident's details, Ask AI, Layout, ...),
  the browser's or phone's Back closes it and stays on the page, instead of leaving Pengumon.
- **Process telemetry on macOS and Windows**: Pengumon's own memory, threads and open handles are exported there too
  (they were Linux only).
- A standing line says when the last background route check failed, why, and from when the path shown is.
### Changed
- **Alerts per outage**: a flapping line sends one alert when the outage starts and one "resolved" when it is over (the
  gap after the last drop, so a few minutes later than before), not one pair per drop. The Alerts preview counts the
  same way. With grouping off, alerts are as before.
- The container is built on Python 3.12.16 (python:3.12-slim of 2026-11-05). `scripts/deploy.sh` and the test scripts
  now refresh the image's Debian security updates at least once a day; before, a local build could reuse an old cached
  upgrade and miss fixes (the published images were not affected).
- No speed test provider uses a proxy now (M-Lab used the environment's proxy settings).
- Amber CRT draws the speed history as lines, not steps (a chart can keep its own curve under a theme's chart style:
  `ownCurve`, docs/themes.md).
- Settings > Alerts > Send alerts for: "Outages only" is now called "Critical incidents only" (same setting, same
  behavior; "outage" now means a group of drops).
- With more than 500 incidents, the Incidents card says that it lists the newest 500 and where the older ones are.
- Settings: the "changed elsewhere" note names each setting in full; a problem inside a collapsed list card is shown in
  words, and a line above the buttons says why Save is off, with a link to the first problem; the Preview says only
  what differs for an outage still going on.
- The IPv6 internet line in the latency chart is dashed, so it is not told from the IPv4 one by color alone, and "Not
  probed" fits on one line in a long path.
- The install scripts say why a backup before an upgrade failed (the exit status when the backup printed nothing).
### Fixed
- A long run of "line busy" skips no longer moves the speed test schedule.
- Opening the Speed card no longer writes to the database.
### Security
- A speed test server could freeze Pengumon (probes and dashboard included) for seconds to minutes by sending its answer
  in tiny chunks; the client's parser is now linear and stricter.
- With a wrong router password, a speed test retried the router login about once a second, which can trigger the
  router's lockout; a refused login now stops those reads until a poll works.
- With the log level at debug, the dashboard's sign-in cookie or bearer token could appear in the console log (the
  handshake lines of `websockets`; the OpenTelemetry export takes only uvicorn's warnings, so it did not carry them); the value of a `Cookie`, `Set-Cookie`, `Authorization` or `Proxy-Authorization` header is now
  replaced by `[redacted]` at any level. An M-Lab test's access token is in the URL of its connection, which the
  `websockets.client` logger repeats at debug: that logger now stays at `info` unless `PENGUMON_LOG_LEVELS` names it.
- The speed test's HTTP client refuses line breaks in request headers and a malformed status code; a LibreSpeed
  server's address is left out of what AI assistants see whatever its case.

## [0.25.2] - 2026-11-07
### Changed
- **The speed test runs as often as you like**: Settings > Speed test > Run every takes any whole number of hours, days
  or weeks, from 1 hour to 365 days (a week for weekly, 30 days for about monthly), instead of 1, 3, 6, 12 or 24 hours.
  Installs that test every few days or weeks spread over the days. `speedtest.interval_hours` stays the key (1 to 8760).

## [0.25.1] - 2026-11-07
### Changed
- **The speed test measures the line.** While a direction runs, Pengumon reads the router's WAN counters about once a
  second (through the same session its polls use) and records the line's best 3-second rate: the test and the
  household's traffic, what the line carried while it was full. That is the headline speed when the router gives one
  ("measured by your router"), else the test's own ("test only"); the card, reports, MCP, AI pack and slow-line alert
  judge the headline, and say when the test itself got far less because of other traffic on the network.
  `measured_by` in `GET /api/speedtests` and the `speed_tests` tool.
- Each direction runs for about 8 seconds of data or its data limit, whichever comes first, on 8 streams, through a
  leaner HTTP client (about half the CPU per MB: one core no longer caps the test near 800 Mbps). Data per test (down)
  gains 500 MB and 1000 MB.
### Fixed
- A speed test that cannot connect while a proxy is set for Pengumon says that the test connects directly (a test
  through a proxy would measure the proxy, not the line).

## [0.25.0] - 2026-11-07
### Added
- **Scheduled speed test** (off by default; Settings > Speed test). Measures download and upload on a schedule (every 1
  to 24 hours, at a random minute of your own, optionally only inside a time window) and the delay a full line adds
  (bufferbloat grade A+ to F, from the probes' latency before and during the test). Three providers: Cloudflare (the
  default), M-Lab NDT7 (publishes your IP address with each result, as M-Lab does for every test) and your own LibreSpeed
  server. Light on metered lines: hard limits on the data per test (10 to 250 MB down, 5 to 50 MB up), an optional monthly
  limit, a live estimate of the data a month in Settings, and a test waits while the line is busy. A test too short to
  measure a fast line says so and how much data would do, and is left out of the reports' figures. A **Speed** card
  (last result against your plan speed, history, Run now), a speed section in the ISP dossier and the AI pack, an optional
  alert when a test measures under a share of your plan (off by default; event `speed_slow`), metrics and a Grafana row.
  While a test runs, its own delay is not an incident ("Speed Test Running") and an open incident is held, not resolved.
  `GET /api/speedtests`, `POST /api/speedtests/run`. Schema v17 (`speed_tests`). docs/speedtest.md.
- **Read-only MCP endpoint** (off by default; Settings > Sign-in > "Allow AI assistants to read"): an AI assistant such as
  Claude Code can ask Pengumon about the line at `/mcp`: `status`, `incidents`, `incident`, `report`, `devices`,
  `services`, `speed_tests` and `ai_pack`. Same sign-in and guards as the API; no tool changes anything; no secret, device
  address or client identity in any answer. Pengumon's own small server: no new runtime dependency. docs/mcp.md.
### Changed
- The unit tests run sandboxed like the browser tests: no network, not root, only the raw ICMP capability, a read-only
  image (docs/testing.md).
- **US spelling throughout**: the page, the docs, the code and the names Pengumon stores or sends (color, behavior,
  neighbor, canceled, gray, deprioritize, ...). A database is updated on start (schema v16): the incident kind
  `hop_deprioritised` becomes `hop_deprioritized` (with its titles), and the dashboard setting `dashboard.colours` becomes
  `dashboard.colors`, saved versions included; a browser's card colors saved by 0.24.0 are kept. Anything reading the
  API or the webhooks by these names sees the new ones: that kind, a settings preview's state and outcome `canceled`,
  a path discovery run's outcome `canceled` (a metric label too), the hop evidence source `neighbors`.

### Security
- The boot script links a theme's stylesheet and card views only from Pengumon's own theme folders (CodeQL).

## [0.24.0] - 2026-11-06
### Added
- **Themes.** The header's palette button picks this browser's theme, light or dark, and whether animated effects run;
  Settings > Display sets the theme every browser starts with. Twelve built in: Pengumon (the standard look); the
  palettes Blueprint, E-ink, High contrast, Nord, Dracula and Solarized; **Mission control**, a wall display (a verdict
  banner in the status color, large figures, a status band on every card); and four with their own shapes and a slow
  animated effect. **Starship console** restyles every card into one flowing console frame (a colored rail sweeping into
  each card's header bar, flat blocks, segmented gauges, tank meters); **Amber CRT** (a terminal: bracketed readouts,
  text bars, the incidents as a log) and **Synthwave** (neon readouts on a horizon grid) redraw path health, latency and
  one more card each; **Digital rain** redraws path health and latency as a terminal trace, with rain falling over the
  whole page. A theme may redraw a card, restyle it, or leave it to the standard look in its colors and frame; every
  value, button and help link a card has stays in every theme (a test checks it). Themes can also change the charts'
  lines (width, straight or stepped, grid). Effects stop while the tab is hidden and when the system asks for reduced
  motion, and can be turned off per browser. Your own themes: duplicate one and change its colors, or import a theme
  file; any theme exports as one. In Layout, each card can take another theme's colors or its own. A theme is a folder
  (docs/themes.md), and every theme is tested for text contrast and for chart colors that stay apart, also for
  color-blind eyes. Each page loads only the theme in use.
### Changed
- **Every status shows its word next to its icon**: path health's hops and the cable modem's gauges showed an icon only
  (the word was in the tooltip). **Host services** is a warning while a service is only degraded, and an outage only
  when one is down (it showed an outage for both).
- **Hop details is not redrawn while it is off screen** (it is drawn when it scrolls into view): about 10 to 15 % less
  work for the page while it runs.
- **Latency and jitter incidents are judged by the median, over a window you set.** Each part of the path counts as
  slow only when more than half of its last probes are slow (Settings > Outage rules, "Judge each hop by its last":
  10 probes, 10 s at one probe a second, by default). One stalled probe, such as a round in which everything past the
  modem answers after a second, no longer opens a 9-second "ISP Latency Spikes / Jitter" incident; trouble that lasts
  still does (with the defaults: 6 of the last 10 probes slow, for 10 rounds in a row). Jitter, in incidents and on
  the page, is now the median change from one probe to the next, so one slow probe no longer turns a hop amber for a
  minute either (stored samples keep the figure they had, an average). The Settings preview can try another window
  on your stored samples.
- **Every time on the page follows the Settings time zone** when one is set (incidents, charts, the inspector, lists);
  with none set, your browser's zone, as before.
- **Ask AI reads better** (tested with three AI models on three simulated faults; mean score 4.44 -> 4.70 of 5):
  Wi-Fi drops are listed with their times, a mesh node's falls and minutes at 0 clients are told apart, the modem's
  restart count is always shown, a bad cable channel names every way it is bad, and a section over its size limit
  keeps its table's first rows instead of leaving an introduction with nothing under it.
- The router panel and the path editor name the device ("ASUS router") instead of a driver id.

### Fixed
- **Uptime keeps its key when its data cannot be loaded**, and says so in the card (it threw a page error).
- **The header pill never cuts its figures** ("ms to internet"): the verdict's title gives way first, and on a narrow
  window the name beside the logo and the live tick make room.

## [0.23.0] - 2026-11-05
### Fixed
- **Stored passwords are safe from a damaged `secrets.json`.** If the file could not be read (a typo from a hand
  edit), the next password saved in Settings replaced it, and every other stored password was lost. Now nothing is
  written over it: the save is refused with a message that says the file is damaged and how to fix it.
- **Reports in your time zone, with daylight saving.** The reliability report, "When it breaks" and the uptime strips
  put days and hours in the zone set in Settings (else your browser's), and a day the clocks change has 23 or 25
  hours. Before, they used the browser's fixed offset, so a week spanning a clock change was an hour off on one side,
  and clicking a block after such a day opened the wrong hour.
- The reliability report's "Loss by hour" counted removed hops and hops that ignore ping as loss; it now leaves them
  out, as "When it breaks" does.
- Switching to the dark theme left the charts' grid lines light until the page was reloaded.
- The device password form showed a rate limit as "Sign-in refused"; it says to wait a minute, and other errors show
  what the server said.
- Plain messages instead of Python error names: a host app check or a device whose certificate file cannot be read.
- The latency chart's line labels no longer run into each other or over the time axis.
- A stray "Settings import: : not a setting" line in the log of every fresh start.
- On a Mac whose name has no DNS entry, finding this computer's LAN address could hang for a minute (the name was
  looked up over mDNS on every request for the dashboard's info). The name is now looked up only when the route
  gives no address, and given up on after a second.
- **Quiet hours and the daily route check in your time zone in a container.** The container ran on UTC, so quiet
  hours from 22:00 began at 17:00 in New York. `scripts/deploy.sh` now passes the host's zone (`TZ`), and the compose
  files take `TZ`; Settings offers "Use this browser's zone" when they differ.

### Added
- **Search in Settings:** type to find a setting by its name, help text or key, across every section.
- A fresh install without devices says how to add your router or modem, with a button to Settings.
- The path editor asks before an earlier path or an imported file replaces a draft you have edited.
- `install.sh --user` puts the `pengumon` command in `~/.local/bin` (and says so when that is not on your PATH); the
  Windows script prints how to add it to your PATH.

### Changed
- **Settings reads in plain words:** time zones by city ("New York (America/New_York)", UTC not "Etc/UTC"), labels
  for every choice ("Outages only", "Signed-in viewers only"), one "Standard: ..." line with units under every
  row, one "Layout for new browsers" row (with Reset) instead of two rows you could not change, related settings
  named in full, devices by name, aligned controls and one heading style.
- Plainer dialogs: the device sign-in names the device and says where the password is kept; the dossier gives its
  time zone, says "1 event" and "none", and no longer doubles hop numbers; rounded latencies in Local network;
  clearer router history, Trace and Alerts labels.
- The ISP dossier's hop table numbers the hops ("Hop 3") instead of showing internal ids.
- The Layout dialog says in plain words why a panel is not available and where to set it up.
- Settings fits its buttons on one row on a phone; Ask AI shows "Building the pack..." while it works.
- The target history names a hop's role with the path editor's words (Your network, Gateway (modem), Provider,
  Internet, DNS server, Other); its median of an even number of values is the mean of the middle two, as elsewhere.
- Lighter: building an AI pack needs about 20 MB less memory (the pack's text is unchanged); the uptime strips and
  the path chain redraw only when something they show changed.
- API: the report routes take `tz` (an IANA zone, as `/api/ai-pack`); `/api/uptime` answers each block's `bounds` and
  the `zone`, `/api/report/loss-grid` its `day_starts`, `hour_starts` and `zone`; `/api/targets` sends a `short_label`.
- Docs brought up to date with the Settings page (config.yaml now only seeds the first start), every API route, new
  screenshots, and a guide to Ask AI (`docs/ai-pack.md`).
- For developers: the app's core objects left the HTTP layer, every route lives in `api/`, notifications are one
  package, and shared helpers replace copies in both Python and JavaScript (`docs/architecture.md`, "Where things
  live").

## [0.22.0] - 2026-11-04
### Added
- **Ask AI** (header, and the incident inspector): one Markdown text to paste into ChatGPT, Gemini, Claude or any
  other assistant, which cannot see your network itself. Pengumon writes what it measured and works out, not raw data:
  each hop's normal and how far it strayed, where along the path problems start (loss that carries on to every later
  hop, or stays at one router that only ignores pings), patterns (time of day, how often, how long), what coincided
  (line errors, a modem or router restart, a busy line, Wi-Fi clients dropping, route or settings changes), its own
  verdict and a rule-based confidence per incident, minute-by-minute close-ups of the most significant ones, and what
  it cannot see. With instructions and plain questions for the assistant. About 5,500 tokens for a week.
  - Past hour, 24 hours or 7 days, or one incident; "Short" or "With more examples".
  - **Full**, **Vague** (your own routers, devices and addresses become roles such as "Router") or **Anonymized**
    (roles and numbers only, no names, brands or dates). Never included at any level: Wi-Fi client lists, incident
    descriptions, error messages, passwords. A "Who is who" key in the dialog (never in the text) maps the roles back.
  - A preview of exactly what Copy and Download give. Pengumon sends nothing anywhere. Also `GET /api/ai-pack`.
  - Tested by giving real packs to three AI models and grading their answers: times are in your own time zone (with
    the clock changes marked), the assistant is told what the measurements already rule out (so it does not ask about
    them) and which check only you can do (the gateway's own event log), and it asks only for what would change its
    answer.
- **Per-device modules:** each kind of device brings its own part of the pack (how to read its readings, its findings,
  the events that can explain an incident) and only when you have it: the cable line (DOCSIS signal and codewords),
  line load, the router, Wi-Fi and mesh, with notes for the Xfinity gateway and AsusWRT. A new driver gets this by
  implementing a small interface.
- **Device telemetry** over OpenTelemetry: the cable line's power and SNR, its error and restart counters, WAN rates,
  router CPU and memory and restarts, clients by connection and band, Wi-Fi signal, mesh nodes. Summaries, not one
  series per channel or client. Four Grafana rows in `docs/grafana/pengumon.json`, one per kind of device, that stay
  empty when you don't have it.

### Changed
- **Where a fault is, named by where loss starts.** The hop that was called "Line" on the path is the **Gateway**
  (your modem or gateway, pinged on its home-side address: those pings do not use the provider's line). Loss that
  starts there is now "Gateway or its link not answering" (the gateway itself, or the cable from the router to it),
  no longer a line fault; loss that starts at the provider's first router while the gateway answers is "Line or the
  provider's first router"; loss beyond it is the provider's network. The dashboard, alerts, the ISP dossier (which
  now tells the provider which side stopped answering and asks for a gateway check where that is the evidence) and the
  AI pack all use the same words. Stored incidents keep their codes and are shown in the right place; webhooks gain
  the cause `gateway_unreachable` (docs/webhooks.md lists every cause). Going back to an older version after a
  gateway incident was recorded needs the backup taken before the upgrade.

### Fixed
- Settings: an invalid value in the preview's days box was put back into the page as markup; it is shown as text.

## [0.21.0] - 2026-11-03

### Added
- **Settings page** (header > Settings, or `#settings`). One page for what used to live in config.yaml: outage rules,
  alerts, your line, devices and host app checks, probing, retention, privacy, discovery and display, with an
  Advanced area for the hop colors and the log levels. Every row shows its value, its default, what it changes and
  "Reset to default"; nothing changes until **Save**, and Cancel throws the draft away. A value set by an environment
  variable says "From environment" and can't be edited there. Every number has a range, and a value out of range is
  refused with a plain message.
- **Changes apply at once**, without a restart: the outage rules, alerts, the line levels, the router levels, the
  probe timeouts, the DNS lookups, retention, log levels, the Grafana link, host app checks, webhooks and devices. If
  a part can't take a change, the page says it applies at the next start.
- **Your config.yaml is imported once**, value for value, at the first start of this version. After that the file is
  only read for the listen address, the port, the database path and the probe interval, and the startup log says
  when the file and the dashboard disagree. `pengumon settings check-import` is a dry run of that import on copies
  of the database and secrets.json (it prints names and counts, never values).
- **Preview the outage rules before saving**: "With these rules the last 7 days would have had 4 incidents instead
  of 9 (and 2 alerts instead of 6)". Pengumon replays the stored 1-second samples through the real classifier in a
  separate low-priority process (a week takes about 15 seconds; it stops after a minute), and lists the incidents that
  would open or no longer open. Old incidents are never relabeled: new rules apply from the moment you save.
- **New alert rules**: send only critical incidents (a warning that becomes critical is sent then), wait N minutes
  before alerting (an outage shorter than that sends nothing), and quiet hours, with "still send critical". What
  quiet hours held back and is still going on is sent when they end, as "Ongoing since 03:12". The repeat window
  (5 minutes) is a setting too. Time zone under Display.
- **Lists on the page**: devices, host app checks, webhooks and DNS lookups each have an editor. A saved device's id
  is fixed, because its history and sign-in are kept under it; removing a device unlinks its path hops.
- **Secrets are write-only**: the ntfy address and token, webhook URLs and header values can be replaced or removed
  but never read back, and they are never exported.
- **Versions**: every Save is kept (the last 50) with a one-line summary; load an old one and save it to go back.
  **Export / Import** moves settings between installs as YAML, without secrets. Export needs the access token; it
  shows the YAML with **Copy** and a download link (Chrome blocks or warns about a download over plain HTTP).
- **New settings**: recovery confirmed after N seconds (3 by default, as before), a latency level for the ISP hops,
  the loss levels for degraded and down (15 % and 40 %, as before), the DNS loss level and cooldown, the line and
  router levels, the uptime and report levels, the daily route-check time, and the default range of the latency chart.
- **Help texts quote the values in use**, so a changed level shows in the panel's "i" text.
- **Path editor: "Warn above N ms"** per hop (under More), for a far-away server that is always slow. It changes
  that hop's color only; the incident rules are unchanged.
- **View only**: without the token the Settings page opens read-only.
- **Telemetry for Pengumon's own health**, as metrics, logs and traces over OpenTelemetry (docs/telemetry.md):
  memory, CPU, threads, open files, asyncio tasks and event-loop lag; the work of each probe round by step; the
  unsaved-sample buffer, samples dropped, failed writes, database and WAL size, retention; dashboard clients, message
  size, slow clients dropped, history answer sizes, answers cut by a cap, rate-limit refusals; device polls the gate
  held back, backoff, rebuilds; background tasks that stopped; discovery runs, route checks and route changes, with a
  trace per run; alerts by channel and outcome (sent, failed, held for quiet hours, dropped, suppressed), the held
  queue and delivery time; settings saves and live-apply failures; preview runs. Labels are ids from your settings,
  never addresses or names. The cost is a few microseconds per probe round.
- **A Grafana dashboard in the repo**, `docs/grafana/pengumon.json`, with a row for each of those and a Service
  selector, so a second instance never mixes in.


### Fixed
Found by testing every feature since 0.15 as a user would (plain HTTP from another machine, a phone, a week of real
data), before this release:
- **Messages in view.** Notes in Settings and the path editor (a failed Import or Apply, a loaded version, a conflict)
  were shown at the top of a scrolled dialog, out of sight; Versions and Export too. They come into view now.
- **Over plain HTTP** (`http://<host>:8000` from another machine): Copy works everywhere (the browser's clipboard API
  exists only on HTTPS or the same machine), Export shows the file with Copy (Chrome blocks such downloads as
  "insecure"), and the Alerts dialog says that browser notifications need HTTPS and points to ntfy or webhooks.
- **Drafts are not lost:** Cancel, Escape, Back and reload ask before throwing away changes in Settings and the path
  editor.
- A new webhook could not be saved from the page; the incident list skipped two incidents between pages; the count
  showed "38+" instead of the real total; four dialogs ignored Escape and the keyboard; "Show in latency chart" did
  nothing on a phone; availability left out an incident still going on.
- **Pings not allowed** (a fresh install without the permission): Pengumon says "Not probing" and how to fix it, in
  the page, `/api/health` and `pengumon service status`, instead of reporting a false router outage.
- **Install:** re-running the install script to upgrade keeps the service's listen address and port; `pengumon paths`
  and `backup` take `--system` for a system install; removing a uv install first no longer leaves a service that keeps
  failing; uninstall removes the access-token file; the install prints the address other devices use.
- **Wording:** settings live on the Settings page, not in config.yaml, in the docs and the page; alerts and test
  results use plain words instead of codes ("could not connect", the incident's title). Webhook JSON is unchanged.
- **Grafana:** the dashboard in `docs/grafana/` works on a stock Prometheus (no feature flag needed).
- **Windows:** time zones (quiet hours, the daily route check) work there too: Pengumon installs Python's `tzdata`
  package on Windows, which has no time-zone database of its own.
- **For developers:** the browser tests reach the app by a non-local name, as people do (so a secure-context-only API
  fails there too), and a short Firefox pass runs beside Chromium.
### Changed
- The notifier, the host app checker and the background route check always run, so a channel, a check or the
  route check switched on from the page starts without a restart.
- A device that can't start (a bad address, a missing CA file) is reported on the page instead of stopping the start.
- **Lighter dashboard.** The flowing path wires and the pulsing status dot are animated in a way the browser runs
  apart from the page (transform and opacity), which cut the open dashboard's main-thread time by about 85 %.
  Colors and time labels are no longer recomputed for every message. A hidden tab keeps only the newest message
  and catches up when shown, so a dashboard left in a background tab costs almost nothing. Dialogs load when first
  opened, and the incident list loads 50 at a time (older ones when a view needs them): the first load is about
  20 % smaller.
- **Steadier server.**
  - If the database can't be written (a full disk), unsaved samples are capped at about 14 minutes instead of
    growing without end, and the dashboard keeps updating.
  - A device that fails for weeks keeps retrying at its longest backoff; before, after about 43 days of failures its
    polling stopped until a restart.
  - Saving a device's settings during one of its polls no longer causes a second poll right after: the minimum gap
    between polls carries over.
  - Discovery and the daily route check send a configured device nothing: its driver alone talks to it.
  - A time in the hour skipped in spring (daily route check, quiet hours) now comes when the clock passes it, not an
    hour early.
  - History answers are capped at 50,000 rows and 60 requests a minute; a device's raw history at its newest 48 h.
  - Shutting down with the telemetry collector unreachable takes at most 3 s more, within podman's stop grace.
- The header's "Copy the LAN address" works over plain HTTP too (the browser's clipboard API exists only on HTTPS
  or localhost; it failed silently from other machines).
- **For developers.**
  - The unit tests run in parallel (pytest-xdist) in about 35 s instead of 96, and the browser tests in about 90 s
    instead of 320.
  - A test that hangs ends the run after 60 s with every thread's stack.
  - The test containers have a memory cap and a time limit that holds even when the script is killed, and they no
    longer leave an old image, volume or network behind on every run (docs/testing.md, "Limits").

## [0.20.2] - 2026-11-03

### Fixed
- The README is the project description on PyPI, where relative images and links were broken and the GitHub alert
  showed as text: every image and link is now absolute, and a test keeps it that way.
- docs/install.md: the `uv tool install --exclude-newer "7 days ago"` example hid Pengumon's own new release for a week;
  it now keeps the 7-day cooldown for dependencies only.
- Code scanning findings: the UPnP search during discovery listens only on the LAN address it sends from (not on
  every interface); the loss-by-hour panel takes its plain text from the page instead of a tag-stripping regex; two
  tests made stricter.

### Changed
- The README says `uv tool install pengumon` works, and shows a PyPI version badge and the Release workflow status
  (the CI workflow no longer runs on `main`).
- Releases: the Release workflow publishes the files that the CI run already tested, without running the tests again.

## [0.20.1] - 2026-11-03

### Fixed
- The release could not publish: the job that signs the image's provenance into the registry had no registry login.
  0.20.0 has no published release; 0.20.1 is the first one with the image, the install files and the PyPI package.
- The container test reports every failing check readably on GitHub, waits for the container network to settle
  before starting the browser, and waits on conditions instead of fixed times.

## [0.20.0] - 2026-11-02

### Added
- **Route-change checks.** Discovery reruns quietly once a day and about ten minutes after an incident ends; a change
  of your network's or provider's hops, confirmed by a second run, shows as "Your path changed · Review" and is sent
  as one alert (no addresses in the text). `discovery: {background: true, asn_lookup: false}` in the config.
- **Path versions**: every Apply is kept (the last 50) with a summary of what changed; an address change is marked in
  the hop's history chart.
- **Preview** before Apply: new or changed hops are probed for 30 s and show real figures.
- Discovery finds **a modem or ISP gateway that isn't on the traced path** (a modem in bridge mode): it checks a few
  common gateway addresses once and offers one that answers as "Line / gateway (not on the traced path)".
- **View only without the token** (`PENGUMON_VIEW_WITHOUT_TOKEN=1`, off by default): with a token set, people without
  it can look at the dashboard, and every change asks them to sign in.

### Fixed
- A long verdict title could push the header wider than the window; it now ends in "…" with the full text on hover.
- README and docs read well on GitHub and on phones (no tables wider than the page).

### Changed
- **Path editor, clearer.** Every hop shows what Pengumon measures there now ("11.2 ms · 0% loss (last minute)",
  "Not answering", "No reply · ignores ping (not counted as an outage)", "IPv6 unavailable on this host"), updated
  while the editor is open; a new hop says "Not probed yet" with Test, and **Preview** probes the new hops for 30 s
  before you apply. The path is drawn at the top like Path health: click a node to edit it, **Merge** / **Split** on
  the links replace the "one node with hop N" box. Each role says what it changes. A calmer card: name and measurement,
  then address and role, then the controls.
- **Devices only where they mean something.** The device line is on hops of your network and the line only, as a
  sentence with the device's own status ("Readings from: ASUS router · RT-AX88U · Healthy · CPU 12% · 23 clients ·
  Change", or "No device connected · Connect") and a link to its Router or Line panel; Path health's Router and Line
  nodes name it in their tooltip. Human labels (`/api/devices` gains `label`). A hop is linked by itself when exactly
  one configured device is at its address: on the first import, once at the start for a path stored by 0.19, for a
  new hop on Apply, and when the editor opens. "No device" is remembered (`device_unlinked`) and never undone.
- **Edit a hop's address in place** ("Change address"): the hop keeps its id and history, for a renumbered router.
- **Drop "Hop N:" prefixes** from names in one click (Path health numbers the hops itself).
- **Earlier paths**: the editor lists the applied versions; **Restore the previous path** loads one as a draft.
- Path health shows **"Your path changed · Review"** when the route check finds a change.

### Removed
- The "Ignores ping" setting. Whether a hop ignores ping is observed (a later hop answers), not set: the prober decides
  alone, an `ignores_ping` key in an older export or a stored hop is ignored, and stored values are dropped at the
  first start.

## [0.19.0] - 2026-11-02

### Added
- **Network discovery.** A fresh install finds its own path: traces to 1.1.1.1, 8.8.8.8 and 9.9.9.9 (and the IPv6
  path when the host has IPv6), with a best guess of who owns each hop (your network, your provider, the internet),
  its confidence and the reasons. Device checks without logging in (web page, UPnP, cable-modem page; SNMP only when
  ticked) suggest a driver. The optional operator lookup (who runs each public hop) is explained where you tick it.
- **Path editor.** "Edit" on Path health: rename, change a hop's role, remove (history kept, or deleted on request),
  add by address, group hops into one node, override "ignores ping", link a device, test a hop, then Apply. Export
  and import as YAML. "Rediscover" shows what changed since the path was applied.
- **First run.** Discovery starts by itself and a banner offers the result for review; nothing is probed from it until
  Apply.
- **Install without a container** on Windows, macOS and Linux (Raspberry Pi 64-bit included): `install.sh` and
  `install.ps1` install a pinned uv, Python 3.12 and the hash-locked dependencies, checked against the release's
  SHA256SUMS, then `pengumon service install` registers a background service (a hardened systemd unit, a macOS
  LaunchDaemon, or a Windows logon task). Upgrades back up the data first.
- Releases publish the wheel to PyPI (after an approval step), attach the wheel, lock, install scripts and checksums,
  and carry build provenance attestations.
- An "Internet (IPv6)" node on Path health and line on the latency chart when the path has IPv6 servers.

### Changed
- The probe path lives in the database. On the first start of this version the targets from config.yaml (and those
  added in the dashboard) are imported once, keeping their ids and history; config.yaml `targets:` is ignored after
  that. The example config has no active targets, so a new install goes through discovery.
- Trace labels no longer guess equipment ("Hop 3", "Hop 1 (private)" instead of "ISP Node / CMTS").
- The dependency lock covers every platform.

### Security
- Path import refuses YAML anchors, aliases and merge keys and deeply nested files; discovery refuses XML with a DTD in
  any encoding, only follows UPnP answers from routers on the traced path, keeps configured gateways to one request,
  and never sends this host's own public address to the operator lookup. Upgrade backups run as the service account
  and never follow symbolic links.
- Without an access token, any device on the LAN can now change the probe path and delete a removed hop's history:
  set a token if the network is shared (docs/security.md).

## [0.18.1] - 2026-11-02

### Fixed
- IPv6 traces broke off after a few hops: a provider network dropped bursts of ICMPv6 probes (only the first probe to
  each router was answered and the target never replied). IPv6 traces now send one probe every 100 ms (about 5 s for
  a full trace) and reach the target; IPv4 traces keep their speed.
- On Linux ping sockets, a router's ICMP error could make the next probe's send fail ("No route to host"); the
  socket's pending error is cleared before each send.

## [0.18.0] - 2026-11-02

### Added
- IPv6 on every platform: echo and traceroute over ICMPv6 (Linux ping or raw socket, macOS datagram socket, Windows
  Icmp6SendEcho2). Host-name targets take `family: 6` to probe over IPv6 (default 4). The add-target and trace
  dialogs have a family choice.
- "IPv6 unavailable on this host": when the host or its network has no IPv6 route, IPv6 targets are shown as not
  probed instead of down, and come back by themselves when IPv6 does. `pengumon doctor` reports IPv6 too.

### Fixed
- The image build could reuse a cached layer holding another source tree's wheel; the wheel is now copied in, and
  `scripts/deploy.sh` and the container test refuse an image whose package differs from the source tree.
- IPv6 targets, which stopped being probed in 0.17.0, are probed again.

## [0.17.0] - 2026-11-02

### Added
- Ping and traceroute are built in, without admin rights, on Linux (ping socket or raw socket), macOS (ICMP datagram
  socket) and Windows (IcmpSendEcho2). No `ping`, `traceroute` or `tracert` program is needed any more.
- `pengumon doctor`: which probe method is in use and its resolution, a loopback probe, the first router, the data
  directory and listen address, and the one command to run when ping isn't permitted (Debian-family Linux).
- The dashboard says "1 ms resolution" where the platform measures only whole milliseconds (Windows).
- CI tests the app natively on Linux x64 and arm64, macOS and Windows, traces through a simulated network of
  routers, and turns every test failure into a readable annotation.

### Changed
- Traceroute runs in the app: 3 probes per hop, all hops at once, one trace at a time app-wide.
- The container image no longer contains `iputils-ping` or `traceroute`.
- Echo replies are accepted only when they carry the exact data that was sent (forged or stray replies can't make
  a dead hop look alive), and probe ids are random.
- icmplib is no longer a dependency.

### Fixed
- Windows: the static file server could serve panel templates (backslash paths), and secret files were read and
  written in text mode.
- The alerts dialog could show an older answer over a newer one on a slow server.
- `/api/info` no longer blocks the server on a host-name lookup.

## [0.16.0] - 2026-11-02

### Added
- `pengumon` command: `pengumon` (or `pengumon run`) starts the server; `pengumon version`, `pengumon paths` (where
  the config, data and listen address come from) and `pengumon backup` (a consistent copy of the database and
  secrets, safe while running).
- Pengumon installs as an ordinary Python package (preview): the wheel now carries the web files and declares every
  dependency. See "Running without a container" in docs/configuration.md.
- CI builds the wheel once, tests it natively on Linux, builds the image from it on amd64 and arm64, and tests the
  image (non-root, read-only root, health, ping, a browser check). Releases publish that same wheel and image.

### Changed
- Files live in one data directory: `PENGUMON_DATA` (the image: `/app/data`; natively the OS's per-user data
  folder), config at `PENGUMON_CONFIG` (default: `config.yaml` in the data directory). A relative `database.db_path`
  keeps its old meaning.
- Outside a container Pengumon listens on 127.0.0.1 unless `PENGUMON_HOST` or `server.host` says otherwise. The
  image sets `PENGUMON_HOST=0.0.0.0`, so containers are unchanged.
- The image is built from the wheel (no source tree inside) and the compose files run it with a read-only root
  filesystem.
- `uvicorn` without its `[standard]` extras: three native dependencies fewer (uvloop, httptools, watchfiles).
- `scripts/deploy.sh` backs up with `pengumon backup`, so it follows the configured database location.

## [0.15.0] - 2026-11-02

### Added
- The Internet node in Path health (and a folded ISP node on narrow screens) opens a history of the whole group:
  every member's latency in its own color, the median the node shows, per-member loss and uptime, and a switcher to
  one member. A path node's history opens on Live and shows the node's own figure, and every figure names its window.
- Incidents show how long probes were actually lost ("Loss 7s · incident 12s"), not only the detection span.
- New device drivers: `openwrt` (ubus JSON-RPC) and `snmp` (SNMPv2c, any router, switch or NAS with IF-MIB and
  HOST-RESOURCES-MIB).
- Webhook alerts next to ntfy, in `json`, `slack` or `discord` format (Home Assistant works with `json`), with a
  "Send test" button in the alerts dialog.
- Mesh nodes show whether they are online and how they connect to the main router; an offline node is a router
  warning. Clients show a device type where the router reports one.
- Sign out and "Sign out everywhere" when an access token is set. Sessions now expire on the server
  (`PENGUMON_SESSION_MAX_AGE_DAYS`, default 30), and a page whose sign-in ends goes to the sign-in page.
- Published container image (`ghcr.io/pengupowered/pengumon`, amd64 and arm64) and `compose.release.yaml` to install
  without building; CI runs the unit and browser tests on every push.

### Changed
- Hops that ignore ping are decided once, on the server, and every view treats them alike: Uptime, the target history,
  the report, When it breaks, the ISP dossier and incidents no longer count them as outages.
- The incident inspector and the report use the same short names as the rest of the page (full names on hover).
- Default target colors: members of one group always get distinct colors; the example config no longer pins them.
- `scripts/deploy.sh` warns and continues when depguard is not installed (`PENGUMON_REQUIRE_DEPGUARD=1` keeps it
  required).

### Fixed
- The modem's codeword-error ratio is computed even when one channel does not report error-free codewords (before,
  it was never computed on such modems, and grading fell back to error rate alone).
- The image no longer copies a local `config.yaml`; it carries the example and compose mounts yours.

### Upgrade notes
- With an access token set, everyone signs in once more after upgrading (the session cookie format changed). Rolling
  back to an older image makes old copied cookies valid again: change the token after such a rollback.

## [0.14.2] - 2026-11-02

First public release.

Pengumon is a self-hosted network monitor that shows where your internet breaks: your Wi-Fi, your modem, your provider
or the internet beyond. It runs as one container with one SQLite file.

- Probes every stage of the path (this host, router, modem, each provider hop, public resolvers) about once a second
  and shows the median latency, loss and jitter of each, live on a dashboard that also works on a phone.
- Classifies every outage as a problem in your home network, the line, the provider or beyond, and records an incident
  with per-hop evidence, the modem's signal and the line load at the time. Slowness while the line is busy is marked as
  expected, not reported as a fault.
- Patterns over time: loss by hour of the week, per-target uptime, a reliability report and an ISP dossier to send to
  support.
- Optional device drivers: DOCSIS levels and codeword errors from Xfinity XB6/XB7/XB8 gateways; WAN traffic, CPU,
  memory, clients and mesh nodes from AsusWRT routers.
- HTTP health checks for your own self-hosted services, with incidents and ntfy notifications.
- Optional access token, OpenTelemetry export and Grafana links.
- Install from the published container image (`ghcr.io/pengupowered/pengumon`, amd64 and arm64) with
  `compose.release.yaml`, or build from source.

[Unreleased]: https://github.com/pengupowered/pengumon/compare/v1.1.0...HEAD
[1.1.0]: https://github.com/pengupowered/pengumon/compare/v1.0.1...v1.1.0
[1.0.1]: https://github.com/pengupowered/pengumon/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/pengupowered/pengumon/compare/v0.30.0...v1.0.0
[0.30.0]: https://github.com/pengupowered/pengumon/compare/v0.29.0...v0.30.0
[0.29.0]: https://github.com/pengupowered/pengumon/compare/v0.28.0...v0.29.0
[0.28.0]: https://github.com/pengupowered/pengumon/compare/v0.27.0...v0.28.0
[0.27.0]: https://github.com/pengupowered/pengumon/compare/v0.26.0...v0.27.0
[0.26.0]: https://github.com/pengupowered/pengumon/compare/v0.25.2...v0.26.0
[0.25.2]: https://github.com/pengupowered/pengumon/compare/v0.25.1...v0.25.2
[0.25.1]: https://github.com/pengupowered/pengumon/compare/v0.25.0...v0.25.1
[0.25.0]: https://github.com/pengupowered/pengumon/compare/v0.24.0...v0.25.0
[0.24.0]: https://github.com/pengupowered/pengumon/compare/v0.23.0...v0.24.0
[0.23.0]: https://github.com/pengupowered/pengumon/compare/v0.22.0...v0.23.0
[0.22.0]: https://github.com/pengupowered/pengumon/compare/v0.21.0...v0.22.0
[0.21.0]: https://github.com/pengupowered/pengumon/compare/v0.20.2...v0.21.0
[0.20.2]: https://github.com/pengupowered/pengumon/compare/v0.20.1...v0.20.2
[0.20.1]: https://github.com/pengupowered/pengumon/compare/v0.20.0...v0.20.1
[0.20.0]: https://github.com/pengupowered/pengumon/compare/v0.19.0...v0.20.0
[0.19.0]: https://github.com/pengupowered/pengumon/compare/v0.18.1...v0.19.0
[0.18.1]: https://github.com/pengupowered/pengumon/compare/v0.18.0...v0.18.1
[0.18.0]: https://github.com/pengupowered/pengumon/compare/v0.17.0...v0.18.0
[0.17.0]: https://github.com/pengupowered/pengumon/compare/v0.16.0...v0.17.0
[0.16.0]: https://github.com/pengupowered/pengumon/compare/v0.15.0...v0.16.0
[0.15.0]: https://github.com/pengupowered/pengumon/compare/v0.14.2...v0.15.0
[0.14.2]: https://github.com/pengupowered/pengumon/releases/tag/v0.14.2
