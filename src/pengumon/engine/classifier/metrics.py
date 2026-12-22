"""Per-category probe metrics for one classifier round: loss, latency and jitter over each target's window, its last
`window` probes (classifier.window_probes).

Latency is the middle value (engine/window.py `middle`, the lower median) of the category's answered probes in the
window, and jitter the mean over its targets of each one's middle probe-to-probe change (`jitter`): a level counts as
passed only when more than half of the probes (or changes) pass it, so one stalled probe is no spike. Loss stays the
share of the window's probes lost. The arithmetic (rounding, the unrounded fallback) is pinned by the
characterization golden; do not reorder operations.

The public servers are judged one by one: the loss of `public` is the pooled share, but never more than most of the
servers lose (`majority_loss`), so a level of it is reached only when more than half of them reach it. One silent server
is that server's trouble, not the line's. The cap is for servers that clearly differ: when the better ones have been losing
too in the last minute, it is the same loss on all of them, unevenly spread by chance, and the pooled share counts
(`_public_loss`). IPv4 and IPv6 are judged apart: `public` and `isp` hold the family that stands
for the line (`_by_family`: IPv4, or the only one configured), `public_v6` the IPv6 servers beside IPv4 ones.
rules.minor_fault reads what they leave out. With one public server there is nothing to compare it with: its loss counts,
unless it is the only IPv4 one while the provider's IPv4 hop and the IPv6 servers answer (`_line_share`).
"""

from dataclasses import dataclass, replace
from typing import Dict, List, Optional, Sequence, Tuple

from pengumon.engine.classifier_settings import ClassifierConfig
from pengumon.engine.prober_settings import DEFAULT_WINDOW_PROBES
from pengumon.engine.window import jitter as window_jitter, middle
from pengumon.incidents.model import StatusCode
from pengumon.incidents.spikes import STAGE_CATEGORIES
from pengumon.incidents.taxonomy import KINDS
from pengumon.models.probes import ProbeSample, TargetStats

AFFECTED_LATENCY_MS = 150  # internal (H9): a sample slower than this makes its target an affected one
SERVER_LOSS_PCT = 10.0  # a public server that loses this much is no judge of the DNS lookups sent to it (_judged_dns)
# servers that lose the same: the better half lost at least SHARED_LOSS_PCT of its kept probes (about a minute: a few lost
# ones, not one), and the worst one still answers more than SILENT_LOSS_PCT of its judged window
SHARED_LOSS_PCT = 8.0
SILENT_LOSS_PCT = 50.0
CATEGORIES = ("local", "gateway", "isp", "public", "dns")


@dataclass(frozen=True)
class CategoryMetrics:
    """Loss, latency and jitter of one target category, over the window (the last N probes) of each target."""

    category: str
    targets: Tuple[TargetStats, ...]  # enabled targets of the category, in stats order (not ipv6_unavailable)
    loss_pct: float
    latency_ms: Optional[float]  # the middle (lower median) answered latency of the window
    jitter_ms: Optional[float]  # the mean over the targets of each one's middle probe-to-probe change
    samples: int = 0  # this round's samples of the category (the fallback while targets have no history)
    losses: Tuple[float, ...] = ()  # each target's own loss, in `targets` order (0 without history)
    pooled_pct: float = 0.0  # the share of all the targets' probes lost (`loss_pct` before majority_loss)

    @property
    def measured(self) -> bool:
        """Whether anything in this category is probed. An unmeasured category reports 0 % loss, which must not
        be read as evidence that the segment is healthy."""
        return bool(self.targets) or self.samples > 0

    @property
    def primary(self) -> Optional[TargetStats]:
        """The target whose name and address appear in descriptions."""
        return self.targets[0] if self.targets else None

    def name(self, default: str) -> str:
        return self.primary.name if self.primary else default

    def address(self, default: str) -> str:
        return self.primary.address if self.primary else default


@dataclass(frozen=True)
class RoundMetrics:
    """The metrics of every category for one round. Holds live TargetStats: use within the round, never store."""

    local: CategoryMetrics
    gateway: CategoryMetrics
    isp: CategoryMetrics
    public: CategoryMetrics
    dns: CategoryMetrics
    failed_targets: Tuple[str, ...]
    # False in a round where DNS lookups are set up but none ran (prober.dns_interval_seconds is longer than the
    # round): the DNS figures are those of the last lookups, and the round says nothing new about them.
    dns_probed: bool = True
    # The IPv6 public servers, when IPv4 ones are configured too (else None: `public` holds the only family there is)
    public_v6: Optional[CategoryMetrics] = None
    # This round's probes of the path: (target, role, answered). A role is a category, or "public_v6" / "isp_v6"
    probes: Tuple[Tuple[TargetStats, str, bool], ...] = ()

    def is_loss_or_outage(self, status: StatusCode, config: ClassifierConfig) -> bool:
        """Packet loss or a hard outage, as opposed to pure latency / jitter."""
        degraded = config.degraded_loss_pct
        return (
            status == "down"
            or self.local.loss_pct >= degraded
            or self.gateway.loss_pct >= degraded
            or self.isp.loss_pct >= degraded
            or self.public.loss_pct >= degraded
            or self.dns.loss_pct >= config.dns_degraded_loss_pct
        )

    def isp_loss_only(self, config: ClassifierConfig) -> bool:
        """Loss only at the ISP hops while the LAN, modem, public internet and DNS answer."""
        degraded = config.degraded_loss_pct
        return (
            self.isp.loss_pct >= degraded and self.local.loss_pct < degraded and self.gateway.loss_pct < degraded
            and self.public.loss_pct < degraded and self.dns.loss_pct < config.dns_degraded_loss_pct
        )

    def peak_latency(self, kind: str) -> Optional[float]:
        """The slowest latest answered probe (ms) of the categories a latency verdict of `kind` is about (its stage's:
        incidents.spikes.STAGE_CATEGORIES), for the peak of a latency spike. None for a kind without a fixed stage or
        when none of them answered."""
        k = KINDS.get(kind)
        categories = STAGE_CATEGORIES.get(k.cause, ()) if k is not None and k.cause else ()
        values = [st.recent_latencies[-1] for c in categories for st in getattr(self, c).targets
                  if st.recent_latencies and st.recent_latencies[-1] is not None]
        return max(values) if values else None

    def upstream_issue(self, config: ClassifierConfig) -> bool:
        """Trouble upstream of the home network (starts the DNS cooldown)."""
        degraded = config.degraded_loss_pct
        latency = self.public.latency_ms
        return bool(
            self.gateway.loss_pct >= degraded
            or self.isp.loss_pct >= degraded
            or self.public.loss_pct >= degraded
            or (latency and latency > config.public_latency_spike_threshold_ms)
        )


def _fallback_loss(samples: Sequence[ProbeSample]) -> float:
    if not samples:
        return 0.0
    return (sum(1 for s in samples if not s.success) / len(samples)) * 100.0


def majority_loss(pooled: float, losses: Sequence[float]) -> float:
    """The pooled loss of several servers, capped at what most of them lose: of [100, 0, 0] it is 0, of [100, 100, 0]
    the pooled 66.7. The cap is the lower median, so a level is reached only when more than half of them reach it (of
    two servers, both)."""
    cap = middle(losses)
    return pooled if cap is None else min(pooled, cap)


def _public_loss(pooled: float, windows: Sequence[Sequence[Optional[float]]], kept: Sequence[Sequence[Optional[float]]]
                 ) -> float:
    """The loss of the public servers from their judged windows and everything `kept` of them (longer): capped at what most
    of them lose (majority_loss) unless they lose the same."""
    losses = [w.count(None) / len(w) * 100.0 for w in windows]
    before = middle([k.count(None) / len(k) * 100.0 for k in kept])
    if before is not None and before >= SHARED_LOSS_PCT and max(losses) < SILENT_LOSS_PCT:
        return pooled
    return majority_loss(pooled, [round(v, 1) for v in losses])


def _line_share(public: CategoryMetrics, isp: CategoryMetrics, v6: Optional[CategoryMetrics]) -> CategoryMetrics:
    """`public`, with no loss of the line when it is a single IPv4 server that fails alone: the provider's hop of the same
    family and the IPv6 servers lose less than half of what it does. (Without such a hop nothing shows that IPv4 works.)"""
    if len(public.targets) != 1 or v6 is None or not isp.targets:
        return public
    alone = max(isp.loss_pct, v6.loss_pct) < public.loss_pct / 2
    return replace(public, loss_pct=0.0) if alone else public


def _judged_dns(dns: List[TargetStats], servers: List[TargetStats], window: int) -> List[TargetStats]:
    """The DNS lookups to judge: one sent to a public server that is itself losing probes says nothing about DNS beyond
    that server, so it is left out while another lookup can be judged."""
    def loses(t: TargetStats) -> bool:
        w = t.recent_latencies[-window:]
        return bool(w) and w.count(None) / len(w) * 100.0 >= SERVER_LOSS_PCT

    lossy = {t.address for t in servers if loses(t)}
    if not lossy:
        return dns
    return [t for t in dns if t.address.rpartition(" @")[2] not in lossy] or dns


def _by_family(targets: Dict[str, List[TargetStats]]) -> Dict[str, List[TargetStats]]:
    """The targets by role: `public` and `isp` keep the family that stands for the line. With IPv4 public servers that is
    IPv4, and the IPv6 targets get roles of their own (public_v6, isp_v6), so IPv6 trouble is never read as the line's.
    With public servers of one family only, that family is all there is and every provider hop counts. Without any
    public server the IPv4 hops stand for the line (the IPv6 ones when there are no others)."""
    def split(category: str) -> Tuple[List[TargetStats], List[TargetStats]]:
        v4 = [t for t in targets[category] if getattr(t, "family", 4) != 6]
        return v4, [t for t in targets[category] if getattr(t, "family", 4) == 6]

    out = {**targets, "public_v6": [], "isp_v6": []}
    public4, public6 = split("public")
    isp4, isp6 = split("isp")
    if public4:
        out.update(public=public4, public_v6=public6, isp=isp4, isp_v6=isp6)
    elif not public6 and isp4:
        out.update(isp=isp4, isp_v6=isp6)
    return out


def category_metrics(
    category: str, targets: Sequence[TargetStats], fallback_samples: Sequence[ProbeSample],
    window: int = DEFAULT_WINDOW_PROBES,
) -> CategoryMetrics:
    """Metrics of one category over each target's last `window` probes (the public servers' loss: majority_loss).
    `fallback_samples` are this round's samples
    of the category, used for loss and latency while the targets have no history yet (jitter has no fallback)."""
    windows = [st.recent_latencies[-window:] for st in targets]
    total: List[Optional[float]] = [v for window in windows for v in window]

    losses = tuple(round(w.count(None) / len(w) * 100.0, 1) if w else 0.0 for w in windows)
    if not total:
        pooled = loss = _fallback_loss(fallback_samples)
    else:
        pooled = loss = round((total.count(None) / len(total)) * 100.0, 1)
        if category == "public":
            loss = _public_loss(pooled, [w for w in windows if w], [st.recent_latencies for st, w in zip(targets, windows) if w])

    valid = [v for window in windows for v in window if v is not None]
    if not valid:
        valid = [s.latency_ms for s in fallback_samples if s.success and s.latency_ms is not None]
    latency = round(middle(valid), 2) if valid else None

    jitters = [j for j in (window_jitter(w) for w in windows) if j is not None]
    jitter = round(sum(jitters) / len(jitters), 2) if jitters else None

    return CategoryMetrics(category, tuple(targets), loss, latency, jitter, len(fallback_samples), losses, pooled)


def round_metrics(stats: Dict[str, TargetStats], samples: List[ProbeSample],
                  window: int = DEFAULT_WINDOW_PROBES) -> RoundMetrics:
    """All category metrics for one round over each target's last `window` probes (classifier.window_probes), from
    one pass over the stats and one over the samples."""
    targets: Dict[str, List[TargetStats]] = {c: [] for c in CATEGORIES}
    for st in stats.values():
        # an IPv6 target while this host has no IPv6 is not probed: its last window is no evidence either way
        if st.enabled and st.category in targets and not st.ipv6_unavailable:
            targets[st.category].append(st)

    targets = _by_family(targets)
    targets["dns"] = _judged_dns(targets["dns"], targets["public"] + targets["public_v6"], window)
    role_of = {st.target_id: role for role, group in targets.items() for st in group}

    cat_samples: Dict[str, List[ProbeSample]] = {c: [] for c in targets}
    failed = []
    probes = []
    for s in samples:
        st = stats.get(s.target_id)
        quiet = st is not None and st.ignores_ping
        # an HTTP hop's time includes the server's own work and is not a round trip: only a failed request counts
        slow = bool(s.latency_ms and s.latency_ms > AFFECTED_LATENCY_MS) and not (st is not None and getattr(st, "probe", None) == "http")
        # a hop that ignores ping (engine.path_rules) is no affected target; no verdict reads this list, only `affected`
        if not quiet and (not s.success or slow):
            failed.append(s.target_id)
        if st is not None and st.category in CATEGORIES:
            role = role_of.get(s.target_id, st.category)
            cat_samples[role].append(s)
            probes.append((st, role, bool(s.success)))

    per = {c: category_metrics(c, targets[c], cat_samples[c], window) for c in CATEGORIES}
    dns_probed = any(t.target_id == s.target_id for s in cat_samples["dns"] for t in targets["dns"]) or not targets["dns"]
    v6 = category_metrics("public", targets["public_v6"], cat_samples["public_v6"], window) if targets["public_v6"] else None
    public = _line_share(per["public"], per["isp"], v6)
    return RoundMetrics(per["local"], per["gateway"], per["isp"], public, per["dns"], tuple(failed), dns_probed,
                        v6, tuple(probes))
