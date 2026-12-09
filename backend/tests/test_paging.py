"""Long lists: every page can be reached, nothing is listed twice, and searches find what was typed - nothing else."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models import Employee, User
from app.models.employee import EmployeeStatus
from scripts.seed import DEMO_PASSWORD
from tests.conftest import login
from tests.routes import V1

# list -> how to recognise a row
LISTS = {
    "/employees": "id", "/employees?working=true": "id", "/users": "id", "/audit": "id", "/notifications": "id", "/approvals/inbox": "id",
    "/recruitment/jobs": "id", "/recruitment/candidates": "id", "/onboarding": "id",
    "/attendance/daily": "id", "/attendance/roster": "employee.id", "/attendance/profiles": "employee.id", "/payroll/runs/1/payslips": "id",
    "/workforce/skills/matrix": "id", "/workforce/movements": "id", "/workforce/billability": "id", "/workforce/trainings": "id",
    "/relations/appraisals?scope=all": "id", "/relations/appraisals?scope=all&current=true": "id",
    "/exit/cases": "id", "/exit/clearances/mine": "id", "/privacy/requests": "id",
    "/analytics/attrition/employees": "id", "/analytics/costs/employees": "id",
}
# lists of people that can be searched by name or code -> where the name is in a row
PEOPLE = {
    "/employees": "full_name", "/attendance/roster": "employee.full_name", "/attendance/profiles": "employee.full_name", "/workforce/skills/matrix": "full_name",
    "/workforce/billability": "employee.full_name", "/analytics/costs/employees": "name", "/exit/kt/people": "full_name", "/payroll/runs/1/payslips": "employee.full_name",
}


def dig(row: dict, path: str):
    for key in path.split("."):
        row = row[key]
    return row


def rows_of(data: dict) -> list:
    return data["employees"] if "employees" in data else data["items"]


@pytest.fixture
def hr(client, sample):
    return login(client, "hr@example.com", DEMO_PASSWORD)


@pytest.mark.parametrize("path", LISTS)
def test_every_page_can_be_reached(client, sample, path):
    headers = login(client, "admin@example.com", DEMO_PASSWORD)

    base, _, query = path.partition("?")
    fixed = dict(p.split("=") for p in query.split("&")) if query else {}

    def get(**params):
        return client.get(f"{V1}{base}", headers=headers, params=fixed | params)

    first = get(page_size=3).json()
    total, seen = first["total"], []
    for page in range(1, min(total, 60) // 3 + 2):
        data = get(page=page, page_size=3).json()
        rows = rows_of(data)
        assert len(rows) <= 3
        seen += [dig(r, LISTS[path]) for r in rows]
        assert data["total"] == total
    assert len(seen) == len(set(seen)), "a row is on two pages"
    assert len(seen) == min(total, (min(total, 60) // 3 + 1) * 3)
    beyond = get(page=99_999, page_size=3)
    assert beyond.status_code == 200 and rows_of(beyond.json()) == []
    assert get(page=0).status_code == 422 and get(page_size=10_000).status_code == 422


@pytest.mark.parametrize("path", PEOPLE)
def test_people_are_found_by_name_and_code(client, sample, hr, path):
    everyone = client.get(f"{V1}{path}", headers=hr).json()
    name = dig(rows_of(everyone)[0], PEOPLE[path])
    found = client.get(f"{V1}{path}", headers=hr, params={"search": name.upper()}).json()
    assert 1 <= found["total"] <= everyone["total"]
    assert all(set(name.lower().split()) <= set(dig(r, PEOPLE[path]).lower().split()) for r in rows_of(found))
    emp = sample.scalar(select(Employee).where(Employee.employee_code == "EMP0004"))
    by_code = client.get(f"{V1}{path}", headers=hr, params={"search": "emp0004"}).json()
    assert [dig(r, PEOPLE[path]) for r in rows_of(by_code)] == [emp.full_name]
    for wild in ("%", "_", "%%", "no such person"):
        assert client.get(f"{V1}{path}", headers=hr, params={"search": wild}).json()["total"] == 0, wild


def test_working_people_only(client, sample, hr):
    ids = set()
    for page in range(1, 10):
        items = client.get(f"{V1}/employees", headers=hr, params={"working": True, "page": page, "page_size": 100}).json()["items"]
        ids |= {i["id"] for i in items}
        if len(items) < 100:
            break
    expected = set(sample.scalars(select(Employee.id).where(Employee.status != EmployeeStatus.EXITED, Employee.anonymized.is_(False))))
    assert ids == expected
    assert client.get(f"{V1}/relations/colleagues", headers=hr).json()["total"] == len(expected)


def test_reviews_to_do_come_first(client, sample, hr):
    rows = client.get(f"{V1}/relations/appraisals", headers=hr, params={"scope": "all", "current": True, "page_size": 100}).json()["items"]
    assert rows and {r["cycle"]["status"] for r in rows} == {"active"}
    me = sample.scalar(select(User).where(User.email == "hr@example.com")).employee_id
    assert me not in {r["employee"]["id"] for r in rows}
    order = [{"manager_review": 0, "self_review": 1}.get(r["status"], 2) for r in rows]
    assert order == sorted(order)
    done = client.get(f"{V1}/relations/appraisals", headers=hr, params={"scope": "all", "current": True, "status": "completed", "page_size": 100}).json()
    assert all(r["status"] == "completed" for r in done["items"])


def test_clearances_can_be_given_to_someone_found_by_name(client, sample, hr):
    people = client.get(f"{V1}/exit/assignees", headers=hr, params={"search": "manager"}).json()
    assert people["items"] and {p["role"] for p in people["items"]} <= {"admin", "hr", "manager", "employee"}
    manager = login(client, "manager@example.com", DEMO_PASSWORD)
    assert client.get(f"{V1}/exit/assignees", headers=manager).status_code == 403


def test_exits_are_listed_by_status_and_name(client, sample, hr):
    everyone = client.get(f"{V1}/exit/cases", headers=hr, params={"page_size": 100}).json()
    for status in {c["status"] for c in everyone["items"]}:
        some = client.get(f"{V1}/exit/cases", headers=hr, params={"status": status, "page_size": 100}).json()
        assert some["total"] == sum(c["status"] == status for c in everyone["items"])
    c = everyone["items"][0]
    found = client.get(f"{V1}/exit/cases", headers=hr, params={"search": c["employee"]["full_name"]}).json()
    assert c["id"] in {x["id"] for x in found["items"]} and found["total"] <= everyone["total"]
