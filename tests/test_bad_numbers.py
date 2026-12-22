"""Infinite, NaN and absurd figures from a device (a broken or hostile modem or router): the figure is missing, the rest
of the poll stays, and no answer or page fails over one that an older version stored."""

import json
import time

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from pengumon.capabilities import Capability
from pengumon.config import AppConfig
from pengumon.db.repository import DatabaseRepository
from pengumon.db.samples import LineSample
from pengumon.devices.registry import DeviceRegistry
from pengumon.drivers.asuswrt_parse import _parse_client_list, _parse_mem, _parse_mesh_nodes
from pengumon.drivers.xfinity_xb import XfinityXbDriver
from pengumon.lines.docsis import DocsisHistory
from pengumon.main import app, security_config
from pengumon.reports.dossier import build_dossier

from device_helpers import build_modem, modem_config
from test_docsis import _collector
from test_router import CPU, MEM, NETDEV, _driver

HUGE = "9" * 400          # float() makes it inf
LONG = "1" * 5000         # int() refuses over 4300 digits


def _page(power=("1.0", "2.0"), snr=("38.0", "37.0"), freq="600000000", corrected="5", uncorrectable="6"):
    cells = lambda values: "".join(f"<td>{v}</td>" for v in values)
    return f"""<html><table>
    <tr><th class="row-label">Downstream</th></tr>
    <tr><th class="row-label">Channel ID</th>{cells(("1", "2"))}</tr>
    <tr><th class="row-label">Frequency</th>{cells((f"{freq} Hz", "606000000 Hz"))}</tr>
    <tr><th class="row-label">Power Level</th>{cells(f"{p} dBmV" for p in power)}</tr>
    <tr><th class="row-label">SNR</th>{cells(f"{s} dB" for s in snr)}</tr>
    <tr><th class="row-label">CM Error Codewords</th></tr>
    <tr><th class="row-label">Channel ID</th>{cells(("1", "2"))}</tr>
    <tr><th class="row-label">Correctable Codewords</th>{cells((corrected, "0"))}</tr>
    <tr><th class="row-label">Uncorrectable Codewords</th>{cells((uncorrectable, "0"))}</tr>
    </table></html>"""


def _strict(model) -> str:
    return json.dumps(model.model_dump(), allow_nan=False)  # as the API's answers are made


@pytest.mark.parametrize("figure", [HUGE, "500"])
def test_the_modem_parser_drops_a_figure_no_channel_can_have(figure):
    channels = XfinityXbDriver._parse_channels(_page(power=(figure, "2.0")))
    assert [(c.channel_id, c.power_dbmv) for c in channels] == [(2, 2.0)]  # without a power it is no channel
    channels = XfinityXbDriver._parse_channels(_page(snr=(figure, "37.0"), freq=HUGE, corrected=HUGE,
                                                     uncorrectable=HUGE))
    assert [(c.channel_id, c.snr_db, c.frequency_mhz, c.correcteds, c.uncorrectables) for c in channels] == [
        (1, None, 0.0, 0, 0), (2, 37.0, 606.0, 0, 0)]


def test_the_modem_parsers_other_layout_drops_them_too():
    row = "<tr><td>{}</td><td>Locked</td><td>QAM256</td><td>600000000 Hz</td><td>{} dBmV</td><td>{} dB</td><td>{}</td><td>0</td></tr>"
    page = "<table>" + row.format(1, HUGE, "38", 0) + row.format(2, "1.0", HUGE, HUGE) + "</table>"
    channels = XfinityXbDriver._parse_channels(page)
    assert [(c.channel_id, c.power_dbmv, c.snr_db, c.correcteds) for c in channels] == [(2, 1.0, None, 0)]


async def test_a_modem_poll_with_a_bad_figure_keeps_the_rest():
    snap = await _collector(page=_page(power=(HUGE, "2.0"), uncorrectable=HUGE)).poll(force=True)
    assert snap.status == "healthy" and snap.downstream_power_avg == 2.0 and len(snap.channels) == 1
    _strict(snap)


def _row(channel_id, power, snr, uncorrectables=0, frequency=600.0):
    return [channel_id, "d", frequency, power, snr, "QAM256", 0, uncorrectables, 0, {}]


async def test_bad_figures_already_stored_break_no_answer(tmp_path, app_state, monkeypatch):
    monkeypatch.setattr(security_config, "access_token", "")
    repo = DatabaseRepository(db_path=str(tmp_path / "m.db"))
    await repo.initialize()
    inf = float("inf")
    detail = json.dumps({"v": 1, "ch": [_row(1, inf, 38.0), _row(2, 1.5, float("nan"), 10 ** 30, inf),
                                        _row(3, 1.0, 37.0), _row(inf, 1.0, 37.0)]})
    summary = json.dumps({"ds_power": inf, "ds_snr": float("nan"), "us_power": 1e300})
    now = time.time()
    await repo.insert_line_sample(LineSample(device_id="modem", ts=now - 60, technology="docsis", status="healthy",
                                             errors_total=0, errors_recent=0, summary=summary, detail=detail))
    modem = build_modem(repo)
    app_state.repository, app_state.devices = repo, DeviceRegistry([modem])

    history = DocsisHistory(repo, "modem")
    snap = await history.get_latest_docsis_snapshot()
    assert [(c.channel_id, c.snr_db, c.frequency_mhz, c.uncorrectables) for c in snap.channels] == [
        (2, None, 0.0, None), (3, 37.0, 600.0, 0)]
    assert (snap.downstream_power_avg, snap.downstream_snr_avg, snap.upstream_power_avg) == (None, None, None)
    _strict(snap)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        res = await ac.get("/api/devices/modem/channels/history")
    assert res.status_code == 200, res.text
    assert [row[1:5] for row in res.json()["rows"]] == [["d", 2, 1.5, None], ["d", 3, 1.0, 37.0]]

    text = (await build_dossier(repo, app_state.config or AppConfig(targets=[], devices=[modem_config()]), 24,
                                line=history))["formatted_markdown"]
    assert " inf " not in text and "nan dB" not in text


def _client_entry(n, **fields):
    mac = f"AA:AA:AA:AA:AA:0{n}"
    return mac, {"mac": mac, "isOnline": "1", "isWL": "1", "name": f"c{n}", "rssi": "-60", "curTx": "400",
                 "curRx": "300", "wlConnectTime": "01:02:03", **fields}


async def test_one_client_with_absurd_figures_does_not_fail_the_routers_poll():
    entries = dict([_client_entry(1, rssi="-inf", curTx="inf", curRx="nan", wlConnectTime=f"{LONG}:00:00"),
                    _client_entry(2, curTx="1e999", rssi="-99999", wlConnectTime=f"{'9' * 4000}:00:00"),
                    _client_entry(3)])
    body = json.dumps({**NETDEV, **CPU, **MEM, "get_clientlist": entries})

    def handler(request):
        if request.url.path.endswith("appGet.cgi"):
            return httpx.Response(200, text=body)
        return httpx.Response(404)

    result = await _driver(handler).poll()
    assert {Capability.WAN_COUNTERS, Capability.ROUTER_SYSTEM, Capability.CLIENT_INVENTORY} <= set(result.readings)
    first, second, third = result.readings[Capability.CLIENT_INVENTORY].clients
    assert (first.rssi_dbm, first.link_tx_mbps, first.link_rx_mbps, first.connected_s) == (None, None, None, None)
    assert (second.rssi_dbm, second.link_tx_mbps, second.connected_s) == (None, None, None)
    assert (third.rssi_dbm, third.link_tx_mbps, third.connected_s) == (-60, 400.0, 3723)


def test_a_nodes_signal_and_the_memory_figure_are_bounded():
    node = {"mac": "AA:BB:CC:DD:EE:01", "model_name": "n", "pap5g": "AA:BB:CC:DD:EE:02", "rssi5g": "inf"}
    infos, _ = _parse_mesh_nodes(json.dumps({"get_cfg_clientlist": [node]}))
    assert infos[0].rssi_dbm is None and infos[0].backhaul == "wifi"
    assert _parse_mem("mem_total:1,mem_used:99999999999999999999") is None
    assert _parse_client_list(json.dumps({"get_clientlist": dict([_client_entry(1, curTx="-1")])})).clients[0].link_tx_mbps is None
