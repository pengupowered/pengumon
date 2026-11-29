"""The migrations are frozen: they carry the SQL and the helpers they ran, and import no live code that can change.

Three guards (docs/storage.md, "Schema versions"):
- the schema of a fresh database equals tests/contracts/internal/schema.json (so a change to the schema is a new migration, on purpose);
- a database as the oldest supported release left it (tests/fixtures/schema/v17.sql) migrates to that same schema;
- no migration imports pengumon code other than its own package and a short allowed list.
Update the snapshot after a deliberate schema change with
PENGUMON_UPDATE_CONTRACTS=1 scripts/test.sh tests/test_migration_frozen.py"""

import ast
import json
import os
import re
import sqlite3
from pathlib import Path

import pytest

from pengumon.db import migrations

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT = ROOT / "tests" / "contracts" / "internal" / "schema.json"
OLDEST = ROOT / "tests" / "fixtures" / "schema" / "v17.sql"
OLDEST_VERSION = 17
UPDATE_COMMAND = "PENGUMON_UPDATE_CONTRACTS=1 scripts/test.sh tests/test_migration_frozen.py"
PACKAGE = Path(migrations.__file__).parent

# What a migration may import from the rest of pengumon, and why: nothing that holds business rules.
ALLOWED_IMPORTS = {
    "pengumon.observability.telemetry": "v009 wraps its copy in a tracing span (the tracer's interface does not change)",
}
# The runner (__init__) also makes the backup before an upgrade.
RUNNER_IMPORTS = {"pengumon.backup"}


def schema_of(path) -> dict:
    """tables (column -> type, not-null, default, primary-key position; without-rowid) and indexes (table, unique, columns),
    read with PRAGMAs. Columns are keyed by name: ALTER TABLE ADD COLUMN appends, so a migrated table can list them in
    another order than a fresh one, which makes no difference to a query."""
    con = sqlite3.connect(path)
    try:
        out = {"tables": {}, "indexes": {}}
        for name, sql in con.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"):
            columns = {c[1]: {"type": c[2], "not_null": bool(c[3]), "default": c[4], "pk": c[5]}
                       for c in con.execute(f"PRAGMA table_info({name})")}
            out["tables"][name] = {"columns": columns, "without_rowid": bool(re.search(r"WITHOUT\s+ROWID", sql, re.I))}
            for idx in con.execute(f"PRAGMA index_list({name})"):
                cols = [c[2] for c in con.execute(f"PRAGMA index_info({idx[1]})")]
                out["indexes"][idx[1]] = {"table": name, "unique": bool(idx[2]), "origin": idx[3], "columns": cols}
        return out
    finally:
        con.close()


def _differences(a: dict, b: dict) -> list:
    out = []
    for part in ("tables", "indexes"):
        for name in sorted(a[part].keys() | b[part].keys()):
            if a[part].get(name) != b[part].get(name):
                out.append(f"{part[:-1]} {name}:\n    {json.dumps(a[part].get(name), sort_keys=True)}\n    {json.dumps(b[part].get(name), sort_keys=True)}")
    return out


def _render(schema: dict) -> str:
    return json.dumps(schema, indent=2, sort_keys=True) + "\n"


@pytest.fixture(scope="module")
def fresh_schema(tmp_path_factory):
    import asyncio
    path = str(tmp_path_factory.mktemp("fresh") / "fresh.db")
    assert asyncio.run(migrations.migrate(path)) == migrations.LATEST_VERSION
    return schema_of(path)


def test_a_fresh_database_has_the_schema_of_the_snapshot(fresh_schema):
    if os.environ.get("PENGUMON_UPDATE_CONTRACTS"):
        SNAPSHOT.parent.mkdir(exist_ok=True)
        SNAPSHOT.write_text(_render(fresh_schema), encoding="utf-8")
        return
    assert SNAPSHOT.exists(), f"{SNAPSHOT.name} is missing: create it with {UPDATE_COMMAND}"
    wanted = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert not _differences(fresh_schema, wanted), (
        "The schema a new database gets is not the snapshot's. A change to the tables is a new migration (the next "
        f"vNNN file, with its own SQL); then update the snapshot on purpose with {UPDATE_COMMAND}\n"
        + "\n".join(_differences(fresh_schema, wanted)))


@pytest.mark.asyncio
async def test_a_database_from_the_oldest_supported_release_migrates_to_the_same_schema(tmp_path, fresh_schema):
    assert OLDEST.name == f"v{OLDEST_VERSION}.sql"
    path = str(tmp_path / "oldest.db")
    con = sqlite3.connect(path)
    con.executescript(OLDEST.read_text(encoding="utf-8"))
    con.execute(f"PRAGMA user_version = {OLDEST_VERSION}")
    con.commit()
    con.close()
    before = schema_of(path)
    assert "samples" in before["tables"] and "latency_ms" in before["tables"]["samples"]["columns"]  # really the old shape

    assert await migrations.migrate(path, backup_first=False) == migrations.LATEST_VERSION
    assert not _differences(schema_of(path), fresh_schema), "\n".join(_differences(schema_of(path), fresh_schema))


def test_the_oldest_fixture_is_the_oldest_supported_release():
    """scripts/oldest-supported-release moves up: the fixture must be replaced by that release's schema."""
    oldest = (ROOT / "scripts" / "oldest-supported-release").read_text().strip()
    assert f"Pengumon {oldest}" in OLDEST.read_text(encoding="utf-8")


def _imports(path: Path):
    """Every pengumon module a file imports, also from inside a function."""
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module:
            if node.level:
                yield "pengumon.db.migrations." + node.module
            elif node.module == "pengumon":  # `from pengumon import backup`
                yield from (f"pengumon.{a.name}" for a in node.names)
            else:
                yield node.module
        elif isinstance(node, ast.Import):
            yield from (a.name for a in node.names)


def test_no_migration_imports_live_pengumon_code():
    offenders = []
    for path in sorted(PACKAGE.glob("*.py")):
        allowed = set(ALLOWED_IMPORTS) | (RUNNER_IMPORTS if path.name == "__init__.py" else set())
        for module in _imports(path):
            if module.startswith("pengumon") and not module.startswith("pengumon.db.migrations") and module not in allowed:
                offenders.append(f"{path.name} imports {module}")
    assert not offenders, (
        "A migration must not import code that can change later: copy the SQL or the helper it needs into the "
        "migration (or into a frozen_*.py module of this package) and edit it never. Found:\n" + "\n".join(offenders))


def test_the_allowed_imports_are_all_used():
    used = {m for p in PACKAGE.glob("*.py") for m in _imports(p)}
    assert set(ALLOWED_IMPORTS) <= used, "an allowed import nothing uses any more: take it off the list"
