"""db.migrations.common.incremental_vacuum: the pragma has to free pages on every Python. Python 3.11's sqlite3 steps
it once per statement, so a plain execute plus fetchall left 125 of 126 free pages (docs in the helper)."""

import aiosqlite
import pytest

from pengumon.db.migrations.common import incremental_vacuum, scalar


async def _database_with_free_pages(path, pages=300):
    """An incremental auto-vacuum database whose dropped table left about `pages` free pages."""
    async with aiosqlite.connect(path) as db:
        await db.execute("PRAGMA auto_vacuum=2")
        await db.execute("CREATE TABLE t (x TEXT)")
        await db.executemany("INSERT INTO t VALUES (?)", [("x" * 3000,)] * pages)
        await db.commit()
        await db.execute("DROP TABLE t")
        await db.commit()


async def test_frees_every_page_on_every_python(tmp_path):
    path = str(tmp_path / "v.db")
    await _database_with_free_pages(path)
    async with aiosqlite.connect(path) as db:
        before = await scalar(db, "PRAGMA freelist_count")
        assert before > 100
        assert await incremental_vacuum(db) == before
        assert await scalar(db, "PRAGMA freelist_count") == 0
        assert await incremental_vacuum(db) == 0  # nothing left is not an error


async def test_stops_after_the_page_limit(tmp_path):
    path = str(tmp_path / "v.db")
    await _database_with_free_pages(path)
    async with aiosqlite.connect(path) as db:
        before = await scalar(db, "PRAGMA freelist_count")
        assert await incremental_vacuum(db, 50) == 50
        assert await scalar(db, "PRAGMA freelist_count") == before - 50
