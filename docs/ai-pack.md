# Ask AI: the troubleshooting pack

Pengumon has no AI built in and sends nothing to one. Instead it writes one Markdown document, the troubleshooting pack,
that you paste into any chat assistant (ChatGPT, Gemini, Claude, a local model). The pack holds Pengumon's own
findings and instructions for the assistant, so a model that cannot reach your network can still tell you what is
most likely wrong, where, and what to test next.

For a complaint to your provider, send the ISP dossier (Dossier in the header) instead: the pack is for working out
what is wrong; the dossier is the evidence for the provider.

## Using it

1. Open **Ask AI**: the sparkle button in the header (a time window), **Ask AI** in the incident inspector (that
   incident, with an hour on each side), or the button in the dossier.
2. Choose what to cover (the past hour, 24 hours, 7 days or 30 days, or the incident), how long (Short, or With more
   examples) and how much to share (Full, Vague or Anonymized, below). The preview is exactly the text you will
   copy, with a token estimate.
3. **Copy** (or **Download .md**) and paste it into a new chat.
4. Before sending, fill in the last section, "What went wrong for you?": one line on what goes wrong, on which device,
   and roughly when ("video calls on the laptop freeze for a few seconds, most evenings"). The assistant answers from
   the data either way, but a symptom points it at the right incidents.

Tips:

- **Larger models answer better.** The pack is written so small models follow it too, but in our tests the larger
  ones weighed the evidence more carefully. A 7-day pack from a real home network is about 5,500 tokens, and no pack
  exceeds 32,000 characters (about 8,000 tokens), well within any current model.
- **Over plain HTTP**, Chrome may block **Download .md** as an insecure download. **Copy** works on every connection;
  the dialog says so in its footer.
- **Times** are in the zone set in Settings, else in your browser's zone, else UTC; the pack's first lines name the
  zone, and a daylight-saving change in the window is named where it matters.
- The same document is available from `GET /api/ai-pack` ([api.md](api.md)); dialog details are in
  [dashboard.md](dashboard.md#ask-ai-the-troubleshooting-pack).

## What is in the pack

A summary, not raw data: Pengumon's findings with the numbers behind them, sized for a chat.

| Section | What it holds |
|---|---|
| Header | the detail level in plain words, what the pack covers, Pengumon's version |
| For the AI assistant, How Pengumon measures, Questions | fixed instructions: cite the data, give confidences, ask only for facts that would change the answer; how probes, roles, "normal" and verdicts work; the five headings to answer under |
| The path and each hop's normal | one row per hop (Router, Gateway, ISP hops, Internet servers, DNS lookups): its 7-day normal latency, p90, jitter and loss next to the window's |
| Findings | the most important points first: how much went wrong overall, where loss starts, what coincided; how many brief latency spikes there were and at which stage (latency or jitter with no loss that ended within 2 minutes: not incidents, [diagnosis.md](diagnosis.md)), when there were any; the same for brief losses (loss that was over within 15 seconds) and how many came during a traffic burst; a time of day at which loss keeps coming back, when there is one with a loss in the window, with a likely device by its kind only, never its name ([diagnosis.md](diagnosis.md#times-that-repeat)); one headline per device module |
| Incidents | the significant incidents in time order (20, or 40 with more examples), each with where it starts, Pengumon's verdict (*gateway*, *line* or *isp*), a confidence and what happened at the same time |
| Outages | after the incidents: the outages that joined several incidents (up to 10, newest), each with its start, how long it lasted, its down time, its drops, the places, whether it is *likely maintenance* and the incident numbers from the table above; one sentence says that drops at neighboring places within the gap are one outage and that *likely maintenance* is a guess from the hour alone, changing no figure. Without such an outage a line says each incident is its own; with grouping off, that it is off |
| Close-ups | the 3 (or 6) most significant incidents minute by minute, 10-second rows for an incident pack |
| This week by time of day and by day | latency by time of day and, per day, incidents and lost minutes (and brief losses and latency spikes, when the window had any), plus the line's own columns where a module adds them |
| Speed tests | only when the window has speed tests ([speedtest.md](speedtest.md)): a summary of all of them (counts, median and lowest download and upload against your plan speed, how they were measured, tests under half of it, the bufferbloat grade) and the newest 12 (or 30) that ran as a table with idle and loaded latency and a *By* column (the speeds are the line's rate the router measured during the test, `router`, else the test's own, `test`); fewer rows (5) are kept if the pack must be cut for length. A LibreSpeed server of yours is named "own LibreSpeed server", never by its address; a Cloudflare location or an M-Lab machine name may appear |
| Your devices | one subsection per device module (below), or a short "What Pengumon cannot see here" without any |
| Host apps, changes, environment | host app checks, path and route changes, the ping backend, IPv6, gaps in the data |
| What went wrong for you? | your one line |

The verdicts are Pengumon's rule-based reading of the data ([diagnosis.md](diagnosis.md)): *gateway* means loss starts
at the modem or gateway while the router answers; *line* means loss starts at the provider's first hop while the
gateway answers (the line or the provider's first router); *isp* means the provider's network beyond that.

Never in the pack, at any level: descriptions you wrote, probe error strings, raw mesh node ids, and anything about an
individual client device (only counts). Credentials are never part of it.

## The three detail levels

More detail gives a better answer; less detail is for sharing the pack where you would rather not show your network.
Full is selected each time the dialog opens, and anyone who can view the dashboard may export any level.

| | Full | Vague | Anonymized |
|---|---|---|---|
| Your router, gateway and other home hops (names, addresses, reverse names) | shown | roles: "Router", "Gateway" | roles |
| Your devices' names and hosts; mesh node names | shown | roles: "Router", "Gateway", "Mesh node 2" | roles |
| Device models | shown | shown | removed |
| The provider's routers and public servers (addresses, reverse names) | shown | shown | roles: "ISP hop 2", "Internet 1" |
| The provider's name | shown | shown | removed |
| Incident titles | shown | names and addresses removed | the incident's kind in Pengumon's words |
| Dates | weekday, date, time, zone | weekday, date, time, zone | "Day 1" (the window's first day), time |
| Vendor and product words (an ASUS router, an Xfinity gateway) | shown | shown | removed; driver notes use their neutral wording |
| Measurements (latency, loss, line levels, rates, counts) | all | all | all |

For example, the same hop row reads `ISP hop 1 · cr01.example-isp.net (198.51.100.1)` at Full and Vague and
`ISP hop 1` at Anonymized; the router reads `Router · Example-Mesh hall (192.168.88.1)` at Full and `Router` at both
others.

Each value gets one role for the whole pack, so the assistant can still follow "Mesh node 2" from the findings to the
close-ups. **Who is who**, folded away in the dialog, is your key from roles back to names; it is never in the pack, so
you can read the assistant's answer against your own devices.

After the pack is built, a final scan reads the whole text again and replaces anything it should not hold at that
level: MAC addresses (in any written form: `aa:bb:..`, `aa-bb-..`, `aabb.ccdd.eeff`, twelve bare hex digits) and
passwords or tokens in URLs and messages (`user:password@`, `token=`, `password=`, `api_key=`, ...) at every level; also
home addresses and home host names at Vague; any address, date, dotted host name or vendor word at Anonymized. The scan
is a safety net: the rules above should already have removed
everything, and the tests require that it finds nothing.

Read the preview before you send it, especially at Full: it is your network's map.

## Device modules

What Pengumon reads from your devices adds a subsection to "Your devices", a headline to Findings and events to the
incidents' "At the same time". Which ones appear depends only on the devices configured, so a device that is switched
off still contributes its stored history.

| Module | Appears when a device offers | What it adds |
|---|---|---|
| Cable line (DOCSIS) | `access_line` with a DOCSIS line | channel power and SNR against the usual ranges (each channel outside them with every way it is), codeword error bursts with their times, restarts and readings the modem did not answer (always in its Findings line, zeros too); per-day new uncorrectables |
| Line load | `wan_counters` | download and upload rates against the line's capacity, router restarts; per-day peak load, so a busy line is told apart from a fault; with a router that reports traffic per client (`traffic_usage`), the router's own count in the busiest busy-line hours and the device that downloaded most, by kind and main app only ("a game console (Sony PlayStation)"), never by name or address |
| Router | `router_system` | CPU and memory, readings above the warning levels, times the router stopped answering; restarts its uptime shows and WAN port link changes (the device events) |
| Wi-Fi and mesh | `client_inventory` (and `mesh`) | client counts per band and node, sudden drops in online clients, each mesh node's falls to 0 clients with their times and minutes, each node's backhaul (one just above weak says so) (counts only, never a client) |

Each subsection starts with a short "How to read it" for the assistant (the ranges in force, filled in from your
configuration), then the findings and at most one small table. A driver may close its section with notes about itself
(how often it is read, what its status page lacks). A module with no readings in the window says so in one line.

Events with a time are listed with it, the largest few first and then how many more: the cable line's readings with new
uncorrectable codewords, each mesh node's falls to 0 clients (day, time, minutes at 0), and the sharp drops in online
clients that were not such a fall. A Findings line names the node ("Mesh node 3 fell to 0 clients 6 times (37 min in
all)") and says when its Wi-Fi backhaul is weak or near weak. At Vague and Anonymized a node whose backhaul is the only
one of its kind is also described that way ("the only node on Wi-Fi backhaul"), never by name, so you can tell which of
your nodes it is. In a window with no incident, the Wi-Fi events are related to the time of day ("6 of 6 between 18:00
and 00:00") instead of to incidents.

A section longer than its module's budget is cut in this order: a timed list shrinks to its largest two, then table
rows past the third go, then bullets past the second, then the last rows. Nothing that the Findings line says is cut.

The same modules feed OpenTelemetry and `/metrics` (line levels, codeword errors, WAN rates, router CPU and memory,
client and mesh counts), and the Grafana dashboard shows a row per module that appears only where a device reports it:
[telemetry.md](telemetry.md).

## Adding a module (developers)

A new device of a kind Pengumon knows (another DOCSIS modem, another router) needs only its driver
([devices.md](devices.md)): offering the capability is enough for the matching module, its events, redaction, gauges
and Grafana row.

A new kind of line (fiber, DSL) needs a technology contribution as well: a class meeting the `Contribution` protocol
in `capabilities/contrib.py` (the contract, which imports nothing of Pengumon), registered in
`reports/contributions.py` under `TECHNOLOGY_CONTRIBUTIONS`; its wording goes in `lines/__init__.py` (`WORDING`). The
capability modules are listed in `devices/contrib.py` (`CAPABILITY_CONTRIBUTIONS`). `reports/contributions.py` also
activates them from the configured devices and builds the pack (`build_ai_pack`); `reports/ai_pack.py` only renders it.
A contribution has:

- `id`, `title`, `layer` (`technology` or `capability`) and `budget_chars`, the most its prompt text, section and
  driver note may take together;
- `prompt_context(config)`: how to read its data, with the levels in force filled in from config; no addresses or
  device names;
- `collect(ctx)`: its facts, from the stored history of the window (`ContribContext`: the repository, the config,
  the devices, and the router's latest state while the app runs), with no HTTP and no driver, so it works offline;
- `events`: its `EventKind`s. Codes are technology-neutral where they can be (`line.error_burst`, `line.restart`,
  `line.signal_out_of_range`), so a new line technology corroborates the same verdicts; `supports` names the cause
  categories an event backs up, and `reach_seconds` how far from an incident it still counts; `by_time_of_day` relates
  the events to the time of day when the window has no incident;
- `emit(facts)` and `section(facts, detail)`: the events and the `ModuleSection` (headline, findings, at most one
  table, per-day columns, and `shorter`: shorter versions of a long bullet, used before anything is cut);
- `redaction`: `RedactionHints`, what happens to each field at each level (keep, role, generic, drop or never), and
  `identify(facts)`, the strings that name its devices, so the redactor can replace them everywhere;
- `instruments`: the OpenTelemetry names it owns, each documented in [telemetry.md](telemetry.md), with labels that are
  only the device id and small fixed sets.

Facts refer to devices by role keys (`line_device`, `router_device`, `mesh_node:2`), never by name; the redactor turns
each key into the level's text.

A driver may add `pack_notes`, a `DriverNotes` with a `full` text and an `anonymized` one (or none). Notes state only
what the driver's own code establishes (its read intervals, its data source, firmware behavior it works around),
never general advice about the vendor; placeholders such as `{poll}` are filled in from the device's configuration.

`tests/test_contributions.py` checks every registered contribution and driver note against this contract (budgets,
unique event codes, no names in the text, redaction coverage, instruments documented and recording), so a new one is
tested by being registered.
