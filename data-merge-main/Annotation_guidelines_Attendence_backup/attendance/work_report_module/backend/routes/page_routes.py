"""Serves the module's own static assets and the standalone Admin Work Report Settings page."""
import os

from flask import send_from_directory

FRONTEND = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "frontend")
FRONTEND = os.path.abspath(FRONTEND)


def register_routes(bp):
    @bp.get("/work-report/static/<path:filename>")
    def wr_static(filename):
        resp = send_from_directory(FRONTEND, filename)
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @bp.get("/work-report/admin")
    def wr_admin_page():
        resp = send_from_directory(FRONTEND, "admin.html")
        resp.headers["Cache-Control"] = "no-cache"
        return resp
