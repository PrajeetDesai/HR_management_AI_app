"""
Seed the database with reference data and demo data.

    python -m scripts.seed              # reference data + demo users + 50 employees + recruitment, onboarding and payroll demo
    python -m scripts.seed --reference  # only permissions, lookups and workflows (safe for production)
    python -m scripts.seed --employees 5000   # the same, then sample employees up to 5,000 (performance tests)
    python -m scripts.seed --reset-permissions

Idempotent: running it twice will not create duplicates.

Demo logins (password for all: Demo@12345!):
    admin@example.com     Admin
    hr@example.com        HR
    manager@example.com   Manager   (manages a team of seeded employees)
    employee@example.com  Employee  (reports to manager@example.com)
"""
from __future__ import annotations

import argparse
import random
import sys
from datetime import date, timedelta

from sqlalchemy import func, insert, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.permissions import Role
from app.core.security import hash_password
from app.db.base import utcnow
from app.db.session import SessionLocal
from app.models import (
    Application, ApplicationStageHistory, ApprovalWorkflow, Candidate, CommunicationLog, Department, Designation,
    Employee, EmployeeStatus, Interview, InterviewFeedback, InterviewPanelist, Job, JobPanelMember, Offer, Project, Site,
    SkillDictionary, User, Vendor, VendorContact, VendorNote,
)
from app.services.permissions import seed_default_permissions
from app.services.recruitment import offers as offer_svc

DEMO_PASSWORD = "Demo@12345!"

DEPARTMENTS = [("Human Resources", "HR"), ("Engineering", "ENG"), ("Finance", "FIN"), ("Operations", "OPS"),
               ("Sales", "SAL"), ("Customer Support", "SUP"), ("Administration", "ADM")]
DESIGNATIONS = [("Chief Executive Officer", "CEO"), ("HR Manager", "HRM"), ("HR Executive", "HRE"),
                ("Engineering Manager", "EM"), ("Senior Software Engineer", "SSE"), ("Software Engineer", "SE"),
                ("Accountant", "ACC"), ("Operations Executive", "OPE"), ("Sales Executive", "SLE"),
                ("Support Associate", "SPA"), ("Team Lead", "TL")]
SITES = [("Mumbai HQ", "MUM", "Mumbai", "Maharashtra"), ("Pune Office", "PUN", "Pune", "Maharashtra"),
         ("Bengaluru Office", "BLR", "Bengaluru", "Karnataka"), ("Ahmedabad Plant", "AMD", "Ahmedabad", "Gujarat")]
PROJECTS = [("Internal", "INT", None), ("Phoenix Platform", "PHX", "Acme Retail"),
            ("Atlas Migration", "ATL", "Globex Bank"), ("Nova Support", "NOV", "Initech")]

WORKFLOWS = [
    {"code": "leave_request", "name": "Leave Request", "module": "attendance_payroll",
     "description": "Leave applications - approved by the reporting manager.",
     "steps": [{"name": "Reporting Manager", "approver_type": "reporting_manager"}]},
    {"code": "general_request", "name": "General Request", "module": "employee_relations",
     "description": "Two-step: reporting manager, then HR.",
     "steps": [{"name": "Reporting Manager", "approver_type": "reporting_manager"},
               {"name": "HR", "approver_type": "role", "approver_value": "hr"}]},
    {"code": "resignation", "name": "Resignation", "module": "compliance_exit",
     "description": "Resignation acceptance: manager, skip-level manager, then HR.",
     "steps": [{"name": "Reporting Manager", "approver_type": "reporting_manager"},
               {"name": "Skip-level Manager", "approver_type": "skip_level_manager"},
               {"name": "HR", "approver_type": "role", "approver_value": "hr"}]},
    {"code": "requisition", "name": "Job Requisition", "module": "recruitment",
     "description": "New hiring requisition: HR then Admin.",
     "steps": [{"name": "HR", "approver_type": "role", "approver_value": "hr"},
               {"name": "Admin", "approver_type": "role", "approver_value": "admin"}]},
    {"code": "offer_approval", "name": "Offer Approval", "module": "recruitment",
     "description": "Offer letters: the job's hiring manager, then Admin. Falls back to HR if the job has no hiring manager.",
     "steps": [{"name": "Hiring Manager", "approver_type": "context", "approver_value": "hiring_manager"},
               {"name": "Admin", "approver_type": "role", "approver_value": "admin"}]},
    {"code": "reimbursement", "name": "Reimbursement", "module": "attendance_payroll",
     "description": "Bill reimbursements: reporting manager, then HR. Approved claims are paid with the next payroll.",
     "steps": [{"name": "Reporting Manager", "approver_type": "reporting_manager"},
               {"name": "HR", "approver_type": "role", "approver_value": "hr"}]},
    {"code": "travel_claim", "name": "Travel Claim (TA/DA)", "module": "attendance_payroll",
     "description": "Travel claims calculated by policy: reporting manager, then HR.",
     "steps": [{"name": "Reporting Manager", "approver_type": "reporting_manager"},
               {"name": "HR", "approver_type": "role", "approver_value": "hr"}]},
    {"code": "increment_approval", "name": "Increment Approval", "module": "employee_relations",
     "description": "Salary increments: the employee's manager, then Admin. Approval updates the salary structure.",
     "steps": [{"name": "Employee's Manager", "approver_type": "context", "approver_value": "employee_manager"},
               {"name": "Admin", "approver_type": "role", "approver_value": "admin"}]},
    {"code": "fnf_settlement", "name": "Full & Final Settlement", "module": "compliance_exit",
     "description": "Full and final settlement: the employee's manager, then Admin. Final approval marks the employee as exited.",
     "steps": [{"name": "Employee's Manager", "approver_type": "context", "approver_value": "employee_manager"},
               {"name": "Admin", "approver_type": "role", "approver_value": "admin"}]},
]

# Editable in Recruitment -> Candidates -> Skills list. (name, aliases, category)
SKILLS = [
    ("Python", ["python3"], "engineering"), ("Django", [], "engineering"), ("FastAPI", [], "engineering"),
    ("Flask", [], "engineering"), ("Java", [], "engineering"), ("Spring Boot", ["spring"], "engineering"),
    ("JavaScript", ["js", "es6"], "engineering"), ("TypeScript", [], "engineering"), ("React", ["react.js", "reactjs"], "engineering"),
    ("Angular", [], "engineering"), ("Node.js", ["nodejs", "node js"], "engineering"), ("HTML", ["html5"], "engineering"),
    ("CSS", ["css3"], "engineering"), ("SQL", ["mysql", "postgresql", "postgres", "sql server", "t-sql"], "engineering"),
    ("MongoDB", [], "engineering"), ("REST APIs", ["rest api", "restful", "rest"], "engineering"),
    ("Docker", [], "engineering"), ("Kubernetes", ["k8s"], "engineering"), ("AWS", ["amazon web services"], "engineering"),
    ("Azure", [], "engineering"), ("Git", ["github", "gitlab"], "engineering"), ("CI/CD", ["jenkins", "github actions"], "engineering"),
    ("Linux", [], "engineering"), ("Go", ["golang"], "engineering"), ("C#", [".net", "dotnet"], "engineering"),
    ("Machine Learning", ["ml", "scikit-learn"], "data"), ("Pandas", [], "data"), ("Power BI", ["powerbi"], "data"),
    ("Data Analysis", ["data analytics"], "data"), ("Excel", ["ms excel", "advanced excel", "vlookup"], "office"),
    ("MS Office", ["microsoft office"], "office"), ("Tally", ["tally erp"], "finance"), ("SAP", ["sap fico", "sap hr"], "finance"),
    ("Payroll Processing", ["payroll"], "finance"), ("PF & ESI", ["provident fund", "esic", "pf", "esi"], "finance"),
    ("TDS", ["income tax", "form 16"], "finance"), ("GST", [], "finance"), ("Accounting", ["accounts", "bookkeeping"], "finance"),
    ("Recruitment", ["talent acquisition", "hiring", "sourcing"], "hr"), ("Employee Relations", [], "hr"),
    ("HR Policies", ["hr policy"], "hr"), ("Onboarding", ["induction"], "hr"), ("Labour Law", ["labour laws", "labor law"], "hr"),
    ("Performance Management", ["appraisal"], "hr"), ("Customer Service", ["customer support"], "support"),
    ("CRM", ["salesforce", "zoho crm"], "sales"), ("B2B Sales", ["enterprise sales"], "sales"), ("Negotiation", [], "sales"),
    ("Communication", ["communication skills"], "soft"), ("Team Leadership", ["people management", "team lead"], "soft"),
    ("Hindi", [], "language"), ("English", [], "language"),
]

FIRST = ["Aarav", "Vivaan", "Aditya", "Vihaan", "Arjun", "Sai", "Reyansh", "Krishna", "Ishaan", "Rohan",
         "Ananya", "Diya", "Aadhya", "Saanvi", "Pari", "Anika", "Navya", "Meera", "Kavya", "Riya",
         "Priya", "Neha", "Rahul", "Amit", "Sneha", "Pooja", "Karan", "Manish", "Deepa", "Farhan"]
LAST = ["Sharma", "Verma", "Patel", "Iyer", "Nair", "Reddy", "Desai", "Mehta", "Joshi", "Kulkarni",
        "Gupta", "Singh", "Khan", "Rao", "Menon", "Shah", "Pillai", "Bose", "Chopra", "Thakkar"]


def _get_or_create(db: Session, model, name: str, **fields):
    obj = db.scalar(select(model).where(model.name == name))
    if obj is None:
        obj = model(name=name, **fields)
        db.add(obj)
        db.flush()
    return obj


def seed_reference(db: Session) -> None:
    """Permissions, lookup tables and approval workflows."""
    seed_default_permissions(db)
    for name, code in DEPARTMENTS:
        _get_or_create(db, Department, name, code=code)
    for name, code in DESIGNATIONS:
        _get_or_create(db, Designation, name, code=code)
    for name, code, city, state in SITES:
        _get_or_create(db, Site, name, code=code, city=city, state=state)
    for name, code, client in PROJECTS:
        _get_or_create(db, Project, name, code=code, client=client)
    for wf in WORKFLOWS:
        if not db.scalar(select(ApprovalWorkflow).where(ApprovalWorkflow.code == wf["code"])):
            db.add(ApprovalWorkflow(**wf))
    for name, aliases, category in SKILLS:
        if not db.scalar(select(SkillDictionary.id).where(SkillDictionary.name == name)):
            db.add(SkillDictionary(name=name, aliases=aliases, category=category))
    offer_svc.default_template(db)
    seed_payroll_reference(db)
    seed_grievance_examples(db)
    db.flush()


def _salary(ctc: int) -> dict:
    monthly = ctc / 12
    basic = round(monthly * 0.4)
    return {"ctc_annual": ctc, "basic": basic, "hra": round(basic * 0.5), "special_allowance": round(monthly * 0.25),
            "other_allowances": round(monthly * 0.05), "pf_employer": min(1800, round(basic * 0.12)), "currency": "INR"}


def _aadhaar(rng: random.Random) -> str:
    return str(rng.randint(2, 9)) + "".join(str(rng.randint(0, 9)) for _ in range(11))


def _pan(rng: random.Random) -> str:
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    return "".join(rng.choice(letters) for _ in range(3)) + "P" + rng.choice(letters) + \
        "".join(str(rng.randint(0, 9)) for _ in range(4)) + rng.choice(letters)


def seed_demo(db: Session, employee_count: int = 50) -> None:
    """Demo users for every role plus `employee_count` sample employees."""
    if db.scalar(select(Employee.id).where(Employee.employee_code == "EMP0001")):
        print("Demo data already present - skipping demo employees.")
        return
    rng = random.Random(42)  # deterministic demo data
    depts = {d.code: d for d in db.scalars(select(Department))}
    desigs = {d.code: d for d in db.scalars(select(Designation))}
    sites = list(db.scalars(select(Site)))
    projects = list(db.scalars(select(Project)))
    today = date.today()

    def make(i: int, first: str, last: str, dept: str, desig: str, manager: Employee | None, ctc: int,
             status: str = EmployeeStatus.ACTIVE, email: str | None = None) -> Employee:
        joining = today - timedelta(days=rng.randint(20, 6 * 365))
        emp = Employee(
            employee_code=f"EMP{i:04d}", first_name=first, last_name=last,
            email=email or f"{first.lower()}.{last.lower()}{i}@example.com",
            phone=f"+91 9{rng.randint(100000000, 999999999)}",
            date_of_birth=date(rng.randint(1970, 2001), rng.randint(1, 12), rng.randint(1, 28)),
            gender=rng.choice(["male", "female"]),
            department=depts[dept], designation=desigs[desig], site=rng.choice(sites), project=rng.choice(projects),
            manager=manager, joining_date=joining, status=status,
            exit_date=(today - timedelta(days=rng.randint(1, 300))) if status == EmployeeStatus.EXITED else None,
            aadhaar_number=_aadhaar(rng), pan_number=_pan(rng),
            bank_account_number=str(rng.randint(10**11, 10**12 - 1)), bank_ifsc=f"HDFC0{rng.randint(100000, 999999)}",
            bank_name="HDFC Bank", salary_structure=_salary(ctc),
        )
        if status == EmployeeStatus.EXITED and emp.exit_date < joining:
            emp.joining_date = emp.exit_date - timedelta(days=rng.randint(200, 1500))
        db.add(emp)
        db.flush()
        return emp

    # Leadership & demo-login employees
    ceo = make(1, "Rajesh", "Kapoor", "ADM", "CEO", None, 6_000_000, email="ceo@example.com")
    hr_mgr = make(2, "Sunita", "Rao", "HR", "HRM", ceo, 2_400_000, email="hr@example.com")
    eng_mgr = make(3, "Vikram", "Mehta", "ENG", "EM", ceo, 3_600_000, email="manager@example.com")
    emp_demo = make(4, "Asha", "Patel", "ENG", "SE", eng_mgr, 1_200_000, email="employee@example.com")
    managers = [eng_mgr, hr_mgr]
    team_leads = []
    for i in range(5, 9):  # team leads under eng manager
        tl = make(i, rng.choice(FIRST), rng.choice(LAST), rng.choice(["ENG", "OPS", "SUP", "SAL"]), "TL",
                  eng_mgr, rng.randint(1_800_000, 2_600_000))
        team_leads.append(tl)
    roles = [("SSE", "ENG"), ("SE", "ENG"), ("ACC", "FIN"), ("OPE", "OPS"), ("SLE", "SAL"), ("SPA", "SUP"), ("HRE", "HR")]
    for i in range(9, employee_count + 1):
        desig, dept = rng.choice(roles)
        manager = hr_mgr if dept == "HR" else rng.choice(team_leads + managers)
        status = rng.choices([EmployeeStatus.ACTIVE, EmployeeStatus.NOTICE, EmployeeStatus.EXITED], weights=[80, 10, 10])[0]
        make(i, rng.choice(FIRST), rng.choice(LAST), dept, desig, manager, rng.randint(450_000, 2_200_000), status)

    demo_users = [
        ("admin@example.com", "System Administrator", Role.ADMIN, ceo),
        ("hr@example.com", "Sunita Rao", Role.HR, hr_mgr),
        ("manager@example.com", "Vikram Mehta", Role.MANAGER, eng_mgr),
        ("employee@example.com", "Asha Patel", Role.EMPLOYEE, emp_demo),
    ]
    # Team leads get manager logins so multi-level approvals work out of the box.
    for tl in team_leads:
        demo_users.append((tl.email, tl.full_name, Role.MANAGER, tl))
    pw = hash_password(DEMO_PASSWORD)
    for email, name, role, emp in demo_users:
        if not db.scalar(select(User).where(User.email == email)):
            db.add(User(email=email, full_name=name, role=role, hashed_password=pw, employee_id=emp.id if emp else None))
    db.flush()
    print(f"Seeded {employee_count} employees and {len(demo_users)} demo users (password: {DEMO_PASSWORD}).")


# ---------------------------------------------------------------------------
# Recruitment demo data
# ---------------------------------------------------------------------------
DEMO_JOBS = [
    {"code": "JOB-0001", "title": "Senior Python Developer", "dept": "ENG", "location": "Pune", "experience_min": 4,
     "experience_max": 8, "salary_min": 1_800_000, "salary_max": 2_800_000, "openings": 2, "status": "open",
     "skills_required": ["Python", "Django", "SQL", "REST APIs", "Docker"], "skills_preferred": ["AWS", "React", "Kubernetes"],
     "description": "We are hiring a Senior Python Developer to build and scale our HR platform. You will design REST APIs "
                    "with Django and FastAPI, model data in PostgreSQL, containerise services with Docker and mentor junior "
                    "developers. Experience with AWS deployments and React front-ends is a plus."},
    {"code": "JOB-0002", "title": "Payroll Executive", "dept": "FIN", "location": "Mumbai", "experience_min": 2,
     "experience_max": 5, "salary_min": 450_000, "salary_max": 700_000, "openings": 1, "status": "open",
     "skills_required": ["Payroll Processing", "Excel", "PF & ESI", "TDS"], "skills_preferred": ["Tally", "SAP"],
     "description": "Run monthly payroll for 500+ employees: attendance inputs, salary computation, PF, ESI, PT and TDS "
                    "deductions, Form 16, statutory filings and payroll reconciliations in Excel and Tally."},
    {"code": "JOB-0003", "title": "HR Generalist", "dept": "HR", "location": "Bengaluru", "experience_min": 3,
     "experience_max": 6, "salary_min": 700_000, "salary_max": 1_000_000, "openings": 1, "status": "pending",
     "skills_required": ["Recruitment", "Employee Relations", "HR Policies", "MS Office"], "skills_preferred": ["Labour Law"],
     "description": "Partner with managers on hiring, onboarding, employee relations and HR policy roll-outs for our Bengaluru office."},
    {"code": "JOB-0004", "title": "Customer Support Associate", "dept": "SUP", "location": "Ahmedabad", "experience_min": 0,
     "experience_max": 2, "salary_min": 300_000, "salary_max": 420_000, "openings": 3, "status": "draft",
     "skills_required": ["Customer Service", "Communication", "English"], "skills_preferred": ["Hindi", "CRM"], "description": ""},
]

DEMO_VENDORS = [
    ("TalentBridge Consultants", "https://talentbridge.example.com", 8.33, "IT and product hiring. 90-day replacement guarantee.",
     [("Neha Kapoor", "neha@talentbridge.example.com", "+91 98200 11111", "Account Manager")]),
    ("PeopleFirst Staffing", "https://peoplefirst.example.com", 7.0, "Finance, payroll and operations roles in Mumbai and Pune.",
     [("Rakesh Iyer", "rakesh@peoplefirst.example.com", "+91 98200 22222", "Director"),
      ("Sana Shaikh", "sana@peoplefirst.example.com", "+91 98200 33333", "Recruiter")]),
    ("Campus Connect", "https://campusconnect.example.com", 5.0, "Fresher and campus hiring.", []),
]

# (name, city, years, title, company, skills, education, expected CTC, notice days, source, vendor index)
DEMO_CANDIDATES = [
    ("Rohan Kulkarni", "Pune", 6, "Senior Software Engineer", "Infosys", ["Python", "Django", "SQL", "REST APIs", "Docker", "AWS"], "B.Tech Computer Science", 2_600_000, 60, "vendor", 0),
    ("Ananya Iyer", "Pune", 5, "Backend Developer", "Persistent Systems", ["Python", "FastAPI", "Django", "SQL", "Docker", "Kubernetes"], "M.Tech", 2_400_000, 30, "job_portal", None),
    ("Vikas Reddy", "Hyderabad", 7, "Tech Lead", "Wipro", ["Python", "Django", "SQL", "REST APIs", "React", "AWS"], "B.Tech", 3_000_000, 90, "resume_upload", None),
    ("Sneha Joshi", "Pune", 4, "Python Developer", "TCS", ["Python", "Flask", "SQL", "REST APIs", "Git"], "B.E. Information Technology", 1_900_000, 30, "referral", None),
    ("Arjun Mehta", "Mumbai", 3, "Software Engineer", "LTIMindtree", ["Python", "Django", "SQL"], "BCA, MCA", 1_500_000, 30, "job_portal", None),
    ("Kavya Nair", "Pune", 8, "Lead Engineer", "Thoughtworks", ["Python", "Django", "SQL", "REST APIs", "Docker", "Kubernetes", "AWS", "React"], "B.Tech", 3_200_000, 60, "vendor", 0),
    ("Farhan Khan", "Bengaluru", 5, "Full Stack Developer", "Flipkart", ["JavaScript", "React", "Node.js", "Python", "MongoDB"], "B.E.", 2_500_000, 45, "job_portal", None),
    ("Priya Desai", "Pune", 6, "Senior Python Engineer", "Zensar", ["Python", "Django", "SQL", "REST APIs", "Docker", "Linux", "CI/CD"], "B.Tech", 2_300_000, 30, "resume_upload", None),
    ("Manish Gupta", "Delhi", 2, "Junior Developer", "Startup", ["Python", "HTML", "CSS"], "B.Sc", 900_000, 15, "job_portal", None),
    ("Deepa Pillai", "Pune", 5, "Backend Engineer", "Bajaj Finserv", ["Python", "Django", "SQL", "REST APIs", "Docker"], "MCA", 2_100_000, 60, "vendor", 0),
    ("Rahul Verma", "Mumbai", 4, "Payroll Executive", "ADP India", ["Payroll Processing", "Excel", "PF & ESI", "TDS", "Tally"], "B.Com", 650_000, 30, "vendor", 1),
    ("Pooja Shah", "Mumbai", 3, "Payroll Associate", "Quess Corp", ["Payroll Processing", "Excel", "PF & ESI"], "B.Com, MBA", 550_000, 15, "job_portal", None),
    ("Karan Chopra", "Thane", 6, "Senior Payroll Analyst", "TeamLease", ["Payroll Processing", "Excel", "PF & ESI", "TDS", "SAP", "GST"], "M.Com", 800_000, 60, "vendor", 1),
    ("Meera Thakkar", "Mumbai", 2, "Accounts Executive", "Local CA firm", ["Accounting", "Tally", "Excel", "GST"], "B.Com", 450_000, 0, "resume_upload", None),
    ("Aditya Rao", "Pune", 5, "Payroll Specialist", "Infosys BPM", ["Payroll Processing", "Excel", "TDS", "SAP"], "MBA", 700_000, 30, "job_portal", None),
    ("Ishaan Bose", "Kolkata", 1, "Payroll Trainee", "Genpact", ["Excel", "Payroll Processing"], "B.Com", 380_000, 15, "job_portal", None),
    ("Saanvi Menon", "Bengaluru", 4, "HR Executive", "Accenture", ["Recruitment", "Onboarding", "Employee Relations", "MS Office"], "MBA HR", 900_000, 30, "referral", None),
    ("Riya Singh", "Bengaluru", 5, "HR Business Partner", "Myntra", ["Employee Relations", "HR Policies", "Performance Management", "Labour Law"], "MBA", 1_100_000, 60, "job_portal", None),
    ("Amit Patel", "Ahmedabad", 1, "Customer Support Executive", "Teleperformance", ["Customer Service", "Communication", "English", "Hindi"], "B.A.", 330_000, 15, "vendor", 2),
    ("Navya Sharma", "Ahmedabad", 0, "Graduate", "-", ["Communication", "English", "MS Office"], "BBA", 300_000, 0, "vendor", 2),
    ("Sai Krishna", "Chennai", 9, "Engineering Manager", "Zoho", ["Python", "Go", "Kubernetes", "Team Leadership", "AWS"], "M.Tech", 4_200_000, 90, "job_portal", None),
    ("Diya Kulkarni", "Pune", 3, "Data Analyst", "Mu Sigma", ["Python", "Pandas", "SQL", "Power BI", "Data Analysis"], "M.Sc Statistics", 1_200_000, 30, "resume_upload", None),
    ("Reyansh Verma", "Noida", 6, "Java Developer", "HCL", ["Java", "Spring Boot", "SQL", "REST APIs", "Docker"], "B.Tech", 2_000_000, 60, "job_portal", None),
    ("Anika Joshi", "Pune", 4, "DevOps Engineer", "Synechron", ["Docker", "Kubernetes", "AWS", "Linux", "CI/CD", "Python"], "B.E.", 2_200_000, 30, "referral", None),
]

# candidate index -> (job code, final stage)
DEMO_PIPELINE = {
    0: ("JOB-0001", "offer"), 1: ("JOB-0001", "interview"), 2: ("JOB-0001", "screened"), 3: ("JOB-0001", "applied"),
    4: ("JOB-0001", "applied"), 5: ("JOB-0001", "joined"), 6: ("JOB-0001", "rejected"), 7: ("JOB-0001", "interview"),
    8: ("JOB-0001", "rejected"), 9: ("JOB-0001", "applied"), 10: ("JOB-0002", "interview"), 11: ("JOB-0002", "offer"),
    12: ("JOB-0002", "applied"), 13: ("JOB-0002", "applied"), 14: ("JOB-0002", "applied"), 15: ("JOB-0002", "rejected"),
}
STAGE_PATH = ["applied", "screened", "interview", "offer", "joined"]


def _resume(name, city, years, title, company, skills, edu, ctc, notice, email, phone) -> str:
    return (f"{name}\n{title} at {company}\nLocation: {city} | {email} | +91 {phone[:5]} {phone[5:]}\n\n"
            f"Summary\n{years} years of experience as a {title}. Skilled in {', '.join(skills)}. "
            f"Delivered projects end to end, worked with cross-functional teams and mentored colleagues.\n\n"
            f"Skills\n{', '.join(skills)}\n\nEducation\n{edu}\n\nNotice period: {notice} days\nExpected CTC: {ctc / 100000:g} LPA\n")


def seed_recruitment_demo(db: Session) -> None:
    """Jobs, vendors, candidates, pipeline, interviews, feedback and offers. Idempotent (keyed on JOB-0001)."""
    from datetime import datetime, time as dtime, timezone
    from zoneinfo import ZoneInfo

    from app.core.config import settings
    from app.models.recruitment import OfferStatus
    from app.services import approval_engine as approvals
    from app.services.recruitment import scoring  # noqa: F401  (also registers approval hooks)

    if db.scalar(select(Job.id).where(Job.code == "JOB-0001")):
        print("Recruitment demo data already present - skipping.")
        return
    users = {u.email: u for u in db.scalars(select(User))}
    hr, manager, admin = users.get("hr@example.com"), users.get("manager@example.com"), users.get("admin@example.com")
    if not (hr and manager and admin):
        print("Demo users missing - skipping recruitment demo data.")
        return
    leads = [u for u in users.values() if u.role == Role.MANAGER and u.id != manager.id]
    depts = {d.code: d for d in db.scalars(select(Department))}
    rng = random.Random(7)

    vendors = []
    for name, site, fee, notes, contacts in DEMO_VENDORS:
        v = Vendor(name=name, website=site, fee_percent=fee, notes=notes, email=f"contact@{site.split('//')[1]}")
        v.contacts = [VendorContact(name=c[0], email=c[1], phone=c[2], title=c[3]) for c in contacts]
        db.add(v)
        vendors.append(v)
    db.flush()
    db.add(VendorNote(vendor_id=vendors[0].id, author_id=hr.id, body="Agreed 8.33% fee for IT roles; invoices raised after 30 days of joining."))
    db.add(VendorNote(vendor_id=vendors[1].id, author_id=hr.id, body="Shared the payroll executive JD. Expect 5 profiles by Friday."))

    jobs = {}
    for spec in DEMO_JOBS:
        spec = dict(spec)
        status, dept = spec.pop("status"), spec.pop("dept")
        creator = manager if spec["code"] in ("JOB-0001", "JOB-0003") else hr
        job = Job(**spec, department_id=depts[dept].id, status="draft", created_by_id=creator.id,
                  hiring_manager_id=manager.id if dept in ("ENG", "HR") else hr.id)
        db.add(job)
        db.flush()
        if status in ("open", "pending"):
            req = approvals.submit(db, "requisition", requester=creator, entity_type="job", entity_id=job.id,
                                   title=f"Requisition {job.code}: {job.title}", payload={"job": job.title, "openings": job.openings})
            job.approval_request_id = req.id
            job.status = "pending_approval"
            if status == "open":
                approver_hr = hr if creator.id != hr.id else admin
                approvals.approve(db, req.id, approver_hr, "Budget available")
                if req.status == "pending":
                    approvals.approve(db, req.id, admin, "Approved")
        jobs[job.code] = job
    db.flush()
    for job, members in ((jobs["JOB-0001"], [(manager, "Hiring manager", "Free Tue/Thu afternoons"), (hr, "HR", "Any weekday 10am-1pm")]
                          + [(leads[0], "Technical", "Mornings only")] if leads else []),
                         (jobs["JOB-0002"], [(hr, "HR", "Any weekday"), (admin, "Finance head", "Wed/Fri")])):
        for user, role_, notes in members:
            db.add(JobPanelMember(job_id=job.id, user_id=user.id, panel_role=role_, availability_notes=notes))

    cands = []
    for i, (name, city, years, title, company, skills, edu, ctc, notice, source, vendor_idx) in enumerate(DEMO_CANDIDATES):
        email = f"{name.lower().replace(' ', '.')}@example.com"
        phone = f"9{rng.randint(100000000, 999999999)}"
        c = Candidate(full_name=name, email=email, phone=phone, location=city, current_title=title, current_company=company,
                      total_experience=years, skills=skills, education=[edu], expected_salary=ctc, current_salary=int(ctc * 0.8),
                      notice_period_days=notice, source=source,
                      source_detail={"job_portal": rng.choice(["Naukri", "LinkedIn", "Indeed"]), "referral": "Employee referral"}.get(source),
                      vendor_id=vendors[vendor_idx].id if vendor_idx is not None else None, created_by_id=hr.id,
                      resume_text=_resume(name, city, years, title, company, skills, edu, ctc, notice, email, phone))
        db.add(c)
        cands.append(c)
    db.flush()

    dictionary = [(s.name, s.aliases or []) for s in db.scalars(select(SkillDictionary))]
    tz = ZoneInfo(settings.interview_timezone)
    today = datetime.now(tz).date()

    def at(days: int, hour: int) -> datetime:
        d = today + timedelta(days=days)
        while d.weekday() >= 5:
            d += timedelta(days=1 if days >= 0 else -1)
        return datetime.combine(d, dtime(hour, 0), tz).astimezone(timezone.utc)

    apps = {}
    for idx, (code, final) in DEMO_PIPELINE.items():
        job, cand = jobs[code], cands[idx]
        app = Application(job_id=job.id, candidate_id=cand.id, stage="applied")
        db.add(app)
        db.flush()
        db.add(ApplicationStageHistory(application_id=app.id, from_stage=None, to_stage="applied", changed_by_id=hr.id, note="Added to pipeline"))
        path = STAGE_PATH[:STAGE_PATH.index(final) + 1] if final != "rejected" else ["applied", "screened", "rejected"]
        for prev, nxt in zip(path, path[1:]):
            db.add(ApplicationStageHistory(application_id=app.id, from_stage=prev, to_stage=nxt, changed_by_id=hr.id,
                                           note="Reason: Skills don't match the role" if nxt == "rejected" else None))
        app.stage = final
        app.shortlisted = final not in ("applied",)
        if final == "rejected":
            app.rejection_reason = "Skills don't match the role"
        apps[idx] = app
    db.flush()
    for code in ("JOB-0001", "JOB-0002"):
        job_apps = [a for a in apps.values() if a.job_id == jobs[code].id]
        results = scoring.score_candidates(jobs[code], [a.candidate for a in job_apps], dictionary)
        for a in job_apps:
            a.score, a.score_details, a.scored_at = results[a.candidate_id].score, results[a.candidate_id].details, datetime.now(timezone.utc)

    # Interviews: past (with feedback) and upcoming
    def interview(app, round_name, start, panel, status="scheduled", mode="video"):
        iv = Interview(application_id=app.id, round_name=round_name, starts_at=start, ends_at=start + timedelta(hours=1),
                       mode=mode, location="https://meet.example.com/hrms-" + str(app.id) if mode == "video" else "Pune Office, Room 2",
                       status=status, organizer_id=hr.id, ics_uid=f"demo-{app.id}-{round_name.replace(' ', '')}@hrms")
        iv.panelists = [InterviewPanelist(user_id=u.id) for u in panel]
        db.add(iv)
        db.flush()
        return iv

    for idx in (0, 5):  # offer + joined candidates had two rounds
        iv1 = interview(apps[idx], "Technical 1", at(-12 if idx == 5 else -6, 11), [manager], "completed")
        db.add(InterviewFeedback(interview_id=iv1.id, reviewer_id=manager.id, ratings={"technical": 5, "communication": 4, "problem_solving": 5, "culture_fit": 4},
                                 overall=4.5, recommendation="strong_yes", comments="Strong Django and API design. Clear communicator."))
        iv2 = interview(apps[idx], "HR round", at(-10 if idx == 5 else -4, 15), [hr], "completed", "in_person")
        db.add(InterviewFeedback(interview_id=iv2.id, reviewer_id=hr.id, ratings={"communication": 4, "culture_fit": 5},
                                 overall=4.5, recommendation="yes", comments="Good culture fit; 60-day notice, can negotiate."))
    iv = interview(apps[1], "Technical 1", at(-2, 12), [manager] + leads[:1], "completed")
    db.add(InterviewFeedback(interview_id=iv.id, reviewer_id=manager.id, ratings={"technical": 4, "communication": 4, "problem_solving": 3, "culture_fit": 4},
                             overall=3.75, recommendation="yes", comments="Solid FastAPI skills; needs to grow on system design."))
    interview(apps[1], "Technical 2", at(2, 11), [manager])
    interview(apps[7], "Technical 1", at(3, 15), [manager] + leads[:1])
    interview(apps[10], "Payroll assessment", at(1, 10), [hr], mode="in_person")

    # Offers: joined candidate accepted; offer-stage candidate awaiting approval
    joined = apps[5]
    db.add(Offer(application_id=joined.id, designation="Senior Python Developer", annual_ctc=3_000_000,
                 joining_date=today - timedelta(days=3), body=offer_svc.DEFAULT_TEMPLATE, status=OfferStatus.ACCEPTED,
                 created_by_id=hr.id, sent_at=datetime.now(timezone.utc) - timedelta(days=9),
                 responded_at=datetime.now(timezone.utc) - timedelta(days=8)))
    # Payroll Executive accepted and joins next week: ready to be marked "Joined" (starts onboarding)
    db.add(Offer(application_id=apps[11].id, designation="Payroll Executive", annual_ctc=600_000,
                 joining_date=today + timedelta(days=7), body=offer_svc.DEFAULT_TEMPLATE, status=OfferStatus.ACCEPTED,
                 created_by_id=hr.id, sent_at=datetime.now(timezone.utc) - timedelta(days=4),
                 responded_at=datetime.now(timezone.utc) - timedelta(days=2)))
    pending = Offer(application_id=apps[0].id, designation="Senior Python Developer", annual_ctc=2_500_000,
                    joining_date=today + timedelta(days=45), expires_on=today + timedelta(days=10), body=offer_svc.DEFAULT_TEMPLATE,
                    status=OfferStatus.DRAFT, created_by_id=hr.id)
    db.add(pending)
    db.flush()
    req = approvals.submit(db, "offer_approval", requester=hr, entity_type="offer", entity_id=pending.id,
                           title=f"Offer: {cands[0].full_name} - Senior Python Developer",
                           payload={"candidate": cands[0].full_name, "designation": "Senior Python Developer", "annual_ctc": "INR 25,00,000"},
                           approver_context={"hiring_manager": jobs["JOB-0001"].hiring_manager_id})
    pending.approval_request_id = req.id
    pending.status = OfferStatus.PENDING_APPROVAL
    db.add(CommunicationLog(candidate_id=cands[1].id, application_id=apps[1].id, kind="status_update", sent_by_id=hr.id,
                            subject="Update on your application for Senior Python Developer",
                            body="Dear Ananya,\n\nYour application has moved to the Interview stage..."))
    db.flush()
    print(f"Seeded recruitment demo: {len(jobs)} jobs, {len(cands)} candidates, {len(apps)} applications, {len(vendors)} vendors.")


def _demo_pdf(lines: list[str]) -> bytes:
    from fpdf import FPDF

    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    for line in lines:
        pdf.cell(0, 8, line, new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


def seed_onboarding_demo(db: Session) -> None:
    """Three joiners at different steps + induction sessions. Idempotent (skips if any joiner exists)."""
    import io
    from datetime import datetime, time as dtime, timezone

    from app.models import InductionAttendance, InductionSession, Onboarding, TaskCategory
    from app.services.onboarding import verification, workflow

    if db.scalar(select(Onboarding.id).limit(1)):
        print("Onboarding demo data already present - skipping.")
        return
    users = {u.email: u for u in db.scalars(select(User))}
    hr, manager = users.get("hr@example.com"), users.get("manager@example.com")
    if not (hr and manager):
        print("Demo users missing - skipping onboarding demo data.")
        return
    today = date.today()
    depts = {d.code: d for d in db.scalars(select(Department))}
    projects = {p.code: p for p in db.scalars(select(Project))}
    sites = {s.code: s for s in db.scalars(select(Site))}

    def aadhaar(base: str) -> str:
        return base + verification.verhoeff_check_digit(base)

    def add_doc(onb, doc_type, lines, status="verified"):
        doc = workflow.add_document(db, onb, stream=io.BytesIO(_demo_pdf(lines)), filename=f"{doc_type}.pdf", doc_type=doc_type, actor=hr)
        if status != "pending":
            workflow.review_document(doc, status, None if status == "verified" else "Unclear scan - please re-upload", hr)
        return doc

    def id_docs(onb, name, dob, aad, pan, statuses=("verified", "verified", "verified")):
        add_doc(onb, "aadhaar", ["Government of India", name, f"DOB: {dob.strftime('%d/%m/%Y')}", f"{aad[:4]} {aad[4:8]} {aad[8:]}"], statuses[0])
        add_doc(onb, "pan", ["INCOME TAX DEPARTMENT", name.upper(), "Permanent Account Number", pan, dob.strftime("%d/%m/%Y")], statuses[1])
        add_doc(onb, "education_certificate", ["This is to certify that", name, "has been awarded the degree of Bachelor of Commerce"], statuses[2])

    def finish_tasks(onb, category, count=None):
        items = [t for t in onb.tasks if t.category == category][:count]
        for t in items:
            t.status, t.done_by_id, t.done_at = "done", hr.id, datetime.now(timezone.utc)
            if "email" in t.title.lower():
                t.notes = "Mailbox created"
            if "laptop" in t.title.lower():
                t.notes = "Asset tag LT-2041"

    # 1. Kavya Nair - joined through Recruitment; documents being verified
    kavya = None
    joined_app = db.scalar(select(Application).join(Candidate).where(Candidate.full_name == "Kavya Nair", Application.stage == "joined"))
    if joined_app:
        kavya = workflow.create_from_application(db, joined_app, hr)
        kavya.date_of_birth, kavya.gender = date(1994, 3, 14), "female"
        kavya.aadhaar_number, kavya.pan_number = aadhaar("23456789012"), "ABCPN1234K"
        kavya.technical_lead_id = manager.id
        db.flush()
        id_docs(kavya, "Kavya Nair", kavya.date_of_birth, kavya.aadhaar_number, kavya.pan_number, ("verified", "pending", "pending"))
        finish_tasks(kavya, TaskCategory.TECHNICAL, 2)

    # 2. Arjun Menon - direct hire; employee record created, IT in progress
    arjun = workflow.create_joiner(db, {"full_name": "Arjun Menon", "email": "arjun.menon@example.com", "phone": "9820012345",
                                        "date_of_birth": date(1992, 7, 2), "gender": "male", "designation": "Accountant",
                                        "department_id": depts["FIN"].id, "joining_date": today - timedelta(days=2),
                                        "annual_ctc": "900000", "aadhaar_number": aadhaar("34567890123"), "pan_number": "BCDPM2345L",
                                        "requires_experience_letter": False, "technical_lead_id": manager.id}, hr)
    id_docs(arjun, "Arjun Menon", arjun.date_of_birth, arjun.aadhaar_number, arjun.pan_number)
    finish_tasks(arjun, TaskCategory.TECHNICAL)
    arjun.tech_result, arjun.tech_remarks, arjun.tech_reviewed_at = "passed", "Good Tally and GST knowledge.", datetime.now(timezone.utc)
    finish_tasks(arjun, TaskCategory.IT, 2)
    workflow.create_employee_record(db, arjun, {"first_name": "Arjun", "last_name": "Menon", "email": "arjun.menon@example.com",
                                                "phone": "9820012345", "date_of_birth": arjun.date_of_birth, "gender": "male",
                                                "department_id": depts["FIN"].id, "joining_date": arjun.joining_date,
                                                "designation_id": workflow.designation_id_for(db, "Accountant")}, hr, create_login=False)

    # 3. Fatima Shaikh - completed onboarding
    fatima = workflow.create_joiner(db, {"full_name": "Fatima Shaikh", "email": "fatima.shaikh@example.com", "phone": "9833012345",
                                         "date_of_birth": date(1996, 11, 21), "gender": "female", "designation": "Support Associate",
                                         "department_id": depts["SUP"].id, "joining_date": today - timedelta(days=20),
                                         "annual_ctc": "420000", "aadhaar_number": aadhaar("45678901234"), "pan_number": "CDEPS3456M",
                                         "requires_experience_letter": False}, hr)
    id_docs(fatima, "Fatima Shaikh", fatima.date_of_birth, fatima.aadhaar_number, fatima.pan_number)
    finish_tasks(fatima, TaskCategory.TECHNICAL)
    finish_tasks(fatima, TaskCategory.IT)
    fatima.tech_result, fatima.tech_reviewed_at = "passed", datetime.now(timezone.utc)
    workflow.create_employee_record(db, fatima, {"first_name": "Fatima", "last_name": "Shaikh", "email": "fatima.shaikh@example.com",
                                                 "department_id": depts["SUP"].id, "joining_date": fatima.joining_date,
                                                 "designation_id": workflow.designation_id_for(db, "Support Associate"),
                                                 "project_id": projects["NOV"].id, "site_id": sites["AMD"].id,
                                                 "manager_id": manager.employee_id}, hr, create_login=False)

    # Induction sessions: one past (attended), one upcoming
    def session(title, days, hour, joiners, attended):
        start = datetime.combine(today + timedelta(days=days), dtime(hour, 0)).astimezone(timezone.utc)
        s = InductionSession(title=title, description=f"{title} for new joiners.", starts_at=start, ends_at=start + timedelta(hours=2),
                             location="Mumbai HQ, Training room 1", facilitator_id=hr.id, ics_uid=f"demo-induction-{days}@hrms",
                             created_by_id=hr.id)
        s.attendance = [InductionAttendance(onboarding_id=o.id, attended=attended, marked_at=datetime.now(timezone.utc) if attended else None,
                                            marked_by_id=hr.id if attended else None) for o in joiners]
        db.add(s)

    session("Welcome to the company & HR policies", -15, 10, [fatima], True)
    session("IT security & tools", 3, 11, [arjun] + ([kavya] if kavya else []), None)
    db.flush()
    db.refresh(fatima)
    workflow.complete(db, fatima, hr)
    db.flush()
    print("Seeded onboarding demo: 3 joiners, 2 induction sessions.")


LEAVE_TYPES = [  # code, name, quota, accrual, carry forward, paid, half day
    ("CL", "Casual leave", 8, "yearly", 0, True, True), ("SL", "Sick leave", 8, "yearly", 0, True, True),
    ("EL", "Earned leave", 18, "monthly", 30, True, False), ("LOP", "Leave without pay", 0, "yearly", 0, False, True),
]


def seed_payroll_reference(db: Session) -> None:
    """Statutory defaults, leave types and the default shift (safe for production)."""
    from datetime import time as dtime

    from app.models import LeaveType, Shift
    from app.services.payroll import statutory

    statutory.seed_defaults(db)
    for code, name, quota, accrual, cf, paid, half in LEAVE_TYPES:
        if not db.scalar(select(LeaveType.id).where(LeaveType.code == code)):
            db.add(LeaveType(code=code, name=name, annual_quota=quota, accrual=accrual, carry_forward_max=cf, paid=paid, allow_half_day=half))
    if not db.scalar(select(Shift.id).limit(1)):
        db.add(Shift(name="General", code="GEN", start_time=dtime(9, 30), end_time=dtime(18, 30), grace_minutes=10,
                     half_day_minutes=240, weekly_offs=[6], is_default=True))
        db.add(Shift(name="Early", code="EARLY", start_time=dtime(7, 0), end_time=dtime(16, 0), grace_minutes=10,
                     half_day_minutes=240, weekly_offs=[6]))
    db.flush()


def seed_payroll_demo(db: Session) -> None:
    """Profiles, holidays, 3+ months of attendance, leave, overtime, claims and 3 payroll runs. Idempotent."""
    from datetime import datetime, timezone

    from app.models import (
        AttendanceDay, Claim, Holiday, LeaveRequest, LeaveType, OvertimeEntry, PayProfile, PayrollRun, Punch, Shift, ShiftAssignment,
    )
    from app.services import approval_engine as approvals
    from app.services.payroll import leave as leave_svc
    from app.services.payroll import payroll as pay_svc
    from app.services.payroll.attendance import evaluate_day

    if db.scalar(select(PayrollRun.id).limit(1)):
        print("Payroll demo data already present - skipping.")
        return
    users = {u.email: u for u in db.scalars(select(User))}
    hr, admin = users.get("hr@example.com"), users.get("admin@example.com")
    emp_user, mgr_user = users.get("employee@example.com"), users.get("manager@example.com")
    if not (hr and admin and emp_user and mgr_user):
        print("Demo users missing - skipping payroll demo data.")
        return
    rng = random.Random(11)
    today = date.today()

    # Low-wage staff (ESIC applies to gross <= 21,000/month) at the Ahmedabad plant (Gujarat PT)
    sites = {s.code: s for s in db.scalars(select(Site))}
    depts = {d.code: d for d in db.scalars(select(Department))}
    desig = {d.code: d for d in db.scalars(select(Designation))}
    for i, (first, last, ctc) in enumerate([("Ramesh", "Parmar", 192_000), ("Geeta", "Solanki", 216_000), ("Mahesh", "Vaghela", 240_000)]):
        code = f"EMP{101 + i:04d}"
        if not db.scalar(select(Employee.id).where(Employee.employee_code == code)):
            db.add(Employee(employee_code=code, first_name=first, last_name=last, email=f"{first.lower()}.{last.lower()}@example.com",
                            department_id=depts["OPS"].id, designation_id=desig["OPE"].id, site_id=sites["AMD"].id,
                            joining_date=today - timedelta(days=400 + i * 30), status=EmployeeStatus.ACTIVE, salary_structure=_salary(ctc)))
    db.flush()
    emps = [e for e in db.scalars(select(Employee).where(Employee.status != EmployeeStatus.EXITED).order_by(Employee.employee_code))]
    for n, e in enumerate(emps):
        if not db.scalar(select(PayProfile.id).where(PayProfile.employee_id == e.id)):
            db.add(PayProfile(employee_id=e.id, uan=f"10{n + 1:010d}" if n % 25 != 24 else None,  # a few without UAN -> ECR warning
                              esic_number=f"31{n + 1:08d}" if e.employee_code.startswith("EMP01") else None, biometric_id=str(1000 + n)))
    early = db.scalar(select(Shift).where(Shift.code == "EARLY"))
    for e in emps:
        if e.site and e.site.code == "AMD":
            db.add(ShiftAssignment(employee_id=e.id, shift_id=early.id, start_date=today - timedelta(days=365)))
    for y in (today.year - 1, today.year):
        for m, d, name in [(1, 26, "Republic Day"), (3, 14, "Holi"), (5, 1, "Maharashtra / Gujarat Day"), (8, 15, "Independence Day"),
                           (10, 2, "Gandhi Jayanti"), (10, 20, "Diwali"), (10, 21, "Diwali (Padwa)"), (12, 25, "Christmas")]:
            if not db.scalar(select(Holiday.id).where(Holiday.day == date(y, m, d))):
                db.add(Holiday(day=date(y, m, d), name=name))
    db.flush()

    # Attendance from the first day of the month three months ago until yesterday
    first_month = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    first_month = (first_month - timedelta(days=1)).replace(day=1)
    first_month = (first_month - timedelta(days=1)).replace(day=1)
    start, end = first_month, today - timedelta(days=1)
    holidays = {h.day: h.name for h in db.scalars(select(Holiday))}
    shifts = {e.id: (early if e.site and e.site.code == "AMD" else db.scalar(select(Shift).where(Shift.is_default.is_(True)))) for e in emps}
    erratic = emps[7] if len(emps) > 7 else None  # one unusual pattern for the anomaly detector

    # Leave (created below): nobody punches in on a day of approved leave
    asha = db.get(Employee, emp_user.employee_id)
    def next_workday(dd):
        while dd.weekday() >= 5:
            dd += timedelta(days=1)
        return dd
    leave_plan = [(asha, "CL", next_workday(first_month + timedelta(days=40)), 2, "approved", "Personal work", emp_user),
                  (asha, "SL", next_workday(today + timedelta(days=12)), 1, "pending", "Doctor's appointment", emp_user),
                  *((e, ["CL", "SL", "EL", "LOP", "CL", "EL"][k], next_workday(first_month + timedelta(days=8 + k * 9)), 1 + k % 3, "approved",
                     "Personal work", None) for k, e in enumerate(emps[10:16]))]
    on_leave = {(e.id, s + timedelta(days=i)) for e, _, s, n, status, _, _ in leave_plan if status == "approved" for i in range(n)}

    # Attendance from device punches (kept, so processing the attendance again gives the same days)
    rows, ot, punch_rows = [], [], []
    d = start
    while d <= end:
        for e in emps:
            if d < e.joining_date:
                continue
            sh = shifts[e.id]
            working = d.weekday() not in sh.weekly_offs and d not in holidays
            punches = []
            if working:
                r = rng.random()
                bad = e is erratic
                if r < (0.12 if bad else 0.015):
                    punches = []  # absent
                else:
                    late = rng.randint(25, 95) if (bad and rng.random() < 0.5) or rng.random() < 0.05 else rng.randint(-15, 8)
                    t_in = datetime.combine(d, sh.start_time) + timedelta(minutes=late)
                    stay = 9 * 60 + rng.randint(-20, 40) + (rng.choice([0, 0, 0, 0, 0, 0, 0, 0, 90, 120]) if not bad else 0)
                    punches = [t_in] if rng.random() < (0.08 if bad else 0.01) else [t_in, t_in + timedelta(minutes=stay)]
            if (e.id, d) in on_leave:
                punches = []
            punch_rows += [{"employee_id": e.id, "punched_at": p, "source": "device"} for p in punches]
            r = evaluate_day(sh, d, punches, holiday=holidays.get(d), leave=None)
            if r["ot_minutes"] >= 60 and d >= end - timedelta(days=40):
                ot.append(OvertimeEntry(employee_id=e.id, day=d, minutes=r["ot_minutes"], reason="Month-end closing",
                                        status="approved" if d < today.replace(day=1) else "pending",
                                        decided_by_id=mgr_user.id if d < today.replace(day=1) else None,
                                        decided_at=datetime.now(timezone.utc) if d < today.replace(day=1) else None))
            r.pop("ot_minutes")
            rows.append(AttendanceDay(employee_id=e.id, day=d, **r))
        d += timedelta(days=1)
    db.add_all(rows)
    db.add_all(ot)
    db.execute(insert(Punch), punch_rows)
    db.flush()

    # Leave: approved through the workflow for the demo employee; others approved directly
    types = {t.code: t for t in db.scalars(select(LeaveType))}
    def leave(e, code, s, days, status="approved", reason="Personal work", user=None):
        lt = types[code]
        end_d = s + timedelta(days=days - 1)
        n = leave_svc.working_days(db, e.id, s, end_d)
        if n <= 0:
            return
        req = LeaveRequest(employee_id=e.id, leave_type_id=lt.id, start_date=s, end_date=end_d, days=n, reason=reason, status="pending",
                           requested_by_id=(user or hr).id)
        db.add(req)
        db.flush()
        if user is not None:
            ar = approvals.submit(db, "leave_request", requester=user, entity_type="leave", entity_id=req.id,
                                  title=f"{lt.name}: {e.full_name}, {s.strftime('%d %b')} ({n:g} days)",
                                  payload={"employee": e.full_name, "leave_type": lt.name, "from": s.isoformat(), "to": end_d.isoformat(), "days": n})
            req.approval_request_id = ar.id
            if status == "approved":
                approvals.approve(db, ar.id, mgr_user, "Approved - enjoy!")
        elif status == "approved":
            leave_svc.mark_approved(db, req)
    for e, code, s, n, status, reason, who in leave_plan:
        leave(e, code, s, n, status=status, reason=reason, user=who)
    db.flush()

    # Claims
    demo_claims = [(asha, "reimbursement", "internet", 999, today - timedelta(days=50), "approved"),
                   (asha, "reimbursement", "medical", 1100, today - timedelta(days=20), "approved"),
                   (emps[3], "reimbursement", "fuel", 2400, today - timedelta(days=35), "approved"),
                   (emps[5], "reimbursement", "meals", 650, today - timedelta(days=6), "pending")]
    for e, kind, cat, amt, bd, status in demo_claims:
        db.add(Claim(employee_id=e.id, kind=kind, category=cat, bill_date=bd, amount_claimed=amt, amount_eligible=amt,
                     amount_approved=amt if status == "approved" else None, calculation={"notes": [], "flags": []}, ocr={"method": "none"},
                     status=status, requested_by_id=hr.id, description=f"{cat.title()} bill"))
    trip_end = next_workday(today - timedelta(days=25))
    db.add(Claim(employee_id=emps[2].id, kind="travel", category="travel", bill_date=trip_end, amount_claimed=9_500, amount_eligible=9_000,
                 amount_approved=9_000, status="approved", requested_by_id=hr.id, description="Client visit - Pune",
                 travel={"destination": "Pune", "from_date": (trip_end - timedelta(days=1)).isoformat(), "to_date": trip_end.isoformat(),
                         "city_tier": "B", "mode": "train", "fare": 1500, "lodging": 3000},
                 calculation={"days": 2, "nights": 1, "ta": 1500, "da": 2000, "lodging": 2500, "claimed": 6500, "eligible": 6000,
                              "notes": ["Lodging capped at ₹2,500 x 1 night(s)"], "flags": ["capped"]}))
    db.flush()

    # Payroll: two locked months and the last month as a draft (to review and lock)
    for back in (3, 2, 1):
        m = today.replace(day=1)
        for _ in range(back):
            m = (m - timedelta(days=1)).replace(day=1)
        run = PayrollRun(year=m.year, month=m.month, created_by_id=hr.id)
        db.add(run)
        db.flush()
        pay_svc.compute(db, run)
        if back > 1:
            pay_svc.review(db, run, hr)
            pay_svc.lock(db, run, hr)
            for c in run.challans:
                c.challan_number, c.paid_on = f"{c.kind.upper()}{m.year}{m.month:02d}{rng.randint(1000, 9999)}", c.due_date - timedelta(days=3)
    db.flush()
    print(f"Seeded payroll demo: {len(emps)} employees, {len(rows)} attendance days, 3 payroll runs.")


# Labelled grievance examples (text, category, priority) - the classifier's starting training set.
GRIEVANCE_EXAMPLES = [
    ("My team lead keeps making sexual jokes and comments about my appearance", "harassment", "high"),
    ("A colleague touched me inappropriately at the office party", "harassment", "high"),
    ("I am being bullied and insulted in front of the team every day", "harassment", "high"),
    ("Senior engineer sends threatening messages after work hours", "harassment", "high"),
    ("Repeated abusive language and shouting from a coworker in the meeting room", "harassment", "high"),
    ("Someone keeps following me to the parking lot and it scares me", "harassment", "high"),
    ("I was passed over for promotion because I am a woman", "discrimination", "high"),
    ("Manager makes remarks about my religion and caste", "discrimination", "high"),
    ("After I told HR I was pregnant my project was taken away", "discrimination", "high"),
    ("Colleagues from one region get better assignments, clear bias against others", "discrimination", "medium"),
    ("My disability needs are ignored when planning shifts", "discrimination", "medium"),
    ("Older employees are excluded from trainings because of age", "discrimination", "medium"),
    ("My salary for last month was credited short by five thousand", "compensation", "medium"),
    ("Overtime pay has not been paid for three months", "compensation", "medium"),
    ("Increment letter promised ten percent but payslip shows only five", "compensation", "medium"),
    ("Travel reimbursement pending for two months despite approval", "compensation", "medium"),
    ("Wrong PF deduction on my payslip", "compensation", "medium"),
    ("Bonus was not paid while others in my team received it", "compensation", "medium"),
    ("I have been working twelve hour days and weekends for a month", "workload", "medium"),
    ("Team is understaffed and deadlines are impossible, I am burning out", "workload", "medium"),
    ("My leave was denied three times due to project pressure", "workload", "medium"),
    ("Expected to answer calls late at night every day", "workload", "medium"),
    ("Two people resigned and their work was dumped on me", "workload", "medium"),
    ("Constant weekend deployments without compensatory off", "workload", "medium"),
    ("My manager micromanages every task and does not trust me", "manager_conflict", "medium"),
    ("Supervisor shows favouritism towards a few people in assignments", "manager_conflict", "medium"),
    ("Reporting manager takes credit for my work in reviews", "manager_conflict", "medium"),
    ("Boss refuses to discuss my career growth and ignores my emails", "manager_conflict", "low"),
    ("Disagreement with my team lead about rating; I want a fair review", "manager_conflict", "medium"),
    ("Manager publicly criticises me instead of giving feedback privately", "manager_conflict", "medium"),
    ("Exposed electrical wiring near the workstations is unsafe", "safety", "high"),
    ("Fire exit on the third floor is blocked with boxes", "safety", "high"),
    ("Workers at the plant are not given helmets and gloves", "safety", "high"),
    ("Chemical smell in the store room causing headaches", "safety", "high"),
    ("First aid kit is empty and nobody is trained", "safety", "medium"),
    ("Slippery floor near the canteen caused a fall yesterday, someone was injured", "safety", "high"),
    ("Air conditioning has not worked in our bay for two weeks", "facilities", "low"),
    ("Washroom on the second floor is not cleaned regularly", "facilities", "low"),
    ("Canteen food quality has dropped, please consider a new vendor", "facilities", "low"),
    ("Office wifi keeps disconnecting during client calls", "facilities", "low"),
    ("Not enough parking for two wheelers, we park on the road", "facilities", "low"),
    ("Cab drops for late shift are often delayed", "facilities", "medium"),
    ("The new attendance policy is unclear about grace time", "policy", "low"),
    ("Work from home policy is applied differently across teams", "policy", "medium"),
    ("Notice period rule changed without telling us", "policy", "medium"),
    ("Leave policy does not allow carrying forward earned leave", "policy", "low"),
    ("Dress code rule is not communicated to new joiners", "policy", "low"),
    ("Transfer policy to other sites is not transparent", "policy", "medium"),
    ("I want to suggest a better seating arrangement", "other", "low"),
    ("Request for a quiet room for focused work", "other", "low"),
    ("Small issue with my email signature template", "other", "low"),
    ("Would be nice to have more team outings", "other", "low"),
]

DEPT_SKILLS = {"ENG": ["Python", "Django", "SQL", "Docker", "REST APIs", "AWS", "React", "Kubernetes", "JavaScript", "Git"],
               "FIN": ["Excel", "Tally", "Payroll Processing", "GST", "TDS", "Accounting", "SAP"],
               "HR": ["Recruitment", "Employee Relations", "HR Policies", "MS Office", "Labour Law", "Onboarding"],
               "SUP": ["Customer Service", "Communication", "English", "Hindi", "CRM"],
               "SAL": ["Communication", "CRM", "English", "MS Office"],
               "OPS": ["MS Office", "Excel", "Communication"], "ADM": ["MS Office", "Communication"]}
KPIS = {"SE": [("Feature delivery on time", "90% of sprint commitments", 3), ("Code quality", "Fewer than 2 bugs per release", 2), ("Learning", "One certification", 1)],
        "SSE": [("Delivery and estimation", "95% on-time", 3), ("Design and reviews", "Reviews within 24 h", 2), ("Mentoring", "Coach 2 juniors", 1)],
        "TL": [("Team delivery", "Sprint goals met", 3), ("Team engagement", "Survey score 4+", 2), ("Hiring", "Close open roles", 1)],
        "EM": [("Programme delivery", "Milestones on time", 3), ("Attrition", "Below 10%", 2), ("Budget", "Within 5%", 1)],
        "ACC": [("Month-end close", "By day 5", 3), ("Accuracy", "No audit findings", 2), ("Compliance filings", "100% on time", 2)],
        "HRE": [("Time to hire", "Under 35 days", 2), ("Onboarding experience", "4+ rating", 2), ("HR operations accuracy", "Zero payroll errors", 1)],
        "HRM": [("Attrition", "Below 12%", 3), ("Engagement", "Survey 4+", 2), ("Policy roll-out", "On schedule", 1)],
        "SPA": [("Customer satisfaction", "CSAT 90%+", 3), ("First response time", "Under 2 h", 2), ("Quality audits", "95%+", 1)],
        "SLE": [("Revenue", "100% of target", 4), ("New accounts", "6 per quarter", 2)],
        "OPE": [("Process SLAs", "98% met", 3), ("Cost savings", "2% per year", 1)]}


def seed_grievance_examples(db: Session) -> None:
    """Training data for the grievance classifier (reference data: production needs it too)."""
    from app.models import GrievanceExample

    if not db.scalar(select(GrievanceExample.id).limit(1)):
        for text, cat, pri in GRIEVANCE_EXAMPLES:
            db.add(GrievanceExample(text=text, category=cat, priority=pri, source="seed"))
        db.flush()


def seed_relations_demo(db: Session) -> None:
    """Skills, plans, movements, billability, trainings, surveys, grievances, feedback, events, KPIs, appraisals,
    increments, cases and strategic records. Idempotent (skips if any appraisal cycle exists)."""
    from datetime import datetime, time as dtime, timezone

    from app.models import (
        Appraisal, AppraisalCycle, BillableStatus, EmployeeMovement, EmployeeSkill, EngagementEvent, ERCase, EventParticipant, Feedback,
        Grievance, HeadcountPlan, KpiDefinition, SkillRequirement, StrategicItem, StrategicNote, Survey, SurveyQuestion,
        SurveyResponse, Training, TrainingNomination,
    )
    from app.services import approval_engine as approvals
    from app.services import relations as rel

    seed_grievance_examples(db)
    if db.scalar(select(AppraisalCycle.id).limit(1)):
        print("Workforce & relations demo data already present - skipping.")
        return
    users = {u.email: u for u in db.scalars(select(User))}
    hr, admin, mgr_user, emp_user = (users.get(k) for k in ("hr@example.com", "admin@example.com", "manager@example.com", "employee@example.com"))
    if not (hr and admin and mgr_user and emp_user):
        print("Demo users missing - skipping workforce & relations demo data.")
        return
    rng = random.Random(23)
    today = date.today()
    emps = [e for e in db.scalars(select(Employee).where(Employee.status != EmployeeStatus.EXITED).order_by(Employee.employee_code))]
    skills = {s.name: s for s in db.scalars(select(SkillDictionary))}
    depts = {d.code: d for d in db.scalars(select(Department))}
    projects = {p.code: p for p in db.scalars(select(Project))}
    sites = list(db.scalars(select(Site)))

    # 4.2 skills matrix
    for e in emps:
        pool = [s for s in DEPT_SKILLS.get(e.department.code if e.department else "ADM", []) if s in skills]
        for name in rng.sample(pool, k=min(len(pool), rng.randint(3, 6))):
            db.add(EmployeeSkill(employee_id=e.id, skill_id=skills[name].id, level=rng.choices([1, 2, 3, 4, 5], [1, 3, 4, 3, 1])[0], assessed_by_id=hr.id))
    # 4.9 requirements
    for dept, name, lvl, need in [("ENG", "Python", 3, 8), ("ENG", "Docker", 3, 5), ("ENG", "AWS", 4, 3), ("ENG", "Kubernetes", 3, 3),
                                  ("FIN", "Excel", 3, 4), ("FIN", "GST", 3, 2), ("SUP", "Customer Service", 3, 4), ("HR", "Labour Law", 3, 2)]:
        if name in skills and dept in depts:
            db.add(SkillRequirement(department_id=depts[dept].id, skill_id=skills[name].id, min_level=lvl, needed=need))
    # 4.1 headcount plans
    actual = {}
    for e in emps:
        if e.department_id:
            actual[e.department_id] = actual.get(e.department_id, 0) + 1
    for d in depts.values():
        db.add(HeadcountPlan(year=today.year, department_id=d.id, planned=actual.get(d.id, 0) + rng.choice([-1, 0, 1, 2, 3, 4]),
                             note="Annual operating plan"))
    if "ENG" in depts and "PHX" in projects:
        db.add(HeadcountPlan(year=today.year, department_id=depts["ENG"].id, project_id=projects["PHX"].id, planned=6, note="Phoenix phase 2"))
    # 4.5 movement history (records the moves that led to the current site/project)
    for e in rng.sample(emps, 6):
        other = rng.choice([s for s in sites if s.id != e.site_id] or sites)
        db.add(EmployeeMovement(employee_id=e.id, from_site_id=other.id, to_site_id=e.site_id, from_project_id=e.project_id, to_project_id=e.project_id,
                                effective_date=today - timedelta(days=rng.randint(30, 300)), reason="Business requirement", created_by_id=hr.id))
    # 4.7 billability for engineering
    for e in emps:
        if e.department and e.department.code == "ENG":
            st = rng.choices(["billable", "bench", "non_billable"], [6, 2, 1])[0]
            proj = projects.get(rng.choice(["PHX", "ATL", "NOV"])) if st == "billable" else None
            db.add(BillableStatus(employee_id=e.id, status=st, project_id=proj.id if proj else None,
                                  start_date=today - timedelta(days=rng.randint(5, 120)), note=""))
    # 4.8 / 4.10 trainings
    eng = [e for e in emps if e.department and e.department.code == "ENG"]
    def training(title, days, skill, trainees, status, scored):
        start = datetime.combine(today + timedelta(days=days), dtime(10, 0)).astimezone(timezone.utc)
        t = Training(title=title, description=f"{title} for the team.", trainer="Internal academy", skill_id=skills[skill].id if skill in skills else None,
                     starts_at=start, ends_at=start + timedelta(hours=6), location="Pune Office, Training room", capacity=15, status=status, created_by_id=hr.id)
        for e in trainees:
            n = TrainingNomination(employee_id=e.id, nominated_by_id=hr.id, status="nominated")
            if scored:
                n.status = rng.choices(["attended", "absent"], [9, 1])[0]
                if n.status == "attended":
                    n.pre_score = rng.randint(35, 65)
                    n.post_score = min(100, n.pre_score + rng.randint(-5, 30))
                    n.feedback_rating = rng.randint(3, 5)
                    n.feedback_comment = rng.choice(["Very practical", "Good examples", "Too fast in places", "Useful labs"])
            t.nominations.append(n)
        db.add(t)
    training("Docker & Kubernetes fundamentals", -40, "Kubernetes", eng[:10], "completed", True)
    training("AWS cloud practitioner bootcamp", -12, "AWS", eng[5:13], "completed", True)
    training("Advanced SQL for analysts", 9, "SQL", eng[:6], "planned", False)
    db.flush()

    # 6.1 surveys
    pulse = Survey(title="Quarterly engagement pulse", description="Five questions, two minutes.", anonymous=True, status="closed", created_by_id=hr.id,
                   closes_on=today - timedelta(days=20))
    qs = [("I would recommend this company as a great place to work", "rating", []), ("I have the tools I need to do my job well", "rating", []),
          ("How do you mostly work?", "choice", ["Office", "Hybrid", "Remote"]), ("What one thing should we improve?", "text", [])]
    for i, (text, kind, opts) in enumerate(qs):
        pulse.questions.append(SurveyQuestion(position=i, text=text, kind=kind, options=opts, required=kind != "text"))
    db.add(pulse)
    db.flush()
    comments = ["Workload is too high and deadlines are unrealistic", "Great team and supportive manager", "Better laptops please, mine is very slow",
                "Love the flexible work from home policy", "Career growth is unclear, need more trainings", "Canteen food could be better",
                "Salary hikes are not competitive", "Managers listen and recognise good work", "Too many meetings, not enough focus time",
                "Training programmes are excellent", "Workload is heavy during month end", "Need clearer career growth paths",
                "Supportive manager and friendly colleagues", "Laptops are slow and old", "The work from home policy is fair"]
    for n, u in enumerate([x for x in users.values() if x.employee_id][:6] + emps[:24]):
        uid = u.id if isinstance(u, User) else 10_000 + u.id
        emp = db.get(Employee, u.employee_id) if isinstance(u, User) else u
        text = comments[n % len(comments)]
        db.add(SurveyResponse(survey_id=pulse.id, respondent_key=rel.private_key("survey", uid, pulse.id), department_id=emp.department_id if emp else None,
                              answers={str(pulse.questions[0].id): rng.choice([3, 4, 4, 5, 2]), str(pulse.questions[1].id): rng.choice([3, 4, 2, 5]),
                                       str(pulse.questions[2].id): rng.choice(["Office", "Hybrid", "Hybrid", "Remote"]), str(pulse.questions[3].id): text},
                              sentiment={str(pulse.questions[3].id): rel.sentiment(text)}))
    hybrid = Survey(title="Hybrid work survey", description="Tell us how hybrid work is going.", anonymous=True, status="open", created_by_id=hr.id,
                    closes_on=today + timedelta(days=14))
    for i, (text, kind, opts) in enumerate([("How many days a week do you prefer in the office?", "choice", ["0", "1-2", "3-4", "5"]),
                                            ("Hybrid work helps me be productive", "rating", []), ("Any suggestions?", "text", [])]):
        hybrid.questions.append(SurveyQuestion(position=i, text=text, kind=kind, options=opts, required=kind != "text"))
    db.add(hybrid)

    # 6.3 grievances (classified like real submissions)
    asha = db.get(Employee, emp_user.employee_id)
    for who, anon, subject, desc, status in [
        (emp_user, False, "Overtime not paid", "My overtime pay for October has not been credited even though it was approved.", "in_progress"),
        (emp_user, True, "Inappropriate comments", "A senior colleague makes inappropriate comments about women in meetings. It makes me uncomfortable.", "open"),
        (mgr_user, False, "AC not working", "The air conditioning in the east bay has not worked for a week.", "resolved"),
        (hr, True, "Blocked fire exit", "The fire exit near the store room is blocked with boxes. This is unsafe.", "open"),
        (emp_user, False, "Unclear WFH policy", "The work from home policy is applied differently in each team.", "open")]:
        c = rel.classify_grievance(db, f"{subject}. {desc}")
        n = (db.scalar(select(func.count()).select_from(Grievance)) or 0) + 1
        g = Grievance(reference=f"GRV-{n:04d}", employee_id=None if anon else who.employee_id, anonymous=anon, reporter_key=rel.private_key("grievance", who.id),
                      subject=subject, description=desc, category=c["category"], priority=c["priority"], classified_by=c["method"],
                      confidence=c["confidence"], suggestion=c, status=status, assigned_to_id=hr.id if status != "open" else None,
                      resolution="Facilities fixed the AC unit." if status == "resolved" else None,
                      resolved_at=datetime.now(timezone.utc) if status == "resolved" else None)
        db.add(g)
        db.flush()

    # 6.2 feedback, 6.4 events
    team = [e for e in emps if e.manager_id == mgr_user.employee_id]
    for e in team[:5]:
        db.add(Feedback(employee_id=e.id, giver_id=mgr_user.id, kind=rng.choice(["praise", "improvement", "general"]),
                        text=rng.choice(["Great job on the release - clear communication with the client.", "Please share status updates earlier.",
                                         "Excellent mentoring of the new joiners.", "Code reviews could be more thorough."]), shared=True))
    db.add(Feedback(employee_id=asha.id, giver_id=hr.id, kind="praise", text="Thank you for organising the onboarding buddy programme!", shared=True))
    diwali = EngagementEvent(title="Diwali celebration", description="Rangoli, sweets and games.", event_date=today + timedelta(days=10),
                             location="Mumbai HQ cafeteria", budget=40000, owner_id=hr.id)
    for e in emps[:18]:
        diwali.participants.append(EventParticipant(employee_id=e.id, rsvp=rng.choice(["yes", "yes", "maybe", "no"])))
    db.add(diwali)
    db.add(EngagementEvent(title="Quarterly town hall", description="Business update and Q&A.", event_date=today - timedelta(days=25),
                           location="Online", status="done", owner_id=hr.id))

    # 6.11 KPIs per role
    desig = {d.code: d for d in db.scalars(select(Designation))}
    for code, items in KPIS.items():
        if code in desig:
            for name, target, weight in items:
                db.add(KpiDefinition(designation_id=desig[code].id, name=name, target=target, weight=weight))
    db.flush()
    kpis_by_role = {}
    for k in db.scalars(select(KpiDefinition)):
        kpis_by_role.setdefault(k.designation_id, []).append({"id": k.id, "name": k.name, "target": k.target, "weight": k.weight})

    # 6.5 / 6.6 appraisal cycles: last year closed, this half-year active
    def cycle(name, start, end, status):
        c = AppraisalCycle(name=name, period_start=start, period_end=end, status=status, weights=dict(rel.DEFAULT_WEIGHTS),
                           bands=list(rel.DEFAULT_BANDS), competencies=list(rel.DEFAULT_COMPETENCIES), created_by_id=hr.id)
        db.add(c)
        return c
    y = today.year
    closed = cycle(f"Annual review {y - 1}", date(y - 1, 1, 1), date(y - 1, 12, 31), "closed")
    active = cycle(f"Mid-year review {y}", date(y, 1, 1), date(y, 6, 30), "active")
    for e in emps:
        k = kpis_by_role.get(e.designation_id, [])
        sc = {str(x["id"]): rng.choice([3, 3.5, 4, 4, 4.5, 5, 2.5]) for x in k}
        comp = {c: rng.choice([3, 4, 4, 5]) for c in rel.DEFAULT_COMPETENCIES}
        r = rel.rate(k, sc, sc, comp, closed.weights, closed.bands)
        closed.appraisals.append(Appraisal(employee_id=e.id, reviewer_employee_id=e.manager_id, kpis=k, status="completed", self_scores=sc, manager_scores=sc,
                                           competency_scores=comp, score=r["score"], rating=r["rating"], breakdown=r, self_comments="Delivered my goals.",
                                           manager_comments="Solid year.", self_submitted_at=datetime.now(timezone.utc), manager_submitted_at=datetime.now(timezone.utc)))
        # active cycle: Asha still to self-review; manager's team waiting for the manager; others spread
        st = "self_review" if e.id == asha.id else "manager_review" if e.manager_id == mgr_user.employee_id else rng.choice(["self_review", "manager_review", "completed"])
        a = Appraisal(employee_id=e.id, reviewer_employee_id=e.manager_id, kpis=k, status=st)
        if st != "self_review":
            a.self_scores, a.self_comments, a.self_submitted_at = {str(x["id"]): rng.choice([3, 4, 5]) for x in k}, "On track.", datetime.now(timezone.utc)
        if st == "completed":
            a.manager_scores = {str(x["id"]): rng.choice([3, 4, 4, 5]) for x in k}
            a.competency_scores = {c: rng.choice([3, 4, 5]) for c in rel.DEFAULT_COMPETENCIES}
            r = rel.rate(k, a.self_scores, a.manager_scores, a.competency_scores, active.weights, active.bands)
            a.score, a.rating, a.breakdown, a.manager_submitted_at = r["score"], r["rating"], r, datetime.now(timezone.utc)
        active.appraisals.append(a)
    db.flush()

    # 6.7 increments from last year's cycle: two approved (salary updated), one pending
    best = sorted([a for a in closed.appraisals if a.employee.salary_structure and a.employee_id != asha.id], key=lambda a: -(a.score or 0))[:3]
    for i, a in enumerate(best):
        mgr = db.scalar(select(User).where(User.employee_id == a.employee.manager_id)) if a.employee.manager_id else None
        p = rel.propose_increment(db, hr, a.employee, {"percent": a.breakdown.get("increment") or 8, "effective_date": date(y, 4, 1),
                                                         "reason": f"{closed.name}: {a.rating}", "appraisal_id": a.id}, mgr.id if mgr else None)
        if i < 2:
            while (req := approvals.get_request(db, p.approval_request_id)).status == "pending":
                approvals.approve(db, req.id, admin, "Approved in the compensation review")

    # 6.8 - 6.10 cases
    for kind, title, pri, due in [("issue", "Repeated laptop failures in the support team", "medium", 7),
                                  ("conflict", "Disagreement between two team leads over resource sharing", "high", 3),
                                  ("retention", "Senior engineer received an outside offer", "high", 5)]:
        db.add(ERCase(kind=kind, title=title, description="Logged by HR for follow-up.", employee_ids=[e.id for e in rng.sample(team or emps, 2)],
                      priority=pri, owner_id=hr.id, due_date=today + timedelta(days=due)))
    # 8.x strategic registers
    for kind, title, status, due, details in [
        ("stakeholder", "Acme Retail - steering committee", "in_progress", 14, {"organisation": "Acme Retail", "role": "Client sponsor", "cadence": "Monthly"}),
        ("stakeholder", "Works council", "open", 30, {"organisation": "Employee representatives", "role": "Consultation", "cadence": "Quarterly"}),
        ("plan", "Open the Hyderabad delivery centre", "in_progress", 120, {"objective": "50 engineers by year end", "kpi": "Headcount 50"}),
        ("plan", "Reduce time-to-hire to 30 days", "open", 90, {"objective": "Faster hiring", "kpi": "Median 30 days"}),
        ("decision", "Adopt hybrid work (3 office days)", "done", None, {"decision": "3 days in office from next quarter", "rationale": "Survey + productivity data"}),
        ("retention_strategy", "Career ladders for engineers", "in_progress", 60, {"target_group": "Engineering", "measure": "Attrition below 10%"}),
        ("conflict", "Site transfer dispute - Ahmedabad plant", "open", 10, {"parties": "Plant operations and HR", "approach": "Mediation"})]:
        it = StrategicItem(kind=kind, title=title, description="", owner_id=hr.id, status=status, due_date=today + timedelta(days=due) if due else None, details=details)
        it.notes.append(StrategicNote(author_id=hr.id, body="Created during the quarterly planning workshop."))
        db.add(it)
    db.flush()
    print(f"Seeded workforce & relations demo: {len(emps)} employees, 2 appraisal cycles, 2 surveys, 5 grievances.")


def seed_exit_demo(db: Session) -> None:
    """Resignations, exits at every stage, exit interviews, contractor documents and labour law updates.
    Idempotent (skips if any exit case exists)."""
    from app.models import (
        Contractor, ContractorDocument, ExitCase, ExitInterview, ExitStatus, KTItem, LabourLawUpdate,
    )
    from app.services import approval_engine as approvals
    from app.services import documents
    from app.services import exits as ex

    if db.scalar(select(ExitCase.id).limit(1)):
        print("Exit demo data already present - skipping.")
        return
    users = {u.email: u for u in db.scalars(select(User))}
    hr, admin, mgr_user = (users.get(k) for k in ("hr@example.com", "admin@example.com", "manager@example.com"))
    if not (hr and admin and mgr_user):
        print("Demo users missing - skipping exit demo data.")
        return
    rng = random.Random(41)
    today = date.today()
    pol = ex.policy(db)
    reasons = list(ex.REASONS)

    def interview(case: ExitCase, primary: str) -> None:
        e = case.employee
        y, m, _ = ex.service_length(e.joining_date, case.last_working_day)
        case.interview = ExitInterview(
            primary_reason=primary, reasons=[primary, rng.choice([r for r in reasons if r != primary])],
            ratings={t: rng.randint(2, 5) for t in ex.RATING_TOPICS}, would_recommend=rng.random() < 0.7, would_rejoin=rng.random() < 0.5,
            liked="Supportive team and good learning.", improve=rng.choice(["Clearer growth path.", "Better work-life balance.", "Pay closer to the market."]),
            comments="", conducted_on=min(case.last_working_day, today), submitted_by_id=hr.id, exit_kind=case.kind, tenure_months=y * 12 + m,
            department_id=e.department_id, designation_id=e.designation_id, site_id=e.site_id, manager_id=e.manager_id)

    def make_case(emp: Employee, resigned: date, lwd: date, kind: str = "resignation") -> ExitCase:
        days = ex.notice_days(emp, resigned, pol) if kind == "resignation" else (lwd - resigned).days
        case = ExitCase(employee=emp, kind=kind, reason="Pursuing a new opportunity." if kind == "resignation" else "", resignation_date=resigned,
                        notice_days=days, policy_last_day=resigned + timedelta(days=days), last_working_day=lwd, created_by_id=hr.id)
        db.add(case)
        ex.log(case, f"{ex.KINDS[kind]} submitted", at=utcnow() - timedelta(days=(today - resigned).days), icon="file-pen-line")
        return case

    # 1. Former employees: completed exits with interviews (history for the attrition model)
    exited = db.scalars(select(Employee).where(Employee.status == EmployeeStatus.EXITED).order_by(Employee.employee_code)).unique().all()
    for n, emp in enumerate(exited):
        lwd = emp.exit_date or max(emp.joining_date + timedelta(days=120), today - timedelta(days=rng.randint(120, 400)))
        emp.exit_date = lwd
        resigned = max(emp.joining_date, lwd - timedelta(days=60))
        kind = "resignation" if n % 4 else ("retirement" if n % 8 else "contract_end")
        case = make_case(emp, resigned, lwd, kind)
        case.status, case.notice_waived, case.completed_at = ExitStatus.COMPLETED, True, utcnow()
        ex.log(case, "Settlement approved", "Employee marked as exited.", tone="success", icon="circle-check",
               at=utcnow() - timedelta(days=max(0, (today - lwd).days - 10)))
        interview(case, rng.choice(["better_pay", "better_pay", "career_growth", "career_growth", "manager", "work_life", "relocation", "higher_studies"]))

    # 2. Serving notice (the seeded "notice" employees)
    serving = db.scalars(select(Employee).where(Employee.status == EmployeeStatus.NOTICE).order_by(Employee.employee_code)).unique().all()
    for n, emp in enumerate(serving[:4]):
        # The first one is past its last day and cleared, ready for the settlement.
        lwd = today if n == 0 else today + timedelta(days=12 + 14 * n)
        case = make_case(emp, max(emp.joining_date, lwd - timedelta(days=60)), lwd)
        db.flush()
        ex.accept(db, case)
        for title, desc, status in (("Project documentation", "Architecture notes and runbooks", "done"),
                                    ("Open work items", "Status, next steps and contacts", "done" if n == 0 else "in_progress"),
                                    ("Credentials and access list", "Hand over through the password manager", "done" if n == 0 else "pending")):
            case.kt_items.append(KTItem(title=title, description=desc, status=status, recipient_id=emp.manager_id, due_date=lwd))
        for c in case.clearances:
            if n == 0 or (n == 1 and c.department == "admin"):
                ex.update_clearance(db, c, hr, items=[{**i, "done": True} for i in c.items], cleared=True,
                                    recovery=2500.0 if n == 0 and c.department == "it" else None,
                                    remarks="Laptop charger not returned" if n == 0 and c.department == "it" else None)
        if n == 0:
            interview(case, "career_growth")
            if emp.salary_structure:
                ex.compute_settlement(db, case, hr)
    for emp in serving[4:]:
        lwd = today + timedelta(days=rng.randint(20, 45))
        case = make_case(emp, max(emp.joining_date, lwd - timedelta(days=60)), lwd)
        db.flush()
        ex.accept(db, case)

    # 3. A completed settlement and letters, all the way through approval (an early leaver with a long service)
    veteran = db.scalar(select(Employee).where(Employee.status == EmployeeStatus.ACTIVE, Employee.salary_structure.is_not(None),
                                               Employee.id.not_in(select(User.employee_id).where(User.employee_id.is_not(None))),
                                               Employee.manager_id.is_not(None)).order_by(Employee.joining_date))
    if veteran:
        case = ex.record_exit(db, hr, veteran, {"kind": "retirement", "resignation_date": max(veteran.joining_date, today - timedelta(days=30)),
                                                "last_working_day": today, "reason": "Retirement"})
        for c in case.clearances:
            ex.update_clearance(db, c, hr, items=[{**i, "done": True} for i in c.items], cleared=True)
        ex.compute_settlement(db, case, hr)
        ex.submit_settlement(db, case, hr)
        req = approvals.get_request(db, case.settlement.approval_request_id)
        while req.status == "pending":
            approvals.approve(db, req.id, admin, "Verified")
        case.settlement.paid_on, case.settlement.payment_reference = today, "NEFT-DEMO-001"
        for kind in ex.LETTER_TITLES:
            ex.generate_letter(db, case, kind, ex.DEFAULT_LETTERS[kind], hr)

    # 4. A resignation waiting for approval (a team lead who reports to manager@example.com)
    lead = next((u for u in users.values() if u.employee_id and u.role == Role.MANAGER.value and u.id != mgr_user.id
                 and db.get(Employee, u.employee_id).manager_id == mgr_user.employee_id), None)
    if lead:
        ex.resign(db, lead, {"reason": "Moving to another city for family reasons.", "requested_last_day": today + timedelta(days=45)})

    # 5. Contractors and their documents
    for name, service, contact, docs in (
        ("SecureGuard Services", "Security guards", "Mahesh Patil", [("labour_licence", "LL/2025/1182", 12), ("police_verification", "PV-88", 200)]),
        ("CleanWorks Facility", "Housekeeping", "Farah Khan", [("esic_registration", "ESIC-4411", -5), ("agreement", "AG-2025-07", 120)]),
        ("SwiftMove Logistics", "Transport", "Dinesh Joshi", [("insurance", "POL-99120", 28), ("pf_registration", "MHBAN00123", None)])):
        con = Contractor(name=name, service=service, contact_name=contact, contact_email=f"{contact.split()[0].lower()}@example.com", contact_phone="+91 98200 44444")
        db.add(con)
        for doc_type, ref, days in docs:
            f = documents.store_bytes(_demo_pdf([name, doc_type.replace("_", " ").title(), ref]), f"{doc_type}_{ref.replace('/', '-')}.pdf", allowed={"pdf"})
            con.documents.append(ContractorDocument(
                doc_type=doc_type, reference=ref, issue_date=today - timedelta(days=330), expiry_date=today + timedelta(days=days) if days is not None else None,
                original_filename=f.original_filename, stored_filename=f.stored_filename, content_type=f.content_type, size_bytes=f.size_bytes,
                uploaded_by_id=hr.id))
    db.flush()
    ex.check_contractor_expiry(db)

    # 6. Labour law tracking
    for title, cat, where, old, new, eff, action, done in (
        ("Gratuity ceiling raised", "gratuity", "Central", "Rs. 10 lakh", "Rs. 20 lakh", date(2018, 3, 29), "Check the cap in Settings > Exit policy", True),
        ("ESIC contribution rates reduced", "esic", "Central", "6.5% (4.75% + 1.75%)", "4% (3.25% + 0.75%)", date(2019, 7, 1), "Check ESIC rates in Statutory settings", True),
        ("Sample: professional tax slab review", "pt", "Gujarat", "Rs. 200 above Rs. 12,000", "To be notified", today + timedelta(days=60), "Add a new PT version once notified", False)):
        db.add(LabourLawUpdate(title=title, category=cat, jurisdiction=where, old_rate=old, new_rate=new, effective_from=eff, action=action,
                               action_done=done, summary="Demo record. Verify against the official notification.", created_by_id=hr.id))
    db.flush()
    # Draft payroll runs pick up the exits (final-month pay is held for the settlement).
    from app.models import PayrollRun, RunStatus
    from app.services.payroll import payroll as pay

    for run in db.scalars(select(PayrollRun).where(PayrollRun.status == RunStatus.DRAFT)).unique():
        pay.compute(db, run)
    print(f"Seeded exit demo: {db.scalar(select(func.count()).select_from(ExitCase))} exits, 3 contractors.")


def seed_analytics_demo(db: Session) -> None:
    """Two years of history for Analytics (hires, exits, payroll, utilization, ratings ...). Idempotent."""
    from scripts.seed_analytics import seed_analytics_demo as seed

    seed(db)


# Everything that makes up the sample data, in order (each step is skipped if its data is already there).
DEMO_STEPS = (seed_demo, seed_recruitment_demo, seed_onboarding_demo, seed_payroll_demo, seed_relations_demo, seed_exit_demo,
              seed_analytics_demo)


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed HRMS data")
    parser.add_argument("--reference", action="store_true", help="only reference data (no demo users/employees)")
    parser.add_argument("--reset-permissions", action="store_true", help="reset the permission matrix to defaults")
    parser.add_argument("--employees", type=int, metavar="N", help="performance tests: add sample employees until there are N (e.g. 5000)")
    args = parser.parse_args()
    if settings.is_production and not args.reference:
        sys.exit("Sample data has a published password: it is only for local use. In production use --reference.")
    with SessionLocal() as db:
        if args.reset_permissions:
            seed_default_permissions(db, reset=True)
        seed_reference(db)
        if not args.reference:
            for step in DEMO_STEPS:
                step(db)
            if args.employees:
                from scripts.seed_bulk import seed_bulk

                db.commit()
                seed_bulk(db, min(args.employees, 20_000))
        db.commit()
    print("Seed complete.")


if __name__ == "__main__":
    main()
