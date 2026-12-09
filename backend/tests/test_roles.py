"""Role-based access: module/action permissions, row-level scope and masking."""
from __future__ import annotations

import pytest

from app.core.permissions import Role
from tests.conftest import make_employee

EMP = "/api/v1/employees"


def _new_employee_payload(code="NEW001", email="new@example.com"):
    return {"employee_code": code, "first_name": "New", "last_name": "Hire", "email": email,
            "joining_date": "2024-04-01", "aadhaar_number": "234567890123", "pan_number": "ABCDE1234F",
            "salary_structure": {"ctc_annual": 900000, "basic": 30000}}


@pytest.mark.parametrize("role,expected", [
    (Role.ADMIN, 201), (Role.HR, 201), (Role.MANAGER, 403), (Role.EMPLOYEE, 403),
])
def test_create_employee_permission_by_role(client, auth_as, role, expected):
    _, headers = auth_as(role)
    res = client.post(EMP, json=_new_employee_payload(), headers=headers)
    assert res.status_code == expected, res.text


def test_employee_sees_only_self(client, db, auth_as):
    me = make_employee(db)
    make_employee(db)
    _, headers = auth_as(Role.EMPLOYEE, employee=me)
    res = client.get(EMP, headers=headers).json()
    assert res["total"] == 1 and res["items"][0]["id"] == me.id


def test_manager_sees_reporting_line_recursively(client, db, auth_as):
    boss = make_employee(db)
    lead = make_employee(db, manager=boss)
    ic = make_employee(db, manager=lead)
    outsider = make_employee(db)
    _, headers = auth_as(Role.MANAGER, employee=boss)
    ids = {e["id"] for e in client.get(EMP, headers=headers).json()["items"]}
    assert ids == {boss.id, lead.id, ic.id}
    # Out-of-scope record looks like it doesn't exist
    assert client.get(f"{EMP}/{outsider.id}", headers=headers).status_code == 404


def test_sensitive_fields_encrypted_and_masked(client, db, auth_as):
    _, hr_headers = auth_as(Role.HR)
    created = client.post(EMP, json=_new_employee_payload(), headers=hr_headers).json()
    emp_id = created["id"]

    # Stored encrypted at rest
    from sqlalchemy import text
    raw = db.execute(text("SELECT aadhaar_number, salary_structure FROM employees WHERE id = :i"), {"i": emp_id}).one()
    assert "234567890123" not in raw[0] and "900000" not in raw[1]

    # Masked by default, even for HR
    masked = client.get(f"{EMP}/{emp_id}", headers=hr_headers).json()
    assert masked["aadhaar_number"] == "XXXX XXXX 0123"
    assert masked["pan_number"].startswith("AB") and "1234" not in masked["pan_number"]
    assert masked["salary_structure"] == {"masked": True}

    # HR can reveal (and the reveal is audited)
    revealed = client.get(f"{EMP}/{emp_id}?reveal=true", headers=hr_headers).json()
    assert revealed["aadhaar_number"] == "234567890123"
    assert revealed["salary_structure"]["ctc_annual"] == 900000

    # A manager with the employee in scope still cannot reveal
    mgr_emp = make_employee(db)
    from app.models import Employee
    target = db.get(Employee, emp_id)
    target.manager_id = mgr_emp.id
    db.commit()
    _, mgr_headers = auth_as(Role.MANAGER, employee=mgr_emp)
    assert client.get(f"{EMP}/{emp_id}?reveal=true", headers=mgr_headers).status_code == 403


def test_invalid_input_rejected(client, auth_as):
    _, headers = auth_as(Role.HR)
    bad = _new_employee_payload() | {"pan_number": "123", "first_name": "<script>alert(1)</script>"}
    res = client.post(EMP, json=bad, headers=headers)
    assert res.status_code == 422
    fields = {e["field"] for e in res.json()["errors"]}
    assert {"pan_number", "first_name"} <= fields


def test_permission_matrix_is_editable_by_admin_only(client, auth_as):
    _, hr_headers = auth_as(Role.HR)
    _, admin_headers = auth_as(Role.ADMIN)
    # HR cannot edit the matrix
    assert client.put("/api/v1/roles/manager/permissions", json={"permissions": {}}, headers=hr_headers).status_code == 403
    # Admin grants managers employee creation
    res = client.put("/api/v1/roles/manager/permissions",
                     json={"permissions": {"employees": ["view", "create"]}}, headers=admin_headers)
    assert res.status_code == 200
    _, mgr_headers = auth_as(Role.MANAGER)
    assert client.post(EMP, json=_new_employee_payload("M1", "m1@example.com"), headers=mgr_headers).status_code == 201
    # Unknown modules are rejected
    bad = client.put("/api/v1/roles/manager/permissions", json={"permissions": {"nope": ["view"]}}, headers=admin_headers)
    assert bad.status_code == 400


def test_hr_cannot_create_admin(client, auth_as):
    _, hr_headers = auth_as(Role.HR)
    res = client.post("/api/v1/users", headers=hr_headers, json={
        "email": "evil@example.com", "full_name": "Evil", "role": "admin", "password": "Str0ng!Passw0rd"})
    assert res.status_code == 403


def test_audit_log_records_old_and_new_values(client, db, auth_as):
    hr_user, headers = auth_as(Role.HR)
    emp_id = client.post(EMP, json=_new_employee_payload(), headers=headers).json()["id"]
    client.patch(f"{EMP}/{emp_id}", json={"first_name": "Renamed", "pan_number": "ZZZZZ9999Z"}, headers=headers)
    logs = client.get(f"/api/v1/audit?entity_type=employees&entity_id={emp_id}", headers=headers).json()["items"]
    update = next(entry for entry in logs if entry["action"] == "update")
    assert update["user_id"] == hr_user.id
    assert update["old_values"]["first_name"] == "New" and update["new_values"]["first_name"] == "Renamed"
    # Sensitive values never appear in the audit trail
    assert "ZZZZZ9999Z" not in str(update) and "ABCDE1234F" not in str(logs)
    assert any(entry["action"] == "create" for entry in logs)
