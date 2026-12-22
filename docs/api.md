# 🔌 Operations endpoints

- `GET /api/health`: `200` while the probe loop keeps finishing rounds, `503` otherwise. No token needed; `deploy.sh` uses it
- `GET /metrics`: Prometheus text format: per-target latency, loss and status, incident counts, WAN load %, device status (`pengumon_collector_status{device="<device id>",status=...}`, one series set per enabled device with a snapshot). Needs the token when one is set
- `GET /api/path`: The probe path: `{"revision", "hops", "managed_by": "dashboard", "device_matches"}`, hops in path order, each a target (`id`, `name`, `address`, `category`, `enabled`, `color`, `group`, `device_id`, ...) with its `position` (0 = nearest). `device_matches`: `{hop id: device id}` for the hops of your network or the line without a device that exactly one configured device's address matches (the editor links them). Revision 0: never applied (the default targets are probed)
- `PUT /api/path`: `{"base_revision", "hops"}`: validates every hop (ids, hosts, roles, unique ids and positions, at most 64 hops, no DNS-lookup id, a configured `device_id`; for `probe: tcp` or `http` a `port` (required for TCP) outside the Fetch standard's bad ports, an `http_path` that starts with one `/` and has no `?` or `#`, role `custom` for HTTP, at most 8 such hops, none at a loopback, link-local or special-purpose address: 422 for the fields, 400 for the address and the count), stores the path in one transaction and applies it without a restart; hops left out stop being probed, their history kept and hidden. 409 with the current `revision` when the path changed since `base_revision`. Discovery's draft-only fields are ignored. Rate limited
- `DELETE /api/path/history/{id}`: Deletes the stored probes of a hop removed from the path (404 for any other id, 400 for a hop on the path). Rate limited with PUT
- `POST /api/path/test`: `{"address", "family"}` (`family` 4 or 6, for a host name): one echo request through the app's ICMP backend, `{"kind" (reply, timeout, ttl_exceeded, unreachable, ipv6_unavailable, error), "rtt_ms", "responder", "address", "error"}`; `ipv6_unavailable`: an IPv6 address while this host has no IPv6, nothing sent. With `"probe": "tcp"` or `"http"` (and `port`, `http_scheme`, `http_path`, `http_verb`, as on a hop) it makes that attempt instead, and the answer also has `status` and `connect_ms` (HTTP); the kinds are `reply`, `refused`, `timeout`, `tls`, `http_error` (a 5xx), `bad_answer`, `not_allowed` (a name that resolves to the host itself), `unreachable`, `ipv6_unavailable`, `error`. 400 for a loopback, link-local or special-purpose address, 422 for fields that do not belong together. Never returns headers or a body. Rate limited (30 a minute)
- `GET /api/path/export`: The applied path as YAML (`pengumon-path.yaml`, a `targets:` list in config.yaml syntax)
- `POST /api/path/import`: That YAML (or a config.yaml) in the body: `{"hops": [...], "device_matches"}`, a draft for the editor; nothing is applied. 422 with the reason for a bad file, 429 while another import (this one or the settings') is being read
- `POST /api/targets`, `DELETE /api/targets/{id}`: One hop added at the end of the path, or removed (the add-target dialog, the trace dialog's Monitor); 400 for a taken id or past 64 hops
- `GET /api/report?days=30`: Reliability report: per-day availability per hop, incident count and minutes by cause category, and `incidents.outages` (`count`, `down_minutes`, `longest_minutes`, `maintenance`: the same incidents joined into outages) (`by_cause`: `cause` is router, gateway, line, isp, ...: docs/diagnosis.md; expected incidents excluded), worst hours of the day (the hops that ignore ping and those removed from the path left out, as in the loss grid). `days` is 1 to 400; the window is the last `days` × 24 hours ending now (`window_start`, `window_end`), and `availability` lists the calendar days with probes with `partial` and `hours` per day: the first and last day are cut by the window. Days and hours are bucketed in the viewer's time zone, see [Time zone of the report routes](#time-zone-of-the-report-routes). Brief losses (not incidents, see [Brief losses](#brief-losses)) are in `brief_losses` (`count`, `during_burst`, `total_seconds`, `by_stage`, `incident_after_seconds`) and per report day in `availability.brief_losses`. Brief latency spikes (not incidents, see [Latency spikes](#latency-spikes)) are in `latency_spikes` (`count`, `expected`, `by_stage`, `incident_after_seconds`, as `/api/latency-spikes` gives them for the report's window) and per report day in `availability.latency_spikes` (one count per entry of `availability.days`). `calls` says how much of the time the line was good for a voice call: `good_pct` (null when nothing was measured) of `measured_minutes` were good (`good_minutes`; time without probes is left out), `mos` is the mean opinion score (1 to 4.4) and `threshold_r` the E-model rating a good minute needs. It is an estimate from the pings to the public servers: [Call quality](diagnosis.md#call-quality). The report, the loss grid and the uptime strips are kept for the rest of the minute (dropped at once when the path, a setting or an incident changes); a build that is not kept counts against a rate limit of 60 a minute per client, and at most two are built at once
- `GET /api/latency-spikes?hours=168`: Brief latency spikes over a rolling window ending now, for the incidents card's line and trend: see [Latency spikes](#latency-spikes)
- `GET /api/brief-losses?hours=168`: Loss that was over within seconds, over the same rolling window: see [Brief losses](#brief-losses)
- `GET /api/report/loss-grid?days=7`: Probe loss per calendar day and hour of a rolling window for the "when it breaks" heatmap: the last `days` × 24 hours (`days` 1 to 3650; only the probe retention is stored) to the end of the hour in progress (`start`, `end`). Up to 31 days: one row per date the window touches (oldest first; one more than `days` unless it begins at a midnight) of 24 cells, the oldest row holding only the hours from the window's start and the newest up to now; More than 31 days are folded: `fold` is `"weekday"`, `days` is the number asked (not a list), `weekdays` is 0 to 6, and `sent`, `lost`, `loss_pct` and `outside` (all false) have 7 rows, Monday to Sunday on the viewer's clock, each hour the sum of that weekday-hour over the whole window (no `day_starts` or `hour_starts`). Otherwise `outside` is the same shape, true for an hour the window does not contain (drawn blank; its `sent`/`lost` are 0 and `loss_pct` null), each with `sent`, `lost`, `lost_past_home` (the part of `lost` that did not start at the router or gateway) and `loss_pct` (`null` where nothing was sent). When each cell is (epoch seconds): `day_starts`, the start of every date plus the end of the last (one more than the rows); `hour_starts`, per day `null` (hour h begins `h` × 3600 after the day's start) or, on a day the clocks change, the 25 instants its hours begin and the last one ends (the hour the clocks go back lasts two hours, the one they skip none). `zone` names the zone used (an IANA name, `UTC` or a fixed offset such as `+05:30`, as a browser's `Intl.DateTimeFormat` takes it) and `tz_offset_minutes` its offset now. Same time zone rule
- `GET /api/uptime?window=24h`: Availability strips for every target in one answer: `window` is `24h` (96 blocks of 15 minutes), `7d`, `30d` or `90d` (the last 7, 30 or 90 days ending now, cut into calendar days: the first and last are cut at the window's edges, so there is one more cell than days unless now is a midnight) or `all` (from the oldest stored probe, at most `database.latency_retention_days` back, to now: calendar days when that is 90 days or less, else local weeks beginning Monday, the first and last cut like days); `cell` says which (`15m`, `day`, `week`); each block is `ok`, `degraded`, `outage`, `busy` (explained by line load) or `no_data`, with the availability over exactly the window (each cell counts only the probes inside it), from the rollups (quarter hours, with the minutes at the window's edges). An incident that began before the window and reaches into it marks the blocks it covers. Block i runs from `bounds[i]` to `bounds[i + 1]` (epoch seconds, `blocks` + 1 of them; a day can last 23 or 25 hours); `partial` (true for a cell the window cuts) and `hours` (how long each cell lasts inside the window) per cell; `zone` and `tz_offset_minutes` as in the loss grid: the clock its times are meant to be read on. Same time zone rule
- `GET /api/history?start_time=&end_time=&target_ids=&bucket_seconds=&compact=`: The probe samples behind the latency chart (epoch seconds; default the last hour; `target_ids` repeated to narrow it). A range over an hour with no `bucket_seconds` is bucketed anyway (10 s up to a day, 60 s beyond), so one request cannot ask for every raw sample; `compact=true` answers `{"fields", "rows"}` instead of a list of objects, built without a dict per row. An answer of over 5,000 rows is shaped and encoded in a thread, so the page and the live feed keep running; the bytes are the same A `bucket_seconds` of whole tens of seconds (up to a day) is answered from the 10-second rollups and stays whole tens when it is widened to fit the row cap; whole quarter hours (and ranges older than the per-minute history) from the quarter-hour rollups ([storage.md](storage.md#rollups-and-retention-schema-v18)). Rate limited (60 a minute)
- `GET /api/targets`: Live statistics (WinMTR style) for every monitored target; 503 while the prober starts. Each target also has `probe` (`icmp`, `tcp`, `http`; `null` for a DNS lookup), `probe_label` (`TCP 443`, `HTTPS HEAD /health`; `null` for ping and DNS) and `probe_note` (one sentence on what the figure is and how exact). Each target's `short_label` is its role words (Router, Gateway, ISP hop 2, Internet, DNS lookup, Other hop 1; never a name or an address; `null` while it is switched off), the rule the AI pack uses too (`engine/path_rules.py` `hop_roles`); the live stream's targets carry it as well. `POST /api/targets` and `DELETE /api/targets/{id}` are the add and remove above
- `GET /api/incidents/count?scope=network`: `{"total", "expected"}`, how many incidents are recorded (`expected`: those explained by heavy line load); `scope` as for `/api/incidents`. The list loads a page at a time, so the dashboard asks here for the real figure
- `GET /api/incidents/{id}/inspect`: The post-mortem data of one incident (the incident inspector); 404 for an unknown id; rate limited (60 a minute). Besides the probes, modem and router snapshots: `device_events` (the device events within 5 minutes of the incident, as `GET /api/devices/{id}/events` lists them) and `traffic` (`null` without a router that reports traffic, else `{"hours": [...]}`: per clock hour the incident touches, as `hours` of the traffic explanation below; clients named as `/clients` names them for this request)
- `GET /api/info`: The listen port, this host's LAN addresses and URLs, the ISP name, the sign-in state (`session`), `can_edit`, `timezone` (the named zone Settings sets, else null: every time on the page follows it), whether the first-run question is open (`access_setup`) and how probes are sent (`probe`: backend, resolution, and the fix when probing does not work)
- `POST /mcp`: The read-only [MCP](mcp.md) endpoint for AI assistants (JSON-RPC, tools `status`, `incidents`, `incident`, `report`, `devices`, `services`, `speed_tests`, `traffic`, `ai_pack`). Off by default (`mcp.enabled`; `404` while off, decided on each request); the same sign-in as the API (viewers cannot use it, it is a `POST`); rate limited (120 a minute; the `ai_pack` tool 6 builds a minute, as `GET /api/ai-pack`); every other method is `405` (`/mcp/` is the same endpoint). Counted in `pengumon_mcp_calls_total`
- `GET /api/services`: The state of your own apps (status, timings, `certificate` with the days left for an HTTPS one, last five incidents): [services.md](services.md)
- `GET /api/speedtests?hours=720&limit=100`: The speed test ([speedtest.md](speedtest.md)): `{"enabled", "provider", "next_run" (epoch seconds when the next scheduled test may start; `null` while it is off), "running", "month_used_mb", "monthly_cap_mb", "plan": {"down_mbps", "up_mbps"} (Settings > Your line; `null` where unset), "tests"}`. `tests` are those of the last `hours` (1 to 8760), newest first, at most `limit` (1 to 500): `id`, `ts` (start), `duration_s`, `trigger` (`scheduled` or `manual`), `provider`, `server`, `status` (`ok`, `partial` when one direction worked, `skipped`, `failed`), `reason`, `down_mbps`, `up_mbps`, `idle_ms`, `loaded_down_ms`, `loaded_up_ms` (median latency of the public probe targets before the test and during each direction), `bytes_down`, `bytes_up`, `wan_down_mbps`, `wan_up_mbps` (the line's peak rate over 3 s in each direction, from the router's WAN counters read once a second during the test; `null` without a WAN counter device), `headline_down_mbps`, `headline_up_mbps` (the speeds the test answers with: the router's when it gave one at least the test's own, else the test's own `down_mbps` / `up_mbps`), `down_measured_by`, `up_measured_by`, `measured_by` (`router` or `test`; `measured_by` is `router` only when every measured direction was), `traffic_note` (when the test itself got under 70 % of what the line carried: the rest was other traffic; else `null`), `bufferbloat` (A+ to F from the added latency, `null` without latency data), `confidence` (`ok`, or `low` when a direction lasted under a second, too short to measure the line; `null` without a speed) and `note` (for `low`: which direction, and about how much data per test would measure it). Answers whether or not the test is on
- `POST /api/speedtests/run`: Starts a test now, in the background: `202 {"started": true}`. `409 {"started": false, "reason"}` when the test is off, one is already running, or this month's data cap is reached (it ignores the window and a busy line); 503 before the app has started. Needs the token when one is set; rate limited (3 in 10 minutes)
- `POST /api/mtr/trace`: `{"target_host", "family"}`: an on-demand traceroute, hop by hop (the Trace dialog). Rate limited (6 a minute)
- `WS /ws`: The live stream the dashboard listens to (one message per probe round); the message is described in [architecture.md](architecture.md) With `?delta=1` (the dashboard) each target's `recent_latencies` comes in full in the first message and when the page sends `{"resync": true}` (answered to that connection alone: at once at most every 2 s, else with the next message; the others get nothing more); every other message carries only the probes since the last one (`latency_tail`, with `latency_drop` and `latency_len`; the page puts the window back, `web/static/js/live-delta.js`). With `?delta=1&slim=1` (the dashboard) a message also leaves out each target's fixed fields (`name`, `category`, `address`, `enabled`, `color`, `group`, `short_label`, `ignores_ping`, `ipv6_unavailable`, `probing_unavailable`, `probe`, `probe_label`, `probe_note`) while they are what the connection was last sent: all of them come in the first message, after a resync and whenever one of them changes, and the page keeps the last it was sent (a target that has none of them yet is a gap, answered with a resync). That halves a message (about 7.7 KB to 3.7 KB at 14 targets). Without `slim` every message carries every field, as before; without the flag every message is a full one. A viewer's frames are dropped by the sign-in layer, so a viewer's page that sees a gap reconnects instead.
- `GET /api/incidents?limit=100&offset=0`: Network incidents, newest first (`scope`, `include_expected`); `offset` skips the newest, so a client loads a first page and older ones on demand (without `since`, `limit` and `offset` are at most 1000). With `since` (epoch seconds, and optionally `until`, default now) the answer is a range: every incident that overlaps `[since, until]` (it started by `until` and was still open at `since` or ended at or after it), in one request, up to `limit` (default and most 5000, `offset` up to 5000). A range with more than that answers its newest 5000 (a full answer means there may be older ones: ask again with `offset`). `fields=list` leaves out `path_trace` (more than half of an incident's size: the dashboard's list and timeline do not use it; `/api/incidents/{id}/inspect` has it). Each incident has `outage_id`: the id of the [outage](diagnosis.md#outages) it belongs to (the id of the outage's first incident; the same on both sides of a page edge), or `null` for one that is in no outage (load, unknown, host apps, expected)
- `GET /api/oldest`: The oldest stored time (epoch seconds) of each kind of data, `{"probes", "router", "mesh", "line", "traffic", "speedtest"}` (the names of the retention kinds; `null` where nothing is stored; the oldest of the kind's raw and rollup tables). The first row of each table is read, so it is instant (unlike `/api/storage`). A chart at All starts at its kind's oldest time and asks its history route once; the dashboard reads it when first needed and again after a retention change
- `GET /api/outages?hours=168&limit=100`: The outages that overlap the last `hours` (1 to 90000), newest first, at most `limit` (1 to 5000): `{"gap_minutes", "outages": [...]}`. `gap_minutes` is `incidents.group_gap_minutes` (0: grouping is off, every drop is an outage of one). An outage has `id` (its first incident's), `start_time`, `end_time` (`null` while a drop is open), `ongoing`, `settling` (it ended less than the gap ago, so it may still grow), `duration_seconds`, `down_seconds` (the critical drops' time, overlaps once), `affected_seconds` (all drops, overlaps once), `drops`, `critical_drops`, `severity` (the highest), `places` (path order: router, gateway, line, isp, internet, dns), `title` and `cause_code` (of the longest critical drop, else the longest drop), `likely_maintenance` (a label only, see [diagnosis.md](diagnosis.md#outages)) and `incident_ids` (start order). Computed on every read: changing the gap regroups the history. Same sign-in rules as `/api/incidents`
- `GET /api/incidents/dossier?hours=24`: Evidence dossier for the ISP (`hours` 1 to 720, default 24, plus the `tz` family; window up to 30 days); conclusions are derived from the data, expected incidents are excluded and counted, and the window's brief latency spikes (not incidents) are counted by stage and per day in one line of its summary when there are any. Rate limited (20 a minute) and built one at a time (429 while another is being built). The text leads with the outages at the line or in the provider's network and says where loss starts in each; outages that started at the router or modem are counted and kept out of the support ticket, and so are short ones right after a restart of the home's router or modem (`restart_outages`: the whole outage lies within the 10 minutes after the device was up again; a longer one, or one that began before the restart, stays with the provider), listed with when, not why. A provider outage is also kept from the ticket when it is probably the home's own use of the line (`repeat_outages`): it is over and under 2 minutes, every one of its incidents belongs to a finding of `GET /api/repeats` that says the line was busy or names a device, and the line had the burst on that day. It is listed with the time and rhythm, as a likelihood, without any device name. Anything else stays with the provider, also when the finder fails, takes over 5 seconds or finds no cause. Beside `hop_stats` (the whole window), `outage_hop_stats` holds each hop's probes in the minutes of the provider's outages (empty without any), and `provider_outages`, `provider_down_seconds`, `home_outages` and `other_outages` count them; `primary_failing_hop` is where loss most often starts in the outages when there are figures for them, else the window's first hop with elevated loss
- `GET /api/incidents/dossier.csv?hours=24`: The same window's outages (grouped as `GET /api/outages`, also those that started at home) as CSV, one row per outage, oldest first: `start`, `end` (ISO 8601 with the offset of the zone set in Settings, else `tz`; `end` empty while it is going on), `duration_seconds`, `down_seconds`, `drops`, `severity`, `where` (places, `; ` between), `cause`, `title` (made from the place, so no device name or address is in the file) `likely_maintenance` (`yes` or `no`), `own_restart` (empty, or how long before the outage the router or modem restarted, by the same rule) and `repeats_at` (empty, or the time and rhythm of the finding of `GET /api/repeats` one of its incidents belongs to, such as `04:52, every second day`, also when the outage stays with the provider). A cell a spreadsheet would read as a formula starts with an apostrophe. Same `hours` and `tz` parameters and sign-in rules as the dossier; rate limited (20 a minute)
- `GET /api/backup`: A consistent copy of the database as a download (`Content-Disposition: attachment; filename="pengumon-<version>-<UTC stamp>.db"`, `application/vnd.sqlite3`, not compressed): the history and the settings, never `secrets.json` or `sessions.json` (`pengumon backup` copies those too). Only for someone who may edit: a viewer gets 401 and the read token 403 (as everywhere a route needs the password). Rate limited (2 per 10 minutes) and one at a time (429 with `Retry-After: 60` while another is being made or sent); 507 when the disk has less free space than the database is large, 404 when there is no database file. Made with `VACUUM INTO` in a private `.backup-tmp` folder in the data directory and deleted when the response ends. Counted in `pengumon_db_backups_total`, `pengumon_db_backup_size_bytes` and `pengumon_db_backup_duration_seconds`; the Settings page offers it under About this install ([storage.md](storage.md#backups)).
- `GET /api/storage`: What the database costs on disk, by kind of data, for the disk table under Settings > Retention: `kinds` (the seven kinds with a retention setting, `full` for the fixed full-detail tiers and `other`), each with its `setting`, `tables`, `bytes` (tables and indexes, from SQLite's `dbstat`), `days_stored` (age of its oldest row), `per_day` (bytes a day, measured over its rows of the last 7 days, or of what is stored if less), `fixed` (the part a retention does not change: the first 30 days of a quarter-hour tier, or the whole of `full` and `other`) and `tiered`; `total_bytes`, `free_bytes` (free pages inside the file), `file_bytes`, `wal_bytes` and `disk` (`total`, `used`, `free` of the data folder's disk). Without `dbstat` (some SQLite builds) each table is rows times the average row of a sample and `estimate` is true. Only for someone who may edit (a viewer gets 401, the read token 403). Cached for a minute: `dbstat` reads every page of the file ([storage.md](storage.md#retention-by-kind-of-data)).
- `GET /api/ai-pack?scope=window&hours=24&level=full&detail=short`: The AI troubleshooting pack, one Markdown document for a chat model (`markdown`, the exact text), with `modules` (`id`, `title`, `chars`, `budget_chars`, `trimmed` per module section included) and `roles`, the "who is who" key that is never part of the text. `scope=window` takes `hours` (1 to 720; the dashboard offers 1, 24, 168 and 720), `scope=incident` takes `incident_id` (an hour on each side; 404 for an unknown id, 422 when `incident_id` and `scope` disagree). `level`: `full` (the default), `vague` or `anonymized`; `detail`: `short` (the default) or `detailed`; times in the zone set in Settings (`general.timezone`), else in `tz` (the viewer's IANA zone, `America/New_York`; the dialog sends the browser's), else at `tz_offset_minutes` (as in `/api/report`), else UTC, which the header then says; a named zone's daylight-saving changes are followed and named. Anyone who can view the dashboard may ask for any level; with viewing without the token on, that includes Full. Rate limited (6 a minute) and one build at a time (429 while another runs). Counted in `pengumon_ai_pack_exports_total`.
- `GET /api/status`: Current diagnosis, including `load_pct`
- `GET /api/themes`: Every theme, built in and custom: `{"default" (the theme id Settings sets, `default` when it names none), "effects" (Settings > Display > Animated effects), "themes": [{id, name, description, modes, tags, custom, skin, effect (the effect module's URL or null), effect_on, css (its stylesheet's URL, built-in themes with one), views (card id: the URL of the theme's drawing of that card), chart (its chart style), theme (the theme as an importable theme.json: every color per mode)}], "looks" (the page's short list, as <html data-looks>)}`. The page itself starts from `<html data-looks>`; docs/themes.md
- `GET /api/devices`: Every configured device: id, driver, host, url, model, `label` (what it is and its model, e.g. "ASUS router · RT-AX88U"; its id when no model is set), enabled, capabilities (`offers`), line technology, poll interval, `has_credentials`, `password_hold` (why a password is not used: `"enter_again"` when a save gave the device a new address, kind, certificate check or SNMP security, or removed it, and its saved password was removed; `"confirm_in_setup"` when its password from the environment or a secret file was never used at this place, and goes there once the same password is typed in Set up; else `null`), for an editor `place` (the address, kind and certificate check a password is bound to, an opaque text that Set up sends back) and `password_last_used` (while a password is held: the address it was last sent to, which Set up shows next to the new one; else `null`), and its last poll (`status`, `last_poll`, `error_kind`, `error_message`). Never a credential. A viewer or the read token gets `url` without its path and a failed poll's `error_message` in fixed words by `error_kind` (the driver's own text can name the login it tried); a device that is not set up keeps Pengumon's own message
- `GET /api/devices/{id}`: The device's latest snapshot (polled once if there is none yet); 404 for an unknown id. Its `error_message` as in the list for a viewer or the read token. A router's `uptime_s`, `cpu_temp_c` and `wan_link_mbps` are the latest read (they are read less often than every poll); `wan_link_read_at` (epoch seconds; left out when there is no link speed) says when the link speed was read (every 15 minutes by default; the live summary carries it too). A DOCSIS line's answer has `last_error_burst` when a reading of the last 24 hours counted a burst of new uncorrectable codewords (by their rate a minute): `{"at", "errors", "channels"}` (the reading's time, its new codewords, how many channels counted any; `null` when not stored); left out otherwise
- `POST /api/devices/{id}/credentials`: `{"username", "password", "place"}`: `place` is the device's `place` as `GET /api/devices?configured=true` gave it (required: 409 and nothing saved when the device has another one now, as when it was moved while the Set up dialog was open); stored in `data/secrets.json` and tested with one poll at once (also inside the minimum interval for a device that had no password) (`success`, `snapshot`, `confirmed` when the password is the same as the environment's or a secret file's, which then goes to this place instead and is not stored again; a different one for such a device is refused with 400 and nothing saved, and 5 wrong ones within an hour make it answer 429 for an hour, with `ask_current` true when a password is set: the right `current_password` in the request then lets the password through, and a wrong one is answered the same way with "The current password is not right.", and `overridden_by` when a higher-ranked source will win at the next start); same-origin only, rate limited with the other credential endpoints; a 422 never echoes the submitted values. For an SNMPv3 device, a user name over 32 bytes or a password (or privacy password) under 8 characters is refused with 400 and nothing is saved
- `POST /api/discovery`: Starts discovering the path (`{"asn_lookup": true, "snmp": false, "device_checks": true}`, all optional) and answers `{"id"}`; a second start while one runs returns the running id; rate limited. Never applies anything. What it sends where: [discovery.md](discovery.md)
- `GET /api/discovery/{id}`: A run's `state` (`running`, `done`, `failed`), `progress`, `draft` (`{"hops": [...]}`, path hops with `evidence`, `confidence`, `suggested_driver` and `status` new/same/changed/gone; empty until done) and `notes`; 404 for an unknown id or one finished over ten minutes ago
- `GET /api/notifications`: The server's alert channels, `{"channels": [{name, kind (ntfy or webhook), format, host}], "new_devices": {available (the `clients` feature is available, as `GET /api/features` says: an enabled device that lists its clients, with its password), enabled, follow_quiet_hours, details ("full" or "masked": how much of a device its alerts carry now)}}`; never a URL path, query, header or secret. `host` is `null` for a viewer or the read token (as `GET /api/settings` keeps a secret address's host from them)
- `POST /api/notifications/test`: Sends a test message through every channel now and answers `{"channels": [{name, ok, detail}]}` (`detail` is a short reason in plain words, such as `the server answered 404`, `could not connect` or `timed out`); 409 when no channel is configured; rate limited
- `GET /api/features`: Per feature (`line_load`, `line_health`, `router_system`, `clients`, `mesh`, `traffic`): `available`, `reason_kind` (`available`, `none`, `disabled`, `not_configured`), the devices that provide it, and otherwise why not (e.g. `router (asuswrt) provides wan_counters but is not configured: no password`)
- `GET /api/devices/{id}/clients`: The connected clients: `{ts, nodes, clients, summary: {online, wired, by_band, by_node}, privacy}`. Needs the `client_inventory` capability (400 otherwise, 404 for an unknown id); rate limited. What it shows of each client follows `privacy.client_details`, see "Clients and mesh" below. Each client has `traffic_hint`: the app the router counted at least 80 % of its last 24 hours' traffic as (null when none stands out, or without traffic figures), and `seen`: `null`, or its state in the table of seen devices, `{state ("new", "known" or "forgotten"), first_seen, last_seen, learned, known_at, private_address}` (epoch seconds; for `forgotten` every other field is null; the same in every privacy mode, nothing in it identifies a device). The answer has `new_devices`: `null` without the tracker, else `{new (how many rows are New), baseline ({at, count, online}: when this router's list was first read, how many devices were learned then without alerts, and how many of them were online — the rest were offline entries the router remembered; `online` is missing for a baseline taken before 1.0 or from a list that flags nobody online; or null)}`. See [clients.md](clients.md#new-devices)
- `GET /api/devices/{id}/clients/history?start_time=&end_time=`: Client counts over time (online, wired, per band, per mesh node), bucketed on the server to at most 300 points (each the mean of its bucket); defaults to the last 24 hours. Counts only, never a client
- `GET /api/devices/{id}/history?start_time=&end_time=`: The stored polls (router metrics: WAN rates, CPU, memory, clients) of a device that offers `wan_counters` or `router_system`, oldest first, padded two minutes each side; defaults to the last hour. 404 for an unknown id, 400 for a device without those capabilities. A range over 48 h is cut to its newest 48 h. Rate limited (120 a minute). Large answers are built a few at a time ([security.md](security.md#what-pengumon-reads-and-how-much))
- `GET /api/devices/{id}/history?start_time=&end_time=&bucket_seconds=&max_points=`: The same router history, bucketed on the server when `bucket_seconds` and/or `max_points` is given (the default raw answer above is unchanged otherwise): `{"bucket_seconds", "start_time", "end_time", "fields", "rows", "capacity"}`. Rows follow `fields`: bucket start (epoch s) then avg and max of WAN rx and tx Mbps, CPU %, memory % (`rx_avg`, `rx_max`, `tx_avg`, ... `mem_max`) and `clients_avg`, `clients_max`, then `temp_avg`, `temp_max` (CPU °C) and `link_min` (the lowest WAN link speed in Mb/s, 0 = no link); a figure no poll in the bucket measured is `null`; no padding. The width is at least `bucket_seconds` and wide enough for `max_points` buckets (default 400, at most 1000), rounded to 10 s or whole minutes, so any range returns about 400 rows (about 25 KB). The range is clipped to `database.line_retention_days` (180 days by default). `capacity` is `{"down_mbps", "up_mbps"}`, the line capacity in use (`null` where unknown), for a reference line. 422 for a bad parameter
- `GET /api/devices/{id}/traffic?hours=24&days=&top=&hourly=`: The router's traffic per client (its Traffic Analyzer, schema v19) over a rolling window: the last `hours` hours (1 to 9600) or, with `days` (1 to 400; `hours` is then ignored), `days` × 24 hours, ending at the newest hour the router published (at the current hour when that is more than an hour old: the hour in progress is never counted). `wan` (the hours) is left out over 7 days unless `hourly=true` asks for it, up to 90 days (the Internet use card's line). Needs a driver that offers `traffic_usage` (400 otherwise, 404 for an unknown id); rate limited (60 a minute, shared with the next route). Clients follow `privacy.client_details` as in `/clients`. See "Router traffic" below
- `GET /api/devices/{id}/traffic/span?start=&end=&top=3`: One hour or one calendar day of the router's traffic, `[start, end)` in epoch seconds (at most 26 hours; 400 otherwise): `{"start", "end", "stored" (hours of it stored), "up", "down" (`null` when none is stored), "clients" (the `top` by download, 3 by default, 1 to 50: `key`, `label`, `kind`, `vendor`, `mac` where shown, `up`, `down`), "privacy"}`; an hour belongs to the span it begins in. The Internet use card asks for the hour or day picked on its chart and lists its devices. Same device rules and client naming as `/traffic`; rate limited (120 a minute, its own bucket)
- `GET /api/devices/{id}/traffic/clients/{client}?hours=168&days=`: One client's traffic over the same rolling window as `/traffic` (`hours`, or `days` × 24 hours): its hourly series (left out over 7 days), `daily` (cells per calendar day), its apps over the window with what is not broken down by app, and its apps by day. `client` is the client's `key` (the same opaque key `/clients` and `/traffic` give it, also after a restart: its salt is kept in the database), or its MAC for a request that may see MACs. Prefer the key, as the dashboard does: request paths are written to the access log, and a key there names no device; 404 for a client with no stored traffic that is not in the client list. See "Router traffic" below
- `GET /api/devices/{id}/events?start_time=&end_time=`: The device's events, oldest first (default: the last 7 days): `{"start_time", "end_time", "events": [{"device_id", "ts", "kind", "detail", "text"}]}`. `kind` `restarted` (`detail`: `boot_at`, `previous_boot_at`, `uptime_s`) or `wan_link` (`detail`: `old`, `new` in Mb/s, 0 = no link); `text` in a few words, in the zone set in Settings ("WAN link went down (was 2.5 Gb/s)"). 404 for an unknown id
- `GET /api/devices/{id}/channels/history?start_time=&end_time=&channel_id=&direction=`: Per-channel history of a device whose access line is DOCSIS: `{"fields", "rows"}` with compact rows `[ts, direction ("d" or "u"), channel_id, power_dbmv, snr_db, uncorrectables_recent]`, oldest first (`snr_db` is `null` for upstream channels; `ts` is whole seconds). Defaults to the last 24 h, clipped to the 7 day retention; `channel_id` and `direction` (`downstream` or `upstream`) narrow it; `bucket_seconds` keeps only the newest reading of each epoch-aligned bucket (a 180-day range read whole is 330,000 rows: the page asks about 700 buckets of it). Size limit: without `bucket_seconds` a range longer than 7 days is cut to its newest 7 days; with it the buckets are widened to at most 1,000 (a width that gives fewer is kept); 60 requests a minute. About 112 KB for 24 h and 780 KB for 7 d of a 37 channel modem polled every 15 min (before gzip). 404 for an unknown id, 400 for a device without `access_line` or whose line is not DOCSIS

- `PUT /api/devices/{id}/clients/{client}/name` with `{"name": "PS5"}`: gives a client a name in Pengumon, shown instead of the router's wherever names are shown in full (`/clients`, `/traffic`, the incident inspector); `null` or `""` takes it away. `client` as in the route above. The name is trimmed and cut to 40 characters (longer is 422); curly brackets become round ones. Answers `{"key", "label", "router_label"}`. 403 to a request that may not see names (`privacy.client_details`), 404 for an unknown client, 409 past 1000 names; rate limited (30 a minute). In `/clients` and `/traffic` a client with such a name has `router_label`, the router's own name for it (null otherwise; only where names are shown)

- `POST /api/devices/{id}/clients/{client}/known` with `{"name": "Kitchen speaker"}` (the body and `name` are optional): marks the device as known, so it never alerts as new again. `client` is the device's `key` as `/clients` gives it, never a MAC (a MAC finds no device: 404). With a `name` it is also named in Pengumon (as the `PUT .../name` route above: trimmed, at most 40 characters); `null`, `""` or no name leaves its name as it is. A device in the client list with no row (one forgotten, or an offline entry never seen online) gets a known row. Answers `{"key", "seen", "label", "router_label"}`. 400 for a device without a client list, 403 for a name where names are masked (and nothing changes), 404 for an unknown device or client (or a name for a client not in the list now), 409 past 1000 names, 429 past 30 calls a minute (one bucket with the next route), 503 without the tracker. Same-origin only and the password when one is set, like every change; a viewer and the read token are refused
- `DELETE /api/devices/{id}/clients/{client}/known`: forgets a device marked known: its row is deleted (a name given in Pengumon stays) and it alerts as new the next time it joins; one that is online now is kept out until it has been offline once. Answers `{"key", "seen"}` (`seen.state` `forgotten`). 404 for an unknown client, 409 for one that is not marked known (a New device cannot be forgotten), 429 and 503 as above

## The dashboard's own routes

These routes exist for the dashboard's screens (the Settings page, the path editor, the charts' ranges). They are
described here so that contributors can read them, but they are **not promised**: their paths, parameters and fields may
change in any release, and their fields are not in the response snapshot (`tests/contracts/responses.json`). Build a
script on the other routes. The routes, as the `dashboard_only` marker in `tests/contracts/api.json` has them:

- `GET /api/settings/schema` (the settings, their types, ranges and the `feature` each needs; the form is drawn from it),
  `GET /api/settings/grafana-links`
- `POST /api/settings/preview`, `GET /api/settings/preview/{id}`, `DELETE /api/settings/preview/{id}`: the Outage rules preview
- `POST /api/path/preview`, `GET /api/path/preview/{id}`, `DELETE /api/path/preview/{id}`: the path editor's preview
- `GET /api/path/drift`, `POST /api/path/drift/dismiss`: the route check's notice
- `GET /api/themes`, `GET /api/oldest`, `GET /api/storage`, `GET /api/latency-spikes`, `GET /api/brief-losses`
- `GET /api/repeats`, `PUT /api/repeats/{repeat}/hidden`, `DELETE /api/repeats/{repeat}/hidden`: [the times that repeat](#times-that-repeat)

Every other route on this page, and the fields this page names for it, are public ([compatibility.md](compatibility.md)).

## Previewing without a device

A browser that previews the dashboard without a device (Settings > Display, [dashboard.md](dashboard.md#without-a-router-or-a-modem))
sends the cookie `pengumon_preview`: `router:absent`, `modem:absent` or `router:basic`, comma-separated, URL-encoded as the
page writes it (`pengumon/devices/preview.py`). The routes the dashboard reads answer that browser as if a device previewed
`absent` were never set up (left out of `/devices` and `/features`; 404 on its own routes; its kinds `null` in `/oldest`;
no router-measured speeds in `/speedtests` without a WAN-counting device; its events, snapshots and traffic out of the
inspector, the dossier and the AI pack; out of the live stream) and a device previewed `basic` as a UPnP router (only
`wan_counters` offered; its system, client, temperature and link figures `null`; its clients and traffic routes 400; no
events). The settings routes are not previewed. Without the cookie every answer is as described below.

## Router traffic

`GET /api/devices/{id}/traffic?hours=24&top=` answers (byte counts are integers; times epoch seconds):

```json
{
  "available": true, "reason": null, "read_at": 1794132300.0, "interval_seconds": 3600.0,
  "hours": 24, "start": 1794042000, "end": 1794128400,
  "window_end": 1794128400, "stored_at": 1794128700.0,
  "wan": [{"hour": 1794042000, "up": 257987832, "down": 2194895695}, {"hour": 1794045600, "up": null, "down": null}],
  "totals": {"up": 4512000000, "down": 211000000000},
  "clients": [{"key": "3f1c0a9b2d4e", "label": "Den console", "kind": "game", "vendor": "Example Games",
               "mac": "02:00:00:00:00:03", "up": 4000000000, "down": 198000000000,
               "apps": [{"app": "Sony PlayStation", "up": 4000000000, "down": 196000000000}],
               "traffic_hint": "Sony PlayStation"}],
  "apps": [{"app": "Sony PlayStation", "up": 4000000000, "down": 196000000000}],
  "apps_unattributed": {"up": 512000000, "down": 15000000000},
  "apps_covered": {"hours": 24, "windows": [1794128400]},
  "apps_window_end": 1794128400,
  "days": null, "daily": null,
  "privacy": "full"
}
```

- `available` / `reason`: whether the router gives these figures; `reason` says why not ("this router does not offer
  the Traffic Analyzer pages", "the router's Traffic Analyzer has no data: it may be switched off ...", "switched off
  in the device's options (traffic_usage: false)", "the device is disabled in configuration"). `read_at`: when the
  router's traffic was last stored (null before the first read since the start); `interval_seconds`: the driver's
  `traffic_interval_seconds` (null when switched off).
- `start` / `end`: the hours covered, `[start, end)`, exactly `hours` long. The window rolls back from `end`: the end
  of the newest hour stored (`window_end`) when that is within an hour of the hour in progress, else the start of the
  hour in progress. `window_end`: the end of the newest hour stored (the router publishes an hour a minute or so
  after it ends); `stored_at`: when the newest rows were stored.
- `wan`: one entry per hour of the range, oldest first, the whole WAN; `up`/`down` null for an hour not stored (not
  published yet, or Pengumon was not reading then). Left out (empty) over 7 days (168 hours): `daily` has the days.
  `totals`: the WAN's sums over the range.
- `clients`: ranked by download over the range (clients with no bytes left out; `top` keeps the first N): `key` (the
  opaque key of `/clients`), `label` (as `/clients`: the name in full, else maker and last 4 hex digits of the MAC;
  a client no longer in the client list is its MAC, or "Device" and the digits), `kind` (phone, computer, game,
  network, printer or null), `vendor`, `mac` (only when the request may see names: `privacy` "full"), `up`/`down`
  over the range, `apps` (its top 3 apps by download, over the same windows as `apps` below), `apps_unattributed`
  (what its total is above its apps: not broken down) and `traffic_hint`.
- `apps`: every client together, ranked by download; `top` keeps the first N. Names are the router's (Trend Micro)
  labels, which it cuts at about 39 characters. The router counts apps only per 24 hours, so the apps cover the same
  window as everything else by adding up the stored 24-hour windows that lie wholly inside it: newest first, each
  ending at or before the start of the one chosen before (they never overlap). `apps_covered`: `{"hours", "windows"}`,
  the end of each window used, newest first (`hours` is 24 per window; under 24 hours none lies inside, so nothing
  is broken down). `apps_window_end`: the end of the newest one (null with none). `apps_unattributed`:
  `{"up", "down"}`, the window's total (`totals`, or the client's) minus the apps' sum, each direction on its own and
  never below 0: "Not broken down by app". So the apps plus it add up to the total, in the list of every client
  together, in each client's row and in a client's answer.
- `daily` (for ranges of 48 hours or more, else null): one entry per calendar day in the zone set in Settings that
  the window touches, oldest first: `{"day", "start", "end", "up", "down", "hours", "partial", "stored"}`; `start` and
  `end` are cut at the window's edges, `hours` is the time the cell holds in the window and `partial` is true for the
  first and last day when the window cuts them (a day of 23 or 25 hours is whole). `up`/`down` are the WAN's sums over
  the hours stored in the cell (null with none), `stored` how many; the cells add up to `totals`. `days` is the
  `days` asked (null with `hours`).
- `privacy`: "full" or "masked", what this request was shown.

`GET /api/devices/{id}/traffic/clients/{client}?hours=168&days=` answers `available`, `reason`, `read_at`,
`interval_seconds` and `privacy` as above, and `client` (the client's row as in `clients` above, with
`traffic_hint` over the range), `hours`, `range_days` (the `days` asked, else null), `start`, `end` (the window of
`/traffic`), `daily` (as in `/traffic`), `series` (one entry per hour, oldest first: `{"hour", "up", "down"}`, 0 for
an hour the router has with nothing for this client, null for an hour not stored at all; empty over 7 days), `totals`
(`{"up", "down"}` over the range), `apps` (ranked by download, over the range as `/traffic` counts them),
`apps_unattributed`, `apps_covered`, `apps_window_end`, and `days`
(`[{"day": "2026-11-09", "window_end", "apps": [...top 10]}]`, oldest first: the apps of each calendar day whose
24-hour window ends at that day's end in the zone set in Settings, at or after `start`).

**Explaining a span** (`traffic.hours` in the incident inspector; the dossier's busy hours): per clock hour,
`{"hour", "available", "state", "up", "down", "clients", "text"}`. `state` "ok", "not yet available" (newer than the
newest hour stored: the router publishes it after the hour) or "no data" (older, never read); `clients` the top 3 by
download in that hour (`key`, `label`, `kind`, `vendor`, `mac` as above, `who` (the client in words), `up`, `down`,
`share` of the WAN's download); `text` e.g. "Den console (02:00:00:00:00:03) downloaded 75 GB in 08:00-09:00 (all
clients: 80 GB)", clock times in the zone set in Settings. An empty list when no traffic was ever stored. The dossier
and the AI pack name a client only by its kind and main app ("a game console (Sony PlayStation)").

## Where the routes live

One router module per feature in `src/pengumon/api/`: `targets.py`, `path.py` (the path editor's routes), `incidents.py` (list, inspect, dossier), `outages.py` (the outage list), `history.py`, `reports.py` (report, loss grid, uptime, latency spikes, AI pack), `ops.py` (info, status, health, traceroute, `/metrics`), `notifications.py` (the alert channels and the test message), `settings.py` (the Settings page; its bodies are in `settings_models.py`), `settings_preview.py` (the outage-rules preview), `themes.py` (the themes list), `devices.py`, `services.py`, `clients.py`, `discovery.py`, `speedtests.py` (the speed test), `traffic.py` (the router's traffic and device events), `live.py` (the `/ws` websocket) and `access.py` (the sign-in). `common.py` has what they share (`StateDep`, `json_response`, `device_or_404`). `api/router.py` lists every router in `ROUTERS` and mounts them; it holds no handlers (`tests/test_api_routers.py`). A new endpoint goes in its feature's module in `api/`, also for a feature that is a component (docs/architecture.md, "Where things live").

## The probe path's history, preview and route check

Added with the path editor's versions, preview and "Your path changed" notice. Each is under `/api/path`, needs the
token when one is set, and changes nothing that is live unless it says so.

- **`POST /api/path/preview`** takes `{"hops": [...]}` (a draft, as `PUT /api/path` takes it) and answers
  `{"id", "probed"}`. Every enabled hop whose address and family no live hop has is probed once a second for 30 s,
  through the app's prober (ICMP, or a TCP or HTTP attempt for a hop set to one), and nothing is recorded. A browser's new preview stops its previous one. At most two
  run at once in the app: a third gets 429 with `Retry-After: 30`. Rate limited.
- **`GET /api/path/preview/{id}`** answers `{"state": "running" | "done", "elapsed_s", "hops"}`. Each entry of `hops`
  (by hop id, only the probed ones) has `sent`, `received`, `loss_pct`, `median_ms`, `last_ms` and `kind` (`reply`,
  `timeout`, `refused` (a TCP or HTTP hop's closed port), `failed` (a TLS, HTTP 5xx, not-HTTP or not-allowed answer: Test says why), `unreachable` or `ipv6_unavailable`; a time-exceeded answer or an error counts as `unreachable`). A hop probed live by the same method at the same address is not previewed; a draft with a loopback TCP or HTTP hop, or past 8 of them, is a 400.
- **`DELETE /api/path/preview/{id}`** stops it and answers its final body. The editor sends it when it closes.
- **`GET /api/path/versions`** lists the applied paths, newest first (the last 50), each `{"revision", "applied_at",
  "hop_count", "summary"}`; `summary` says what changed (hops added, removed, renamed, a role or an address).
  Revision 1 is the import.
- **`GET /api/path/versions/{revision}`** answers `{"revision", "hops"}`, that version as a draft. Restoring it is
  applying that draft with `PUT /api/path`; a hop that comes back keeps its history. Needs the password (a viewer gets 401, the
  read token 403: it is a whole path document, as the export is).
- **`GET /api/path/events`** lists what happened to hops, oldest first: `{"at", "kind": "address_changed" | "probe_changed",
  "target_id", "old", "new", "revision"}` (`probe_changed`: `old` and `new` are the method as the editor words it, `ping` or `TCP 443`). `?target_id=` narrows it to one hop. The target history dialog marks them.
- **`GET /api/path/drift`** is the latest background route check, compared with the path applied now:
  `{"checked_at", "state", "changes", "discovery_id"}`. `state` is `same`, `changed`, `failed` or `never`. Each change
  is `{"kind": "new" | "gone" | "changed", "hop", "text"}`; only hops of your network, the line and the provider count.
  `discovery_id` opens the check's draft in the editor (`GET /api/discovery/{id}`). It clears after an Apply that
  takes the change.
- **`POST /api/path/drift/dismiss`** marks the changes shown now as seen: they are not shown or announced again while
  later checks see them.

`GET /api/path` and `POST /api/path/import` also answer `device_matches`, and `GET /api/devices` gives each device a
`label` (see the list above).

## Time zone of the report routes

`/api/report`, `/api/report/loss-grid`, `/api/uptime`, `/api/latency-spikes`, `/api/brief-losses` and `/api/repeats` put each sample in a day and an hour
of the viewer's local time. They take `tz`, an IANA zone name such as `America/New_York` (the dashboard sends the browser's), and still
accept `tz_offset_minutes` (-840 to 840) for older pages. The zone used is, in this order: the `general.timezone`
setting (unless it is UTC, the default in a container), else `tz`, else `tz_offset_minutes`, else UTC; `/api/ai-pack` follows the same order. A named zone follows
daylight-saving changes, so a day can have 23 or 25 hours; a fixed offset does not.

Each answer is kept for the rest of the minute (per route and parameters). Answers that are not kept are built two at a
time (others wait their turn, so the reads of the rest of the app always find a database connection) and count against
a rate limit of 60 a minute per client, shared by these routes (429 with `Retry-After`); a kept answer is free.

## Latency spikes

A latency or jitter problem with no loss that ends within `classifier.latency_incident_after_seconds` (Settings >
Outage rules, "Latency becomes an incident after", default 120 s; 0: an incident at once, as before 0.29) is not an
incident: it is stored as a latency spike (start, end, the incident kind it would have had, its stage, whether a busy
line explained it, the peak latency) and only counted. One that lasts longer becomes an incident that starts where the
episode started. Spikes are never alerted and are in no incident list, count, timeline or outage; they are kept as long
as the incidents (`database.incident_retention_days`). Same start and end rules as an incident: the episode began once
`classifier.consecutive_failures_for_latency_incident` rounds were slow, one healthy round does not split it, and it
ends after `classifier.consecutive_successes_for_recovery` healthy rounds. Loss turns it into a loss episode
([Brief losses](#brief-losses)).

**`GET /api/latency-spikes`** takes `hours` (1 to 87600, default 168) or `days` (1 to 3650; `days` N means 24 × N hours
and wins over `hours`), and `tz` / `tz_offset_minutes` as the report does ([Time zone of the report
routes](#time-zone-of-the-report-routes)). The window is the last that many hours ending now. Answer:

```json
{
  "window_start": 1792395200.0,
  "window_end": 1793000000.0,
  "incident_after_seconds": 120.0,
  "count": 31,
  "expected": 2,
  "by_stage": [{"stage": "isp", "count": 22}, {"stage": "router", "count": 9}],
  "days": [
    {"day": "2026-10-19", "start": 1792395200.0, "end": 1792468800.0, "partial": true, "hours": 20.4444, "count": 3},
    {"day": "2026-10-20", "start": 1792468800.0, "end": 1792555200.0, "partial": false, "hours": 24.0, "count": 5},
    "... one per day ...",
    {"day": "2026-10-26", "start": 1792987200.0, "end": 1793000000.0, "partial": true, "hours": 3.5556, "count": 1}
  ]
}
```

(`?days=7` in America/New_York: eight days, the first and last partial.)

- `count`: the spikes that started in the window, the expected ones (explained by a busy line, as an expected incident)
  left out; `expected` counts those.
- `by_stage`: `count` per stage, most first (a tie in path order): `router` (the home network), `gateway`, `line` (the
  line or the provider's first router), `isp` (the provider's network), `internet` (public servers only), `load` (a busy
  line), `unknown`. Its counts add up to `count`.
- `days`: one entry per local calendar day the window touches, oldest first, every day present (0 where none started):
  `day` (`YYYY-MM-DD`), when the cell starts and ends inside the window (epoch seconds), `partial` (the first and last
  are cut by the window unless it starts or ends at a midnight), `hours` it holds, and `count` (where the spike
  started). The counts add up to `count`.
- `incident_after_seconds`: the setting in force (what "brief" means, for the card's words).

Kept for the rest of the minute and rate limited with the report routes (60 built answers a minute per client); a new
spike bumps the `incidents_version` of the live message, which drops kept answers, so a dashboard refetches it when the
version changes. `/api/report` carries the same counts for its window (above); the rules preview's counts carry
`latency_spikes` (spikes under the current rules and under the draft).

## Brief losses

Loss or an outage that ends within `classifier.loss_incident_after_seconds` (Settings > Outage rules, "Loss becomes an
incident after", default 15 s; 0: an incident at once) is not an incident: it is stored as a brief loss and only counted
([diagnosis.md](diagnosis.md)). One that lasts longer becomes an incident that starts where the loss started, and so
does any loss on a line that keeps dropping (3 drops within 30 minutes before it). Brief losses
are never alerted and are in no incident list, count, down time or outage; they are kept as long as the incidents.

**`GET /api/brief-losses`** takes the parameters of `/api/latency-spikes` and answers in the same shape, kept, rate limited
and refreshed (`incidents_version`) the same way:

```json
{
  "window_start": 1792395200.0,
  "window_end": 1793000000.0,
  "incident_after_seconds": 15.0,
  "count": 12,
  "during_burst": 4,
  "total_seconds": 104.0,
  "by_stage": [{"stage": "line", "count": 9}, {"stage": "internet", "count": 3}],
  "days": [
    {"day": "2026-10-19", "start": 1792395200.0, "end": 1792468800.0, "partial": true, "hours": 20.4444, "count": 2,
     "during_burst": 1},
    "... one per day ..."
  ]
}
```

- `count`: every brief loss that started in the window. `during_burst`: how many of them came during an upload or download
  burst (at least 20 % of the line's capacity from 20 s before to the end); they are part of `count`. There is no
  `expected`: a burst is a likely reason, not proof.
- `total_seconds`: how long they lasted together.
- `by_stage` and `days`: as for the latency spikes (`dns` is a stage here too); each day has its own `during_burst`.

`/api/report` carries the counts for its window; the rules preview's counts carry `brief_losses`.

## Times that repeat

**`GET /api/repeats`** answers the times of day at which loss keeps coming back (how they are told from chance:
[diagnosis.md](diagnosis.md#times-that-repeat)). It takes `tz` / `tz_offset_minutes`, always looks at up to 90 days, and is kept
and rate limited with the report routes. `repeats` is empty on most installs, and holds 3 at most, the surest first:

```json
{"repeats": [{
  "id": "292-2", "time": "04:52", "every_days": 2, "rhythm": "every second day",
  "text": "a short loss while a device at home (Speaker) uploads and downloads heavily; probably not your provider.",
  "seen_text": "Seen 9 of the last 9 expected days", "seen_days": 9, "expected_days": 9,
  "first_at": 1796467920.0, "last_at": 1797850320.0, "incident_ids": [20, 21, 22], "brief_losses": 6,
  "line_busy": true, "device_state": "named",
  "device": {"key": "38a249b01bd6", "label": "Speaker", "kind": null, "upload_bytes": 30000000, "download_bytes": 300000000},
  "chance": 5e-12, "hidden": false
}]}
```

- `every_days`: 1 (every day, or most days) to 7; null without a rhythm ("on some days").
- `expected_days`: the days the loss was due (without a rhythm: every day looked at) on which Pengumon was running; `seen_days`:
  on how many it came.
- `line_busy`: whether the WAN was busy at that time when the loss came; null when no router measures it.
- `device_state`: `named`, `none` (no device stands out) or `unknown` (the router stored too little traffic to tell). `device`
  names it as `/clients` does for this request (`privacy.client_details`); the bytes are its median in that clock hour.
- `chance`: at most how likely such a finding is without a cause.
- **`PUT /api/repeats/{repeat}/hidden`** hides one by its `id`, for everyone who uses this install, until its time moves by more than
  10 minutes or its rhythm changes; **`DELETE /api/repeats/{repeat}/hidden`** shows it again. Both answer `{"hidden": [ids]}`.

## Settings

The Settings page reads these. The bodies are pydantic models in `src/pengumon/api/settings_models.py`; the list of
settings, their sections and words come from `src/pengumon/settings/registry.py`, and each setting's type, range and
default from its config section model. A key is a dotted config.yaml path (`classifier.down_loss_pct`); values are in
stored units (probe rounds, fractions, seconds) and the page converts them with the schema's `scale` and `rounds`.
Secrets (the ntfy topic and token, webhook URLs, header secrets) are never sent back: only whether each is set,
where from, and for a URL its host.

- **`GET /api/settings/schema`**: `{"sections": [{id, title, order}], "settings": [...], "lists",
  "secrets"}`. Each setting has its registry entry (`key`, `section`, `group`, `label`, `effect`, `unit`, `scale`,
  `rounds`, `live`, `env`, `advanced`, `export`, `order`, `related`, `also_in`, `choice_labels`: the words shown for
  each stored choice, `empty`: what an empty value means, `feature`: the feature of `GET /api/features` the page needs
  available to show the setting, or `null`) and, read from its field, `type`
  (number, integer, boolean, text, choice, time, timezone, layout, theme, hours: a whole number of hours shown in hours, days or weeks), `nullable`, `min`, `max`, `exclusive_min`,
  `exclusive_max`, `max_length`, `step`, `choices` and `default`. `lists` has `devices`, `services`, `webhooks`,
  `dns_probes` and `themes` (the custom themes, docs/themes.md), each with its `item_fields` and `default_items`; devices also have `drivers` (label, poll defaults,
  default user name, URL schemes, the driver's `options` as fields, `mesh_node_labels` being type `map`, and `picker`: the words
  of the "Add a device" card, or `null`). Webhook
  items have no `url`: it is the secret slot `webhook.<id>.url`. Sent with an ETag of the app version.
- **`GET /api/settings`**: `{"revision", "probing", "values", "lists", "secrets", "learned", "about", "can_edit"}`. `probing`: what the probe interval costs per round, for the page's estimate: `hops` (enabled hops), `hop_bytes_per_round` (internet traffic of one round of the hops past the gateway, both ways, framing included), `dns_lookup_bytes`, `sample_bytes` (stored bytes per probe row). `values`:
  per key `{value, stored, source: default | stored | env, pending_restart, live_failed}`; a key a variable pins
  (`PENGUMON_LOG_LEVEL`, `PENGUMON_LOG_LEVELS`, `PENGUMON_GRAFANA_URL`; set and not empty) has source `env`.
  `lists`: per list `{set, items, errors}`; `set` false means the default items. `secrets`: per slot
  `{set, source: env | secrets_file | secret_file | null, host, tag, held, last_used, sent_to}` (`tag`: URL slots, an opaque tag of the address now, which a Save sends back in `secret_shown`; `held`: a value from the environment or a secret file not sent where the settings point it, with `last_used` the address it was last sent to; `sent_to`: a header secret's webhooks; a viewer or the read token gets `host`, `tag` and `last_used` as null). `learned`: the learned line capacity
  `{down_mbps, up_mbps}`. `about` (listen address, data folder, config and database paths, whether a token is set,
  viewing without it, the OTLP host, the version) is sent only to someone who may edit. A viewer (no password,
  "Others may look") gets every value, and the lists with the dashboard's own facts (ids, names, on or off, a device's
  address, a check's host and port) but without a device's user name and driver options (they hold the mesh labels),
  a check's path, query and CA file path, a webhook's headers, the host of a secret address and the header secrets,
  and with the devices' `errors` (why a device could not be started, which can name a file) always empty.
  Each list holds at most 50 devices, 100 host app checks, 20 webhooks, 50 DNS lookups or 30 custom themes; more is
  refused with "too many". A number that is Infinity or NaN is refused (422 for the time parameters of the history
  routes, `ok: false` / 422 for settings).
- **`GET /api/settings/values`**: `{"revision", "values": {key: effective value}}`.
- **`GET /api/settings/grafana-links`**: The header's Grafana links as they are now (the page refills its menu after a Save of `display.grafana_url`).

- **`POST /api/settings/validate`** (60 a minute): a change `{values: {key: value | null}, lists: {name: [...] |
  null}}` against the current state -> `{ok, errors, warnings, summary}`. Nothing is applied. `warnings` are not
  refusals (retention under 7 days, lowering the raw retention, client details shown to anyone without a token);
  `summary` is the version line the save would write.
- **`PUT /api/settings`** (20 a minute, bucket `settings`): `{base_revision, values, lists, secrets, secret_targets?, secret_shown?, current_password?}` (`secret_targets`: header secret slot -> the webhook ids whose box it was typed in; a typed header secret goes to those and to webhooks the save adds or changes, never to every webhook that names it. `secret_shown`: URL slot -> its `tag` as `GET /api/settings` gave it; a header secret or ntfy token typed or confirmed for a webhook or ntfy address whose tag differs now, or is not sent, is refused with 409 and `errors` at that URL slot, nothing saved. The wrong-guess lock answers 429; with a password set its `errors` also hold one at `current_password`, and the right `current_password` lets the confirmation through. A given `current_password` is checked, and a wrong one counted, once, and only when the save needs it). `values[key] =
  null` resets a key (Reset), `lists[name] = null` a list, `secrets[slot] = ""` clears a slot; a secret's value goes
  only this way, never back. `?source=restore` marks the save of a version loaded with `GET /versions/{n}`,
  `?source=yaml_import` one of an Import draft (default `save`). The order: validate (422, or 400 for a key or slot a
  variable pins), write secrets.json (500, nothing saved), commit, apply live. A key or list the request touches that
  changed between `base_revision` and now answers 409 `{detail, revision, conflicts}`; untouched parts may have
  changed. Answer: `{revision, summary, applied, restart_needed, live_failed, tags}`; `live_failed` parts are saved and
  apply at the next start; `tags` is every URL slot's `tag` as this save left it, which the page sends with its next
  Save. A save (a restore, an import) that stores `access.allow_viewers` as on while it is not
  stored so needs `current_password` while a password is in force (the environment's too): 403 "Enter the current
  password..." without it, "The current password is not right." for a wrong one (a failed sign-in, as below), before
  anything is checked or saved. So does a save that adds an alert destination or points one elsewhere (a new or
  different `webhook.<id>.url` or `ntfy.url`), changes `notifications.public_url` or `display.grafana_url`, sends a header
  secret to another webhook or replaces a stored header secret or ntfy token, or gives a device that has a password a new
  URL origin, driver or certificate check: 403 with `errors: [{"where": "current_password", ...}]`, after the validation and before
  anything is saved. A stored secret is only sent where it was entered
  ([security.md](security.md#stored-secrets-go-only-where-they-were-entered)): such a device move removes its saved
  password (a warning says so), a new ntfy origin removes the token unless `ntfy.token` comes with it, and a webhook
  that names a header secret typed for another webhook or address is refused (422 at
  `secrets.webhook_header.<name>`) until the secret is sent again. A 422 never repeats what was sent.
- **`POST /api/settings/preview`** (6 a minute): `{values, days}` (`classifier.*`, `line.down_mbps` / `up_mbps` and
  `alerts.*` keys only; `days` defaults to the smaller of 7 and the retention) -> `{"id"}`. The stored samples are
  replayed with those draft rules in a separate process; nothing is changed. 422 for a key it cannot replay or a value
  out of range, 429 with `Retry-After: 30` while another replay runs. **`GET /api/settings/preview/{id}`** answers
  `{state: running | done | failed | canceled, progress, window, current, draft, recorded, changes, notes}` (the
  incident counts as recorded, as the current rules give them, and under the draft, each with `latency_spikes`, the
  brief latency episodes that stayed spikes, and `brief_losses`; polling keeps the job alive), and
  **`DELETE /api/settings/preview/{id}`** stops it. This is the Outage rules preview on the Settings page.
- **`GET /api/settings/versions`**: the kept versions (the last 50), newest first: `[{revision, applied_at, source:
  import | save | restore | yaml_import | upgrade, summary}]`; for a viewer or the read token a header secret's change reads
  "secret of a webhook header changed" (its slot name names the header). **`GET /api/settings/versions/{n}`**: `{revision, values,
  lists}`, that version as a draft against the current state (null for a value stored now and not then); 404 when it
  is no longer kept; needs the password (a viewer gets 401, the read token 403: it is the whole document, as the export is).
- **`GET /api/settings/export`**: the stored values and the set lists as YAML in config.yaml syntax. No secret: a
  webhook has no URL and its headers name their secrets. Needs the token even when viewing without it is allowed.
- **`POST /api/settings/import`** (20 a minute): YAML in the body (an export, or a whole config.yaml; the path
  import's limits: 256 KiB, depth 16, no anchors, aliases or merge keys) -> `{values, lists, notes}`, a draft.
  Nothing is applied. Bootstrap keys and `targets:` are ignored, webhook URLs and plain header values are left out,
  each with a note. One import is read at a time, this one and the path's together: 429 with `Retry-After` while
  another is being read.

Errors of the settings endpoints that change things use one shape: `{"detail", "errors": [{"where": "values.<key>" |
"lists.<name>[<i>].<field>" | "secrets.<slot>", "message"}]}`; a message never repeats the submitted value.

## Sign-in

Who can open the dashboard ([security.md](security.md#who-can-open-the-dashboard); `api/access.py`). The password and
the read token are never in an answer, except the one that set them. Every route but the GET needs the password once one
is set (the read token gets 403); the ones that change something share a limit of 10 a minute (bucket `access`).

- **`GET /api/access`**: `{"mode": "open" | "password" | "locked", "from_environment", "pending", "https",
  "read_token"}`. `locked`: secrets.json is damaged or missing (or its `access_hash` is no password hash) and a password
  was set, so nobody can sign in. `pending`: the first-run question is open. `read_token`: whether a read token exists.
- **`POST /api/access/setup`**: `{choice: "open" | "password", password?, viewers?}`, the first-run question. 409 once
  it has been answered (by anyone). With a password: `{mode, password, viewers_saved}` and a session cookie for this
  browser; `viewers` turns on `access.allow_viewers` as a settings save of its own.
- **`PUT /api/access/password`**: `{password, current_password}` (8 to 128 characters, no control characters;
  surrounding spaces are dropped) sets or changes it, in force at once: every other browser is signed out, this one gets
  a new session cookie, and the read token is removed (`read_token_removed` says whether there was one). 409 while
  `PENGUMON_ACCESS_TOKEN` sets it. **`DELETE /api/access/password`** `{current_password}` removes it, and the read
  token with it: `{"mode": "open", "read_token_removed"}`. Once a password is set on the page, both need it again in `current_password`: 403
  "Enter the current password..." without it, 403 "The current password is not right." for a wrong one, which counts as
  a failed sign-in of this address (after 5 in a minute, 429 with `Retry-After` without checking). Not asked while there
  is no password, nor by the first-run question.
- **`POST /api/access/read-token`** `{current_password}`: makes the read token, or replaces the one there was (the old
  one stops working at once, and live connections are closed): `{"read_token": "pgr_..."}`, shown this once. 409
  without a password (or with a damaged secrets.json). **`DELETE /api/access/read-token`** `{current_password}` removes
  it: `{"read_token": false}`. Both need the password in force as `current_password`, the one from
  `PENGUMON_ACCESS_TOKEN` too (403 as above): a browser left signed in cannot leave a read token behind.

Errors: `{"detail": "<sentence>"}`. A 422 never repeats the submitted value.

**The read token** (`Authorization: Bearer pgr_...`) reads what a viewer may (every GET of the API but the exports and
device credentials, `/metrics`, the live socket receive-only), whether or not viewing without the password is on, and may
POST to `/mcp` (read-only). Everything else answers 403. It is never `can_edit`: client names and addresses are masked
for it as for a viewer. **Failed sign-ins** (a wrong Bearer token, a wrong password on `/login` or as
`current_password`) are counted per address (an IPv6 address by its /64): after 5 in a minute that address's tokens are
not checked for a minute (429 with `Retry-After`; a browser that is signed in, and the read token, keep working). Past
20 failures a minute from all addresses together, addresses that have not signed in within a day are refused the same
way. `POST /login` takes the same `Origin` rule as every change (a foreign `Origin`, or `Sec-Fetch-Site: cross-site` or
`same-site`: 403, not counted), so another site's page cannot drive the count; a script sends neither header. The
client's address is the connection's: `X-Forwarded-For` is ignored unless `PENGUMON_TRUSTED_PROXIES` names the proxy
([security.md](security.md#settings)).
