"""Intern Work Report module - an independent add-on for the Attendance dashboard.

Integration (own database - recommended, never touches attendance.db)::

    from work_report_module import register
    register(app, host_db, admin_required, intern_required, DB_PATH,
             work_report_db="/path/to/work_report.db")      # omit the path to use the default data/ folder

The module stores EVERYTHING in its own SQLite file (default: ``work_report_module/data/work_report.db``,
or the WORK_REPORT_DB environment variable).  attendance.db is only attached read-only to look up interns.

Legacy mode (tables inside attendance.db): call ``register(..., work_report_db=False)``.
"""
import os

from .backend.context import configure, close_own_db
from .backend.routes import create_blueprint
from .database.migrations import migrate

__all__ = ["register", "default_db_path"]


def default_db_path():
    return os.environ.get("WORK_REPORT_DB") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "work_report.db")


def register(app, host_db, admin_required, intern_required, db_path, work_report_db=None):
    separate = work_report_db is not False
    own = (work_report_db or default_db_path()) if separate else None
    if own:
        os.makedirs(os.path.dirname(os.path.abspath(own)), exist_ok=True)
    configure(host_db=host_db, admin_required=admin_required, intern_required=intern_required,
              db_path=db_path, wr_db=own, attendance_db=db_path if separate else None)
    app.register_blueprint(create_blueprint())
    if separate:
        app.teardown_appcontext(close_own_db)
    from .backend.context import host_db as _conn
    with app.app_context():
        migrate(_conn())
    from .backend.services.register_service import fill_status
    app.extensions["work_report_fill"] = lambda intern_id, d1, d2: fill_status(_conn(), d1, d2, intern_id).get(intern_id, {})
    return own
