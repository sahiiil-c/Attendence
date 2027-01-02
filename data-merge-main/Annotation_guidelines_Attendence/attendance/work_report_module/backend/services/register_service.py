"""The team register: one row per active intern per calendar day (Pending when nothing was reported)."""
from datetime import date, timedelta

from ..context import today as today_date
from ..models import STATUSES, STATUS_PENDING, STATUS_SUBMITTED, STATUS_LATE, STATUS_ABSENT, SUBMITTED_STATUSES, fmt_date, task_to_dict
from ..validators import ValidationError
from .report_service import TASK_SQL

MAX_SPAN_DAYS = 400


def _tasks_in_range(conn, d_from, d_to):
    out = {}
    for r in conn.execute(TASK_SQL + "JOIN wr_reports rp ON rp.id=t.report_id WHERE rp.work_date BETWEEN ? AND ? ORDER BY t.report_id, t.position, t.id",
                          (d_from, d_to)):
        out.setdefault(r["report_id"], []).append(task_to_dict(r))
    return out


def _row(i, ds, rep, tasks):
    status = rep["status"] if rep else STATUS_PENDING
    dt = date.fromisoformat(ds)
    return {"intern_id": i["id"], "code": i["code"], "name": i["name"], "left": not i["active"],
            "date": ds, "date_display": fmt_date(ds), "weekday": dt.strftime("%a"),
            "work": "\n".join(t["text"] for t in tasks), "tasks": tasks, "status": status,
            "report_id": rep["id"] if rep else None, "submitted_at": rep["submitted_at"] if rep else None,
            "updated_at": rep["updated_at"] if rep else None, "categories": sorted({t["category"] for t in tasks})}


def month_range(year, month):
    first = date(year, month, 1)
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    return first, nxt - timedelta(days=1)


def fill_status(conn, d_from, d_to, intern_id=None):
    """{intern_id: {date: {"fill": "filled" | "missing", "annotations": n}}} for every day an intern worked.

    Worked = punched in, or the admin set the day to P / H / OT / HOT; an admin A / HOL means not worked.
    Days before the very first work report (the module was not in use yet) and days outside the internship,
    when an intern cannot submit a report, are left out."""
    start = conn.execute("SELECT MIN(work_date) FROM wr_reports").fetchone()[0]
    if not start:
        return {}
    lo, hi = max(start, d_from), min(d_to, today_date().isoformat())
    worked = {(r["intern_id"], r["work_date"]) for r in conn.execute(
        "SELECT intern_id, work_date FROM punches WHERE work_date BETWEEN ? AND ?", (lo, hi))}
    for r in conn.execute("SELECT intern_id, work_date, status, punch_in FROM overrides WHERE work_date BETWEEN ? AND ?", (lo, hi)):
        key = (r["intern_id"], r["work_date"])
        if r["status"] in ("A", "HOL"): worked.discard(key)
        elif r["status"] or r["punch_in"]: worked.add(key)
    counts = {(r["intern_id"], r["work_date"]): r["n"] for r in conn.execute(
        "SELECT rp.intern_id, rp.work_date, SUM(t.annotation_count) AS n FROM wr_reports rp JOIN wr_tasks t ON t.report_id=rp.id "
        "WHERE rp.work_date BETWEEN ? AND ? GROUP BY rp.intern_id, rp.work_date", (lo, hi))}
    period = {i["id"]: (i["joined"], i["end_date"]) for i in conn.execute("SELECT id,joined,end_date FROM interns")}
    out = {}
    for iid, ds in worked | set(counts):
        if (intern_id and iid != intern_id) or iid not in period:
            continue
        done, (joined, end) = (iid, ds) in counts, period[iid]
        if not done and (ds < joined or (end and ds > end)):
            continue
        out.setdefault(iid, {})[ds] = {"fill": "filled" if done else "missing", "annotations": counts.get((iid, ds))}
    return out


def build_register(conn, d_from, d_to, include_future=False, intern_id=None, category_id=None, status=None,
                   q=None, order="asc", entries_only=False, show_missing=False):
    if d_to < d_from: raise ValidationError("'to' date is before 'from' date")
    if (d_to - d_from).days > MAX_SPAN_DAYS: raise ValidationError(f"Choose a range of at most {MAX_SPAN_DAYS} days")
    if status and status not in STATUSES: raise ValidationError("Unknown status filter")
    today, f, t = today_date(), d_from.isoformat(), d_to.isoformat()
    interns = [i for i in conn.execute("SELECT id,code,name,joined,end_date,active FROM interns") if not intern_id or i["id"] == intern_id]
    interns.sort(key=lambda r: (r["name"].lower(), r["code"]))
    reports = {(r["intern_id"], r["work_date"]): r for r in conn.execute("SELECT * FROM wr_reports WHERE work_date BETWEEN ? AND ?", (f, t))}
    tasks = _tasks_in_range(conn, f, t)
    fill = fill_status(conn, f, t, intern_id) if show_missing else {}
    days = [d_from + timedelta(days=n) for n in range((d_to - d_from).days + 1)]
    if order == "desc": days.reverse()
    rows, needle = [], (q or "").strip().lower()
    for d in days:
        ds = d.isoformat()
        for i in interns:
            rep = reports.get((i["id"], ds))
            if not rep:
                if ds < i["joined"] or (i["end_date"] and ds > i["end_date"]): continue     # outside the intern's active period
                if d > today and not include_future: continue
            row = _row(i, ds, rep, tasks.get(rep["id"], []) if rep else [])
            row["missing"] = fill.get(i["id"], {}).get(ds, {}).get("fill") == "missing"
            if entries_only and not row["tasks"] and not row["missing"]: continue   # real entries, plus worked days without any data
            if status and row["status"] != status: continue
            if category_id and not any(tk["category_id"] == category_id for tk in row["tasks"]): continue
            extra_vals = " ".join(v for tk in row["tasks"] for v in tk["extras"].values())
            if needle and needle not in " ".join((row["name"], row["code"], row["work"], extra_vals, row["status"], row["date_display"], "data not filled" if row["missing"] else "")).lower(): continue
            rows.append(row)
    summary = {s: 0 for s in STATUSES}
    for r in rows: summary[r["status"]] += 1
    return rows, summary


def history(conn, intern_id, limit=60, offset=0):
    i = conn.execute("SELECT id,code,name,joined,end_date,active FROM interns WHERE id=?", (intern_id,)).fetchone()
    if not i: raise ValidationError("Intern not found", 404)
    reps = conn.execute("SELECT * FROM wr_reports WHERE intern_id=? ORDER BY work_date DESC LIMIT ? OFFSET ?", (intern_id, limit, offset)).fetchall()
    tk = {}
    if reps:
        for r in conn.execute(TASK_SQL + "JOIN wr_reports rp ON rp.id=t.report_id WHERE rp.intern_id=? AND rp.work_date BETWEEN ? AND ? ORDER BY t.report_id, t.position",
                              (intern_id, reps[-1]["work_date"], reps[0]["work_date"])):
            tk.setdefault(r["report_id"], []).append(task_to_dict(r))
    totals = {s: 0 for s in STATUSES}
    for s, n in conn.execute("SELECT status, COUNT(*) FROM wr_reports WHERE intern_id=? GROUP BY status", (intern_id,)): totals[s] = n
    return ({"id": i["id"], "code": i["code"], "name": i["name"], "left": not i["active"], "joined": i["joined"], "end_date": i["end_date"]},
            [_row(i, r["work_date"], r, tk.get(r["id"], [])) for r in reps], totals)


def recent(conn, limit=10, intern_id=None):
    reps = conn.execute("""SELECT rp.* FROM wr_reports rp WHERE rp.status IN ('Submitted','Submitted (Late)')
                           AND (? IS NULL OR rp.intern_id=?)
                           ORDER BY COALESCE(rp.updated_at, rp.submitted_at) DESC, rp.id DESC LIMIT ?""", (intern_id, intern_id, limit)).fetchall()
    out = []
    for rp in reps:
        i = conn.execute("SELECT id,code,name,joined,end_date,active FROM interns WHERE id=?", (rp["intern_id"],)).fetchone()
        tasks = [task_to_dict(r) for r in conn.execute(TASK_SQL + "WHERE t.report_id=? ORDER BY t.position", (rp["id"],))]
        out.append(_row(i, rp["work_date"], rp, tasks))
    return out
