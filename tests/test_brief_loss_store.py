"""Brief losses in the database (db/brief_losses.py, schema v27), their retention, and where they are counted: GET
/api/brief-losses, /api/report, the dossier, the AI pack and the MCP `incidents` tool."""

import sqlite3
import time

import pytest

from pengumon.db import migrations
from pengumon.db.repository import DatabaseRepository
from pengumon.db.storage_stats import KIND_OF_TABLE
from pengumon.incidents.brief_losses import BriefLoss

from test_latency_spike_store import DAY, T, _client, _open, served  # noqa: F401  (fixtures)


async def test_v27_adds_the_table_to_a_v26_database_and_leaves_its_incidents_alone(tmp_path, monkeypatch):
    path = str(tmp_path / "v26.db")
    full = migrations.MIGRATIONS
    monkeypatch.setattr(migrations, "MIGRATIONS", full[:26])
    monkeypatch.setattr(migrations, "LATEST_VERSION", 26)
    assert await migrations.migrate(path) == 26
    con = sqlite3.connect(path)
    assert not con.execute("SELECT name FROM sqlite_master WHERE name = 'brief_losses'").fetchall()
    con.execute("INSERT INTO incidents (start_time, end_time, duration_seconds, cause_code, title, description, severity, "
                "affected_targets, resolved, expected, kind) VALUES (?, ?, 6, 'access_line_drop', 't', 'd', 'warning', "
                "'[]', 1, 0, 'isp_loss')", (T, T + 6))
    con.commit()
    before = con.execute("SELECT * FROM incidents").fetchall()
    con.close()

    monkeypatch.setattr(migrations, "MIGRATIONS", full[:27])
    monkeypatch.setattr(migrations, "LATEST_VERSION", 27)
    for _ in range(2):  # it runs once
        assert await migrations.migrate(path) == 27
    con = sqlite3.connect(path)
    assert [r[1] for r in con.execute("PRAGMA table_info(brief_losses)")] == [
        "id", "start_time", "end_time", "kind", "stage", "load_pct", "burst"]
    assert con.execute("SELECT * FROM incidents").fetchall() == before  # a brief one of before stays an incident
    assert con.execute("SELECT COUNT(*) FROM brief_losses").fetchone() == (0,)
    con.close()


def _loss(start, stage="line", burst=None, load=None):
    return BriefLoss(start_time=start, end_time=start + 8, kind="isp_loss", stage=stage, load_pct=load, burst=burst)


async def test_they_are_stored_read_by_window_and_pruned_with_the_incidents(tmp_path):
    repo = DatabaseRepository(db_path=str(tmp_path / "s.db"), incident_retention_days=30)
    await repo.initialize()
    now, before = time.time(), repo.incidents_version
    for ago, burst, load in ((40 * DAY, None, None), (10 * DAY, True, 61.5), (DAY, False, 2.0)):
        await repo.create_brief_loss(_loss(now - ago, burst=burst, load=load))
    assert repo.incidents_version == before + 3
    rows = await repo.brief_losses_between(0, now)
    assert [(r["burst"], r["load_pct"]) for r in rows] == [(None, None), (True, 61.5), (False, 2.0)]
    assert len(await repo.brief_losses_between(now - 11 * DAY, now - 2 * DAY)) == 1
    assert (await repo.cleanup_old_samples(incident_retention_days=0)).get("brief_losses", 0) == 0
    version = repo.incidents_version
    assert (await repo.cleanup_old_samples())["brief_losses"] == 1
    assert repo.incidents_version == version + 1 and len(await repo.brief_losses_between(0, now)) == 2
    assert KIND_OF_TABLE["brief_losses"] == "incident"
    await repo.close()


async def test_the_route_and_the_report_count_them(served):  # noqa: F811
    now = time.time()
    served.config.devices = []
    async with _client() as ac:
        assert (await ac.get("/api/brief-losses?days=7")).json()["count"] == 0
        for ago, stage, burst in ((300, "line", True), (400, "isp", False), (1.5 * DAY, "line", None), (10 * DAY, "line", True)):
            await served.repository.create_brief_loss(_loss(now - ago, stage, burst))
        week = (await ac.get("/api/brief-losses?days=7&tz=America/New_York")).json()  # a kept answer is dropped
        hours = (await ac.get("/api/brief-losses?hours=3")).json()
        bad = await ac.get("/api/brief-losses?days=0")
        report = (await ac.get("/api/report?days=1")).json()
        dossier = (await ac.get("/api/incidents/dossier?hours=24")).json()["formatted_markdown"]
        pack = (await ac.get("/api/ai-pack?days=1")).text
    assert (week["count"], week["during_burst"], week["total_seconds"], week["incident_after_seconds"]) == (3, 1, 24.0, 15.0)
    assert week["by_stage"] == [{"stage": "line", "count": 2}, {"stage": "isp", "count": 1}]
    assert sum(d["count"] for d in week["days"]) == 3 and sum(d["during_burst"] for d in week["days"]) == 1
    assert hours["count"] == 2 and bad.status_code == 422
    assert report["brief_losses"] == {"count": 2, "during_burst": 1, "total_seconds": 16.0, "incident_after_seconds": 15.0,
                                      "by_stage": [{"stage": "line", "count": 1}, {"stage": "isp", "count": 1}]}
    assert sum(report["availability"]["brief_losses"]) == 2 and report["incidents"]["count"] == 0
    assert "**Brief losses:** 2 (lost probes that were over within 15 s" in dossier
    assert "**Brief losses.** 2 brief losses" in pack and "Brief losses |" in pack


async def test_the_mcp_incidents_tool_counts_them(mcp_state):
    from pengumon.mcp.tools import TOOLS
    tool = next(t for t in TOOLS if t.name == "incidents")
    before = await tool.handler(mcp_state, {"period": "7d"})
    await mcp_state.repository.create_brief_loss(_loss(time.time() - 3600, burst=True))
    out = await tool.handler(mcp_state, {"period": "7d"})
    losses = out["brief_losses"]
    assert (losses["count"], losses["during_burst"], losses["incident_after_seconds"]) == (1, 1, 15.0)
    assert sum(d["count"] for d in losses["per_day"]) == 1 and "not listed as an incident" in losses["note"]
    assert out["total_in_period"] == before["total_in_period"] and "brief_losses" in tool.description
