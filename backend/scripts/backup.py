"""
Daily backup: database (SQLite copy or PostgreSQL dump) + uploaded documents archive, with retention.

    python -m scripts.backup              # database + documents
    python -m scripts.backup --db-only
    python -m scripts.backup --docs-only
    python -m scripts.backup --retention-days 30
    python -m scripts.backup --before-upgrade   # only a SQLite copy, and only if an update is about to change the tables

Output (BACKUP_DIR, default ./backups):
    backups/db/hrms_20261128_020000.sqlite3       (SQLite)  or  .dump  (pg_dump custom format, compressed)
    backups/documents/documents_20261128_020000.zip   uploaded files and generated PDFs (payslips, letters, offers)

Both are checked before they are kept. Trained analytics models are not included: they are rebuilt from the
restored data with Analytics -> Retrain.

Files older than BACKUP_RETENTION_DAYS are deleted after a *successful* backup.
The DB password is passed to pg_dump through the PGPASSWORD environment
variable, never on the command line (where other users could see it).

Schedule it daily:
    Linux cron:   0 2 * * *  cd /opt/hrms/backend && .venv/bin/python -m scripts.backup >> logs/backup.log 2>&1
    Windows:      see docs/admin-guide.md -> Backups (Task Scheduler)

NOTE: FIELD_ENCRYPTION_KEYS is not inside the dump. Store it separately and
safely - without it, encrypted fields in a restored database are unreadable.
"""
from __future__ import annotations

import argparse
import logging
import os
import shutil
import sqlite3
import subprocess
import sys
import zipfile
import zlib
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy.engine import make_url

from app.core.config import settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("alembic").setLevel(logging.WARNING)
log = logging.getLogger("backup")


def pg_tool(name: str) -> str:
    """Locate pg_dump / pg_restore (PG_BIN_DIR first, then PATH)."""
    if settings.pg_bin_dir:
        candidate = Path(settings.pg_bin_dir) / (name + (".exe" if os.name == "nt" else ""))
        if candidate.exists():
            return str(candidate)
    found = shutil.which(name)
    if not found:
        sys.exit(f"{name} not found. Install PostgreSQL client tools or set PG_BIN_DIR in .env.")
    return found


def pg_connection_args() -> tuple[list[str], dict[str, str]]:
    url = make_url(settings.database_url)
    if not url.drivername.startswith("postgresql"):
        sys.exit(f"Backups require PostgreSQL (DATABASE_URL uses {url.drivername}).")
    args = ["--host", url.host or "localhost", "--port", str(url.port or 5432),
            "--username", url.username or "postgres", "--dbname", url.database or ""]
    env = os.environ.copy()
    if url.password:
        env["PGPASSWORD"] = url.password
    return args, env


def prune(folder: Path, pattern: str, retention_days: int) -> None:
    cutoff = datetime.now() - timedelta(days=retention_days)
    for f in folder.glob(pattern):
        if datetime.fromtimestamp(f.stat().st_mtime) < cutoff:
            f.unlink()
            log.info("Deleted old backup %s", f.name)


def sqlite_path() -> Path | None:
    url = make_url(settings.database_url)
    return Path(url.database) if url.drivername.startswith("sqlite") and url.database else None


def private(path: Path) -> Path:
    """Backups hold personal data: readable by this account only (on Windows the folder's permissions apply)."""
    if os.name != "nt":
        path.chmod(0o600)
    return path


def copy_sqlite(source: Path, target: Path) -> None:
    """Consistent copy of a SQLite database, recent changes included (safe even while the app is running)."""
    is_new = not target.exists()
    with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(target, timeout=5)) as dst:
        if not is_new:  # the copy itself would wait for ever for a database that is in use
            dst.execute("BEGIN IMMEDIATE")
            dst.rollback()
        src.backup(dst)
        if is_new:
            dst.execute("PRAGMA journal_mode=DELETE")  # one complete file, no -wal next to it


def sqlite_problem(path: Path) -> str | None:
    """Why this file is not a usable HRMS database, or None."""
    try:
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                return "it is damaged"
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    except sqlite3.Error as exc:
        return f"it can't be read as a SQLite database ({exc})"
    return None if {"alembic_version", "employees", "users"} <= tables else "it is not an HRMS database"


def zip_problem(path: Path) -> str | None:
    try:
        with zipfile.ZipFile(path) as zf:
            bad = zf.testzip()
    except (zipfile.BadZipFile, OSError, EOFError, zlib.error) as exc:  # damaged packed data can raise any of these
        return f"it can't be read ({exc})"
    return f"{bad} is damaged" if bad else None


def backup_sqlite(db_file: Path, stamp: str, retention_days: int) -> Path:
    out_dir = Path(settings.backup_dir) / "db"
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"hrms_{stamp}.sqlite3"
    if not db_file.exists():
        sys.exit(f"There is no database at {db_file}")
    log.info("Backing up SQLite database to %s", target)
    partial = target.with_suffix(".partial")
    copy_sqlite(db_file, partial)
    if problem := sqlite_problem(partial):  # check before trusting it
        partial.unlink()
        sys.exit(f"Backup verification failed: {problem}")
    private(partial).rename(target)
    log.info("Database backup OK (%.1f MB)", target.stat().st_size / 1_048_576)
    prune(out_dir, "hrms_*.sqlite3", retention_days)
    return target


def backup_database(stamp: str, retention_days: int) -> Path:
    if (db_file := sqlite_path()) is not None:
        return backup_sqlite(db_file, stamp, retention_days)
    out_dir = Path(settings.backup_dir) / "db"
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"hrms_{stamp}.dump"
    partial = target.with_suffix(".dump.partial")
    conn_args, env = pg_connection_args()
    cmd = [pg_tool("pg_dump"), *conn_args, "--format=custom", "--compress=6", "--no-owner", "--file", str(partial)]
    log.info("Dumping database to %s", target)
    result = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if result.returncode != 0:
        partial.unlink(missing_ok=True)
        sys.exit(f"pg_dump failed: {result.stderr.strip()}")
    # Verify the archive is readable before trusting it.
    verify = subprocess.run([pg_tool("pg_restore"), "--list", str(partial)], capture_output=True, text=True)
    if verify.returncode != 0:
        partial.unlink(missing_ok=True)
        sys.exit(f"Backup verification failed: {verify.stderr.strip()}")
    private(partial).rename(target)
    log.info("Database backup OK (%.1f MB)", target.stat().st_size / 1_048_576)
    prune(out_dir, "hrms_*.dump", retention_days)
    return target


def backup_documents(stamp: str, retention_days: int) -> Path:
    src = Path(settings.upload_dir)
    out_dir = Path(settings.backup_dir) / "documents"
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"documents_{stamp}.zip"
    partial = target.with_suffix(".partial")
    count = 0
    with zipfile.ZipFile(partial, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(src.rglob("*")) if src.exists() else ():
            if f.is_file():
                try:
                    zf.write(f, f.relative_to(src))
                    count += 1
                except FileNotFoundError:  # deleted while the backup was running
                    log.warning("%s disappeared during the backup", f.name)
    if problem := zip_problem(partial):
        partial.unlink()
        sys.exit(f"Documents backup verification failed: {problem}")
    private(partial).rename(target)
    log.info("Documents backup OK: %d files -> %s", count, target.name)
    prune(out_dir, "documents_*.zip", retention_days)
    return target


def backup_before_upgrade() -> Path | None:
    """`python run.py` uses this: when an update is about to change the tables of a SQLite database that already holds
    data, keep a copy first. Returns it, or None when there is nothing to do."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    db_file = sqlite_path()
    if db_file is None or not db_file.exists():
        return None
    with closing(sqlite3.connect(db_file)) as db:
        try:
            current = db.execute("SELECT version_num FROM alembic_version").fetchone()
        except sqlite3.Error:  # empty or new
            return None
    script = ScriptDirectory.from_config(Config(str(Path(__file__).resolve().parents[1] / "alembic.ini")))
    if current is None or current[0] == script.get_current_head():
        return None
    out_dir = Path(settings.backup_dir) / "db"
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"before-upgrade_{current[0]}_{datetime.now():%Y%m%d_%H%M%S}.sqlite3"
    copy_sqlite(db_file, target)
    return private(target)


def main() -> None:
    parser = argparse.ArgumentParser(description="Back up the HRMS database and documents")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--db-only", action="store_true")
    group.add_argument("--docs-only", action="store_true")
    group.add_argument("--before-upgrade", action="store_true", help="SQLite: keep a copy if the tables are about to change")
    parser.add_argument("--retention-days", type=int, default=settings.backup_retention_days)
    args = parser.parse_args()
    if args.before_upgrade:
        if copy := backup_before_upgrade():
            log.info("Your data was copied before the update: %s", copy)
        return
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    if not args.docs_only:
        backup_database(stamp, args.retention_days)
    if not args.db_only:
        backup_documents(stamp, args.retention_days)
    log.info("Backup complete")


if __name__ == "__main__":
    main()
