"""Every API route with the checks that guard it - shared by the access and security tests."""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

from fastapi.routing import APIRoute

from app.core.permissions import DEFAULT_PERMISSIONS, Action, Module, Role
from app.main import app

V1 = "/api/v1"


@dataclass(frozen=True)
class Route:
    method: str
    path: str
    endpoint: object
    permissions: tuple[tuple[Module, Action], ...] = ()
    roles: frozenset[Role] | None = None
    signed_in: bool = False
    dependant: object = field(default=None, compare=False, repr=False)

    @property
    def name(self) -> str:
        return f"{self.method} {self.path.removeprefix(V1)}"

    def allows(self, role: Role) -> bool:
        """What the default permission matrix says about this role (record-level rules come on top)."""
        if self.roles is not None and role not in self.roles:
            return False
        return all(action in DEFAULT_PERMISSIONS[role].get(module, ()) for module, action in self.permissions)

    def url(self, value: object = 1) -> str:
        return re.sub(r"\{[^}]+\}", str(value), self.path)


def _leaves(routes) -> Iterator[tuple[object, APIRoute]]:
    for r in routes:
        if hasattr(r, "effective_candidates"):  # included router
            yield from _leaves(r.effective_candidates())
        elif isinstance(getattr(r, "original_route", None), APIRoute):
            yield r, r.original_route
        elif isinstance(r, APIRoute):
            yield r, r


def _calls(dependant) -> Iterator[object]:
    for d in dependant.dependencies:
        yield d.call
        yield from _calls(d)


def api_routes() -> list[Route]:
    found = {}
    for leaf, original in _leaves(app.routes):
        path = getattr(leaf, "path", None) or original.path
        dependant = getattr(leaf, "dependant", None) or original.dependant
        calls = list(_calls(dependant))
        if not getattr(original, "include_in_schema", True):  # the API documentation page
            continue
        for method in getattr(leaf, "methods", None) or original.methods:
            route = Route(method, path, original.endpoint,
                          tuple(sorted({c.permission for c in calls if hasattr(c, "permission")})),
                          next((c.roles for c in calls if hasattr(c, "roles")), None),
                          any(getattr(c, "__name__", "") == "get_current_user" for c in calls), dependant)
            found[route.name] = route
    return list(found.values())
