# 🧪 Running Tests

```bash
pytest tests/ -v
```

Or in a container with nothing installed locally (Podman, `Dockerfile.test`): `scripts/test.sh` (extra arguments go to
pytest). It runs the suite in parallel with pytest-xdist (a dev-only dependency, hash-locked in `requirements-dev.txt`):
`PENGUMON_TEST_WORKERS` sets the processes (default 4, which suits a 4-vCPU CI runner; `0` or `1` runs in one process),
and so does `-n <N>` on the command line. The whole suite takes a few minutes; one process takes several times longer.
Tests must be safe to run side by side: no fixed ports (bind port 0), no shared files outside `tmp_path`.
`scripts/test.sh` tags its test image per work tree and removes that work tree's previous image after each build, so
runs leave no dangling images (`scripts/lib-test-image.sh`).

### Test images and containers clean up after themselves

Every script that builds an image with podman goes through `scripts/lib-test-image.sh` and removes what it made; nothing
needs a global prune (never run `podman image prune` on a host where other work trees build too).

- **One image per work tree and name.** `build_test_image` tags `localhost/<name>:<key>` (key: a hash of the work tree's
  path), labels it `pengumon.test-tree`, `pengumon.test-image` and `pengumon.test-root` (the work tree's path), and after
  a successful build removes that tree's older images of the same name. The names are `pengumon-test`,
  `pengumon-ui-test`, `pengumon-ctest` (test-container.sh), `pengumon-upgrade` (test-upgrade.sh) and `pengumon-lab-app`
  (the device lab).
- **Deleted work trees.** Each build also removes the test images whose `pengumon.test-root` is a path under `$HOME`
  that no longer exists. Images built before that label cannot be attributed and are left alone.
- **Builder stages.** A multi-stage build leaves each builder stage's last image untagged and unlabelled, which nothing
  removes. `build_test_stages` builds each of them first (`--target`) through `build_test_image`, so they are tagged and
  labelled per work tree, the main build takes them from the cache, and the next build removes the old ones.
  `scripts/test-container.sh`, `scripts/test-upgrade.sh` and `scripts/deploy.sh` call it before the build (podman only;
  `--prebuilt` skips the `build` stage). The `wheel` stage of the Dockerfile has one `LABEL` instruction for this: a
  stage with no instruction is committed as a new image on every build.
- **CPU weight.** Test containers run with `--cpu-shares 256` (cgroup `cpu.weight` about 10, against 100 for the live
  apps), so tests give way to the apps when the host is busy; `PENGUMON_TEST_CPU_SHARES` changes it.
- **Containers.** Test containers are `--rm`, have podman's own `--timeout` as the backstop for a killed script, and the
  scripts that make names, networks or volumes remove them in a trap and sweep those of dead processes at the next run.

On GitHub, `.github/workflows/ci.yml` runs both `scripts/test.sh` and `scripts/test-ui.sh` on every pull request and on
every push to a `ci/<name>` branch, not on `main`. A release commit is pushed to a `ci/` branch, tested there once, and
then fast-forwarded to `main` and tagged; `release.yml` does not test again but finds that CI run and publishes the files
it built (`docs/releasing.md`). The artifacts `dist` and `release-assets` are kept for 30 days for that.

## The unit-test sandbox

The test image holds packages that never ship (pytest, the `mcp` client of the MCP end-to-end test), so
`scripts/test.sh` runs it locked down like the browser tests: no network (loopback only; the ICMP tests ping
127.0.0.1), uid 10001 instead of root, every capability dropped but `NET_RAW` (the raw ICMP socket, so those tests run
instead of being skipped), no privilege gain, and a read-only image with `/tmp` as the one writable place. A test that
writes to the working directory fails there: give it `tmp_path` (`monkeypatch.chdir(tmp_path)`).

## Limits

A test that hangs or leaks must not take the machine with it. A test once looped for hours and grew to 21 GB:
its fake `sleep` raised an error the code swallowed. Three limits now stop that:

- **Hang guard:** a test still running after 60 s prints every thread's stack and ends the run (`faulthandler_timeout`
  and `faulthandler_exit_on_timeout` in `pyproject.toml`). This also catches a test that never yields to the event
  loop. Under xdist the guard ends that one worker; the run reports the test as failed ("worker crashed while running")
  with its stack, does not run it again, and fails (`tests/test_hang_guard.py` proves it). The slowest test takes about 9 s. `PENGUMON_TEST_HANG_S` changes the limit for `scripts/test.sh`;
  `scripts/test-ui.sh` allows 480 s, since one browser run may take 420.
- **Memory and processes:** the test containers have a memory cap with no swap, so a leak ends in an out-of-memory kill
  (exit code 137). They also have a process cap. For `scripts/test.sh` the cap is 512 MB plus 384 MB per worker (2 GB
  with the default 4; the whole suite peaks under 900 MB with 4 workers); `PENGUMON_TEST_MEMORY` (for example `3g`)
  sets it, and should be raised with `PENGUMON_TEST_WORKERS`.
- **Whole run:** podman itself stops each test container after 15 minutes (`--timeout`, `PENGUMON_TEST_TIMEOUT`). This
  matters when the script is killed: a `podman run` that is killed outright (SIGKILL, as a tool runner does when it
  gives up on a command) leaves its container running, and `timeout` around the script doesn't reach it.
  `scripts/test-container.sh` sets the same backstop on its containers when the runtime is podman.

When a fake clock or a fake `sleep` drives a loop in a test, make the fake end the loop. Have it raise, or count its
calls and fail after a bound. Then make sure the code under test lets that error through.

## The contract snapshots

`tests/test_contracts.py` guards the [compatibility promise](compatibility.md). It reads the public surfaces from the live
code (`tests/contract_surfaces.py`) and compares each with a snapshot in `tests/contracts/`, readable JSON with sorted keys:

| Snapshot | What it holds | Read from |
|---|---|---|
| `api.json` | every route (`GET /api/...`, `WS /ws`, `POST /mcp`) with its path and query parameters: name, type, required; `dashboard_only` on the routes api.md says are the dashboard's own (`DASHBOARD_ONLY` in `tests/contract_surfaces.py`) | the app's OpenAPI schema |
| `responses.json` | for the public routes that answer on a seeded app (`tests/response_fields.py`): every key path of the answer that docs/api.md names, with its JSON types | `GET` on the app of `tests/mcp_helpers.py`'s seeded state |
| `mcp.json` | every MCP tool with its input schema (no help texts) | `mcp.tools.TOOLS` |
| `metrics.json` | every metric name, its type and label keys | `observability.gauges.GAUGES` and the instruments in `observability/telemetry.py`; the label keys of an instrument come from the attribute dicts at its call sites |
| `env.json` | every `PENGUMON_*` variable the code reads (a family such as `PENGUMON_DEVICE_*` once) | a scan of `src/` |
| `cli.json` | the commands and options of `pengumon` | `cli.build_parser()` |
| `config.json` | every `config.yaml` key with its type | the `AppConfig` model |
| `alerts.json` | the alert `event` values, the severities, the public and the internal `cause` codes, the `json` payload's fields with their types, the ntfy request's headers | the `event=` of `notify/`, `incidents.taxonomy` (`ALERT_CAUSES`), `notify.webhook.json_payload` on a full alert, and a real `send_ntfy` into a stub |

Response bodies are in `responses.json` only for the keys api.md names, on the routes the seeded app answers. A **removed or changed** item fails the test
with a message that it breaks the compatibility promise: deprecate instead. An **added** item fails too, so that every
addition is seen in review; accept it on purpose with one command and commit the changed file:

```bash
PENGUMON_UPDATE_CONTRACTS=1 scripts/test.sh tests/test_contracts.py
```

`scripts/test.sh` passes the variable into the container and mounts `tests/contracts/` writable for that run only (the
container then runs as the root of your rootless user namespace, so the files come back owned by you). A second test checks
that README.md or docs/ mentions every `PENGUMON_*` variable.

## Tests at other clock times (`scripts/test-clock.sh`)

A test can pass all day and fail only in some seconds of it: a range whose two ends both fall on whole quarter hours has no
edge minutes (7 s of every 15 minutes: the 0.28 plan test), a report bar is narrow early in the day, a rolling window lines
up with calendar days only in the 23:00-24:00 UTC hour, a local day has 23 or 25 hours on a DST change. Such failures show
up in CI, a day late. `scripts/test-clock.sh` runs the whole unit suite once per chosen instant and prints one line per
instant (`ok`, or `FAIL` with the failing test ids; the full logs go to the directory it names first). It runs
locally only, never in GitHub CI (it takes too long there). Run it before a release, and after changing anything that
reads the clock; it takes about 3 minutes per instant on a quiet machine (twelve instants).

```bash
scripts/test-clock.sh --list                 # the instants, each with why it is there
scripts/test-clock.sh                        # all of them
scripts/test-clock.sh midnight fall-back     # those whose name contains one of these words
scripts/test-clock.sh quarter -- -k storage  # what follows -- goes to pytest
```

The instants are: 5 s before a quarter hour (in UTC and in New York), 5 s before and after midnight in UTC and in New York,
inside the 23:00-24:00 UTC hour on a month end, 5 s before a new year, the US fall-back day (01:30 and the 5 s before the
clocks go back), the EU fall-back day (02:30 CET, the repeated hour) and 5 s before the US spring-forward gap. Each sets the
container's zone (`TZ`) too. They are fixed dates in autumn 2026 to spring 2027, near the real date on purpose: the suite
builds the data it stores relative to "now", so any date would do, but a date near today keeps retention and range logic
realistic, and the DST days are the days the tests' zones (America/New_York, Europe/Berlin) really change. Time starts at the
instant and runs on, so a run that starts 5 s before midnight crosses it while the suite runs.

**How:** libfaketime (the Debian package `faketime`, in `Dockerfile.test` only; the app image has none). `scripts/test.sh`
takes `PENGUMON_FAKE_TIME` (the wall-clock time, read in the zone of `PENGUMON_TEST_TZ`), `PENGUMON_FAKE_SPEED` and
`PENGUMON_FAKE_EPOCH`, and sets `LD_PRELOAD` and `FAKETIME` for the container, so every process starts at that time. This
shifts every wall clock at the libc call: `time.time`, `datetime.now`, `date.today`, SQLite's `'now'`, `date`, subprocesses
(the app the browser tests start); a Python-level shift would miss the SQL ones. The monotonic clock stays real, so timeouts,
`asyncio` sleeps and the hang guard behave as usual. `tests/test_clock_shift.py` checks all of this and runs in every
fake-clock run (it skips in a normal one). `PENGUMON_FAKE_SPEED` slows the wall clock, but the suite's own timing tests (probe rounds,
timeouts) then fail, so every instant runs at speed 1. The price: a window of a few seconds, like the 7 s after a quarter
hour, is only seen by the tests that run in the first minute. To aim at it, run the suspect file alone (`scripts/test-clock.sh quarter -- tests/test_storage.py`
starts that file within seconds of the instant) and sweep the start (`PENGUMON_FAKE_TIME` a few seconds apart).

**The browser suite** runs the same way: `scripts/test-clock.sh --ui [words] [-- pytest args]` calls `scripts/test-ui.sh`
with the same variables and runs the whole suite (all 23 variants, 4 at a time) at three instants by default (UTC midnight,
New York midnight, the US fall-back edge); name other instants, or pytest arguments after `--`. libfaketime (in
`Dockerfile.ui` too) is preloaded only for the test process and the apps it starts, with a fixed offset from the real clock
(not "start at", which would start each process at the instant on its own). Node and the browser are not preloaded:
that made Chromium about four times slower, and full runs lost page loads at random. They move `Date` by the same offset
in JavaScript instead (`tests/ui/clock.mjs`, `PENGUMON_FAKE_OFFSET_S`): `new Date()`, `Date()` and `Date.now()` in Node and in
every page; `performance.now()` and timers stay real, as the monotonic clock does under libfaketime. Each run checks that
the page's clock agrees with the app's (the first response's `Date` header) and fails otherwise. What the browser does with
its own clock stays real: cookie expiry (the app's session cookie has a `Max-Age`, which counts from when it was set, so
that is fine) and HTTP cache ages. A step that depends on the server's zone reads it from `TZ`, as the app does (UTC in
the test image), and counts hours on the clock (`clockHours` in `lib.mjs`: a window that holds a clock change has one hour
more or fewer). A run that begins seconds before the top of an hour is past it when the app is up, so the stand-in router publishes the hours the
seed is behind as soon as it starts (`tests/ui/router_publish.py`), as well as at each top of the hour. The month of the speed card's data use starts at midnight in the server's zone, not UTC's. The
range controls (`chooseRange`, `rangeState`) wait for the control, which a card draws when its answer has come, and `youngData`
waits for the controls that re-read the retention, so the requests a step counts are its own. Unit runs use a 3 GB memory cap (with the default 2 GB a worker died now and
then in the wheel and device-tier tests, once with exit 137: most likely the memory cap; it passed on a rerun and alone).

A failure at one instant is either a test that assumed the clock (fix the test so it holds at any time, as 7c88427 did) or a
real bug at that time of day (fix it, with a test that fails at that instant). Never skip a test at a clock time. To
reproduce one instant: `PENGUMON_FAKE_TIME="2026-11-16 00:10:00" PENGUMON_FAKE_EPOCH=$(date -u -d "2026-11-16 00:10:00" +%s) scripts/test.sh tests/test_x.py`
(add `PENGUMON_TEST_TZ=America/New_York`; then the time is New York time and the epoch must match it).

## The device lab (`scripts/device-lab.sh`)

Real device software for the drivers whose devices the maintainer does not own, read by the work tree's Pengumon
through the drivers and the API the dashboard uses:

```sh
scripts/device-lab.sh up       # start the lab devices (pulls and builds their images the first time)
scripts/device-lab.sh check    # run Pengumon against them, check every device; exit 1 on a difference
LAB_KEEP=1 scripts/device-lab.sh check   # ... and leave that Pengumon at http://127.0.0.1:18000 to look at
scripts/device-lab.sh down     # remove the lab's containers, network and this work tree's Pengumon image
```

- `check` removes its Pengumon container, config and image when it ends, also after a failure or an interrupt (not with
  `LAB_KEEP=1`: `down` does); the devices stay up for the next `check` until `down`. Building the SNMP agent's image
  removes its older `pengumon-lab-snmpd:*` tags that no container uses.
- **OpenWrt 24.10.4** (the official `openwrt/rootfs` image: procd, rpcd, uhttpd with ubus, LuCI), twice: a fresh
  router (root without a password) and a set-up one (root with a password, and the read-only `pengumon` login of
  [devices.md](devices.md#openwrt), its ACL read from that page, so the lab checks the docs too). Read as root without
  a password, root with one, the read-only login, and a wrong password.
- **net-snmp 5.9** (`tests/lab/snmpd.Containerfile`): SNMPv2c and SNMPv3 authPriv.
- **The LAN's own router over UPnP**, when one answers an SSDP search for an Internet Gateway Device (read-only: byte
  counters and uptime). `LAB_UPNP=0` leaves it out; `LAB_UPNP_URL=http://host` names it.

`tests/lab/check.py` lists what each device must show (its status, or the error kind; WAN counters, memory, CPU %).
The lab devices answer only on 127.0.0.1 and on a private podman network, `pengumon-lab` (10.89.77.0/24); their
passwords are lab-only, and nothing in the lab comes from the network it runs on (the UPnP router aside, which
`LAB_UPNP=0` leaves out). CI runs `LAB_UPNP=0 scripts/device-lab.sh check` on every run (the "Device lab" job), and a
failure blocks the release like any other job. Run it locally after a change to a driver, the device registry or
credentials.

It is kept quick (about 15 s with the images built; about 30 s on a runner that has to pull and build them):

- Pengumon runs from `tests/lab/app.Containerfile`: this work tree's source on the locked runtime dependencies, on
  the production Dockerfile's base image, with no OS upgrade and no test tools.
- The routers get their settings as files before they boot, in one copy each, and boot with the "press f for failsafe"
  wait at its least (1 s instead of 4) and an empty wireless config (without one the boot waits a second). Settings
  changed during the first boot were sometimes overwritten by the router's defaults, and the router stopped answering.
- The routers boot while Pengumon's image builds; Pengumon reads the lab devices every second (CPU % needs two
  readings at least 2 s apart, so it shows from about 2 s on), and `check.py` asks every half second and stops as soon as every device shows what it should,
  printing how long each one took.
- Pulls and builds are tried three times, so a registry that fails once does not fail the run.
- Every lab container has a memory cap and no swap (OpenWrt 64 MB, the SNMP agent 32 MB, Pengumon 256 MB: a few times
  what each was measured to use).
- The SNMP agent runs without net-snmp's disk module (`-I -disk_hw`; Pengumon reads no `dskTable`): net-snmp 5.9.4's
  shutdown writes into a disk entry it has already freed, and once the agent had been read, stopping it ended in a
  segfault and a core dump on the host every time.

## The container image

`scripts/test-container.sh` tests the image the way it is run: read-only root filesystem, uid 10001, a data volume, a
config mounted in, on a private network. It builds the image from source (what `scripts/deploy.sh` does), or with
`--prebuilt` from the wheel in `dist/` (what CI and releases do: `podman build --target wheel-built -o type=local,dest=dist .`
makes one, and the `WHEEL_STAGE=wheel-prebuilt` build argument puts it in the image), or tests an existing image
(`--image NAME`). It checks:

- the process runs as uid 10001; a write to `/app` or `/usr/local` fails, one to `/app/data` and `/tmp` works, and
  `podman diff` shows nothing written anywhere else;
- `/api/health` reports the version in `src/pengumon/__init__.py`; `pengumon version` and `pengumon paths` show it and
  `/app/config.yaml`, `/app/data`, `/app/data/pengumon.db` and `0.0.0.0`;
- an ICMP probe to 127.0.0.1 works from inside (the app's backend, on the raw socket), `pengumon doctor` exits 0, no
  `ping` or `traceroute` program is installed, and the app's own prober reports healthy;
- a versioned static asset (`/static/v/<hash>/...`) is served;
- unless `--no-e2e`: the browser end to end check, `tests/ui/container-e2e.mjs`, run in `localhost/ui-test-runner:1` on the
  same network: the dashboard loads without page or console errors, the live indicator and the path chain go live, and a
  file under its versioned URL loads. It is small on purpose; the full suite below runs against a seeded app, not the image.
  Chromium aborts requests with `net::ERR_NETWORK_CHANGED` when its network namespace changes, so the script waits until
  the runner's network has been quiet for 1.5 s and the app answers before it starts Chromium, and retries once (with a
  notice) on exactly that error. Waits in the script are on conditions with timeouts, not fixed sleeps. With
  `GITHUB_ACTIONS=true` every failed check also prints a `::error title=<check>::` annotation (the job log is not readable
  without a login, annotations are).

It removes the container, network, volume and (if it built one) the image. It needs unprivileged ping for your user, as
the deployment does (`net.ipv4.ping_group_range`).

## Upgrades (`scripts/test-upgrade.sh`)

`scripts/test-upgrade.sh` tests the container upgrade as a user does it. A published older image
(`ghcr.io/pengupowered/pengumon:<version>`) runs with the compose file's flags (read-only root, only `NET_RAW`, 512 MB
memory without swap, 256 processes) on a private network and a fresh data volume, with a config whose targets are on
loopback, until it has stored probe samples and its first settings revision. Then it is stopped and this build's image
starts on the same volume. The script checks that the new container answers `/api/health` with this version, that the
schema is the newest one (`pengumon.db.migrations.LATEST_VERSION`), that the old release's samples (the count and the
oldest one) and settings revisions are still there, and that its log has no `ERROR`, `CRITICAL` or traceback line.

```
scripts/test-upgrade.sh                       # from the previous release and from the oldest supported one
scripts/test-upgrade.sh --from 0.25.2         # from one release (a version, or the words previous and oldest)
scripts/test-upgrade.sh --prebuilt            # this build's image from the wheel in dist/ (what CI does)
scripts/test-upgrade.sh --image NAME          # an image that exists already
```

It builds this build's image from source like `scripts/test-container.sh` (or `--prebuilt`), pulls the old images from
ghcr.io, and removes its containers, network, volume and the image it built when it ends, also after a failure; a run
that was killed outright is swept up by the next one. `CONTAINER=docker` uses Docker. The oldest supported release is the
single line in `scripts/oldest-supported-release`; the previous one is the newest published release other than this
version (`gh`, else the newest other tag). The same two starting points are used by CI's `upgrade` job (the image) and
`install` job (the install scripts, natively).

The same upgrade is also tested without containers, on every run of the unit suite: `tests/test_migration_frozen.py`
migrates the schema of the oldest supported release (`tests/fixtures/schema/v17.sql`, replaced when
`scripts/oldest-supported-release` moves up) and compares it with a new database and with the snapshot
`tests/contracts/internal/schema.json`, and `tests/test_migration_settings.py` runs the settings migrations (v18, v23) on
stored settings as that release wrote them.

## CI jobs (`.github/workflows/ci.yml`)

`unit-python` runs the unit suite on Python 3.11 and 3.13 on the runner. `unit` and `ui` run the two scripts above (both in parallel with pytest-xdist, 4 workers: a hosted runner has 4 vCPUs). `runner-image` builds the browser runner image once per change of its
files and saves it in the Actions cache; `ui` and `container` restore it (only that job saves, so two jobs never race
for one cache key). `package` builds the wheel and sdist once, in the Dockerfile's build stage (the hash-locked build
backend, `pip wheel --no-deps --no-build-isolation`), lists their contents in the job summary, checks the wheel has the
dashboard files and no tests or config, and uploads them as the artifact `dist`. `container` (amd64 on
`ubuntu-24.04`, arm64 on `ubuntu-24.04-arm`, no emulation) downloads `dist` and runs
`scripts/test-container.sh --prebuilt` on both; the browser end-to-end check runs on amd64 only.

`native` runs on `ubuntu-24.04-arm`, a macOS runner and `windows-latest`, with no container (Linux x64 has no native leg:
the `unit` job runs the same suite there, in parallel, and `container` tests the wheel in the image): the unit
suite (one process) from the hash-locked `requirements-dev.txt` (`PENGUMON_REQUIRE_ICMP=1`, so the tests that probe 127.0.0.1 for
real fail instead of skipping when the OS's ICMP backend can't open), then the CI wheel in a fresh venv (`setup-python` caches pip's downloads, keyed on the locked files):
`pengumon doctor`, `pengumon run` away from the checkout, `/api/health`, `/api/info`'s probe backend and the dashboard
page. Linux needs the `ping_group_range` sysctl first; macOS and Windows need nothing. Tests that cannot apply to an
OS skip there with the reason (`tests/platform_helpers.py`: permission bits, `time.tzset`, FIFOs, SIGTERM, the
maintainer's bash scripts). `netns-trace` runs `scripts/netns-trace.sh` with `sudo` (see [probing.md](probing.md)).
`internet-trace` traces 1.1.1.1 from Linux, macOS and Windows runners and reports what answered as a notice; it never
fails (hosted runners may drop ICMP; in the runs so far the Linux and Windows runners answered nothing past the host).

Every pytest run writes JUnit XML, and `scripts/junit-annotations.py` turns the failures into error annotations (10
per step, GitHub's limit; three steps in `native`), which the REST API serves without signing in:
`/repos/<owner>/<repo>/check-runs/<job id>/annotations`. A run is meant to end with no warning annotations.
Pushing a branch named `ci/<topic>` runs the whole workflow before a merge.

## Dashboard browser tests

### Which kind of UI test

Test a thing at the cheapest level that can catch it being wrong:

| Level | For | Where | Time |
|---|---|---|---|
| Logic test | words, numbers, states, what a card says for given data, what becomes a link, what is asked of the server and what its answer does | `tests/ui/logic/*.test.mjs`, plain Node | all in about 2 s |
| Card test | how a card looks: every card, drawn from its sample data in every theme at four widths | `tests/ui/cards/`, one browser page | about 15 s |
| Browser step | whole flows in the running app: sign-in, saving, live data, keyboard and focus, the page as a whole | `tests/ui/steps/` | seconds **per step** |

- **Start at the top.** A new check is a logic test unless it needs something drawn, and a card test unless it needs the
  running app. A step that only reads text or imports a module and calls it belongs in a logic test.
- **A card that looked wrong with some data** gets that data in `tests/ui/cards/extremes.mjs`, not a new step.
- **No loop over the themes in a step.** A card in every theme is the card tests' job; every card with months of data in every
  theme is one step (`core.mjs`, "every theme draws every card with months of data"), which uses the same checks. A panel's
  own step goes through its ranges in the standard theme, on a desktop and a phone.
- **No fixed waits.** Wait for the thing itself (`until`, `settled`, ...). `tests/ui/serve.py` makes the API's rate limits 50
  times as high, so a step never sleeps through one; the real limits are tested in the unit suite.
- **Take a browser step out only when a smaller test fails for the same planted bug.**

**While working**, `scripts/test-ui.sh --quick` runs the logic tests, the card tests, ESLint and the step-file guards, with no
browser steps. Before a merge, run `scripts/test-ui.sh`.

**Logic tests** import the dashboard's own modules. `page-stub.mjs` stands in for what those touch while they are imported (it
draws and finds nothing), so import it first and the module with its `dashboard("panels/services/model.js")`. For a module
that listens or asks, it also has a page that fires its events and keeps what is set on the elements named (`livePage`), a
press of a button by its `data-action` (`press`) and a stand-in server (`serve`); `node:test`'s mock timers are the clock
(`live.test.mjs`: a connection that dies, without the 10 s wait). The Settings page's rows and tables are text built from the
schema, so `settings-page.mjs` opens the page on the server's real one, which `tests/test_ui_logic.py` writes for it.
`samples.test.mjs` checks that the line card's sample readings use only grades the server sends.

**Card tests** load the page once, without its start script, so it has no live data and no timers, and draw every card
(`run.mjs`, and `page.mjs` in the page) from the `fixture()` its model exports, its `fixture.variants` and `extremes.mjs`. A card
fails if it throws, if its data changes nothing on it, if a part of it stays empty or keeps its loading placeholder, if a part
sticks out of its sides or is cut off without an ellipsis, if text runs into other text, if the labels of a chart's time axis
touch, or if a chart is blank (`tests/ui/kit/check.mjs`). The bar that offers a new version is looked at the same way. A new card is found
by its `fixture()`; a panel without one fails. They do not see wiring (a button that
does nothing) or wrong but tidy output (a wrong color): the steps and the logic tests do. `CARD_SHOTS=<dir>` saves a picture
of each card with a problem; `node tests/ui/cards/run.mjs <address of a running app> <panel>` draws one card.

### The whole suite

Five opt-in test files cover the dashboard (`test_ui_smoke.py`, `test_ui_cards.py`, `test_ui_logic.py`, `test_ui_steps.py`, `test_ui_lint.py`). Run them with `scripts/test-ui.sh` (extra arguments go to pytest). It builds
`Dockerfile.ui`, which adds pengumon's Python test setup to the shared UI test runner image
`localhost/ui-test-runner:1` (Debian's Chromium, Firefox ESR, Node, and `puppeteer-core`, `eslint` and `globals` from a pinned
lockfile). Build that once with `tests/ui/runner/build.sh`, or point `UI_RUNNER_BASE` at an equivalent image; the
script says so if it is missing. The tests
run in a throwaway container with no network, no capabilities and a read-only root filesystem, started with
hardening flags set inline in `scripts/test-ui.sh` (or through a shared runner script, when `UI_RUNNER_DIR` has one). Nothing is installed on the host. Only the image builds touch the network. The packages are test
tooling and never enter the production image (see `docs/supply-chain.md`).

`scripts/test-ui.sh` runs the browser runs side by side with pytest-xdist: `full` as four slices of the step files
(`smoke.mjs`'s SHARD argument; the files that run last stay together because they build on one another), the other
variants (`longhistory`, 200 days of made-up history for every chart at every range on a desktop and a phone, and every card in every theme, as two slices) and the one Firefox run (listed in `RUNS` in `tests/test_ui_smoke.py`), 4 at a time, 6 on a machine with 16 or more cores
(`PENGUMON_UI_WORKERS`, `-n <N>` wins). The memory cap is 1 GB plus 800 MB per worker (`PENGUMON_TEST_MEMORY`), as each
run is an app, Node and Chromium. The CPU cap is two cores per worker, at most 10 (`PENGUMON_TEST_CPUS`, `0` for none), so the suite
never takes a whole machine (one core per worker made the runs nearly twice as long and used more CPU in all: a page
open longer keeps drawing its live charts).
The browsers run with reduced motion (`lib.mjs`; Firefox through its `ui.prefersReducedMotion` preference): the page's
endless animations (pulsing status dots, flowing wire dashes, loading shimmers) would otherwise repaint every frame for
the whole run, and with no GPU in the container that was about 40% of the suite's CPU. A step that tests motion runs
inside `motion(async () => ...)`, and a `page.emulateMediaFeatures()` call keeps reduced motion unless it names
`prefers-reduced-motion` itself.
`PENGUMON_STEP_ONLY=<text>` (set in the container: `scripts/test-ui.sh --command env PENGUMON_STEP_ONLY=... python -m pytest ...`) runs only the steps whose label holds the text; each step logs its progress to stderr, which a run cut off by its time limit prints.
Tests wait on conditions, not on a fixed time, where there is one (`lib.mjs`: `layoutSettled`, `positionSettled`,
`nextMessages`, `frames`); a few fixed waits are left on purpose: the sign-out step's 3 s "nothing happens" check, the
final 2.5 s wait for late errors, and the waits before screenshots.
Closing a dialog moves nothing in the browser's history (`js/modal.js` marks its entry spent; no `history.go()`, no
timer), so the harness no longer waits for the history to settle before a reload (the old `settleHistory` wait in
`lib.mjs` is gone) and a step that closes a dialog and reloads at once is a valid test. The step that goes Back over a
spent entry waits for the Back to finish moving. `resetPage` clears the page's storage; when the page has no origin that
allows storage (an error page, a blank document) it goes back to the app first and prints why.

- `tests/test_ui_smoke.py` starts the app on a free port (if another run takes it first, the app fails to bind and it starts again on another) with a seeded database (the fake server is `tests/ui/serve.py`,
  one function per capability's fake data) and drives it in headless Chromium, once per variant (`full`, `bare`,
  `tworouters`, `unknownline`, `longpath`, and `token`: the app behind an access token, signed in through the sign-in page,
  where only `steps/sign-out.mjs` runs: sign out, the old cookie refused, sign out everywhere with a second browser
  context; and `viewonly`: the token with `PENGUMON_VIEW_WITHOUT_TOKEN=1`, not signed in, where `steps/sign-out.mjs`
  checks the view-only page, the server's refusals, and "Sign in to edit" from the header; and `firstrun`: a fresh
  install whose first-run question is still open, where only `steps/access-setup.mjs` runs: the question, both
  choices, a password set in it, and Settings > Sign-in; every other variant's seed has the question answered); any
  failed step, page error, console error, CSP violation or failed request fails it.
- **The browser opens the app as a person on the LAN does.** It browses `http://pengumon-test:<port>`, a single-label name (like `homeserver`, which
  the app accepts by default) that `lib.mjs` maps to 127.0.0.1 (`--host-resolver-rules` in Chromium, the pref
  `network.dns.localDomains` in Firefox; the container has no network and no DNS). A page on `127.0.0.1` or `localhost` is
  a *secure context*, where the Clipboard API, notifications and downloads just work; over `http://homeserver:8000` they do
  not, so tests on 127.0.0.1 passed while the copy buttons, the path Export and the Alerts dialog failed for real users.
  The first core step asserts `window.isSecureContext === false` (and no `navigator.clipboard`), and the sign-in helper
  does too. The test page has no stand-in for the Clipboard API: `window.__clip()` returns what the page last copied
  through `execCommand("copy")` (read from the `copy` event), the only way to copy there. The checks of `test_ui_smoke.py`
  itself (health, services) still use 127.0.0.1.
- **Firefox, one pass.** The runner image also has Firefox ESR (Mozilla's release tarball, version and SHA-256 pinned in
  `tests/ui/runner/Dockerfile`, checked by `fetch-firefox.py`; nothing in the app or the release image). `test_ui_smoke.py`
  runs one extra browser run, `full-firefox` (`PENGUMON_BROWSER=firefox`, puppeteer-core over WebDriver BiDi), beside the
  Chromium slices: only `core.mjs` and `settings.mjs` (`firefoxFiles` in `smoke.mjs`), which cover the page, the layout, the
  live data and the dialog with the most forms. Firefox has no CDP, so a step that needs `page.emulateMediaFeatures` (dark and light
  from the OS, reduced motion) is marked `{ chromiumOnly: "<reason>" }` and skipped there, with the reason in the run's
  `skipped` list. So is a step about what the page's own script does with a message (`PAGE_LOGIC` in `core.mjs`) or what Settings
  says, drafts and saves (`SAME_CODE` in `settings.mjs`), which no browser does its own way: one browser is enough for it. Firefox also does not report canceled requests (`NS_BINDING_ABORTED`) as problems.
  Firefox's own sandbox cannot start in the locked-down container, so the image sets `MOZ_DISABLE_*_SANDBOX` (as
  Chromium gets `--no-sandbox`); the container is the sandbox. That includes the utility process's sandbox
  (`MOZ_DISABLE_UTILITY_SANDBOX`): without it Firefox crashed that process on every exit and each run left two core
  dumps on the host.
- `tests/test_ui_steps.py` runs the guards on the step files (below); it needs node only.
- `tests/test_ui_lint.py` runs ESLint (`tests/ui/eslint.config.mjs`: `no-undef`, module source type, `Chart` global)
  over the modules and over the browser test itself (`tests/ui/*.mjs`). Module scripts are strict, so an undeclared variable is a runtime error.

`test_ui_smoke.py`, `test_ui_cards.py` and `test_ui_lint.py` are skipped unless `PENGUMON_UI_SMOKE=1` is set and node and the packages exist (`test_ui_steps.py` and `test_ui_logic.py` need node only). Alternative without the container: run `npm ci --ignore-scripts` in a copy of `tests/ui/runner` (its `package.json` and
`package-lock.json`), then set `PENGUMON_UI_SMOKE=1`, `PGBROWSER` (that directory), `PUPPETEER_EXECUTABLE_PATH` (an
installed Chrome) and optionally `PENGUMON_BROWSER_ARGS`, and run `pytest tests/test_ui_smoke.py tests/test_ui_lint.py`.

### How the browser test is laid out (`tests/ui/`)

- `kit/` and `runner/`: copies of a small test kit that several apps share: the step runner and its guards, the browser with its
  error collection and waits, the stand-in page of the logic tests, the card check, the container's limits and the browser
  image. They are never edited here (`test_ui_kit.py` compares them with `kit/kit.json`); what knows Pengumon's page is in the
  files below, `logic/page-stub.mjs` and `cards/`.
- `smoke.mjs`: starts the runner (`kit/runner.mjs`) with what only Pengumon knows: how long each step file takes, its dialogs,
  which files Firefox runs, when the page is ready. The runner finds the step files, checks them, runs the steps of the variant,
  lists the five slowest and reports every failure (not only the first), then page errors, console errors, CSP violations and failed requests.
- `lib.mjs`: the shared context every step receives (`page`, `base`, `outDir`, `variant`, `bare`, `LINE`, `ROUTER`, and the
  helpers `until`, `text`, `count`, `click`, `waitText`, `waitCount`, `eq`, `ok`, `setTheme`, `shots`, `snap`, `phone`, ...). Defined once.
- `steps/<id>.mjs`: the steps. `core.mjs` holds the page-level steps (load, bus, header, desktop and phone layout, tab bar,
  theme, loading/stale/error/outage states). `<panel-id>.mjs` and `<dialog-id>.mjs` test one panel or dialog
  (`static/panels/<id>`, `static/dialogs/<id>`). A file exports `subject` (`"core"`, `"panel:<id>"`, `"dialog:<id>"`),
  `variants` (default `["full"]`) and `steps`, a list of `[name, async (ctx) => {...}, { variants, fatal, chromiumOnly }]`; the options are
  per step. `runsLast = true` puts a file after all others.
- The step files are in `tests/ui/steps`, not next to the panels, because everything under `static/` is shipped in the
  image and hashed into the asset version; a test file there would change the cache key and be served. A test
  (`test_frontend.py`) fails if a test-like file appears under `static/` and checks that such paths answer 404.
- Order: `core`, then the panels in page order (`[data-panel]` of the page, which is `panel.json` order), then the dialogs
  alphabetically, then `runsLast` files (`add-target`: its first step adds a real target, a sixth hop row; `path-editor`:
  its first step applies an edited path). `stubFetch({"METHOD /path": {status, body}})` reloads the page with those calls
  answered by the page itself from its first script on (an API another branch adds; the first-run state); `null` clears.
- Each file after the first starts from a reset page (desktop size, system theme, nothing stored, fresh load), so it relies
  only on what its own earlier steps did. Where a step needs something done by a user (the `clients` feature needs the
  router's password stored) it does it itself (`signIn`). A failed step ends its file, not the run; `fatal` ends the run.
- Guards (`kit/guards.mjs`, run before any step and by `test_ui_steps.py`): two step files may not declare the same top-level
  helper, a step file may not redeclare a name `lib.mjs` owns (put shared helpers in `lib.mjs`), the file name must match
  its subject, and a file for a panel or dialog that does not exist fails.
- Adding a panel's browser test: create `steps/<panel-id>.mjs` with `subject`, `variants` and `steps`; nothing else changes.
  Fake data for a new capability goes in its own function in `serve.py`.
- `PENGUMON_SMOKE_SHOTS=1` writes the screenshots (`ps-*.png` the phone and the states, the others the dialogs). Without it no
  picture is taken: nothing looks at them, and they go with the container.
