"""Data safety on upgrade and downgrade: a database newer than the build is refused, an existing database is backed up
before it is upgraded, and `pengumon restore` puts a backup back."""

import hashlib
import os
import sqlite3
import stat
from pathlib import Path

import pytest

from pengumon import backup, cli, main as app_main
from pengumon.db import migrations
from pengumon.db.migrations.frozen_ddl import CREATE_PROBE_SAMPLES_TABLE
from pengumon.db.migrations import DatabaseTooNew, UpgradeBackupFailed, migrate
from pengumon.settings import check
from platform_helpers import POSIX_MODES, assert_mode

OLD = 10  # the schema version the "old" databases here are left at
LATEST = migrations.LATEST_VERSION


@pytest.fixture
def data(tmp_path, monkeypatch):
    """A data directory; the automatic backup is on again (conftest switches it off for the other tests)."""
    folder = tmp_path / "state"
    folder.mkdir()
    for name in ("PENGUMON_CONFIG", "PENGUMON_HOST", "PENGUMON_PORT", backup.SKIP_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PENGUMON_DATA", str(folder))
    return folder


async def _old_database(path, monkeypatch, version=OLD, marker="old data"):
    """A database as the build of schema `version` leaves it, holding one marker row."""
    with monkeypatch.context() as m:
        m.setattr(migrations, "MIGRATIONS", migrations.MIGRATIONS[:version])
        m.setattr(migrations, "LATEST_VERSION", version)
        assert await migrate(str(path), backup_first=False) == version
    con = sqlite3.connect(path)
    con.execute("INSERT INTO meta (key, value) VALUES ('marker', ?)", (marker,))
    con.commit()
    con.close()


def _user_version(path) -> int:
    con = sqlite3.connect(path)
    try:
        return con.execute("PRAGMA user_version").fetchone()[0]
    finally:
        con.close()


def _marker(path):
    con = sqlite3.connect(path)
    try:
        return con.execute("SELECT value FROM meta WHERE key = 'marker'").fetchone()[0]
    finally:
        con.close()


def _automatic(data):
    folder = data / "backups"
    return sorted(p for p in folder.iterdir() if "-before-v" in p.name) if folder.is_dir() else []


def _newer_database(path, version=LATEST + 1):
    con = sqlite3.connect(path)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    con.execute("INSERT INTO meta VALUES ('marker', 'from the future')")
    con.execute(f"PRAGMA user_version={version}")
    con.commit()
    con.close()


def _digest(path) -> str:
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


# ---- a database newer than this build is refused ----

async def test_a_newer_database_is_refused_and_not_written(data):
    db = data / "pengumon.db"
    _newer_database(db)
    before = _digest(db)
    with pytest.raises(DatabaseTooNew) as info:
        await migrate(str(db))
    assert (info.value.found, info.value.supported) == (LATEST + 1, LATEST)
    message = str(info.value)
    assert f"schema v{LATEST + 1}" in message and f"up to v{LATEST}" in message and "pengumon restore" in message
    # The database file itself is untouched (the read that finds the version may leave an empty -shm next to a WAL one).
    assert _digest(db) == before and not (data / "pengumon.db-wal").stat().st_size
    assert _user_version(db) == LATEST + 1
    assert not (data / "backups").exists()


def test_the_app_start_exits_with_the_reason_on_a_newer_database(data):
    _newer_database(data / "pengumon.db")
    with pytest.raises(SystemExit) as info:
        app_main.storage.check_database(str(data / "pengumon.db"))
    assert "newer Pengumon" in str(info.value.code) and "pengumon restore" in str(info.value.code)


def test_the_app_start_migrates_before_the_server_starts(data, monkeypatch):
    app_main.storage.check_database(str(data / "pengumon.db"))
    assert _user_version(data / "pengumon.db") == LATEST


def test_version_paths_and_backup_still_work_on_a_newer_database(data, capsys):
    db = data / "pengumon.db"
    _newer_database(db)
    assert cli.main(["version"]) == 0
    assert cli.main(["paths"]) == 0
    capsys.readouterr()
    assert cli.main(["backup"]) == 0
    folder = capsys.readouterr().out.strip()
    assert _user_version(os.path.join(folder, "pengumon.db")) == LATEST + 1
    assert _marker(os.path.join(folder, "pengumon.db")) == "from the future"


def test_check_import_refuses_a_newer_database(data, tmp_path, capsys):
    db = data / "pengumon.db"
    _newer_database(db)
    config = tmp_path / "config.yaml"
    config.write_text("server:\n  port: 8000\n")
    assert check.check_import(str(config), str(db)) == 2
    assert "newer Pengumon" in capsys.readouterr().out


# ---- the automatic backup before an upgrade ----

async def test_an_upgrade_is_backed_up_first_and_the_backup_holds_the_old_data(data, monkeypatch):
    db = data / "pengumon.db"
    await _old_database(db, monkeypatch)
    (data / "secrets.json").write_text('{"k": 1}')
    (data / "sessions.json").write_text('{"s": 1}')
    assert await migrate(str(db)) == LATEST
    assert _user_version(db) == LATEST
    [folder] = _automatic(data)
    assert folder.name.endswith(f"-before-v{OLD}-to-v{LATEST}")
    assert sorted(os.listdir(folder)) == ["pengumon.db", "secrets.json", "sessions.json"]
    assert _user_version(folder / "pengumon.db") == OLD and _marker(folder / "pengumon.db") == "old data"
    for name in os.listdir(folder):
        assert_mode(folder / name, 0o600)
    assert_mode(folder, 0o700)


async def test_a_pre_versioning_database_with_tables_is_backed_up_too(data):
    db = data / "pengumon.db"
    con = sqlite3.connect(db)
    con.execute(CREATE_PROBE_SAMPLES_TABLE)
    con.commit()
    con.close()
    await migrate(str(db))
    [folder] = _automatic(data)
    assert folder.name.endswith(f"-before-v0-to-v{LATEST}")


async def test_only_the_newest_three_automatic_backups_are_kept_and_other_folders_never(data, monkeypatch):
    db = data / "pengumon.db"
    await _old_database(db, monkeypatch)
    folder = data / "backups"
    folder.mkdir()
    for name in ("20200101T000000Z-before-v1-to-v2", "20200102T000000Z-before-v2-to-v3",
                 "20200103T000000Z-before-v3-to-v4",   # three old automatic ones
                 "20190101T000000Z",                   # made with `pengumon backup`
                 "20190101T000000Z-before-restore", "mine-before-v1-to-v2"):  # not automatic
        (folder / name).mkdir()
    await migrate(str(db))
    names = sorted(p.name for p in folder.iterdir())
    automatic = [n for n in names if n.startswith("20") and "-before-v" in n]
    assert automatic[:2] == ["20200102T000000Z-before-v2-to-v3", "20200103T000000Z-before-v3-to-v4"]
    assert len(automatic) == 3 and automatic[2].endswith(f"-before-v{OLD}-to-v{LATEST}")
    assert {"20190101T000000Z", "20190101T000000Z-before-restore", "mine-before-v1-to-v2"} <= set(names)


async def test_a_failed_backup_stops_the_upgrade_and_leaves_the_database_as_it_was(data, monkeypatch):
    db = data / "pengumon.db"
    await _old_database(db, monkeypatch)

    def failing(source, target):
        raise OSError("No space left on device")

    monkeypatch.setattr(backup, "snapshot_database", failing)
    before = _digest(db)
    with pytest.raises(UpgradeBackupFailed) as info:
        await migrate(str(db))
    assert "No space left on device" in str(info.value) and backup.SKIP_ENV in str(info.value)
    assert _user_version(db) == OLD and _digest(db) == before
    assert _automatic(data) == []  # no half-written folder left behind


async def test_too_little_free_space_stops_the_upgrade_before_copying(data, monkeypatch):
    db = data / "pengumon.db"
    await _old_database(db, monkeypatch)
    monkeypatch.setattr(backup.shutil, "disk_usage", lambda p: type("U", (), {"free": 10})())
    copied = []
    monkeypatch.setattr(backup, "snapshot_database", lambda *a: copied.append(a))
    with pytest.raises(UpgradeBackupFailed, match="not enough free space"):
        await migrate(str(db))
    assert _user_version(db) == OLD and copied == []


async def test_a_new_or_empty_or_current_database_needs_no_backup(data, tmp_path):
    await migrate(str(data / "pengumon.db"))  # new: the file does not exist yet
    sqlite3.connect(tmp_path / "empty.db").close()
    await migrate(str(tmp_path / "empty.db"))  # empty file
    await migrate(str(data / "pengumon.db"))  # already current
    assert not (data / "backups").exists()


async def test_the_skip_variable_upgrades_without_a_backup(data, monkeypatch, caplog):
    db = data / "pengumon.db"
    await _old_database(db, monkeypatch)
    monkeypatch.setenv(backup.SKIP_ENV, "1")
    assert await migrate(str(db)) == LATEST
    assert not (data / "backups").exists()
    assert "without a backup" in caplog.text


async def test_the_dry_run_on_a_copy_makes_no_backup(data, monkeypatch):
    db = data / "pengumon.db"
    await _old_database(db, monkeypatch)
    await migrate(str(db), backup_first=False)
    assert not (data / "backups").exists()


async def test_the_backup_lands_in_the_data_directory_not_in_tmp(data, monkeypatch):
    """In the container the data volume is /app/data (PENGUMON_DATA) and /tmp is a small tmpfs."""
    db = data / "pengumon.db"
    await _old_database(db, monkeypatch)
    await migrate(str(db))
    [folder] = _automatic(data)
    assert folder.parent == backup.paths.backups_dir() == data / "backups"


# ---- pengumon restore ----

def _make_db(path, rows=3):
    con = sqlite3.connect(path)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE t (n INTEGER)")
    con.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(rows)])
    con.commit()
    return con


def _rows(path) -> int:
    con = sqlite3.connect(path)
    try:
        return con.execute("SELECT COUNT(*) FROM t").fetchone()[0]
    finally:
        con.close()


def _backup_of(data, capsys) -> str:
    assert cli.main(["backup"]) == 0
    return capsys.readouterr().out.strip()


def test_restore_round_trip_brings_the_old_data_back_and_keeps_the_replaced_files(data, capsys):
    db = data / "pengumon.db"
    _make_db(db).close()
    (data / "secrets.json").write_text('{"k": "old"}')
    (data / "sessions.json").write_text('{"s": "old"}')
    folder = _backup_of(data, capsys)
    con = sqlite3.connect(db)
    con.execute("INSERT INTO t VALUES (99)")
    con.commit()
    con.close()
    (data / "secrets.json").write_text('{"k": "new"}')
    (data / "sessions.json").unlink()

    assert cli.main(["restore", folder]) == 0
    out = capsys.readouterr().out
    assert "kept, not deleted" in out and "Start Pengumon again" in out
    assert _rows(db) == 3 and (data / "secrets.json").read_text() == '{"k": "old"}'
    assert (data / "sessions.json").read_text() == '{"s": "old"}'
    for name in ("pengumon.db", "secrets.json", "sessions.json"):
        assert_mode(data / name, 0o600)
    [aside] = [p for p in (data / "backups").iterdir() if p.name.endswith("-before-restore")]
    assert _rows(aside / "pengumon.db") == 4 and (aside / "secrets.json").read_text() == '{"k": "new"}'
    assert not (data / "pengumon.db-wal").exists()
    assert os.path.isdir(folder)  # the backup itself is left where it was


def test_restore_of_an_older_backup_says_the_next_start_upgrades_it(data, capsys):
    db = data / "pengumon.db"
    _make_db(db).close()  # schema version 0: older than this build
    folder = _backup_of(data, capsys)
    assert cli.main(["restore", folder]) == 0
    assert "next start upgrades it" in capsys.readouterr().out


def test_restore_keeps_the_current_secrets_when_the_backup_has_none(data, capsys):
    _make_db(data / "pengumon.db").close()
    folder = _backup_of(data, capsys)
    (data / "secrets.json").write_text('{"k": "current"}')
    assert cli.main(["restore", folder]) == 0
    assert (data / "secrets.json").read_text() == '{"k": "current"}'


def test_restore_refuses_a_newer_backup_and_changes_nothing(data, tmp_path):
    db = data / "pengumon.db"
    _make_db(db).close()
    before = _digest(db)
    folder = tmp_path / "from-the-future"
    folder.mkdir()
    _newer_database(folder / "pengumon.db")
    with pytest.raises(SystemExit) as info:
        cli.main(["restore", str(folder)])
    assert "newer Pengumon" in str(info.value.code)
    assert _digest(db) == before and not (data / "backups").exists()


def test_restore_refuses_while_the_database_is_open_in_another_process(data, capsys):
    db = data / "pengumon.db"
    live = _make_db(db)
    folder = _backup_of(data, capsys)
    live.execute("SELECT * FROM t").fetchall()  # the running app: connected, idle between writes
    with pytest.raises(SystemExit) as info:
        cli.main(["restore", folder])
    assert "in use by another process" in str(info.value.code) and "systemctl stop pengumon" in str(info.value.code)
    assert [p.name for p in (data / "backups").iterdir()] == [os.path.basename(folder)]  # no before-restore folder
    live.close()
    assert cli.main(["restore", folder]) == 0  # the same restore works once it has stopped


def test_restore_refuses_a_folder_without_a_database(data, tmp_path):
    (tmp_path / "empty").mkdir()
    _make_db(data / "pengumon.db").close()
    with pytest.raises(SystemExit, match="no pengumon.db"):
        cli.main(["restore", str(tmp_path / "empty")])
    with pytest.raises(SystemExit, match="not a backup folder"):
        cli.main(["restore", str(tmp_path / "missing")])


def test_restore_refuses_a_file_that_is_not_a_database(data, tmp_path):
    folder = tmp_path / "bad"
    folder.mkdir()
    (folder / "pengumon.db").write_bytes(b"this is not sqlite" * 100)
    with pytest.raises(SystemExit, match="not a valid SQLite database"):
        cli.main(["restore", str(folder)])


@pytest.mark.skipif(not hasattr(os, "symlink") or os.name == "nt", reason="symbolic links need privileges on Windows")
@pytest.mark.parametrize("name", ["pengumon.db", "secrets.json", "sessions.json"])
def test_restore_refuses_a_symbolic_link_in_the_backup(data, tmp_path, capsys, name):
    db = data / "pengumon.db"
    _make_db(db).close()
    (data / "secrets.json").write_text("{}")
    (data / "sessions.json").write_text("{}")
    folder = _backup_of(data, capsys)
    target = tmp_path / "elsewhere"
    target.write_bytes(open(os.path.join(folder, name), "rb").read())
    os.remove(os.path.join(folder, name))
    os.symlink(target, os.path.join(folder, name))
    before = _digest(db)
    with pytest.raises(SystemExit, match="symbolic link"):
        cli.main(["restore", folder])
    assert _digest(db) == before and (data / "secrets.json").read_text() == "{}"


def test_a_failed_restore_puts_the_current_data_back(data, capsys, monkeypatch):
    db = data / "pengumon.db"
    _make_db(db).close()
    (data / "secrets.json").write_text('{"k": "old"}')
    folder = _backup_of(data, capsys)
    con = sqlite3.connect(db)
    con.execute("INSERT INTO t VALUES (99)")
    con.commit()
    con.close()
    (data / "secrets.json").write_text('{"k": "current"}')
    real = backup.copy_private_file

    def second_copy_fails(source, target, purpose="back up"):
        if source.name == "secrets.json":
            raise OSError("disk trouble")
        real(source, target, purpose)

    monkeypatch.setattr(backup, "copy_private_file", second_copy_fails)
    with pytest.raises(SystemExit, match="put back as it was"):
        cli.main(["restore", folder])
    assert _rows(db) == 4 and (data / "secrets.json").read_text() == '{"k": "current"}'
    assert [p.name for p in (data / "backups").iterdir()] == [os.path.basename(folder)]


def _modes_while_copying(monkeypatch) -> list:
    """The mode every private copy has when its first byte is written, under a umask that lets others read new files."""
    modes, real = [], backup.shutil.copyfileobj

    def copying(source, target, *args):
        modes.append(stat.S_IMODE(os.fstat(target.fileno()).st_mode))
        real(source, target, *args)

    monkeypatch.setattr(backup.shutil, "copyfileobj", copying)
    return modes


@pytest.fixture
def open_umask():
    before = os.umask(0o022)
    yield
    os.umask(before)


@pytest.mark.skipif(not POSIX_MODES, reason="Windows has no permission bits")
def test_a_restored_file_is_private_from_its_first_byte(data, capsys, monkeypatch, open_umask):
    """No other account can open the passwords while they are copied: the file is created 0600, not made so afterwards."""
    _make_db(data / "pengumon.db").close()
    (data / "secrets.json").write_text('{"k": "old"}')
    folder = _backup_of(data, capsys)
    modes = _modes_while_copying(monkeypatch)
    assert cli.main(["restore", folder]) == 0
    assert modes == [0o600, 0o600]  # the database and secrets.json
    assert (data / "secrets.json").read_text() == '{"k": "old"}'
    assert_mode(data / "secrets.json", 0o600)


@pytest.mark.skipif(not POSIX_MODES, reason="Windows has no permission bits")
def test_the_kept_copy_is_private_from_its_first_byte_where_links_are_not_possible(tmp_path, monkeypatch, open_umask):
    current = tmp_path / "secrets.json"
    current.write_text("{}")
    current.chmod(0o640)

    def no_links(*args, **kwargs):
        raise OSError("no hard links here")

    monkeypatch.setattr(backup.os, "link", no_links)
    modes = _modes_while_copying(monkeypatch)
    backup._keep_copy(current, tmp_path / "kept")
    assert modes == [0o600] and (tmp_path / "kept").read_text() == "{}"
    assert_mode(tmp_path / "kept", 0o640)  # then the mode the original has


@pytest.mark.skipif(not POSIX_MODES, reason="Windows has no permission bits")
def test_a_restore_on_a_new_machine_makes_a_private_data_folder(data, tmp_path, capsys, monkeypatch, open_umask):
    _make_db(data / "pengumon.db").close()
    folder = _backup_of(data, capsys)
    monkeypatch.setenv("PENGUMON_DATA", str(tmp_path / "new"))
    assert cli.main(["restore", folder]) == 0
    assert_mode(tmp_path / "new", 0o700)


def test_restore_without_a_current_database_just_restores(data, capsys):
    _make_db(data / "pengumon.db").close()
    folder = _backup_of(data, capsys)
    (data / "pengumon.db").unlink()
    assert cli.main(["restore", folder]) == 0
    assert _rows(data / "pengumon.db") == 3


# ---- found in review ----

def _stamps(*values):
    """backup.stamp() returning these in turn: starts in different seconds, or a clock that was set back."""
    it = iter(values)
    return lambda: next(it)


async def test_a_crash_loop_after_a_partial_upgrade_keeps_a_backup_the_old_version_can_start_on(data, monkeypatch):
    """A migration that fails after earlier steps committed leaves the database at an in-between version, and each
    restart backs that up again. The backup at the old version, the one the old release can start on, must survive."""
    db = data / "pengumon.db"
    await _old_database(db, monkeypatch)

    async def broken(db):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(migrations, "MIGRATIONS", migrations.MIGRATIONS[:-1] + [(LATEST, broken)])
    monkeypatch.setattr(backup, "stamp", _stamps(*(f"2026112{i}T000000Z" for i in range(1, 6))))
    for _ in range(4):  # the first start and three restarts
        with pytest.raises(sqlite3.OperationalError):
            await migrate(str(db))
    assert _user_version(db) == LATEST - 1
    versions = sorted(_user_version(folder / "pengumon.db") for folder in _automatic(data))
    assert OLD in versions, f"no automatic backup at v{OLD} is left; the ones kept are at {versions}"


def test_the_oldest_version_backup_is_pruned_once_a_later_upgrade_shows_it_finished(data):
    folder = data / "backups"
    folder.mkdir()
    names = ["20200101T000000Z-before-v10-to-v25", "20200102T000000Z-before-v25-to-v26",
             "20200103T000000Z-before-v26-to-v27", "20200104T000000Z-before-v27-to-v28",
             "20200105T000000Z-before-v28-to-v29"]
    for name in names:
        (folder / name).mkdir()
    backup.prune_automatic(folder)
    assert sorted(p.name for p in folder.iterdir()) == names[2:]


async def test_the_backup_just_made_is_never_pruned_even_with_a_clock_set_back(data, monkeypatch):
    """Pruning orders by the stamp in the name: with the clock behind three earlier backups the new one sorts oldest."""
    db = data / "pengumon.db"
    await _old_database(db, monkeypatch)
    folder = data / "backups"
    folder.mkdir()
    for name in ("20301101T000000Z-before-v1-to-v2", "20301102T000000Z-before-v2-to-v3",
                 "20301103T000000Z-before-v3-to-v4"):
        (folder / name).mkdir()
    monkeypatch.setattr(backup, "stamp", _stamps("20261122T000000Z"))
    await migrate(str(db))
    assert (folder / f"20261122T000000Z-before-v{OLD}-to-v{LATEST}").is_dir()


@pytest.mark.skipif(not hasattr(os, "chown"), reason="restore as root is POSIX only: Windows has no os.chown")
def test_a_restore_as_root_never_changes_the_owner_of_what_a_link_points_to(data, monkeypatch, tmp_path, capsys):
    """Run as root (`sudo pengumon restore --system`), restore gives the files it moved to the data directory's owner.
    A link the service account planted (pengumon.db-shm) must not make root hand over the file it points to."""
    db = data / "pengumon.db"
    sqlite3.connect(db).close()
    source = tmp_path / "backup"
    source.mkdir()
    con = sqlite3.connect(source / "pengumon.db")
    con.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    con.commit()
    con.close()
    victim = tmp_path / "root-only"
    victim.write_text("secret")
    chowned = []

    def chown(path, uid, gid, *, follow_symlinks=True):
        chowned.append((Path(path), follow_symlinks))

    monkeypatch.setattr(backup, "_owner_to_keep", lambda: (12345, 12345))
    monkeypatch.setattr(backup.os, "chown", chown)
    assert cli.main(["restore", str(source)]) == 0
    assert chowned and all(not follow for _, follow in chowned), "os.chown followed symbolic links"
    assert not [path for path, _ in chowned if path.is_symlink()]  # links are not touched at all


def test_restore_and_the_upgrade_backup_refuse_a_backups_folder_that_is_a_link(data, tmp_path, capsys):
    _make_db(data / "pengumon.db").close()
    folder = _backup_of(data, capsys)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    for entry in (data / "backups").iterdir():
        entry.rename(elsewhere / entry.name)
    (data / "backups").rmdir()
    os.symlink(elsewhere, data / "backups")
    with pytest.raises(SystemExit, match="symbolic link"):
        cli.main(["restore", str(elsewhere / os.path.basename(folder))])
    with pytest.raises(OSError, match="symbolic link"):
        backup.upgrade_backup(data / "pengumon.db", 1, 2)


def test_restoring_the_data_directory_itself_keeps_everything(data):
    db = data / "pengumon.db"
    _make_db(db).close()
    (data / "secrets.json").write_text('{"k": 1}')
    assert cli.main(["restore", str(data)]) == 0
    assert _rows(db) == 3 and (data / "secrets.json").read_text() == '{"k": 1}'


def test_the_start_check_creates_the_folder_of_a_configured_database_path_and_the_scratch_folder(data):
    from pengumon.db import storage

    storage.check_database(str(data / "sub" / "pengumon.db"))
    assert _user_version(data / "sub" / "pengumon.db") == LATEST
    assert (data / ".tmp").is_dir()  # SQLite's temporary files of the migration go here, not to the 64 MB /tmp


def test_two_backups_in_the_same_second_get_different_folders(data, monkeypatch):
    db = data / "pengumon.db"
    _make_db(db).close()
    monkeypatch.setattr(backup, "stamp", lambda: "20261122T000000Z")
    first = backup.make_backup(db, data / "backups")
    second = backup.make_backup(db, data / "backups", "before-v1-to-v2")
    third = backup.make_backup(db, data / "backups", "before-v1-to-v2")
    assert len({first, second, third}) == 3 and all(f.is_dir() for f in (first, second, third))
    assert backup._AUTOMATIC.match(third.name)  # the counter keeps the name one the pruning recognises


async def test_the_message_names_the_real_reason_not_always_a_full_disk(data, monkeypatch):
    db = data / "pengumon.db"
    await _old_database(db, monkeypatch)
    (data / "secrets.json").write_text("{}")
    other = data / "other"
    other.write_text("{}")
    (data / "secrets.json").unlink()
    os.symlink(other, data / "secrets.json")
    with pytest.raises(UpgradeBackupFailed) as info:
        await migrate(str(db))
    assert "symbolic link" in str(info.value) and "Free some disk space" not in str(info.value)
    monkeypatch.setattr(backup.shutil, "disk_usage", lambda p: type("U", (), {"free": 10})())
    (data / "secrets.json").unlink()
    with pytest.raises(UpgradeBackupFailed, match="Free some disk space"):
        await migrate(str(db))


async def test_too_little_room_for_the_upgrade_itself_warns_but_goes_ahead(data, monkeypatch, caplog):
    """Only the backup must fit: it is what makes the upgrade safe. Room for the migration is a warning."""
    db = data / "pengumon.db"
    await _old_database(db, monkeypatch)
    size = db.stat().st_size
    # room for the copy and the margin, but not for the database's size again
    monkeypatch.setattr(backup.shutil, "disk_usage",
                        lambda p: type("U", (), {"free": size + backup._FREE_SPACE_MARGIN + 1})())
    assert await migrate(str(db)) == LATEST
    assert "free for the upgrade" in caplog.text and len(_automatic(data)) == 1


async def test_the_upgrades_room_is_measured_on_the_databases_own_disk(data, monkeypatch, caplog, tmp_path):
    db = data / "pengumon.db"
    await _old_database(db, monkeypatch)
    other = tmp_path / "other-disk"
    other.mkdir()
    monkeypatch.setattr(backup, "_same_disk", lambda a, b: False)
    free = {str(data / "backups"): 10**12, str(data): 10}  # a roomy backups disk, a database disk with no room
    monkeypatch.setattr(backup.shutil, "disk_usage", lambda p: type("U", (), {"free": free[str(p)]})())
    assert await migrate(str(db)) == LATEST
    assert "10 MB are free for the upgrade" not in caplog.text and "free for the upgrade" in caplog.text


def test_restore_checks_again_right_before_it_changes_anything(data, capsys, monkeypatch):
    """An app that starts while the backup is being copied must stop the restore, with nothing changed."""
    db = data / "pengumon.db"
    _make_db(db).close()
    folder = _backup_of(data, capsys)
    answers = iter([None, "database is locked"])
    monkeypatch.setattr(backup, "_in_use", lambda path: next(answers))
    before = _digest(db)
    with pytest.raises(SystemExit, match="came into use"):
        cli.main(["restore", folder])
    assert _digest(db) == before
    assert sorted(os.listdir(data)) == ["backups", "pengumon.db", "pengumon.db-shm", "pengumon.db-wal"] or \
        sorted(os.listdir(data)) == ["backups", "pengumon.db"]  # no temporary copy is left behind
    assert [p.name for p in (data / "backups").iterdir()] == [os.path.basename(folder)]


def test_an_unknown_error_while_checking_counts_as_in_use(data, monkeypatch):
    db = data / "pengumon.db"
    _make_db(db).close()

    def failing(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(backup.sqlite3, "connect", failing)
    assert "disk I/O error" in backup._in_use(db)


def test_a_damaged_current_database_does_not_block_the_restore(data, capsys):
    db = data / "pengumon.db"
    _make_db(db).close()
    folder = _backup_of(data, capsys)
    db.write_bytes(b"not a database" * 1000)
    assert cli.main(["restore", folder]) == 0
    assert _rows(db) == 3


def _hot_journal_copy(path, tmp_path):
    """A rollback-mode database with a hot journal: a copy of the files taken while a big write was half done."""
    con = sqlite3.connect(path, isolation_level=None)
    con.execute("PRAGMA journal_mode=DELETE")
    con.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    con.execute("PRAGMA user_version=3")
    con.execute("BEGIN")
    con.executemany("INSERT INTO meta VALUES (?, ?)", [(str(i), "x" * 200) for i in range(50)])
    con.execute("COMMIT")
    con.execute("PRAGMA cache_size=2")
    con.execute("BEGIN")
    con.execute("UPDATE meta SET value = ?", ("y" * 200,))
    assert os.path.exists(f"{path}-journal")
    copy = tmp_path / "crashed"
    copy.mkdir()
    for suffix in ("", "-journal"):
        (copy / f"pengumon.db{suffix}").write_bytes(open(f"{path}{suffix}", "rb").read())
    con.close()
    return copy / "pengumon.db"


def test_a_database_with_a_hot_journal_can_be_looked_at_without_a_crash(tmp_path):
    crashed = _hot_journal_copy(tmp_path / "live.db", tmp_path)
    assert backup.schema_of(crashed) == (3, True)


def test_restore_moves_a_journal_file_aside_with_the_database(data, capsys):
    db = data / "pengumon.db"
    _make_db(db).close()
    folder = _backup_of(data, capsys)
    (data / "pengumon.db-journal").write_bytes(b"")
    assert cli.main(["restore", folder]) == 0
    [aside] = [p for p in (data / "backups").iterdir() if p.name.endswith("-before-restore")]
    assert (aside / "pengumon.db-journal").is_file() and not (data / "pengumon.db-journal").exists()


def test_when_putting_back_fails_the_message_says_where_every_file_is(data, capsys, monkeypatch):
    db = data / "pengumon.db"
    _make_db(db).close()
    (data / "secrets.json").write_text("{}")
    folder = _backup_of(data, capsys)
    real_replace, state = backup.os.replace, {"failed": False}

    def replace(src, dst):
        if state["failed"] or str(dst).endswith("secrets.json"):
            state["failed"] = True
            raise OSError("disk trouble")
        real_replace(src, dst)

    monkeypatch.setattr(backup.os, "replace", replace)
    with pytest.raises(SystemExit) as info:
        cli.main(["restore", folder])
    message = str(info.value.code)
    assert "could not be put back" in message and "before-restore" in message and "should be at" in message
    assert any(p.name.endswith("-before-restore") for p in (data / "backups").iterdir())  # kept, not deleted


def test_pengumon_db_exists_at_every_moment_of_a_restore(data, capsys, monkeypatch):
    """A crash between taking the old database away and putting the new one in would leave none, and the next start
    would make an empty one. The old one stays under its name until the new one is renamed over it."""
    db = data / "pengumon.db"
    _make_db(db).close()
    folder = _backup_of(data, capsys)
    con = sqlite3.connect(db)
    con.execute("INSERT INTO t VALUES (99)")
    con.commit()
    con.close()
    real_replace, seen = backup.os.replace, []

    def replace(src, dst):
        seen.append((db.is_file() and _rows(db), [p.name for p in (data / "backups").glob("*-before-restore/*")]))
        real_replace(src, dst)

    monkeypatch.setattr(backup.os, "replace", replace)
    assert cli.main(["restore", folder]) == 0
    assert seen[0][0] == 4 and "pengumon.db" in seen[0][1]  # the old one in place, and already kept in the aside folder


@pytest.mark.skipif(not hasattr(os, "chown"), reason="restore as root is POSIX only: Windows has no os.chown")
def test_a_restore_as_root_chowns_only_what_it_made_not_the_kept_files(data, monkeypatch, tmp_path):
    """A hard link planted in the data directory is kept in the before-restore folder as a regular file: handing it
    over would give away the file it shares an inode with (where protected_hardlinks is off)."""
    _make_db(data / "pengumon.db").close()
    folder = tmp_path / "backup"
    folder.mkdir()
    _make_db(folder / "pengumon.db").close()
    chowned = []
    monkeypatch.setattr(backup, "_owner_to_keep", lambda: (12345, 12345))
    monkeypatch.setattr(backup.os, "chown", lambda path, uid, gid, *, follow_symlinks=True: chowned.append(Path(path)))
    assert cli.main(["restore", str(folder)]) == 0
    [aside] = [p for p in (data / "backups").iterdir() if p.name.endswith("-before-restore")]
    assert aside in chowned and data / "pengumon.db" in chowned
    assert not [p for p in chowned if p.parent == aside]


def test_leftover_temporary_copies_of_a_killed_restore_are_removed_at_the_next_restore_and_at_start(data, capsys, caplog):
    import logging
    from pengumon.db import storage

    caplog.set_level(logging.INFO)

    _make_db(data / "pengumon.db").close()
    folder = _backup_of(data, capsys)
    (data / ".pengumon.db.restoring").write_bytes(b"half")
    assert cli.main(["restore", folder]) == 0
    assert not (data / ".pengumon.db.restoring").exists()
    (data / ".secrets.json.restoring").write_bytes(b"half")
    storage.check_database(str(data / "pengumon.db"))
    assert not (data / ".secrets.json.restoring").exists() and "left by a restore" in caplog.text


def test_same_second_folders_are_pruned_in_the_order_they_were_made(data):
    folder = data / "backups"
    folder.mkdir()
    names = ["20200101T000000Z-before-v10-to-v25", "20200101T000000Z-2-before-v10-to-v25",
             "20200101T000000Z-10-before-v10-to-v25", "20200101T000000Z-9-before-v10-to-v25",
             "20200101T000000Z-3-before-v10-to-v25"]
    for name in names:
        (folder / name).mkdir()
    backup.prune_automatic(folder)
    # newest three by (stamp, counter): -3-, -9-, -10-; the oldest at the lowest version is kept besides
    assert sorted(p.name for p in folder.iterdir()) == sorted([names[0], names[2], names[3], names[4]])


def test_restore_says_plainly_when_the_current_database_cannot_be_opened(data, capsys, monkeypatch):
    db = data / "pengumon.db"
    _make_db(db).close()
    folder = _backup_of(data, capsys)

    real_connect = sqlite3.connect

    def refused(target, *args, **kwargs):
        if target != str(db):
            return real_connect(target, *args, **kwargs)
        exc = sqlite3.OperationalError("unable to open database file")
        exc.sqlite_errorname = "SQLITE_CANTOPEN"
        raise exc

    monkeypatch.setattr(backup.sqlite3, "connect", refused)
    monkeypatch.setattr(backup, "_in_container", lambda: False)
    with pytest.raises(SystemExit) as info:
        cli.main(["restore", folder])
    message = str(info.value.code)
    assert "cannot be opened by this account" in message and "--system" in message and "running" not in message.split("--system")[0]
    assert _rows(db) == 3


def test_restore_flushes_the_new_files_and_the_folder_to_disk(data, capsys, monkeypatch):
    db = data / "pengumon.db"
    _make_db(db).close()
    folder = _backup_of(data, capsys)
    flushed = []
    monkeypatch.setattr(backup, "_fsync", lambda path: flushed.append(Path(path).name))
    assert cli.main(["restore", folder]) == 0
    assert ".pengumon.db.restoring" in flushed and data.name in flushed


def test_the_permission_advice_in_a_container_is_about_the_container_user(data, capsys, monkeypatch):
    db = data / "pengumon.db"
    _make_db(db).close()
    folder = _backup_of(data, capsys)

    def refused(target, *args, **kwargs):
        exc = sqlite3.OperationalError("unable to open database file")
        exc.sqlite_errorname = "SQLITE_CANTOPEN"
        raise exc

    real_connect = sqlite3.connect
    monkeypatch.setattr(backup.sqlite3, "connect", lambda t, *a, **k: refused(t) if t == str(db) else real_connect(t, *a, **k))
    monkeypatch.setattr(backup, "_in_container", lambda: True)
    with pytest.raises(SystemExit) as info:
        cli.main(["restore", folder])
    message = str(info.value.code)
    assert "restore container as the image's user" in message and "sudo" not in message and "(mode 0" in message


@pytest.mark.skipif(not hasattr(os, "link"), reason="needs hard links")
def test_as_root_restore_refuses_a_wal_file_with_a_second_name_before_opening_the_database(data, capsys, monkeypatch, tmp_path):
    """Opening the database as root makes SQLite give an existing -wal the database's owner: a hard link planted by the
    service's account would hand over the file it shares an inode with."""
    db = data / "pengumon.db"
    _make_db(db).close()
    folder = _backup_of(data, capsys)
    victim = tmp_path / "root-only"
    victim.write_text("x")
    (data / "pengumon.db-wal").unlink(missing_ok=True)
    os.link(victim, data / "pengumon.db-wal")
    opened = []
    real_connect = sqlite3.connect
    monkeypatch.setattr(backup.sqlite3, "connect", lambda *a, **k: opened.append(a) or real_connect(*a, **k))
    monkeypatch.setattr(backup.os, "geteuid", lambda: 0, raising=False)
    with pytest.raises(SystemExit, match="single name"):
        cli.main(["restore", folder])
    assert not [a for a in opened if a and a[0] == str(db)]  # refused before the database was opened
    monkeypatch.setattr(backup.os, "geteuid", lambda: 1000, raising=False)  # not root: a plain -wal is SQLite's business


@pytest.mark.skipif(not hasattr(os, "symlink") or os.name == "nt", reason="symbolic links need privileges on Windows")
def test_a_symlinked_wal_is_refused_as_a_link(data, capsys, tmp_path):
    db = data / "pengumon.db"
    _make_db(db).close()
    folder = _backup_of(data, capsys)
    (data / "pengumon.db-wal").unlink(missing_ok=True)
    os.symlink(tmp_path / "elsewhere", data / "pengumon.db-wal")
    with pytest.raises(SystemExit, match="pengumon.db-wal is a symbolic link"):
        cli.main(["restore", folder])


def test_only_the_names_restore_uses_are_cleaned_up(data, tmp_path):
    from pengumon.db import storage

    other = tmp_path / "pg" / "custom.db"
    other.parent.mkdir()
    # (the side files' names are a killed roll-back's: a leftover would keep the next one from putting the file back)
    for name in (".custom.db.restoring", ".custom.db-wal.restoring", ".custom.db-shm.restoring", ".custom.db-journal.restoring",
                 ".secrets.json.restoring", ".foo.restoring"):
        (other.parent / name).write_bytes(b"x")
    storage.check_database(str(other))
    assert sorted(p.name for p in other.parent.glob(".*.restoring")) == [".foo.restoring"]  # another program's file stays


def test_the_restore_output_says_kept_not_moved(data, capsys):
    _make_db(data / "pengumon.db").close()
    folder = _backup_of(data, capsys)
    assert cli.main(["restore", folder]) == 0
    out = capsys.readouterr().out
    assert "kept, not deleted" in out and "moved" not in out


def test_the_in_use_message_does_not_repeat_itself(data, capsys):
    live = _make_db(data / "pengumon.db")
    folder = _backup_of(data, capsys)
    live.execute("SELECT * FROM t").fetchall()
    with pytest.raises(SystemExit) as info:
        cli.main(["restore", folder])
    assert str(info.value.code).lower().count("stop it") == 1
    live.close()


# ---- a backup that is damaged or empty is never restored ----

def _damaged_database(path):
    """A database whose schema reads but whose integrity check fails: one byte of an index page flipped, so a row is missing
    from the index (`PRAGMA integrity_check`: "row 1 missing from index i")."""
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE t (a INTEGER, b TEXT)")
    con.execute("CREATE INDEX i ON t(b)")
    con.executemany("INSERT INTO t VALUES (?, ?)", [(n, f"v{n}") for n in range(50)])
    con.commit()
    root = con.execute("SELECT rootpage FROM sqlite_master WHERE name = 'i'").fetchone()[0]
    page = con.execute("PRAGMA page_size").fetchone()[0]
    con.close()
    raw = bytearray(path.read_bytes())
    raw[(root - 1) * page + page - 3] ^= 0xFF
    path.write_bytes(raw)
    check = sqlite3.connect(path)
    try:
        assert check.execute("PRAGMA integrity_check").fetchone()[0] != "ok"  # the fixture really is damaged
    finally:
        check.close()


def test_restore_refuses_a_damaged_database_and_changes_nothing(data, tmp_path):
    live = data / "pengumon.db"
    _make_db(live).close()
    before = _digest(live)
    folder = tmp_path / "damaged"
    folder.mkdir()
    _damaged_database(folder / "pengumon.db")
    with pytest.raises(SystemExit) as info:
        cli.main(["restore", str(folder)])
    assert "is damaged (SQLite's integrity check says: row 1 missing from index i)" in str(info.value.code)
    assert _digest(live) == before and not (data / "backups").exists()  # not even a before-restore folder


@pytest.mark.parametrize("how", ["no file content", "tables dropped"])
def test_restore_refuses_an_empty_database_and_changes_nothing(data, tmp_path, how):
    live = data / "pengumon.db"
    _make_db(live).close()
    before = _digest(live)
    folder = tmp_path / "empty-db"
    folder.mkdir()
    path = folder / "pengumon.db"
    if how == "no file content":
        path.write_bytes(b"")  # SQLite reads a zero-byte file as a database with nothing in it
    else:
        con = sqlite3.connect(path)
        con.execute("CREATE TABLE t (a)")
        con.commit()
        con.execute("DROP TABLE t")
        con.commit()
        con.close()
        assert path.stat().st_size > 0
    with pytest.raises(SystemExit) as info:
        cli.main(["restore", str(folder)])
    assert "is an empty database; refusing to replace your data with it" in str(info.value.code)
    assert _digest(live) == before and not (data / "backups").exists()
