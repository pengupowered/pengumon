# Compatibility promise

From 1.0 Pengumon follows [semantic versioning](https://semver.org/): a patch release (1.2.3 to 1.2.4) fixes bugs, a
minor release (1.2 to 1.3) adds things, and only a major release (1.x to 2.0) may remove or rename something. This page
says what that covers, so that you can build on Pengumon (a Home Assistant automation, a Grafana dashboard, a script,
an AI assistant) without wondering whether the next update breaks it, and so that contributors know what they may not
break.

**Before 1.0** (the 0.x releases), any of this could change in any release. The CHANGELOG says so when it does.

## What is public: stable within 1.x

- **`config.yaml` keys**: the names and meaning of every key, and the syntax of the file. (`config.yaml` is read for a
  one-time import and for the listen address and database path; see [configuration.md](configuration.md).)
- **`PENGUMON_*` environment variables**, as [configuration.md](configuration.md) and the other docs describe them
  (including the families `PENGUMON_DEVICE_<ID>_...` and `PENGUMON_WEBHOOK_SECRET_<NAME>`).
- **The `pengumon` command**: its commands, their options and their exit codes. Exit code 0 means success; a command that
  checks something (`pengumon doctor`, `pengumon settings check-import`) exits 1 when the check finds a problem; 2 is a
  bad command line, or a file or config value that cannot be read. `pengumon service status` exits 0 (running and
  answering), 1 (installed, not answering) or 3 (not installed).
- **The settings export file** (Settings > Export): its format, and the import of an export made by any earlier version
  of the same major version. An export from an older 1.x imports, and so does a file without the format marker
  (`pengumon_export`, the first line after the comment; the 0.x exports have none). A new format number is a major
  version; a minor release only adds settings, which an older Pengumon reads as unknown keys and says so.
- **The `/api` routes**: each route's method and path, its query and path parameters (name, type, whether it is
  required) and the response fields that [api.md](api.md) documents, except the dashboard's own routes (below). This includes `GET /metrics`, the websocket
  `/ws` (the live message in [architecture.md](architecture.md)) and the MCP endpoint `POST /mcp`.
- **The MCP tools**: the tool names, their input schemas and the outputs [mcp.md](mcp.md) documents.
- **Metrics**: the names, types and label keys in [telemetry.md](telemetry.md), both on `/metrics` and over OTLP.
- **Webhook and ntfy alerts**: for the `json` webhook format, every field of [webhooks.md](webhooks.md) (its name, its
  type and its meaning), the `event` and `severity` values, and the `cause` codes. The Slack and Discord bodies keep
  their shape, and the ntfy request keeps its headers (`Title`, `Priority`, `Tags`, `Click`). *The text is not part of
  it*: the `title` and `message` of a `json` alert, and the words in a Slack, Discord or ntfy message, are written for
  people and may be reworded in any release, so match on `event`, `severity` and `cause`, never on the wording. (The
  0.25.0 change to US spelling reworded titles, for example "Deprioritises" became "Deprioritizes", which the earlier
  text of webhooks.md did not allow for.)
- **The data directory layout**: the database, `secrets.json`, `sessions.json` and `backups/` stay where
  `pengumon paths` says. **Any 1.x upgrades its own database from any earlier 1.x by itself** on its first start (see
  [Upgrades](#upgrades)).

## What is not public: may change in any release

- **The dashboard's HTML, CSS and JavaScript**, its element ids and class names, and the files under `web/static`.
  Style it with a [theme](themes.md), not by depending on its markup.
- **The dashboard's own `/api` routes**: the ones [api.md](api.md#the-dashboards-own-routes) lists (the settings schema
  and previews, the path editor's preview and route-check notice, the themes list, the oldest stored times, the storage
  figures, the latency spikes, the brief losses, the times that repeat). The dashboard reads them, so they are documented, but their paths and fields may change in
  any release, and `tests/contracts/api.json` marks them `dashboard_only`.
- **`/api` fields that [api.md](api.md) does not document.** The dashboard reads them, so they exist today, but they may
  change. If you rely on one, ask for it to be documented.
- **The database schema** (tables and columns). Use the API, not the `.db` file. The upgrade steps are in
  [storage.md](storage.md).
- **The wording of log lines and error messages**, and the text of alerts (see above).
- **Logger names** (what `PENGUMON_LOG_LEVELS` and `server.log_levels` name, such as `pengumon.db` or `pengumon.devices`):
  they may be renamed in any release, and a level set for a name that no longer exists does nothing. The one exception is
  `pengumon.drivers`, which [telemetry.md](telemetry.md) and [adding-a-device.md](adding-a-device.md) name for logging
  every request to a device; it and the loggers below it (`pengumon.drivers.asuswrt`, ...) stay.
- **Anything under `_vendor`**: Pengumon's vendored copies of other code.
- Anything not listed under "public" above.

## Changing something public

- **An addition** (a new route, a new optional parameter, a new response field, a new metric, a new setting) is fine in
  a minor release. Write code that ignores fields and labels it does not know.
- **A rename or a removal** is a *deprecation* first. The old name keeps working (as an alias, with a warning in the
  log) until the next major version, and the CHANGELOG lists it under "Deprecated" in the release that deprecates it.
- **A security fix** is the one exception: when closing a hole means that something public stops working, it changes in
  the patch or minor release that fixes it, and the CHANGELOG entry under "Security" says what broke and why.

## How it is checked

The public surfaces are snapshots in `tests/contracts/` (readable JSON, sorted): `api.json` (routes and parameters, with
the dashboard's own routes marked), `responses.json` (the fields api.md names in the answers of the public routes, with
their types, read from a seeded app), `mcp.json` (tools and input schemas), `metrics.json` (names and label keys),
`env.json` (the `PENGUMON_*` variables), `cli.json` (commands and options), `config.json` (the `config.yaml` keys) and
`alerts.json` (the alert `event` and `severity` values, the public `cause` codes, the fields of the `json` payload with
their types, and the headers of the ntfy request; the cause codes that are public are `ALERT_CAUSES` in
`incidents/taxonomy.py`, the nine of [webhooks.md](webhooks.md#json), the other codes are internal and never sent).
`tests/test_contracts.py` runs in the normal test suite, so in CI, and compares the live code with them:

- **Something removed or changed fails the test** with a message that it breaks this promise: deprecate it instead
  (keep the old one working, warn, list it under "Deprecated").
- **Something added also fails**, so that no addition goes unseen: update the snapshot on purpose with
  `PENGUMON_UPDATE_CONTRACTS=1 scripts/test.sh tests/test_contracts.py` and commit the changed file; the diff is what
  the reviewer reads. ([testing.md](testing.md#the-contract-snapshots) has the details.)
- Every `PENGUMON_*` variable the code reads must be mentioned in the docs.

The snapshots do not cover everything promised above: request bodies, exit codes and the export file, and the response
fields of the routes `responses.json` leaves out (those that need a router with a Traffic Analyzer, a modem with
channels or a sign-in), are covered by their own tests (`tests/test_webhooks.py`, `tests/test_cli.py`,
`tests/test_settings_*.py`) and by review. The metric label keys come from the code's own attribute lists, so a label
that is built in a way the scan cannot read is not in the snapshot.

## Upgrades

- **Straight from any 1.x to any later 1.x**, skipping releases, with nothing to run: the database is changed on the
  first start (see [install.md](install.md#upgrade)), and the installer makes a backup first.
- **Downgrades are not supported.** An older version refuses to start on a database that a newer one has changed, and
  says so, instead of running on data it does not understand. The way back is the older version together with the
  backup that the upgrade made ([going back](install.md#going-back-to-an-older-version)); what was recorded after the
  upgrade is not in that backup.
- **Security fixes** are made for the latest 1.x release only. Update to the newest 1.x to get them.
