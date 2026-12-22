"""v27: brief losses (brief_losses, incidents/brief_losses.py): loss that was over before it became an incident. The table
only: the stored incidents stay as they were recorded."""

import aiosqlite

from pengumon.db.migrations.frozen_ddl import CREATE_BRIEF_LOSSES_INDEX, CREATE_BRIEF_LOSSES_TABLE

VERSION = 27


async def migrate(db: aiosqlite.Connection):
    """The table and its index. Idempotent."""
    await db.execute(CREATE_BRIEF_LOSSES_TABLE)
    await db.execute(CREATE_BRIEF_LOSSES_INDEX)
