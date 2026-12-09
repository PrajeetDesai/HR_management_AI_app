"""Headcount, joiners, exits and the attrition rate."""
from __future__ import annotations

from collections import Counter
from datetime import date, timedelta

from sqlalchemy.orm import Session

from app.services.analytics import data as D


def monthly(emps, f: D.Filters, resigned: dict[int, date]) -> list[dict]:
    """Opening and closing headcount, joiners and exits for every month in the range (part months at the edges)."""
    import numpy as np

    has_left = emps["left"].notna()
    joined, left = np.sort(emps["joined"].to_numpy()), np.sort(emps.loc[has_left, "left"].to_numpy())
    gone = np.sort(emps.loc[has_left, ["joined", "left"]].max(axis=1).to_numpy())  # left, and had joined by then
    resignations = np.sort(emps.loc[has_left & emps["id"].isin(list(resigned)), "left"].to_numpy())

    def until(days, day: date) -> int:
        return int(np.searchsorted(days, np.datetime64(day), side="right"))

    def between(days, first: date, last: date) -> int:
        return until(days, last) - until(days, first - timedelta(days=1))

    out = []
    for m in f.months:
        s, e = f.bucket(m)
        before = s - timedelta(days=1)
        out.append({"month": m, "label": D.label(m), "opening": until(joined, before) - until(gone, before), "closing": until(joined, e) - until(gone, e),
                    "joined": between(joined, s, e), "exits": between(left, s, e), "resignations": between(resignations, s, e)})
    return out


def attrition_rate(rows: list[dict], f: D.Filters, key: str = "exits") -> float | None:
    """Exits / average headcount, as a yearly rate (%)."""
    if not rows:
        return None
    average = sum((r["opening"] + r["closing"]) / 2 for r in rows) / len(rows)
    span = (f.end - f.start).days + 1
    return round(sum(r[key] for r in rows) / average * 365 / span * 100, 1) if average else None


def summary(rows: list[dict], f: D.Filters) -> dict:
    total = lambda k: sum(r[k] for r in rows)  # noqa: E731
    return {"headcount": rows[-1]["closing"] if rows else 0, "opening": rows[0]["opening"] if rows else 0, "joined": total("joined"), "exits": total("exits"),
            "resignations": total("resignations"), "attrition_rate": attrition_rate(rows, f), "resignation_rate": attrition_rate(rows, f, "resignations")}


def by_group(emps, f: D.Filters, resigned: dict[int, date], group: str = "department") -> list[dict]:
    """Headcount, joiners, exits and attrition rate per department or site."""
    out = []
    for name, part in emps.groupby(group, sort=True):
        rows = monthly(part, f, resigned)
        out.append({"name": str(name), **summary(rows, f)})
    return sorted(out, key=lambda r: -r["headcount"])


def exit_kinds(db: Session, emps, f: D.Filters) -> list[dict]:
    """Exits in the range by type (resignation, termination ...)."""
    import pandas as pd

    from sqlalchemy import select

    from app.models.exits import ExitCase, ExitStatus
    from app.services.exits import KINDS

    kinds = dict(db.execute(select(ExitCase.employee_id, ExitCase.kind).where(ExitCase.status.in_((ExitStatus.NOTICE, ExitStatus.COMPLETED)))).all())
    left = emps[(emps["left"] >= pd.Timestamp(f.start)) & (emps["left"] <= pd.Timestamp(f.end))]
    counts = Counter(KINDS.get(kinds.get(int(i)), "Not recorded") for i in left["id"])
    return [{"label": k, "count": n} for k, n in counts.most_common()]


def upcoming_exits(emps, today: date) -> dict[date, int]:
    """People already serving notice: month of the last working day -> count."""
    out: Counter = Counter()
    serving = emps[(emps["status"] == "notice") & emps["exit_date"].notna()]
    for d in serving["exit_date"]:
        out[D.month_start(max(d.date(), today))] += 1
    return dict(out)
