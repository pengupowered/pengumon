"""The storage component: the SQLite repository. It is built before any component (repository_for, called by the
app's lifespan; building it opens nothing) and opened here, first: the settings store lives in it, and every later
component reads its settings from there. Its live part is the incidents version, which tells the dashboards when to
fetch the incident list again.

It also empties the backup download's temp folder (api/backup.py), which a crash in the middle of a download leaves
full of a copy of the database."""

import asyncio
import os
from pathlib import Path

from pengumon.components import Component, Context, LivePart
from pengumon.db.backup_temp import backup_temp_dir, remove_backup_leftovers
from pengumon.db.core import RETENTION_SETTINGS
from pengumon.db.repository import DatabaseRepository
from pengumon.observability import get_logger

_log = get_logger(__name__)

def _clean_backup_temp() -> None:
    folder = backup_temp_dir()
    try:
        if os.path.lexists(folder):  # a link or a file is refused by the call, and logged
            remove_backup_leftovers(folder)
    except OSError as e:  # not worth stopping the start for: the next backup request tries again
        _log.warning("Could not empty the backup temp folder", folder=str(folder), error=type(e).__name__)


def check_database(db_path: str) -> None:
    """Brings the database to this build's schema before uvicorn starts (main.main), so a database that must not be
    started on (written by a newer Pengumon) or an upgrade whose backup failed ends the program with the reason in plain
    words and exit code 1, not with a traceback from inside the server's start-up. The app's own start finds it done."""
    from pengumon import paths
    from pengumon.db.migrations import DatabaseTooNew, UpgradeBackupFailed, migrate

    # What the repository does when it is built (db/core.py), which now comes after this: the folder of a configured
    # database path that does not exist yet, and the scratch folder SQLite's temporary files go to (SQLITE_TMPDIR in
    # the image), which volumes from before 0.26 do not have yet; without it a migration's sorts land in the 64 MB /tmp.
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    paths.temp_dir()
    from pengumon import backup
    for folder in {Path(db_path).parent, paths.data_dir()}:
        backup.remove_stale_restore_temps(folder, Path(db_path).name)  # left by a restore that was killed half way
    try:
        asyncio.run(migrate(db_path))
    except (DatabaseTooNew, UpgradeBackupFailed) as exc:
        raise SystemExit(f"Pengumon did not start. {exc}") from None


def repository_for(config) -> DatabaseRepository:
    """The repository of `config.database` (an AppConfig), not opened yet. The retention days are set again by the
    settings component once the stored settings are loaded."""
    database = config.database
    return DatabaseRepository(
        db_path=database.db_path,
        **{name: getattr(database, name) for name in RETENTION_SETTINGS},
    )


def live_part(repository: DatabaseRepository) -> LivePart:
    return LivePart("incidents_version", lambda diagnosis: repository.incidents_version)


async def register(ctx: Context) -> Component:
    repository = ctx.state.repository
    await repository.initialize()
    await asyncio.to_thread(_clean_backup_temp)
    return Component("storage", stop=repository.close, live_part=live_part(repository))
