# 📊 How Outage Root-Cause Diagnosis Works

Pengumon concurrently probes multiple network stages every probe round (every second by default) and classifies conditions in real-time:

- **All Nominal**
  - Local Mesh (`192.168.1.1`): 🟢 < 2ms
  - Gateway (`192.168.100.1`): 🟢 < 2ms
  - Public Anycast (`1.1.1.1` / `8.8.8.8`): 🟢 < 20ms
  - DNS Query (`google.com`): 🟢 < 25ms
  - Diagnosed Root Cause: **Healthy**
- **Mesh / Wi-Fi Drop**
  - Local Mesh (`192.168.1.1`): 🔴 **Packet loss / high ping**
  - Gateway (`192.168.100.1`): 🔴 Loss
  - Public Anycast (`1.1.1.1` / `8.8.8.8`): 🔴 Loss
  - DNS Query (`google.com`): 🔴 Fails
  - Diagnosed Root Cause: **Local Wi-Fi / Mesh Drop**
- **Gateway Not Answering**
  - Local Mesh (`192.168.1.1`): 🟢 < 2ms
  - Gateway (`192.168.100.1`): 🔴 **High loss / spike**
  - Public Anycast (`1.1.1.1` / `8.8.8.8`): 🔴 Loss
  - DNS Query (`google.com`): 🔴 Fails
  - Diagnosed Root Cause: **the gateway itself** (or the link from the router to it), not the line
- **Line or First Provider Router**
  - Local Mesh (`192.168.1.1`): 🟢 < 2ms
  - Gateway (`192.168.100.1`): 🟢 < 2ms
  - ISP hop 1 (the provider's first router): 🔴 **Packet loss / Timeout**
  - Public Anycast (`1.1.1.1` / `8.8.8.8`): 🔴 **Packet loss / Timeout**
  - DNS Query (`google.com`): 🔴 Fails
  - Diagnosed Root Cause: **the line or the provider's first router** (for a cable modem: the coax line or the CMTS)
- **DNS Resolver Outage**
  - Local Mesh (`192.168.1.1`): 🟢 < 2ms
  - Gateway (`192.168.100.1`): 🟢 < 2ms
  - Public Anycast (`1.1.1.1` / `8.8.8.8`): 🟢 < 20ms
  - DNS Query (`google.com`): 🔴 **Timeout (above the Slow DNS level, 300 ms by default)**
  - Diagnosed Root Cause: **DNS Resolver Outage**

## How to read an incident

The status pill says what the classifier decided, in a word: **Healthy**, **Degraded**, **Down** or **Busy** (a line
load explains the delay, so it is expected and no incident opens; see Load-aware classification below). Loss from the
degraded level (15 % by default) or the down level (40 %) is what moves a stage there (The levels, below). An incident
has a **cause**, worded as a hypothesis, and a stable machine-readable **kind**; both place it in one category (router,
gateway, line, ISP, internet, DNS, load, service), the groups the incident timeline, the reliability report and the
dossier use. Open an incident in the list to get its inspector: the probes around it, stage by stage (a closed incident keeps its own copy of them, [storage.md](storage.md#incident-evidence-schema-v22)). The scenarios
and the placement rules follow; the panels are described in [dashboard.md](dashboard.md).

## Outages

One provider event is often several incidents: the line drops, comes back for a few minutes (longer than "Recovery
confirmed after", so the incident ends), and drops again. An **outage** joins such drops. Incidents stay the raw record,
unchanged, and "Recovery confirmed after" is not changed; an outage is computed on every read from the incidents and two
settings (`incidents:`, Settings, Outage rules, group Outages), so changing them regroups the whole history.

- **Which incidents.** Network incidents that are not `expected` or minor (Part of the internet fails, below) and whose cause category is a place of the path: router,
  gateway, line, isp, internet, or dns. Load, unknown and host-app incidents are never grouped: each stands alone and has
  no outage.
- **Neighbors.** The path is router, gateway, line, isp, internet. Two places are linked when they are neighbors (router
  and gateway, gateway and line, ...); dns is linked to line, isp, internet and dns. A router drop does not join a line
  or provider outage; it is its own.
- **Joining.** In start order, an incident joins the current outage when it starts no later than
  `incidents.group_gap_minutes` (10 by default) after the outage's latest end (a drop still open ends "now") and its place
  is linked to the place of at least one drop in it. Otherwise it starts a new outage. A gap of 0 turns grouping off:
  every drop is an outage of one, and alerts behave as before.
- **Figures.** `drops`, `critical_drops`, the highest severity, the places in path order, the `title` and cause of the
  longest critical drop (the longest drop when none was critical); `down_seconds` is the time of the critical drops with overlaps counted once, `affected_seconds`
  all drops, `duration_seconds` the first start to the last end. An outage that ended less than the gap ago is
  **settling**: another drop may still join it.
- **Likely maintenance.** An outage that begins from `incidents.maintenance_start` up to, but not at, `maintenance_end`
  (default 00:00 to 06:00, on the clock of `general.timezone`, may cross midnight) and whose drops are all at the line or the
  provider's network (line, isp) is labeled *likely maintenance*. It is only a label, a guess from the hour: it hides,
  shortens or discounts nothing, and the downtime counts in full. Empty window: never.

The Incidents card shows an outage of 2 or more drops as one row that opens to its drops ([dashboard.md](dashboard.md)).
The API is `GET /api/outages` and `outage_id` on `GET /api/incidents` ([api.md](api.md)); the reliability report, the ISP
dossier, the AI pack and the MCP `incidents` tool count outages beside the incidents; alerts are sent per outage
([webhooks.md](webhooks.md)).

## Call quality

The Reliability card, `GET /api/report` and the MCP `report` tool say "Good for calls 99.6% of the time". It is an
**estimate for voice calls**, not a measurement of one: Pengumon pings public servers, it does not carry a call to the
person you talk to.

The method is the simplified **E-model** of [ITU-T G.107](https://www.itu.int/rec/T-REC-G.107), which turns delay and loss
into a rating R, and R into a mean opinion score (MOS, G.107 Annex B; 1 is bad, 4.4 the best this model gives).

- One-way delay `d` = round trip / 2 + 2 × jitter (the jitter buffer) + 20 ms (the codec's packet).
- `R = 93.2 − 0.024 d − 0.11 (d − 177.3, if positive) − 95 Ppl / (Ppl + 25.1)`. `Ppl` is the loss in percent. The delay
  term is Cole and Rosenbluth's (2001) simplification; the loss term is G.107's for the G.711 codec with loss concealment
  ([G.113](https://www.itu.int/rec/T-REC-G.113)), taking loss as random, not in bursts.
- A minute is **good** with R of 70 or more; below that G.109 counts many users as dissatisfied.

What is read: the public servers of the Internet stage (IPv4 ones where there are any; HTTP checks only when there is
nothing else; not the hops that ignore ping). With three or more, the highest and lowest figure of each minute are left
out, so one silent server does not make a call bad; with two, the better one counts. Time older than the per-minute
history is rated per quarter hour, which is coarser. Time without probes (Pengumon off) is left out: it is neither good
nor bad, and the card says so when much of the range was not measured. Video calls need more than this says.

## Where a fault is placed

The gateway hop (shown as **Gateway**) is the gateway or modem answering on its home-side (LAN) address. Those pings
reach it through the router and never use the provider's line, so:

- **Loss starting at the gateway** while the router answers is the gateway itself (restarting, overloaded, its
  firmware or power) or the link from the router to it. Cause code `gateway_unreachable` (kinds `gateway_down`,
  `gateway_loss`), cause category `gateway`. If the provider supplied the gateway it is still the provider's equipment,
  but an equipment fault, not a line or signal one; a line fault shows here only when it made the gateway restart.
  Not while the internet answers: when the public targets (the provider's hops, without public targets) lose under the
  degraded level and under half of what the gateway loses, the traffic passes, so the gateway is up and only ignores or
  rate-limits its probes (a modem's management address, a box in bridge mode, a gateway off the traced path). That is
  no fault and opens no incident; Path health shows the hop as "Ignores ping". With nothing probed beyond the gateway
  there is no such evidence, and its loss is its fault as before.
- **Loss starting at the provider's first hop** (ISP hop 1) while the gateway answers is the access line (cable, fiber
  or DSL) or the provider's first router. Cause code `access_line_drop` (kinds `isp_outage`, `isp_loss`), category
  `line`. The description words the line for its technology (`pengumon.lines`: coax and the CMTS for a DOCSIS modem).
  Line errors at the same time (bursts of uncorrectable codewords, signal out of range) point to the line itself: the
  incident inspector and the AI pack say so, the dossier asks for a line check.
- **Loss only past the first hop** (it answers, the internet does not) is the provider's network beyond it: cause code
  `internet_backbone_transit_loss` (an `isp_outage` worded as peering or backbone, and `backbone_loss`), category `isp`.
  Latency across the upstream routes (`upstream_latency`) keeps `access_line_drop`, and its category is `isp`.
- **Without a gateway target** nothing shows the gateway answering, so loss at the ISP hops names the gateway among the
  possible causes. **Without a provider hop** an internet outage past the gateway is `access_line_drop`, worded "Line or
  Provider Outage": the line cannot be told apart from the provider's network.

Loss at one ISP hop that does not carry on (below) and the load rules are unchanged by this placement.

## The cause is judged again at the end

The first verdict is made after three faulty rounds, when little is known. A gateway that restarts can lose its first probes a
moment after the servers beyond it, and the incident then opens as the line's. So when an incident ends, its cause is judged
again, by one principle: **what failed first is the cause. What fails later is a consequence, or somebody's attempt to repair
it.** Only the first minute of the episode is read (or the first 10 probe rounds, when that is longer):

- **Toward home:** the router or the gateway is the cause when it went down together with everything beyond it, that is at most
  24 seconds later. (In three recorded restarts of a modem the line was gone 12, 14 and 20 seconds before the modem's home side
  was.) A modem or router that goes silent later, because someone switched it off and on during an outage of the line, does not
  become the cause. Loss below the down level: the first stage that lost at least 60 % of what the worst stage beyond it lost.
- **Outward:** only when the stage it was placed at lost less than the degraded level, and never from a router or gateway that
  was down itself. A line that needs minutes to come back after a modem restart is part of the restart.
- **An outage that begins after that first minute,** with only light loss before it, keeps its first verdict.
- **Otherwise the first verdict stays**, also when it is a tie.

What changes is `kind`, `cause_code`, title, description (it says "Judged again at the end, by what failed first.") and
`affected_targets`. The severity stays the highest one reached. A latency incident keeps its cause, a DNS incident can move to
the path but never the other way, and stored incidents from before are not touched. The start alert names the first cause, the
"resolved" alert the final one. The counts are kept in memory: after a crash the incident is closed with the verdict it had.

## Part of the internet fails

The public servers (the targets with the role Internet) are judged one by one, IPv4 and IPv6 apart. The line, the provider or
the whole internet is blamed only when **most of them** fail.

- **Most of them.** The loss of the public servers is the share of all their probes that got lost, but never more than what more
  than half of the servers lose. Every level (degraded, down, and the comparisons in the rules above and below) reads that
  figure. The limit is for servers that clearly differ. When they all have been losing probes in the last minute, it is one
  loss that hits them unevenly by chance, and the share of all their probes counts as it is. With exactly one public server there is nothing to compare it with, and its loss
  counts as the internet's.
- **Exactly half of them** (one of two, two of four) is not most. But when a provider hop that normally answers is dead at the
  same time, it is the line's or the provider's fault. A hop that ignores ping is no evidence.
- **IPv4 stands for the line** when IPv4 servers are configured: only they and the IPv4 provider hops are judged as the line.
  With IPv6 servers only, IPv6 is the line. With no public server the IPv4 provider hops count, or the IPv6 ones when there are
  no others. A single IPv4 server beside IPv6 ones that falls silent alone, while an IPv4 provider hop and the IPv6 servers
  answer, is that server's trouble.
- **One server, or a few, not answering** (at the down level, 40 %) while the others answer is kind `server_outage`, titled
  by the server's name ("Quad9 Not Answering").
- **IPv6 failing while IPv4 works** (more than half of the IPv6 servers at the degraded level, or the only one) is kind
  `ipv6_outage`. One silent IPv6 server among several is `server_outage`.

Both are **minor incidents**: cause code `target_specific_outage`, category `internet`, severity `warning`, status
`degraded` and never `down`. They are in the incident list (`minor: true`), but they are no down time, belong to no outage, and
send no alert. The reliability report and the dossier count them on their own (`excluded_minor`).

A minor incident never hides a real one. Real faults are counted, timed and opened as if the minor one were not there; when a
real incident opens, a minor one still open ends. While a real fault is seen, open or waiting, and until the judged window
holds none of its probes, no minor incident starts.

A DNS lookup sent to a public server that is itself losing probes says nothing about DNS, so it is left out while another
lookup can be judged.

## How causes are grouped

The categories (`router`, `gateway`, `line`, `isp`, `internet`, `dns`, `load`, `service`, `unknown`) are what the
incident timeline's lanes, the reliability report's downtime by cause, the dossier and the AI pack group by. They come
from the incident's `kind` where it says enough, else from its cause code, so stored incidents keep their codes and are
placed again when read: an older gateway incident (`double_nat_congestion`) is in the `gateway` lane, and an older
`isp_outage` recorded as `access_line_drop` whose description says the public internet timed out while the ISP hop
answered is read as `isp`.
## The levels (Settings, Outage rules)

Each level below is a setting (`classifier.*`); the defaults are what the classifier always used. A change applies
from the next probe round and never relabels stored incidents.

- **The window** ("Judge each hop by its last", `window_probes`, 10 probes; 3 to 60, counted in probes, with
  the time they mean at the probe interval shown beside it): every level below is judged over each target's last N probes. **Loss** is the share of them lost.
  **Latency** is the median of the role's answered probes in the window (of an even count the lower middle value),
  and **jitter** the median change from one answered probe to the next, per target, averaged over the role's targets.
  So a role counts as slow only when more than half of its probes are slow, and as jittery only when more than half of
  the changes are large: one stalled probe (a round in which everything past the modem answers after about a second)
  is no spike and opens no incident. With the defaults, latency must be high in 6 of the last 10 probes for 10 rounds
  in a row (about 15 s of trouble) before a latency episode starts, and it becomes an incident only if it lasts 2 minutes
  (below). Earlier versions averaged latency and jitter, and
  one such probe lifted the averages over the levels for exactly the 10 rounds it stayed in the window: a 9-second
  "ISP Latency Spikes / Jitter" incident.
- **Loss of a role** (the window's probes of its targets): degraded from `degraded_loss_pct` (15 %), down from
  `down_loss_pct` (40 %). DNS lookups are degraded from `dns_degraded_loss_pct` (25 %) and down from the same
  down level.
- **DNS cooldown:** after trouble upstream of the home network (loss at the gateway, ISP hops or public targets,
  or slow public targets), DNS faults are not judged for `dns_cooldown_seconds` (90 s), so a line blip is not
  reported as a DNS outage.
- **Latency and jitter** per role: `local_*`, `gateway_*` and `public_*_spike_threshold_ms`. The ISP hops have
  `isp_latency_spike_threshold_ms`; empty, they use the internet's level (80 ms).
- **When incidents start and end** (counted in probe rounds, 1 s each at the default interval; Settings > Probing > Probe
  every changes the time a round takes, not these counts): a loss incident opens after
  `consecutive_failures_for_incident` faulty rounds (3) and is an incident only once it has lasted ("Brief loss" below),
  a latency-only episode starts after
  `consecutive_failures_for_latency_incident` (10) and is an incident only by the next rule, and either ends after `consecutive_successes_for_recovery`
  healthy rounds in a row (3). The end time is the last faulty round.
- **Brief loss is counted, not listed** ("Loss becomes an incident after", `loss_incident_after_seconds`, 15 s; 0: an
  incident at once, as before): loss or an outage at any stage that met the start rule becomes an incident only once it
  has lasted this long, measured from its first faulty round, and then starts there, with the worst diagnosis of the
  wait. One that ends sooner is stored as a **brief loss**: counted per day and by stage (Reliability report, dossier, AI
  pack, MCP `incidents`), never alerted, and in no incident list, count, down time or outage. So an alert about a real
  outage comes at most this much later. Good to know:
  - An episode is a little longer than the lost probes themselves, because the last ones stay in the judged window for some
    rounds. With the defaults, 15 s of episode are up to about 8 lost probes in a row.
  - **A line that keeps dropping does not get away with it.** When 3 drops ended in the 30 minutes before a loss began, that
    loss is an incident at once (after the usual 3 faulty rounds), however short it is. The incidents join into one outage
    with one alert. The wait stays off while the drops go on, and is back once the line has been quiet. A brief loss that is a
    minor fault (one server, IPv6 only) does not count as a drop; one during a traffic burst does. A line that drops less
    often than every 10 minutes stays under this rule: count its brief losses per day.
  - The drops are remembered in memory only. After a restart of Pengumon the count begins at 0, so the first 3 drops are
    brief losses again. The Outage rules preview works the same way from the start of its window.
  - Each brief loss keeps the highest load of the line from 20 s before it to its end. From 20 % of the capacity it is
    marked as during an upload or download burst (`burst`): a likely reason, for example the automatic speed test of a mesh
    router. It uses single router readings, so it sees bursts that are too short for the busy-line rule below.
  - Slowness before the loss: if the loss lasts, the incident starts where the slowness did; if not, only the loss is
    counted, once. DNS outages wait too. Incidents stored before this rule stay as they were recorded.
- **Brief latency is a spike, not an incident** ("Latency becomes an incident after", `latency_incident_after_seconds`,
  120 s, shown in minutes; 0: at once, as before 0.29): a latency or jitter episode with no loss that met the start rule
  becomes an incident only once it has lasted this long, measured from its first slow round, and then starts there.
  One that ends sooner (by the end rule above, so one healthy round does not split it) is stored as a **latency spike**:
  counted per day and by stage (Incidents card, Reliability report, dossier, AI pack, MCP `incidents`), never alerted,
  and in no incident list, count, timeline or outage. Loss while it waits makes it a loss episode, which has
  its own shorter wait (above); it is never both. Slow DNS is not a latency spike: it
  opens as before. The live latency chart, Path health and the status show slowness at once, as before. A spike is
  kept as long as the incidents; one still waiting when the app stops or measuring stops is stored as a spike ending at
  its last slow round. The stored history was converted once (latency incidents under 2 minutes without a lost probe,
  [storage.md](storage.md#latency-spikes-schema-v24)). DNS lookups that run less often than the round
  (`dns_interval_seconds`) are counted in lookups: the rounds between them neither add to a DNS fault nor end it.
- **Times that repeat** are found from the stored losses, not judged live: [below](#times-that-repeat).
- **Internal, not settings:** DNS is judged only while every lower layer loses under 10 %; an ISP outage names the
  ISP hop from 30 % ISP-hop loss, otherwise peering; a sample over 150 ms makes its target an affected one.

A hop the owner probes by TCP is judged exactly like a ping hop (a handshake is one round trip). A hop probed by an
HTTP request has the role Other: the time to the server's answer is not a round trip, so it is charted but never judged
as a stage, and only a failed request (not a slow one) makes it an affected target.

### Times that repeat

Loss that keeps coming back within a few minutes of the same time of day has a schedule behind it, and often one at home: a
speaker's or mesh router's own speed test, a backup, a camera's upload. Pengumon looks for such times in the incidents with loss
and the brief losses of the last 14, 30 and 90 days, on your clock, so a change to daylight saving does not hide them. Expected
incidents, minor ones, service checks and losses during Pengumon's own speed tests are left out.

- **It must not be chance.** A time counts only with losses on 4 days or more, all within 2 or 6 minutes, and only when chance would
  give that many less than once in 1,000 searches, every time and window tried counted. Chance is worked out per day from the
  highest of three rates: that day's own losses over the day, its losses within an hour of the time, and all days' losses within
  two hours of it. So a bad day, a flapping line or a bad evening hour is not a time that repeats. On real history with the times
  shuffled (4 ways, 32,000 runs), it found nothing.
- **The rhythm** is every N days (2 to 7), every day, or most days; without one the text says "on some days". "Seen 8 of the last
  21 expected days" counts the days it was due and Pengumon was running.
- **Over:** when it has been missing longer than chance explains, it is no longer shown.
- **The device** is named only when your router counts traffic per device, and one device's traffic in that clock hour is large
  (20 MB), at least 5 times that of the other days, and at least 3 times that of the next device that stands out. A burst on the
  line at that very time supports it. Else the text says that no device stands out, or that the cause is not known. The match in
  time makes it likely, not certain: to be sure, stop the device's job for some days.

A hop's own "warn above" level in the path editor (`warn_latency_ms`) changes only that hop's color on the
dashboard; the incident rules above still judge its role's median.

**In the ISP dossier** a short outage at such a time is kept out of the support ticket, on its own line, only when all of
this holds: the finding says the line was busy (or names a device), every incident of the outage belongs to it, the line
had that burst on that very day, and the outage is over and under 2 minutes. It is a likelihood, not proof, and no device
is named. Everything else stays with the provider, so a real outage at the same time of day is not dropped. The dossier's
CSV marks every outage that belongs to a finding in `repeats_at`.

## Load-aware classification

A line running near its capacity queues packets in the modem and router (bufferbloat), so ping times rise and
intermediate ISP routers drop ICMP replies first. That is what a busy line does, not a fault, so the classifier
looks at the WAN load (from the Asus router's 10 s byte counters) when it judges the probes:

* **Capacity** is `line.down_mbps` / `line.up_mbps` when set, otherwise learned: the 99.9th percentile of the
  router rates of the last 7 days (refreshed hourly, floor 10 Mbps, needs about 6 hours of history). Load is
  the peak of `max(rx/down, tx/up)` over the router samples of the last 20 s. Router data older than 60 s
  means the load is unknown and classification works as before.
* At or above `classifier.busy_load_pct` (default 60%), **latency or jitter alone** gives status `busy`
  (cause `load_induced_latency`, severity `info`) and no incident; the description names the load, e.g.
  "download 954 Mbps, 95% of the learned 1000 Mbps capacity".
* **Loss seen only at the ISP-category hops**, while the local router, gateway and public targets are fine,
  is `busy` too under that load.
* **Any other loss under load** is still an incident; it stores `load_pct` (the peak during the incident) and
  its description ends with "During heavy load (X%)".

## While a speed test runs

A speed test ([speedtest.md](speedtest.md)) fills the line on purpose, and the delay and loss it causes are the test's
doing, not a fault. While a test runs, and for the judged window after it (`classifier.window_probes` rounds plus 5
seconds, because that window still holds probes sent under load), a degraded verdict becomes `busy_speedtest`: status
`busy`, cause `speed_test` (category `load`), severity `info`, title "Speed Test Running: Delay Expected", and the
description says what was seen. This runs before the busy-line rule. Such a round says nothing about the line either way,
so the incident tracker holds still for it: it neither builds toward an incident nor counts as a recovery. A fault that
starts during a test opens no incident; an incident already open when the test starts stays open across it (it is not
resolved by the test and opened again after). The mask cannot outlast the test's own limits: a direction still running a
minute after it began is cut off, and a test that has run for two and a half minutes masks nothing more.

A **hard outage** (status `down`: a target that loses 40 % or more) stays an outage: a test cannot take the line down, and
an outage during one is still an outage. The outage-rules preview applies the stored tests the same way, so what it counts
agrees with what happened.

## Intermediate-hop ping loss (the classic MTR rule)

Routers answer ping from a slow path and drop those replies first, whether or not the line is busy. Loss at
the `isp`-category hops (intermediate routers such as the second and third provider hops, and the ISP's DNS address)
that does not carry through to the end targets is therefore not packet loss. When the ISP hops lose the degraded
level (15% by default) or more, but the public targets lose under it **and** under half of what the ISP hops lose,
and the local
router, gateway and DNS probes are healthy, the status is `healthy` ("<hop name> drops some ping replies, but later
hops and public targets are fine: routers often deprioritize ping replies, so this is not packet loss"), no
incident is opened and no failure counter builds up. Without a public server or a DNS lookup nothing shows that the loss does not
carry through, so the hop's loss counts. The busy rule above runs first and keeps its behavior for
the loaded case.

On the first start of 0.2.0 a one-time backfill (recorded in `meta` as
`incident_ping_deprioritization_backfill`) re-checks old "ISP Line / ... Packet Loss|Outage" incidents that
still have raw samples (7 days): if the public targets stayed under the degraded level and under half the ISP
loss, the incident is marked expected. Incidents without raw samples are left alone. A second, separate backfill
(`incident_load_backfill`) annotates old incidents with the router load around them and marks latency-only and
ISP-hop-loss incidents under heavy load as expected. It runs once: a later capacity or busy level does not
re-annotate them.

**Expected incidents** are hidden on the dashboard by default (a toggle shows them with a "busy line" badge)
and `GET /api/incidents?include_expected=false` omits them. The dossier, the reliability report and the
notifications exclude them and say how many were left out.

Diagnosis descriptions state the measurement first and phrase causes as hypotheses ("Possible causes: ...");
incident titles and cause codes are stable.

Every incident also carries a machine-readable `kind` (`local_down`, `local_loss`, `local_latency`,
`gateway_down`, `gateway_loss`, `gateway_latency`, `isp_outage`, `isp_loss`, `backbone_loss`,
`upstream_latency`, `dns_outage`, `dns_loss`, `dns_slow`, and `internet_outage` / `internet_loss` when internet
targets fail while no local router or gateway target is configured, so the fault cannot be placed on the ISP line,
and the minor `server_outage` and `ipv6_outage`;
incidents recorded before it existed get
`legacy_latency` or `legacy_other` where their title matches no current template). It is part of the incident
JSON in `/api/incidents` and the websocket. The intermediate-hop rule and the two backfills decide by `kind`, not
by the display title, so titles can be reworded without changing behavior.

**Loss span.** An incident's `start_time` and `end_time` are detection times: it opens a few probe rounds after the first
lost probe and closes once enough rounds are clean again, so it runs a few seconds late on both ends (7 s of lost probes
are typically recorded as a 12 s incident). When an incident closes, the probes of its affected targets from 10 s before
its start to 2 s after its end give `loss_start` (the first lost probe) and `loss_seconds` (first to last lost probe plus
one probe interval; a target that answered nothing in that window, such as a hop that ignores ping, is left out;
intermittent loss counts from its first lost probe to its last). `loss_seconds` is 0 when nothing was lost (an incident
raised on latency) and null when no such probe is stored. Both are in `/api/incidents`; the incident list shows the loss
duration with the recorded one on hover, the inspector shows both ("Loss 7s · incident 12s"). Every start fills the two
columns for resolved incidents whose raw samples are still kept (`incidents/loss.py`, `db/incidents.py`).

Faults on the line to the ISP have the cause code `access_line_drop` (any line technology; the description names
technology-specific causes, e.g. coax and CMTS for a DOCSIS modem). Loss at the gateway has `gateway_unreachable`
(older builds raised `double_nat_congestion` for it, which now stands for delay at the gateway only); the stored
`xfinity_last_mile_coax_drop` incidents were renamed to `access_line_drop` (schema v8). Which schema versions an older build cannot read, and why a backup matters before an upgrade, is in
[storage.md](storage.md#schema-versions).

The per-target status colors on the dashboard (up / degraded / down) come from `prober.hop_status`; the defaults
are the values the dashboard has always used.
