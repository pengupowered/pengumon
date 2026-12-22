# 🔒 Security

The API and dashboard are guarded by a request middleware (the vendored `homeguard` package under `src/pengumon/_vendor/homeguard/`, with
this app's profile in `security.py`): the `Host` header must be an IP
address, `localhost`, a single-label name, a `.local/.lan/.home.arpa/.internal` name or listed in
`PENGUMON_ALLOWED_HOSTS` (blocks DNS rebinding); state-changing requests must be same-origin; request bodies
are size limited; the websocket checks Host, Origin and the password. Responses carry a strict CSP (scripts from
`'self'` only, no inline scripts). `data/secrets.json` is written atomically with mode 0600, through a new temp file of its
own (a random name, created with `O_EXCL` and `O_NOFOLLOW`: a file or link planted next to it is never written through).
A stored password or token is only sent where it was entered ([below](#stored-secrets-go-only-where-they-were-entered)). The traceroute, credential,
router-traffic, report, incident dossier (20 a minute, one built at a time) and its CSV (20 a minute), incident inspector (60 a minute) and backup
(2 in 10 minutes) and router history (120 a minute) endpoints are rate limited (a report answer already built this minute is free; at most two are
built at once), and a dashboard's request to resend the whole live state is served to that connection alone, at most
once every 2 s. No external program is started for probing: ping and traceroute are sent by the
app itself, to IPv4 or IPv6 addresses, after the host is validated.

## Who can open the dashboard

There are two ways, and you can switch between them at any time in **Settings > Sign-in**:

* **Anyone on my home network** (no password). Anyone who can reach the port sees your network's details and can change
  settings. Fine for most homes, and the default.
* **Only people with a password.** Every request except `/api/health`, `/login` and `/static/` needs it: a browser
  signs in once on the sign-in page (which calls it the "access token") and stays signed in; scripts send it as
  `Authorization: Bearer ...`. Optionally, **Others may look, but not change anything**
  ([View only](#view-only-without-the-password)).

**The first start asks.** When no password is set anywhere, the first person to open the dashboard is asked
**Who can open this dashboard?**, with "Anyone on my home network" chosen. It is asked once: whoever answers first
decides, and Settings > Sign-in changes it later. Choosing a password signs that browser in at once (nobody is locked
out by their own choice) and shows the password once, with Copy; Pengumon proposes one (16 letters and digits in four
groups, without look-alikes such as 0 and o), and you can type your own (at least 8 characters). An install whose password comes from `PENGUMON_ACCESS_TOKEN` is never asked.
An install upgraded from before 0.24 without a token is asked once, at its first start after the upgrade.

**Settings > Sign-in** shows which way is in force and offers **Set a password**, **Change** and **Remove**. These
apply at once, without Save. **Change** and **Remove** ask for the current password first, so a browser left signed in
(or a copied sign-in cookie) cannot take the dashboard over or open it to everyone; a wrong one counts as a failed
sign-in (below). So do making, replacing or removing the read token, and turning **Others may look** on (a box under
the switch asks for it, and Save sends it), also when the password comes from `PENGUMON_ACCESS_TOKEN` (type that one):
such a browser cannot leave access behind that outlives it either. The same goes for a Save that adds an alert
destination or points one elsewhere (a webhook's or the ntfy address), or gives a device that has a password a new
address, kind or certificate check: a small bar above Save asks for the current password
([Stored secrets go only where they were entered](#stored-secrets-go-only-where-they-were-entered)). After a new password, nothing made with an old
sign-in still works: every other browser is signed out and the read token is removed. A new password is shown once, with Copy, and never again: lost, it is replaced (the steps under "Locked
out?" below). A new password signs every other browser out (it is part of the key of the sign-in cookies); removing it
opens the dashboard to everyone again. Every change also closes the live connection of every open dashboard, which
reconnects by itself under the new rule (a browser without the new password lands on the sign-in page).

**The read token** (Settings > Sign-in > Read token, with a password set): a second, random token for an AI assistant
([MCP](mcp.md)) or a script. Sent as `Authorization: Bearer pgr_...`, it reads what a viewer may read (below), whether or
not viewing is on, and may also call the read-only MCP endpoint (`POST /mcp`); it can change nothing (403), sign nobody
out and is no password for the sign-in page. Client names and addresses are masked for it. It is shown once, with Copy;
**Replace** makes a new one (the old one stops working at once), **Remove** ends it; each asks for the current password.
A new password, and removing the password, remove the read token too (make a new one): someone who knew the old password
may have made it. **Sign out everywhere** leaves it alone: it is no sign-in, and a signed-in browser alone cannot make
one. Nor does a new `PENGUMON_ACCESS_TOKEN` (Pengumon cannot tell that the variable changed): when you change the
variable because someone may know the old one, replace or remove the read token too. Failed sign-ins (below) never
lock it out: it is random, so a correct one is always checked. Use it instead of the password wherever a tool keeps the
token in a file.

**Where the password lives:** in `secrets.json` in the data folder (mode 0600, next to the device passwords), as an
scrypt hash (`access_hash`), never as text, and never in the database, the settings export or the log. The file also
holds `session_secret` (a random key for the sign-in cookies, so a copied cookie cannot be used to guess the password
offline) and, when there is one, `read_token_hash` (the read token's SHA-256). A password stored as text by an earlier
version is replaced by its hash at the first start of this one (logged once). Next to the hash, `access_token` holds a
placeholder: an earlier version rolled back onto this file finds a password nobody knows, so the dashboard stays locked
instead of opening (follow "Locked out?" below, or restore `secrets.json` from the backup taken before the upgrade).
`PENGUMON_ACCESS_TOKEN` wins over all of it (containers and scripts): the page then says the password comes from the
environment and cannot change it; that password stays as text where you set it.

**Failed sign-ins** (a wrong token on the sign-in page, as `Authorization: Bearer`, or as the current password) are
counted per address, an IPv6 address by its /64: after 5 in a minute, that address's tokens are not even checked for a
minute (429). After 20 in a minute from all addresses together, addresses that have not signed in within a day are
refused the same way, so changing addresses does not multiply the guesses. A browser that is signed in is never refused,
nor is the read token, and an address that signed in recently is exempt from the 20, so someone guessing elsewhere cannot
lock you out; a device that never signed in has to wait while such guessing goes on. The sign-in page takes its own form
only: a page on another site that you happen to open cannot submit guesses from your browser (403, not counted), so it
cannot use the count to lock your devices out. If several devices reach Pengumon through one address (a NAT, or a
container setup that shows every client as the same address), they share the count.

**Locked out?** Shell access to the computer Pengumon runs on is the proof that you own it:

1. Either remove the `"access_hash": {...}` and `"access_token": "..."` entries from `secrets.json` in the data folder
   (`pengumon paths` prints where it is; in a container it is `/app/data/secrets.json` in the data volume; both: with
   only the hash gone it stays locked, and the log says to remove the other), or set
   `PENGUMON_ACCESS_TOKEN` to a password of your choice for the service or container. Remove `"read_token_hash"` as
   well if you are not sure who has the read token (with the variable it would keep working; a password set later on
   the page removes it anyway).
2. Restart Pengumon (its service, e.g. `systemctl --user restart pengumon`, or `docker compose restart` in the folder of `compose.yaml` for the container). It reads
   the password at start only. Without a password the dashboard is open to your network again (set a new one in
   Settings > Sign-in); with the variable, sign in with what you set.

If `secrets.json` cannot be read (a damaged file) or is missing (a lost data volume, a different data folder) while a
password was set, Pengumon does not open the dashboard to everyone: nobody can sign in until the file is fixed or
restored, or `PENGUMON_ACCESS_TOKEN` is set, and the log says so at start. To start over without a password instead,
write `{}` into `secrets.json` there (a file without the password, as in step 1) and restart.

## Settings

The sign-in itself is on the Settings page (above). These are environment variables:

* `PENGUMON_ACCESS_TOKEN`: the password, set where Pengumon is started. It wins over the one set on the page.
* `PENGUMON_VIEW_WITHOUT_TOKEN`: `1` turns on "Others may look, but not change anything" (Settings > Sign-in), `0`
  turns it off; either wins over the page. Unset, the page decides (off by default). It does nothing without a
  password.
* `PENGUMON_TLS_CERT` and `PENGUMON_TLS_KEY`: HTTPS with your own certificate ([HTTPS](#https)).
* `PENGUMON_ALLOWED_HOSTS`: extra host names, comma separated (`.example.net` also matches subdomains).
* `PENGUMON_ALLOWED_ORIGINS`: extra origins allowed for state-changing requests and the websocket.
* `PENGUMON_MAX_BODY_BYTES`: the request body limit (default 262144).
* `PENGUMON_COOKIE_SECURE`: `1` when a reverse proxy serves the dashboard over HTTPS (marks the session cookie
  `Secure`; with `PENGUMON_TLS_CERT` it is marked anyway).
* `PENGUMON_SESSION_MAX_AGE_DAYS`: how long a sign-in lasts, enforced by the server. Default 30; at least 1 hour
  (0.0417), at most 400; fractions allowed.
* `PENGUMON_TRUSTED_PROXIES`: the addresses of a reverse proxy (comma separated; networks such as `10.0.0.0/8` too)
  whose `X-Forwarded-For` (the client's address) and `X-Forwarded-Proto` Pengumon believes. Unset (the default),
  both headers are ignored, from every address: every program on this computer connects from `127.0.0.1`, and if
  that address were believed, any of them could choose the address its failed sign-ins and the rate limits are
  counted under (a new one for every guess, or yours, to lock you out). `*` is refused at start.

In the compose files only the variables listed under `environment:` reach the container. Both pass every sign-in
variable above (`PENGUMON_ACCESS_TOKEN`, `_ALLOWED_HOSTS`, `_ALLOWED_ORIGINS`, `_COOKIE_SECURE`, `_MAX_BODY_BYTES`,
`_SESSION_MAX_AGE_DAYS`, `_TRUSTED_PROXIES`, `_VIEW_WITHOUT_TOKEN`, `_TLS_CERT` and `_TLS_KEY`) from your shell or the
git-ignored `.env`; an empty value is the same as unset for each (an empty `PENGUMON_TRUSTED_PROXIES` trusts no proxy). For
any other variable, such as `PENGUMON_LOG_LEVELS`, add a line to the `environment:` list of an
override file (`docker-compose.override.yml` next to `docker-compose.yml`, `compose.override.yaml` next to `compose.yaml`);
compose merges the lists.

## Downloading a backup

`GET /api/backup` (Settings > About this install) sends a copy of the database file: the whole history and the
settings, no password, token or webhook address (those are in `secrets.json`, which it never includes). Only someone who
may change settings can download it: the password (cookie or Bearer), or everyone when no password is set. A viewer
gets 401 and the read token 403 (the same two answers on every route that needs the password: the storage figures and the
kept versions of the settings and of the path too); the path is in the viewer policy's deny list and the handler checks
again itself. At
most 2 in 10 minutes, one at a time ([storage.md](storage.md#backups)).

## What Pengumon reads, and how much

Everything that answers Pengumon is untrusted, a device on your network included, so each answer has a limit:

* **Size and time.** Every HTTP answer from a device (modem, router), a discovery target, a service check, ntfy, a
  webhook or a speed test server is read through a reader with a size limit (for example 16 KiB for an ntfy or webhook
  answer, which is not used; the router's limits are in [devices.md](devices.md)) and a total time limit for the whole
  exchange (the connect timeout plus three read timeouts: a server that sends a byte just inside each timeout cannot hold
  a poll for ever). No compression is asked for, and an answer is never decoded past its limit. The parsers of these
  texts (the Xfinity status page, the page titles discovery reads, the redaction rules) take time in proportion to the
  text, not its square. A reply's text is read as UTF-8 unless its `Content-Type` names ASCII, Latin-1 or a Windows-125x charset:
  the sender never picks another codec (some take time in proportion to the square of the size).
* **Redirects.** A webhook follows at most 3, within its own host, and never from `https` to plain `http`; the
  Xfinity driver follows only on the configured host and never from `https` to `http`; the path's HTTP probes and the
  speed test follow none ([webhooks.md](webhooks.md), [devices.md](devices.md)).
* **Connections.** Limits that apply before anything else, the sign-in included, so that nobody who reaches the port can
  fill the memory with requests they never finish or answers they never read:
  * 256 open connections, 16 of them kept for this computer itself, so that a local check of `/api/health` gets in, and 64
    from one address. One more is answered 503 or closed. A browser uses up to 6, and one for each open dashboard.
  * 15 seconds to finish the headers (and before that the TLS handshake), at most 100 headers and 32 KB of them (more is
    answered 431). A body may not pause for more than 15 seconds, and after its first 15 must have come at 4 KiB a second on
    average. A request that is too slow is answered 408. A client that sends `Expect: 100-continue` and is kept waiting by
    Pengumon for 15 seconds gets the 408 too; no route keeps it waiting.
  * An answer may take as long as it needs while the client takes some of it. One of which the client takes nothing for 60
    seconds is cut. A live connection has no such limit of its own (a page that does not take a message in 2 seconds is
    dropped anyway).
  * 16 MiB held for requests not answered yet, 4 MiB from one address (more only when `PENGUMON_MAX_BODY_BYTES` is above
    2 MiB: twice that limit for one address, eight times in all, so raise the container's memory with it). The first
    16 KiB of each connection are not counted, so other requests go on.
  * 96 MiB held for large answers (over 64 KiB) not taken yet, 48 MiB for one address, counted as they are sent (compressed
    for a client that accepts gzip, as browsers do). One more is answered 503. A backup already under way is not dropped:
    it waits for room.
  * The answers that can be megabytes (`/api/history`, a device's history and channel history, the incidents, one
    incident's details, the outages) are built four at a time; the others wait, and are not refused. Once an answer is
    built and compressed, only what is sent is kept, so a client that does not read holds up nobody.
  * What counts as one address: an IPv4 address, or a whole IPv6 /64. When Pengumon listens on IPv6, all devices of a
    home are usually in one /64 and share its limits. The limits for one address do not apply to this computer itself,
    nor to a reverse proxy named in `PENGUMON_TRUSTED_PROXIES`. **Name yours**: otherwise all who use it
    share its 16 live connections and, when it runs on another computer, its 64 connections.

  In a test with every limit reached at once, this took at most about 200 MB on top of Pengumon's own use, inside the
  container's 512 MB. The memory Pengumon needs while it works out answers is not part of that. With the real app and a
  database of 380 MB, 230 connections that each asked for a month of `/api/history` and read nothing took Pengumon from
  100 MB to 280 MB with gzip and 350 MB without in the half minute measured (55 were built by then). Others who ask for such an answer meanwhile wait in the same queue.

  What was refused is one log line a minute at most, with the counts ("Connections refused or closed by the connection
  limits"), and the metric `pengumon_http_connections_refused_total`.
* **The live connection.** At most 64 dashboards at once, 16 of them from one address (this
  computer included; behind a proxy named in `PENGUMON_TRUSTED_PROXIES`, from one of its clients); one more is closed with
  code 1013. A frame a page sends can be at most 4096 bytes.
* **The container.** The compose files drop every capability but `NET_RAW`, limit memory to 512 MB and processes to 256,
  and run with a read-only root file system. The image carries the raw-socket capability but not the tool that sets it
  (`libcap2-bin` is installed and removed again in the build).
* **Logs and traces.** The records and spans sent over OpenTelemetry name a device by its id and driver, never by its
  address or the login name Pengumon uses; the page and the API keep the full error text, so you still see which address
  failed ([telemetry.md](telemetry.md)). At any log level, no line carries a value stored in the database (client
  names, MAC addresses, settings): the database library's statements are logged without their values.

## HTTPS

Plain HTTP is fine on a home network you trust: the dashboard is meant for your own devices, and the password is never
sent anywhere but to Pengumon. HTTPS is optional, and Pengumon never turns it on by itself:

* **Your own certificate.** Set `PENGUMON_TLS_CERT` to a PEM certificate (with its chain) and `PENGUMON_TLS_KEY` to its
  key (without a passphrase); both are read at start. Pengumon then speaks HTTPS only, on the same port, the
  session cookie is marked `Secure`, and every answer carries `Strict-Transport-Security: max-age=31536000` (browsers
  then use HTTPS for this address for a year; no subdomains, no preload list). Only one of them set, a missing file or a key that does not match stops the start
  with a message that says which. Good sources: a home certificate authority your devices already trust, the
  certificates Tailscale makes for your tailnet names, or one for a real domain. Renewing it means restarting Pengumon.
  `pengumon service status` still checks the plain-HTTP address, so it reports a service with HTTPS as not answering.
* **A reverse proxy** (Caddy, nginx, Traefik) in front, which holds the certificate and passes requests to Pengumon on
  `127.0.0.1:8000`. Add the name it serves under to `PENGUMON_ALLOWED_HOSTS` and its origin
  (`https://pengumon.example`) to `PENGUMON_ALLOWED_ORIGINS`, set `PENGUMON_COOKIE_SECURE=1` (which also sends
  `Strict-Transport-Security`), and let the proxy pass websockets (`/ws`). Caddy, for example: `pengumon.example { reverse_proxy 127.0.0.1:8000 }`.
  Every request then comes from the proxy's address, so failed sign-ins are counted for all its clients together
  (one guesser throttles them all; signed-in browsers and the read token keep working). To count them per client,
  set `PENGUMON_TRUSTED_PROXIES` to the proxy's address (`127.0.0.1` when it runs on this computer), and only where
  no other program on that computer is untrusted: each of them could then claim any address.

**Why Pengumon does not make a certificate of its own:** a certificate that Pengumon signed itself is trusted by no
browser, so every browser on every device would show a full-page security warning ("Your connection is not private")
and keep showing it. Teaching people to click through that warning does more harm than plain HTTP on a home network.

## Without a password

With no password, any device that can reach the port can change settings, including the probe path: it can remove hops
and delete a removed hop's history (from 0.19 on, also the hops that came from `config.yaml`, which the API could not
remove before). The default listens on this computer only, which is safe. If you open the dashboard to your network and
other people's devices share it (guests, children's computers, smart-home gadgets), set a password in Settings >
Sign-in ([Opening the dashboard from other devices](install.md#opening-the-dashboard-from-other-devices)).

## Stored secrets go only where they were entered

Pengumon keeps secrets it must send: a device's password (the router's admin password controls your whole network), a
webhook's header secrets and the ntfy token. None is ever shown again. Anyone who may change settings (anyone who can
reach the port without a password, or a browser left signed in) could otherwise get them back by changing where they
go: give the router's device a new address on their own computer, add a webhook of their own that names a header
secret, or point ntfy at their server. So each secret is tied to the place it was entered for, in `secrets.json` next
to it (`bound`):

* **A device's password** goes only to the device's address (its scheme, host and port: another path on it is the
  same place), with the kind of device (driver), the certificate check (Check the device's certificate, the CA file)
  and, for SNMP, the version, security level and protocols it had when the password was saved (SNMPv2c would send the
  SNMPv3 password in clear text as the community). A Save that changes one of them removes the saved password (the user
  name stays), and so does removing the device. The device then says **Needs the password again** on its card and in
  Settings, and is read again once the password is entered with Set up. Settings says so before you save. Set up sends
  the address it showed: if the device was moved while the dialog was open, nothing is saved and it says so.
* **A password from the environment or a secret file** (`PENGUMON_DEVICE_<ID>_PASSWORD`,
  `/run/secrets/pengumon_<id>_password`) cannot be removed from the page, and neither a restart nor a new value is proof
  that you chose where the device points now (a reboot or an upgrade restarts Pengumon without you; you may change the
  router's password because someone moved it). So it goes only to the place on record for it in `secrets.json`: the
  one its device had at the first start of this version (the upgrade, or a new install's first start; the settings
  database remembers that start, so a lost or replaced `secrets.json` is not one), or else the last place you typed the
  same password for in Set up. A move, removing the device and adding it back, a new value of the variable and a
  restart all keep it there: the device says **Confirm the password**, and you send it to the new place by typing the
  same password in Set up (it is not stored again, and it then goes there instead). A device added later, or a
  variable set later, gets it the same way. Set up marks the address on every such device and says where the password
  was last used (kept also when the device was removed and added back), or that Pengumon has no record of it: check
  that the new address is really your device before you type. A wrong password typed there is refused, never saved,
  and counted: after 5 wrong ones within an hour that password takes no confirmation for an hour (the log says so).
  The count is kept in memory, so a restart clears it: that is also the way out when someone else's guesses locked
  you out in open mode. With a password set, Set up and Settings then ask for the current password, which lets the
  right one through at once. A privacy password has a record of its own, so device `<x>`'s privacy password and
  device `<x>_privacy`'s password (the same variable and file name) do not share one.
  Only a slow, salted fingerprint of the value (scrypt) is kept, never the value.
* **A webhook's header secret** (`secret:<name>`) goes only to the webhooks it was typed for, at their whole URLs
  (another path on the same server can belong to someone else). Typing it in a webhook's header box sends it to that
  webhook (and to a webhook you add or change in the same Save), never to every webhook that names it: one planted next
  to yours does not get it, and the row lists the webhooks that name it but will not. Another webhook that names it,
  or any change of that webhook's URL, needs the secret typed again in its box. One from the environment or a secret
  file (`PENGUMON_WEBHOOK_SECRET_<NAME>`, `/run/secrets/pengumon_webhook_<name>`) follows the device rule: it goes to the
  webhooks and URLs on record, and to another one when you type the same value in that one's box (checked at Save,
  and counted like a wrong password in Set up); its row says where it was last sent.
* **The ntfy token** goes only to the server it was typed for. A new ntfy address on another server removes it, unless
  you type the token again with the address (the same server with another topic keeps it). `PENGUMON_NOTIFY_TOKEN`
  follows the device rule: a new server gets it when you type the same token in its box (checked at Save and counted).
* **Removing** a device, a webhook or the ntfy address leaves no place behind: added back later, it needs its secret
  typed again.
* **A secret typed in Settings goes to the address the page showed.** Each webhook and ntfy address has a tag on the
  page; a Save that types a header secret or the token sends it back, and is refused (nothing saved) when the address
  changed meanwhile. The page then shows the address it has now, under Alerts, and the secret must be typed again.
  After a Save, the page keeps the tags that Save left, not those of the page's next read: an address changed by
  someone else right after your Save makes the page say so, drop a secret you typed and show Alerts. Viewers and the
  read token get no tags, nor where a secret was last sent.
* **Another value for a saved header secret or ntfy token** is a guess of it when a password is set and the current one does
  not come with the Save: it is refused and counted the same way. After 5 within an hour a Save that types that secret is
  refused, whether the value is right or wrong, until the current password comes with it. Once the secret has been
  replaced with it, the count starts again.
* Validation (the page's checks while you type) never compares a typed secret with the one stored or set where
  Pengumon is started; only the Save does, so it answers no guesses.

Each send checks this again, so a binding that no longer fits (a file edited by hand, a downgrade and upgrade) sends
nothing rather than the secret. **With a password set**, such a Save also needs the current password, as turning on
Others may look does: adding an alert destination, pointing one elsewhere, changing the dashboard link every alert
carries (`notifications.public_url`) or the header's Grafana links (`display.grafana_url`), moving a device that has a
password, adding back under its id a device that has one, sending a header secret to a webhook it did not go to, or
replacing a stored header secret or the ntfy token with another value (Settings asks in a small bar above Save; the API answers 403 at `current_password`). So a browser left signed
in cannot plant an alert channel, or an alert link to a page of its own, that outlives a password change. Removing a
destination, and every other change, asks nothing.

**After an upgrade** nothing has to be typed again: the first start binds each secret stored by an earlier version, and
each one from the environment or a secret file, to the settings in force then (logged once). `secrets.json` stays
readable by the previous release, which ignores `bound` and keeps it when it writes the file. After a downgrade and a
new upgrade, a device whose address changed in between needs its password again; a password you typed again under the
previous release, for a device this version had asked for one, is bound to the device at the next start.

**Limits.** The places are addresses as written: a device or webhook bound to a host name stays bound if that name
later resolves elsewhere (a DHCP client registering the name in a `.lan` zone, say). Use an IP address, or a name
that only you control, for a device that holds an admin password.

## What the path's TCP and HTTP probes can reach

A hop probed by TCP or HTTP ([probing.md](probing.md#tcp-and-http-probes)) makes this computer open a connection to an
address a person typed in the path editor, so whoever can edit the path (by default anyone who reaches the dashboard)
can make it connect to any public, private-network or carrier-grade address. For hosts on your network that adds
nothing: that person can connect to them directly. What it would add is this computer's own view: its loopback
(unauthenticated admin interfaces, Pengumon itself) and link-local addresses (a cloud host's metadata service at
169.254.169.254). Those are refused, as a literal when the path is edited and again on the address a name resolves to at
every probe, which also defeats a name that is made to point at 127.0.0.1. This computer's own LAN address is a private
address like any other and is not refused; Settings, Service checks watch this computer's own apps.

The load on other hosts is bounded: at most 8 hops use TCP or HTTP, one connection each per second; a TCP probe sends no
data; an HTTP probe sends one fixed `HEAD` or `GET` to a fixed path with an honest `User-Agent: Pengumon/<version> (path
probe)` (no contact details); ports on the Fetch standard's bad-port list (mail, login, file sharing, IRC) are refused,
so Pengumon cannot be pointed at those services. Nothing is stored or sent that could hold a secret: a hop has no user
name, password or query string field, no cookies are sent, a redirect is not followed, a proxy variable of the
environment is ignored, and an error text only ever holds Pengumon's own fixed words with the host and port. Only the
status line (at most 1024 bytes) of an answer is read, and then the connection is dropped; Test returns the status
code and the timings, never headers or a body, so the test route cannot be used to read a page. TLS is always
verified; there is no switch to turn that off. The test route can tell a closed port from a silent one, but only for
addresses the person could reach anyway; it is limited to 30 a minute and refuses loopback.

## What webhooks and service checks can reach

A webhook, the ntfy address and a service check also make this computer send a request to an address someone typed in
Settings. They refuse link-local addresses (169.254.x.x, `fe80::`, and the cloud metadata service's `fd00:ec2::254`):
only this computer reaches those, and on a cloud host the metadata service answers there. They allow this computer's
loopback (`127.0.0.1`, `localhost`) on purpose: a self-hosted ntfy or Home Assistant, and the apps a service check
watches, often run on the same computer. That means whoever may change settings can tell an open port of this
computer's loopback from a closed one (a webhook's Test says "answered 404" or "could not connect"). They gain nothing
else (only the status is shown, never an answer's body) and could do the same from any device on your network, so set
a password if you do not trust everyone who reaches the dashboard. The check is on the address as written, in every
spelling the system resolver reads as a number (`2852039166`, `0xa9fea9fe`, `169.254.43518`, octal parts): a host name
that someone points at a link-local address is not caught.

## View only without the password

Some households want the dashboard on a shared screen, or on everyone's phone, without handing out the password that
also changes settings. With a password set and **Others may look, but not change anything** on (Settings > Sign-in, or
`PENGUMON_VIEW_WITHOUT_TOKEN=1`), a browser without the password sees the whole dashboard, live, but cannot change
anything:

* **What a viewer can do:** open the page, read every panel and dialog, and get the live updates. The header says
  **View only · Sign in to edit**, which opens the sign-in page.
* **What needs the password:** every change (any `POST`, `PUT`, `PATCH` or `DELETE`: editing the path, adding or removing
  a target, device setup, a traceroute, discovery, the server alert test, "Show" in Settings > Sign-in), and two reads
  that give away more than the dashboard shows: the path export (`/api/path/export`), the database backup
  (`/api/backup`: the whole history; [storage.md](storage.md#backups)) and anything under a device's `credentials`. The Settings page a viewer opens shows the lists without a device's user name and options (mesh
  labels), a check's path and query, a webhook's headers and the host of a secret address; a kept version of the
  settings (`/api/settings/versions/{n}`) or of the path (`/api/path/versions/{n}`) needs the password. The same holds
  elsewhere: the alert channels come without their hosts (`/api/notifications`), the version list of the settings
  without the names of header secrets, a device's address without its path and a failed device poll in fixed words
  ("The device refused Pengumon's sign-in"), not the device's own message, which can name the login it tried.
  FastAPI's `/docs` are not shown to viewers either. The read token gets the same.
* **Clients:** under the default `privacy.client_details: token`, a viewer gets the masked client list (vendor and the
  last four MAC digits, no IP or MAC); signed in, the full one ([clients.md](clients.md)).
* **The page:** the edit controls (Edit on Path health, Target, Trace, the device Setup buttons, the server alert test)
  are shown dimmed with the tooltip "View only · Sign in to edit", and clicking one says so instead of opening its
  dialog. The page learns it from `/api/info` (`can_edit`), but the server enforces it whatever the page does.
* **The live connection** is receive-only for a viewer: the server drops anything a viewer's browser sends on it (the
  dashboard sends nothing in any case).

Signing in from the header gives the full dashboard; signing out (or a sign-in that ends) goes back to the sign-in
page, and the dashboard opens view only again from there. A wrong or expired cookie is treated as no password: view
only. With the setting off, nothing of this applies: the password protects every page and request. Turning it off
closes the viewers' live connections at once.

Viewers can see your network's addresses, hop names and history, the LAN address of this computer and the names of
your alert channels. Turn it on only where that is fine for everyone who can reach the port.

## The MCP endpoint

`POST /mcp` ([mcp.md](mcp.md)) lets an AI assistant read the network's status, incidents, reports, device summaries, host app checks,
speed tests and the AI pack. It is off by default (`mcp.enabled`, Settings > Sign-in) and read-only. It sits behind the same guards as the
API: the `Host` allow-list, the `Origin` check (a foreign one is `403`; non-browser clients send none), the body limit,
the read token (or the password) as `Authorization: Bearer ...` (open while no password is set), and a rate limit of 120 a minute (the `ai_pack` tool: 6 builds a minute, as for the API). Viewers (see above) cannot use
it without the read token. No secret is in any answer, and no device address or login: a failed device poll is
told in fixed words, not the driver's message. Hop names, host names and home addresses are in the answers unless "Answers use real names and addresses" (`mcp.real_names`, on by default) is off, and connected clients' names and addresses only as `privacy.client_details` allows that caller (the read token gets them masked); see [mcp.md](mcp.md#what-a-tool-returns-real-names-or-role-words). What the assistant sees goes to the company that runs it. While it is off, `/mcp` is a plain `404` to every method. Over plain HTTP the bearer token
crosses the LAN in clear: use [HTTPS](#https) if that matters.

## Signing out

With a password set, a browser signed in (through `/login`, or by setting the password) shows **Sign out** in the header (in the "more" menu on a
phone). Its dialog has two choices:

* **Sign out**: ends the sign-in of this browser (`POST /logout`). The server refuses that cookie from then on,
  so a copy of it stops working too.
* **Sign out everywhere**: after a confirmation, ends the sign-in of every browser and device at once, this one
  included, without changing the password (`POST /logout?everywhere=1`). Use it when a device was lost or a sign-in
  was shared.

Neither touches the read token, which is no sign-in (Settings > Sign-in removes or replaces it; a new password removes
it). Both are kept in `data/sessions.json` (in the data volume, mode 0600; it holds times and hashes, no usable
cookie), so they survive a restart. Deleting the file undoes them. If the file cannot be read, every sign-in is
refused until it is fixed or deleted (the log says so); scripts that send `Authorization: Bearer` are not affected
by any of this.

A sign-in also ends on its own after `PENGUMON_SESSION_MAX_AGE_DAYS` (at least 1 hour), and every sign-in ends when
the password changes (except the browser that changed it on the Settings page, which gets a new sign-in). A dashboard left open in a browser whose sign-in ended goes to the sign-in page by itself (its live
connection is closed, or its next request refused). Sign-ins from before this version (the old cookie format, keyed
with the password itself) are refused: sign in once more after the upgrade.

**Rolling back** to a version from before the password hash: restore `secrets.json` from the backup taken before the
upgrade (`pengumon backup`, or the folder the install script or `scripts/deploy.sh` made) together with the database.
The upgrade replaced the stored password by a hash, which an older version cannot read; left alone, it finds a password
nobody knows and the dashboard stays locked (see "Locked out?" above). With the old file back, sign-ins made before the
upgrade, a copied cookie included, work again: change the password after such a rollback. Rolling back to a version before 0.24 drops a password set on the page (those versions read only
`PENGUMON_ACCESS_TOKEN`): the dashboard is then open until you set the variable.

`docker-compose.yml` passes `PENGUMON_ACCESS_TOKEN`, `PENGUMON_ALLOWED_HOSTS`, `PENGUMON_SESSION_MAX_AGE_DAYS`,
`PENGUMON_VIEW_WITHOUT_TOKEN`, `PENGUMON_TRUSTED_PROXIES`, `PENGUMON_ALLOWED_ORIGINS`, `PENGUMON_COOKIE_SECURE`,
`PENGUMON_MAX_BODY_BYTES`, `PENGUMON_NOTIFY_URL`,
`PENGUMON_NOTIFY_TOKEN` and the modem/router passwords on from the git-ignored `.env` (see `.env.example`).

## Static files, rate limits and the container

- `/static/` is open even with a password. A path under `/static/v/<hash>/` must be in its one normal form (no `//`,
  `./` or `../`, no trailing slash); any other spelling answers 404, so a page cannot make the server keep more than one
  compressed copy per file, and the panel and dialog templates cannot be reached around their own 404.
- Endpoint rate limits (and the sign-in limit) count an IPv4 client by its address and an IPv6 client by its /64.
- The channel history route is limited to 60 requests a minute and 1,000 buckets or 7 days of raw readings an answer
  ([API](api.md)).
- The router history route is limited to 120 requests a minute. Its raw answers are large and are held until the client
  has read them, so at most four ranges over 3 hours are built or sent at once, and an answer not read within a minute
  is dropped.
- The compose files drop every capability but `NET_RAW`, set `no-new-privileges` and keep the root filesystem read-only.
  The image's Python carries `cap_net_raw` as a file capability for the raw ICMP socket; that still applies under
  `no-new-privileges` because `NET_RAW` is in the container's own capability set. Measured on rootless Podman, with and
  without the host network: `pengumon doctor`, ping and traceroute (IPv4 and IPv6) behave the same with it on and off
  (the raw backend on a private network, the ping-socket backend on the host network). It was not tried on Docker. A
  container with `no-new-privileges` and no `NET_RAW` cannot start at all.

## Threat model

What Pengumon is meant to protect, from whom, and what it leaves to you. The vulnerability policy and its scope are in
[SECURITY.md](../SECURITY.md); the controls are described in the rest of this page.

**What is worth protecting**

* The **device passwords** (modem, router, SNMP) in `secrets.json`, and the sign-in password's hash, the session key and
  the read token's hash next to them.
* The **network's details**: addresses, device names, MAC addresses, hop names, the history of outages and traffic.
* The **settings**: whoever can change them can change what is probed, what is alerted and where alerts go.
* The **host itself**: Pengumon runs on a computer that is on your network all day.

**Who is trusted, and with what**

| Who | Can do | Cannot do |
|---|---|---|
| Someone who can reach the port, **no password set** (the default listens on this computer only) | Everything the dashboard does: read, change settings, edit the path, download a backup. Choose a password to stop this. | Read `secrets.json`: no route returns a stored password, and a stored secret is sent only where it was entered ([above](#stored-secrets-go-only-where-they-were-entered)) |
| Someone who can reach the port, **password set, view only on** | Read the dashboard, live, with the clients masked | Change anything, export the path, download a backup, read a device's credentials |
| Holder of the **read token** (an AI assistant or script) | Read what a viewer reads, and call the read-only MCP tools | Change anything, sign in, download a backup |
| The **signed-in editor** (knows the password) | Everything, including adding webhooks, devices and checks | Read a stored device password back (it is write-only on the page), or send a stored secret to a new place (it must be typed again there) |
| Someone with a **copy of the data folder or of `pengumon backup`** | Read the history, the settings, and `secrets.json`: every device password in clear and the sign-in's hash | Nothing needs breaking: protect the folder like the passwords it holds |
| Someone with a **downloaded database** (Settings > About this install) | Read the history and the settings | Read passwords, tokens and webhook addresses: they are in `secrets.json`, which the download never includes |
| A **device on your network** (a modem, router, a check's target, a webhook server, ntfy) | Send answers back | Be believed: every answer has a size and time limit and is parsed as untrusted text ([above](#what-pengumon-reads-and-how-much)) |
| **The internet** | Nothing: Pengumon does not listen on a public address by itself | |

**What Pengumon protects**

* It listens on this computer only until you say otherwise, and checks the `Host` and `Origin` of requests, so a web page
  you open cannot reach it from your browser (DNS rebinding, cross-site requests).
* Passwords are stored as scrypt hashes, failed sign-ins are counted and throttled, and the sign-in cookies are tied to
  the password.
* Secrets are kept apart from the database, written with mode 0600, left out of the settings export, the downloaded
  backup, the logs and the telemetry, and each is sent only to the place it was entered.
* Anything that answers Pengumon is size- and time-limited. The probes that open connections cannot be pointed at this
  computer's loopback or link-local addresses; webhooks, the ntfy address and service checks refuse link-local ones.
* The container runs read-only with one capability and `no-new-privileges`; the release files are signed and the
  dependencies hash-locked ([supply-chain.md](supply-chain.md)).

**What Pengumon does not protect**

* **Traffic on your LAN.** The dashboard speaks plain HTTP unless you turn on HTTPS ([HTTPS](#https)): anyone who can
  watch your network can read it, and the password goes in clear on the sign-in page.
* **Anyone on the LAN while no password is set.** Setting one is your decision; the first start asks.
* **A compromised host.** Someone who runs code as the same user, or as root, can read `secrets.json`. Device passwords
  must be usable by Pengumon, so they cannot be hashed; use read-only accounts on the devices where the device allows.
* **The devices themselves**: their firmware and their own passwords are not Pengumon's to fix.
* **What you send out on purpose.** Alerts go to the ntfy server and webhooks you configured, with the details
  `privacy.client_details` allows; an AI assistant reading through MCP sees what its tools return, and that goes to the
  company that runs it ([mcp.md](mcp.md)). The optional speed test and route checks contact the servers they name
  ([telemetry.md](telemetry.md#telemetry-budget-what-it-stores-sends-and-writes)).
* **Denial of service from inside the LAN.** The limits keep one client from using up the app, not from slowing it.

## Security fixes and compatibility

Security fixes are made for the latest 1.x release only: update to the newest one to get them. The
[compatibility promise](compatibility.md) lets a security fix break something public, and then the CHANGELOG entry under
"Security" says what broke and why.
