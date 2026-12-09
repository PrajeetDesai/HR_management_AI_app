"""
Field-level encryption at rest for sensitive personal data.

`EncryptedString`, `EncryptedInt` and `EncryptedJSON` are SQLAlchemy column
types that transparently encrypt on write and decrypt on read using Fernet
(AES-128-CBC + HMAC-SHA256). `MultiFernet` lets you rotate keys: put the new
key first in FIELD_ENCRYPTION_KEYS, keep old keys after it, and run
`scripts/rotate_encryption_key.py` to re-encrypt existing rows.

Also contains masking helpers so the API never returns full values to users
who don't have the `view_sensitive` permission.
"""
from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from sqlalchemy import Text
from sqlalchemy.types import TypeDecorator

from app.core.config import settings


@lru_cache
def _fernet() -> MultiFernet:
    keys = [k.strip() for k in settings.field_encryption_keys.split(",") if k.strip()]
    if not keys:
        raise RuntimeError("FIELD_ENCRYPTION_KEYS is empty")
    return MultiFernet([Fernet(k.encode()) for k in keys])


def encrypt_str(value: str) -> str:
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_str(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:  # wrong key or tampered ciphertext
        raise ValueError("Unable to decrypt field - check FIELD_ENCRYPTION_KEYS") from exc


def rotate_token(token: str) -> str:
    """Re-encrypt a ciphertext with the newest key."""
    return _fernet().rotate(token.encode("ascii")).decode("ascii")


class Encrypted(TypeDecorator):
    """Base of the encrypted column types: plain TEXT in the database."""

    impl = Text
    cache_ok = True


class EncryptedString(Encrypted):
    """A string column stored encrypted. Not searchable or sortable in SQL."""

    cache_ok = True

    def process_bind_param(self, value: Any, dialect) -> str | None:
        if value is None or value == "":
            return None
        return encrypt_str(str(value))

    def process_result_value(self, value: Any, dialect) -> str | None:
        if value is None:
            return None
        return decrypt_str(value)


class EncryptedInt(Encrypted):
    """A whole number (e.g. annual CTC) stored encrypted."""

    cache_ok = True

    def process_bind_param(self, value: Any, dialect) -> str | None:
        return None if value is None else encrypt_str(str(int(value)))

    def process_result_value(self, value: Any, dialect) -> int | None:
        return None if value is None else int(decrypt_str(value))


class EncryptedJSON(Encrypted):
    """A JSON-serialisable value (e.g. salary structure) stored encrypted."""

    cache_ok = True

    def process_bind_param(self, value: Any, dialect) -> str | None:
        if value is None:
            return None
        return encrypt_str(json.dumps(value, default=str, sort_keys=True))

    def process_result_value(self, value: Any, dialect) -> Any:
        if value is None:
            return None
        return json.loads(decrypt_str(value))


def encrypted_part(column: str, key: str, default: Any = None) -> property:
    """One value inside an EncryptedJSON column, used like an ordinary attribute.
    Keeping a record's amounts in a single encrypted value means one decryption per row."""

    def read(self):
        value = (getattr(self, column) or {}).get(key)
        if value is None:
            return default() if callable(default) else default
        return value

    def write(self, value):
        setattr(self, column, {**(getattr(self, column) or {}), key: value})

    return property(read, write)


# ---------------------------------------------------------------------------
# Masking helpers (used by API serialisers)
# ---------------------------------------------------------------------------
def mask_tail(value: str | None, visible: int = 4, char: str = "X") -> str | None:
    """'123456789012' -> 'XXXXXXXX9012'."""
    if not value:
        return value
    v = str(value)
    if len(v) <= visible:
        return char * len(v)
    return char * (len(v) - visible) + v[-visible:]


def mask_aadhaar(value: str | None) -> str | None:
    if not value:
        return value
    digits = "".join(ch for ch in value if ch.isdigit())
    return f"XXXX XXXX {digits[-4:]}" if len(digits) >= 4 else "XXXX XXXX XXXX"


def mask_pan(value: str | None) -> str | None:
    # PAN format: AAAAA9999A -> show first 2 and last 1
    if not value or len(value) < 4:
        return value and "X" * len(value)
    return value[:2] + "X" * (len(value) - 3) + value[-1]
