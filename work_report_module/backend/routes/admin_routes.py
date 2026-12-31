"""Admin-only endpoints: settings, categories, dynamic fields, register management, analytics, audit, Excel."""
import calendar

from flask import jsonify, request, send_file

from ..context import admin_only, host_db, today as today_date
from ..services import analytics_service, audit_service, config_service, overview_service, register_service, report_service
from ..validators import ValidationError, parse_date
from ...exports.excel_export import build_admin_workbook
from .common import body, int_arg

P = "/api/work-report/admin"
ACTOR = "admin"


def _intern(conn, intern_id):
    r = conn.execute("SELECT * FROM interns WHERE id=?", (intern_id,)).fetchone()
    if not r:
        raise ValidationError("Intern not found", 404)
    return r


def register_routes(bp):
    # ---- settings
    @bp.get(P + "/settings")
    @admin_only
    def get_settings():
        c = host_db()
        return jsonify(button=config_service.get_button_settings(c), report=config_service.get_report_settings(c))

    @bp.put(P + "/settings")
    @admin_only
    def put_settings():
        j, c = body(), host_db()
        if "button" in j: config_service.update_button_settings(c, j["button"] or {}, ACTOR)
        if "report" in j: config_service.update_report_settings(c, j["report"] or {}, ACTOR)
        return jsonify(button=config_service.get_button_settings(c), report=config_service.get_report_settings(c))

    # ---- categories
    @bp.get(P + "/categories")
    @admin_only
    def categories():
        return jsonify(categories=config_service.list_categories(host_db()))

    @bp.post(P + "/categories")
    @admin_only
    def category_create():
        return jsonify(category=config_service.create_category(host_db(), body(), ACTOR)), 201

    @bp.put(P + "/categories/<int:cid>")
    @admin_only
    def category_update(cid):
        return jsonify(category=config_service.update_category(host_db(), cid, body(), ACTOR))

    @bp.post(P + "/categories/reorder")
    @admin_only
    def category_reorder():
        config_service.reorder_categories(host_db(), body().get("ids"), ACTOR)
        return jsonify(categories=config_service.list_categories(host_db()))

    # ---- extra columns of the work report (the admin adds them, interns fill them on every row of work)
    @bp.get(P + "/columns")
    @admin_only
    def columns():
        return jsonify(columns=config_service.list_columns(host_db()))

    @bp.post(P + "/columns")
    @admin_only
    def column_create():
        return jsonify(column=config_service.create_column(host_db(), body(), ACTOR)), 201

    @bp.put(P + "/columns/<int:cid>")
    @admin_only
    def column_update(cid):
        return jsonify(column=config_service.update_column(host_db(), cid, body(), ACTOR))

    @bp.delete(P + "/columns/<int:cid>")
    @admin_only
    def column_delete(cid):
        config_service.delete_column(host_db(), cid, ACTOR)
        return jsonify(ok=True)

    @bp.post(P + "/columns/reorder")
    @admin_only
    def column_reorder():
        config_service.reorder_columns(host_db(), body().get("ids"), ACTOR)
        return jsonify(columns=config_service.list_columns(host_db()))

    # ---- fields
    @bp.get(P + "/fields")
    @admin_only
    def fields():
        cid = request.args.get("category_id", "all")
        if cid not in ("all", "global"):
            int_arg("category_id")
        return jsonify(fields=config_service.list_fields(host_db(), cid))

    @bp.post(P + "/fields")
    @admin_only
    def field_create():
        return jsonify(field=config_service.create_field(host_db(), body(), ACTOR)), 201

    @bp.put(P + "/fields/<int:fid>")
    @admin_only
    def field_update(fid):
        return jsonify(field=config_service.update_field(host_db(), fid, body(), ACTOR))

    @bp.delete(P + "/fields/<int:fid>")
    @admin_only
    def field_remove(fid):
        config_service.remove_field(host_db(), fid, ACTOR)
        return jsonify(ok=True)

    @bp.post(P + "/fields/reorder")
    @admin_only
    def field_reorder():
        config_service.reorder_fields(host_db(), body().get("ids"), ACTOR)
        return jsonify(ok=True)

    # ---- reports (view / edit any intern's report, correct statuses)
    @bp.get(P + "/reports/<int:intern_id>/<work_date>")
    @admin_only
    def report_get(intern_id, work_date):
        c = host_db()
        i = _intern(c, intern_id)
        ds = parse_date(work_date).isoformat()
        rep = report_service.get_report(c, intern_id, ds)
        return jsonify(report=rep, date=ds, intern={"id": i["id"], "name": i["name"], "code": i["code"]},
                       extra_categories=report_service.extra_categories(c, rep))

    @bp.put(P + "/reports/<int:intern_id>/<work_date>")
    @admin_only
    def report_put(intern_id, work_date):
        j, c = body(), host_db()
        rep = report_service.save_report(c, _intern(c, intern_id), work_date, j.get("tasks", []), ACTOR, "admin", status=j.get("status"))
        return jsonify(report=rep)

    @bp.post(P + "/status")
    @admin_only
    def status_set():
        j, c = body(), host_db()
        try:
            iid = int(j.get("intern_id"))
        except (TypeError, ValueError):
            raise ValidationError("intern_id is required")
        rep = report_service.set_status(c, _intern(c, iid), j.get("date"), j.get("status"), j.get("reason"), ACTOR)
        return jsonify(report=rep)

    # ---- analytics / audit / export
    def _ym():
        t = today_date()
        return int_arg("year", t.year, 2000, 2100), int_arg("month", t.month, 1, 12)

    @bp.get(P + "/analytics")
    @admin_only
    def analytics():
        y, m = _ym()
        return jsonify(analytics_service.monthly(host_db(), y, m))

    @bp.get(P + "/audit")
    @admin_only
    def audit():
        return jsonify(audit=audit_service.list_audit(host_db(), int_arg("limit", 100, 1, 500), int_arg("offset", 0, 0),
                                                      int_arg("intern_id"), request.args.get("action") or None))

    def _period():
        """?from=&to= (YYYY-MM-DD).  Older callers may still send ?year=&month= (the whole month).  Default: this month so far."""
        a = request.args
        today = today_date()
        if a.get("from") or a.get("to"):
            d1 = parse_date(a.get("from") or a.get("to"), "From")
            d2 = parse_date(a.get("to") or a.get("from"), "To")
        elif a.get("year") or a.get("month"):
            d1, d2 = register_service.month_range(*_ym())
        else:
            d1, d2 = today.replace(day=1), today
        if d1 > d2:
            raise ValidationError("'From' must not be after 'To'")
        if (d2 - d1).days > 400:
            raise ValidationError("Choose a period of at most 400 days")
        return d1, d2, (a.get("project") or "").strip()[:80]

    @bp.get(P + "/overview")
    @admin_only
    def overview():
        d1, d2, project = _period()
        return jsonify(overview_service.overview(host_db(), d1, d2, project))

    @bp.get(P + "/export")
    @admin_only
    def export():
        d1, d2, project = _period()
        conn = host_db()
        data = overview_service.fetch_rows(conn, d1, d2, project)
        name = f"work_report_{d1.isoformat()}_to_{d2.isoformat()}" + (f"_{''.join(ch if ch.isalnum() else '_' for ch in project)}" if project else "")
        return send_file(build_admin_workbook(d1, d2, project, data, columns=config_service.list_columns(conn)), as_attachment=True,
                         download_name=name + ".xlsx",
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
