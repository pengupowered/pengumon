# Code map

UML-like diagrams of how Pengumon's code works: its packages, the central classes, what happens in a probe round, a
device poll, an alert and an HTTP request, how the app starts and stops, the database tables and the dashboard's
front end. They are the picture to [architecture.md](architecture.md) (the components, their order and why), which has
the words.

Each diagram is an SVG file in [images/code-map/](images/code-map/), drawn by [scripts/code-map-svg.py](../scripts/code-map-svg.py)
(standard library only) and checked against the code when it was made: every class, function, attribute, constant and
table name in them exists in the source under that name, and every arrow is a call, an import or a reference that the
code makes. They show the key attributes and methods, not all of them.

- [Packages](#packages)
- [Classes](#classes): [composition root](#the-composition-root), [probe round](#the-probe-round),
  [repository](#the-repository), [devices](#devices-drivers-and-monitors), [alerts](#alerts),
  [settings](#settings), [seen devices](#seen-devices)
- [Sequences](#sequences): [probe round](#one-probe-round), [device poll](#a-device-poll),
  [an alert](#the-path-of-an-alert), [an HTTP request](#an-http-request), [start-up and shutdown](#start-up-and-shutdown)
- [Data model](#data-model)
- [Front end](#front-end)
- [Keeping it true](#keeping-it-true)

## How to read them

| Shape | Meaning |
| --- | --- |
| Tabbed folder | a package (a folder under `src/pengumon`, or a group of files) |
| Box in three parts | a class: name, key attributes, key operations |
| Box with a dashed border | something drawn only by name, to show how it is used (`«module»`, a class shown fully in another diagram) |
| Solid line, open triangle | inheritance (`DatabaseRepository` and its query mixins) |
| Dashed line, open triangle | implements a `typing.Protocol` (a driver is a `Driver` without a base class) |
| Filled diamond | composition: the whole creates and keeps the part |
| Hollow diamond | aggregation: the whole holds a reference to the part |
| Solid line, open arrow | association |
| Dashed line, open arrow | dependency: uses, calls, imports |
| Lifeline, bar, numbered arrow | sequence diagram: the bar is a call that has not returned, the dashed arrow is the return |
| `alt`, `opt`, `loop` frame | a branch, an optional part, a repeat |
| Crow's foot, bar, circle | table relations: many, one, zero or one |

## Packages

![Packages of src/pengumon in four layers: entry, interface, feature packages and foundation, with the imports between them](images/code-map/01-packages.svg)

The arrows are the real imports between packages, read with `ast` from `src/pengumon` (imports under `TYPE_CHECKING`
left out). Only `main.py` imports `api`, `api` imports every feature package, and most feature packages are plugged in
through a component. The layering is a tendency, with a few rules a test holds (`tests/test_layering.py`, see
[architecture.md](architecture.md#layers)): the note under the diagram lists the imports that point up (`db` imports `settings` and `incidents`; `observability` imports `devices`, `live`,
`settings` and `speedtest`; `settings` imports `engine`, `notify`, `services` and `web`).

## Classes

### The composition root

![Context, Component, LivePart and AppState, and which component fills which part of the AppState](images/code-map/02-classes-state.svg)

`run_components` registers every module of `COMPONENTS` in order, installs the `AppState` and starts the components; at the
end it stops them in reverse order. A component's `register(ctx)` fills its part of the `AppState` and returns a
`Component` with an optional `start`, `stop` and `live_part`. Request handlers reach the state through `get_state`.
[architecture.md](architecture.md#the-contract) has the contract and the order.

### The probe round

![NetworkProber, OutageClassifier, ClassifierCore, IncidentTracker, the live message and the connection manager](images/code-map/03-classes-round.svg)

`engine.loop.probe_background_worker` calls the `NetworkProber`, stores the samples, asks the `OutageClassifier` for the
round's `SystemDiagnosis` and hands a `LiveStreamMessage` to the `ConnectionManager` (`ws_manager`). The classifier owns a
`ClassifierCore` (the verdict logic, which the outage-rules replay runs too) and that owns the `IncidentTracker`, which turns the verdicts into incidents (the service checks open and close their own). The classifier reaches the notifier only through callbacks.
See [diagnosis.md](diagnosis.md) for the rules and [probing.md](probing.md) for the probes.

### The repository

![DatabaseRepository, RepositoryCore and the eleven query mixins](images/code-map/04-classes-repository.svg)

`DatabaseRepository` defines nothing itself: it inherits one query mixin per domain and `RepositoryCore`, which owns the
connections (one writer, `READERS` read-only ones), the sample buffer and the retention. A new query goes in the mixin of
its domain. The schema is built by the migrations in `db/migrations/`. See [storage.md](storage.md).

### Devices, drivers and monitors

![Device, Driver, Monitor, the capability readings, the registry and the supervisor](images/code-map/05-classes-devices.svg)

A `Device` pairs a `Driver` (one kind of modem or router; five ship with Pengumon) with a `Monitor` (the part that grades,
keeps and stores a snapshot). A driver offers capabilities and answers a poll with a `PollResult` of readings; the
`DeviceRegistry` finds devices by capability and the `DeviceSupervisor` keeps one polling task per device and applies a
changed devices list live. [adding-a-device.md](adding-a-device.md) and [devices.md](devices.md) are the guides.

### Alerts

![Notifier, AlertPolicy, AlertScheduler, the channels and the alert](images/code-map/06-classes-alerts.svg)

The `Notifier` decides which incident or outage alerts and keeps the state of that (what was announced, what was sent
lately, the outage being followed). `AlertPolicy` is pure: it says when an alert may go out (severity filter, delay, quiet
hours, repeat window). `AlertScheduler` holds one timer per waiting announcement and asks again when it fires or when the
rules change. `messages` builds the text, and the `Outbox` hands it to each channel (ntfy, each webhook) in a task of its own;
what a channel could not take waits there and is tried again.
See [webhooks.md](webhooks.md#when-alerts-go-out).

### Settings

![SettingsManager, SettingsHub, SettingsDocument and the registry](images/code-map/07-classes-settings.svg)

The `SettingsManager` validates a save, writes the secrets, commits a new revision through the repository, copies the
document into the live config and publishes a `Change` on the `SettingsHub`, which calls the appliers that components
subscribed (`probing.timeouts`, `notify.reconfigure`, `devices` and so on). The registry (`settings/registry.py`)
describes every key, list and secret slot.

### Seen devices

![SeenDevices, SeenDevice, Sighting and what they work with](images/code-map/08-classes-seen.svg)

A router monitor hands each client list to `SeenDevices`. The first usable list of a router is its baseline; after that
a new online device becomes a `Sighting` in the tracker's `DeviceAlertQueue` (the one place that says which alerts are
pending) and the `Notifier` is asked to send what waits; it reports through the queue when the alert was sent or dropped. Rows live in `seen_devices` and hold no MAC or IP address. See [clients.md](clients.md) and
[webhooks.md](webhooks.md).

## Sequences

### One probe round

![Sequence of one probe round](images/code-map/09-seq-probe-round.svg)

Every `prober.interval_seconds` (one second by default): probe, store, classify, publish. Samples are buffered and written
every ten seconds together with the three rollup tables. The message is built only while a dashboard is connected, and
`publish` never waits for a socket.

### A device poll

![Sequence of one poll of an ASUS router](images/code-map/10-seq-device-poll.svg)

`Device.run` polls on its own task. The ASUS driver logs in when it has no token, reads the router with (usually) one
`appGet.cgi` request, parses the answer and returns a `PollResult`; the `RouterMonitor` turns it into a graded snapshot, hands it to the repository (which writes it with the next probe flush, in
that transaction) and passes the client list to `SeenDevices`, which may ask the `Notifier` for a new-device alert.

### The path of an alert

![Sequence of an incident becoming an alert](images/code-map/11-seq-alert-path.svg)

An incident starts, the `Notifier` joins it to an outage or opens one, `AlertPolicy` gives the time (the delay, moved to
the end of quiet hours when it falls in them), `AlertScheduler` holds it until then, and then the repeat window is
checked, the text is built and every channel delivers. The resolved alert takes the same road. A channel that fails keeps
the alert in the `Outbox` until it answers; one that never took the start is sent one message about the whole outage.

### An HTTP request

![Sequence of GET /api/incidents through the middleware to the repository](images/code-map/12-seq-http-request.svg)

`SecurityMiddleware` is outermost: Host check, Origin check for methods that change state, sign-in (session cookie, Bearer
token or read token) and the body size, then `SendAfterApp` (large_answers.py), GZip, the route and its dependencies, and the repository. The guards are
homeguard's ([supply-chain.md](supply-chain.md)); the sign-in rules are in [security.md](security.md).

### Start-up and shutdown

![Sequence of the start-up, with the database check, the backup and the migration, and the shutdown](images/code-map/13-seq-startup.svg)

`main()` checks and migrates the database before uvicorn starts, so a database written by a newer Pengumon, or an upgrade
whose backup failed, ends the program with the reason. The migration is preceded by an automatic backup of an existing
database that needs upgrading. The lifespan then registers and starts the components in order; at shutdown every spawned
task is canceled first and the components stop in reverse order, storage last. See [architecture.md](architecture.md#the-order-and-why).

## Data model

Internal, may change: [compatibility.md](compatibility.md) says the database schema is not public (use the API, not the
`.db` file). These sketches show the main tables of schema version 26 and how they relate. No `FOREIGN KEY` is declared:
the relations are by value, kept by the code. The tables were read from a database built by the migrations.

![Probe samples, rollups and the probe path tables](images/code-map/14-er-probes.svg)

![Incidents, their evidence, settings, speed tests and the rest](images/code-map/15-er-incidents.svg)

![Device readings, rollups, events and traffic](images/code-map/16-er-devices.svg)

[storage.md](storage.md) explains the rollups, the retention and the migrations.

## Front end

![The dashboard page: how it is built and how data arrives](images/code-map/17-frontend-composition.svg)

The server finds the panel and dialog folders (`web/ui.py`) and renders `index.html` with their module lists. The page's
`main.js` loads them with `import()`, mounts the panels the installation has and connects the live socket last. Data comes
two ways: the `/ws` message, which `live.js` puts back together and publishes on the bus (one topic per key), and REST
`fetch` calls that a panel's model or a dialog makes. A card's model keeps the state and makes a view model; the view (the
standard one, or a theme's own) draws it. See [dashboard.md](dashboard.md) and [themes.md](themes.md).

![Sequence of the dashboard's update loop](images/code-map/18-frontend-update-loop.svg)

## Keeping it true

Change the picture with the code. When a change touches something a diagram shows (a class, a method, a message in a
sequence, a table, a package edge), edit its function in `scripts/code-map-svg.py` and run

```bash
python3 scripts/code-map-svg.py          # writes docs/images/code-map/*.svg
python3 scripts/code-map-svg.py --check  # exits 1 when a file differs from what the script draws
```

How these were checked: the package edges come from an `ast` walk over `src/pengumon` (every `import` and `from ... import`
outside `TYPE_CHECKING`); the table sketches come from running `migrate` on an empty database and reading `sqlite_master`;
every other name was looked up in the source (a class as `class Name`, a method as `def name`, an attribute as an assignment
or annotation, a front-end name in the JavaScript file named in the diagram); and each sequence was followed through the
code from the entry point it names. A name that no longer exists is a documentation bug.
