"""
Attendance, leave, payroll, claims and statutory compliance services.

    statutory   PF, ESIC, PT and policy rules from versioned settings (never hardcoded)
    attendance  punches -> daily attendance + flags, Isolation Forest anomalies, biometric import / ZKTeco
    leave       balances, accrual, holidays, leave_request workflow
    claims      reimbursement (bill OCR + limits) and travel TA/DA, reimbursement / travel_claim workflows
    payroll     monthly run, payslip PDFs, ECR / ESIC / registers / challans

Importing this package registers the approval-workflow hooks.
"""
from app.services.payroll import claims, leave  # noqa: F401  (register on_decision hooks)
