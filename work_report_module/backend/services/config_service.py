"""Database-backed configuration: button/popup settings, report settings, categories, dynamic fields."""
import json
import sqlite3

from ..context import now_str
from ..models import DEFAULT_BUTTON_SETTINGS, DEFAULT_REPORT_SETTINGS, split_extras
from ..validators import ValidationError, validate_button_settings, validate_report_settings, validate_category, validate_field, validate_column
from ...database.seed import slug
from . import audit_service as audit, events


# ------------------------------------------------------------------ settings
def _load(conn, table, defaults):
    out = json.loads(json.dumps(defaults))
    for r in conn.execute(f"SELECT key,value FROM {table}"):
        if r["key"] in defaults:
            try: out[r["key"]] = json.loads(r["value"])
            except ValueError: pass
    return out


def get_button_settings(conn): return _load(conn, "wr_button_settings", DEFAULT_BUTTON_SETTINGS)
def get_report_settings(conn): return _load(conn, "wr_report_settings", DEFAULT_REPORT_SETTINGS)


def _save(conn, table, defaults, patch, actor, action):
    cur = _load(conn, table, defaults)
    changes = {k: v for k, v in patch.items() if cur.get(k) != v}
    if changes:
        for k, v in changes.items():
            conn.execute(f"INSERT OR REPLACE INTO {table}(key,value) VALUES(?,?)", (k, json.dumps(v)))
        audit.log(conn, actor, action, "settings", details={"old": {k: cur[k] for k in changes}, "new": changes})
        events.bump_config(conn)
        conn.commit(); events.notify()
    return _load(conn, table, defaults)


def update_button_settings(conn, payload, actor):
    return _save(conn, "wr_button_settings", DEFAULT_BUTTON_SETTINGS, validate_button_settings(payload), actor, "button_settings_update")


def update_report_settings(conn, payload, actor):
    return _save(conn, "wr_report_settings", DEFAULT_REPORT_SETTINGS, validate_report_settings(payload), actor, "report_settings_update")


def intern_has_access(intern, button, section=None):
    """May this intern use the module (button enabled, intern allowed, section enabled)?"""
    if not button["enabled"]: return False
    if button["visibility_mode"] == "selected" and intern["id"] not in button["visible_to"]: return False
    return button["sections"].get(section, True) if section else True


# ------------------------------------------------------------------ categories
def _cat(r): return {"id": r["id"], "name": r["name"], "status": r["status"], "sort_order": r["sort_order"]}


def list_categories(conn, include_archived=True):
    sql = "SELECT * FROM wr_categories" + ("" if include_archived else " WHERE status!='archived'") + " ORDER BY sort_order, id"
    return [_cat(r) for r in conn.execute(sql)]


def _name_taken(conn, name, exclude=None):
    r = conn.execute("SELECT id FROM wr_categories WHERE name=? AND id IS NOT ?", (name, exclude)).fetchone()
    return bool(r)


def create_category(conn, payload, actor):
    v = validate_category(payload)
    if _name_taken(conn, v["name"]): raise ValidationError("A category with this name already exists", 409)
    now = now_str()
    nxt = (conn.execute("SELECT COALESCE(MAX(sort_order),0) FROM wr_categories").fetchone()[0] or 0) + 10
    cur = conn.execute("INSERT INTO wr_categories(name,sort_order,status,created_at,updated_at) VALUES(?,?,'active',?,?)", (v["name"], nxt, now, now))
    audit.log(conn, actor, "category_create", "category", cur.lastrowid, details={"name": v["name"]})
    events.bump_config(conn); conn.commit(); events.notify()
    return _cat(conn.execute("SELECT * FROM wr_categories WHERE id=?", (cur.lastrowid,)).fetchone())


def update_category(conn, cid, payload, actor):
    old = conn.execute("SELECT * FROM wr_categories WHERE id=?", (cid,)).fetchone()
    if not old: raise ValidationError("Category not found", 404)
    v = validate_category(payload, partial=True)
    if not v: raise ValidationError("Nothing to update")
    if "name" in v and _name_taken(conn, v["name"], cid): raise ValidationError("A category with this name already exists", 409)
    sets = ", ".join(f"{k}=?" for k in v)
    conn.execute(f"UPDATE wr_categories SET {sets}, updated_at=? WHERE id=?", [*v.values(), now_str(), cid])
    audit.log(conn, actor, "category_update", "category", cid, details={"old": {k: old[k] for k in v}, "new": v})
    events.bump_config(conn); conn.commit(); events.notify()
    return _cat(conn.execute("SELECT * FROM wr_categories WHERE id=?", (cid,)).fetchone())


def _reorder(conn, table, ids, actor, entity, where="", args=()):
    if not isinstance(ids, list) or not ids: raise ValidationError("ids must be a non-empty list")
    ids = [int(i) for i in ids]
    existing = {r[0] for r in conn.execute(f"SELECT id FROM {table} {where}", args)}
    if not set(ids) <= existing: raise ValidationError("Unknown id in the list", 404)
    for pos, i in enumerate(ids, 1):
        conn.execute(f"UPDATE {table} SET sort_order=?, updated_at=? WHERE id=?" if table != "wr_field_options" else f"UPDATE {table} SET sort_order=? WHERE id=?",
                     (pos * 10, now_str(), i) if table != "wr_field_options" else (pos * 10, i))
    audit.log(conn, actor, f"{entity}_reorder", entity, details={"order": ids})
    events.bump_config(conn); conn.commit(); events.notify()


def reorder_categories(conn, ids, actor): _reorder(conn, "wr_categories", ids, actor, "category")


# ------------------------------------------------------------------ extra columns (the admin adds them)
def _column(r):
    return {"id": r["id"], "name": r["name"], "kind": r["kind"], "options": json.loads(r["options"] or "[]"),
            "required": bool(r["required"]), "sort_order": r["sort_order"]}


def list_columns(conn):
    return [_column(r) for r in conn.execute("SELECT * FROM wr_columns ORDER BY sort_order, id")]


def create_column(conn, payload, actor):
    v = validate_column(payload)
    if conn.execute("SELECT 1 FROM wr_columns WHERE name=?", (v["name"],)).fetchone():
        raise ValidationError("A column with this name already exists", 409)
    now = now_str()
    nxt = (conn.execute("SELECT COALESCE(MAX(sort_order),0) FROM wr_columns").fetchone()[0] or 0) + 10
    cur = conn.execute("INSERT INTO wr_columns(name,kind,options,required,sort_order,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                       (v["name"], v["kind"], json.dumps(v.get("options", [])), v.get("required", 0), nxt, now, now))
    audit.log(conn, actor, "column_create", "column", cur.lastrowid, details={"name": v["name"], "kind": v["kind"]})
    events.bump_config(conn); conn.commit(); events.notify()
    return _column(conn.execute("SELECT * FROM wr_columns WHERE id=?", (cur.lastrowid,)).fetchone())


def update_column(conn, cid, payload, actor):
    old = conn.execute("SELECT * FROM wr_columns WHERE id=?", (cid,)).fetchone()
    if not old: raise ValidationError("Column not found", 404)
    merged = {"name": old["name"], "kind": old["kind"], "options": json.loads(old["options"] or "[]"), "required": bool(old["required"])}
    merged.update({k: payload[k] for k in ("name", "kind", "options", "required") if k in payload})
    v = validate_column(merged)
    if conn.execute("SELECT 1 FROM wr_columns WHERE name=? AND id!=?", (v["name"], cid)).fetchone():
        raise ValidationError("A column with this name already exists", 409)
    conn.execute("UPDATE wr_columns SET name=?, kind=?, options=?, required=?, updated_at=? WHERE id=?",
                 (v["name"], v["kind"], json.dumps(v.get("options", [])), v.get("required", 0), now_str(), cid))
    audit.log(conn, actor, "column_update", "column", cid, details={"old": old["name"], "new": v["name"]})
    events.bump_config(conn); conn.commit(); events.notify()
    return _column(conn.execute("SELECT * FROM wr_columns WHERE id=?", (cid,)).fetchone())


def delete_column(conn, cid, actor):
    old = conn.execute("SELECT * FROM wr_columns WHERE id=?", (cid,)).fetchone()
    if not old: raise ValidationError("Column not found", 404)
    conn.execute("DELETE FROM wr_columns WHERE id=?", (cid,))
    audit.log(conn, actor, "column_delete", "column", cid, details={"name": old["name"]})
    events.bump_config(conn); conn.commit(); events.notify()


def reorder_columns(conn, ids, actor): _reorder(conn, "wr_columns", ids, actor, "column")


def class_suggestions(conn, limit=80):
    """Class names typed before (most used first) - offered while typing the class."""
    return [r[0] for r in conn.execute("SELECT class_name FROM wr_tasks WHERE class_name<>'' GROUP BY class_name COLLATE NOCASE ORDER BY COUNT(*) DESC, class_name LIMIT ?", (limit,))]


def dataset_suggestions(conn, limit=60):
    """Dataset types typed before (most used first) - offered while typing the dataset type."""
    seen = {}
    for (raw,) in conn.execute("SELECT extras FROM wr_tasks WHERE extras LIKE '%dataset_type%'"):
        d = split_extras(raw)[1]
        if d:
            seen.setdefault(d.lower(), [d, 0])[1] += 1
    return [v[0] for v in sorted(seen.values(), key=lambda v: (-v[1], v[0].lower()))][:limit]


def project_suggestions(conn, limit=60):
    """Project names typed before (most used first) - offered while typing the project."""
    return [r[0] for r in conn.execute("SELECT project_name FROM wr_tasks WHERE project_name<>'' GROUP BY project_name COLLATE NOCASE ORDER BY COUNT(*) DESC, project_name LIMIT ?", (limit,))]


# ------------------------------------------------------------------ fields
def _options(conn, field_id, active_only=True):
    sql = "SELECT * FROM wr_field_options WHERE field_id=?" + (" AND active=1" if active_only else "") + " ORDER BY sort_order, id"
    return [{"id": o["id"], "value": o["value"], "label": o["label"], "active": bool(o["active"])} for o in conn.execute(sql, (field_id,))]


def _field(conn, r, active_options_only=True):
    return {"id": r["id"], "category_id": r["category_id"], "key": r["field_key"], "label": r["label"], "type": r["field_type"],
            "required": bool(r["required"]), "config": json.loads(r["config"] or "{}"), "sort_order": r["sort_order"],
            "status": r["status"], "options": _options(conn, r["id"], active_options_only)}


def list_fields(conn, category_id="all", include_inactive=True):
    sql, args = "SELECT * FROM wr_fields WHERE 1=1", []
    if category_id == "global": sql += " AND category_id IS NULL"
    elif category_id != "all": sql += " AND category_id=?"; args.append(int(category_id))
    if not include_inactive: sql += " AND status='active'"
    else: sql += " AND status!='removed'"
    return [_field(conn, r, active_options_only=False) for r in conn.execute(sql + " ORDER BY category_id IS NOT NULL, category_id, sort_order, id", args)]


def _sync_options(conn, fid, options):
    existing = {o["value"]: o for o in conn.execute("SELECT * FROM wr_field_options WHERE field_id=?", (fid,))}
    keep = set()
    for pos, o in enumerate(options, 1):
        value = o.get("value") if o.get("value") in existing else None
        if value is None:                                      # new option: derive a unique stable value from its label
            base = slug(o["label"]); value, n = base, 2
            while value in existing or value in keep: value = f"{base}_{n}"; n += 1
        keep.add(value)
        if value in existing:
            conn.execute("UPDATE wr_field_options SET label=?, sort_order=?, active=1 WHERE field_id=? AND value=?", (o["label"], pos * 10, fid, value))
        else:
            conn.execute("INSERT INTO wr_field_options(field_id,value,label,sort_order,active) VALUES(?,?,?,?,1)", (fid, value, o["label"], pos * 10))
    for value in existing:                                     # options dropped from the list are deactivated, never deleted
        if value not in keep: conn.execute("UPDATE wr_field_options SET active=0 WHERE field_id=? AND value=?", (fid, value))


def create_field(conn, payload, actor):
    v = validate_field(payload)
    cid = payload.get("category_id")
    if cid is not None:
        if not conn.execute("SELECT 1 FROM wr_categories WHERE id=?", (cid,)).fetchone(): raise ValidationError("Category not found", 404)
    base = slug(v["label"]); key, n = base, 2
    while conn.execute("SELECT 1 FROM wr_fields WHERE IFNULL(category_id,0)=IFNULL(?,0) AND field_key=?", (cid, key)).fetchone():
        key = f"{base}_{n}"; n += 1
    nxt = (conn.execute("SELECT COALESCE(MAX(sort_order),0) FROM wr_fields WHERE category_id IS ?", (cid,)).fetchone()[0] or 0) + 10
    now = now_str()
    cur = conn.execute("""INSERT INTO wr_fields(category_id,field_key,label,field_type,required,config,sort_order,status,created_at,updated_at)
                          VALUES(?,?,?,?,?,?,?,'active',?,?)""",
                       (cid, key, v["label"], v["field_type"], v.get("required", 0), json.dumps(v["config"]), nxt, now, now))
    if v.get("options"): _sync_options(conn, cur.lastrowid, v["options"])
    audit.log(conn, actor, "field_create", "field", cur.lastrowid, details={"label": v["label"], "type": v["field_type"], "category_id": cid})
    events.bump_config(conn); conn.commit(); events.notify()
    return _field(conn, conn.execute("SELECT * FROM wr_fields WHERE id=?", (cur.lastrowid,)).fetchone(), False)


def update_field(conn, fid, payload, actor):
    old = conn.execute("SELECT * FROM wr_fields WHERE id=? AND status!='removed'", (fid,)).fetchone()
    if not old: raise ValidationError("Field not found", 404)
    if "field_type" in payload and payload["field_type"] != old["field_type"]:
        raise ValidationError("A field's type cannot be changed - add a new field instead (history keeps the old one)")
    v = validate_field({**payload, "field_type": old["field_type"]}, partial=True)
    sets, args = [], []
    for col in ("label", "required", "status"):
        if col in v: sets.append(f"{col}=?"); args.append(v[col])
    if "config" in v: sets.append("config=?"); args.append(json.dumps({**json.loads(old["config"] or "{}"), **v["config"]} if payload.get("merge_config") else v["config"]))
    if sets: conn.execute(f"UPDATE wr_fields SET {', '.join(sets)}, updated_at=? WHERE id=?", [*args, now_str(), fid])
    if "options" in v:
        if old["field_type"] not in ("select", "multiselect"): raise ValidationError("Only dropdown / multi-select fields have options")
        if not v["options"]: raise ValidationError("Keep at least one option")
        _sync_options(conn, fid, v["options"])
    audit.log(conn, actor, "field_update", "field", fid, details={"old": {"label": old["label"], "required": old["required"], "status": old["status"]}, "new": {k: v[k] for k in v if k != "options"}})
    events.bump_config(conn); conn.commit(); events.notify()
    return _field(conn, conn.execute("SELECT * FROM wr_fields WHERE id=?", (fid,)).fetchone(), False)


def remove_field(conn, fid, actor):
    old = conn.execute("SELECT * FROM wr_fields WHERE id=? AND status!='removed'", (fid,)).fetchone()
    if not old: raise ValidationError("Field not found", 404)
    conn.execute("UPDATE wr_fields SET status='removed', updated_at=? WHERE id=?", (now_str(), fid))   # soft: history keeps its labels/values
    audit.log(conn, actor, "field_remove", "field", fid, details={"label": old["label"]})
    events.bump_config(conn); conn.commit(); events.notify()


def reorder_fields(conn, ids, actor): _reorder(conn, "wr_fields", ids, actor, "field", "WHERE status!='removed'")


# ------------------------------------------------------------------ what the intern form needs
def load_form_index(conn):
    """category_id -> {category, fields(active, with active options)}; includes inactive categories (for history/validation)."""
    fields = [_field(conn, r) for r in conn.execute("SELECT * FROM wr_fields WHERE status='active' ORDER BY sort_order, id")]
    glob = [f for f in fields if f["category_id"] is None]
    out = {}
    for c in conn.execute("SELECT * FROM wr_categories ORDER BY sort_order, id"):
        out[c["id"]] = {"category": _cat(c), "fields": glob + [f for f in fields if f["category_id"] == c["id"]]}
    return out


def form_categories(conn, include_ids=()):
    """Active categories (plus any extra ids, e.g. a disabled one already used in a report) in form-ready shape."""
    idx = load_form_index(conn)
    return [{"id": cid, "name": e["category"]["name"], "status": e["category"]["status"], "fields": e["fields"]}
            for cid, e in idx.items() if e["category"]["status"] == "active" or cid in include_ids]
