"""Input validation. Every API payload passes through here before it reaches the database."""
import math
import re
from datetime import date

from .models import FIELD_TYPES, ICONS, CATEGORY_STATUSES, EXTRA_COMMENT, EXTRA_DATASET, display_value


class ValidationError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message, self.status = message, status


_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def parse_date(v, label="Date"):
    if not isinstance(v, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v.strip()):
        raise ValidationError(f"{label} must be a valid date (YYYY-MM-DD)")
    try:
        return date.fromisoformat(v.strip())
    except ValueError:
        raise ValidationError(f"{label} must be a valid date (YYYY-MM-DD)")


def clean_text(v, label, max_len, required=False, min_len=0):
    if v is None:
        v = ""
    if isinstance(v, bool) or not isinstance(v, (str, int, float)):
        raise ValidationError(f"{label} must be text")
    v = _CTRL.sub("", str(v)).strip()
    if required and not v:
        raise ValidationError(f"{label} is required")
    if v and len(v) < min_len:
        raise ValidationError(f"{label} must be at least {min_len} characters")
    if len(v) > max_len:
        raise ValidationError(f"{label} must be at most {max_len} characters")
    return v


def as_bool(v, label):
    if isinstance(v, bool):
        return v
    if v in (0, 1):
        return bool(v)
    raise ValidationError(f"{label} must be true or false")


def as_int(v, label, lo=None, hi=None):
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise ValidationError(f"{label} must be a whole number")
    try:
        f = float(v)
    except ValueError:
        raise ValidationError(f"{label} must be a whole number")
    if not math.isfinite(f) or not f.is_integer():
        raise ValidationError(f"{label} must be a whole number")
    i = int(f)
    if (lo is not None and i < lo) or (hi is not None and i > hi):
        raise ValidationError(f"{label} must be between {lo} and {hi}")
    return i


def as_number(v, label):
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise ValidationError(f"{label} must be a number")
    try:
        f = float(v)
    except ValueError:
        raise ValidationError(f"{label} must be a number")
    if not math.isfinite(f):
        raise ValidationError(f"{label} must be a number")
    return f


# ---------------------------------------------------------------- categories / fields
COLUMN_KINDS = ("text", "number", "dropdown")


def _options(raw):
    if isinstance(raw, str):
        raw = [x for x in re.split(r"[\n,;]", raw)]
    if not isinstance(raw, list):
        raise ValidationError("Options must be a list")
    out = []
    for o in raw:
        o = clean_text(o, "Option", 40)
        if o and o.lower() not in [x.lower() for x in out]:
            out.append(o)
    if len(out) > 30:
        raise ValidationError("A dropdown can have at most 30 options")
    return out


def validate_column(p, partial=False):
    """An extra column of the work report (the admin adds them; interns fill them on every row of work)."""
    out = {}
    if not partial or "name" in p:
        out["name"] = clean_text(p.get("name"), "Column name", 40, required=True)
    if not partial or "kind" in p:
        kind = p.get("kind", "text")
        if kind not in COLUMN_KINDS:
            raise ValidationError("Type must be text, number or dropdown")
        out["kind"] = kind
    if "options" in p or (not partial and out.get("kind") == "dropdown"):
        out["options"] = _options(p.get("options", []))
    if "required" in p:
        if not isinstance(p["required"], bool):
            raise ValidationError("required must be true or false")
        out["required"] = 1 if p["required"] else 0
    kind_now = out.get("kind")
    if kind_now == "dropdown" and not out.get("options"):
        raise ValidationError("A dropdown needs at least one option")
    return out


def validate_category(p, partial=False):
    out = {}
    if not partial or "name" in p:
        out["name"] = clean_text(p.get("name"), "Category name", 60, required=True)
    if "status" in p:
        if p["status"] not in CATEGORY_STATUSES:
            raise ValidationError("Category status must be active, disabled or archived")
        out["status"] = p["status"]
    return out


def _opt_number(v, label):
    return None if v in (None, "") else as_number(v, label)


def validate_field(p, partial=False):
    out = {}
    if not partial or "label" in p:
        out["label"] = clean_text(p.get("label"), "Field label", 80, required=True)
    if not partial:
        if p.get("field_type") not in FIELD_TYPES:
            raise ValidationError("Field type must be one of: " + ", ".join(FIELD_TYPES))
        out["field_type"] = p["field_type"]
    ftype = p.get("field_type")
    if "required" in p:
        out["required"] = int(as_bool(p["required"], "Required"))
    if "status" in p:
        if p["status"] not in ("active", "disabled"):
            raise ValidationError("Field status must be active or disabled (use DELETE to remove a field)")
        out["status"] = p["status"]
    if "config" in p or not partial:
        c = p.get("config") or {}
        if not isinstance(c, dict):
            raise ValidationError("Field configuration must be an object")
        cfg = {}
        if c.get("placeholder"):
            cfg["placeholder"] = clean_text(c["placeholder"], "Placeholder", 100)
        if c.get("help_text"):
            cfg["help_text"] = clean_text(c["help_text"], "Help text", 200)
        if ftype in ("text", "textarea") or (partial and "max_length" in c):
            cfg["max_length"] = as_int(c.get("max_length") or (200 if ftype == "text" else 1000), "Maximum length", 1, 5000)
        if ftype == "number" or (partial and ("min" in c or "max" in c or "decimal" in c)):
            cfg["min"], cfg["max"] = _opt_number(c.get("min"), "Minimum"), _opt_number(c.get("max"), "Maximum")
            if cfg["min"] is not None and cfg["max"] is not None and cfg["min"] > cfg["max"]:
                raise ValidationError("Minimum cannot be greater than maximum")
            cfg["decimal"] = as_bool(c.get("decimal", False), "Allow decimals")
        if ftype == "duration":
            cfg["max"] = as_int(c.get("max") or 1440, "Maximum minutes", 1, 1440)
        out["config"] = {k: v for k, v in cfg.items() if v is not None}
    if "options" in p or (not partial and ftype in ("select", "multiselect")):
        opts = p.get("options") or []
        if not isinstance(opts, list):
            raise ValidationError("Options must be a list")
        clean, seen = [], set()
        for o in opts:
            o = {"label": o} if isinstance(o, str) else o
            if not isinstance(o, dict):
                raise ValidationError("Each option must have a label")
            label = clean_text(o.get("label"), "Option label", 80, required=True)
            if label.lower() in seen:
                raise ValidationError(f"Duplicate option '{label}'")
            seen.add(label.lower())
            clean.append({"label": label, "value": o.get("value")})
        if not partial and ftype in ("select", "multiselect") and not clean:
            raise ValidationError("Add at least one option for a dropdown / multi-select field")
        out["options"] = clean
    return out


# ---------------------------------------------------------------- settings
def validate_button_settings(p):
    out = {}
    if "text" in p: out["text"] = clean_text(p["text"], "Button text", 30, required=True)
    if "enabled" in p: out["enabled"] = as_bool(p["enabled"], "Enabled")
    if "icon" in p:
        if p["icon"] not in ICONS: raise ValidationError("Icon must be one of: " + ", ".join(ICONS))
        out["icon"] = p["icon"]
    if "popup_title" in p: out["popup_title"] = clean_text(p["popup_title"], "Popup title", 80, required=True)
    if "popup_description" in p: out["popup_description"] = clean_text(p["popup_description"], "Popup description", 300)
    if "show_on_mobile" in p: out["show_on_mobile"] = as_bool(p["show_on_mobile"], "Show on mobile")
    if "visibility_mode" in p:
        if p["visibility_mode"] not in ("all", "selected"): raise ValidationError("Visibility must be 'all' or 'selected'")
        out["visibility_mode"] = p["visibility_mode"]
    if "visible_to" in p:
        if not isinstance(p["visible_to"], list): raise ValidationError("visible_to must be a list of intern ids")
        out["visible_to"] = sorted({as_int(x, "Intern id", 1) for x in p["visible_to"]})
    if "sections" in p:
        s = p["sections"]
        if not isinstance(s, dict): raise ValidationError("Sections must be an object")
        sec = {"submit": as_bool(s.get("submit", True), "Submit section"), "register": as_bool(s.get("register", True), "Register section")}
        if not (sec["submit"] or sec["register"]): raise ValidationError("At least one section must stay enabled")
        out["sections"] = sec
    return out


def validate_report_settings(p):
    out = {}
    if "simple_form" in p: out["simple_form"] = as_bool(p["simple_form"], "Simple form")
    if "late_window_days" in p: out["late_window_days"] = as_int(p["late_window_days"], "Late window (days)", 0, 60)
    if "allow_intern_edit" in p: out["allow_intern_edit"] = as_bool(p["allow_intern_edit"], "Allow intern edit")
    if "max_tasks_per_day" in p: out["max_tasks_per_day"] = as_int(p["max_tasks_per_day"], "Max tasks per day", 1, 30)
    if "description_label" in p: out["description_label"] = clean_text(p["description_label"], "Description label", 60, required=True)
    if "description_required" in p: out["description_required"] = as_bool(p["description_required"], "Description required")
    if "description_min_length" in p: out["description_min_length"] = as_int(p["description_min_length"], "Minimum description length", 0, 500)
    if "description_max_length" in p: out["description_max_length"] = as_int(p["description_max_length"], "Maximum description length", 50, 5000)
    return out


# ---------------------------------------------------------------- one task of a daily report
def validate_task(raw, idx, form_index, settings, allowed_inactive, columns=None, strict=False):
    """One row of the daily report: Project | Dataset type | Class | Annotation count | Time | Comment | Other works | Time (+ the admin's columns).

    Interns type the times themselves (free text such as "2 hrs" or "10:00-12:30").  A row needs an annotation
    or a work description (or both).  Categories / dynamic fields are no longer used.
    """
    n = f"Row {idx + 1}"
    if not isinstance(raw, dict):
        raise ValidationError(f"{n}: invalid row")
    ann = clean_text(raw.get("annotation"), f"{n}: Annotation", 200)           # older free-text entries are kept as they are
    ann_t = clean_text(raw.get("annotation_time"), f"{n}: Annotation time", 40)
    desc = clean_text(raw.get("description"), f"{n}: Other works", settings["description_max_length"],
                      min_len=settings["description_min_length"])
    work_t = clean_text(raw.get("work_time"), f"{n}: Work time", 40)
    cls = clean_text(raw.get("class_name"), f"{n}: Class", 80)
    raw_count, count = raw.get("annotation_count"), None
    if raw_count not in (None, ""):
        if isinstance(raw_count, bool) or not re.fullmatch(r"\d{1,7}", str(raw_count).strip()):
            raise ValidationError(f"{n}: the annotation count must be a whole number (0 or more)")
        count = int(str(raw_count).strip())
    if not ann and count is None and not desc:
        raise ValidationError(f"{n}: write the annotation count or the other works you did")
    if ann_t and not ann and count is None:
        raise ValidationError(f"{n}: the annotation time needs an annotation count")
    if work_t and not desc:
        raise ValidationError(f"{n}: the other works time needs the other works to be written")
    if strict and count and not cls:
        raise ValidationError(f"{n}: write the class you annotated")
    # project: plain text (suggestions come from what was typed before); interns must fill it, admin edits are lenient
    project = clean_text(raw.get("project"), f"{n}: Project", 80)
    if strict and not project:
        raise ValidationError(f"{n}: write the project")
    # the admin's extra columns
    given = raw.get("extras") if isinstance(raw.get("extras"), dict) else {}
    extras = {}
    for c in columns or []:
        v = given.get(str(c["id"]))
        v = "" if v is None else str(v).strip()
        if len(v) > 200:
            raise ValidationError(f"{n}: {c['name']} is too long (max 200 characters)")
        if not v:
            if strict and c["required"]:
                raise ValidationError(f"{n}: fill in {c['name']}")
            continue
        if c["kind"] == "number" and not re.fullmatch(r"-?\d+(\.\d+)?", v):
            raise ValidationError(f"{n}: {c['name']} must be a number")
        if c["kind"] == "dropdown" and v not in c["options"]:
            raise ValidationError(f"{n}: choose one of the options for {c['name']}")
        extras[str(c["id"])] = v
    for key, label, size in ((EXTRA_DATASET, "Dataset type", 80), (EXTRA_COMMENT, "Comment", 500)):
        v = clean_text(raw.get(key), f"{n}: {label}", size)
        if v:
            extras[key] = v
    task_id = raw.get("id")
    return {"id": task_id if isinstance(task_id, int) and not isinstance(task_id, bool) else None,
            "category_id": None, "category_name": "", "description": desc, "metrics": [], "active_keys": set(),
            "annotation": ann, "annotation_time": ann_t, "work_time": work_t,
            "project_id": None, "project_name": project, "extras": extras, "class_name": cls, "annotation_count": count}
