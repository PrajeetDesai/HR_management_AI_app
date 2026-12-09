"""
Excel (openpyxl) and PDF (fpdf2) exports.

`build` turns the same figures the screens show into a neutral report: sections with KPIs, charts and tables. Costs and attrition
are included only when the user may see them. Text that Excel would read as a formula is neutralised.
"""
from __future__ import annotations

import io
from datetime import date, datetime

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.employee import Department, Site
from app.models.user import User
from app.services.analytics import costs, forecast, people, registry, turnaround, utilization
from app.services.analytics import data as D
from app.services.analytics import overview as ov
from app.services.analytics import settings as cfg

SECTIONS = ("people", "attrition", "forecast", "utilization", "costs", "turnaround")
TITLES = {"people": "Headcount", "attrition": "Attrition risk", "forecast": "Forecast", "utilization": "Utilization", "costs": "Costs", "turnaround": "Turnaround"}
PDF_ROWS = 40


def _table(title: str, headers: list[str], rows: list[list], formats: list[str]) -> dict:
    """formats per column: text | int | num | pct | inr"""
    return {"title": title, "headers": headers, "rows": rows, "formats": formats}


# =========================================================================================
# Report content
# =========================================================================================
def _people(db: Session, f: D.Filters, access, user, today) -> dict:
    emps = D.employees(db, f)
    resigned = D.voluntary_exits(db)
    rows = people.monthly(emps, f, resigned)
    s = people.summary(rows, f)
    return {"kpis": [("Headcount", s["headcount"], "int"), ("Joined", s["joined"], "int"), ("Exits", s["exits"], "int"), ("Attrition (yearly)", s["attrition_rate"], "pct")],
            "charts": [("Closing headcount", [r["label"] for r in rows], [r["closing"] for r in rows], "int")],
            "tables": [_table("Headcount by month", ["Month", "Opening", "Joined", "Exits", "Resignations", "Closing"],
                              [[r["label"], r["opening"], r["joined"], r["exits"], r["resignations"], r["closing"]] for r in rows], ["text"] + ["int"] * 5),
                       _table("By department", ["Department", "Headcount", "Joined", "Exits", "Attrition % (yearly)"],
                              [[r["name"], r["headcount"], r["joined"], r["exits"], r["attrition_rate"]] for r in people.by_group(emps, f, resigned)],
                              ["text", "int", "int", "int", "pct"])]}


def _attrition(db: Session, f: D.Filters, access, user, today) -> dict:
    v = ov.attrition_view(db, f, today)
    s = v["summary"]
    if v["status"]["state"] != "ready":
        return {"note": v["status"]["message"] or "The model has not been trained yet.", "kpis": [], "charts": [], "tables": []}
    rows = [[e["code"], e["name"], e["department"], e["designation"], e["score"], e["band"].title(), "; ".join(e["reasons"])] for e in v["employees"]]
    return {"note": f"Probability of resigning within {v['horizon_months']} months (model version {v['status']['model']['version']}). An estimate to start a conversation, not a decision. Confidential: HR and Admin only.",
            "kpis": [("High risk", s["high"], "int"), ("Medium risk", s["medium"], "int"), ("Low risk", s["low"], "int"), ("Expected resignations", s["expected"], "num")],
            "charts": [("High risk by department", [d["name"] for d in v["by_department"] if d["high"]], [d["high"] for d in v["by_department"] if d["high"]], "int")],
            "tables": [_table("Attrition risk", ["Code", "Employee", "Department", "Role", "Risk %", "Band", "Main reasons"], rows, ["text"] * 4 + ["pct", "text", "text"])]}


def _forecast(db: Session, f: D.Filters, access, user, today, steps: int = 6) -> dict:
    loaded = registry.load(db, "forecast")
    v = forecast.compute(db, f, steps, loaded[1] if loaded else None, int(cfg.get(db)["forecast"]["min_months"]), today)
    if v["status"] != "ok":
        note = registry.not_enough(v["need"]) if v["status"] == "not_enough_data" else "Too few employees in this selection for a forecast."
        return {"note": note, "kpis": [], "charts": [], "tables": []}
    s = v["summary"]
    return {"note": f"Method: {v['method']}. Range = 80% interval.",
            "kpis": [("Headcount now", s["current"], "int"), (f"Headcount {s['end_label']}", s["end"], "num"), ("Expected exits", s["expected_exits"], "num"), ("Hires needed", s["hires"], "int")],
            "charts": [("Hires needed", [r["label"] for r in v["forecast"]], [r["hires"] for r in v["forecast"]], "int")],
            "tables": [_table("Forecast", ["Month", "Headcount", "Low", "High", "Expected exits", "Already resigned", "Hires needed"],
                              [[r["label"], r["headcount"], r["low"], r["high"], r["exits"], r["known_exits"], r["hires"]] for r in v["forecast"]],
                              ["text", "num", "num", "num", "num", "int", "int"]),
                       _table("Hiring needs by department", ["Department", "Now", "Plan", "Forecast", "Expected exits", "Hires (trend)", "Hires (plan)", "Open positions", "Still to open"],
                              [[d["name"], d["current"], d["plan"], d["forecast"], d["expected_exits"], d["hires_trend"], d["hires_plan"], d["open_positions"], d["to_open"]]
                               for d in v["departments"]], ["text", "int", "int", "num", "num", "int", "int", "int", "int"])]}


def _utilization(db: Session, f: D.Filters, access, user, today) -> dict:
    v = utilization.compute(db, f, today)
    return {"note": "Utilization = billable days / (billable + bench days). Non-billable roles are not counted.",
            "kpis": [("Billable (range)", v["total"]["billable_pct"], "pct"), ("Billable now", v["now"]["billable"], "int"), ("On the bench now", v["now"]["bench"], "int"),
                     ("Alerts", len(v["alerts"]), "int")],
            "charts": [("Billable %", [t["label"] for t in v["trend"]], [t["billable_pct"] for t in v["trend"]], "pct")],
            "tables": [_table("Utilization by month", ["Month", "Billable days", "Bench days", "Non-billable days", "Billable %", "Bench %"],
                              [[t["label"], t["billable"], t["bench"], t["non_billable"], t["billable_pct"], t["bench_pct"]] for t in v["trend"]], ["text", "int", "int", "int", "pct", "pct"]),
                       _table("Utilization by department", ["Department", "People", "Billable days", "Bench days", "Billable %", "Bench %"],
                              [[d["name"], d["people"], d["billable"], d["bench"], d["billable_pct"], d["bench_pct"]] for d in v["departments"]], ["text", "int", "int", "int", "pct", "pct"]),
                       _table("Utilization by project", ["Project", "People", "Billable days", "Bench days", "Billable %", "Bench %"],
                              [[d["name"], d["people"], d["billable"], d["bench"], d["billable_pct"], d["bench_pct"]] for d in v["projects"]], ["text", "int", "int", "int", "pct", "pct"]),
                       _table("On the bench now", ["Code", "Employee", "Department", "Since", "Days"], [[b["code"], b["name"], b["department"], b["since"].isoformat(), b["days"]] for b in v["bench"]],
                              ["text"] * 4 + ["int"]),
                       _table("Alerts", ["Alert", "Details"], [[a["title"], a["text"]] for a in v["alerts"]], ["text", "text"])]}


def _costs(db: Session, f: D.Filters, access, user, today) -> dict:
    v = ov.costs_view(db, f)
    if not v["has_data"]:
        return {"note": "No reviewed or locked payroll in this range.", "kpis": [], "charts": [], "tables": []}
    latest = v["latest"] or {}
    group = lambda title, rows: _table(title, [title.split()[-1].title(), "Total", "Share %", "People", "Per employee and month", "Latest month", "Change %"],  # noqa: E731
                                       [[r["name"], r["total"], r["share"], r["people"], r["per_head"], r["latest"], r["change"]] for r in rows],
                                       ["text", "inr", "pct", "int", "inr", "inr", "pct"])
    return {"note": "Employer cost of reviewed and locked payroll" + (f" (draft months left out: {', '.join(v['draft_months'])})" if v["draft_months"] else "") + ".",
            "kpis": [("Total cost", v["total"], "inr"), ("Average month", v["average"], "inr"), ("Per employee and month", v["per_head"], "inr"), (f"Change {latest.get('label', '')}".strip(), latest.get("change"), "pct")],
            "charts": [("Cost by month", [t["label"] for t in v["trend"] if t["total"] is not None], [t["total"] for t in v["trend"] if t["total"] is not None], "inr")],
            "tables": [_table("Cost by month", ["Month", *costs.PART_LABELS.values(), "Total", "People paid", "Per employee", "Change %"],
                              [[t["label"], *[t[p] for p in costs.PARTS], t["total"], t["people"], t["per_head"], t["change"]] for t in v["trend"]],
                              ["text"] + ["inr"] * 5 + ["int", "inr", "pct"]),
                       group("Cost by department", v["departments"]), group("Cost by project", v["projects"]),
                       _table("Cost by employee", ["Code", "Employee", "Department", "Project", "Months", "Total", "Average month", "Latest month", "Change %"],
                              [[e["code"], e["name"], e["department"], e["project"], e["months"], e["total"], e["average"], e["latest"], e["change"]] for e in v["employees"]],
                              ["text"] * 4 + ["int", "inr", "inr", "inr", "pct"]),
                       _table("Unusual payslips", ["Month", "Code", "Employee", "Department", "Gross", "Expected", "Why"],
                              [[a["label"], a["code"], a["name"], a["department"], a["gross"], a["expected"], "; ".join(a["reasons"])] for a in v["anomalies"]["payslips"]],
                              ["text"] * 4 + ["inr", "inr", "text"]),
                       _table("Unusual department costs", ["Month", "Department", "Cost", "Usual", "Why"],
                              [[a["label"], a["department"], a["cost"], a["expected"], "; ".join(a["reasons"])] for a in v["anomalies"]["departments"]], ["text", "text", "inr", "inr", "text"])]}


def _turnaround(db: Session, f: D.Filters, access, user, today) -> dict:
    v = turnaround.compute(db, f, cfg.get(db)["targets"], user)
    items = v["processes"]
    return {"note": "Calendar days, from timestamps. Closed = finished inside the date range.", "kpis": [(p["label"], p["average"], "num") for p in items[:4]],
            "charts": [("Average days", [p["label"] for p in items if p["average"] is not None], [p["average"] for p in items if p["average"] is not None], "num")],
            "tables": [_table("Turnaround against target", ["Process", "Target (days)", "Closed", "Average", "Median", "90% within", "Within target %", "Open", "Overdue"],
                              [[p["label"], p["target"], p["closed"], p["average"], p["median"], p["p90"], p["within_target"], p["open"], p["overdue"]] for p in items],
                              ["text", "num", "int", "num", "num", "num", "pct", "int", "int"]),
                       _table("Turnaround details", ["Process", "Group", "Closed", "Average days", "Within target %"],
                              [[p["label"], g["name"], g["closed"], g["average"], g["within_target"]] for p in items for g in p["groups"]], ["text", "text", "int", "num", "pct"]),
                       _table("Days per hiring stage", ["Stage", "Average days", "Moves"], [[s["stage"], s["days"], s["moves"]] for s in v["stages"]], ["text", "num", "int"])]}


BUILDERS = {"people": _people, "attrition": _attrition, "forecast": _forecast, "utilization": _utilization, "costs": _costs, "turnaround": _turnaround}


def allowed_sections(access: ov.Access) -> list[str]:
    return [s for s in SECTIONS if (s != "costs" or access.costs) and (s != "attrition" or access.attrition)]


def build(db: Session, f: D.Filters, access: ov.Access, user: User | None, sections: list[str], today: date | None = None, steps: int = 6) -> dict:
    today = today or date.today()
    dept = db.get(Department, f.department_id).name if f.department_id and db.get(Department, f.department_id) else "All departments"
    site = db.get(Site, f.site_id).name if f.site_id and db.get(Site, f.site_id) else "All sites"
    out = [{"key": s, "title": TITLES[s], "note": "", **(BUILDERS[s](db, f, access, user, today, steps) if s == "forecast" else BUILDERS[s](db, f, access, user, today))} for s in sections]
    return {"title": "HR analytics", "subtitle": f"{f.start.strftime('%d %b %Y')} to {f.end.strftime('%d %b %Y')} | {dept} | {site}" + ("" if f.ids is None else " | your team"),
            "generated": datetime.now().strftime("%d %b %Y %H:%M"), "sections": out}


# =========================================================================================
# Excel
# =========================================================================================
def safe(v):
    """Excel treats text starting with = + - @ as a formula: show it as text instead."""
    return f"'{v}" if isinstance(v, str) and v[:1] in "=+-@\t\r" and v not in ("-", "") else v


_XLSX_FORMATS = {"int": "#,##0", "num": "#,##0.0", "pct": "0.0", "inr": '[$₹-4009]#,##0'}


def to_xlsx(report: dict) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    head, fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="4338CA")
    ws.append([report["title"]])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([report["subtitle"]])
    ws.append([f"{settings.company_name} | generated {report['generated']}"])
    ws.append([])
    for s in report["sections"]:
        ws.append([s["title"]])
        ws.cell(ws.max_row, 1).font = Font(bold=True)
        for label, value, fmt in s["kpis"]:
            ws.append([label, "-" if value is None else value])
            if fmt in _XLSX_FORMATS:
                ws.cell(ws.max_row, 2).number_format = _XLSX_FORMATS[fmt]
        if s["note"]:
            ws.append([safe(s["note"])])
        ws.append([])
    ws.column_dimensions["A"].width, ws.column_dimensions["B"].width = 34, 20
    used = {"Summary"}
    for s in report["sections"]:
        for t in s["tables"]:
            name = base = t["title"][:31]
            n = 2
            while name in used:
                name = f"{base[:28]} {n}"
                n += 1
            used.add(name)
            sheet = wb.create_sheet(name)
            sheet.append(t["headers"])
            for c in sheet[1]:
                c.font, c.fill, c.alignment = head, fill, Alignment(vertical="center")
            formatted = [(i, _XLSX_FORMATS[fmt]) for i, fmt in enumerate(t["formats"], start=1) if fmt in _XLSX_FORMATS]
            for n, row in enumerate(t["rows"], start=2):
                sheet.append([safe(v) for v in row])
                for i, fmt in formatted:
                    sheet.cell(n, i).number_format = fmt
            for i, h in enumerate(t["headers"], start=1):
                longest = max([len(str(h)), *[len(str(r[i - 1])) for r in t["rows"][:200] if r[i - 1] is not None]])
                sheet.column_dimensions[get_column_letter(i)].width = max(10, min(60, longest + 3))
            sheet.freeze_panes = "A2"
            if t["rows"]:
                sheet.auto_filter.ref = sheet.dimensions
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# =========================================================================================
# PDF
# =========================================================================================
def _latin1(s) -> str:
    return str(s).replace("₹", "Rs. ").replace("–", "-").replace("—", "-").replace("→", "->").encode("latin-1", "replace").decode("latin-1")


def _indian(v: float) -> str:
    """12,34,567 grouping."""
    sign, digits = ("-" if v < 0 else ""), f"{abs(round(v)):d}"
    if len(digits) <= 3:
        return sign + digits
    head, tail = digits[:-3], digits[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    return sign + ",".join([p for p in [head, *parts] if p] + [tail])


def text_value(v, fmt: str) -> str:
    if v is None or v == "":
        return "-"
    return {"int": lambda: _indian(v), "num": lambda: f"{v:,.1f}", "pct": lambda: f"{v:g}%", "inr": lambda: f"Rs. {_indian(v)}"}.get(fmt, lambda: str(v))()


def to_pdf(report: dict) -> bytes:
    from fpdf import FPDF

    class Report(FPDF):
        def header(self):
            self.set_font("Helvetica", "B", 9)
            self.set_text_color(75, 97, 87)
            self.cell(0, 6, _latin1(f"{settings.company_name} - {report['title']}"), new_x="LMARGIN", new_y="NEXT")
            self.set_text_color(15, 42, 33)

        def footer(self):
            self.set_y(-12)
            self.set_font("Helvetica", "", 8)
            self.set_text_color(75, 97, 87)
            self.cell(0, 6, _latin1(f"Generated {report['generated']} | confidential | page {self.page_no()} of {{nb}}"), align="C")

    pdf = Report(orientation="L", format="A4")
    pdf.alias_nb_pages()
    pdf.set_auto_page_break(True, 16)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 18)
    pdf.cell(0, 10, _latin1(report["title"]), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 6, _latin1(report["subtitle"]), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    for i, s in enumerate(report["sections"]):
        if i:
            pdf.add_page()
        pdf.set_font("Helvetica", "B", 14)
        pdf.set_text_color(4, 120, 87)
        pdf.cell(0, 9, _latin1(s["title"]), new_x="LMARGIN", new_y="NEXT")
        pdf.set_text_color(15, 42, 33)
        if s["note"]:
            pdf.set_font("Helvetica", "", 9)
            pdf.multi_cell(0, 4.6, _latin1(s["note"]), new_x="LMARGIN", new_y="NEXT")
            pdf.ln(1)
        _pdf_kpis(pdf, s["kpis"])
        for title, labels, values, fmt in s["charts"]:
            _pdf_bars(pdf, title, labels, values, fmt)
        for t in s["tables"]:
            _pdf_table(pdf, t)
    return bytes(pdf.output())


def _pdf_kpis(pdf, kpis) -> None:
    if not kpis:
        return
    width = pdf.epw / len(kpis)
    top = pdf.get_y()
    for i, (label, value, fmt) in enumerate(kpis):
        x = pdf.l_margin + i * width
        pdf.set_fill_color(236, 242, 238)
        pdf.rect(x, top, width - 3, 17, style="F", round_corners=True, corner_radius=2)
        pdf.set_xy(x + 3, top + 2)
        pdf.set_font("Helvetica", "", 8.5)
        pdf.set_text_color(75, 97, 87)
        pdf.cell(width - 8, 5, _latin1(label))
        pdf.set_xy(x + 3, top + 8)
        pdf.set_font("Helvetica", "B", 13)
        pdf.set_text_color(15, 42, 33)
        pdf.cell(width - 8, 7, _latin1(text_value(value, fmt)))
    pdf.set_xy(pdf.l_margin, top + 21)


def _pdf_bars(pdf, title: str, labels, values, fmt: str) -> None:
    pairs = [(str(a), float(v)) for a, v in zip(labels, values) if v is not None]
    if not pairs:
        return
    if pdf.get_y() + 52 > pdf.h - 18:
        pdf.add_page()
    pdf.set_font("Helvetica", "B", 10)
    pdf.cell(0, 6, _latin1(title), new_x="LMARGIN", new_y="NEXT")
    top, height = pdf.get_y() + 4, 34
    peak = max(v for _, v in pairs) or 1
    slot = pdf.epw / len(pairs)
    bar = min(14, slot * 0.6)
    pdf.set_draw_color(194, 208, 200)
    pdf.line(pdf.l_margin, top + height, pdf.l_margin + pdf.epw, top + height)
    pdf.set_font("Helvetica", "", 7)
    for i, (label, v) in enumerate(pairs):
        h = max(0.4, height * v / peak) if v > 0 else 0
        x = pdf.l_margin + slot * i + (slot - bar) / 2
        pdf.set_fill_color(10, 148, 102)
        if h:
            pdf.rect(x, top + height - h, bar, h, style="F")
        if len(pairs) <= 16:
            pdf.set_xy(pdf.l_margin + slot * i, top + height - h - 4)
            pdf.cell(slot, 4, _latin1(text_value(v, fmt)).replace("Rs. ", "") if slot < 24 else _latin1(text_value(v, fmt)), align="C")
        pdf.set_xy(pdf.l_margin + slot * i, top + height + 1)
        pdf.cell(slot, 4, _latin1(label)[: max(4, int(slot / 1.6))], align="C")
    pdf.set_xy(pdf.l_margin, top + height + 8)


def _pdf_table(pdf, t: dict) -> None:
    if not t["rows"]:
        return
    needed = 8 + 6 * (min(len(t["rows"]), PDF_ROWS) + 1)  # keep a table on one page when it fits on one
    space = pdf.h - 18 - pdf.get_y()
    if space < 30 or (space < needed and needed < pdf.h - 40):
        pdf.add_page()
    pdf.set_font("Helvetica", "B", 10)
    pdf.cell(0, 7, _latin1(t["title"]), new_x="LMARGIN", new_y="NEXT")
    cells = [[_latin1(text_value(v, fmt)) for v, fmt in zip(r, t["formats"])] for r in t["rows"][:PDF_ROWS]]
    weights = [max(len(h), *[min(60, len(r[i])) for r in cells]) + 2 for i, h in enumerate(t["headers"])]
    scale = pdf.epw / sum(weights)
    widths = tuple(w * scale for w in weights)
    pdf.set_font("Helvetica", "", 8)
    pdf.set_fill_color(255, 255, 255)  # tables fill their cells with the current colour
    from fpdf.fonts import FontFace

    with pdf.table(cell_fill_color=(243, 247, 245), cell_fill_mode="ROWS", col_widths=widths, line_height=4.6, text_align=tuple("LEFT" if fmt == "text" else "RIGHT" for fmt in t["formats"]),
                   headings_style=FontFace(emphasis="BOLD", color=(255, 255, 255), fill_color=(4, 120, 87)), borders_layout="HORIZONTAL_LINES", padding=0.6) as table:
        row = table.row()
        for h in t["headers"]:
            row.cell(_latin1(h))
        for r in cells:
            row = table.row()
            for c in r:
                row.cell(c)
    if len(t["rows"]) > PDF_ROWS:
        pdf.set_font("Helvetica", "I", 8)
        pdf.cell(0, 5, f"... and {len(t['rows']) - PDF_ROWS} more rows in the Excel export.", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
