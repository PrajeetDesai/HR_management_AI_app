"""
Re-encrypt every encrypted column with the newest key in FIELD_ENCRYPTION_KEYS.

1. Generate a new key and put it FIRST:  FIELD_ENCRYPTION_KEYS=<new>,<old>
2. Restart the API (reads still work with either key).
3. Run:  python -m scripts.rotate_encryption_key
4. Once it finishes, the old key can be removed from the list.

Take a backup before running.
"""
from __future__ import annotations

from sqlalchemy import column, select, table, update
from sqlalchemy.orm import Session

from app.core.encryption import Encrypted, rotate_token
from app.db.base import Base
from app.db.session import SessionLocal
import app.models  # noqa: F401


def encrypted_columns() -> dict[str, list[str]]:
    """Every encrypted column of every table: {table: [columns]}."""
    found = {t.name: [c.name for c in t.columns if isinstance(c.type, Encrypted)] for t in Base.metadata.sorted_tables}
    return {name: cols for name, cols in found.items() if cols}


def rotate(db: Session) -> int:
    """Re-encrypt all rows with the newest key (caller commits). Table and column names come from the models, never from users."""
    total = 0
    for name, cols in encrypted_columns().items():
        # Lightweight tables: the raw values, without the column types that would decrypt them.
        raw = table(name, column("id"), *(column(c) for c in cols))
        for row in db.execute(select(raw.c.id, *(raw.c[c] for c in cols))).all():
            updates = {c: rotate_token(v) for c, v in zip(cols, row[1:]) if v}
            if updates:
                db.execute(update(raw).where(raw.c.id == row[0]).values(updates))
                total += 1
    return total


def main() -> None:
    with SessionLocal() as db:
        total = rotate(db)
        db.commit()
    print(f"Re-encrypted {total} rows.")


if __name__ == "__main__":
    main()
