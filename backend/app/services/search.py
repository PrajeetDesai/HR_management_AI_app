"""Search boxes: what people type is plain text (% and _ mean just those characters)."""
from __future__ import annotations

from sqlalchemy import ColumnElement, and_, func, or_

MAX_WORDS = 6


def contains(text: str, *columns) -> ColumnElement[bool]:
    """One of the columns contains the text, whatever the case."""
    return or_(*(func.lower(c).contains(text.strip().lower(), autoescape=True) for c in columns))


def words(text: str, *columns) -> ColumnElement[bool]:
    """Every word is in one of the columns, so a full name finds the person."""
    return and_(True, *(contains(w, *columns) for w in text.split()[:MAX_WORDS]))
