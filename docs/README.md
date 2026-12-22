# Pengumon documentation

- [FAQ](faq.md): Short answers: a hop with 100 % loss, passwords, routers, the port, where the data is, backups
- [Install](install.md): System requirements; Windows, macOS, Linux, Raspberry Pi and container: the install scripts, the background service, upgrading, removing, verifying a download
- [Configuration](configuration.md): Where the files live, the listen address, the first-start import, the table of environment variables; the settings themselves are on the Settings page
- [Settings reference](settings-reference.md): Every setting with its key, default, range and meaning; generated from the program
- [Probing](probing.md): Ping and traceroute over IPv4 and IPv6 on Linux, macOS and Windows, TCP and HTTP probes for a hop that ignores ping, `pengumon doctor`, the Linux sysctl step
- [Path editor](path-editor.md): Edit the probe path in the dashboard: hops, roles, groups, Test, Apply, Rediscover, Export and Import, upgrading from 0.17
- [Discovery](discovery.md): Finding the path and who operates each hop: what is sent where, how roles are judged
- [Devices](devices.md): Modems and routers on the Settings page: supported devices, drivers, capabilities, TLS, credentials
- [Adding a device](adding-a-device.md): Teach Pengumon to read your own modem or router: the driver, tests from redacted recordings, the pack, the pull request checklist
- [Diagnosis](diagnosis.md): How outages are classified: load-aware rules, incident kinds and causes
- [Dashboard](dashboard.md): The panels, the path chain, layout, themes, the phone view
- [Speed test](speedtest.md): The scheduled download and upload test: what it measures and how, what is sent where, data use, the schedule, the slow-line alert
- [Themes](themes.md): Adding a theme: the folder, tokens, skins, effects, restyling or drawing a card, the checks every theme passes
- [Ask AI](ai-pack.md): The troubleshooting pack for a chat assistant: what it holds, the three detail levels, device modules
- [MCP](mcp.md): The read-only endpoint for AI assistants: how to turn it on, the read token, the tools and what each hides, security notes
- [Clients](clients.md): Connected clients and mesh nodes, privacy settings, what is stored
- [Services](services.md): Health checks for your own apps and their notifications
- [Webhooks](webhooks.md): Alerts to Discord, Slack, Home Assistant or any URL: config, payload, secrets
- [Telemetry](telemetry.md): What is stored and sent, logging, OpenTelemetry, ntfy
- [Security](security.md): Threat model, sign-in password and read token, failed sign-in limits, HTTPS, request guard, what viewers can see, environment variables
- [Storage](storage.md): Backups, database layout, retention, migrations, upgrade notes
- [API](api.md): Data and operations endpoints
- [Compatibility promise](compatibility.md): What stays stable within 1.x (config keys, environment variables, CLI, API, MCP tools, metrics, webhooks), what may change, how upgrades and deprecations work
- [Architecture](architecture.md): Components, start-up order, the live message
- [Code map](code-map.md): UML-like diagrams of how the code works: packages, classes, sequences, the data model, the front end
- [Testing](testing.md): Unit tests, browser tests and lint
- [Supply chain](supply-chain.md): Dependency policy, hash-locked requirements, vendored code

## How accurate is it?

Pengumon sends its own ICMP (no `ping` or `traceroute` program). On Linux and macOS the probes use kernel receive
timestamps (`SO_TIMESTAMPNS` / `SO_TIMESTAMP`, as `ping` does) over one shared socket, started 25 ms apart; against a
continuous `ping` they agree within about 0.2 ms. Windows reports round trips in whole milliseconds, and the dashboard
says so. DNS timings are measured in Python and can read a few tenths of a millisecond high. Details per OS:
[probing.md](probing.md).
