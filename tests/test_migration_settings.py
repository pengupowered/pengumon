"""v18 and v23 rewrite stored settings. They do it with frozen code (db/migrations/frozen_settings.py), not through the
live settings model, so these tests use the stored settings of a database as the oldest supported release (0.25.2,
schema v17) wrote them: `settings_values` rows of JSON values, `settings_items` rows of list items, the meta keys, and
`settings_versions` rows holding the whole document as {"values": {...}, "lists": {...}}."""

import json
import sqlite3

import pytest

from pengumon.db import migrations

OLD_VALUES = {  # key -> JSON, as the 0.25.2 store wrote them (db/settings.py _write: compact JSON)
    "database.retention_days": "7",
    "database.rollup_retention_days": "400",           # what the one-time import of the example config.yaml stored
    "database.long_rollup_retention_days": "250",
    "server.log_levels": '"pengumon.drivers=debug"',
    "display.theme": '"nord"',
}
OLD_DNS_PROBES = [
    {"id": "dns_system_google", "name": "DNS Lookup: google.com (System DNS)", "domain": "google.com",
     "record_type": "A", "enabled": True},
    {"id": "dns_direct_cloudflare", "name": "DNS Lookup: cloudflare.com (Direct via 1.1.1.1)",
     "domain": "cloudflare.com", "nameserver": "1.1.1.1", "record_type": "A", "enabled": True},
]
OLD_FIRST_VERSION = {"values": {"database.retention_days": 7, "database.rollup_retention_days": 400}, "lists": {}}


async def _v17_with_settings(tmp_path, values=OLD_VALUES, name="v17.db"):
    """A database at schema v17 (migrated by this build up to v17) holding stored settings at revision 2."""
    path = str(tmp_path / name)
    saved = (migrations.MIGRATIONS, migrations.LATEST_VERSION)
    migrations.MIGRATIONS, migrations.LATEST_VERSION = saved[0][:17], 17
    try:
        assert await migrations.migrate(path) == 17
    finally:
        migrations.MIGRATIONS, migrations.LATEST_VERSION = saved
    with sqlite3.connect(path) as db:
        db.executemany("INSERT INTO settings_values (key, value, updated) VALUES (?, ?, 1)", list(values.items()))
        db.executemany(
            "INSERT INTO settings_items (list, id, position, config, updated) VALUES ('dns_probes', ?, ?, ?, 1)",
            [(p["id"], i, json.dumps(p, separators=(",", ":"))) for i, p in enumerate(OLD_DNS_PROBES)])
        db.execute("INSERT INTO meta (key, value) VALUES ('settings_revision', '2')")
        db.execute("INSERT INTO meta (key, value) VALUES ('settings_initialized', '1')")
        db.execute("INSERT INTO meta (key, value) VALUES ('settings_lists_set', '[\"dns_probes\"]')")
        db.execute("INSERT INTO settings_versions (revision, applied_at, source, summary, document) "
                   "VALUES (1, 1.0, 'import', 'Imported from config.yaml', ?)", (json.dumps(OLD_FIRST_VERSION),))
    return path


def _read(path):
    with sqlite3.connect(path) as db:
        return (dict(db.execute("SELECT key, value FROM settings_values")),
                db.execute("SELECT revision, source, summary, document FROM settings_versions ORDER BY revision").fetchall(),
                dict(db.execute("SELECT key, value FROM meta WHERE key LIKE 'settings%'")))


@pytest.mark.asyncio
async def test_v18_and_v23_write_the_new_version_in_the_stored_shape(tmp_path):
    path = await _v17_with_settings(tmp_path)
    assert await migrations.migrate(path, backup_first=False) == migrations.LATEST_VERSION
    values, versions, meta = _read(path)

    # v18 drops the per-minute retention stored at the old default (400); v23 renames the quarter-hour key.
    assert values == {"database.retention_days": "7", "server.log_levels": '"pengumon.drivers=debug"',
                      "display.theme": '"nord"', "database.latency_retention_days": "250"}
    assert [(r, s) for r, s, _, _ in versions] == [(1, "import"), (3, "upgrade"), (4, "upgrade")]
    assert meta["settings_revision"] == "4" and meta["settings_initialized"] == "1"
    # The v18 version holds the document as it was after the change: rows read back, lists with their items.
    v18 = json.loads(versions[1][3])
    assert v18 == {"values": {"database.retention_days": 7, "database.long_rollup_retention_days": 250,
                              "server.log_levels": "pengumon.drivers=debug", "display.theme": "nord"},
                   "lists": {"dns_probes": OLD_DNS_PROBES}}
    assert versions[1][2].startswith("Keep per-minute history for: 400 days, the old default")
    v23 = json.loads(versions[2][3])
    assert v23["values"]["database.latency_retention_days"] == 250 and "database.long_rollup_retention_days" not in v23["values"]
    assert v23["lists"] == {"dns_probes": OLD_DNS_PROBES}
    assert versions[2][2].startswith("Keep latency history for: 250 days")


@pytest.mark.asyncio
async def test_the_migrations_leave_settings_that_need_no_change_alone(tmp_path):
    values = {"database.retention_days": "7", "database.rollup_retention_days": "120"}
    path = await _v17_with_settings(tmp_path, values)
    await migrations.migrate(path, backup_first=False)
    stored, versions, meta = _read(path)
    assert stored == values and [r for r, *_ in versions] == [1] and meta["settings_revision"] == "2"


@pytest.mark.asyncio
async def test_the_migrations_skip_an_unreadable_stored_value(tmp_path):
    path = await _v17_with_settings(tmp_path, {"database.rollup_retention_days": "not json",
                                                "database.long_rollup_retention_days": "12"})
    await migrations.migrate(path, backup_first=False)
    stored, versions, _ = _read(path)
    # v18 leaves the unreadable value; v23 drops the old key without a new one (12 is below the minimum of 30)
    assert stored == {"database.rollup_retention_days": "not json"}
    assert [(r, s) for r, s, _, _ in versions] == [(1, "import"), (3, "upgrade")]
    assert json.loads(versions[1][3])["values"] == {}  # the unreadable row is left out of the document, as it always was
