"""Schema versioning with PRAGMA user_version.

Version 0 is a database without a version: either brand new, or created before versioning existed (it has
`probe_samples`). Both go through v1, whose statements are idempotent, so the old in-place `ALTER TABLE`
upgrades still reach very old databases. Each migration runs in one transaction together with the
user_version bump, so a crash part-way leaves the previous version intact and the next start re-runs it.

Each migration is a module here named `v<NNN>_<what>.py` with `VERSION` (the NNN) and `async def migrate(db)`; the
runner finds them with pkgutil, so a new migration is a new file and edits no list. Versions must be unique and
contiguous from 1 (tests/test_migration_modules.py). Two branches that both add the next number collide on the file
name or the version; rename one.
"""

import asyncio
import errno
import importlib
import logging
import os
import pkgutil
import sqlite3
import time

import aiosqlite

from pengumon import backup
from pengumon.db.migrations.common import incremental_vacuum, scalar
# Re-exported: the callers outside this package (repository core, secrets, tests) import these from here.
from pengumon.db.migrations.v006_incident_kind import legacy_incident_kind
from pengumon.db.migrations.v009_device_tables import LEGACY_MODEM_ID, LEGACY_ROUTER_ID

logger = logging.getLogger("pengumon.db")

AUTO_VACUUM_INCREMENTAL = 2


def _discover() -> list:
    """(version, migrate) of every v<NNN>_*.py module in this package, oldest first."""
    found = []
    for info in pkgutil.iter_modules(__path__):
        if len(info.name) > 4 and info.name[0] == "v" and info.name[1:4].isdigit() and info.name[4] == "_":
            module = importlib.import_module(f"{__name__}.{info.name}")
            found.append((module.VERSION, module.migrate))
    return sorted(found, key=lambda m: m[0])


MIGRATIONS = _discover()
LATEST_VERSION = max(version for version, _ in MIGRATIONS)


class DatabaseTooNew(Exception):
    """The database was written by a newer build than this one. Nothing was written to it."""

    def __init__(self, found: int, supported: int):
        self.found, self.supported = found, supported
        super().__init__(
            f"This database was written by a newer Pengumon (schema v{found}); this version understands up to "
            f"v{supported}. Install the newer version again, or restore a backup made before the upgrade with "
            "`pengumon restore <folder>` (backups are in the data directory's backups folder; `pengumon paths` "
            "shows where).")


class UpgradeBackupFailed(Exception):
    """The backup that comes before a schema upgrade could not be made, so the database was not upgraded."""

    def __init__(self, reason: str, disk_full: bool = False):
        self.reason = reason
        what = ("Free some disk space (delete old folders in the backups folder, `pengumon paths` shows where) and "
                "start again" if disk_full else "Fix what that says and start again")
        super().__init__(
            f"Pengumon did not upgrade the database, because the backup it makes first failed: {reason}. The database "
            f"is untouched. {what}; or, if you do not want this backup, start with {backup.SKIP_ENV}=1 set (and take "
            "it away again afterwards).")


def _backup_before_upgrade(db_path: str, version: int) -> None:
    """Makes the automatic backup of an existing database that is about to be upgraded, unless the owner switched it
    off with PENGUMON_SKIP_UPGRADE_BACKUP=1. Raises UpgradeBackupFailed."""
    if os.environ.get(backup.SKIP_ENV) == "1":
        logger.warning(f"Upgrading the database from schema v{version} to v{LATEST_VERSION} without a backup "
                       f"({backup.SKIP_ENV}=1)")
        return
    try:
        backup.upgrade_backup(db_path, version, LATEST_VERSION)
    except (sqlite3.Error, OSError) as exc:
        full = isinstance(exc, backup.NotEnoughSpace) or getattr(exc, "errno", None) == errno.ENOSPC
        raise UpgradeBackupFailed(str(exc), disk_full=full) from exc


async def migrate(db_path: str, *, backup_first: bool = True) -> int:
    """Brings the database at db_path to LATEST_VERSION. Must run before other connections are opened
    (VACUUM needs the database to itself). Returns the resulting version.

    A database newer than this build raises DatabaseTooNew before anything is written to it. An existing database
    that needs upgrading is first backed up (pengumon.backup.upgrade_backup; UpgradeBackupFailed leaves it as it was);
    `backup_first=False` is for a throwaway copy."""
    # Looked at read-only first: a newer database must not even get the pragmas below.
    version, has_tables = await asyncio.to_thread(backup.schema_of, db_path)
    if version > LATEST_VERSION:
        raise DatabaseTooNew(version, LATEST_VERSION)
    if backup_first and has_tables and version < LATEST_VERSION:
        await asyncio.to_thread(_backup_before_upgrade, db_path, version)
    async with aiosqlite.connect(db_path, isolation_level=None) as db:
        await scalar(db, "PRAGMA journal_mode=WAL")
        await db.execute("PRAGMA synchronous=NORMAL")
        version = await scalar(db, "PRAGMA user_version")
        if version > LATEST_VERSION:  # raised between the look above and here
            raise DatabaseTooNew(version, LATEST_VERSION)

        migrated_from = version
        if not await scalar(db, "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table'"):
            # A new database can switch auto_vacuum for free before its first table exists.
            await db.execute(f"PRAGMA auto_vacuum={AUTO_VACUUM_INCREMENTAL}")

        for target_version, step in MIGRATIONS:
            if version >= target_version:
                continue
            started = time.monotonic()
            await db.execute("BEGIN IMMEDIATE")
            try:
                await step(db)
                await db.execute(f"PRAGMA user_version={target_version}")
                await db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:  # SQLite may already have rolled back (e.g. disk full)
                    await db.execute("ROLLBACK")
                raise
            version = target_version
            logger.info(f"Database schema migrated to v{version} ({time.monotonic() - started:.1f} s)")

        # Converting an existing database needs a VACUUM, which cannot run inside a transaction. Done as its
        # own idempotent step, so a crash between the v2 commit and here is repaired on the next start.
        if await scalar(db, "PRAGMA auto_vacuum") != AUTO_VACUUM_INCREMENTAL:
            started = time.monotonic()
            logger.info("Enabling incremental auto-vacuum (one-time VACUUM, rewrites the database file)")
            await db.execute(f"PRAGMA auto_vacuum={AUTO_VACUUM_INCREMENTAL}")
            await db.execute("VACUUM")
            await scalar(db, "PRAGMA wal_checkpoint(TRUNCATE)")
            logger.info(f"VACUUM finished ({time.monotonic() - started:.1f} s)")
        elif migrated_from < version:
            await _release_free_pages(db)
        return version


async def _release_free_pages(db: aiosqlite.Connection) -> None:
    """Returns the pages a migration freed (dropped tables) to the file system now, instead of at the next retention
    run. Only with incremental auto-vacuum, which every database has after its first start."""
    free = await scalar(db, "PRAGMA freelist_count")
    if not free:
        return
    page_size = await scalar(db, "PRAGMA page_size")
    await incremental_vacuum(db)  # to the end, also on Python 3.11 (see there)
    logger.info(f"Returned {free:,} free pages ({free * page_size / 1e6:.1f} MB) to the file system")
