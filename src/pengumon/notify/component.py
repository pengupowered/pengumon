"""The notify component: the notifier is always built, from the environment, the Settings secrets and the config, and
left on the context for the classifier and the service checks (with no channel it announces nothing). A saved change
to the channels or the rules reaches it through `Notifier.reconfigure`, with no restart."""

from typing import Optional

from pengumon.components import Component, Context
from pengumon.notify.channels import build_channels
from pengumon.notify.notifier import Notifier
from pengumon.notify.outbox import SETTLE_SECONDS
from pengumon.notify.policy import AlertPolicy
from pengumon.observability import get_logger


def _line_answers(ctx: Context) -> Optional[bool]:
    """Whether most of the public servers answered their last probe; None when none is probed."""
    prober = ctx.state.prober
    last = [s.recent_latencies[-1] is not None for s in (prober.stats.values() if prober is not None else ())
            if s.category == "public" and s.enabled and s.recent_latencies
            and not (s.ignores_ping or s.ipv6_unavailable or s.probing_unavailable)]
    return 2 * sum(last) > len(last) if last else None


def _settle_seconds(config) -> float:
    """How long after the line is back an incident may still be open: the judged window and the healthy rounds that end it."""
    rounds = config.classifier.window_probes + config.classifier.consecutive_successes_for_recovery
    return max(SETTLE_SECONDS, rounds * config.prober.interval_seconds)


def _describe(notifier: Notifier) -> str:
    return ", ".join(c["name"] if c["kind"] == "ntfy" else f"webhook {c['name']} ({c['format']})"
                     for c in notifier.channels()) or "no channel"


async def register(ctx: Context) -> Optional[Component]:
    config, store = ctx.config, ctx.state.secret_store

    def policy() -> AlertPolicy:
        return AlertPolicy(config.alerts, config.general.timezone, config.incidents)

    def secret_value():
        manager = getattr(ctx.state, "settings", None)  # W1's SettingsManager; None where the store is not running (tests)
        return manager.secret_value if manager is not None else None

    def bound():
        """The token and the header secrets only where they were entered for (pengumon.secret_binding)."""
        manager = getattr(ctx.state, "settings", None)
        if manager is None:
            return {}
        return {"token_for": manager.ntfy_token_for, "header_for": manager.header_secret_for}

    notifier = Notifier.build(config.notifications, store, policy=policy(), secret_value=secret_value(), **bound())
    notifier.watch_line(lambda: _line_answers(ctx), lambda: _settle_seconds(config))
    channels = notifier.channels()
    log = get_logger("pengumon")  # the app's lifecycle logger name
    log.info(f"Incident notifications enabled: {_describe(notifier)}." if channels
             else "Incident notifications: no channel configured yet.")
    ctx.notifier = ctx.state.notifier = notifier

    hub = getattr(ctx, "settings", None)  # the settings hub (W1); without it the notifier is set at start only
    if hub is not None:
        @hub.on(keys=["notifications.public_url", "general.timezone"], prefixes=["alerts.", "incidents."], lists=["webhooks"],
                slots=["ntfy.", "webhook.", "webhook_header."], name="notify.reconfigure")
        def _reconfigure(change) -> None:
            built = build_channels(config.notifications, store, secret_value=secret_value(), **bound())
            notifier.reconfigure(built.url, built.token, built.senders, config.notifications.public_url, policy())
            log.info(f"Notifications reconfigured: {_describe(notifier)}.")

    return Component("notify", stop=notifier.aclose)
