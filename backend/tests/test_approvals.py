"""Approval workflow engine: chains, decisions, rules and notifications."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.core.errors import AppError, PermissionDeniedError
from app.core.permissions import Role
from app.models import ApprovalStatus, Notification, StepStatus
from app.services import approval_engine as engine
from tests.conftest import make_employee, make_user


@pytest.fixture
def org(db):
    """CEO -> manager -> employee, each with a login, plus an HR user."""
    ceo_emp = make_employee(db)
    mgr_emp = make_employee(db, manager=ceo_emp)
    staff_emp = make_employee(db, manager=mgr_emp)
    return {
        "ceo": make_user(db, Role.MANAGER, employee=ceo_emp),
        "manager": make_user(db, Role.MANAGER, employee=mgr_emp),
        "employee": make_user(db, Role.EMPLOYEE, employee=staff_emp),
        "hr": make_user(db, Role.HR),
    }


def _submit(db, org, code="general_request"):
    req = engine.submit(db, code, requester=org["employee"], entity_type="test", entity_id=1, title="Test request")
    db.commit()
    return req


def test_chain_resolves_manager_then_hr(db, org):
    req = _submit(db, org)
    assert [s.status for s in req.steps] == [StepStatus.PENDING, StepStatus.WAITING]
    assert req.steps[0].approver_user_id == org["manager"].id
    assert req.steps[1].approver_role == "hr"


def test_full_approval(db, org):
    req = _submit(db, org)
    engine.approve(db, req.id, org["manager"], "Looks fine")
    assert req.status == ApprovalStatus.PENDING and req.current_step == 2
    engine.approve(db, req.id, org["hr"])
    db.commit()
    assert req.status == ApprovalStatus.APPROVED and req.completed_at is not None
    assert [s.status for s in req.steps] == [StepStatus.APPROVED, StepStatus.APPROVED]


def test_rejection_requires_comment_and_stops_chain(db, org):
    req = _submit(db, org)
    with pytest.raises(AppError):
        engine.reject(db, req.id, org["manager"], "  ")
    engine.reject(db, req.id, org["manager"], "Not budgeted")
    db.commit()
    assert req.status == ApprovalStatus.REJECTED
    assert [s.status for s in req.steps] == [StepStatus.REJECTED, StepStatus.SKIPPED]


def test_wrong_approver_and_self_approval_blocked(db, org):
    req = _submit(db, org)
    with pytest.raises(PermissionDeniedError):
        engine.approve(db, req.id, org["hr"])  # HR is step 2, not current
    with pytest.raises(PermissionDeniedError):
        engine.approve(db, req.id, org["employee"])  # requester


def test_three_level_resignation_uses_skip_level(db, org):
    req = _submit(db, org, "resignation")
    assert [s.approver_user_id for s in req.steps[:2]] == [org["manager"].id, org["ceo"].id]
    engine.approve(db, req.id, org["manager"])
    engine.approve(db, req.id, org["ceo"])
    engine.approve(db, req.id, org["hr"])
    assert req.status == ApprovalStatus.APPROVED


def test_missing_manager_falls_back_to_hr(db):
    lonely = make_user(db, Role.EMPLOYEE, employee=make_employee(db))
    req = engine.submit(db, "leave_request", requester=lonely, entity_type="leave", entity_id=9, title="Leave")
    assert req.steps[0].approver_user_id is None and req.steps[0].approver_role == "hr"


def test_step_assigned_to_requester_is_skipped(db, org):
    from app.models import ApprovalWorkflow

    db.add(ApprovalWorkflow(code="named_approver", name="Named", module="approvals", steps=[
        {"name": "Named user", "approver_type": "user", "approver_value": str(org["hr"].id)},
        {"name": "Manager", "approver_type": "reporting_manager"},
    ]))
    db.commit()
    # HR raises it: step 1 would be HR approving their own request -> skipped
    hr_emp = make_employee(db)
    org["hr"].employee_id = hr_emp.id
    hr_emp.manager_id = org["manager"].employee_id
    db.commit()
    req = engine.submit(db, "named_approver", requester=org["hr"], entity_type="x", entity_id=1, title="Named")
    assert [s.status for s in req.steps] == [StepStatus.SKIPPED, StepStatus.PENDING]
    engine.approve(db, req.id, org["manager"])
    assert req.status == ApprovalStatus.APPROVED


def test_role_step_never_lets_requester_approve(db, org):
    req = engine.submit(db, "requisition", requester=org["hr"], entity_type="req", entity_id=1, title="Hire")
    assert req.steps[0].approver_role == "hr"
    with pytest.raises(PermissionDeniedError):
        engine.approve(db, req.id, org["hr"])
    # ...another HR user can
    other_hr = make_user(db, Role.HR)
    engine.approve(db, req.id, other_hr)
    assert req.current_step == 2


def test_cancel_by_requester_only(db, org):
    req = _submit(db, org)
    with pytest.raises(PermissionDeniedError):
        engine.cancel(db, req.id, org["manager"])
    engine.cancel(db, req.id, org["employee"])
    assert req.status == ApprovalStatus.CANCELLED


def test_decision_hook_runs(db, org):
    seen = []

    @engine.on_decision("leave_request", "test_thing")
    def _hook(_db, request):
        seen.append(request.status)

    try:
        req = engine.submit(db, "leave_request", requester=org["employee"], entity_type="test_thing", entity_id=1, title="L")
        engine.approve(db, req.id, org["manager"])
        assert seen == [ApprovalStatus.APPROVED]
    finally:
        del engine._hooks["leave_request", "test_thing"]


def test_notifications_sent_to_approvers_and_requester(db, org):
    req = _submit(db, org)
    db.commit()
    assert db.scalar(select(Notification).where(Notification.user_id == org["manager"].id))
    engine.reject(db, req.id, org["manager"], "No")
    db.commit()
    titles = list(db.scalars(select(Notification.title).where(Notification.user_id == org["employee"].id)))
    assert any("rejected" in t for t in titles)


def test_api_inbox_and_decide(client, db, org):
    from tests.conftest import login

    emp_headers = login(client, org["employee"].email)
    res = client.post("/api/v1/approvals", headers=emp_headers, json={
        "workflow_code": "leave_request", "entity_type": "manual_request", "entity_id": "42", "title": "Casual leave"})
    assert res.status_code == 201
    req_id = res.json()["id"]

    mgr_headers = login(client, org["manager"].email)
    inbox = client.get("/api/v1/approvals/inbox", headers=mgr_headers).json()
    assert [r["id"] for r in inbox["items"]] == [req_id]
    assert client.get("/api/v1/approvals/inbox/count", headers=mgr_headers).json()["count"] == 1

    assert client.post(f"/api/v1/approvals/{req_id}/reject", json={}, headers=mgr_headers).status_code == 400
    ok = client.post(f"/api/v1/approvals/{req_id}/approve", json={"comment": "Enjoy"}, headers=mgr_headers)
    assert ok.status_code == 200 and ok.json()["status"] == "approved"

    # Employees have no APPROVE permission at all
    assert client.post(f"/api/v1/approvals/{req_id}/approve", json={}, headers=emp_headers).status_code == 403
    # Unread notification count for the requester
    assert client.get("/api/v1/notifications/unread-count", headers=emp_headers).json()["count"] >= 1
