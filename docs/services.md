# App health checks

Add your own apps on the **Settings** page (Devices and services, Host app checks): name, health address, and the
options below. A save applies at once ([below](#changing-the-checks-without-a-restart)). The YAML here is the syntax
that **Settings > Export** writes and **Import** reads; a `config.yaml` with a `service_checks` section is read only once,
on the first start (see [configuration.md](configuration.md)).

Pengumon also watches the other apps on this host over plain HTTP(S): every `interval_seconds` (30) it fetches
each service's health URL. The dashboard shows them in a **Host services** card (after the hop matrix), and only when
the `service_checks.services` setting lists one: with none, nothing about services appears (`/api/features` reports
`host_services` as unavailable). Each row has the status (`up`, `degraded` after 1 or 2 failed checks, `down` once
`failures_for_incident` (3) failed in a row, `unknown` before the first answer, shown as "Checking"), the latency, when it was last
checked and since when it has been up or failing, the reason when it is not up, the check address with a copy button,
a History toggle with its last five outages, and an **Open** link when `open_url` is set.

A check is bounded: it reads at most 64 KiB of the answer (decoded only that far), the whole check (connect, headers and
body) is cut at twice its `timeout_seconds`, no redirect is followed and the environment's proxy variables are ignored.
At most 100 checks can be listed.

```yaml
service_checks:
  notify_after_seconds: 300         # ntfy and webhooks hear of an outage only after this long of failing checks
  services:
    - id: my_app
      name: "My app"
      enabled: true                             # optional; false keeps the entry but stops checking it
      timeout_seconds: 5                        # optional; 0.5 to 60 (default 5)
      url: "http://127.0.0.1:9000/health"       # checked from the container; never shown as a link
      open_url: "http://myhost.lan:9000/"     # optional link for browsers on the LAN: http(s), no credentials, no ?query
      description: "What it does"               # optional
      notify: true                              # false: shown, but never sent to ntfy or webhooks
      ca_file: "/app/certs/home-ca.pem"         # optional: verify an HTTPS endpoint against this CA
```

`url` may be this computer's own loopback (`127.0.0.1`, as above), but not a link-local address (169.254.x.x, `fe80::`,
the cloud metadata service): only this computer reaches those ([security.md](security.md#what-webhooks-and-service-checks-can-reach)).

Failures are explained, not just named: `timeout`, `refused` ("connection refused (stopped or restarting)"), `tls`
("certificate not trusted" or "expired"), `dns`, `unreachable`, `http` ("HTTP 503") or `config` (the check could not
be set up, e.g. an unreadable `ca_file`). `failures_for_incident` failed checks in a row open a "<name> is not
responding" incident (kind `service_down`, cause `service_unavailable`) and the next good answer resolves it. These
incidents are kept apart from the network's: `GET /api/incidents` and the live feed list network incidents only
(`?scope=service` or `?scope=all` for the others), `pengumon_incidents_total` counts network incidents only (without the minor ones), and the
network report and dossier leave them out. `GET /api/services` returns each service with its status, timings, error
and last five incidents (it never includes the CA file path); the Prometheus endpoint adds `pengumon_service_up` and
`pengumon_service_check_seconds` per service, and OpenTelemetry gets `pengumon.service.up` and
`pengumon.service.check.duration`.

Notifications (ntfy and webhooks) are separate from incidents: a service that keeps failing for `notify_after_seconds` (300) sends
one "<name> not responding: <reason>" message at normal priority, and a "back" message when it recovers, but only if
the down message went out, so a redeploy-length restart stays quiet. `notify: false` silences a service entirely.
An HTTPS endpoint is verified against `ca_file` when one is given (the compose file mounts the home CA at
`/app/certs/home-ca.pem`). The containers have no podman healthchecks of their own: rootless podman runs those as
systemd timers, which broke whenever the user manager's socket did, and nothing read their status.

## Certificates

For an `https` address each check also reads when the certificate runs out, one from your own CA (`ca_file`) as well. The card
shows the days left, in amber when they are few and in red when it has expired; `GET /api/services` has it as `certificate`:
`{status (ok, expiring or expired), expires_at (epoch seconds), days_left, authority}`, `null` over plain HTTP or before the
first answer. `authority` is `true` when the expired one is the CA's that signed the app's, and `null` when it could be either
(the app was refused from the first check on); the other two are then `null`.

You are told twice at most per certificate, however many apps show it (one message names them all) and also when a server
shows an old and a new one in turn: once 14 days before the end (a certificate made for less than 56 days: in the last quarter of its
life, so one that is renewed daily does not alert daily), and once when it has expired ([webhooks.md](webhooks.md#certificate_expiring-and-certificate_expired)).
A warning that no channel would take is sent again a day later. The warning opens no incident. An expired certificate also fails the check itself, as it fails in a browser, so the app is then
shown as down like for any other failure ("certificate expired").

## Changing the checks without a restart

The list, `interval_seconds`, `failures_for_incident` and `notify_after_seconds` can be edited on the Settings page
and apply at once: the interval is read again every round (a shortened one is noticed within two seconds), a service
added is checked at the next round, and a service removed, disabled, or given another URL, CA file or timeout is
forgotten (its open incident is resolved and a message about it that was waiting for quiet hours is dropped) and
starts afresh. Renaming it or changing its notify switch keeps its history.
