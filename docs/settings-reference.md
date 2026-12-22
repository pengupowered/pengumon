# Settings reference

Every setting on the Settings page, with the `config.yaml` key it has (the key Settings > Export writes and Import reads). Defaults, ranges and choices are the ones the program enforces. **Generated** from `src/pengumon/settings/registry.py` by `scripts/settings-reference.py`; a test fails when this page is out of date, so do not edit it by hand. How the settings and `config.yaml` relate: [configuration.md](configuration.md).

Values are in the units of the file. Where the page shows another unit (minutes for a time stored in seconds, percent for a fraction), the *Notes* column says so. "Next start" means the setting is stored at once but applies after a restart; every other setting applies as soon as it is saved.

## Outage rules

| Key | Default | Allowed | What it does | Notes |
|---|---|---|---|---|
| `classifier.window_probes` | 10 | 3 to 60 | Loss, latency and jitter are measured over each hop's last probes, one a round. Latency and jitter take the middle value, so they count as high only when more than half the probes are: one stalled probe is no spike. Hop colors judge loss over it too. | unit: probes |
| `classifier.degraded_loss_pct` | 15 | 1 to 90 | Share of a stage's judged probes lost from which that stage is degraded (a warning). | unit: % |
| `classifier.down_loss_pct` | 40 | 2 to 100 | Share lost from which the stage is down: a critical outage. | unit: % |
| `classifier.consecutive_failures_for_incident` | 3 | 1 to 600 | How many probes in a row must be lost before an incident opens (one probe a round). | unit: lost probes in a row |
| `classifier.consecutive_failures_for_latency_incident` | 10 | 1 to 3600 | How many probes in a row a latency or jitter spike alone must last to count as a problem; it opens an incident once it also lasts as long as "Latency becomes an incident after". | unit: slow probes in a row |
| `classifier.loss_incident_after_seconds` | 15 | 0 to 600 | Loss or an outage that ends sooner is counted as a brief loss (per day, never alerted), not an incident; one that lasts longer becomes an incident from its start. An alert comes at most this much later. 0: an incident at once. | unit: s |
| `classifier.latency_incident_after_seconds` | 120 | 0 to 3600 | A latency or jitter problem with no loss that ends sooner is counted as a latency spike (per day, never alerted), not an incident; one that lasts longer becomes an incident from its start. 0: an incident at once. | the page shows min; the file holds seconds |
| `classifier.consecutive_successes_for_recovery` | 3 | 1 to 600 | How many healthy probes in a row end an incident. Applies to loss and latency incidents. | unit: healthy probes in a row |
| `classifier.local_latency_spike_threshold_ms` | 25 | 1 to 1000 | Median latency to the router hops above this is a local latency fault. | unit: ms |
| `classifier.gateway_latency_spike_threshold_ms` | 35 | 1 to 1000 | Median latency to the modem or gateway above this is a fault there. | unit: ms |
| `classifier.isp_latency_spike_threshold_ms` | same as internet | 1 to 1000 | Median latency to the ISP's hops above this is an ISP fault. | unit: ms |
| `classifier.public_latency_spike_threshold_ms` | 80 | 1 to 1000 | Median latency to the internet targets above this is a fault upstream. | unit: ms |
| `classifier.local_jitter_spike_threshold_ms` | 15 | 1 to 1000 | Jitter to the router hops above this is a local fault. | unit: ms |
| `classifier.gateway_jitter_spike_threshold_ms` | 20 | 1 to 1000 | Jitter to the modem or gateway above this is a fault there. | unit: ms |
| `classifier.public_jitter_spike_threshold_ms` | 45 | 1 to 1000 | Jitter to the internet targets above this is a fault upstream. | unit: ms |
| `classifier.dns_timeout_threshold_ms` | 300 | 10 to 5000 | Median DNS lookup time above which DNS counts as slow. | unit: ms |
| `incidents.group_gap_minutes` | 10 | 0 to 120 | Drops at neighboring places of the path that start within this time of the last one ending are shown as one outage. 0: every drop is its own outage. Changing it regroups the history; the incidents and "Recovery confirmed after" are not changed. | unit: min |
| `incidents.maintenance_start` | 00:00 | time, HH:MM | An outage at the provider that starts in this window is labeled likely maintenance. Only a label: the downtime counts in full. Time zone under Display. |  |
| `incidents.maintenance_end` | 06:00 | time, HH:MM | End of the window; it may cross midnight. |  |

## Alerts

| Key | Default | Allowed | What it does | Notes |
|---|---|---|---|---|
| `notifications.public_url` | no link | text | The link alerts carry back to this dashboard. |  |
| `alerts.min_severity` | warning | `warning` / `critical` | For network incidents only. With critical incidents only, a warning that turns critical is sent when it does. Host app alerts ignore this. |  |
| `alerts.delay_seconds` | 0 | 0 to 3600 | A network incident shorter than this sends nothing, not even a resolved message. | the page shows min; the file holds seconds |
| `alerts.repeat_window_seconds` | 300 | 0 to 86400 | For network incidents only: one with the same cause inside this time is not announced again. 0: every one is. Host app alerts ignore this. | the page shows min; the file holds seconds |
| `alerts.quiet_hours.enabled` | false | true or false | Alerts wait for the end of the window; what is still open then goes out once. |  |
| `alerts.quiet_hours.start` | 22:00 | time, HH:MM | Start of the window, in the time zone under Display. |  |
| `alerts.quiet_hours.end` | 07:00 | time, HH:MM | End of the window; it may cross midnight. |  |
| `alerts.quiet_hours.critical_still` | true | true or false | A critical network incident goes out at once, even in quiet hours. |  |
| `service_checks.notify_after_seconds` | 300 | 0 to 86400 | A host app must fail this long before an alert goes out, so restarts stay quiet. | the page shows min; the file holds seconds |
| `alerts.new_devices.enabled` | true | true or false | A device Pengumon has not seen before joins the network: an alert to the server channels, with its details (Settings > Privacy decides how much). The devices already here when it first read the client list are learned without alerts. | shown only with a router that offers it |
| `alerts.new_devices.follow_quiet_hours` | true | true or false | On: held until quiet hours end, then sent together in one message. Off: sent at once, even at night. | shown only with a router that offers it |

## Your line

| Key | Default | Allowed | What it does | Notes |
|---|---|---|---|---|
| `line.isp_name` | unset | text, up to 60 characters | Names the outage report for your ISP. |  |
| `line.down_mbps` | learned from traffic | at least above 0 | Your plan's speed, which the load is a share of. | unit: Mbps |
| `line.up_mbps` | learned from traffic | at least above 0 | Your plan's speed, which the load is a share of. | unit: Mbps |
| `classifier.busy_load_pct` | 60 | 10 to 100 | From this load, latency (and loss seen only at ISP hops) counts as expected, not as a fault. | unit: % |

## Speed test

| Key | Default | Allowed | What it does | Notes |
|---|---|---|---|---|
| `speedtest.enabled` | false | true or false | Measures download and upload speed on a schedule. Each test uses the data below. |  |
| `speedtest.provider` | cloudflare | `cloudflare` / `mlab` / `librespeed` | Who the test data goes to. Cloudflare sees your address and the transfer. M-Lab publishes every result, with your public IP address, as open data. Your own LibreSpeed server is the private choice. |  |
| `speedtest.librespeed_url` | not set | text | The folder that holds garbage.php and empty.php. For the official Docker image that is http://<host>/backend, not http://<host> (the bare host answers 404). Needed when the test runs against it. |  |
| `speedtest.interval_hours` | 24 | 1 to 8760 | How often a scheduled test runs: any number of hours, days or weeks, up to 365 days (a week for weekly, 30 days for about monthly). The moment is not the same for every install. A restart never adds a test. | unit: h |
| `speedtest.window_start` | any time | time, HH:MM | Scheduled tests run only between these times, in the time zone under Display. Leave both empty for any time. |  |
| `speedtest.window_end` | any time | time, HH:MM | End of the window; it may cross midnight. |  |
| `speedtest.busy_load_pct` | 20 | 1 to 100 | A scheduled test waits (10 minutes, up to 3 times) while the line's load is at or above this, then is skipped. Unknown load does not block it. | unit: % |
| `speedtest.download_mb` | 25 | `10` / `25` / `50` / `100` / `250` / `500` / `1000` | Hard limit per test; the download stops at this much data or after about 8 seconds of it. To measure a line for the full 8 seconds this needs about its speed in Mbps (1000 MB for a gigabit line). | unit: MB |
| `speedtest.upload_mb` | 10 | `5` / `10` / `25` / `50` | Hard limit per test; the upload stops at this much data or after about 8 seconds of it. | unit: MB |
| `speedtest.monthly_cap_mb` | 0 | 0 to 100000000 | Scheduled tests are skipped once this calendar month's tests have moved this much. 0 means no limit. | unit: MB |
| `speedtest.slow_alert_pct` | 0 | 0 to 100 | Alert when a test measures under this share of your plan speed. Needs the plan speed under Your line. 0: off. | unit: % |

## Devices and services

| Key | Default | Allowed | What it does | Notes |
|---|---|---|---|---|
| `service_checks.interval_seconds` | 30 | 1 to 3600 | How often each host app's health address is fetched. | unit: s |
| `service_checks.failures_for_incident` | 3 | 1 to 100 | Failed checks in a row before a host app counts as not responding. | unit: checks |

## Probing

| Key | Default | Allowed | What it does | Notes |
|---|---|---|---|---|
| `prober.interval_seconds` | 1 | `1` / `2` / `5` / `10` / `30` / `60` | How often every hop of the path is probed. A longer interval sends less traffic and stores less, but a drop shorter than about the interval can go unseen, and the rules below (counted in probes) take that much longer to act. | unit: s |
| `prober.dns_interval_seconds` | with every probe round | `1` / `2` / `5` / `10` / `30` / `60` | How often the DNS lookups run: a whole multiple of the probe interval, not shorter. A lookup that is not due in a round is not probed (it is never counted as lost). The path's hops are always probed every round. | unit: s |
| `classifier.path_trace_target` | 1.1.1.1 | text | The host traced to record the path at the start of each incident. |  |

## Retention

| Key | Default | Allowed | What it does | Notes |
|---|---|---|---|---|
| `database.latency_retention_days` | 180 | 30 to 3650 | Every hop's loss, latency and jitter in 15-minute steps, for the charts, uptime strips and reports of long ranges. Older data is deleted at the next hourly cleanup. | unit: days |
| `database.router_retention_days` | 180 | 30 to 3650 | The router's load, speeds and client counts in 15-minute steps. Older data is deleted at the next hourly cleanup. | unit: days |
| `database.mesh_retention_days` | 180 | 30 to 3650 | How many clients each mesh node served, in 15-minute steps. Older data is deleted at the next hourly cleanup. | unit: days |
| `database.line_retention_days` | 180 | 30 to 3650 | The modem's per-channel signal readings, as they were read. Older data is deleted at the next hourly cleanup. | unit: days |
| `database.traffic_retention_days` | 180 | 30 to 1000 | Which clients and apps used the internet, per hour and per day, as the router counted them. Older data is deleted at the next hourly cleanup. | unit: days |
| `database.speedtest_retention_days` | 180 | 30 to 3650 | Speed test results (never under 32 days: the monthly data cap sums them) and the router's restarts and WAN link changes. Older data is deleted at the next hourly cleanup. | unit: days |
| `database.incident_retention_days` | 180 | 0 to 36500 | Resolved incidents and the evidence kept with each. 0: keep them forever. An incident that is still open is never deleted. Older ones are deleted at the next hourly cleanup. | unit: days |

## Sign-in

| Key | Default | Allowed | What it does | Notes |
|---|---|---|---|---|
| `access.allow_viewers` | false | true or false | While a password is set: people without it see the dashboard, read only. Off: they get the sign-in page. No effect without a password. | `PENGUMON_VIEW_WITHOUT_TOKEN` overrides it |
| `mcp.enabled` | false | true or false | Opens /mcp, a read-only endpoint an AI assistant can ask about the network (status, incidents, reports). It needs the dashboard password or, better, a read token (Settings > Sign-in), and changes nothing. |  |
| `mcp.real_names` | true | true or false | On: the AI assistant sees your devices and hops by the names, host names and home addresses the dashboard shows you, so its answers can name them. Off: they are replaced by role words ("the router", "a game console (Sony)") and home addresses are hidden. Connected devices' names follow "Show connected clients' names and addresses" either way. Passwords and secrets are never shown. What the assistant sees goes to the company that runs it. |  |

## Privacy

| Key | Default | Allowed | What it does | Notes |
|---|---|---|---|---|
| `privacy.client_details` | token | `token` / `full` / `masked` | Signed-in viewers only: to people signed in with the password (to no one while no password is set). Always: to everyone who can open the page. Never: a client shows as its maker and the last 4 characters of its hardware address. |  |

## Discovery

| Key | Default | Allowed | What it does | Notes |
|---|---|---|---|---|
| `discovery.background` | true | true or false | Rerun discovery once a day and after an incident ends, and report route changes. |  |
| `discovery.asn_lookup` | false | true or false | Background runs send the public hop addresses to Team Cymru to name their operators. |  |
| `discovery.daily_check_time` | a random minute, picked at each start | time, HH:MM | In the time zone under Display. |  |

## Display

| Key | Default | Allowed | What it does | Notes |
|---|---|---|---|---|
| `general.timezone` | the server's own zone (`TZ`, else /etc/localtime, else UTC) | time zone name | Quiet hours and the daily route check follow this clock. The reports count their days and hours in it too, unless it is UTC: then each browser uses its own zone. |  |
| `display.theme` | default | theme | The colors and look every browser starts with. A browser's own choice in the header's theme menu wins. |  |
| `display.effects` | true | true or false | Themes that have one show a slow animation, such as falling characters. It stops while the tab is hidden and when the system asks for reduced motion; a browser can turn it off in the header's theme menu. |  |
| `display.default_latency_range` | live | `live` / `15m` / `1h` / `24h` / `7d` / `30d` | The range the latency chart shows first. A browser's own choice still wins. |  |
| `dashboard.order` | empty | layout | The panel order a browser starts with; a browser's own Layout choice wins. |  |
| `dashboard.hidden` | empty | layout | The panels a browser starts without; a browser's own Layout choice wins. |  |
| `dashboard.colors` | empty | layout | The colors each card starts with; a browser's own Layout choice wins. |  |
| `display.grafana_url` | no links | text | Adds Dashboard, Logs and Traces links to the page header, at once. | `PENGUMON_GRAFANA_URL` overrides it |

## Advanced

| Key | Default | Allowed | What it does | Notes |
|---|---|---|---|---|
| `prober.hop_status.down_loss_fraction` | 0.4 | 0 to 1 | Share of a hop's judged probes lost above which its dot turns red. | the page shows %; the file holds a fraction (0.6 is 60 %) |
| `prober.hop_status.degraded_loss_fraction` | 0.1 | 0 to 1 | Share lost above which a hop's dot turns amber. | the page shows %; the file holds a fraction (0.6 is 60 %) |
| `prober.hop_status.local_latency_ms` | 20 | 0 to 10000 | A router hop turns amber above this. | unit: ms |
| `prober.hop_status.local_jitter_ms` | 10 | 0 to 10000 | A router hop turns amber above this. | unit: ms |
| `prober.hop_status.gateway_latency_ms` | 30 | 0 to 10000 | A modem or gateway hop turns amber above this. | unit: ms |
| `prober.hop_status.gateway_jitter_ms` | 15 | 0 to 10000 | A modem or gateway hop turns amber above this. | unit: ms |
| `prober.hop_status.public_latency_ms` | 60 | 0 to 10000 | An internet target turns amber above this (a hop's own "warn above" wins). | unit: ms |
| `prober.hop_status.public_jitter_ms` | 25 | 0 to 10000 | An internet target turns amber above this. | unit: ms |
| `prober.hop_status.dns_latency_ms` | 100 | 0 to 10000 | A DNS lookup turns amber above this. | unit: ms |
| `prober.hop_status.dns_jitter_ms` | 40 | 0 to 10000 | A DNS lookup turns amber above this. | unit: ms |
| `classifier.dns_degraded_loss_pct` | 25 | 1 to 100 | Share of DNS lookups lost from which DNS counts as degraded. | unit: % |
| `classifier.dns_cooldown_seconds` | 90 | 0 to 3600 | After any upstream trouble, DNS faults count only once this time has passed. | unit: s |
| `prober.timeout_seconds` | 1 | 0.2 to 1 | A ping without an answer in this time counts as lost. At most one probe round. | unit: s |
| `prober.dns_timeout_seconds` | the ping timeout | 0.2 to 5 | A lookup without an answer in this time counts as lost. | unit: s |
| `uptime.outage_dead_minutes` | 2 | 1 to 60 | Minutes with every probe lost that make an uptime-strip block an outage. | unit: min |
| `uptime.degraded_loss_pct` | 1 | 0.1 to 50 | Loss in a block from which its strip block is degraded (so is one dead minute). | unit: % |
| `reports.material_loss_points` | 0.5 | 0.1 to 20 | Percentage points of loss above the hops before it; the report and dossier blame such a hop. | unit: points |
| `line_signal.ds_power_warning_abs_dbmv` | 8 | 1 to 20 | Downstream channel power outside this band warns. | unit: dBmV |
| `line_signal.ds_snr_warning_db` | 33 | 10 to 50 | Signal-to-noise below this warns. | unit: dB |
| `line_signal.ds_snr_critical_db` | 30 | 10 to 50 | Signal-to-noise below this is critical. | unit: dB |
| `line_signal.us_power_warning_dbmv` | 49 | 20 to 70 | The modem shouting this loud warns. | unit: dBmV |
| `line_signal.us_power_critical_dbmv` | 51 | 20 to 70 | Upstream power above this is critical. | unit: dBmV |
| `line_signal.us_power_low_warning_dbmv` | 38 | 20 to 70 | Upstream power below this warns. | unit: dBmV |
| `line_signal.us_power_low_critical_dbmv` | 35 | 20 to 70 | Upstream power below this is critical. | unit: dBmV |
| `line_signal.uncorrectable_ratio_warning` | 1e-06 | above 0 to 0.1 | Codewords lost after error correction, out of every million received, from which the line warns. | the page shows per million; the file holds a ratio (0.000001 is 1 per million) |
| `line_signal.uncorrectable_ratio_critical` | 0.0001 | above 0 to 0.1 | Codewords lost out of every million received from which the line is critical. | the page shows per million; the file holds a ratio (0.000001 is 1 per million) |
| `line_signal.uncorrectable_warning_per_minute` | 60 | 1 to 100000 | Without codeword counts: new uncorrectable codewords a minute from which the line warns. | unit: codewords/min |
| `line_signal.uncorrectable_critical_per_minute` | 500 | 1 to 100000 | Without codeword counts: a minute rate above which the line is critical. | unit: codewords/min |
| `router_levels.cpu_warning_pct` | 90 | 10 to 100 | The router's CPU gauge warns above this. | unit: % |
| `router_levels.mem_warning_pct` | 85 | 10 to 100 | Many routers use most of their memory as cache. | unit: % |
| `router_levels.mem_critical_pct` | 95 | 10 to 100 | Out-of-memory risk. | unit: % |
| `router_levels.wan_critical_pct` | 95 | 10 to 100 | A line this full is saturated. Must be above the busy line level. | unit: % |
| `database.retention_days` | 7 | 1 to 90 | 1-second probe samples and the router, mesh and line readings as they were read, which every chart of up to 7 days draws. Line-capacity learning and the rules preview need 7 days. At least 1 day: an incident's evidence is written about 16 minutes after it. Older ones are deleted at the next hourly cleanup. | unit: days |
| `database.slot_retention_days` | 7 | 1 to 90 | The latency chart's 10-second buckets, up to a day wide. At least as long as the raw samples, at most as long as the per-minute history. Older ones are deleted at the next hourly cleanup. | unit: days |
| `database.rollup_retention_days` | 30 | 30 to 1000 | Per-minute detail of the probes and the router, which every chart of up to 30 days draws. At least 30 days; raising it keeps minute detail longer, at about 0.1 MB a day per probed hop (Settings > Retention shows what yours costs). Older ones are deleted at the next hourly cleanup. | unit: days |
| `server.log_level` | info | `debug` / `info` / `warning` / `error` / `critical` | How much Pengumon writes to its log. | `PENGUMON_LOG_LEVEL` overrides it |
| `server.log_levels` | unset | text | For experts debugging one part, e.g. pengumon.devices=debug,uvicorn.access=info. | `PENGUMON_LOG_LEVELS` overrides it |

## Lists

These five settings are lists of items, edited on the Settings page, exported in the same file. Each item has the fields of its model; the page and [api.md](api.md) show them.

| Key | Page section | Holds | At most |
|---|---|---|---|
| `devices` | Devices and services | Devices | 50 |
| `service_checks.services` | Devices and services | Host app checks | 100 |
| `notifications.webhooks` | Alerts | Webhooks | 20 |
| `dns_probes` | Probing | DNS lookups | 50 |
| `display.themes` | Display | Custom themes |  |

## Keys that are not on the Settings page

| Key | Why |
|---|---|
| `server.host` | bootstrap: the listen address is needed before the database opens (PENGUMON_HOST) |
| `server.port` | bootstrap: needed before the database opens (PENGUMON_PORT) |
| `database.db_path` | bootstrap: where the settings themselves are stored |
| `prober.ping_count_per_probe` | does nothing; the one-time import drops it |
| `targets` | the probe path has its own store and editor (engine/path.py) |

## Secrets

Secrets never go in the settings or in `config.yaml`. They are entered on the Settings page and kept in `secrets.json` in the data directory.

| Secret | What it is | Environment override |
|---|---|---|
| `ntfy.url` | ntfy topic address | `PENGUMON_NOTIFY_URL` |
| `ntfy.token` | ntfy access token | `PENGUMON_NOTIFY_TOKEN` |
| `webhook.{id}.url` | Webhook address |  |
| `webhook_header.{name}` | Webhook header secret |  |

