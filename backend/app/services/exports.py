"""Spreadsheet exports: cell values that are safe to open in Excel or LibreOffice."""
from __future__ import annotations

from typing import Any

_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(value: Any) -> Any:
    """Text typed by people must never run as a formula in the spreadsheet of whoever opens the export."""
    if isinstance(value, str) and value.startswith(_FORMULA_START):
        return "'" + value
    return value


def safe_row(values) -> list[Any]:
    return [safe_cell(v) for v in values]
