"""
Restore from a backup made by scripts/backup.py.

    python -m scripts.restore db backups/db/hrms_20261128_020000.dump
    python -m scripts.restore docs backups/documents/documents_20261128_020000.zip
    python -m scripts.restore db latest          # newest dump in BACKUP_DIR
    python -m scripts.restore docs latest

Both commands ask for confirmation (type the database name / "yes"); pass
--yes to skip it in automation. Restoring the DB REPLACES current data.
Stop the API first so no one writes during the restore.

The backup is checked first: a damaged or foreign file is refused and nothing is changed. What was there
before is kept next to it as `*.before-restore-<time>`.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath

from sqlalchemy.engine import make_url

from app.core.config import settings
from scripts.backup import copy_sqlite, log, pg_connection_args, pg_tool, private, sqlite_path, sqlite_problem, zip_problem


def _latest(folder: Path, pattern: str) -> Path:
    files = sorted(folder.glob(pattern), key=lambda f: f.stat().st_mtime)
    if not files:
        sys.exit(f"No backups matching {pattern} in {folder}")
    return files[-1]


def _existing(path: Path) -> Path:
    if not path.is_file():
        sys.exit(f"There is no file at {path}")
    return path


def restore_sqlite(db_file: Path, path: Path, assume_yes: bool) -> None:
    if problem := sqlite_problem(path):
        sys.exit(f"Not restored: {path.name} can't be used, {problem}. Nothing was changed.")
    if not assume_yes:
        if input(f"This will OVERWRITE {db_file.name} with {path.name}. Type 'yes' to continue: ").strip().lower() != "yes":
            sys.exit("Aborted.")
    if db_file.exists():  # keep the current DB until the restore succeeds
        aside = db_file.with_name(f"{db_file.stem}.before-restore-{datetime.now():%Y%m%d_%H%M%S}{db_file.suffix}")
        copy_sqlite(db_file, aside)
        private(aside)
        log.info("Current database copied to %s", aside.name)
    db_file.parent.mkdir(parents=True, exist_ok=True)
    try:
        copy_sqlite(path, db_file)
    except sqlite3.OperationalError as exc:
        sys.exit(f"Not restored: {exc}. Stop HRMS (Ctrl+C in its terminal) and try again.")
    if problem := sqlite_problem(db_file):
        sys.exit(f"The restored database can't be used: {problem}. The previous one is kept as *.before-restore-*.")
    log.info("Database restored. Run `alembic upgrade head` if the backup predates the current schema.")


def restore_db(path: Path, assume_yes: bool) -> None:
    if (db_file := sqlite_path()) is not None:
        return restore_sqlite(db_file, path, assume_yes)
    db_name = make_url(settings.database_url).database
    if not assume_yes:
        answer = input(f"This will OVERWRITE database '{db_name}' with {path.name}. Type the database name to continue: ")
        if answer.strip() != db_name:
            sys.exit("Aborted.")
    conn_args, env = pg_connection_args()
    cmd = [pg_tool("pg_restore"), *conn_args, "--clean", "--if-exists", "--no-owner", "--single-transaction",
           "--exit-on-error", str(path)]
    log.info("Restoring %s into %s ...", path.name, db_name)
    result = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if result.returncode != 0:
        sys.exit(f"pg_restore failed (no changes applied): {result.stderr.strip()}")
    log.info("Database restored. Run `alembic upgrade head` if the backup predates the current schema.")


def restore_docs(path: Path, assume_yes: bool) -> None:
    dest = Path(settings.upload_dir)
    if problem := zip_problem(path):
        sys.exit(f"Not restored: {path.name} can't be used, {problem}. Nothing was changed.")
    if not assume_yes:
        if input(f"Replace all files in {dest} with {path.name}? (yes/no): ").strip().lower() != "yes":
            sys.exit("Aborted.")
    incoming = dest.with_name(f"{dest.name}.restoring")
    with zipfile.ZipFile(path) as zf:
        bad = [n for n in zf.namelist() if unsafe_name(n)]
        if bad:
            sys.exit(f"Refusing to restore: unsafe paths in archive {bad[:3]}")
        shutil.rmtree(incoming, ignore_errors=True)
        incoming.mkdir(parents=True)
        zf.extractall(incoming)
    if dest.exists():  # swapped in only once everything has been unpacked
        aside = dest.with_name(f"{dest.name}.before-restore-{datetime.now():%Y%m%d_%H%M%S}")
        os.replace(dest, aside)
        log.info("Previous documents moved to %s", aside)
    os.replace(incoming, dest)
    log.info("Documents restored to %s", dest)


def unsafe_name(name: str) -> bool:
    """Would this archive entry land outside the documents folder (on Windows or elsewhere)?"""
    for kind in (PurePosixPath, PureWindowsPath):
        p = kind(name)
        if p.is_absolute() or p.drive or p.root or ".." in p.parts:
            return True
    return False


def main() -> None:
    parser = argparse.ArgumentParser(description="Restore HRMS backups")
    parser.add_argument("target", choices=["db", "docs"])
    parser.add_argument("file", help="backup file path, or 'latest'")
    parser.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    args = parser.parse_args()
    root = Path(settings.backup_dir)
    if args.target == "db":
        pattern = "hrms_*.sqlite3" if sqlite_path() else "hrms_*.dump"
        path = _latest(root / "db", pattern) if args.file == "latest" else _existing(Path(args.file))
        restore_db(path, args.yes)
    else:
        path = _latest(root / "documents", "documents_*.zip") if args.file == "latest" else _existing(Path(args.file))
        restore_docs(path, args.yes)


if __name__ == "__main__":
    main()
