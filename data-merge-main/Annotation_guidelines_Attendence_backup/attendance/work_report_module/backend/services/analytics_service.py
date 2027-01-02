"""Monthly analytics for the admin dashboard (computed from the same register the Excel export uses)."""
from collections import defaultdict

from ..context import today as today_date
from ..models import STATUSES, STATUS_SUBMITTED, STATUS_LATE, STATUS_PENDING, STATUS_ABSENT
from . import register_service


def by_project(conn, d1, d2):
    """How many rows of work (and by how many interns) each project got in the period."""
    sql = ("SELECT COALESCE(pj.name, NULLIF(t.project_name,''), '(no project)') AS project, COUNT(*) AS entries, "
           "COUNT(DISTINCT rp.intern_id) AS interns FROM wr_tasks t JOIN wr_reports rp ON rp.id=t.report_id "
           "LEFT JOIN wr_projects pj ON pj.id=t.project_id WHERE rp.work_date BETWEEN ? AND ? GROUP BY 1 ORDER BY 2 DESC, 1")
    return [{"project": r["project"], "entries": r["entries"], "interns": r["interns"]} for r in conn.execute(sql, (d1.isoformat(), d2.isoformat()))]


def monthly(conn, year, month):
    d1, d2 = register_service.month_range(year, month)
    rows, summary = register_service.build_register(conn, d1, d2, include_future=False)
    daily, by_intern, by_cat, metric_totals = {}, {}, defaultdict(lambda: {"tasks": 0, "reports": set()}), defaultdict(float)
    for r in rows:
        d = daily.setdefault(r["date"], {"date": r["date"], **{s: 0 for s in STATUSES}})
        d[r["status"]] += 1
        i = by_intern.setdefault(r["intern_id"], {"intern_id": r["intern_id"], "name": r["name"], "code": r["code"], **{s: 0 for s in STATUSES}})
        i[r["status"]] += 1
        for t in r["tasks"]:
            c = by_cat[t["category"] or "General"]; c["tasks"] += 1; c["reports"].add(r["report_id"])
            for m in t["metrics"]:
                if m["type"] == "number" and isinstance(m["value"], (int, float)):
                    metric_totals[(t["category"] or "General", m["label"])] += m["value"]
    for i in by_intern.values():
        due = i[STATUS_SUBMITTED] + i[STATUS_LATE] + i[STATUS_PENDING]
        i["rate"] = round(100 * (i[STATUS_SUBMITTED] + i[STATUS_LATE]) / due, 1) if due else None
    today_rows, _ = register_service.build_register(conn, today_date(), today_date())
    return {"year": year, "month": month, "summary": summary, "total_rows": len(rows),
            "today": {s: sum(1 for r in today_rows if r["status"] == s) for s in STATUSES},
            "daily": [daily[k] for k in sorted(daily)],
            "by_intern": sorted(by_intern.values(), key=lambda x: x["name"].lower()),
            "by_project": by_project(conn, d1, d2),
            "by_category": sorted(({"category": k, "tasks": v["tasks"], "reports": len(v["reports"])} for k, v in by_cat.items()), key=lambda x: -x["tasks"]),
            "metric_totals": sorted(({"category": c, "metric": m, "total": (int(t) if float(t).is_integer() else round(t, 2))} for (c, m), t in metric_totals.items()),
                                    key=lambda x: (x["category"], x["metric"]))}
