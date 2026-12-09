"""Backup and restore, end to end, with the real commands on a copy of the sample database and its files."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import struct
import subprocess
import sys
import zipfile
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.core.config import settings
from scripts import restore

BACKEND = Path(__file__).resolve().parents[1]


def _latest_revision() -> str:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    return ScriptDirectory.from_config(Config(str(BACKEND / "alembic.ini"))).get_current_head()


@pytest.fixture
def site(sample, _sample_copy, tmp_path):
    """A separate installation: its own database file (as Alembic leaves it), documents folder and backup folder."""
    db_file, uploads, backups = tmp_path / "hrms.db", tmp_path / "documents", tmp_path / "backups"
    with closing(sqlite3.connect(db_file)) as copy:
        _sample_copy[0].backup(copy)
        copy.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
        copy.execute("INSERT INTO alembic_version VALUES (?)", (_latest_revision(),))
        copy.commit()
    shutil.copytree(settings.upload_dir, uploads)
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{db_file.as_posix()}", "UPLOAD_DIR": str(uploads), "BACKUP_DIR": str(backups),
           "PYTHONIOENCODING": "utf-8"}

    def run(*args, ok=True):
        done = subprocess.run([sys.executable, *args], cwd=BACKEND, env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        assert (done.returncode == 0) is ok, done.stdout + done.stderr
        return done.stdout + done.stderr

    run.db, run.uploads, run.backups = db_file, uploads, backups
    return run


def dump(db_file: Path) -> list[str]:
    with closing(sqlite3.connect(db_file)) as db:
        return list(db.iterdump())


def files(folder: Path) -> dict[str, str]:
    return {f.relative_to(folder).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest() for f in folder.rglob("*") if f.is_file()}


def stored(db_file: Path) -> set[str]:
    """Every file name the database refers to: uploads and generated PDFs, in all tables."""
    found = set()
    with closing(sqlite3.connect(db_file)) as db:
        for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
            for column in [r[1] for r in db.execute(f"PRAGMA table_info({table})") if r[1] == "stored_filename" or r[1].endswith("_stored")]:
                found |= {(table, v) for (v,) in db.execute(f"SELECT {column} FROM {table} WHERE {column} IS NOT NULL")}
    return found


READ_BACK = """
import json
from sqlalchemy import select
from app.db.session import SessionLocal
from app.models import Employee
from app.models.payroll import Payslip
from app.core.config import settings
with SessionLocal() as db:
    e = db.scalar(select(Employee).where(Employee.aadhaar_number.is_not(None)).order_by(Employee.id))
    p = db.scalar(select(Payslip).where(Payslip.stored_filename.is_not(None)).order_by(Payslip.id))
    hits = list(settings.upload_dir.rglob(p.stored_filename))
    print(json.dumps({"aadhaar": len(e.aadhaar_number), "net": p.net_pay, "pdf": hits[0].read_bytes()[:5].decode() if hits else None}))
"""


def test_everything_comes_back(site):
    before, before_files, names = dump(site.db), files(site.uploads), stored(site.db)
    assert len(before_files) > 50 and len({t for t, _ in names}) >= 5
    on_disk = {Path(f).name for f in before_files}
    assert not {n for _, n in names if n not in on_disk}  # documents and generated PDFs are all there to begin with
    assert any(t == "pay_payslips" for t, _ in names) and any(t == "employee_documents" for t, _ in names)

    out = site("-m", "scripts.backup")
    assert "Database backup OK" in out and f"Documents backup OK: {len(before_files)} files" in out
    (db_copy,), (_,) = (site.backups / "db").iterdir(), (site.backups / "documents").iterdir()
    assert dump(db_copy) == before

    # Disaster: people deleted, files gone, one changed, a stray one added
    with closing(sqlite3.connect(site.db)) as db:
        db.execute("DELETE FROM employees WHERE id > 5")
        db.execute("DROP TABLE pay_payslips")
        db.commit()
    for i, f in enumerate(sorted(before_files)):
        if i % 2:
            (site.uploads / f).unlink()
        elif i == 0:
            (site.uploads / f).write_bytes(b"overwritten")
    (site.uploads / "stray.txt").write_text("x")

    site("-m", "scripts.restore", "db", "latest", "--yes")
    site("-m", "scripts.restore", "docs", "latest", "--yes")
    assert dump(site.db) == before and files(site.uploads) == before_files
    found = json.loads(site("-c", READ_BACK).strip().splitlines()[-1])
    assert found["aadhaar"] == 12 and found["net"] > 0 and found["pdf"] == "%PDF-"  # encrypted values and PDFs are readable
    # The state before the restore was kept, so a restore can be undone
    assert len(list(site.db.parent.glob("hrms.before-restore-*.db"))) == 1
    assert len(list(site.uploads.parent.glob("documents.before-restore-*"))) == 1
    assert not list(site.uploads.parent.glob("*.restoring"))


def test_backup_while_running_includes_the_latest_changes(site):
    with closing(sqlite3.connect(site.db)) as live:  # the app: WAL mode, nothing written back to the main file yet
        live.execute("PRAGMA journal_mode=WAL")
        live.execute("PRAGMA wal_autocheckpoint=0")
        live.execute("UPDATE employees SET first_name = 'Latest' WHERE id = 1")
        live.commit()
        site("-m", "scripts.backup", "--db-only")
        (copy,) = (site.backups / "db").iterdir()
        assert "Latest" in "\n".join(dump(copy))
        assert not (site.backups / "documents").exists()
        # Restoring while the app holds a write lock changes nothing and says what to do
        live.execute("UPDATE employees SET first_name = 'Newer' WHERE id = 1")
        out = site("-m", "scripts.restore", "db", str(copy), "--yes", ok=False)
        assert "Stop HRMS" in out
        live.rollback()


def test_unusable_backups_are_refused_and_nothing_changes(site, tmp_path):
    site("-m", "scripts.backup")
    (db_copy,), (zip_copy,) = (site.backups / "db").iterdir(), (site.backups / "documents").iterdir()
    before, before_files = dump(site.db), files(site.uploads)
    cut = tmp_path / "cut.sqlite3"
    cut.write_bytes(db_copy.read_bytes()[:200_000])
    other = tmp_path / "other.sqlite3"
    with closing(sqlite3.connect(other)) as db:
        db.execute("CREATE TABLE notes (x)")
        db.commit()
    text = tmp_path / "text.sqlite3"
    text.write_text("not a database")
    for bad in (cut, other, text, tmp_path / "missing.sqlite3"):
        site("-m", "scripts.restore", "db", str(bad), "--yes", ok=False)
    cut_zip = tmp_path / "cut.zip"
    cut_zip.write_bytes(zip_copy.read_bytes()[:5000])
    damaged = bytearray(zip_copy.read_bytes())
    with zipfile.ZipFile(zip_copy) as zf:  # change a byte of a file's packed data (not a header field nothing checks)
        member = max(zf.infolist(), key=lambda i: i.compress_size)
    name_len, extra_len = struct.unpack("<HH", damaged[member.header_offset + 26:member.header_offset + 30])
    damaged[member.header_offset + 30 + name_len + extra_len + member.compress_size // 2] ^= 0xFF
    (tmp_path / "damaged.zip").write_bytes(damaged)
    slip = tmp_path / "slip.zip"
    with zipfile.ZipFile(slip, "w") as zf:
        zf.writestr("../outside.txt", "x")
    for bad in (cut_zip, tmp_path / "damaged.zip", slip):
        site("-m", "scripts.restore", "docs", str(bad), "--yes", ok=False)
    site("-m", "scripts.restore", "db", "latest", ok=False)  # no answer to "are you sure?"
    assert dump(site.db) == before and files(site.uploads) == before_files
    assert not (tmp_path / "outside.txt").exists()


@pytest.mark.parametrize("name", ["../x", "a/../../x", "/etc/passwd", "C:/x", "C:x", "\\\\server\\share\\x", "..\\x"])
def test_archive_names_that_escape_the_folder(name):
    assert restore.unsafe_name(name)
    assert not restore.unsafe_name("payslips/2026/ab12.pdf")


def test_old_backups_are_removed_only_after_a_good_one(site):
    folder = site.backups / "db"
    folder.mkdir(parents=True)
    old, recent = folder / "hrms_20200101_000000.sqlite3", folder / "hrms_20990101_000000.sqlite3"
    for f, days in ((old, 40), (recent, 2)):
        f.write_bytes(b"x")
        when = (datetime.now() - timedelta(days=days)).timestamp()
        os.utime(f, (when, when))
    moved = site.db.rename(site.db.with_suffix(".gone"))
    site("-m", "scripts.backup", "--db-only", "--retention-days", "14", ok=False)  # nothing to back up
    assert old.exists()
    moved.rename(site.db)
    site("-m", "scripts.backup", "--db-only", "--retention-days", "14")
    assert not old.exists() and recent.exists() and len(list(folder.glob("hrms_*.sqlite3"))) == 2


def test_a_copy_is_kept_before_an_upgrade(site):
    code = "from scripts.backup import backup_before_upgrade as b; print('KEPT', b())"
    assert "KEPT None" in site("-c", code)  # already on the latest version
    with closing(sqlite3.connect(site.db)) as db:
        db.execute("UPDATE alembic_version SET version_num = 'fbee5b5056aa'")
        db.commit()
    assert "before-upgrade_fbee5b5056aa_" in site("-c", code)
    (copy,) = (site.backups / "db").iterdir()
    assert dump(copy) == dump(site.db)
    site.db.unlink()
    assert "KEPT None" in site("-c", code)  # first run: no database yet
