"""
Timestamped snapshots of the SQLite database.

Why not just copy the file? The bot runs SQLite in WAL mode (see
``database.py``), so recent commits may still live in the ``-wal`` sidecar
rather than the ``.db`` itself. A plain ``cp scrims.db`` can therefore capture a
stale or torn snapshot. SQLite's online backup API copies a transactionally
consistent view — including anything still in the WAL — while the bot keeps
running, and writes it as a single self-contained file.

The bot takes snapshots on a schedule by itself (see ``commands/autobackup.py``);
this module is also runnable by hand:

    python backup.py            # take a snapshot now, prune old ones
    python backup.py --list     # show existing snapshots
    python backup.py --keep 30  # override retention for this run

Restoring is a file copy — stop the bot first, then::

    cp backups/scrims-20260714-1200.db scrims.db

deleting any leftover ``scrims.db-wal`` / ``scrims.db-shm`` beside it.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

#: Timestamp format used in snapshot filenames. Zero-padded throughout, so
#: lexicographic sorting of names is also chronological ordering.
_STAMP_FORMAT = "%Y%m%d-%H%M%S"


def _snapshot_name(prefix: str, when: datetime) -> str:
    return f"{prefix}-{when.strftime(_STAMP_FORMAT)}.db"


def _name_pattern(prefix: str) -> re.Pattern[str]:
    return re.compile(rf"^{re.escape(prefix)}-(\d{{8}}-\d{{6}})\.db$")


def list_backups(backup_dir: Path | str, prefix: str = "scrims") -> list[Path]:
    """Existing snapshots for ``prefix``, oldest first."""
    backup_dir = Path(backup_dir)
    if not backup_dir.is_dir():
        return []
    pattern = _name_pattern(prefix)
    found = [p for p in backup_dir.iterdir() if pattern.match(p.name)]
    return sorted(found, key=lambda p: p.name)


def latest_backup_time(
    backup_dir: Path | str, prefix: str = "scrims"
) -> datetime | None:
    """When the most recent snapshot was taken (UTC), or None if there are none.

    Read from the filename rather than the file's mtime, which copying or
    restoring a backup would disturb.
    """
    backups = list_backups(backup_dir, prefix)
    if not backups:
        return None
    stamp = _name_pattern(prefix).match(backups[-1].name).group(1)  # type: ignore[union-attr]
    return datetime.strptime(stamp, _STAMP_FORMAT).replace(tzinfo=timezone.utc)


def prune_backups(
    backup_dir: Path | str, prefix: str = "scrims", keep: int = 14
) -> list[Path]:
    """Delete all but the newest ``keep`` snapshots. ``keep <= 0`` keeps all."""
    if keep <= 0:
        return []
    backups = list_backups(backup_dir, prefix)
    stale = backups[:-keep] if len(backups) > keep else []
    for path in stale:
        path.unlink(missing_ok=True)
    return stale


def create_backup(
    db_path: Path | str,
    backup_dir: Path | str,
    keep: int = 14,
) -> tuple[Path, list[Path]]:
    """Snapshot ``db_path`` into ``backup_dir``, then prune old snapshots.

    Safe to call while the bot is running. Returns the new snapshot's path and
    the list of pruned ones.
    """
    db_path, backup_dir = Path(db_path), Path(backup_dir)
    if not db_path.exists():
        raise FileNotFoundError(f"No database at {db_path}")

    backup_dir.mkdir(parents=True, exist_ok=True)
    dest = backup_dir / _snapshot_name(db_path.stem, datetime.now(timezone.utc))

    # Opened read-write, NOT read-only: recovering a leftover -wal into the
    # snapshot needs write access, and a read-only open would silently miss
    # those commits when the bot isn't currently running.
    src = sqlite3.connect(str(db_path))
    try:
        dst = sqlite3.connect(str(dest))
        try:
            with dst:
                src.backup(dst)
        finally:
            # Closing checkpoints the copy's own WAL, leaving a single
            # self-contained file with no sidecars to carry around.
            dst.close()
    finally:
        src.close()

    return dest, prune_backups(backup_dir, db_path.stem, keep)


def _human_size(path: Path) -> str:
    kb = path.stat().st_size / 1024
    return f"{kb / 1024:.1f} MB" if kb >= 1024 else f"{kb:.0f} KB"


def main(argv: list[str] | None = None) -> int:
    import argparse

    import config

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--db", default=config.DATABASE_PATH,
                        help="database to snapshot (default: %(default)s)")
    parser.add_argument("--dir", default=config.BACKUP_DIR, dest="backup_dir",
                        help="where snapshots go (default: %(default)s)")
    parser.add_argument("--keep", type=int, default=config.BACKUP_KEEP,
                        help="snapshots to retain, 0 = all (default: %(default)s)")
    parser.add_argument("--list", action="store_true", dest="list_only",
                        help="list existing snapshots and exit")
    args = parser.parse_args(argv)

    prefix = Path(args.db).stem

    if args.list_only:
        backups = list_backups(args.backup_dir, prefix)
        if not backups:
            print(f"No snapshots in {args.backup_dir}")
            return 0
        print(f"{len(backups)} snapshot(s) in {args.backup_dir}:")
        for path in backups:
            print(f"  {path.name}  ({_human_size(path)})")
        return 0

    try:
        dest, pruned = create_backup(args.db, args.backup_dir, args.keep)
    except FileNotFoundError as exc:
        print(f"error: {exc}")
        return 1

    print(f"Backed up to {dest}  ({_human_size(dest)})")
    if pruned:
        print(f"Pruned {len(pruned)} old snapshot(s), keeping the newest "
              f"{args.keep}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
