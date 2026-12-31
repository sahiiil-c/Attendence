import functools
import json

from flask import g, jsonify, request, session

from ..context import host_db, intern_only
from ..services import config_service
from ..validators import ValidationError


def err(msg, code=400):
    return jsonify(error=msg), code


def body():
    j = request.get_json(silent=True)
    if not isinstance(j, dict):
        raise ValidationError("A JSON object body is required")
    return j


def int_arg(name, default=None, lo=None, hi=None):
    v = request.args.get(name)
    if v in (None, ""):
        return default
    try:
        i = int(v)
    except ValueError:
        raise ValidationError(f"{name} must be a whole number")
    if (lo is not None and i < lo) or (hi is not None and i > hi):
        raise ValidationError(f"{name} is out of range")
    return i


def current_actor():
    """Who is calling?  Reads the host's existing session; never a request-supplied identity."""
    if session.get("admin"):
        return {"role": "admin", "name": "admin", "intern": None}
    iid = session.get("intern")
    if iid:
        row = host_db().execute("SELECT * FROM interns WHERE id=? AND active=1", (iid,)).fetchone()
        if row:
            return {"role": "intern", "name": row["name"], "intern": row}
    return None


def access(section=None, gate=True):
    """Any logged-in admin or intern.  Interns are additionally held to the admin's button/section settings."""
    def deco(f):
        @functools.wraps(f)
        def w(*a, **k):
            actor = current_actor()
            if not actor:
                return err("Please log in", 401)
            if gate and actor["role"] == "intern":
                if not config_service.intern_has_access(actor["intern"], config_service.get_button_settings(host_db()), section):
                    return err("Work Report is not available for your account right now", 403)
            g.wr_actor = actor
            return f(*a, **k)
        return w
    return deco


def intern_endpoint(section):
    """Intern-only endpoint: reuses the host's own intern_required, then applies the admin's module settings."""
    def deco(f):
        def inner(*a, **k):
            if not config_service.intern_has_access(g.intern, config_service.get_button_settings(host_db()), section):
                return err("Work Report is not available for your account right now", 403)
            return f(*a, **k)
        inner.__name__ = f.__name__
        return functools.wraps(f)(intern_only(inner))
    return deco
