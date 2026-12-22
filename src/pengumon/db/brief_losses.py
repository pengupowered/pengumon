"""Brief losses (table brief_losses, created by db/migrations/v0*_brief_losses.py; incidents/brief_losses.py): loss that was
over before it became an incident. The classifier's tracker writes them; GET /api/brief-losses, the reliability report, the
dossier, the AI pack and the MCP `incidents` tool count them (reports/brief_losses.py). Pruned with the incidents
(db/core.py _prune)."""

from typing import Any, Dict, List

import aiosqlite

from pengumon.incidents.brief_losses import BriefLoss

_COLUMNS = "id, start_time, end_time, kind, stage, load_pct, burst"


class BriefLossQueries:
    async def create_brief_loss(self, loss: BriefLoss) -> int:
        """Stores one brief loss and returns its id. Bumps incidents_version, as a latency spike does."""
        async with self._db.write() as db:
            cursor = await db.execute(
                "INSERT INTO brief_losses (start_time, end_time, kind, stage, load_pct, burst) VALUES (?, ?, ?, ?, ?, ?)",
                (loss.start_time, loss.end_time, loss.kind, loss.stage, loss.load_pct,
                 None if loss.burst is None else int(loss.burst)))
            loss_id = cursor.lastrowid
        self._incidents_version += 1
        return loss_id

    async def brief_losses_between(self, start_time: float, end_time: float) -> List[Dict[str, Any]]:
        """The brief losses that started in [start_time, end_time], oldest first, as plain rows (burst as a bool or
        None)."""
        async with self._db.read() as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                f"SELECT {_COLUMNS} FROM brief_losses WHERE start_time >= ? AND start_time <= ? ORDER BY start_time, id",
                (start_time, end_time),
            ) as cursor:
                return [{**dict(r), "burst": None if r["burst"] is None else bool(r["burst"])}
                        for r in await cursor.fetchall()]
