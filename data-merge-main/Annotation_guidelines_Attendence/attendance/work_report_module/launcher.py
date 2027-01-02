"""One-call hook for launch.py - mounts the Work Report on the attendance app with its OWN database.

    from work_report_module.launcher import attach
    attach(attendance_module)          # the loaded attendance/app.py module (needs .app .db .admin_required .intern_required .DB_PATH)

* data file  : work_report_module/data/work_report.db   (override with the WORK_REPORT_DB environment variable)
* attendance.db is opened READ-ONLY (only to look up interns) - it is never written to.
* the Work Report button is injected into the attendance page automatically (no edit of index.html).
* if anything fails the attendance dashboard still starts normally.
"""
import traceback

from . import register


def _inject_loader(app):
    from flask import request

    @app.after_request
    def _wr_inject(resp):
        try:
            if (resp.status_code == 200 and resp.mimetype == "text/html" and not resp.direct_passthrough
                    and "/work-report" not in request.path):
                html = resp.get_data(as_text=True)
                tag = request.script_root + "/work-report/static/js/loader.js"
                if "work-report/static/js/loader.js" not in html and "</body>" in html:
                    resp.set_data(html.replace("</body>", '<script src="%s"></script></body>' % tag, 1))
        except Exception:
            pass
        return resp


def attach(att):
    try:
        path = register(att.app, att.db, att.admin_required, att.intern_required, att.DB_PATH)
        _inject_loader(att.app)
        print("Work Report module loaded - own database:", path)
        return True
    except Exception:
        print("WARNING: Work Report module NOT loaded (attendance is unaffected):")
        traceback.print_exc()
        return False
