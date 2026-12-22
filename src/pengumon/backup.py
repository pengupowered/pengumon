"""Backups of the data and putting one back: `pengumon backup` and `pengumon restore` (cli.py), and the automatic backup
the app makes before it upgrades a database to a newer schema (db/migrations/__init__.py).

A backup is a timestamped folder holding `pengumon.db` (a consistent snapshot, db/snapshot.py), and `secrets.json` and
`sessions.json` when they exist. Standard library only, apart from the snapshot and the path rules."""

import errno
import logging
import os
import re
import shutil
import sqlite3
import stat
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Tuple

from pengumon import paths
from pengumon.db.snapshot import read_only_uri, snapshot_database

logger = logging.getLogger("pengumon.db")

SKIP_ENV = "PENGUMON_SKIP_UPGRADE_BACKUP"
KEEP_AUTOMATIC = 3  # the newest automatic backups kept; older ones are deleted after each new one
EXTRA_FILES = ("secrets.json", "sessions.json")
SIDE_SUFFIXES = ("-wal", "-shm", "-journal")  # what SQLite writes beside the database
# Only a folder with exactly this name is ever pruned, so a backup made by `pengumon backup` (a bare stamp), a
# before-restore folder, or anything the owner put there is never deleted by Pengumon.
_AUTOMATIC = re.compile(r"^(\d{8}T\d{6}Z)(?:-(\d+))?-before-v(\d+)-to-v(\d+)$")
_FREE_SPACE_MARGIN = 1024 * 1024
_NEW_PRIVATE_FILE = (os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
                     | getattr(os, "O_BINARY", 0))


class NotEnoughSpace(OSError):
    """The disk has too little free space for a backup (and the upgrade after it)."""


class RestoreError(Exception):
    """A restore Pengumon refuses to do, in words for the person running it. Nothing was changed."""


def stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def copy_private_file(source: Path, target: Path, purpose: str = "back up") -> None:
    """Copies a regular file without following a symbolic link (a link in the data directory could point at any file
    this account can read). The source is opened with O_NOFOLLOW where the OS has it; a link is refused everywhere.
    `target` must not exist yet: it is created with mode 0600, so no other account can open it at any moment, whatever
    the umask is."""
    message = f"{source} is a symbolic link; refusing to {purpose} what it points to"
    if source.is_symlink():
        raise OSError(message)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(source, flags)
    except OSError as exc:
        if getattr(exc, "errno", None) == getattr(errno, "ELOOP", None):
            raise OSError(message) from exc
        raise
    with os.fdopen(fd, "rb") as src, os.fdopen(os.open(target, _NEW_PRIVATE_FILE, 0o600), "wb") as dst:
        shutil.copyfileobj(src, dst)


def make_backup(db: Path, parent: Path, label: str = "") -> Path:
    """Copies the database at `db` (a snapshot, safe while the app writes) and the secrets and sessions files into a new
    folder `parent/<UTC stamp>[-label]` and returns it. A second backup in the same second gets `-2`, `-3` ... after the
    stamp, so a name is never taken (and no earlier backup is ever overwritten). Raises sqlite3.Error or OSError when
    copying fails; a failed backup leaves no folder behind."""
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    now = stamp()
    for n in range(1, 1000):
        folder = parent / (now + ("" if n == 1 else f"-{n}") + (f"-{label}" if label else ""))
        try:
            folder.mkdir(mode=0o700)
            break
        except FileExistsError:
            continue
    else:
        raise OSError(f"no free folder name for a backup in {parent}")
    try:
        snapshot_database(db, folder / "pengumon.db")
        for source in (paths.secrets_path(), paths.sessions_path()):
            if source.is_symlink() or source.is_file():
                copy_private_file(source, folder / source.name)
    except (sqlite3.Error, OSError):
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return folder


def schema_of(db_path) -> Tuple[int, bool]:
    """(schema version, whether the database has any table) of the database file, without creating it: a missing file
    is (0, False). It opens read-only, so a database newer than this build is not written to; only a database with a hot
    rollback journal (a crash in the middle of a write in the old journal mode, which a restored copy is in) cannot be
    read that way, and is opened read-write once, which rolls the half-written change back as any start would.
    Raises sqlite3.Error for a file that is not a database."""
    path = Path(db_path)
    if not path.is_file():
        return 0, False
    try:
        return _read_schema(sqlite3.connect(read_only_uri(path), uri=True, timeout=30))
    except sqlite3.OperationalError as exc:
        if "readonly" not in str(exc):
            raise
    return _read_schema(sqlite3.connect(str(path), timeout=30))


def _read_schema(con) -> Tuple[int, bool]:
    try:
        version = con.execute("PRAGMA user_version").fetchone()[0]
        tables = con.execute("SELECT COUNT(*) FROM sqlite_master WHERE type = 'table'").fetchone()[0]
    finally:
        con.close()
    return version, bool(tables)


def _same_disk(a: Path, b: Path) -> bool:
    return os.stat(a).st_dev == os.stat(b).st_dev


def upgrade_backup(db_path, old_version: int, new_version: int) -> Path:
    """The automatic backup before a schema upgrade, in backups_dir()/<stamp>-before-v<old>-to-v<new>. Refuses (raises
    NotEnoughSpace) only when the copy itself, at most the database and its write-ahead log, does not fit on the
    backups folder's disk: a start must not go ahead without it. The upgrade needs about the database's size again
    (a migration that rewrites a table, and the VACUUM); that is measured on the database's own disk (together with the
    copy when it is the same disk), and when it looks short a warning says so and the upgrade goes ahead anyway, since
    most migrations need far less. Prunes (prune_automatic) after it. Raises OSError or sqlite3.Error, with a message
    that says why; nothing is left behind then."""
    db = Path(db_path)
    parent = paths.backups_dir()
    if parent.is_symlink():  # root's restore and the app's own pruning must not be led somewhere else by a link
        raise OSError(f"{parent} is a symbolic link; refusing to put backups where it points")
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    size = db.stat().st_size
    copy = size + (Path(f"{db}-wal").stat().st_size if Path(f"{db}-wal").is_file() else 0)
    free = shutil.disk_usage(parent).free
    if free < copy + _FREE_SPACE_MARGIN:
        raise NotEnoughSpace(f"not enough free space in {parent} for a copy of the database: "
                             f"{(copy + _FREE_SPACE_MARGIN) / 1e6:.0f} MB needed, {free / 1e6:.0f} MB free")
    shared = _same_disk(parent, db.parent)
    upgrade_free = free - copy if shared else shutil.disk_usage(db.parent).free
    if upgrade_free < size + _FREE_SPACE_MARGIN:
        logger.warning(f"Only {upgrade_free / 1e6:.0f} MB are free for the upgrade{' after the backup' if shared else ''}; "
                       f"a migration that rewrites a big table can need about the size of the database "
                       f"({size / 1e6:.0f} MB). Going ahead: the backup is made. Free some space if the upgrade fails.")
    folder = make_backup(db, parent, f"before-v{old_version}-to-v{new_version}")
    logger.info(f"Backed up the data to {folder} before upgrading the database from schema v{old_version} "
                f"to v{new_version}")
    try:
        prune_automatic(parent, keep_folder=folder)
    except OSError as exc:  # old copies left behind are no reason to stop the upgrade
        logger.warning(f"Could not delete old automatic backups in {parent}: {exc}")
    return folder


def prune_automatic(parent: Path, keep: int = KEEP_AUTOMATIC, keep_folder: Optional[Path] = None) -> List[Path]:
    """Deletes automatic backup folders in `parent` and returns them. Kept are:
      - the newest `keep` by name (the UTC stamp, then the counter), and `keep_folder`, the one just made, always (a
        clock set back sorts a new folder as the oldest);
      - the folder with the lowest "from" version, unless a later folder starts at or past its "to" version (that
        upgrade then finished). A migration that fails half way leaves the database in between, and a restart that
        restarts it backs up again at each start: without this rule the restarts push the backup at the old version,
        the one the old release can start on, out of the newest three.
    Nothing else is touched, and a symbolic link is never followed."""
    found, order = {}, {}
    for p in parent.iterdir():
        m = _AUTOMATIC.match(p.name)
        if m and p.is_dir() and not p.is_symlink():
            found[p] = (int(m.group(3)), int(m.group(4)))
            order[p] = (m.group(1), int(m.group(2) or 1))  # the stamp, then the counter as a number (none is 1)
    ordered = sorted(found, key=lambda p: order[p])
    protected = set(ordered[-keep:]) if keep else set()
    if keep_folder is not None:
        protected.add(keep_folder)
    if found:
        lowest = min(found, key=lambda p: (found[p][0], order[p]))  # the oldest of those at the lowest version
        if not any(old >= found[lowest][1] for old, _ in found.values()):
            protected.add(lowest)
    old_folders = [p for p in ordered if p not in protected]
    for folder in old_folders:
        shutil.rmtree(folder)
        logger.info(f"Deleted the old automatic backup {folder}")
    return old_folders


# ---- restore ----

_DAMAGE = ("SQLITE_NOTADB", "SQLITE_CORRUPT")
_PERMISSION = ("SQLITE_CANTOPEN", "SQLITE_PERM", "SQLITE_READONLY", "SQLITE_AUTH")


def _owner_name(path: Path) -> str:
    try:
        st = path.stat()
    except OSError:
        return "another account"
    try:
        import pwd
        return f"{pwd.getpwuid(st.st_uid).pw_name} (mode {st.st_mode & 0o777:04o})"
    except (ImportError, KeyError):
        return f"user id {st.st_uid} (mode {st.st_mode & 0o777:04o})"


def _in_container() -> bool:
    return os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv")


def _check_sidecars(db: Path) -> None:
    """Refuses, before the database is opened, a -wal, -shm or -journal file that is a symbolic link, and when running
    as root also one that is not a plain file with a single name: opening the database makes SQLite give an existing
    -wal the database's owner, which for a hard link planted by the service's account (where the system does not
    protect hard links) would hand over the file it shares an inode with."""
    is_root = hasattr(os, "geteuid") and os.geteuid() == 0
    for suffix in SIDE_SUFFIXES:
        side = Path(f"{db}{suffix}")
        if side.is_symlink():
            raise RestoreError(f"{side} is a symbolic link; refusing to restore with it in place")
        if is_root and os.path.lexists(side):
            st = side.lstat()
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                raise RestoreError(f"{side} is not a plain file with a single name (it has {st.st_nlink} links); "
                                   "refusing to open the database as root with it in place. Look at who made it, "
                                   "and remove it if it is not Pengumon's.")


def _in_use(db: Path) -> Optional[str]:
    """None when no other process has the database open, else why it counts as in use. Taken as an exclusive lock on
    the database in WAL mode, which SQLite refuses while any other connection (the running app's, which are open for
    its whole life) is open: it holds also while the app is idle between writes, where a plain write lock would be
    free. A port or pid check would miss a Pengumon running under another account or in a container on the same data,
    and flag an unrelated program on the port. Only a file that is plainly not a database (or corrupt) counts as not in
    use, since damage may be the reason to restore; any other error is taken as in use, never as free."""
    if not db.is_file():
        return None
    _check_sidecars(db)
    con = None
    try:
        con = sqlite3.connect(str(db), timeout=0, isolation_level=None)
        con.execute("PRAGMA locking_mode=EXCLUSIVE")
        con.execute("BEGIN EXCLUSIVE")
        con.execute("COMMIT")
        return None
    except sqlite3.Error as exc:
        name = getattr(exc, "sqlite_errorname", "")
        if name in _DAMAGE:
            return None
        if name in _PERMISSION:
            owner = _owner_name(db)
            how = ("Run the restore container as the image's user (uid 10001) or as root (`docker run --user ...`)"
                   if _in_container() else
                   "Run the restore as the account that owns it (for the system service: `sudo pengumon restore "
                   "--system <folder>`)")
            raise RestoreError(f"the current database {db} cannot be opened by this account ({exc}); it belongs to "
                               f"{owner}. {how}, so that a database in use can be told apart from one that cannot "
                               "be read.") from exc
        return str(exc)
    finally:
        if con is not None:
            con.close()


def check_backup_folder(folder: Path, latest_version: int) -> Tuple[Path, int, List[Path]]:
    """(the backup's database, its schema version, the extra files it holds) of a backup folder, or RestoreError."""
    if not folder.is_dir() or folder.is_symlink():
        raise RestoreError(f"{folder} is not a backup folder (not a folder, or a symbolic link)")
    db = folder / "pengumon.db"
    if db.is_symlink():
        raise RestoreError(f"{db} is a symbolic link; refusing to restore what it points to")
    if not db.is_file():
        raise RestoreError(f"{folder} has no pengumon.db: it is not a backup made by `pengumon backup`")
    try:
        version, has_tables = schema_of(db)
        con = sqlite3.connect(read_only_uri(db), uri=True)
        try:
            verdict = con.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            con.close()
    except sqlite3.Error as exc:
        raise RestoreError(f"{db} is not a valid SQLite database ({exc})") from exc
    if verdict != "ok":
        raise RestoreError(f"{db} is damaged (SQLite's integrity check says: {verdict})")
    if not has_tables:
        raise RestoreError(f"{db} is an empty database; refusing to replace your data with it")
    if version > latest_version:
        raise RestoreError(f"{db} was written by a newer Pengumon (schema v{version}); this version understands up to "
                           f"v{latest_version}. Install the newer version to restore it.")
    extras = []
    for name in EXTRA_FILES:
        source = folder / name
        if source.is_symlink():
            raise RestoreError(f"{source} is a symbolic link; refusing to restore what it points to")
        if source.is_file():
            extras.append(source)
    return db, version, extras


STOP_HELP = ("If Pengumon is running on this data, stop it: `systemctl stop pengumon` (system service; `systemctl --user stop pengumon` for a user "
             "one), `launchctl bootout system/<label>` (macOS; `pengumon service status` shows it), "
             "`schtasks /End /TN Pengumon` (Windows), or `docker compose stop` / `docker stop pengumon` (container). "
             "Then run the restore again.")


def _fsync(path: Path) -> None:
    """Flushes a file, or a folder (so a new name survives a power cut), to disk; a platform without it is skipped."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def restore_temp_names(db_name: str = "pengumon.db") -> List[str]:
    """The names restore gives its temporary copies: `.<name>.restoring` for each file it restores, and for the database's
    side files, which it puts back that way when it fails."""
    sides = [f"{db_name}{suffix}" for suffix in SIDE_SUFFIXES]
    return [f".{name}.restoring" for name in dict.fromkeys([db_name, *sides, *EXTRA_FILES])]


def remove_stale_restore_temps(folder: Path, db_name: str = "pengumon.db") -> List[Path]:
    """Deletes the temporary copies a restore that was killed left in `folder` (only the names restore itself uses,
    see restore_temp_names; another program's `.something.restoring` is not touched), and returns them."""
    found = []
    if folder.is_dir():
        for name in restore_temp_names(db_name):
            entry = folder / name
            if os.path.lexists(entry):
                try:
                    entry.unlink()
                except OSError as exc:
                    logger.warning(f"Could not delete the leftover {entry}: {exc}")
                    continue
                found.append(entry)
                logger.info(f"Deleted {entry}, left by a restore that did not finish")
    return found


def _keep_copy(current: Path, destination: Path) -> None:
    """Gives `current` a second name `destination` that survives the original being replaced: a hard link, or a copy
    where links are not possible (another file system). A symbolic link is copied as a link, never followed."""
    try:
        os.link(current, destination, follow_symlinks=False)
    except (OSError, NotImplementedError):
        if current.is_symlink():
            os.symlink(os.readlink(current), destination)
        else:
            copy_private_file(current, destination, "keep")  # (private from the start: it can be secrets.json) ...
            shutil.copystat(current, destination)  # ... then the mode and times the original has


def restore(folder: Path, db_target: Path, latest_version: int) -> Tuple[Path, int, List[str]]:
    """Puts the backup `folder` in place of the current data. Returns (the folder the replaced files were kept in, the
    restored schema version, the names of the files restored). Raises RestoreError, with nothing changed, when the
    backup is not usable or Pengumon has the database open. The replaced files are kept, never deleted. Secrets and
    sessions are replaced only when the backup holds them, so a backup made without them keeps the current ones.

    The window in which the data is half replaced is kept small, and `pengumon.db` exists at every moment: the backup
    is first copied to temporary names next to the targets (and flushed to disk); the database is checked again for
    another process right before; the current files get a second name in the before-restore folder (a hard link, or a
    copy); the write-ahead and journal files of the old database are removed (they would corrupt the new one); and each
    restored copy is renamed over its live name, which is atomic."""
    source_db, version, extras = check_backup_folder(folder, latest_version)
    why = _in_use(db_target)
    if why:
        raise RestoreError(f"{db_target} is in use by another process, or could not be checked ({why}). {STOP_HELP}")
    backups = paths.backups_dir()
    if backups.is_symlink():
        raise RestoreError(f"{backups} is a symbolic link; refusing to keep the replaced data where it points")
    pairs = [(source_db, db_target)] + [(e, paths.data_dir() / e.name) for e in extras]
    aside = backups / f"{stamp()}-before-restore"
    n = 1
    while aside.exists():
        n += 1
        aside = backups / f"{stamp()}-{n}-before-restore"
    owner = _owner_to_keep()
    created = [] if backups.exists() else [backups]
    paths.ensure_data_dir()  # (0700: made as a parent of the backups folder it would get the umask's mode)
    backups.mkdir(mode=0o700, parents=True, exist_ok=True)
    aside.mkdir(mode=0o700)
    created.append(aside)
    db_target.parent.mkdir(parents=True, exist_ok=True)
    for stale_folder in {t.parent for _, t in pairs}:
        remove_stale_restore_temps(stale_folder, db_target.name)
    temps = [(target.parent / f".{target.name}.restoring", target) for _, target in pairs]
    sidecars = [Path(f"{db_target}{suffix}") for suffix in SIDE_SUFFIXES]
    kept: List[Tuple[Path, Path]] = []  # (live name, its second name in `aside`)
    placed: List[Path] = []
    removed: List[Path] = []
    try:
        for (source, _), (temp, _) in zip(pairs, temps):
            copy_private_file(source, temp, "restore")
            _fsync(temp)
        why = _in_use(db_target)  # again, right before the changes: a start since the first look must stop us
        if why:
            raise RestoreError(f"{db_target} came into use by another process ({why}) while the backup was copied. "
                               f"Nothing was changed. {STOP_HELP}")
        for current in [t for _, t in temps] + sidecars:
            if os.path.lexists(current):
                _keep_copy(current, aside / current.name)
                kept.append((current, aside / current.name))
        for current in sidecars:
            if os.path.lexists(current):
                os.unlink(current)
                removed.append(current)
        for temp, target in temps:
            os.replace(temp, target)
            placed.append(target)
    except (OSError, RestoreError) as exc:
        for temp, _ in temps:
            try:
                os.unlink(temp)
            except OSError:
                pass
        stuck = []
        had = {original for original, _ in kept}
        for target in placed:
            if target not in had:
                target.unlink(missing_ok=True)
        for original, second in kept:
            if original in placed or original in removed:
                try:  # a copy under a temporary name, renamed over (or into) the live name
                    back = original.parent / f".{original.name}.restoring"
                    _keep_copy(second, back)
                    os.replace(back, original)
                except OSError as err:
                    stuck.append(f"{second} (should be at {original}: {err})")
        if stuck:
            raise RestoreError(f"the restore failed ({exc}) and some files could not be put back. Nothing was deleted; "
                               "these are in the folder the replaced data was kept in, and belong where it says: "
                               + "; ".join(stuck)) from exc
        shutil.rmtree(aside, ignore_errors=True)
        if isinstance(exc, RestoreError):
            raise
        raise RestoreError(f"the restore failed ({exc}); the current data was put back as it was") from exc
    _fsync(db_target.parent)
    _fsync(aside)
    if owner:  # run as root for the system service: only what restore itself made, never what a link or a hard link
        # (planted in the data directory, kept in `aside`) leads to
        for path in created + placed:
            if not path.is_symlink():
                os.chown(path, *owner, follow_symlinks=False)
    return aside, version, [t.name for _, t in pairs]


def _owner_to_keep() -> Optional[Tuple[int, int]]:
    """(uid, gid) of the data directory when running as root, else None: what restored files are given to."""
    if not hasattr(os, "geteuid") or os.geteuid() != 0 or not paths.data_dir().is_dir():
        return None
    st = paths.data_dir().stat()
    return st.st_uid, st.st_gid
