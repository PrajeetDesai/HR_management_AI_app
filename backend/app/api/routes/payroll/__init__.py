"""Attendance & Payroll (module attendance_payroll) and statutory compliance (module compliance_exit) APIs."""
import app.services.payroll  # noqa: F401  (registers approval hooks)
from app.api.routes.payroll import attendance, claims, leave, runs

routers = (attendance.router, leave.router, claims.router, runs.router, runs.compliance_router)
