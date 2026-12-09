"""DB-backed permission checks with a small in-process cache."""
from __future__ import annotations

import threading
import time

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.permissions import Action, Module, Role, default_permission_rows
from app.models.misc import AppSetting
from app.models.user import RolePermission

SEEDED_KEY = "seeded_permissions"  # defaults already given once, so a permission an Admin removes stays removed

_CACHE_TTL_SECONDS = 60
_cache: dict[str, set[tuple[str, str]]] = {}
_cache_loaded_at = 0.0
_lock = threading.Lock()


def invalidate_cache() -> None:
    global _cache_loaded_at
    with _lock:
        _cache.clear()
        _cache_loaded_at = 0.0


def _load(db: Session) -> dict[str, set[tuple[str, str]]]:
    global _cache_loaded_at
    with _lock:
        if _cache and time.monotonic() - _cache_loaded_at < _CACHE_TTL_SECONDS:
            return _cache
        fresh: dict[str, set[tuple[str, str]]] = {}
        for rp in db.scalars(select(RolePermission)):
            fresh.setdefault(rp.role, set()).add((rp.module, rp.action))
        _cache.clear()
        _cache.update(fresh)
        _cache_loaded_at = time.monotonic()
        return _cache


def has_permission(db: Session, role: str, module: Module | str, action: Action | str) -> bool:
    if role == Role.ADMIN:  # Admin can never be locked out by a matrix edit.
        return True
    return (str(module), str(action)) in _load(db).get(role, set())


def permissions_for_role(db: Session, role: str) -> dict[str, list[str]]:
    """{module: [actions]} - sent to the frontend to show/hide UI."""
    if role == Role.ADMIN:
        return {m.value: sorted(a.value for a in Action) for m in Module}
    out: dict[str, list[str]] = {}
    for module, action in sorted(_load(db).get(role, set())):
        out.setdefault(module, []).append(action)
    return out


def seed_default_permissions(db: Session, *, reset: bool = False) -> int:
    """Insert default grants that were never given before. With reset=True, replaces all existing grants.

    Runs at every start, so it must not bring back a default that an Admin has removed."""
    if reset:
        db.execute(delete(RolePermission))
    existing = {(r.role, r.module, r.action) for r in db.scalars(select(RolePermission))}
    record = db.get(AppSetting, SEEDED_KEY)
    defaults = default_permission_rows()
    if reset or not existing:
        given: set[tuple[str, ...]] = set()
    elif record is None:  # a database from before this list was kept: its defaults were already given
        given = set(defaults)
    else:
        given = {tuple(r) for r in record.value.get("rows", [])}
    added = 0
    for row in defaults:
        if row not in existing and row not in given:
            db.add(RolePermission(role=row[0], module=row[1], action=row[2]))
            added += 1
    rows = sorted(given | set(defaults))
    if record is None:
        db.add(AppSetting(key=SEEDED_KEY, value={"rows": [list(r) for r in rows]}))
    elif rows != sorted(tuple(r) for r in record.value.get("rows", [])):
        record.value = {"rows": [list(r) for r in rows]}
    db.flush()
    invalidate_cache()
    return added


def replace_role_permissions(db: Session, role: str, grants: dict[str, list[str]]) -> None:
    """Overwrite all grants for one role (Admin cannot be edited)."""
    if role == Role.ADMIN:
        raise ValueError("Admin permissions are fixed")
    valid_modules, valid_actions = {m.value for m in Module}, {a.value for a in Action}
    db.execute(delete(RolePermission).where(RolePermission.role == role))
    for module, actions in grants.items():
        if module not in valid_modules:
            raise ValueError(f"Unknown module: {module}")
        for action in set(actions):
            if action not in valid_actions:
                raise ValueError(f"Unknown action: {action}")
            db.add(RolePermission(role=role, module=module, action=action))
    db.flush()
    invalidate_cache()
