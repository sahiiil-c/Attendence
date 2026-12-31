"""The numbers behind the admin Overview and the Excel download.

Everything is computed on the spot from the real work rows (wr_tasks) - nothing is stored twice, so a new, edited or
deleted report is reflected the next time this runs.  Only the annotation COUNT is ever added up; other work is not counted
into it, and nothing is invented: a row without a count simply adds nothing.
"""
from datetime import date

from ..models import split_extras


def fetch_rows(conn, d1, d2, project=None):
    """Every row of work between two dates (inclusive), newest first, optionally only one project (case-insensitive)."""
    sql = ("SELECT t.id, t.annotation, t.annotation_time, t.annotation_count, t.class_name, t.work_description, t.work_time, "
           "t.extras, t.created_at, COALESCE(pj.name, t.project_name, '') AS project, rp.work_date, rp.intern_id, "
           "i.name AS intern_name, i.code AS intern_code "
           "FROM wr_tasks t JOIN wr_reports rp ON rp.id=t.report_id JOIN interns i ON i.id=rp.intern_id "
           "LEFT JOIN wr_projects pj ON pj.id=t.project_id WHERE rp.work_date BETWEEN ? AND ?")
    args = [d1.isoformat(), d2.isoformat()]
    if project:
        sql += " AND LOWER(COALESCE(pj.name, t.project_name, '')) = LOWER(?)"
        args.append(project)
    sql += " ORDER BY rp.work_date DESC, t.created_at DESC, t.id DESC"
    rows = [dict(r) for r in conn.execute(sql, args)]
    for r in rows:
        r["extras"], r["dataset_type"], r["comment"] = split_extras(r["extras"])
    return rows


def project_names(conn):
    """Every project that has any work (for the filter drop-down), one spelling per name."""
    seen = {}
    for (p,) in conn.execute("SELECT COALESCE(pj.name, t.project_name, '') FROM wr_tasks t LEFT JOIN wr_projects pj ON pj.id=t.project_id"):
        p = (p or "").strip()
        if p and p.lower() not in seen:
            seen[p.lower()] = p
    return sorted(seen.values(), key=str.lower)


def work_text(r):
    """The work description; an older entry that only has free-text annotation shows that text in front."""
    desc, ann = (r.get("work_description") or "").strip(), (r.get("annotation") or "").strip()
    if ann and r.get("annotation_count") is None:
        return f"{ann} - {desc}" if desc else ann
    return desc


def _date_display(iso):
    return date.fromisoformat(iso).strftime("%d/%m/%Y")


def overview(conn, d1, d2, project=None, recent_limit=25):
    rows = fetch_rows(conn, d1, d2, project)
    total = sum(r["annotation_count"] or 0 for r in rows)
    named, per = {}, {}
    for r in rows:
        p = (r["project"] or "").strip()
        if p:
            named.setdefault(p.lower(), p)
        label = p or "(no project)"
        slot = per.setdefault(label.lower(), [label, 0])
        slot[1] += r["annotation_count"] or 0
    by_project = sorted(({"project": v[0], "annotations": v[1], "percent": round(v[1] * 100.0 / total, 1) if total else 0.0}
                         for v in per.values() if v[1] > 0), key=lambda x: (-x["annotations"], x["project"].lower()))
    recent = [{"id": r["id"], "intern": r["intern_name"], "intern_code": r["intern_code"], "date": r["work_date"],
               "date_display": _date_display(r["work_date"]), "project": r["project"] or "", "class_name": r["class_name"] or "",
               "dataset_type": r["dataset_type"], "comment": r["comment"],
               "annotation_count": r["annotation_count"], "work": work_text(r), "duration": r["work_time"] or "",
               "submitted_at": r["created_at"]} for r in rows[:recent_limit]]
    return {"from": d1.isoformat(), "to": d2.isoformat(), "project": project or "",
            "kpis": {"total_annotations": total, "total_projects": len(named)},
            "by_project": by_project, "recent": recent, "rows": len(rows), "projects": project_names(conn)}


def project_class_summary(rows):
    """Project + class -> total annotations and how many different interns contributed."""
    acc = {}
    for r in rows:
        if r["annotation_count"] is None:
            continue
        p = (r["project"] or "").strip() or "(no project)"
        c = (r["class_name"] or "").strip() or "(no class)"
        slot = acc.setdefault((p.lower(), c.lower()), {"project": p, "class_name": c, "annotations": 0, "interns": set()})
        slot["annotations"] += r["annotation_count"]
        slot["interns"].add(r["intern_id"])
    return sorted(({"project": v["project"], "class_name": v["class_name"], "annotations": v["annotations"], "interns": len(v["interns"])}
                   for v in acc.values()), key=lambda x: (x["project"].lower(), x["class_name"].lower()))
