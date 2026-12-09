"""
Role-based access control: roles, modules, actions and the default matrix.

The matrix below is the *default*. It is seeded into the `role_permissions`
table, and Admins can change it at runtime from Settings -> Roles &
Permissions. Runtime checks always read the DB (with a short in-process
cache), so changes take effect without a redeploy.

Row-level scope (which *records* a user may see) is separate from these
module/action permissions - see `app.services.access_scope`.
"""
from __future__ import annotations

from enum import StrEnum


class Role(StrEnum):
    ADMIN = "admin"
    HR = "hr"
    MANAGER = "manager"
    EMPLOYEE = "employee"


class Module(StrEnum):
    EMPLOYEES = "employees"
    RECRUITMENT = "recruitment"
    ONBOARDING = "onboarding"
    ATTENDANCE_PAYROLL = "attendance_payroll"
    WORKFORCE_PLANNING = "workforce_planning"
    EMPLOYEE_RELATIONS = "employee_relations"
    COMPLIANCE_EXIT = "compliance_exit"
    ANALYTICS = "analytics"
    APPROVALS = "approvals"
    DOCUMENTS = "documents"
    AUDIT = "audit"
    USERS = "users"
    SETTINGS = "settings"
    PRIVACY = "privacy"  # DPDP: consent, data export/erasure
    AI = "ai"


class Action(StrEnum):
    VIEW = "view"
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"
    APPROVE = "approve"
    EXPORT = "export"
    VIEW_SENSITIVE = "view_sensitive"  # unmasked Aadhaar/PAN/bank/salary


ALL_ACTIONS = frozenset(Action)
CRUD = frozenset({Action.VIEW, Action.CREATE, Action.UPDATE, Action.DELETE})
VIEW = frozenset({Action.VIEW})

# role -> module -> set of actions
DEFAULT_PERMISSIONS: dict[Role, dict[Module, frozenset[Action]]] = {
    # Admin gets everything; enforced in code too so it can never lock itself out.
    Role.ADMIN: {m: ALL_ACTIONS for m in Module},
    Role.HR: {
        Module.EMPLOYEES: ALL_ACTIONS,
        Module.RECRUITMENT: ALL_ACTIONS,
        Module.ONBOARDING: ALL_ACTIONS,
        Module.ATTENDANCE_PAYROLL: ALL_ACTIONS,
        Module.WORKFORCE_PLANNING: CRUD | {Action.EXPORT},
        Module.EMPLOYEE_RELATIONS: ALL_ACTIONS,
        Module.COMPLIANCE_EXIT: ALL_ACTIONS,
        Module.ANALYTICS: VIEW | {Action.UPDATE, Action.EXPORT},  # update: retrain models, thresholds and targets
        Module.APPROVALS: frozenset({Action.VIEW, Action.CREATE, Action.APPROVE}),
        Module.DOCUMENTS: ALL_ACTIONS,
        Module.AUDIT: VIEW,
        Module.USERS: frozenset({Action.VIEW, Action.CREATE, Action.UPDATE}),
        Module.PRIVACY: ALL_ACTIONS,
        Module.AI: frozenset({Action.VIEW, Action.CREATE}),
    },
    Role.MANAGER: {
        Module.EMPLOYEES: VIEW,  # row-scoped to their reporting line
        Module.RECRUITMENT: frozenset({Action.VIEW, Action.CREATE, Action.APPROVE}),
        Module.ONBOARDING: VIEW,
        Module.ATTENDANCE_PAYROLL: frozenset({Action.VIEW, Action.CREATE, Action.APPROVE}),  # create: own leave and claims
        Module.WORKFORCE_PLANNING: frozenset({Action.VIEW, Action.CREATE}),
        Module.EMPLOYEE_RELATIONS: frozenset({Action.VIEW, Action.CREATE}),
        Module.COMPLIANCE_EXIT: frozenset({Action.VIEW, Action.APPROVE}),
        Module.ANALYTICS: VIEW,
        Module.APPROVALS: frozenset({Action.VIEW, Action.CREATE, Action.APPROVE}),
        Module.DOCUMENTS: frozenset({Action.VIEW, Action.CREATE}),  # own documents
        Module.PRIVACY: frozenset({Action.VIEW, Action.CREATE}),  # own consent + requests
        Module.AI: frozenset({Action.VIEW, Action.CREATE}),
    },
    Role.EMPLOYEE: {
        Module.EMPLOYEES: VIEW,  # row-scoped to self
        Module.ATTENDANCE_PAYROLL: frozenset({Action.VIEW, Action.CREATE}),
        Module.EMPLOYEE_RELATIONS: frozenset({Action.VIEW, Action.CREATE}),
        Module.COMPLIANCE_EXIT: frozenset({Action.VIEW, Action.CREATE}),
        Module.APPROVALS: frozenset({Action.VIEW, Action.CREATE}),
        Module.DOCUMENTS: frozenset({Action.VIEW, Action.CREATE}),
        Module.PRIVACY: frozenset({Action.VIEW, Action.CREATE}),  # own consent + requests
    },
}


def default_permission_rows() -> list[tuple[str, str, str]]:
    """Flatten the default matrix to (role, module, action) rows for seeding."""
    return [
        (role.value, module.value, action.value)
        for role, modules in DEFAULT_PERMISSIONS.items()
        for module, actions in modules.items()
        for action in sorted(actions)
    ]
