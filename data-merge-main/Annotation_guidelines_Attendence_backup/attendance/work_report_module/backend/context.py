"""Integration interface between the host attendance app and this module.

The host passes in its own database accessor and its own auth decorators; the module never imports
the host application, so it stays independent and replaceable.
"""
import os
import sqlite3
from datetime import date, datetime
from functools import wraps
from pathlib import Path

from flask import g, has_app_context

_ctx = {}


def configure(**kw):
    _ctx.update(kw)


def _open_own_db():
    """SEPARATE-DATABASE MODE: a connection to the module's own work_report.db.

    The attendance database is attached READ-ONLY as ``att`` so the module can look up the interns
    (``FROM interns`` resolves to ``att.interns``).  Nothing can ever be written to attendance.db.
    """
    from ..database.migrations import migrate          # local import: migrations -> context is not circular
    own, att = _ctx["wr_db"], _ctx.get("attendance_db")
    conn = sqlite3.connect(Path(own).resolve().as_uri(), uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("PRAGMA foreign_keys=OFF")
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    except sqlite3.DatabaseError:
        pass
    migrate(conn)                      # first: the module's own tables, before anything else is attached
    if att:
        conn.execute("ATTACH DATABASE ? AS att", (Path(att).resolve().as_uri() + "?mode=ro",))
    return conn


def host_db():
    """The connection every service uses.

    Separate-database mode (``work_report_db`` given to register()): one connection per request to
    work_report.db (+ read-only view of the interns).  Legacy mode: the host's own connection.
    """
    if not _ctx.get("wr_db"):
        return _ctx["host_db"]()
    if not has_app_context():
        return _open_own_db()
    c = g.get("_wr_conn")
    if c is None:
        c = g._wr_conn = _open_own_db()
    return c


def close_own_db(_exc=None):
    c = g.pop("_wr_conn", None) if has_app_context() else None
    if c is not None:
        try:
            c.close()
        except sqlite3.Error:
            pass


def db_path():
    """File the live-refresh stream watches (the module's own database in separate mode)."""
    return _ctx.get("wr_db") or _ctx["db_path"]


def admin_only(f):
    @wraps(f)
    def w(*a, **k):
        return _ctx["admin_required"](f)(*a, **k)
    return w


def intern_only(f):
    @wraps(f)
    def w(*a, **k):
        return _ctx["intern_required"](f)(*a, **k)
    return w


def today():
    return date.today()


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
