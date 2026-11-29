"""The settings store as migrations v18 and v23 met it (schema v15 to v23), frozen: the meta keys, how a stored document is
read from the three settings tables, and how a settings version is written.

The live code (db/settings.py) keeps changing with the settings model; a migration that wrote through it would write
whatever the model of the day writes, into a database of the day before. So these are copies that know nothing of
`SettingsDocument`: a document is a plain `{"values": {key: value}, "lists": {list: [item, ...]}}` dict, which is what
the `document` column of `settings_versions` holds.

Edit nothing here. tests/test_migration_settings.py runs v18 and v23 on settings as they really looked at that version."""

import json
import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger("pengumon.db")

SETTINGS_REVISION_KEY = "settings_revision"
SETTINGS_LISTS_SET_KEY = "settings_lists_set"
MAX_VERSIONS = 50
SUMMARY_MAX = 300


def dumps(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


async def meta(db, key: str) -> Optional[str]:
    async with db.execute("SELECT value FROM meta WHERE key = ?", (key,)) as cursor:
        row = await cursor.fetchone()
    return row[0] if row else None


async def put_meta(db, key: str, value: str) -> None:
    await db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))


def _json_list(raw: Optional[str]) -> list:
    try:
        value = json.loads(raw) if raw else []
    except ValueError:
        return []
    return value if isinstance(value, list) else []


async def revision(db) -> int:
    raw = await meta(db, SETTINGS_REVISION_KEY)
    return int(raw) if raw and raw.isdigit() else 0


async def document(db) -> Dict[str, Any]:
    """Every stored row as a document dict, unknown keys and lists included: {"values": {...}, "lists": {...}}."""
    values: Dict[str, Any] = {}
    async with db.execute("SELECT key, value FROM settings_values ORDER BY key") as cursor:
        rows = await cursor.fetchall()
    for key, raw in rows:
        try:
            values[key] = json.loads(raw)
        except ValueError:
            logger.warning(f"Ignoring an unreadable stored setting: {key}")
    lists: Dict[str, List[dict]] = {
        name: [] for name in _json_list(await meta(db, SETTINGS_LISTS_SET_KEY)) if isinstance(name, str)}
    async with db.execute("SELECT list, id, config FROM settings_items ORDER BY list, position, id") as cursor:
        rows = await cursor.fetchall()
    for name, item_id, raw in rows:
        if name not in lists:
            continue  # rows of a list at its default are never written; ignore strays
        try:
            item = json.loads(raw)
        except ValueError:
            logger.warning(f"Ignoring an unreadable stored item: {name} {item_id}")
            continue
        if isinstance(item, dict):
            lists[name].append(item)
    return {"values": values, "lists": lists}


async def store_version(db, revision_number: int, source: str, summary: str, doc: Dict[str, Any], now: float) -> None:
    """Writes `doc` as settings version `revision_number` and drops the versions older than the last MAX_VERSIONS."""
    summary = summary if len(summary) <= SUMMARY_MAX else summary[:SUMMARY_MAX - 1].rstrip() + "…"
    await db.execute(
        "INSERT OR REPLACE INTO settings_versions (revision, applied_at, source, summary, document) "
        "VALUES (?, ?, ?, ?, ?)", (revision_number, now, source, summary, dumps(doc)))
    await db.execute("DELETE FROM settings_versions WHERE revision <= ?", (revision_number - MAX_VERSIONS,))
