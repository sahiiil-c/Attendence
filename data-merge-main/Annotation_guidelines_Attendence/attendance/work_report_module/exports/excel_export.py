"""Excel exports of the work report.

build_admin_workbook  - the admin's download (three sheets):
    1. Team Overview            totals + the annotation summary per project
    2. Intern-wise Work Report  one row per row of work (real dates / numbers, filters, frozen header)
    3. Project-wise Summary     project + class -> total annotations and how many interns contributed
build_workbook        - an intern's own download: just the flat table of their rows ("All entries").

Only the annotation COUNT is ever added up.  There is no Status column and no work-hours total.
"""
import io
import math
from datetime import date, datetime

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

GREEN, GREEN_LIGHT = "217346", "D9E8DF"
_thin = Side(style="thin", color="B8B8B8")
BORDER = Border(left=_thin, right=_thin, top=_thin, bottom=_thin)
INT_FMT, DATE_FMT, STAMP_FMT, PCT_FMT = "#,##0", "dd/mm/yyyy", "dd/mm/yyyy hh:mm", "0.0%"


def _set(cell, value):
    cell.value = value
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@"):
        cell.data_type = "s"                      # never let user text be interpreted as a formula


def _lines(text, width):
    return sum(max(1, math.ceil(len(part) / (width * 1.05))) for part in (str(text) if text is not None else "").split("\n")) or 1


def _head(ws, row, headers, widths):
    for c, (h, w) in enumerate(zip(headers, widths), 1):
        cell = ws.cell(row=row, column=c, value=h)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=GREEN)
        cell.border = BORDER
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(c)].width = w
    ws.row_dimensions[row].height = 30


def _body(ws, row, values, formats=None, left=()):
    for c, v in enumerate(values, 1):
        cell = ws.cell(row=row, column=c)
        _set(cell, v)
        cell.border = BORDER
        cell.alignment = Alignment(wrap_text=True, vertical="top", horizontal="left" if (c in left or isinstance(v, str)) else "center")
        if formats and formats.get(c):
            cell.number_format = formats[c]


def _stamp(text):
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(str(text), fmt)
        except ValueError:
            pass
    return text or ""


def _work(r):
    desc, ann = (r.get("work_description") or "").strip(), (r.get("annotation") or "").strip()
    if ann and r.get("annotation_count") is None:          # an older free-text entry keeps its text
        return f"{ann} - {desc}" if desc else ann
    return desc


def _extras(r, columns):
    ex = r.get("extras") or {}
    return [ex.get(str(c["id"]), "") for c in columns]


def build_admin_workbook(d1, d2, project, rows, columns=()):
    """``rows``: overview_service.fetch_rows(...) - one dict per row of work."""
    from ..backend.services.overview_service import project_class_summary      # local import: avoids a circular import at start-up
    columns = list(columns)
    seen, data = set(), []
    for r in rows:                                          # one row of work appears exactly once
        if r["id"] not in seen:
            seen.add(r["id"])
            data.append(r)
    wb = openpyxl.Workbook()

    # ---------------- sheet 1: Team Overview ----------------
    ws = wb.active
    ws.title = "Team Overview"
    total = sum(r["annotation_count"] or 0 for r in data)
    projects = {(r["project"] or "").strip().lower() for r in data if (r["project"] or "").strip()}
    ws["A1"] = "Work Report - Team Overview"
    ws["A1"].font = Font(bold=True, size=16, color=GREEN)
    for i, (k, v) in enumerate((("Period", f"{d1.strftime('%d/%m/%Y')} to {d2.strftime('%d/%m/%Y')}"), ("Project", project or "All projects")), start=3):
        ws.cell(row=i, column=1, value=k).font = Font(bold=True)
        _set(ws.cell(row=i, column=2), v)
    _head(ws, 6, ["Measure", "Value"], [34, 22])
    _body(ws, 7, ["Total Team Annotations", total], {2: INT_FMT}, left=(1,))
    _body(ws, 8, ["Total Projects", len(projects)], {2: INT_FMT}, left=(1,))
    ws.cell(row=10, column=1, value="Project-wise annotation summary").font = Font(bold=True, size=12, color=GREEN)
    _head(ws, 11, ["Project", "Total Annotations", "Share of all annotations"], [34, 22, 26])
    per = {}
    for r in data:
        p = (r["project"] or "").strip() or "(no project)"
        slot = per.setdefault(p.lower(), [p, 0])
        slot[1] += r["annotation_count"] or 0
    n = 12
    for p, cnt in sorted((v for v in per.values() if v[1] > 0), key=lambda v: (-v[1], v[0].lower())):
        _body(ws, n, [p, cnt, (cnt / total) if total else 0], {2: INT_FMT, 3: PCT_FMT}, left=(1,))
        n += 1
    if n == 12:
        _set(ws.cell(row=12, column=1), "No annotations were submitted in this period")
        ws.cell(row=12, column=1).font = Font(italic=True, color="777777")
    else:
        _body(ws, n, ["Total", total, 1 if total else 0], {2: INT_FMT, 3: PCT_FMT}, left=(1,))
        for c in range(1, 4):
            ws.cell(row=n, column=c).font = Font(bold=True)
            ws.cell(row=n, column=c).fill = PatternFill("solid", fgColor=GREEN_LIGHT)
    ws.freeze_panes = "A7"

    # ---------------- sheet 2: Intern-wise Work Report ----------------
    w2 = wb.create_sheet("Intern-wise Work Report")
    headers = ["Intern Name", "Intern ID", "Date", "Project", "Dataset Type", "Class", "Annotation Count", "Annotation Time", "Comment", "Other Works",
               "Other Works Time", "Submission Timestamp"] + [c["name"] for c in columns]
    widths = [26, 12, 13, 22, 18, 18, 17, 17, 36, 60, 16, 22] + [20] * len(columns)
    _head(w2, 1, headers, widths)
    formats = {3: DATE_FMT, 7: INT_FMT, 12: STAMP_FMT}
    ordered = sorted(data, key=lambda r: ((r["intern_name"] or "").lower(), r["work_date"], r["id"]))
    for i, r in enumerate(ordered, start=2):
        vals = [r["intern_name"], r["intern_code"], date.fromisoformat(r["work_date"]), r["project"] or "", r["dataset_type"], r["class_name"] or "",
                r["annotation_count"], r["annotation_time"] or "", r["comment"], _work(r), r["work_time"] or "", _stamp(r["created_at"])] + _extras(r, columns)
        _body(w2, i, vals, formats, left=(1, 4, 5, 6, 9, 10))
        w2.cell(row=i, column=2).alignment = Alignment(horizontal="center", vertical="top")
        w2.row_dimensions[i].height = max(15, 15 * _lines(vals[9], widths[9]), 15 * _lines(vals[8], widths[8]))
    w2.freeze_panes = "A2"
    w2.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(len(ordered) + 1, 2)}"

    # ---------------- sheet 3: Project-wise Summary ----------------
    w3 = wb.create_sheet("Project-wise Summary")
    _head(w3, 1, ["Project Name", "Class", "Total Annotations", "Number of Interns Contributing"], [30, 24, 20, 26])
    summary = project_class_summary(data)
    for i, s in enumerate(summary, start=2):
        _body(w3, i, [s["project"], s["class_name"], s["annotations"], s["interns"]], {3: INT_FMT, 4: INT_FMT}, left=(1, 2))
    w3.freeze_panes = "A2"
    w3.auto_filter.ref = f"A1:D{max(len(summary) + 1, 2)}"

    bio = io.BytesIO()
    wb.save(bio)
    bio.seek(0)
    return bio


# ---------------------------------------------------------------- an intern's own download
OWN_HEADERS = ["Intern Name", "Intern ID", "Date", "Project", "Dataset Type", "Class", "Annotation Count", "Time", "Comment", "Other Works", "Time"]
OWN_WIDTHS = [26, 12, 13, 22, 18, 18, 17, 15, 36, 60, 15]


def build_workbook(year, month, rows, columns=(), flat_only=True):
    """An intern's own rows (from register_service.build_register(..., entries_only=True)) as one flat table."""
    columns = list(columns)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "All entries"
    headers, widths = OWN_HEADERS + [c["name"] for c in columns], OWN_WIDTHS + [20] * len(columns)
    _head(ws, 1, headers, widths)
    n = 2
    for r in rows:
        for t in r.get("tasks") or []:
            ex = t.get("extras") or {}
            desc, ann = (t.get("description") or ""), (t.get("annotation") or "")
            work = (f"{ann} - {desc}" if desc else ann) if (ann and t.get("annotation_count") is None) else desc
            cat = t.get("category") or ""
            work = f"{cat} - {work}" if cat and work else (work or cat)
            vals = [r["name"], r["code"], date.fromisoformat(r["date"]), t.get("project", ""), t.get("dataset_type", ""), t.get("class_name", ""), t.get("annotation_count"),
                    t.get("annotation_time", ""), t.get("comment", ""), work, t.get("work_time", "")] + [ex.get(str(c["id"]), "") for c in columns]
            _body(ws, n, vals, {3: DATE_FMT, 7: INT_FMT}, left=(1, 4, 5, 6, 9, 10))
            ws.row_dimensions[n].height = max(15, 15 * _lines(work, widths[9]), 15 * _lines(t.get("comment", ""), widths[8]))
            n += 1
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(n - 1, 2)}"
    bio = io.BytesIO()
    wb.save(bio)
    bio.seek(0)
    return bio
