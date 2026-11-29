"""What the migrations share: a few small queries and the size of the chunks that rebuild rollups."""

from typing import Optional

import aiosqlite

ROLLUP_CHUNK_SECONDS = 86400  # a multiple of 60, so no minute straddles two chunks


async def columns(db: aiosqlite.Connection, table: str) -> set:
    async with db.execute(f"PRAGMA table_info({table})") as cursor:
        return {row[1] for row in await cursor.fetchall()}


async def table_exists(db: aiosqlite.Connection, table: str) -> bool:
    async with db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)) as cursor:
        return await cursor.fetchone() is not None


async def scalar(db: aiosqlite.Connection, sql: str, params=()):
    async with db.execute(sql, params) as cursor:
        row = await cursor.fetchone()
        return row[0] if row else None


async def incremental_vacuum(db: aiosqlite.Connection, pages: Optional[int] = None) -> int:
    """Returns free pages to the file system with `PRAGMA incremental_vacuum` (at most `pages`, default all), run to the
    end the same way on every Python; returns how many were freed.

    The pragma frees one page for each step of its statement. Python 3.12 and later step it to the end in `fetchall`,
    but 3.11's sqlite3 steps a statement that has no result columns once only: after `execute` plus `fetchall` 125 of
    126 free pages were still there (measured on python:3.11-slim, SQLite 3.46.1), and freeing 10,000 took 10,022
    statements, about 6 s through aiosqlite. So the statement is repeated while it still frees pages: on 3.12 and
    later that is one pass, on 3.11 one pass per page. It stops at no free pages, when a pass frees nothing, or once
    `pages` have been freed."""
    freed = 0
    free = await scalar(db, "PRAGMA freelist_count")
    while free and (pages is None or freed < pages):
        statement = "PRAGMA incremental_vacuum" if pages is None else f"PRAGMA incremental_vacuum({pages - freed})"
        async with db.execute(statement) as cursor:
            await cursor.fetchall()
        now = await scalar(db, "PRAGMA freelist_count")
        if now >= free:
            break
        freed += free - now
        free = now
    return freed
