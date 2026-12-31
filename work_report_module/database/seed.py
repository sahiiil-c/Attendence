"""Default categories and form fields (seeded exactly once; afterwards the admin owns them)."""
import json
import re
from datetime import datetime

NUM = {"min": 0, "decimal": False}
# (label, type, required, config)
DEFAULT_CATEGORIES = [
    ("Image Annotation", [
        ("Images completed", "number", 1, NUM), ("Objects / bounding boxes annotated", "number", 0, NUM),
        ("Classes annotated", "number", 0, NUM)]),
    ("Data Labeling", [
        ("Files / images labelled", "number", 1, NUM), ("Labels completed", "number", 0, NUM),
        ("Categories used", "text", 0, {"max_length": 200})]),
    ("Quality Checking / Review", [
        ("Images reviewed", "number", 1, NUM), ("Errors identified", "number", 0, NUM),
        ("Corrections completed", "number", 0, NUM)]),
    ("Live Dashboard Monitoring", [
        ("Monitoring duration", "duration", 0, {"max": 1440}), ("Activities completed", "number", 0, NUM),
        ("Observations recorded", "number", 0, NUM)]),
    ("Data Cleaning", [
        ("Records / files cleaned", "number", 0, NUM), ("Dataset or source", "text", 0, {"max_length": 200})]),
    ("Testing / Bug Reporting", [
        ("Test cases executed", "number", 1, NUM), ("Tests passed", "number", 0, NUM),
        ("Bugs identified", "number", 0, NUM), ("Bugs fixed", "number", 0, NUM)]),
    ("Research", [
        ("Research topic", "text", 1, {"max_length": 200}), ("Activities completed", "number", 0, NUM),
        ("Findings or output", "textarea", 0, {"max_length": 1000})]),
    ("Development", [
        ("Module or feature worked on", "text", 1, {"max_length": 200}), ("Features completed", "number", 0, NUM),
        ("Work completed", "textarea", 0, {"max_length": 1000})]),
    ("Documentation", [
        ("Document or module worked on", "text", 1, {"max_length": 200}), ("Sections completed", "number", 0, NUM),
        ("Documentation completed", "textarea", 0, {"max_length": 1000})]),
    ("Other", [
        ("Metric name (optional)", "text", 0, {"max_length": 100}),
        ("Metric value (optional)", "number", 0, {"min": 0, "decimal": True})]),
]


def slug(label):
    s = re.sub(r"[^a-z0-9]+", "_", str(label).lower()).strip("_")
    return s[:40] or "field"


def seed_defaults(conn):
    if conn.execute("SELECT value FROM wr_meta WHERE key='seeded'").fetchone()[0] == "1":
        return
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for ci, (cname, fields) in enumerate(DEFAULT_CATEGORIES, 1):
        conn.execute("INSERT OR IGNORE INTO wr_categories(name,sort_order,status,created_at,updated_at) VALUES(?,?,?,?,?)",
                     (cname, ci * 10, "active", now, now))
        cid = conn.execute("SELECT id FROM wr_categories WHERE name=?", (cname,)).fetchone()[0]
        for fi, (label, ftype, req, cfg) in enumerate(fields, 1):
            conn.execute("""INSERT OR IGNORE INTO wr_fields(category_id,field_key,label,field_type,required,config,sort_order,status,created_at,updated_at)
                            VALUES(?,?,?,?,?,?,?,'active',?,?)""",
                         (cid, slug(label), label, ftype, req, json.dumps(cfg), fi * 10, now, now))
    conn.execute("UPDATE wr_meta SET value='1' WHERE key='seeded'")
