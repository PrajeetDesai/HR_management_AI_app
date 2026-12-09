"""Shared schema types: pagination, safe strings."""
from __future__ import annotations

import re
from typing import Annotated, Generic, TypeVar

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

T = TypeVar("T")

_HTML_RE = re.compile(r"[<>]")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]")  # and text-direction tricks
_BREAK_RE = re.compile(r"\s*[\r\n\t]+\s*")


def _no_html(value: str) -> str:
    """Defence in depth against stored XSS for short display fields.
    (the frontend escapes output anyway; this keeps markup out of the DB entirely.)"""
    if _HTML_RE.search(value):
        raise ValueError("must not contain < or > characters")
    if _CTRL_RE.search(value):
        raise ValueError("contains invalid control characters")
    return _BREAK_RE.sub(" ", value)  # single line


def _no_ctrl(value: str) -> str:
    if _CTRL_RE.search(value):
        raise ValueError("contains invalid control characters")
    return value


# Short, single-line display text (names, titles, codes).
SafeStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200), AfterValidator(_no_html)]
# Longer free text (comments, reasons) - markup allowed to be *typed*, but it's
# always rendered as text by the frontend.
LongText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=5000), AfterValidator(_no_ctrl)]
Phone = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^\+?[0-9 \-]{7,20}$")]


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int
    page_size: int

    @property
    def pages(self) -> int:
        return (self.total + self.page_size - 1) // self.page_size


class PageParams(BaseModel):
    page: int = Field(1, ge=1)
    page_size: int = Field(20, ge=1, le=100)


class Message(BaseModel):
    detail: str
