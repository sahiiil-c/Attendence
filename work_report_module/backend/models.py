"""Constants, defaults and (de)serialisation helpers shared by the services."""
import json

STATUS_PENDING, STATUS_SUBMITTED, STATUS_ABSENT, STATUS_LATE = "Pending", "Submitted", "Absent", "Submitted (Late)"
STATUSES = [STATUS_PENDING, STATUS_SUBMITTED, STATUS_LATE, STATUS_ABSENT]
SUBMITTED_STATUSES = (STATUS_SUBMITTED, STATUS_LATE)
FIELD_TYPES = ("text", "textarea", "number", "duration", "date", "select", "multiselect", "checkbox")
CATEGORY_STATUSES = ("active", "disabled", "archived")
ICONS = ("report", "clipboard", "briefcase", "edit", "list", "chart", "check", "file")

DEFAULT_BUTTON_SETTINGS = {
    "text": "Work Report",
    "enabled": True,
    "icon": "report",
    "popup_title": "Work Report",
    "popup_description": "Submit the work you have completed today. Only you can see your own entries.",
    "visibility_mode": "all",          # "all" interns, or "selected" interns (visible_to = list of intern ids)
    "visible_to": [],
    "sections": {"submit": True, "register": True},
    "show_on_mobile": True,
}
DEFAULT_REPORT_SETTINGS = {
    "simple_form": True,                # True: interns only write a work description. False: categories + dynamic fields
    "late_window_days": 7,              # how many past days an intern may still report (recorded as Submitted (Late))
    "allow_intern_edit": True,          # may an intern update their own submitted report
    "max_tasks_per_day": 10,
    "description_label": "Work description",
    "description_required": True,
    "description_min_length": 3,
    "description_max_length": 2000,
}


def fmt_date(iso):
    try:
        y, m, d = iso.split("-")
        return f"{d}/{m}/{y}"
    except Exception:
        return iso or ""


def fmt_duration(minutes):
    minutes = int(minutes)
    return f"{minutes // 60}h {minutes % 60:02d}m" if minutes >= 60 else f"{minutes}m"


def fmt_number(v):
    return str(int(v)) if float(v).is_integer() else f"{v:g}"


def display_value(ftype, value, options=None):
    """Human readable text for one stored metric value."""
    if value is None or value == "" or value == []:
        return ""
    if ftype == "number":
        return fmt_number(value)
    if ftype == "duration":
        return fmt_duration(value)
    if ftype == "date":
        return fmt_date(value)
    if ftype == "checkbox":
        return "Yes" if value else "No"
    labels = {o["value"]: o["label"] for o in (options or [])}
    if ftype == "select":
        return labels.get(value, str(value))
    if ftype == "multiselect":
        return ", ".join(labels.get(v, str(v)) for v in value)
    return str(value)


# Dataset type and Comment of a row are kept inside the existing wr_tasks.extras JSON (no extra database column).
# The admin's own columns use their numeric id as key, so these names can never clash with them.
EXTRA_DATASET, EXTRA_COMMENT = "dataset_type", "comment"


def split_extras(raw):
    """extras JSON of a row -> (the admin's column values, dataset type, comment)."""
    try:
        ex = json.loads(raw or "{}")
    except ValueError:
        ex = {}
    return ex, ex.pop(EXTRA_DATASET, ""), ex.pop(EXTRA_COMMENT, "")


def task_text(task):
    """One readable line for a task, e.g. ``Project: PNB | Class: person | Annotations: 100 (2 hrs) | Other works: checked labels (1 hr)``."""
    parts = []
    if task.get("project"):
        parts.append(f"Project: {task['project']}")
    if task.get("dataset_type"):
        parts.append(f"Dataset type: {task['dataset_type']}")
    if task.get("class_name"):
        parts.append(f"Class: {task['class_name']}")
    ann, at, cnt = task.get("annotation") or "", task.get("annotation_time") or "", task.get("annotation_count")
    if cnt is not None:
        parts.append(f"Annotations: {cnt}" + (f" ({at})" if at else ""))
    elif ann:                                            # an older free-text entry
        parts.append(f"Annotation: {ann}" + (f" ({at})" if at else ""))
    if task.get("comment"):
        parts.append(f"Comment: {task['comment']}")
    cat, desc, wt = task.get("category") or "", task.get("description") or "", task.get("work_time") or ""
    work = f"{cat} - {desc}" if cat and desc else (desc or cat)
    if work:
        parts.append(("Other works: " if parts else "") + work + (f" ({wt})" if wt else ""))
    bits = [f"{m['label']}: {m['display']}" for m in task.get("metrics", []) if m.get("display") not in ("", None)]
    return " | ".join(parts) + (f" [{'; '.join(bits)}]" if bits else "")


def task_to_dict(row):
    metrics = json.loads(row["work_metrics"] or "[]")
    keys = row.keys()
    extras, dataset, comment = split_extras(row["extras"] if "extras" in keys else "")
    t = {"id": row["id"], "position": row["position"], "category_id": row["category_id"],
         "category": row["category"], "description": row["work_description"], "metrics": metrics,
         "annotation": row["annotation"] if "annotation" in keys else "",
         "annotation_time": row["annotation_time"] if "annotation_time" in keys else "",
         "work_time": row["work_time"] if "work_time" in keys else "",
         "project_id": row["project_id"] if "project_id" in keys else None,
         "project": (row["project"] if "project" in keys else "") or "",
         "extras": extras, "dataset_type": dataset, "comment": comment,
         "class_name": (row["class_name"] if "class_name" in keys else "") or "",
         "annotation_count": row["annotation_count"] if "annotation_count" in keys else None,
         "created_at": row["created_at"] if "created_at" in keys else ""}
    t["text"] = task_text(t)
    return t
