# Clients and mesh (capabilities `client_inventory` and `mesh`)

A driver whose device can list its connected devices offers `client_inventory`: each client has a connection type
(wired or Wi-Fi), a band, a signal strength, the negotiated Wi-Fi link rate, how long it has been connected and the mesh
node it is on, and whatever the device knows about its name, vendor and addresses. A value the device lacks is empty. A
driver that knows its mesh also offers `mesh` (the nodes and their client counts). The dashboard lists the clients in
the **Local network** modal (the "Local network" button or "Active Clients" on the router card) only when the `clients`
feature is available; otherwise "Active Clients" stays a plain number and its tooltip says what is missing. Many
installations have no such device, and nothing else changes for them.

The AsusWRT driver reads both from the `get_clientlist()` answer it already asks for every
`clientlist_interval_seconds`, so they cost no extra request. The mesh node list is asked of the router with
`get_cfg_clientlist()` at most once a minute (`mesh_nodes_interval_seconds`; `mesh_node_names: false` never asks). It
gives each node's name (alias, else model name), whether it is online and how it reaches its parent: `wired` when a
node's own MAC is in another node's `wired_mac` list (a main router lists the satellites it reaches by cable there)
and it names no parent radio; `wifi` with the band and signal when one of its `pap2g`/`pap5g`/`pap5g1`/`pap6g` fields
holds the parent's MAC (the `rssi*` field beside it is the signal). The Wi-Fi case follows the field names only: the
firmware checked left every `pap*` empty. A node that carries no client is listed too, so an offline node shows; one
the router says is offline makes the router card warn. A node is known by its own MAC and its radios' MACs; its
`wired_mac` list is not a name source.
Each client also has a `kind` (phone, computer, game, network, printer) from the firmware's numeric `type` (or
`isPrinter` / `isGateway`) when it is one of the few types mapped in `_CLIENT_KINDS`; any other type is left unknown. Without names, nodes are "Node 1", "Node 2", ... in the order of their ids. `mesh_node_labels`
overrides any of them. The link rate the router reports is the Wi-Fi rate negotiated with the device, **not traffic**:
the client list carries no per-client traffic. Since 0.27 the router's own Traffic Analyzer gives the bytes per client
and hour instead ([devices.md](devices.md#asuswrt-traffic-uptime-wan-link-and-temperature)): each row of the list then
has a `traffic_hint`, the app the router counted at least 80 % of the client's last 24 hours as (a recognized app
such as "Sony PlayStation", never a protocol label like "SSL/TLS"; only when the client moved at least 50 MB in a window
that ended less than 48 hours ago; null otherwise). It is a hint shown beside the
name, never a rename.

* **Privacy** (`privacy.client_details`, enforced by the API, not the page): `token` (default) sends full names, IP and
  MAC addresses only to a request signed in with the password (Settings > Sign-in), so only someone with it can read them
  (a viewer without it, [view only](security.md#view-only-without-the-password), gets the masked list); `full` always
  sends them; `masked` never does: a client is then its vendor (or "Device") and the last four hex digits of its MAC,
  with no IP or MAC. The answer's `privacy` says which applied and how to see more. Counts are never hidden.
* **Where it lives.** The client list is kept in memory (the last reading) and is not in `/metrics`, the reports, the
  dossier, the websocket or the logs. Only aggregate counts are stored (schema v10): per client-list reading, the
  online, wired and per-band counts as `device_samples` columns (`clients_online`, `clients_wired`,
  `clients_wifi_2g`, `clients_wifi_5g`, `clients_wifi_other`; NULL on polls that did not read the list), and the count
  per mesh node as rows of `mesh_samples(device_id, ts, node_id, clients)`. The per-node counts are a table, not JSON
  in a column, because they are structured (the number of nodes varies) and a long range is then bucketed by a plain
  `GROUP BY` in SQLite. Both are pruned by retention like the other device samples.
  The one exception is the router's traffic per client (schema v19, `traffic_hourly` and `traffic_apps`), stored by
  MAC so that its history exists: `GET /api/devices/{id}/traffic` names the clients by the rule above, and the dossier,
  the AI pack and the MCP tools describe a client only by its kind and maker ("a game console"), never by name or
  address. Kept for `database.traffic_retention_days` (180 by default). And the names given to devices in Pengumon
  (schema v20, `client_names`, by MAC; set with the pencil in a device's traffic dialog, or `PUT
  /api/devices/{id}/clients/{key}/name`): shown instead of the router's name wherever names are shown in full, never
  when they are masked, and never in the dossier, the AI pack or MCP. Only a request that may see names may set one.

## New devices

Pengumon remembers which devices it has seen on the network, to tell you when a new one joins (alert settings and message:
[webhooks.md](webhooks.md#device_new)).

**It needs a router that lists its connected devices** (`client_inventory`), switched on and with its password:

| Driver | New-device alerts | What differs |
| --- | --- | --- |
| `asuswrt` (ASUS routers) | Yes | Tried on real hardware (the maintainer's ASUS ZenWiFi XT8). The alerts name the maker the router reports, and the mesh node a device is on. |
| `openwrt` | Yes | The driver's client list is checked against the OpenWrt lab image; the alerts themselves only with made-up client lists, and never on a real OpenWrt router. OpenWrt reports no maker, so the alerts carry none; a device counts as online while it is a Wi-Fi station or, wired, in the router's ARP table. |
| `xfinity_xb`, `snmp`, `upnp_igd` | No | These drivers read no client list. |

Pengumon sees only what that router sees: devices behind another router, an access point the router does not manage, or a
switch the router cannot see past are not noticed. Without such a router nothing is watched, and the dashboard does not
offer the feature: the Alerts dialog has no New devices block, Settings has no New devices switches, and the Local network
window (which needs the same router) is not there. The stored settings are kept and apply once such a router is added. A
router switched off, or one still waiting for its password, counts as none.

Each router that lists its clients has a **baseline**: the first client list it
reads with at least one client. Every device in it, online or an offline entry the router remembers, is learned without an
alert, so an upgrade, a new install or a router added later sends nothing for the devices already there. The Local network
window says so for 30 days, with how many were online and how many were offline entries the router remembered ("60 devices
the router knew on 23 Nov (36 online, 24 offline that it remembered) were learned without alerts"). The table lists only
the online ones until **Show offline** is ticked, so the note's number can be larger than the table. A baseline taken
before 1.0 has no online count; the note then says "(online or remembered)".

After that a device not in the table that is online is **New**: it gets a badge, an alert once, and a New filter chip in
Local network. A New device that has been offline everywhere and comes back alerts again, at most once in any 24 hours,
until it is marked known. **Mark as known** (optionally with a name, where names are shown) stops its alerts for good, and
**Forget** (on a known device only) deletes what is remembered, so it alerts as new the next time it joins. A name given at
Mark as known is the same name as the pencil on the Internet use card gives (`client_names`, by MAC, see Privacy above).
A router list in which no device is flagged online (the driver then takes every entry as online) is used as a baseline only; later it is ignored, so a router restart does not alert for the devices it remembers. A phone's private Wi-Fi address is a locally administered MAC and shows a "private address" tag; every address counts as
its own device, so a phone that rotates its address alerts for each one.

What is stored (schema v26, `seen_devices`): per device its opaque key ([the same key `/clients` gives](api.md)), the maker
the router reported, the last four hex digits of the MAC, whether it is a private address, when it was first and last seen
online, its state (new or known, learned at the baseline or marked), and when it was last alerted. **Never a MAC, an IP
address or a name**, and none of it in the logs' lines, metrics, the dossier, the AI pack or MCP (the key itself is in the request paths the access log writes when it is turned on, as with [`/clients`](api.md): it names no device). The key is a salted hash whose salt is in
the same database, so someone with a copy of the database who knows the maker and the last four digits can work out a MAC by
trying the few remaining possibilities: it is pseudonymous, not anonymous. At most 4096 devices are kept (past that the New
ones unseen longest go first, then those learned at the baseline, then the marked ones), and New devices not seen for 90
days (an unsent alert included) are deleted; known devices are never pruned by age.
