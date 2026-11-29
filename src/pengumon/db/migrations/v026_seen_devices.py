"""v26: the devices Pengumon has seen on the network (seen_devices), for the new-device alerts."""

import aiosqlite

from pengumon.db.migrations.frozen_ddl import CREATE_SEEN_DEVICES_TABLE

VERSION = 26


async def migrate(db: aiosqlite.Connection):
    """The table. Idempotent."""
    await db.execute(CREATE_SEEN_DEVICES_TABLE)
