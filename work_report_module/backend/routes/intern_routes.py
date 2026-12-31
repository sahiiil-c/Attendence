"""Endpoints used from the attendance dashboard popup (interns, and admins for read-only views)."""
import calendar
import json
import sqlite3
import time
from datetime import date

from flask import Response, g, jsonify, request, send_file

from ..context import db_path, host_db, today as today_date
from ..models import ICONS, STATUSES
from ..services import config_service, events, register_service, report_service
from ..validators import ValidationError, parse_date
from ...exports.excel_export import build_workbook
from .common import access, body, err, int_arg, intern_endpoint

PREFIX = "/api/work-report"


def register_routes(bp):
    @bp.get(PREFIX + "/config")
    @access(gate=False)
    def config():
        conn, actor = host_db(), g.wr_actor
        button, rset = config_service.get_button_settings(conn), config_service.get_report_settings(conn)
        seq, cseq = events.read_seqs(conn)
        out = {"role": actor["role"], "today": today_date().isoformat(), "me": None,
               "button": {k: v for k, v in button.items() if actor["role"] == "admin" or k != "visible_to"},
               "report": rset, "statuses": STATUSES, "icons": list(ICONS), "seq": seq, "config_seq": cseq,
               "categories": config_service.form_categories(conn),
               "all_categories": config_service.list_categories(conn),
               "columns": config_service.list_columns(conn),
               "project_suggestions": config_service.project_suggestions(conn),
               "dataset_comment": True,          # this server stores the dataset type and the comment of a row
               "dataset_suggestions": config_service.dataset_suggestions(conn),
               "class_suggestions": config_service.class_suggestions(conn)}
        if actor["role"] == "intern":
            i = actor["intern"]
            lo, hi = report_service.date_bounds(i, rset, today_date())
            out["me"] = {"id": i["id"], "name": i["name"], "code": i["code"], "min_date": lo.isoformat(), "max_date": hi.isoformat()}
            out["button_visible"] = config_service.intern_has_access(i, button)
        else:
            out["button_visible"] = True
        return jsonify(out)

    @bp.get(PREFIX + "/me/report")
    @intern_endpoint("submit")
    def my_report():
        ds = parse_date(request.args.get("date") or today_date().isoformat()).isoformat()
        rep = report_service.get_report(host_db(), g.intern["id"], ds)
        return jsonify(report=rep, date=ds, extra_categories=report_service.extra_categories(host_db(), rep))

    @bp.post(PREFIX + "/me/report")
    @intern_endpoint("submit")
    def submit_report():
        j = body()                      # NOTE: any intern_id / name in the body is ignored - identity comes from the session
        rep = report_service.save_report(host_db(), g.intern, j.get("date") or today_date().isoformat(), j.get("tasks"),
                                         g.intern["name"], "intern")
        return jsonify(report=rep, message="Work report submitted" if rep["status"] == "Submitted" else "Work report submitted (late)")

    def _own_id():
        """An intern may only ever see their own work; admins (None) see everyone."""
        a = g.wr_actor
        return a["intern"]["id"] if a["role"] == "intern" else None

    def _filters():
        a = request.args
        today = today_date()
        if a.get("date"):
            d1 = d2 = parse_date(a["date"], "Date")
        elif a.get("from") or a.get("to"):
            d1, d2 = parse_date(a.get("from") or a.get("to"), "From"), parse_date(a.get("to") or a.get("from"), "To")
        else:
            y, m = int_arg("year", today.year, 2000, 2100), int_arg("month", today.month, 1, 12)
            d1, d2 = register_service.month_range(y, m)
        own = _own_id()
        return d1, d2, dict(include_future=a.get("future") == "1", entries_only=a.get("entries") == "1", show_missing=a.get("missing") == "1", intern_id=own if own is not None else int_arg("intern_id"),
                            category_id=int_arg("category_id"), status=a.get("status") or None, q=a.get("q"),
                            order="desc" if a.get("order") == "desc" else "asc")

    @bp.get(PREFIX + "/register")
    @access("register")
    def register():
        d1, d2, kw = _filters()
        rows, summary = register_service.build_register(host_db(), d1, d2, **kw)
        me = g.wr_actor["intern"]["id"] if g.wr_actor["intern"] is not None else None
        for r in rows:
            r["mine"] = r["intern_id"] == me
        seq, cseq = events.read_seqs(host_db())
        return jsonify(rows=rows, summary=summary, seq=seq, from_date=d1.isoformat(), to_date=d2.isoformat())

    @bp.get(PREFIX + "/me/export")
    @intern_endpoint("register")
    def my_export():
        """The intern's own work for one month as an Excel file (never anybody else's)."""
        today = today_date()
        y, m = int_arg("year", today.year, 2000, 2100), int_arg("month", today.month, 1, 12)
        d1, d2 = register_service.month_range(y, m)
        rows, _ = register_service.build_register(host_db(), d1, d2, include_future=False, order="asc", intern_id=g.intern["id"], entries_only=True)
        return send_file(build_workbook(y, m, rows, columns=config_service.list_columns(host_db()), flat_only=True), as_attachment=True,
                         download_name=f"my_work_{calendar.month_name[m]}_{y}.xlsx",
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    @bp.get(PREFIX + "/interns")
    @access("register")
    def interns():                       # name + public code only - no contact details, no credentials
        own = _own_id()
        if own is not None:              # an intern only gets their own entry
            rows = host_db().execute("SELECT id,code,name,active FROM interns WHERE id=?", (own,)).fetchall()
        else:
            rows = host_db().execute("SELECT id,code,name,active FROM interns ORDER BY name COLLATE NOCASE, code").fetchall()
        return jsonify(interns=[{"id": r["id"], "code": r["code"], "name": r["name"], "left": not r["active"]} for r in rows])

    @bp.get(PREFIX + "/history/<int:intern_id>")
    @access("register")
    def history(intern_id):
        own = _own_id()
        if own is not None and intern_id != own:
            return err("You can only see your own work", 403)
        info, rows, totals = register_service.history(host_db(), intern_id, int_arg("limit", 60, 1, 200), int_arg("offset", 0, 0))
        return jsonify(intern=info, rows=rows, totals=totals)

    @bp.get(PREFIX + "/recent")
    @access("register")
    def recent():
        return jsonify(rows=register_service.recent(host_db(), int_arg("limit", 8, 1, 30), intern_id=_own_id()))

    @bp.get(PREFIX + "/stream")
    @access("register", gate=True)
    def stream():
        """Server-Sent Events: pushes a 'change' event whenever any report or the configuration changes."""
        path = db_path()
        heartbeat = 10.0

        def gen():
            conn = sqlite3.connect(path, timeout=5)
            try:
                last, lastc = events.read_seqs(conn)
                local, ping = events.local_seq(), time.monotonic()
                yield "retry: 3000\n\n"
                yield f"event: ready\ndata: {json.dumps({'seq': last, 'config_seq': lastc})}\n\n"
                while True:
                    local = events.wait(local, 2.0)
                    seq, cseq = events.read_seqs(conn)
                    if (seq, cseq) != (last, lastc):
                        last, lastc, ping = seq, cseq, time.monotonic()
                        yield f"event: change\ndata: {json.dumps({'seq': seq, 'config_seq': cseq})}\n\n"
                    elif time.monotonic() - ping > heartbeat:
                        ping = time.monotonic()
                        yield ": ping\n\n"
            finally:
                conn.close()

        return Response(gen(), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"})
