"""Workforce planning, employee relations and strategic: calculations, workflows, anonymity and permissions."""
from __future__ import annotations

import re
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app.core.permissions import Role
from app.models import (
    Department, Designation, EmployeeSkill, Grievance, GrievanceExample, IncrementProposal, KpiDefinition, Project, Site,
    SkillDictionary, SkillRequirement, SurveyResponse,
)
from app.services import relations as rel
from app.services import workforce as wf
from tests.conftest import login, make_employee, make_user

W, R, S = "/api/v1/workforce", "/api/v1/relations", "/api/v1/strategic"


def salary(basic, hra=0, special=0, other=0):
    return {"ctc_annual": (basic + hra + special + other) * 12, "basic": basic, "hra": hra, "special_allowance": special,
            "other_allowances": other, "pf_employer": 1800}


@pytest.fixture
def org(db, client):
    eng = db.scalar(select(Department).where(Department.code == "ENG"))
    fin = db.scalar(select(Department).where(Department.code == "FIN"))
    se = db.scalar(select(Designation).where(Designation.code == "SE"))
    boss = make_employee(db, first_name="Vikram", last_name="Mehta", department_id=eng.id, salary_structure=salary(80000, 40000, 30000))
    staff = make_employee(db, manager=boss, first_name="Asha", last_name="Patel", department_id=eng.id, designation_id=se.id,
                          salary_structure=salary(40000, 20000, 15000, 5000))
    peer = make_employee(db, manager=boss, first_name="Ravi", last_name="Shah", department_id=eng.id, designation_id=se.id, salary_structure=salary(30000))
    outsider = make_employee(db, first_name="Neha", last_name="Rao", department_id=fin.id, salary_structure=salary(25000))
    users = {"hr": make_user(db, Role.HR), "manager": make_user(db, Role.MANAGER, employee=boss),
             "employee": make_user(db, Role.EMPLOYEE, employee=staff), "peer": make_user(db, Role.EMPLOYEE, employee=peer),
             "outsider": make_user(db, Role.EMPLOYEE, employee=outsider), "admin": make_user(db, Role.ADMIN)}
    out = {k: login(client, u.email) for k, u in users.items()}
    out.update(users={k: u for k, u in users.items()}, boss=boss, staff=staff, peer_emp=peer, outsider_emp=outsider, eng=eng, fin=fin, se=se)
    return out


# ---- Rating calculations (6.6) ---------------------------------------------------------------
KPIS = [{"id": 1, "name": "Delivery", "weight": 3}, {"id": 2, "name": "Quality", "weight": 1}]
BANDS = rel.DEFAULT_BANDS


def test_rating_weighted_kpis_and_competencies():
    r = rel.rate(KPIS, {}, {"1": 4, "2": 2}, {"Teamwork": 5, "Ownership": 3}, {"kpi": 70, "competency": 30}, BANDS)
    assert r["kpi_score"] == 3.5  # (4x3 + 2x1) / 4
    assert r["competency_score"] == 4.0
    assert r["score"] == 3.65  # 3.5x0.7 + 4x0.3
    assert r["rating"] == "Meets expectations" and r["increment"] == 6


def test_rating_self_share_blank_parts_and_band_edges():
    blended = rel.rate(KPIS, {"1": 5, "2": 5}, {"1": 3, "2": 3}, {}, {"kpi": 100, "competency": 0, "self_share": 25}, BANDS)
    assert blended["kpi_score"] == 3.5 and blended["competency_score"] is None and blended["score"] == 3.5  # 3x0.75 + 5x0.25
    assert rel.rate(KPIS, {}, {"1": 4.5, "2": 4.5}, {"x": 4.5}, {}, BANDS)["rating"] == "Outstanding"  # exactly on the band edge
    assert rel.rate(KPIS, {}, {"1": 4.4, "2": 4.4}, {"x": 4.4}, {}, BANDS)["rating"] == "Exceeds expectations"
    assert rel.rate(KPIS, {"1": 4}, {}, {}, {}, BANDS)["kpi_score"] == 4.0  # self score used when the manager left a KPI blank
    assert rel.rate([], {}, {}, {}, {}, BANDS)["score"] is None
    assert rel.rate([], {}, {}, {"a": 1, "b": 1}, {}, BANDS)["rating"] == "Unsatisfactory"


def test_weights_validation():
    from app.core.errors import AppError

    with pytest.raises(AppError):
        rel.validate_weights({"kpi": 0, "competency": 0}, BANDS)
    with pytest.raises(AppError):
        rel.validate_weights({"kpi": 70, "competency": 30, "self_share": 120}, BANDS)
    with pytest.raises(AppError):
        rel.validate_weights({"kpi": 70, "competency": 30}, [{"min": 3, "label": "OK"}])  # nothing covers scores below 3


# ---- Gap analysis (4.9) ------------------------------------------------------------------------------
def test_gap_analysis(db, org):
    py = db.scalar(select(SkillDictionary).where(SkillDictionary.name == "Python"))
    sql = db.scalar(select(SkillDictionary).where(SkillDictionary.name == "SQL"))
    db.add_all([EmployeeSkill(employee_id=org["staff"].id, skill_id=py.id, level=4), EmployeeSkill(employee_id=org["peer_emp"].id, skill_id=py.id, level=2),
                EmployeeSkill(employee_id=org["outsider_emp"].id, skill_id=py.id, level=5),  # other department: not counted
                EmployeeSkill(employee_id=org["boss"].id, skill_id=sql.id, level=3),
                SkillRequirement(department_id=org["eng"].id, skill_id=py.id, min_level=3, needed=3),
                SkillRequirement(department_id=org["eng"].id, skill_id=sql.id, min_level=3, needed=1),
                SkillRequirement(department_id=None, skill_id=py.id, min_level=5, needed=1)])
    db.commit()
    rows = wf.gaps(db)
    eng_py = next(r for r in rows if r["skill"]["name"] == "Python" and r["department"])
    assert eng_py["available"] == 1 and eng_py["gap"] == 2 and eng_py["status"] == "short"
    assert [c["full_name"] for c in eng_py["upskill_candidates"]] == ["Ravi Shah"]  # level 2, closest to the bar
    assert next(r for r in rows if r["skill"]["name"] == "SQL")["status"] == "met"
    assert next(r for r in rows if r["department"] is None)["available"] == 1  # company-wide counts everyone
    assert rows[0]["gap"] == max(r["gap"] for r in rows)  # biggest gaps first


def test_headcount_plan_vs_actual_and_sites(client, db, org):
    y = date.today().year
    assert client.put(f"{W}/headcount", headers=org["hr"], json={"year": y, "department_id": org["eng"].id, "planned": 5}).status_code == 200
    rows = client.get(f"{W}/headcount", headers=org["hr"], params={"year": y}).json()
    eng = next(r for r in rows if r["department"]["id"] == org["eng"].id and r["project"] is None)
    assert eng["planned"] == 5 and eng["actual"] == 3 and eng["gap"] == 2
    assert any(r["department"]["id"] == org["fin"].id and r["planned"] is None for r in rows)  # unplanned departments still show
    assert client.put(f"{W}/headcount", headers=org["manager"], json={"year": y, "department_id": org["eng"].id, "planned": 9}).status_code == 403


def test_movement_updates_employee_and_keeps_history(client, db, org):
    site = db.scalar(select(Site).where(Site.code == "PUN"))
    proj = db.scalar(select(Project).where(Project.code == "PHX"))
    body = {"employee_id": org["staff"].id, "to_site_id": site.id, "to_project_id": proj.id, "effective_date": date.today().isoformat(), "reason": "Client need"}
    m = client.post(f"{W}/movements", headers=org["hr"], json=body).json()
    assert m["to_site"]["id"] == site.id and m["from_site"] is None
    db.expire_all()
    assert org["staff"].site_id == site.id and org["staff"].project_id == proj.id
    assert client.post(f"{W}/movements", headers=org["hr"], json=body).status_code == 400  # already there
    assert client.get(f"{W}/movements", headers=org["manager"]).json()["total"] == 1  # in the manager's team


def test_billability_periods(client, org):
    d = date.today() - timedelta(days=10)
    assert client.post(f"{W}/billability", headers=org["hr"], json={"employee_id": org["staff"].id, "status": "billable", "start_date": d.isoformat()}).status_code == 400
    client.post(f"{W}/billability", headers=org["hr"], json={"employee_id": org["staff"].id, "status": "bench", "start_date": d.isoformat()})
    bad = client.post(f"{W}/billability", headers=org["hr"], json={"employee_id": org["staff"].id, "status": "non_billable", "start_date": d.isoformat()})
    assert bad.status_code == 400  # must start after the current one
    out = client.get(f"{W}/billability", headers=org["hr"]).json()
    assert out["summary"]["bench"] == 1 and out["avg_bench_days"] == 11


def test_training_effectiveness(client, db, org):
    t = client.post(f"{W}/trainings", headers=org["hr"], json={"title": "SQL", "starts_at": "2026-11-02T10:00:00+05:30", "capacity": 2}).json()
    t = client.post(f"{W}/trainings/{t['id']}/nominate", headers=org["manager"], json={"employee_ids": [org["staff"].id, org["peer_emp"].id]}).json()
    assert client.post(f"{W}/trainings/{t['id']}/nominate", headers=org["manager"], json={"employee_ids": [org["outsider_emp"].id]}).status_code == 409  # full
    a, b = t["nominations"]
    assert client.patch(f"{W}/nominations/{a['id']}", headers=org["hr"], json={"post_score": 80}).status_code == 400  # not attended yet
    client.patch(f"{W}/nominations/{a['id']}", headers=org["hr"], json={"status": "attended", "pre_score": 40, "post_score": 80, "feedback_rating": 5})
    out = client.patch(f"{W}/nominations/{b['id']}", headers=org["hr"], json={"status": "attended", "pre_score": 60, "post_score": 55, "feedback_rating": 3}).json()
    e = out["effectiveness"]
    assert e["attendance_rate"] == 100 and e["avg_pre"] == 50 and e["avg_post"] == 67.5 and e["avg_gain"] == 17.5 and e["improved"] == 1 and e["avg_feedback"] == 4


def test_skill_levels_scope(client, db, org):
    py = db.scalar(select(SkillDictionary).where(SkillDictionary.name == "Python"))
    assert client.put(f"{W}/skills/{org['staff'].id}", headers=org["manager"], json={"skill_id": py.id, "level": 4}).status_code == 200
    assert client.put(f"{W}/skills/{org['outsider_emp'].id}", headers=org["manager"], json={"skill_id": py.id, "level": 4}).status_code == 404
    m = client.get(f"{W}/skills/matrix", headers=org["manager"]).json()
    assert m["employees"][0]["levels"][str(py.id)] == 4
    assert client.put(f"{W}/skills/{org['staff'].id}", headers=org["manager"], json={"skill_id": py.id, "level": 0}).status_code == 200
    assert client.get(f"{W}/skills/matrix", headers=org["manager"]).json()["employees"] == []


# ---- Sentiment & surveys (6.1) ----------------------------------------------------------------------
def test_sentiment_and_topics():
    assert rel.sentiment("I love my team, great manager!") > 0.5
    assert rel.sentiment("The workload is terrible and I feel exhausted") < -0.3
    assert rel.sentiment_label(0.01) == "neutral"
    t = rel.topics(["Workload is too high", "Workload is crazy at month end", "Great manager", "Supportive manager and great team", "Cab is late"])
    terms = {x["term"]: x for x in t}
    assert "workload" in terms and terms["workload"]["mentions"] == 2 and terms["workload"]["label"] == "negative"
    assert "manager" in terms or "great manager" in terms
    assert all(x["mentions"] >= 2 for x in t)


def _survey(client, headers, anonymous=True):
    body = {"title": "Pulse", "anonymous": anonymous, "questions": [{"text": "Happy at work?", "kind": "rating"},
                                                                      {"text": "Where?", "kind": "choice", "options": ["Office", "Remote"]},
                                                                      {"text": "Anything else?", "kind": "text", "required": False}]}
    s = client.post(f"{R}/surveys", headers=headers, json=body).json()
    client.post(f"{R}/surveys/{s['id']}/status", headers=headers, json={"status": "open"})
    return s


def test_anonymous_survey_hides_identity_and_blocks_double_answers(client, db, org):
    s = _survey(client, org["hr"])
    q = {x["kind"]: str(x["id"]) for x in s["questions"]}
    ans = {"answers": {q["rating"]: 5, q["choice"]: "Remote", q["text"]: "I love the flexibility, great team"}}
    assert client.post(f"{R}/surveys/{s['id']}/responses", headers=org["employee"], json=ans).status_code == 201
    assert client.post(f"{R}/surveys/{s['id']}/responses", headers=org["employee"], json=ans).status_code == 409
    assert client.post(f"{R}/surveys/{s['id']}/responses", headers=org["peer"], json={"answers": {q["rating"]: 9, q["choice"]: "Remote"}}).status_code == 400
    assert client.post(f"{R}/surveys/{s['id']}/responses", headers=org["peer"], json={"answers": {q["rating"]: 2, q["choice"]: "Moon"}}).status_code == 400
    client.post(f"{R}/surveys/{s['id']}/responses", headers=org["peer"], json={"answers": {q["rating"]: 2, q["choice"]: "Office", q["text"]: "Workload is awful"}})
    row = db.scalar(select(SurveyResponse))
    # nothing identifies the respondent: no employee link, only a keyed hash (HMAC with the server secret)
    assert row.employee_id is None and row.department_id is not None and len(row.respondent_key) == 64
    assert row.respondent_key == rel.private_key("survey", org["users"]["employee"].id, s["id"])
    res = client.get(f"{R}/surveys/{s['id']}/results", headers=org["hr"]).json()
    rating = next(x for x in res["questions"] if x["kind"] == "rating")
    assert res["responses"] == 2 and rating["average"] == 3.5 and rating["distribution"] == [0, 1, 0, 0, 1]
    text = next(x for x in res["questions"] if x["kind"] == "text")
    assert text["sentiment"]["positive"] == 1 and text["sentiment"]["negative"] == 1
    assert res["departments"][0]["average"] is None  # fewer than 3 people: no breakdown
    assert client.get(f"{R}/surveys/{s['id']}/results", headers=org["manager"]).status_code == 403
    listed = {x["id"]: x for x in client.get(f"{R}/surveys", headers=org["employee"]).json()}
    assert listed[s["id"]]["responded"] is True


# ---- Grievances (6.3) -------------------------------------------------------------------------------
def test_grievance_classification_model_and_rules(db):
    assert db.scalar(select(GrievanceExample.id).limit(1))  # seeded reference data trains the model
    c = rel.classify_grievance(db, "My salary was credited short and the bonus is missing")
    assert c["category"] == "compensation" and c["method"] == "model" and c["confidence"] >= rel.MIN_CONFIDENCE
    h = rel.classify_grievance(db, "A colleague keeps harassing me with sexual comments")
    assert h["category"] == "harassment" and h["priority"] == "high"
    s = rel.classify_grievance(db, "There is a gas leak near the boiler")
    assert s["category"] == "safety" and s["priority"] == "high"  # keywords overrule the model for serious cases
    assert rel.rule_based("The AC in our bay is broken")[0] == "facilities"
    assert rel.rule_based("blah blah")[0] == "other"


def test_classifier_falls_back_to_rules_without_training_data(db):
    for ex in db.scalars(select(GrievanceExample)):
        db.delete(ex)
    db.commit()
    rel._model_cache["key"] = None
    c = rel.classify_grievance(db, "Overtime pay not received for months")
    assert c["method"] == "rules" and c["category"] == "compensation"


def test_grievance_flow_anonymity_override_and_retraining(client, db, org):
    g = client.post(f"{R}/grievances", headers=org["employee"], json={"subject": "Bullying", "anonymous": True,
                                                                       "description": "A senior keeps insulting and bullying me in front of everyone."}).json()
    assert g["category"] == "harassment" and g["priority"] == "high" and "employee" not in g
    hr_view = client.get(f"{R}/grievances/{g['id']}", headers=org["hr"]).json()
    assert hr_view["employee"] is None and hr_view["anonymous"]  # HR can't see who filed it
    assert db.get(Grievance, g["id"]).employee_id is None
    mine = client.get(f"{R}/grievances", headers=org["employee"]).json()
    assert [x["id"] for x in mine] == [g["id"]]  # the reporter can still follow it
    assert client.get(f"{R}/grievances", headers=org["peer"]).json() == []
    assert client.get(f"{R}/grievances/{g['id']}", headers=org["manager"]).status_code == 404
    # HR override is recorded and becomes training data
    before = db.scalar(select(GrievanceExample.id).order_by(GrievanceExample.id.desc()))
    upd = client.patch(f"{R}/grievances/{g['id']}", headers=org["hr"], json={"category": "manager_conflict", "status": "in_progress"}).json()
    assert upd["classified_by"] == "hr" and upd["category"] == "manager_conflict"
    assert db.scalar(select(GrievanceExample).order_by(GrievanceExample.id.desc())).id != before
    client.post(f"{R}/grievances/{g['id']}/notes", headers=org["hr"], json={"body": "Spoke to the team lead", "internal": True})
    client.post(f"{R}/grievances/{g['id']}/notes", headers=org["hr"], json={"body": "We are looking into this."})
    seen = client.get(f"{R}/grievances/{g['id']}", headers=org["employee"]).json()
    assert [n["body"] for n in seen["notes"]] == ["We are looking into this."]  # internal notes hidden
    assert client.patch(f"{R}/grievances/{g['id']}", headers=org["hr"], json={"status": "resolved"}).status_code == 400  # resolution needed
    done = client.patch(f"{R}/grievances/{g['id']}", headers=org["hr"], json={"status": "resolved", "resolution": "Counselled; moved desks."}).json()
    assert done["status"] == "resolved" and done["resolved_at"]


# ---- Appraisals (6.5) & increments (6.7) -------------------------------------------------------------
def test_appraisal_cycle_end_to_end(client, db, org):
    db.add_all([KpiDefinition(designation_id=org["se"].id, name="Delivery", weight=3), KpiDefinition(designation_id=org["se"].id, name="Quality", weight=1)])
    db.commit()
    cyc = client.post(f"{R}/cycles", headers=org["hr"], json={"name": "H2", "period_start": "2026-07-01", "period_end": "2026-12-31",
                                                              "weights": {"kpi": 60, "competency": 40}, "competencies": ["Teamwork"]}).json()
    launched = client.post(f"{R}/cycles/{cyc['id']}/launch", headers=org["hr"]).json()
    assert launched["status"] == "active" and launched["total"] >= 4
    mine = client.get(f"{R}/appraisals", headers=org["employee"], params={"cycle_id": cyc["id"]}).json()["items"][0]
    k = {x["name"]: str(x["id"]) for x in mine["kpis"]}
    assert client.post(f"{R}/appraisals/{mine['id']}/self", headers=org["employee"], json={"scores": {k["Delivery"]: 4}, "submit": True}).status_code == 400
    client.post(f"{R}/appraisals/{mine['id']}/self", headers=org["employee"], json={"scores": {k["Delivery"]: 4, k["Quality"]: 5}, "comments": "Shipped", "submit": True})
    assert client.post(f"{R}/appraisals/{mine['id']}/manager", headers=org["peer"], json={}).status_code == 404  # not the reviewer
    assert client.post(f"{R}/appraisals/{mine['id']}/manager", headers=org["employee"], json={}).status_code == 403  # can't rate yourself
    team = client.get(f"{R}/appraisals", headers=org["manager"], params={"scope": "team", "cycle_id": cyc["id"]}).json()["items"]
    assert {a["employee"]["full_name"] for a in team} == {"Asha Patel", "Ravi Shah"}
    done = client.post(f"{R}/appraisals/{mine['id']}/manager", headers=org["manager"],
                       json={"scores": {k["Delivery"]: 4, k["Quality"]: 2}, "competency_scores": {"Teamwork": 5}, "submit": True}).json()
    assert done["score"] == 4.1 and done["rating"] == "Exceeds expectations"  # KPI 3.5 x .6 + 5 x .4
    me_view = client.get(f"{R}/appraisals/{mine['id']}", headers=org["employee"]).json()
    assert me_view["rating"] == "Exceeds expectations"
    assert client.put(f"{R}/cycles/{cyc['id']}", headers=org["hr"], json={"name": "H2", "period_start": "2026-07-01", "period_end": "2026-12-31"}).status_code == 400


def test_increment_approval_updates_salary_structure(client, db, org):
    staff = org["staff"]
    before = dict(staff.salary_structure)
    p = client.post(f"{R}/increments", headers=org["hr"], json={"employee_id": staff.id, "percent": 10, "effective_date": "2026-04-01"}).json()
    assert p["status"] == "pending" and p["proposed_ctc"] == round(before["ctc_annual"] * 1.1)
    assert client.post(f"{R}/increments", headers=org["hr"], json={"employee_id": staff.id, "percent": 5, "effective_date": "2026-04-01"}).status_code == 400
    ar = p["approval_request_id"]
    assert client.post(f"/api/v1/approvals/{ar}/approve", headers=org["manager"], json={}).status_code == 200  # employee's manager
    db.expire_all()
    assert db.get(IncrementProposal, p["id"]).status == "pending"  # admin step still to go
    assert client.post(f"/api/v1/approvals/{ar}/approve", headers=org["admin"], json={}).status_code == 200
    db.expire_all()
    s = staff.salary_structure
    assert db.get(IncrementProposal, p["id"]).status == "approved"
    assert s["ctc_annual"] == round(before["ctc_annual"] * 1.1) and s["basic"] == 44000 and s["hra"] == 22000
    assert s["pf_employer"] == 1800  # capped at 12% of basic, max 1,800


def test_increment_scaling_and_rejection(client, db, org):
    assert rel.scaled_structure({"ctc_annual": 1_200_000, "basic": 40000, "hra": 20000, "special_allowance": 35000, "other_allowances": 5000,
                                 "pf_employer": 1800}, 1_320_000)["special_allowance"] == 38500
    assert rel.scaled_structure({"ctc_annual": 600_000}, 660_000)["basic"] == 22000  # CTC-only structure gets a split
    p = client.post(f"{R}/increments", headers=org["manager"], json={"employee_id": org["peer_emp"].id, "percent": 8, "effective_date": "2026-04-01"}).json()
    assert client.post(f"{R}/increments", headers=org["manager"], json={"employee_id": org["outsider_emp"].id, "percent": 8,
                                                                       "effective_date": "2026-04-01"}).status_code == 404  # not in the team
    assert client.post(f"/api/v1/approvals/{p['approval_request_id']}/reject", headers=org["admin"], json={"comment": "Budget"}).status_code == 200
    db.expire_all()
    assert db.get(IncrementProposal, p["id"]).status == "rejected" and org["peer_emp"].salary_structure["ctc_annual"] == 360000


# ---- Cases & strategic ---------------------------------------------------------------------------------
def test_cases_and_strategic_registers_are_for_staff(client, org):
    assert client.get(f"{R}/cases", headers=org["employee"]).status_code == 403
    c = client.post(f"{R}/cases", headers=org["manager"], json={"kind": "conflict", "title": "Dispute", "employee_ids": [org["staff"].id, org["peer_emp"].id]}).json()
    assert client.patch(f"{R}/cases/{c['id']}", headers=org["manager"], json={"status": "resolved"}).status_code == 400  # outcome needed
    assert client.patch(f"{R}/cases/{c['id']}", headers=org["manager"], json={"status": "resolved", "outcome": "Agreed rota"}).json()["status"] == "resolved"
    kinds = {k["kind"] for k in client.get(f"{S}/kinds", headers=org["employee"]).json()}
    assert kinds == set()  # employees see no strategic registers
    assert {k["kind"] for k in client.get(f"{S}/kinds", headers=org["manager"]).json()} == {"stakeholder", "plan", "decision", "retention_strategy", "conflict"}
    assert client.get(f"{S}/items", headers=org["employee"], params={"kind": "retention_strategy"}).status_code == 403
    item = client.post(f"{S}/items", headers=org["hr"], json={"kind": "decision", "title": "Hybrid work", "due_date": "2026-01-01",
                                                               "details": {"decision": "3 days office"}}).json()
    assert item["overdue"] is True and item["owner"]
    item = client.post(f"{S}/items/{item['id']}/notes", headers=org["hr"], json={"body": "Approved by leadership"}).json()
    assert item["notes"][0]["body"] == "Approved by leadership"
    assert client.patch(f"{S}/items/{item['id']}", headers=org["manager"], json={"status": "done"}).status_code == 403  # not the owner


def test_feedback_visibility(client, org):
    client.post(f"{R}/feedback", headers=org["manager"], json={"employee_id": org["staff"].id, "kind": "praise", "text": "Great release!"})
    client.post(f"{R}/feedback", headers=org["manager"], json={"employee_id": org["staff"].id, "kind": "improvement", "text": "Private note", "shared": False})
    assert [f["text"] for f in client.get(f"{R}/feedback", headers=org["employee"]).json()] == ["Great release!"]
    assert len(client.get(f"{R}/feedback", headers=org["manager"], params={"view": "team"}).json()) == 2
    assert client.get(f"{R}/feedback", headers=org["employee"], params={"view": "team"}).status_code == 403
    assert client.post(f"{R}/feedback", headers=org["employee"], json={"employee_id": org["staff"].id, "kind": "praise", "text": "Me!"}).status_code == 400


# ---- Permissions sweep ---------------------------------------------------------------------------------
PREFIXES = ("/api/v1/workforce", "/api/v1/relations", "/api/v1/strategic")


def _routes(client):
    for p, ops in client.app.openapi()["paths"].items():
        if p.startswith(PREFIXES):
            for m in ops:
                yield m.upper(), p, re.sub(r"\{[^}]+\}", "1", p)


def test_every_route_needs_login_and_employees_have_no_workforce_access(client, org):
    routes = list(_routes(client))
    assert len(routes) > 50
    for method, p, url in routes:
        assert client.request(method, url, json={}).status_code == 401, p
        if p.startswith("/api/v1/workforce"):
            assert client.request(method, url, headers=org["employee"], json={}).status_code == 403, p


HR_ONLY_ER = [("POST", f"{R}/surveys"), ("GET", f"{R}/surveys/1/results"), ("PATCH", f"{R}/grievances/1"), ("POST", f"{R}/cycles"),
              ("POST", f"{R}/cycles/1/launch"), ("POST", f"{R}/kpis"), ("POST", f"{R}/events"), ("GET", f"{R}/cases"),
              ("GET", f"{R}/increments/suggestions"), ("POST", f"{R}/appraisals/1/reopen")]


def test_employee_refused_hr_relations_endpoints(client, org):
    for method, url in HR_ONLY_ER:
        assert client.request(method, url, headers=org["employee"], json={}).status_code == 403, url
    body = {"employee_id": org["peer_emp"].id, "percent": 5, "effective_date": "2026-04-01"}  # employees can't propose increments
    assert client.post(f"{R}/increments", headers=org["employee"], json=body).status_code == 403


def test_hr_never_refused(client, org):
    for method, p, url in _routes(client):
        if method == "DELETE":
            continue
        assert client.request(method, url, headers=org["hr"], json={}).status_code != 403, p
