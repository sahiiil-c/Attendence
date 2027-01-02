"""Daily reports: load, submit/update (intern or admin) and admin status correction."""
import json
import sqlite3
from datetime import date, timedelta

from ..context import now_str, today as today_date
from ..models import (STATUSES, STATUS_PENDING, STATUS_SUBMITTED, STATUS_ABSENT, STATUS_LATE, SUBMITTED_STATUSES,
                      task_to_dict)
from ..validators import ValidationError, parse_date, validate_task, clean_text
from . import audit_service as audit, config_service, events

TASK_SQL = ("SELECT t.*, COALESCE(c.name, t.category_name) AS category, COALESCE(pj.name, t.project_name) AS project FROM wr_tasks t "
            "LEFT JOIN wr_categories c ON c.id=t.category_id LEFT JOIN wr_projects pj ON pj.id=t.project_id ")


def report_tasks(conn, report_id):
    return [task_to_dict(r) for r in conn.execute(TASK_SQL + "WHERE t.report_id=? ORDER BY t.position, t.id", (report_id,))]


def get_report(conn, intern_id, work_date):
    r = conn.execute("SELECT * FROM wr_reports WHERE intern_id=? AND work_date=?", (intern_id, work_date)).fetchone()
    if not r:
        return None
    return {"id": r["id"], "intern_id": r["intern_id"], "work_date": r["work_date"], "status": r["status"],
            "submitted_at": r["submitted_at"], "updated_at": r["updated_at"], "tasks": report_tasks(conn, r["id"])}


def extra_categories(conn, report):
    """Disabled/archived categories already used inside this report, so the editor can still show them."""
    ids = {t["category_id"] for t in (report or {}).get("tasks", []) if t["category_id"]}
    return [c for c in config_service.form_categories(conn, include_ids=ids) if c["status"] != "active"]


def compute_status(work_date, today):
    return STATUS_SUBMITTED if work_date == today else STATUS_LATE


def date_bounds(intern, settings, today, role="intern"):
    """Earliest / latest date a report may be created or edited for this intern."""
    lo = date.fromisoformat(intern["joined"])
    hi = today
    if intern["end_date"]:
        hi = min(hi, date.fromisoformat(intern["end_date"]))
    if role == "intern":
        lo = max(lo, today - timedelta(days=settings["late_window_days"]))
    return lo, hi


def check_date_allowed(intern, work_date, today, settings, role):
    if work_date > today:
        raise ValidationError("A report cannot be created for a future date")
    if work_date < date.fromisoformat(intern["joined"]):
        raise ValidationError("That date is before the intern's joining date")
    if intern["end_date"] and work_date > date.fromisoformat(intern["end_date"]):
        raise ValidationError("That date is after the intern's active period")
    if role == "intern" and (today - work_date).days > settings["late_window_days"]:
        raise ValidationError(f"Reports can only be submitted for today or the last {settings['late_window_days']} days")


def _begin(conn):
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")          # serialises concurrent submissions; UNIQUE(intern_id, work_date) is the backstop


def _brief(tasks):
    return [t["text"] for t in tasks]


def save_report(conn, intern, work_date_s, raw_tasks, actor, role, status=None):
    """Create or update the single daily report of ``intern`` (a row from the interns table).

    The caller resolves ``intern`` from the authenticated session (interns) or from the admin's choice -
    identity is never read from the request body here.
    """
    settings = config_service.get_report_settings(conn)
    work_date, today = parse_date(work_date_s), today_date()
    check_date_allowed(intern, work_date, today, settings, role)
    if not isinstance(raw_tasks, list):
        raise ValidationError("tasks must be a list")
    if role == "intern" and not raw_tasks:
        raise ValidationError("Add at least one row of completed work before submitting")
    if len(raw_tasks) > settings["max_tasks_per_day"]:
        raise ValidationError(f"A daily report can hold at most {settings['max_tasks_per_day']} rows")
    if status is not None and status not in STATUSES:
        raise ValidationError("Invalid status")
    index = config_service.load_form_index(conn)
    ds, now = work_date.isoformat(), now_str()
    _begin(conn)
    try:
        existing = conn.execute("SELECT * FROM wr_reports WHERE intern_id=? AND work_date=?", (intern["id"], ds)).fetchone()
        old_tasks = {t["id"]: t for t in report_tasks(conn, existing["id"])} if existing else {}
        allowed_inactive = {t["category_id"] for t in old_tasks.values()}
        for t in raw_tasks:                                  # a row saved without the old free-text annotation keeps it
            if isinstance(t, dict) and isinstance(t.get("id"), int) and t.get("id") in old_tasks and "annotation" not in t:
                t["annotation"] = old_tasks[t["id"]].get("annotation", "")
            for k in ("dataset_type", "comment"):            # a page opened before these two existed does not send them: keep them
                if isinstance(t, dict) and isinstance(t.get("id"), int) and t.get("id") in old_tasks and k not in t:
                    t[k] = old_tasks[t["id"]].get(k, "")
        columns = config_service.list_columns(conn)
        tasks = [validate_task(t, i, index, settings, allowed_inactive, columns, strict=(role == "intern")) for i, t in enumerate(raw_tasks)]
        ids = [t["id"] for t in tasks if t["id"] is not None]
        if len(ids) != len(set(ids)) or any(i not in old_tasks for i in ids):
            raise ValidationError("Invalid task reference")       # a task id that is not part of THIS report is never trusted
        prev = existing["status"] if existing else STATUS_PENDING
        if role == "intern":
            if prev == STATUS_ABSENT:
                raise ValidationError("This day was marked Absent by the admin - please contact the admin.", 409)
            if prev in SUBMITTED_STATUSES:
                if not settings["allow_intern_edit"]:
                    raise ValidationError("Submitted reports can no longer be edited", 403)
                new_status = prev
            else:
                new_status = compute_status(work_date, today)
        else:
            if status:
                if status in SUBMITTED_STATUSES and not tasks: raise ValidationError("A submitted status needs at least one task")
                if status == STATUS_PENDING and tasks: raise ValidationError("Remove the tasks first, or choose a submitted status")
                new_status = status
            elif tasks:
                new_status = prev if prev in SUBMITTED_STATUSES else compute_status(work_date, today)
            else:
                new_status = STATUS_ABSENT if prev == STATUS_ABSENT else STATUS_PENDING
        submitted_at = (existing["submitted_at"] if existing and existing["submitted_at"] else now) if new_status in SUBMITTED_STATUSES \
            else (existing["submitted_at"] if existing else None)
        if existing:
            rid = existing["id"]
            conn.execute("UPDATE wr_reports SET status=?, submitted_at=?, updated_at=? WHERE id=?", (new_status, submitted_at, now, rid))
        else:
            rid = conn.execute("INSERT INTO wr_reports(intern_id,work_date,status,submitted_at,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                               (intern["id"], ds, new_status, submitted_at, now, now)).lastrowid
        keep = set()
        for pos, t in enumerate(tasks, 1):
            metrics = list(t["metrics"])
            old = old_tasks.get(t["id"])
            if old and old["category_id"] == t["category_id"]:     # keep values of fields the admin has since disabled/removed
                metrics += [m for m in old["metrics"] if m["key"] not in t["active_keys"]]
            blob = json.dumps(metrics, ensure_ascii=False)
            if old:
                conn.execute("UPDATE wr_tasks SET position=?, category_id=?, category_name=?, work_description=?, work_metrics=?, annotation=?, annotation_time=?, work_time=?, project_id=?, project_name=?, extras=?, class_name=?, annotation_count=?, updated_at=? WHERE id=?",
                             (pos, t["category_id"], t["category_name"], t["description"], blob, t["annotation"], t["annotation_time"], t["work_time"], t["project_id"], t["project_name"], json.dumps(t["extras"]), t["class_name"], t["annotation_count"], now, t["id"]))
                keep.add(t["id"])
            else:
                conn.execute("INSERT INTO wr_tasks(report_id,position,category_id,category_name,work_description,work_metrics,annotation,annotation_time,work_time,project_id,project_name,extras,class_name,annotation_count,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                             (rid, pos, t["category_id"], t["category_name"], t["description"], blob, t["annotation"], t["annotation_time"], t["work_time"], t["project_id"], t["project_name"], json.dumps(t["extras"]), t["class_name"], t["annotation_count"], now, now))
        for tid in set(old_tasks) - keep:
            conn.execute("DELETE FROM wr_tasks WHERE id=?", (tid,))
        after = report_tasks(conn, rid)
        action = ("admin_edit_report" if role == "admin" else "edit_report") if existing and (old_tasks or role == "admin") else "submit_report"
        audit.log(conn, actor, action, "report", rid, intern["id"], ds,
                  {"status": [prev if existing else None, new_status], "before": _brief(old_tasks.values()), "after": _brief(after)})
        events.bump_change(conn)
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()
        raise ValidationError("A report for this date already exists - please reload and try again", 409)
    except Exception:
        conn.rollback()
        raise
    events.notify()
    return get_report(conn, intern["id"], ds)


def set_status(conn, intern, work_date_s, status, reason, actor):
    """Admin correction of a day's status (e.g. mark Absent, undo Absent, fix Late/Submitted)."""
    if status not in STATUSES:
        raise ValidationError("Invalid status")
    work_date, today = parse_date(work_date_s), today_date()
    settings = config_service.get_report_settings(conn)
    check_date_allowed(intern, work_date, today, settings, "admin")
    reason = clean_text(reason, "Reason", 300, required=(status == STATUS_ABSENT))
    ds, now = work_date.isoformat(), now_str()
    _begin(conn)
    try:
        r = conn.execute("SELECT * FROM wr_reports WHERE intern_id=? AND work_date=?", (intern["id"], ds)).fetchone()
        n_tasks = conn.execute("SELECT COUNT(*) FROM wr_tasks WHERE report_id=?", (r["id"],)).fetchone()[0] if r else 0
        if status in SUBMITTED_STATUSES and not n_tasks:
            raise ValidationError("There is no submitted work for this day - add tasks (edit the report) to make it Submitted")
        if status == STATUS_PENDING and n_tasks:
            raise ValidationError("This day has submitted work; edit the report instead of resetting it to Pending")
        prev = r["status"] if r else STATUS_PENDING
        if r:
            conn.execute("UPDATE wr_reports SET status=?, updated_at=? WHERE id=?", (status, now, r["id"]))
            rid = r["id"]
        else:
            rid = conn.execute("INSERT INTO wr_reports(intern_id,work_date,status,submitted_at,created_at,updated_at) VALUES(?,?,?,NULL,?,?)",
                               (intern["id"], ds, status, now, now)).lastrowid
        audit.log(conn, actor, "status_change", "report", rid, intern["id"], ds, {"from": prev, "to": status, "reason": reason})
        events.bump_change(conn)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    events.notify()
    return get_report(conn, intern["id"], ds)
