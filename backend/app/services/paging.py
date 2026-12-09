"""One page of a long list, with the number of rows there are in all."""
from __future__ import annotations

from typing import Annotated

from fastapi import Query
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

PageNo = Annotated[int, Query(ge=1, le=100_000, description="Page number, from 1")]
PageSize = Annotated[int, Query(ge=1, le=100, description="Rows per page")]


def count(db: Session, stmt: Select) -> int:
    """Rows a query finds. Only its key columns are read, so joined tables that add nothing are cheap."""
    return db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0


def paged(db: Session, stmt: Select, page: int, page_size: int, total: int | None = None) -> tuple[list, dict]:
    """(objects on the page, {"total", "page", "page_size"}) for a query of one kind of object."""
    if total is None:
        total = count(db, stmt)
    rows = db.scalars(stmt.offset((page - 1) * page_size).limit(page_size)).unique().all()
    return list(rows), {"total": total, "page": page, "page_size": page_size}
