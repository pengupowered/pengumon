"""reports.render_dossier_markdown and the pure decisions of the dossier, on hand-built DossierFacts."""

import asyncio
import csv
import io
import time
from dataclasses import replace
from datetime import date, datetime, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from pengumon.capabilities.docsis import DocsisChannel, DocsisSignalSnapshot
from pengumon.incidents.outages import Drop, OutageBuilder, Rules
from pengumon.lines.docsis import channel_finding
from pengumon.reports.dossier import DossierFacts, _outage_loss, hop_note, render_dossier_markdown
from pengumon.reports import outages as outages_module
from pengumon.reports.outages import (_cell, home_repeat, outage_side, outages_csv, own_restarts, repeat_findings,
                                      repeats_at, restart_note)
from pengumon.reports.speed import summarize
from platform_helpers import skip_without_tzset

NOW = 1_760_000_000.0  # 2025-10-09 08:53:20 UTC


@pytest.fixture(autouse=True)
def utc_clock(monkeypatch):
    skip_without_tzset()
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def chan(i=1, direction="downstream", power=1.0, snr=38.0, unc=0):
    return DocsisChannel(channel_id=i, direction=direction, frequency_mhz=600.0 + i, power_dbmv=power, snr_db=snr,
                         modulation="QAM256", correcteds=7, uncorrectables=unc)


def hop(tid, lost=0, sent=1000):
    return {"target_id": tid, "sent": sent, "lost": lost, "loss_pct": round(lost / sent * 100.0, 2) if sent else 0.0,
            "avg_ms": 11.0, "max_ms": 40.0}


def facts(**changes) -> DossierFacts:
    base = DossierFacts(
        hours=24, now=NOW, total_incidents=0, total_dur_sec=0, total_dur_min=0.0, excluded=0, busy_pct=60.0,
        under_load=0, by_cause=[], hop_stats=[], primary=None, later_lossy=[], labels={}, names={},
        max_lan_loss=None, docsis_snapshot=None, snap_ok=False, has_window_snaps=False,
        unc_increase=0, degraded=[], rf_evidence=False, local_name="the local router",
        gw_name="the gateway")
    return replace(base, **changes)


def healthy_snapshot(**kw):
    return DocsisSignalSnapshot(timestamp=NOW - 60, status="healthy", downstream_power_avg=1.0, downstream_snr_avg=38.0,
                                upstream_power_avg=42.0, uncorrectables_total=1234, channels=[chan()], **kw)


def lines(f):
    return render_dossier_markdown(f).split("\n")


def test_an_empty_dossier_says_so_everywhere():
    text = render_dossier_markdown(facts())
    assert text.startswith("# Broadband Packet Loss Evidence Report\n**Generated:** 2025-10-09 08:53:20 UTC | "
                           "**Observation window:** past 24 hours\n**Local hardware:** no local or gateway probes")
    assert "- **Recorded incidents:** 0" in text and "- No single failing hop was isolated" in text
    assert "- No modem data: modem credentials are not configured in Pengumon." in text
    assert "- No modem data is available, so nothing can be said about the RF side." in text
    assert "No single failing hop could be isolated from the probe data." in text
    assert text.endswith("```")
    assert "By cause" not in text and "excluded" not in text and "event log" not in text
    assert "Speed" not in text                                           # no speed tests in the window: no section


def test_summary_lines_follow_the_counts():
    f = facts(total_incidents=3, total_dur_sec=185.0, total_dur_min=3.1, excluded=2, under_load=1, busy_pct=70.0,
              by_cause=[("isp_loss", 2, 1.5), ("dns_resolver_failure", 1, 1.6)])
    text = render_dossier_markdown(f)
    assert "- **Cumulative duration:** 3 minutes 5 seconds" in text
    assert "- **By cause:** isp_loss: 2 (1 minute 30 seconds), dns_resolver_failure: 1 (1 minute 36 seconds)" in text
    assert "- 1 of these occurred while the line was at 70% load or more." in text
    assert "- 2 events during heavy line load were excluded (expected)." in text
    assert "totaling" not in ticket(text)                                 # incidents of any place are not put to the provider


def test_the_primary_hop_is_named_with_its_label_and_later_loss_is_listed():
    stats = [hop("router"), hop("isp", lost=30), hop("cloud", lost=6)]
    primary = stats[1]
    f = facts(hop_stats=stats, primary=primary, later_lossy=[stats[2]], names={"router": "Router", "isp": "ISP Hub"},
              labels={"router": "Router (192.168.0.1)", "isp": "ISP Hub (198.51.100.4)", "cloud": "cloud"},
              max_lan_loss=0.0)
    text = render_dossier_markdown(f)
    assert "- **First hop with elevated loss:** ISP Hub (198.51.100.4) (3.0% loss)." in text
    assert "| Hop 1 | Router | 1000 | 0 | 0.0% | 11.0 ms | 40.0 ms | No material loss |" in text
    assert "| Hop 2 | ISP Hub | 1000 | 30 | 3.0% | 11.0 ms | 40.0 ms | First hop with elevated loss |" in text
    assert "| Hop 3 | cloud | 1000 | 6 | 0.6% | 11.0 ms | 40.0 ms | Elevated loss |" in text
    assert "also present at later hops (cloud), so it continues past that point." in text
    assert "- Loss first appears at ISP Hub (198.51.100.4)." in text
    assert "Loss is first elevated at ISP Hub (198.51.100.4): 3.0%." in text
    assert "(below the 0.5% threshold)" in text
    alone = render_dossier_markdown(replace(f, later_lossy=[]))
    assert "Later hops show no comparable loss." in alone and "also present at later hops" not in alone


def test_local_hardware_line_and_ticket_use_the_configured_names():
    f = facts(max_lan_loss=0.5, local_name="Orbi", gw_name="Hitron")
    text = render_dossier_markdown(f)
    assert "**Local hardware:** 0.5% worst loss across local and gateway hops (at or above the 0.5% threshold)" in text
    assert "Loss to Orbi and Hitron: at most 0.5%." in text


def test_modem_section_distinguishes_error_unconfigured_and_a_readable_modem():
    assert "The modem could not be read at the last poll." in render_dossier_markdown(
        facts(docsis_snapshot=DocsisSignalSnapshot(timestamp=NOW, status="error")))
    assert "credentials are not configured" in render_dossier_markdown(
        facts(docsis_snapshot=DocsisSignalSnapshot(timestamp=NOW, status="unconfigured")))
    snap = healthy_snapshot()
    text = render_dossier_markdown(facts(docsis_snapshot=snap, snap_ok=True, has_window_snaps=True, unc_increase=1500))
    assert "- Uncorrectable codewords since modem boot: 1,234" in text
    assert "- New uncorrectable codewords recorded in the window: 1,500" in text
    assert "- All bonded channels are within typical power and SNR ranges at the last poll." in text
    assert ("- The modem shows no RF impairment in the window: no channel outside typical levels and no new "
            "uncorrectable codewords.") in text
    assert "T3" not in text and "T4" not in text and "event log" not in text


def test_degraded_channels_are_tabled_worst_first_with_the_ticket_line():
    bad = chan(7, unc=900, snr=29.0)
    other = chan(9, direction="upstream", power=50.0, snr=None)
    snap = healthy_snapshot().model_copy(update={"channels": [bad, other, chan(1)]})
    f = facts(docsis_snapshot=snap, snap_ok=True, degraded=[(bad, "High uncorrectable count"), (other, "High upstream power")],
              rf_evidence=True, unc_increase=40)
    text = render_dossier_markdown(f)
    assert "| Downstream | `7` | 607.0 MHz | QAM256 | 1.0 dBmV | 29.0 dB | 7 | 900 | High uncorrectable count |" in text
    assert "| Upstream | `9` | 609.0 MHz | QAM256 | 50.0 dBmV | - | 7 | 0 | High upstream power |" in text
    assert "2 of 3 channels are outside typical levels; the most affected is downstream channel 7." in text
    assert "- The modem reports RF-level signs: 2 channel(s) outside typical levels; 40 new uncorrectable codewords " \
           "in the window." in text
    assert "Modem: downstream channel 7 at 607.0 MHz is outside typical levels (2 channel(s) in total)." in text
    assert "Modem: 40 new uncorrectable codewords in the window." in text
    assert "Request: please check the line (tap, drop, connectors) for RF impairment." in text


def test_rendering_does_not_modify_the_facts():
    f = facts(hop_stats=[hop("a", lost=10)], primary=hop("a", lost=10), labels={"a": "A"})
    before = repr(f)
    render_dossier_markdown(f)
    assert repr(f) == before


@pytest.mark.parametrize("channel, finding", [
    (chan(unc=501), "High uncorrectable count"),
    (chan(unc=500), "Uncorrectables present"),
    (chan(unc=101, snr=40.0), "Uncorrectables present"),
    (chan(unc=900, snr=20.0), "High uncorrectable count"),
    (chan(snr=32.9), "Low SNR"),
    (chan(direction="upstream", power=49.1, snr=40.0), "High upstream power"),
    (chan(direction="upstream", power=37.9, snr=40.0), "Low upstream power"),
    (chan(direction="upstream", power=50.0, snr=30.0), "Low SNR"),
    (chan(power=-8.5, snr=40.0), "Power level out of range"),
    (chan(unc=0, snr=None, power=9.0), "Power level out of range"),
])
def test_channel_finding_takes_the_first_matching_reason(channel, finding):
    assert channel_finding(channel) == finding


def test_hop_note():
    primary = hop("b", lost=30)
    assert hop_note(primary, primary) == "First hop with elevated loss"
    assert hop_note(hop("c", lost=5), primary) == "Elevated loss"      # exactly 0.5 %
    assert hop_note(hop("c", lost=4), primary) == "No material loss"
    assert hop_note(hop("b", lost=30), None) == "Elevated loss"


def test_the_dossier_says_which_side_stopped_answering_and_never_calls_gateway_loss_a_line_fault():
    """The gateway is probed on its home-side address, which does not use the line: loss starting there is the
    gateway's, and the line check is asked for only on the modem's RF signs. Loss starting at the provider's first
    router while the gateway answers is the line or that router."""
    gw = hop("gateway", lost=50)
    at_gateway = render_dossier_markdown(facts(hop_stats=[gw], primary=gw, primary_place="gateway",
                                               labels={"gateway": "Modem"}, by_cause=[("gateway", 2, 3.0)]))
    assert "the gateway itself stopped answering" in at_gateway and "not answering on its home side: 2 (3 minutes)" in at_gateway
    assert "the gateway answered" not in at_gateway and "check the line" not in at_gateway
    first = hop("isp", lost=50)
    at_isp = render_dossier_markdown(facts(hop_stats=[first], primary=first, primary_place="first_isp",
                                           labels={"isp": "Hub"}, rf_evidence=True, unc_increase=40))
    assert "the provider's first router, while the gateway answers: the line or that router" in at_isp
    assert "point to the line itself" in at_isp and "Request: please check the line" in at_isp


def test_the_dossier_reads_as_words_in_the_viewers_zone():
    from zoneinfo import ZoneInfo
    gone = hop("a")
    f = facts(zone=ZoneInfo("America/New_York"), hours=1, total_incidents=1, total_dur_sec=0, excluded=1,
              hop_stats=[gone], names={"a": "Hop 3: Example ISP"})
    text = render_dossier_markdown(f)
    assert "**Generated:** 2025-10-09 04:53:20 EDT | **Observation window:** past 1 hour" in text
    assert "- **Cumulative duration:** none" in text
    assert "- 1 event during heavy line load was excluded (expected)." in text
    assert "| Hop 1 | Example ISP |" in text and "Hop 3" not in text
    assert "recorded no outage at the line or in the provider's network." in text


def test_the_dossier_and_the_ai_pack_judge_a_channel_by_one_set_of_findings(monkeypatch):
    """docsis.channel_findings is the one judgment: the dossier's reason is its first, the pack's text every one of
    them worst first, and both follow its named thresholds."""
    from pengumon.lines import docsis
    from pengumon.lines.docsis_contrib import _finding
    worst = chan(unc=900, snr=29.0)
    assert channel_finding(worst) == "High uncorrectable count"
    assert _finding(worst, docsis.DEFAULT_LEVELS) == ("SNR below 30 dB (errors likely); high uncorrectable count since "
                                                      "the modem started")
    some = chan(unc=300)
    assert channel_finding(some) == "Uncorrectables present" and docsis.is_degraded(some)
    monkeypatch.setattr(docsis, "UNCORRECTABLES_HIGH", 200)
    assert channel_finding(some) == "High uncorrectable count"
    assert _finding(some, docsis.DEFAULT_LEVELS) == "High uncorrectable count since the modem started"
    monkeypatch.setattr(docsis, "UNCORRECTABLES_LISTED", 400)
    assert not docsis.is_degraded(chan(unc=150)) and channel_finding(chan(unc=150)) == "Power level out of range"


def speed_rows(n=30, low=4, low_mbps=100.0, mbps=212.0):
    """`n` finished tests, `low` of them at `low_mbps` (the rest at `mbps`), 19 Mbps up, 10 ms idle and 50 ms loaded."""
    return [{"status": "ok", "down_mbps": low_mbps if k < low else mbps, "up_mbps": 19.0, "idle_ms": 10.0,
             "loaded_down_ms": 50.0, "loaded_up_ms": 30.0} for k in range(n)]


def test_the_speed_section_states_the_tests_against_the_plan():
    rows = speed_rows() + [{"status": "failed", "down_mbps": None, "up_mbps": None},
                           {"status": "skipped", "down_mbps": None, "up_mbps": None}]
    text = render_dossier_markdown(facts(speed=summarize(rows, 300.0, 20.0)))
    section = text.split("## Speed tests\n")[1].split("\n## ")[0]
    assert section.splitlines() == [
        "- **Tests in the window:** 32 tests (30 ok, 1 failed, 1 skipped)",
        "- Download: median 212 of 300 Mbps (71 %), lowest 100 Mbps",
        "- Upload: median 19 of 20 Mbps (95 %), lowest 19 Mbps",
        "- Measured by the test alone (one server; no router reading of the line)",
        "- 4 of 30 tests under 50 % of the plan speed",
        "- Latency under load: median 40 ms added, bufferbloat grade B"]
    assert text.index("## 3. Modem") < text.index("## Speed tests") < text.index("## 4. What the data shows")
    assert ("Speed tests (32 tests (30 ok, 1 failed, 1 skipped)): download: median 212 of 300 Mbps (71 %); upload: "
            "median 19 of 20 Mbps (95 %); 4 of 30 tests under 50 % of the plan speed.") in text.split("```text")[1]


def test_the_under_count_looks_at_both_directions_and_each_test_counts_once():
    rows = speed_rows(10, low=0) + [{"status": "ok", "down_mbps": 100.0, "up_mbps": 5.0},   # both under: one test
                                    {"status": "ok", "down_mbps": 300.0, "up_mbps": 9.0},   # upload alone
                                    {"status": "ok", "down_mbps": 150.0, "up_mbps": 10.0}]  # exactly 50 %: not under
    s = summarize(rows, 300.0, 20.0)
    assert (s.measured, s.under) == (13, 2)
    assert summarize(speed_rows(), None, None).under == 0                      # no plan: nothing to be under


def test_without_a_plan_speed_the_section_says_so_and_a_partial_test_still_counts():
    rows = speed_rows(3, low=0) + [{"status": "partial", "down_mbps": 90.0, "up_mbps": None}]
    text = render_dossier_markdown(facts(speed=summarize(rows, None, None)))
    assert "- **Tests in the window:** 4 tests (3 ok, 1 partial)" in text
    assert "- Download: median 212 Mbps, lowest 90 Mbps" in text and "of the plan speed" not in text
    assert "No plan speed is set in Pengumon (Settings > Your line)" in text


def test_tests_that_measured_nothing_say_so():
    text = render_dossier_markdown(facts(speed=summarize([{"status": "skipped", "down_mbps": None, "up_mbps": None}],
                                                         300.0, 20.0)))
    assert "- **Tests in the window:** 1 test (1 skipped)" in text and "- No test measured a speed." in text
    assert "Speed tests (" not in text.split("```text")[1]                      # nothing to put in the ticket


def outage(start, end, drops, down, maintenance=False, ongoing=False, side="provider", places=("line",)):
    return {"id": 1, "start_time": start, "end_time": None if ongoing else end, "ongoing": ongoing, "settling": False,
            "duration_seconds": (NOW if ongoing else end) - start, "down_seconds": down, "affected_seconds": down,
            "drops": drops, "critical_drops": drops, "severity": "critical", "places": list(places), "title": "t",
            "cause_code": "access_line_drop", "likely_maintenance": maintenance, "incident_ids": [1], "side": side}


def ticket(text):
    return text.split("```text")[1]


def test_the_dossier_leads_with_the_providers_outages_newest_first():
    start = NOW - 20 * 3600          # 2025-10-08 12:53:20 UTC
    one = outage(start, start + 1500, 7, 840.0, maintenance=True, places=("line", "isp"))
    lone = outage(NOW - 3600, NOW - 3590, 1, 10.0)
    text = render_dossier_markdown(facts(outages=[one, lone]))
    summary = text.split("## 1. Summary\n")[1]
    assert summary.startswith("- **Outages at the line or in the provider's network:** 2, fully down 14 minutes 10 "
                              "seconds in total")
    first = "  - Oct 9 07:53:20 to 07:53:30 (10 seconds): down 10 seconds, line"
    second = ("  - Oct 8 12:53:20 to 13:18:20 (25 minutes): down 14 minutes, 7 drops, line and provider network, "
              "likely maintenance")
    assert summary.index(first) < summary.index(second) < summary.index("- **Recorded incidents:**")
    assert "recorded 2 outages at the line or in the provider's network" in ticket(text) and first[4:] in ticket(text)
    assert "Request: please check your side (line, local node, network) for these times." in ticket(text)


def test_outages_at_home_are_counted_but_never_put_to_the_provider():
    home = outage(NOW - 3600, NOW - 3000, 2, 120.0, side="home", places=("router",))
    other = outage(NOW - 7200, NOW - 7100, 1, 100.0, side="other", places=("dns",))
    text = render_dossier_markdown(facts(outages=[other, home], total_incidents=3, total_dur_sec=700.0))
    assert "- **Outages at the line or in the provider's network:** none in this window." in text
    assert ("- **Outages that started at home (router or modem), not part of this request:** 1, fully down 2 minutes "
            "in total.") in text
    assert "DNS lookups or public servers only (no place shown):** 1, fully down 1 minute 40 seconds in total." in text
    assert "recorded no outage at the line or in the provider's network." in ticket(text)
    assert "incident" not in ticket(text) and "07:53" not in ticket(text) and "Request:" not in ticket(text)
    assert "no hop's loss exceeds" not in ticket(text) and "No single failing hop" not in ticket(text)


def test_an_outage_near_a_restart_has_its_own_line_and_is_not_put_to_the_provider():
    near = outage(NOW - 3600, NOW - 3590, 1, 0.0, side="restart")
    near["restart"] = "began 5 minutes after the router restarted"
    text = render_dossier_markdown(facts(outages=[near]))
    assert ("- **Short outages right after a restart of your own router or modem, not part of this request:** 1, never fully down.\n"
            "  - Oct 9 07:53:20 to 07:53:30 (10 seconds): degraded, not fully down, line; began 5 minutes after the "
            "router restarted") in text
    assert "recorded no outage at the line or in the provider's network." in ticket(text)
    assert "07:53" not in ticket(text) and "restart" not in ticket(text) and "Request:" not in ticket(text)


def test_a_long_list_of_outages_is_cut_and_says_so():
    many = [outage(NOW - 100_000 + i * 1000, NOW - 100_000 + i * 1000 + 30, 1, 30.0) for i in range(23)]
    text = render_dossier_markdown(facts(outages=many))
    assert text.split("```text")[0].count("\n  - Oct") == 20 and "3 older ones are not listed here" in text
    assert ticket(text).count("\n  Oct") == 10 and "and 13 earlier ones." in ticket(text)


def test_an_outage_degraded_ongoing_or_overnight_says_so_and_no_outages_adds_no_line():
    start = NOW - 3600
    assert "Oct 9 07:53:20 and still going (1 hour): down 1 minute, 2 drops" in render_dossier_markdown(
        facts(outages=[outage(start, NOW, 2, 60.0, ongoing=True)]))
    night = NOW - 22 * 3600           # 10:53 the day before; ends the next day
    assert "Oct 8 10:53:20 to Oct 9 08:53:20 (22 hours): degraded, not fully down" in render_dossier_markdown(
        facts(outages=[outage(night, NOW, 1, 0.0)]))
    assert "Outages" not in render_dossier_markdown(facts())


def test_the_loss_during_the_outages_leads_the_table_the_findings_and_the_ticket():
    """A week's average hides a short outage: the text goes by the outage minutes and does not argue against itself."""
    week = [hop("router", sent=600_000), hop("isp", lost=60, sent=600_000), hop("cloud", lost=60, sent=600_000)]
    during = [hop("router", sent=480), hop("isp", lost=240, sent=480), hop("cloud", lost=240, sent=480)]
    f = facts(hours=168, hop_stats=week, outages=[outage(NOW - 3600, NOW - 3130, 1, 470.0)],
              outage_hop_stats=during, outage_primary=during[1], outage_primary_place="first_isp",
              outage_later_lossy=[during[2]], outage_max_router_loss=0.0,
              outage_starts=[("first_isp", "isp", 1)], max_lan_loss=0.0,
              names={"router": "Router", "isp": "Hub", "cloud": "cloud"},
              labels={"router": "Router", "isp": "Hub", "cloud": "cloud"})
    text = render_dossier_markdown(f)
    assert ("- **Where loss starts, outage by outage:** at the provider's first router (Hub) in 1 of 1. Section 2 "
            "lists") in text
    assert "| Hop | Target | Sent | Lost | Loss % | During outages | Avg RTT | Max RTT | Note |" in text
    assert "| Hop 2 | Hub | 600000 | 60 | 0.01% | 50.0% | 11.0 ms | 40.0 ms | Loss during outages starts here most often |" in text
    assert "| Hop 1 | Router | 600000 | 0 | 0.0% | 0.0% | 11.0 ms | 40.0 ms | No material loss during outages |" in text
    assert "No single failing hop" not in text and "did not isolate" not in text
    assert "- During the outages loss most often starts at Hub, the provider's first router" in text
    assert "Where loss starts, outage by outage: at the provider's first router (Hub) in 1 of 1." in ticket(text)
    assert "Loss to the local router during them: 0.0%." in ticket(text)
    mixed = render_dossier_markdown(replace(f, outages=f.outages * 4,
                                            outage_starts=[("internet", "cloud", 2), ("gateway", "router", 1)]))
    assert ("outage by outage: past the provider's routers (cloud) in 2 of 4, at the modem (Router) in 1; 1 shows no "
            "packet loss to place.") in ticket(mixed)


def test_a_hop_probed_by_a_socket_is_named_in_the_table_and_the_probes_sentence_changes_only_then():
    stats = [hop("router"), hop("web", lost=30)]
    plain = render_dossier_markdown(facts(hop_stats=stats, names={"router": "Router", "web": "Web"}))
    assert "Probes are ICMP/DNS requests sent about once per second" in plain and "probed by" not in plain
    f = facts(hop_stats=stats, names={"router": "Router", "web": "Web"}, probes={"web": "TCP port 443"})
    text = render_dossier_markdown(f)
    assert "Probes are ICMP echo requests (TCP connections or HTTP requests for the hops noted) and DNS requests" in text
    assert "| No material loss |" in text and "Elevated loss; probed by TCP port 443 |" in text
    quiet = facts(hop_stats=stats, ignoring=frozenset({"web"}), probes={"web": "TCP port 443"})
    assert hop_note(stats[1], None, quiet.ignoring, probe="TCP port 443") == \
        "Ignores its probe (later hops answer, so traffic passes); not counted"
    assert hop_note(stats[1], None, quiet.ignoring) == "Ignores ping (later hops answer, so traffic passes); not counted"


async def test_one_outage_that_took_the_modem_down_does_not_move_the_start_of_the_others():
    """Judged outage by outage: pooled, the modem's loss in the one long outage would be the first to stand out."""
    long, short = outage_of(1, 600, 900), [outage_of(i, i * 3600, i * 3600 + 30) for i in (2, 3)]

    class Minutes:
        async def get_hop_stats(self, start, end):
            if start < 3600:
                return [hop("router", sent=600), hop("gateway", lost=300, sent=600), hop("isp", lost=310, sent=600)]
            return [hop("router", sent=60), hop("gateway", sent=60), hop("isp", lost=30, sent=60)]

    cats = {"router": "local", "gateway": "gateway", "isp": "isp"}
    found = await _outage_loss(Minutes(), list(cats), [long, *short], 20_000.0, cats, frozenset(), 0.5)
    assert found["outage_primary"]["target_id"] == "isp"
    assert found["outage_starts"] == [("first_isp", "isp", 2), ("gateway", "gateway", 1)]
    assert found["outage_primary_place"] == "first_isp"


def outage_of(i, start, end):
    return OutageBuilder(Drop(i, float(start), float(end), "critical", "line", "t", "access_line_drop"))


def test_what_failed_first_decides_whose_outage_it_is():
    def built(*drops):
        out = OutageBuilder(Drop(1, drops[0][1], drops[0][1] + 60, drops[0][2], drops[0][0], "t", "c"))
        for place, start, severity in drops[1:]:
            out.add(Drop(2, start, start + 60, severity, place, "t", "c"))
        return outage_side(out)

    assert built(("gateway", 0, "critical"), ("line", 30, "critical")) == "home"
    assert built(("line", 0, "critical"), ("gateway", 30, "critical")) == "provider"
    assert built(("dns", 0, "critical"), ("isp", 5, "critical")) == "provider"
    assert built(("router", 0, "critical")) == "home"
    assert built(("dns", 0, "critical")) == "other"
    assert built(("gateway", 0, "warning"), ("line", 300, "critical")) == "provider"  # a slow modem is no outage's start


def test_the_csv_has_one_row_per_outage_with_offsets_and_no_names_or_formulas():
    zone = ZoneInfo("America/New_York")
    first = OutageBuilder(Drop(1, NOW - 3600, NOW - 3500, "critical", "router", "Hop 1: Kitchen Mesh Disconnect", "=cmd|x"))
    going = OutageBuilder(Drop(2, NOW - 60, None, "warning", "line", "Line or Acme Hub Packet Loss", "access_line_drop"))
    text = outages_csv([first, going], Rules(), zone, NOW)
    header, one, two = list(csv.reader(io.StringIO(text)))
    assert header == ["start", "end", "duration_seconds", "down_seconds", "drops", "severity", "where", "cause",
                      "title", "likely_maintenance", "own_restart",
                      "repeats_at"]
    assert one == ["2025-10-09T03:53:20-04:00", "2025-10-09T03:55:00-04:00", "100", "100", "1", "critical", "router",
                   "'=cmd|x", "Router outage", "no", "", ""]
    assert two[1] == "" and two[2] == "60" and two[8] == "Line packet loss"
    assert "Kitchen" not in text and "Acme" not in text and "\r\n" in text
    for start in "+-@\t":
        assert _cell(start + "1") == "'" + start + "1"
    assert _cell("line; isp") == "line; isp" and _cell(5) == 5


@pytest.mark.parametrize("who", ["router", "modem"])
def test_a_short_outage_right_after_a_restart_is_noted_by_when_the_device_was_up_again(who):
    start, end = 10_000.0, 10_100.0
    note = lambda boot, until=end: restart_note(start, until, [(boot, who)])
    assert note(start - 300) == f"began 5 minutes after the {who} restarted"
    assert note(start - 20) == f"began less than a minute after the {who} restarted"
    assert note(end - 600) == f"began 8 minutes after the {who} restarted" and note(end - 601) is None
    # restarted because the line was down, or an outage that went on: the provider's
    assert note(start) is None and note(start + 30) is None and note(end) is None
    assert note(start - 300, until=start + 7200) is None


def test_the_nearest_restart_is_named():
    assert restart_note(10_000.0, 10_100.0, []) is None
    assert restart_note(10_000.0, 10_100.0, [(9_500.0, "router"), (9_940.0, "modem"), (10_050.0, "router")]) == \
        "began 1 minute after the modem restarted"


async def test_restarts_come_from_the_stored_events_of_the_devices_shown():
    class Events:
        async def get_device_events(self, device_id, start, end):
            assert (start, end) == (400.0, 9000.0)
            return [("gw", 700.0, "restarted", {"boot_at": 650}), ("ap", 900.0, "restarted", {"boot_at": 800}),
                    ("ap", 950.0, "wan_link", {"old": 1000, "new": 0}), ("ap", 990.0, "restarted", {})]

    assert await own_restarts(Events(), 1000.0, 9000.0, {"gw"}) == [(650.0, "modem"), (800.0, "router")]
    assert await own_restarts(Events(), 1000.0, 9000.0, {"gw"}, event_devices={"gw"}) == [(650.0, "modem")]
    assert await own_restarts(Events(), 1000.0, 9000.0, event_devices=set()) == []
    assert await own_restarts(object(), 1000.0, 9000.0) == []


def repeat_case(start=None, seconds=60.0, ids=(1, 2), **changes):
    """An outage at 04:52 New York time and the finding that holds it."""
    zone = ZoneInfo("America/New_York")
    start = datetime(2025, 10, 7, 4, 52, 30, tzinfo=zone).timestamp() if start is None else start
    o = {"start_time": start, "end_time": start + seconds, "duration_seconds": seconds, "incident_ids": list(ids)}
    finding = {"time": "04:52", "rhythm": "every second day", "line_busy": True, "device": None, "incident_ids": [1, 2, 3],
               "busy_days": [date(2025, 10, 5).toordinal(), date(2025, 10, 7).toordinal()], **changes}
    return o, [finding], zone


def test_a_short_outage_in_a_busy_repeating_time_on_a_burst_day_is_the_homes_own():
    assert home_repeat(*repeat_case()) == "04:52, every second day"
    assert home_repeat(*repeat_case(line_busy=None, device={"label": "TV"})) == "04:52, every second day"
    assert home_repeat(*repeat_case(seconds=119.0)) == "04:52, every second day"


@pytest.mark.parametrize("case", [
    {"line_busy": None},                                      # no known cause
    {"line_busy": False},
    {"ids": (1, 4)},                                          # an incident the finding does not hold
    {"busy_days": [date(2025, 10, 5).toordinal()]},           # no burst that day
    {"seconds": 120.0},                                       # a real outage at 04:52
])
def test_each_condition_alone_keeps_the_outage_with_the_provider(case):
    assert home_repeat(*repeat_case(**case)) is None


def test_an_outage_still_going_on_stays_with_the_provider():
    o, findings, zone = repeat_case()
    assert home_repeat({**o, "end_time": None}, findings, zone) is None


def test_a_time_beside_midnight_belongs_to_the_day_whose_time_it_is():
    zone = ZoneInfo("America/New_York")
    before = datetime(2025, 10, 6, 23, 59, 30, tzinfo=zone).timestamp()
    o, findings, _ = repeat_case(before, time="00:00", busy_days=[date(2025, 10, 7).toordinal()])
    assert home_repeat(o, findings, zone) == "00:00, every second day"


def test_the_csv_column_names_the_time_for_any_outage_with_a_drop_in_a_finding():
    _, findings, _ = repeat_case()
    assert repeats_at([3, 9], findings) == "04:52, every second day"
    assert repeats_at([9], findings) == "" and repeats_at([1], []) == ""


def test_the_dossier_lists_the_repeating_ones_apart_as_a_likelihood():
    at = outage(NOW - 3600, NOW - 3590, 1, 10.0, side="repeat")
    at["repeat"] = "04:52, every second day"
    text = render_dossier_markdown(facts(outages=[at]))
    assert ("- **Part of a time that repeats while your home uses the line heavily, not part of this request:** 1, fully "
            "down 10 seconds in total. Probably a device or job at home; the timing fits, which is no proof.") in text
    assert "; repeats at 04:52, every second day" in text
    assert "recorded no outage" in ticket(text) and "04:52" not in ticket(text)


@pytest.mark.parametrize("finder", ["fails", "hangs"])
async def test_a_finder_that_fails_or_hangs_leaves_every_outage_where_it_was(monkeypatch, finder):
    async def broken(*args, **kwargs):
        if finder == "hangs":
            await asyncio.sleep(3)
            return [{"time": "04:52"}]
        raise RuntimeError("no")

    monkeypatch.setattr(outages_module, "repeating_times", broken)
    monkeypatch.setattr(outages_module, "REPEATS_TIMEOUT", 0.05)
    assert await repeat_findings(SimpleNamespace(brief_losses_between=None), timezone.utc, NOW) == []
