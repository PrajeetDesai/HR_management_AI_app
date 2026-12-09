"""security and performance

Encrypts every remaining pay amount and statutory number, removes values that should never have been
in the audit log, makes anonymous reports anonymous in the audit log too, and adds indexes.

Columns are added, filled, dropped and renamed in place (no table copies), so it stays quick on a large
database and works the same on SQLite (3.35+) and PostgreSQL.

Revision ID: a1c5e8d94b27
Revises: fbee5b5056aa
Create Date: 2026-12-03 09:00:00.000000+00:00
"""
import hashlib
import hmac
import json
from collections.abc import Callable, Iterable, Iterator
from typing import Any, Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a1c5e8d94b27'
down_revision: Union[str, Sequence[str], None] = 'fbee5b5056aa'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BATCH = 1000
MASK = "***"

# table -> {column: type used by the older version}
ENCRYPT: dict[str, dict[str, str]] = {
    "pay_profiles": {"uan": "VARCHAR(12)", "esic_number": "VARCHAR(17)"},
    "er_increments": {"current_ctc": "BIGINT", "proposed_ctc": "BIGINT"},
    "rec_offers": {"annual_ctc": "BIGINT", "body": "TEXT"},
    "rec_candidates": {"expected_salary": "BIGINT", "current_salary": "BIGINT"},
}
# table -> {column: (type used by the older version, value for a row that has none)}
PACK: dict[str, dict[str, tuple[str, str]]] = {
    "pay_payslips": {"earnings": ("JSON", "{}"), "deductions": ("JSON", "{}"), "employer": ("JSON", "{}"),
                     "statutory": ("JSON", "{}"), "gross": ("FLOAT", "0"), "net_pay": ("FLOAT", "0")},
    "ex_settlements": {"earnings": ("JSON", "[]"), "deductions": ("JSON", "[]"), "manual": ("JSON", "[]"),
                       "calculation": ("JSON", "{}"), "total_earnings": ("FLOAT", "0"),
                       "total_deductions": ("FLOAT", "0"), "net": ("FLOAT", "0")},
}
# What the audit log must only ever show as "***".
AUDIT_SECRET: dict[str, set[str]] = {
    **{table: set(columns) for table, columns in ENCRYPT.items()},
    **{table: set(columns) for table, columns in PACK.items()},
    "approval_requests": {"payload"},
    "er_grievances": {"reporter_key"},
    "er_survey_responses": {"respondent_key"},
    "employees": {"aadhaar_number", "bank_account_number", "bank_ifsc", "pan_number", "salary_structure"},
    "onb_joiners": {"aadhaar_number", "annual_ctc", "pan_number"},
    "onb_documents": {"extracted_text"},
    "users": {"hashed_password"},
    "ex_cases": {"reason"},
    "ex_interviews": {"comments", "improve", "liked", "primary_reason", "ratings", "reasons", "would_recommend",
                      "would_rejoin"},
}
INDEXES: list[tuple[str, str, list[str]]] = [
    ("ix_pay_payslips_run_updated", "pay_payslips", ["run_id", "updated_at"]),
    ("ix_employees_name", "employees", ["first_name", "last_name", "id"]),
]


# ---- helpers -----------------------------------------------------------------------------
def _rows(table: str, columns: Iterable[str]) -> Iterator[Sequence[Any]]:
    """Every row of a table in id order, a batch at a time."""
    bind, last = op.get_bind(), 0
    sql = sa.text(f"SELECT id, {', '.join(columns)} FROM {table} WHERE id > :last ORDER BY id LIMIT {BATCH}")
    while rows := bind.execute(sql, {"last": last}).all():
        yield rows
        last = rows[-1][0]


def _fill(table: str, column: str, values: list[dict[str, Any]]) -> None:
    if values:
        op.get_bind().execute(sa.text(f"UPDATE {table} SET {column} = :v WHERE id = :id"), values)


def _drop(table: str, column: str) -> None:
    op.execute(sa.text(f"ALTER TABLE {table} DROP COLUMN {column}"))


def _replace(table: str, column: str, new_type: str, convert: Callable[[Any], Any]) -> None:
    """Give a column a new type by converting every value (empty values stay empty)."""
    temporary = f"{column}_new"
    op.execute(sa.text(f"ALTER TABLE {table} ADD COLUMN {temporary} {new_type}"))
    for rows in _rows(table, [column]):
        _fill(table, temporary, [{"id": r[0], "v": convert(r[1])} for r in rows if r[1] is not None])
    _drop(table, column)
    op.execute(sa.text(f"ALTER TABLE {table} RENAME COLUMN {temporary} TO {column}"))


def _loads(value: Any) -> Any:
    """JSON columns come back as text on SQLite and as values on PostgreSQL."""
    return json.loads(value) if isinstance(value, (str, bytes)) else value


def _dumps(value: Any) -> str:
    return json.dumps(value, default=str, sort_keys=True)


# ---- the audit log -----------------------------------------------------------------------
def _scrub_audit() -> None:
    bind = op.get_bind()
    update = sa.text("UPDATE audit_logs SET old_values = :o, new_values = :n WHERE id = :id").bindparams(
        sa.bindparam("o", type_=sa.JSON(none_as_null=True)), sa.bindparam("n", type_=sa.JSON(none_as_null=True)))
    for table, secret in AUDIT_SECRET.items():
        last = 0
        select = sa.text(f"SELECT id, old_values, new_values FROM audit_logs WHERE entity_type = :t AND id > :last "
                         f"ORDER BY id LIMIT {BATCH}")
        while rows := bind.execute(select, {"t": table, "last": last}).all():
            last, changes = rows[-1][0], []
            for id_, old, new in rows:
                before, after = _loads(old), _loads(new)
                cleaned = [_clean(v, secret) for v in (before, after)]
                if cleaned != [before, after]:
                    changes.append({"id": id_, "o": cleaned[0], "n": cleaned[1]})
            if changes:
                bind.execute(update, changes)


def _clean(values: Any, secret: set[str]) -> Any:
    if not isinstance(values, dict):
        return values
    return {k: MASK if k in secret and v is not None and not str(v).startswith(MASK) else v for k, v in values.items()}


def _anonymise_audit() -> None:
    """Anonymous grievances and survey answers: the audit log must not say who sent them."""
    from app.core.config import settings

    def key(user_id: int) -> str:
        return hmac.new(settings.jwt_secret_key.encode(), f"grievance::{user_id}".encode(), hashlib.sha256).hexdigest()

    bind = op.get_bind()
    reporters = {k: u for u in bind.execute(sa.text("SELECT id FROM users")).scalars() for k in [key(u)]}
    cases = {id_: reporters.get(k) for id_, k in bind.execute(
        sa.text("SELECT id, reporter_key FROM er_grievances WHERE anonymous = :yes")
        .bindparams(sa.bindparam("yes", True, type_=sa.Boolean())))}
    notes = {id_: case for id_, case, author in bind.execute(
        sa.text("SELECT id, grievance_id, author_id FROM er_grievance_notes"))
        if case in cases and author is not None and author == cases[case]}
    answers = set(bind.execute(sa.text("SELECT id FROM er_survey_responses WHERE employee_id IS NULL")).scalars())
    if notes:
        bind.execute(sa.text("UPDATE er_grievance_notes SET author_id = NULL WHERE id = :id"),
                     [{"id": n} for n in notes])
    found: list[dict[str, Any]] = []
    requests: set[str] = set()
    for id_, table, entity, action, user_id, request_id in bind.execute(sa.text(
            "SELECT id, entity_type, entity_id, action, user_id, request_id FROM audit_logs WHERE entity_type IN "
            "('er_grievances', 'er_grievance_notes', 'er_survey_responses') AND user_id IS NOT NULL")).all():
        number = int(entity) if entity and entity.isdigit() else 0
        mine = (table == "er_grievances" and number in cases and (action == "create" or user_id == cases[number])
                or table == "er_grievance_notes" and number in notes
                or table == "er_survey_responses" and number in answers)
        if mine:
            found.append({"id": id_})
            if request_id:
                requests.add(request_id)
    clear = "SET user_id = NULL, user_email = NULL, ip_address = NULL, request_id = NULL"
    if found:
        bind.execute(sa.text(f"UPDATE audit_logs {clear} WHERE id = :id"), found)
    if requests:  # anything else written by the same request would still give the person away
        bind.execute(sa.text(f"UPDATE audit_logs {clear} WHERE request_id = :r"), [{"r": r} for r in requests])


# ---- permissions -------------------------------------------------------------------------
MANAGER = [("attendance_payroll", "create"), ("documents", "create"), ("privacy", "view"), ("privacy", "create")]


def _manager_self_service() -> None:
    """Managers are employees too: own leave and claims, own documents, own consent and data requests."""
    bind = op.get_bind()
    have = {tuple(r) for r in bind.execute(sa.text("SELECT module, action FROM role_permissions WHERE role = 'manager'"))}
    rows = [{"m": m, "a": a} for m, a in MANAGER if have and (m, a) not in have]
    if rows:
        bind.execute(sa.text("INSERT INTO role_permissions (role, module, action) VALUES ('manager', :m, :a)"), rows)


# ---- migration ---------------------------------------------------------------------------
def upgrade() -> None:
    from app.core.encryption import encrypt_str

    for table, columns in ENCRYPT.items():
        for column in columns:
            # The column types store nothing at all for an empty text.
            _replace(table, column, "TEXT", lambda v: encrypt_str(str(v)) if str(v) else None)

    _replace("approval_requests", "payload", "TEXT",
             lambda v: None if _loads(v) is None else encrypt_str(_dumps(_loads(v))))

    for table, parts in PACK.items():
        op.add_column(table, sa.Column("amounts", sa.Text(), nullable=True))
        for rows in _rows(table, parts):
            values = []
            for row in rows:
                amounts = {}
                for (name, (kind, empty)), value in zip(parts.items(), row[1:]):
                    amounts[name] = _loads(empty if value is None else value) if kind == "JSON" else float(value or 0)
                values.append({"id": row[0], "v": encrypt_str(_dumps(amounts))})
            _fill(table, "amounts", values)
        for name in parts:
            _drop(table, name)

    for name, table, columns in INDEXES:
        op.create_index(name, table, columns)

    _scrub_audit()
    _anonymise_audit()
    _manager_self_service()
    op.execute(sa.text("UPDATE notifications SET link = '/privacy' WHERE link = '/settings/privacy'"))
    op.execute(sa.text("UPDATE ex_events SET text = 'With a recovery' WHERE title LIKE '%clearance done' AND text LIKE 'Recovery %'"))  # managers see the timeline


def downgrade() -> None:
    """Puts the amounts back as they were. What was removed from the audit log stays removed; permissions stay as they are."""
    from app.core.encryption import decrypt_str

    for name, table, _ in reversed(INDEXES):
        op.drop_index(name, table_name=table)

    for table, parts in PACK.items():
        for name, (kind, empty) in parts.items():
            op.execute(sa.text(f"ALTER TABLE {table} ADD COLUMN {name} {kind} DEFAULT '{empty}' NOT NULL"))
        columns = list(parts)
        update = sa.text(f"UPDATE {table} SET {', '.join(f'{c} = :{c}' for c in columns)} WHERE id = :id").bindparams(
            *(sa.bindparam(c, type_=sa.JSON()) for c in columns if parts[c][0] == "JSON"))
        for rows in _rows(table, ["amounts"]):
            values = []
            for id_, amounts in rows:
                data = json.loads(decrypt_str(amounts)) if amounts else {}
                values.append({"id": id_, **{c: data.get(c, json.loads(parts[c][1])) for c in columns}})
            op.get_bind().execute(update, values)
        _drop(table, "amounts")

    # JSON text: PostgreSQL needs it sent as JSON, SQLite stores the same text.
    op.execute(sa.text("ALTER TABLE approval_requests ADD COLUMN payload_new JSON"))
    update = sa.text("UPDATE approval_requests SET payload_new = :v WHERE id = :id").bindparams(
        sa.bindparam("v", type_=sa.JSON(none_as_null=True)))
    for rows in _rows("approval_requests", ["payload"]):
        values = [{"id": r[0], "v": json.loads(decrypt_str(r[1]))} for r in rows if r[1] is not None]
        if values:
            op.get_bind().execute(update, values)
    _drop("approval_requests", "payload")
    op.execute(sa.text("ALTER TABLE approval_requests RENAME COLUMN payload_new TO payload"))

    for table, columns in ENCRYPT.items():
        for column, old_type in columns.items():
            number = old_type == "BIGINT"
            _replace(table, column, old_type, lambda v, number=number: int(decrypt_str(v)) if number else decrypt_str(v))
