"""Attendance System v2 - Flask + SQLite.
Run:  python app.py   ->  http://127.0.0.1:5000
Admin login defaults: admin / admin123  (override with ADMIN_USER / ADMIN_PASS env vars)
"""
import os, io, csv, sqlite3, calendar, re, threading
from datetime import datetime, date, timedelta
from functools import wraps
from flask import Flask, g, jsonify, request, session, render_template, send_file, Response
from werkzeug.security import generate_password_hash, check_password_hash
import openpyxl
from openpyxl.styles import PatternFill, Font, Alignment

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("DB_PATH", os.path.join(BASE, "attendance.db"))
ADMIN_USER = os.environ.get("ADMIN_USER", "admin")
ADMIN_PASS = os.environ.get("ADMIN_PASS", "AI_intern_data@123")
GRACE_MIN = int(os.environ.get("GRACE_MIN", 20))   # minutes forgiven before a day becomes "half day"
MONTHS = list(calendar.month_name)[1:]

app = Flask(__name__, template_folder=os.path.join(BASE, "templates"), static_folder=os.path.join(BASE, "static"))
app.secret_key = os.environ.get("SECRET_KEY", "change-this-secret-key")

SCHEMA = """
CREATE TABLE IF NOT EXISTS interns(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  code TEXT UNIQUE NOT NULL, name TEXT NOT NULL, password_hash TEXT NOT NULL,
  shift_start TEXT NOT NULL DEFAULT '09:00', shift_end TEXT NOT NULL DEFAULT '17:00',
  active INTEGER NOT NULL DEFAULT 1, joined TEXT NOT NULL, end_date TEXT,
  certificate_name TEXT NOT NULL DEFAULT '', personal_contact TEXT NOT NULL DEFAULT '',
  family_contact TEXT NOT NULL DEFAULT '', email TEXT NOT NULL DEFAULT '',
  duration_months INTEGER, planned_end_date TEXT, remark TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS punches(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  intern_id INTEGER NOT NULL REFERENCES interns(id),
  work_date TEXT NOT NULL, punch_in TEXT NOT NULL, punch_out TEXT,
  marked_by TEXT NOT NULL DEFAULT 'intern',
  UNIQUE(intern_id, work_date));
CREATE TABLE IF NOT EXISTS holidays(date TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS adjustments(  -- absent days the intern/admin chose to cover with excess present
  intern_id INTEGER NOT NULL, work_date TEXT NOT NULL, applied_by TEXT NOT NULL, applied_at TEXT NOT NULL,
  PRIMARY KEY(intern_id, work_date));
CREATE TABLE IF NOT EXISTS overrides(  -- admin overwrite of a day: replacement punch times and/or a forced status (P/H/A)
  intern_id INTEGER NOT NULL, work_date TEXT NOT NULL, status TEXT, punch_in TEXT, punch_out TEXT, reason TEXT,
  set_by TEXT NOT NULL, set_at TEXT NOT NULL, PRIMARY KEY(intern_id, work_date));
CREATE TABLE IF NOT EXISTS excess_grants(  -- manual +/- excess present days added by the admin
  id INTEGER PRIMARY KEY AUTOINCREMENT, intern_id INTEGER NOT NULL, work_date TEXT NOT NULL, days REAL NOT NULL,
  reason TEXT, set_by TEXT NOT NULL, set_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS admin_audit(  -- append-only trail of every admin overwrite
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, action TEXT NOT NULL, intern_id INTEGER, work_date TEXT, details TEXT);
CREATE TRIGGER IF NOT EXISTS admin_audit_no_delete BEFORE DELETE ON admin_audit
BEGIN SELECT RAISE(ABORT,'Audit records cannot be deleted'); END;
CREATE TRIGGER IF NOT EXISTS admin_audit_no_update BEFORE UPDATE ON admin_audit
BEGIN SELECT RAISE(ABORT,'Audit records cannot be edited'); END;
-- Punch records are append-only: no deletes, and only a missing punch_out may be filled in once.
CREATE TRIGGER IF NOT EXISTS punches_no_delete BEFORE DELETE ON punches
BEGIN SELECT RAISE(ABORT,'Punch records cannot be deleted'); END;
CREATE TRIGGER IF NOT EXISTS punches_no_update BEFORE UPDATE ON punches
WHEN OLD.punch_out IS NOT NULL OR NEW.punch_in<>OLD.punch_in OR NEW.intern_id<>OLD.intern_id OR NEW.work_date<>OLD.work_date
BEGIN SELECT RAISE(ABORT,'Punch records cannot be edited'); END;
"""

_db_lock = threading.Lock()

def ensure_db():
    """If attendance.db was deleted (or left empty) while the server is running, rebuild the empty schema
    on the next request - no restart needed. Existing data is never touched."""
    if os.path.exists(DB_PATH) and os.path.getsize(DB_PATH) > 0: return
    with _db_lock:
        if not os.path.exists(DB_PATH) or os.path.getsize(DB_PATH) == 0: init_db()

def db():
    if "db" not in g:
        ensure_db()
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db

@app.teardown_appcontext
def close_db(_):
    d = g.pop("db", None)
    if d: d.close()

def init_db():
    c = sqlite3.connect(DB_PATH); c.executescript(SCHEMA)
    cols = [r[1] for r in c.execute("PRAGMA table_info(punches)")]
    if "marked_by" not in cols:   # upgrade from version 1
        c.execute("ALTER TABLE punches ADD COLUMN marked_by TEXT NOT NULL DEFAULT 'intern'")
    intern_cols = [r[1] for r in c.execute("PRAGMA table_info(interns)")]
    migrations = {
        "certificate_name": "TEXT NOT NULL DEFAULT ''",
        "personal_contact": "TEXT NOT NULL DEFAULT ''",
        "family_contact": "TEXT NOT NULL DEFAULT ''",
        "email": "TEXT NOT NULL DEFAULT ''",
        "duration_months": "INTEGER",
        "planned_end_date": "TEXT",
        "remark": "TEXT NOT NULL DEFAULT ''",
    }
    if "end_date" not in intern_cols:
        c.execute("ALTER TABLE interns ADD COLUMN end_date TEXT")
        intern_cols.append("end_date")
    for col, decl in migrations.items():
        if col not in intern_cols:
            c.execute(f"ALTER TABLE interns ADD COLUMN {col} {decl}")
    # Backfill certificate name and planned end date for records created by older versions.
    c.execute("UPDATE interns SET certificate_name=name WHERE certificate_name='' OR certificate_name IS NULL")
    c.execute("UPDATE interns SET planned_end_date=end_date WHERE planned_end_date IS NULL AND end_date IS NOT NULL")
    c.commit(); c.close()

def admin_required(f):
    @wraps(f)
    def w(*a, **k):
        if not session.get("admin"): return jsonify(error="Admin login required"), 401
        return f(*a, **k)
    return w

def intern_required(f):
    @wraps(f)
    def w(*a, **k):
        i = db().execute("SELECT * FROM interns WHERE id=? AND active=1", (session.get("intern"),)).fetchone()
        if not i: return jsonify(error="Please log in"), 401
        g.intern = i
        return f(*a, **k)
    return w

def err(msg, code=400): return jsonify(error=msg), code
def valid_hhmm(value):
    """Strictly validate a 24-hour HH:MM time before storing it."""
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
        return False
    return True

def hm_to_min(s):
    if not valid_hhmm(s):
        raise ValueError("Time must be in valid HH:MM 24-hour format")
    h, m = s.split(":")
    return int(h) * 60 + int(m)

SCOPES = ("live", "left", "all")

def parse_scope():
    """Which interns to show: live (default), left (removed) or all."""
    v = request.args.get("scope", "live")
    if v not in SCOPES: raise ValueError("Choose live, left or all interns")
    return v

def parse_period_args():
    """Read and validate payroll year/month query arguments."""
    try:
        y = int(request.args.get("year", date.today().year))
        m = int(request.args.get("month", date.today().month))
        if not 2000 <= y <= 2100 or not 1 <= m <= 12:
            raise ValueError
        return y, m
    except (TypeError, ValueError):
        raise ValueError("Invalid payroll year or month")
def required_minutes(i): return max(hm_to_min(i["shift_end"]) - hm_to_min(i["shift_start"]) - GRACE_MIN, 1)
def fmt_dur(m): return f"{m // 60}h {m % 60:02d}m"
def num(x): return int(x) if float(x).is_integer() else round(float(x), 1)

def load_holidays():
    return {r["date"]: r["name"] for r in db().execute("SELECT date,name FROM holidays")}

def holiday_of(d, hol):
    """Festival holiday name set by admin, or 'Sunday'; None for a normal working day."""
    return hol.get(d.isoformat()) or ("Sunday" if d.weekday() == 6 else None)

# ---------------- attendance computation ----------------
def load_adj(iid):
    return {r["work_date"] for r in db().execute("SELECT work_date FROM adjustments WHERE intern_id=?", (iid,))}

def load_overrides(iid):
    return {r["work_date"]: r for r in db().execute("SELECT * FROM overrides WHERE intern_id=?", (iid,))}

def load_grants(iid):
    return db().execute("SELECT work_date, days FROM excess_grants WHERE intern_id=?", (iid,)).fetchall()

def audit(action, iid=None, ds=None, details=""):
    """Record an admin overwrite. Caller commits."""
    db().execute("INSERT INTO admin_audit(at,action,intern_id,work_date,details) VALUES(?,?,?,?,?)",
                 (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), action, iid, ds, details))

def payroll_period(year, month):
    """Return the company payroll cycle: 16th of previous month through 15th of this month."""
    end = date(year, month, 15)
    prev_last = end.replace(day=1) - timedelta(days=1)
    return date(prev_last.year, prev_last.month, 16), end

def period_key(d):
    """Payroll sheet key (year, month) for a date; dates from the 16th belong to next month's sheet."""
    if d.day >= 16:
        return (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
    return (d.year, d.month)

def cells_for(i, joined, pmap, year, month, today, hol, adj, forced=None, end_date=None):
    req = required_minutes(i)
    first, last = payroll_period(year, month)
    cells = []; tot = {"P": 0, "H": 0, "A": 0, "AX": 0, "HOL": 0, "OT": 0}; credit = 0.0
    d = first
    while d <= last:
        ds = d.isoformat(); p = pmap.get(ds); hname = holiday_of(d, hol)
        c = {"n": d.day, "date": ds, "dow": "MTWTFSS"[d.weekday()], "holiday": hname,
             "s": "", "in": None, "out": None, "mins": None, "admin": False, "credit": 0, "forced": False}
        # The company sheet explicitly treats the days before an intern's join date
        # inside their first payroll cycle as absent, as requested.
        # Before the join date, default to absent in the first payroll cycle.
        # An explicit admin-marked punch is an intentional correction and must
        # be displayed instead of being hidden by the auto-absent rule.
        admin_override = bool(p and p["marked_by"] == "admin")
        if d < joined and not admin_override:
            # Auto-absence must not overwrite an excess-present adjustment.
            # In the joining payroll cycle, pre-joining dates are absent by
            # company policy; if an excess day is applied, show AX instead.
            if first <= joined <= last:
                c["s"] = "AX" if ds in adj else "A"
            else:
                # Dates before the joining payroll cycle stay blank unless an
                # adjustment already exists (for example, data migrated from an
                # earlier version); never hide an explicit adjustment.
                c["s"] = "AX" if ds in adj else ""
        elif p:
            c["in"] = p["punch_in"][11:16]; c["admin"] = p["marked_by"] == "admin"
            if p["punch_out"]:
                c["out"] = p["punch_out"][11:16]
                c["mins"] = int((datetime.fromisoformat(p["punch_out"]) - datetime.fromisoformat(p["punch_in"])).total_seconds() // 60)
            full = c["mins"] is not None and c["mins"] >= req
            if hname:
                if p["punch_out"]: c["s"] = "OT"; c["credit"] = 1 if full else 0.5
                elif d == today: c["s"] = "IN"
                else: c["s"] = "OT"; c["credit"] = 0.5
            elif p["punch_out"]: c["s"] = "P" if full else "H"
            else: c["s"] = "IN" if d == today else "H"
        elif hname: c["s"] = "HOL"
        elif d < today: c["s"] = "AX" if ds in adj else "A"
        f = (forced or {}).get(ds)
        if f:   # Admin-forced status (P / H / A / HOL) always wins over punches and auto rules.
            if f in ("A", "HOL"):
                c["in"] = c["out"] = c["mins"] = None
            c["s"] = f
            c["credit"] = 0; c["admin"] = True; c["forced"] = True
        elif end_date and d > end_date and not p and ds not in adj:
            c["s"] = ""   # after the internship end date nothing is auto-marked absent/holiday
        if c["s"] in tot: tot[c["s"]] += 1
        credit += c["credit"]; cells.append(c)
        d += timedelta(days=1)
    return cells, tot, credit

def month_iter(i, hol, adj, end, cap=None):
    """Walk payroll periods keyed by the month in which each period ends (16th-15th)."""
    today = date.today()
    pmap = {r["work_date"]: r for r in db().execute("SELECT * FROM punches WHERE intern_id=?", (i["id"],))}
    forced = {}
    for ds, o in load_overrides(i["id"]).items():   # admin overwrites replace the real punch for that day
        if o["punch_in"]:
            pmap[ds] = {"punch_in": f"{ds} {o['punch_in']}:00", "marked_by": "admin",
                        "punch_out": f"{ds} {o['punch_out']}:00" if o["punch_out"] else None}
        if o["status"]: forced[ds] = o["status"]
    grants = [(date.fromisoformat(r["work_date"]), r["days"]) for r in load_grants(i["id"])]
    joined = date.fromisoformat(i["joined"])
    end_date = date.fromisoformat(i["end_date"]) if i["end_date"] else None
    relevant_dates = [joined] + [date.fromisoformat(k) for k in pmap] + [date.fromisoformat(k) for k in forced] + [g_[0] for g_ in grants]
    start_key = min(period_key(d) for d in relevant_dates)
    y, m = min(start_key, cap or end); balance = 0.0
    while (y, m) <= end:
        cells, tot, earned = cells_for(i, joined, pmap, y, m, today, hol, adj, forced, end_date)
        earned += sum(dv for dd, dv in grants if period_key(dd) == (y, m))
        carry_in = balance; balance = carry_in + earned - tot["AX"]
        yield {"y": y, "m": m, "cells": cells, "tot": tot, "earned": earned, "used": tot["AX"], "carry_in": carry_in, "balance": balance}
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)

def month_view(i, year, month, hol):
    today = date.today(); adj = load_adj(i["id"]); end = max((year, month), period_key(today))
    target = last = None
    for r in month_iter(i, hol, adj, end, cap=(year, month)):
        if (r["y"], r["m"]) == (year, month): target = r
        last = r
    r = target; tot = r["tot"]
    effective = tot["P"] + 0.5 * tot["H"]; final = effective + r["used"]
    parts = []
    if r["earned"] > 0: parts.append(f"Excess Present +{num(r['earned'])}")
    if r["used"] > 0: parts.append(f"applied {num(r['used'])}")
    if r["balance"] > 0: parts.append(f"balance {num(r['balance'])}")
    status = ", ".join(parts) or "Regular"
    if tot["A"] > 0: status += f" | Uncovered absent {tot['A']}"
    stats = {"earned": num(r["earned"]), "carry_in": num(r["carry_in"]), "used": num(r["used"]), "uncovered": tot["A"],
             "effective": num(effective), "final": num(final), "balance": num(r["balance"]),
             "available": num(last["balance"]), "status": status}
    return r["cells"], tot, stats

def sheet_data(year, month, scope="live"):
    conn = db(); first, last = payroll_period(year, month); hol = load_holidays()
    # Only interns who punched in/out (or had a day marked/overwritten by the admin) in this payroll period are listed.
    # scope: "live" = active interns, "left" = removed interns (their working days are kept), "all" = both.
    f_, l_ = first.isoformat(), last.isoformat()
    cond = {"live": "active=1", "left": "active=0", "all": "1=1"}[scope]
    interns = conn.execute(
        f"SELECT * FROM interns WHERE {cond} AND ("
        "id IN (SELECT intern_id FROM punches WHERE work_date BETWEEN ? AND ?) "
        "OR id IN (SELECT intern_id FROM overrides WHERE work_date BETWEEN ? AND ?)) ORDER BY code",
        (f_, l_, f_, l_)).fetchall()
    days = []
    d = first
    while d <= last:
        days.append({"n": d.day, "date": d.isoformat(), "dow": "MTWTFSS"[d.weekday()], "holiday": holiday_of(d, hol)})
        d += timedelta(days=1)
    rows = []
    for i in interns:
        cells, tot, stats = month_view(i, year, month, hol)
        rows.append({"id": i["id"], "code": i["code"], "name": i["name"], "left": not i["active"],
                     "shift": f'{i["shift_start"]}-{i["shift_end"]}', "joined": i["joined"], "cells": cells, "totals": tot, "stats": stats})
    return {"year": year, "month": month, "period_start": first.isoformat(), "period_end": last.isoformat(), "days": days, "rows": rows}

def apply_excess(i, ds, by, force=False):
    """Manually spend one full day of excess on an absent working day.

    The immediate SQLite transaction serializes concurrent requests so two
    clicks cannot spend the same remaining excess balance at the same time.
    """
    try:
        d = date.fromisoformat(ds or "")
    except (ValueError, TypeError):
        return err("Select a valid date")

    conn = db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        hol, adj, today = load_holidays(), load_adj(i["id"]), date.today()
        key = period_key(d)
        cell = None
        for r in month_iter(i, hol, adj, key):
            if (r["y"], r["m"]) == key:
                cell = next((c for c in r["cells"] if c["date"] == ds), None)
                break
        if cell is None:
            conn.rollback()
            return err("No attendance sheet for that date")
        if cell["s"] == "AX":
            conn.rollback()
            return err("Excess is already applied to this day")
        if cell["s"] not in ("A", "H", "HOL"):
            conn.rollback()
            return err("Excess can only be applied to Absent, Half Day, or Holiday cells")

        end = max(key, period_key(today))
        short = lambda: any((r["y"], r["m"]) >= key and r["balance"] < -1e-9 for r in month_iter(i, hol, adj | {ds}, end, cap=key))
        forced_note = ""
        if short():
            conn.rollback()
            return err("Not enough excess present balance (1 full day of excess is needed)")
        conn.execute(
            "INSERT INTO adjustments(intern_id,work_date,applied_by,applied_at) VALUES(?,?,?,?)",
            (i["id"], ds, by, datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
        conn.commit()
        return jsonify(ok=True, message=f"Excess present applied to {ds} for {i['name']}")
    except sqlite3.IntegrityError:
        conn.rollback()
        return err("Excess is already applied to this day")
    except Exception:
        conn.rollback()
        raise

# ---------------- pages ----------------
@app.route("/")
def index(): return render_template("index.html")

# ---------------- intern API ----------------
@app.post("/api/intern/login")
def intern_login():
    j = request.get_json(force=True)
    i = db().execute("SELECT * FROM interns WHERE code=? AND active=1", (str(j.get("code", "")).strip(),)).fetchone()
    if not i or not check_password_hash(i["password_hash"], j.get("password", "")): return err("Invalid ID or password", 401)
    session["intern"] = i["id"]
    return jsonify(name=i["name"], code=i["code"])

@app.post("/api/intern/logout")
def intern_logout(): session.pop("intern", None); return jsonify(ok=True)

@app.post("/api/punch")
@intern_required
def punch():
    j = request.get_json(force=True); conn = db(); i = g.intern
    now = datetime.now(); ds = now.date().isoformat(); stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    row = conn.execute("SELECT * FROM punches WHERE intern_id=? AND work_date=?", (i["id"], ds)).fetchone()
    if j.get("action") == "in":
        if row: return err(f"Already punched in today at {row['punch_in'][11:16]}")
        conn.execute("INSERT INTO punches(intern_id,work_date,punch_in) VALUES(?,?,?)", (i["id"], ds, stamp)); conn.commit()
        return jsonify(message=f"Punched IN at {stamp[11:19]}")
    if j.get("action") == "out":
        if not row: return err("You have not punched in today")
        if row["punch_out"]: return err(f"Already punched out today at {row['punch_out'][11:16]}")
        conn.execute("UPDATE punches SET punch_out=? WHERE id=?", (stamp, row["id"])); conn.commit()
        mins = int((now - datetime.fromisoformat(row["punch_in"])).total_seconds() // 60)
        note = "" if mins >= required_minutes(i) else " - working hours incomplete, today counts as HALF DAY."
        return jsonify(message=f"Punched OUT at {stamp[11:19]} (worked {fmt_dur(mins)}){note}")
    return err("Invalid action")

@app.get("/api/intern/sheet")
@intern_required
def intern_sheet():
    try: y, m = parse_period_args()
    except ValueError as e: return err(str(e))
    cells, tot, stats = month_view(g.intern, y, m, load_holidays())
    return jsonify(name=g.intern["name"], code=g.intern["code"], shift=f'{g.intern["shift_start"]}-{g.intern["shift_end"]}',
                   year=y, month=m, cells=cells, totals=tot, stats=stats)

@app.post("/api/intern/apply")
@intern_required
def intern_apply():
    return apply_excess(g.intern, (request.get_json(force=True) or {}).get("date"), "intern")

# ---------------- admin API ----------------
@app.post("/api/admin/login")
def login():
    j = request.get_json(force=True)
    if j.get("username") == ADMIN_USER and j.get("password") == ADMIN_PASS:
        session["admin"] = True; return jsonify(ok=True)
    return err("Wrong admin ID or password", 401)

@app.post("/api/admin/logout")
def logout(): session.pop("admin", None); return jsonify(ok=True)

@app.get("/api/admin/me")
def me(): return jsonify(admin=bool(session.get("admin")))

@app.get("/api/admin/sheet")
@admin_required
def sheet():
    try: y, m = parse_period_args(); scope = parse_scope()
    except ValueError as e: return err(str(e))
    return jsonify(sheet_data(y, m, scope))

@app.get("/api/admin/interns")
@admin_required
def list_interns():
    return jsonify([intern_payload(r) for r in db().execute("SELECT * FROM interns WHERE active=1 ORDER BY code")])

def add_months(d, months):
    """Calendar-month arithmetic, clamping to the target month's final day."""
    months = int(months)
    idx = d.year * 12 + (d.month - 1) + months
    year, month0 = divmod(idx, 12)
    month = month0 + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))

def planned_last_date(start, duration_months):
    if duration_months < 1 or duration_months > 120:
        raise ValueError("Internship duration must be between 1 and 120 months")
    return add_months(start, duration_months) - timedelta(days=1)

def duration_label(start_text, end_text):
    """Inclusive calendar duration displayed as months + days, with total days."""
    if not start_text or not end_text:
        return ""
    try:
        start, end = date.fromisoformat(start_text), date.fromisoformat(end_text)
    except (TypeError, ValueError):
        return ""
    if end < start:
        return "0 days"
    exclusive_end = end + timedelta(days=1)
    months = max(0, (exclusive_end.year - start.year) * 12 + exclusive_end.month - start.month)
    while months and add_months(start, months) > exclusive_end:
        months -= 1
    while add_months(start, months + 1) <= exclusive_end:
        months += 1
    anchor = add_months(start, months)
    days = (exclusive_end - anchor).days
    total = (end - start).days + 1
    parts = []
    if months: parts.append(f"{months} month" + ("s" if months != 1 else ""))
    if days or not parts: parts.append(f"{days} day" + ("s" if days != 1 else ""))
    return f"{', '.join(parts)} ({total} days)"

def intern_payload(r):
    planned = r["planned_end_date"] if "planned_end_date" in r.keys() else None
    end = r["end_date"]
    actual_end = (end if not r["active"] and end else min(date.today().isoformat(), planned or end or date.today().isoformat()))
    return dict(code=r["code"], id=r["id"], name=r["name"], certificate_name=(r["certificate_name"] or r["name"]),
                personal_contact=r["personal_contact"], family_contact=r["family_contact"], email=r["email"],
                duration_months=r["duration_months"], shift_start=r["shift_start"], shift_end=r["shift_end"],
                joined=r["joined"], end_date=end, actual_last_working_date=(end if not r["active"] else None), planned_end_date=planned,
                working_duration=duration_label(r["joined"], actual_end), remark=r["remark"], active=r["active"])

@app.post("/api/admin/interns")
@admin_required
def add_intern():
    j = request.get_json(force=True); conn = db()
    code = str(j.get("code", "")).strip()
    name = str(j.get("certificate_name", j.get("name", ""))).strip()
    pw = j.get("password", "")
    personal = str(j.get("personal_contact", "")).strip()
    family = str(j.get("family_contact", "")).strip()
    email = str(j.get("email", "")).strip()
    remark = str(j.get("remark", "")).strip()
    if not code or not name or not pw: return err("Intern ID, certificate name and password are required")
    if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email): return err("Enter a valid email address")
    ss, se = j.get("shift_start", "09:00"), j.get("shift_end", "17:00")
    try:
        start_min, end_min = hm_to_min(ss), hm_to_min(se)
    except (ValueError, AttributeError): return err("Shift times must be valid 24-hour HH:MM values")
    if end_min <= start_min: return err("Shift end must be after shift start")
    try:
        sd = date.fromisoformat(str(j.get("start_date", "")).strip())
        duration = int(j.get("duration_months", 0))
        planned = planned_last_date(sd, duration)
    except (ValueError, TypeError): return err("Enter a valid start date and internship duration (1–120 months)")
    if conn.execute("SELECT 1 FROM interns WHERE code=?", (code,)).fetchone(): return err("This intern ID already exists")
    conn.execute("""INSERT INTO interns(code,name,password_hash,shift_start,shift_end,joined,end_date,
        certificate_name,personal_contact,family_contact,email,duration_months,planned_end_date,remark)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (code, name, generate_password_hash(pw), ss, se, sd.isoformat(), planned.isoformat(), name,
         personal, family, email, duration, planned.isoformat(), remark))
    conn.commit(); return jsonify(ok=True, planned_end_date=planned.isoformat())

@app.put("/api/admin/interns/<int:iid>")
@admin_required
def edit_intern(iid):
    j = request.get_json(force=True); conn = db()
    cur = conn.execute("SELECT * FROM interns WHERE id=?", (iid,)).fetchone()
    if not cur: return err("Intern not found", 404)
    ss, se = j.get("shift_start", cur["shift_start"]), j.get("shift_end", cur["shift_end"])
    try:
        start_min, end_min = hm_to_min(ss), hm_to_min(se)
    except (ValueError, AttributeError): return err("Shift times must be valid 24-hour HH:MM values")
    if end_min <= start_min: return err("Shift end must be after shift start")
    name = str(j.get("certificate_name", j.get("name", cur["certificate_name"] or cur["name"]))).strip()
    if not name: return err("Full name as per certificate is required")
    email = str(j.get("email", cur["email"] or "")).strip()
    if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email): return err("Enter a valid email address")
    try:
        sd = date.fromisoformat(str(j.get("start_date", cur["joined"])).strip())
        raw_duration = j.get("duration_months", cur["duration_months"])
        duration = int(raw_duration) if raw_duration not in (None, "") else None
        planned = planned_last_date(sd, duration) if duration is not None else (date.fromisoformat(cur["planned_end_date"]) if cur["planned_end_date"] else (date.fromisoformat(cur["end_date"]) if cur["end_date"] else None))
    except (ValueError, TypeError): return err("Enter a valid start date and internship duration (1–120 months)")
    # A planned end date is automatic. If the intern is already marked as left early,
    # keep the actual last working day; otherwise track the planned date as operational end.
    was_left_early = bool(not cur["active"] and cur["end_date"] and planned and cur["end_date"] < planned.isoformat())
    actual_end = cur["end_date"] if was_left_early else (planned.isoformat() if planned else cur["end_date"])
    conn.execute("""UPDATE interns SET name=?,certificate_name=?,personal_contact=?,family_contact=?,email=?,
        duration_months=?,planned_end_date=?,joined=?,end_date=?,shift_start=?,shift_end=?,remark=? WHERE id=?""",
        (name, name, str(j.get("personal_contact", cur["personal_contact"] or "")).strip(),
         str(j.get("family_contact", cur["family_contact"] or "")).strip(), email, duration,
         planned.isoformat() if planned else None, sd.isoformat(), actual_end, ss, se,
         str(j.get("remark", cur["remark"] or "")).strip(), iid))
    if j.get("password"): conn.execute("UPDATE interns SET password_hash=? WHERE id=?", (generate_password_hash(j["password"]), iid))
    conn.commit(); return jsonify(ok=True, planned_end_date=planned.isoformat() if planned else None,
                                  working_duration=duration_label(sd.isoformat(), actual_end or date.today().isoformat()))

@app.delete("/api/admin/interns/<int:iid>")
@admin_required
def remove_intern(iid):
    # soft delete: login disabled and the intern moves to "Left interns". ALL their attendance data is kept and stays
    # visible on the sheet (filter "Removed interns" / "All"). Optional JSON {"end_date": "YYYY-MM-DD"} = last working day.
    conn = db(); i = conn.execute("SELECT * FROM interns WHERE id=?", (iid,)).fetchone()
    if not i: return err("Intern not found", 404)
    raw = (request.get_json(silent=True) or {}).get("end_date")
    today = date.today().isoformat()
    if raw:
        try: end = date.fromisoformat(str(raw).strip()).isoformat()
        except ValueError: return err("Last working day must be a valid date")
        if end < i["joined"]: return err("Last working day cannot be before the start date")
    else:
        end = i["end_date"] if i["end_date"] and i["end_date"] < today else today
    remark = str((request.get_json(silent=True) or {}).get("remark", i["remark"] or "")).strip()
    conn.execute("UPDATE interns SET active=0, end_date=?, remark=? WHERE id=?", (end, remark, iid))
    audit("remove_intern", iid, end, i["name"]); conn.commit(); return jsonify(ok=True, working_duration=duration_label(i["joined"], end))

@app.post("/api/admin/mark")
@admin_required
def admin_mark():
    """Admin marks attendance for an intern who forgot. Adds a record, or fills a missing punch-out. Never edits a complete record."""
    j = request.get_json(force=True); conn = db()
    i = conn.execute("SELECT * FROM interns WHERE id=? AND active=1", (j.get("intern_id"),)).fetchone()
    if not i: return err("Select an intern")
    try: d = date.fromisoformat(j.get("date", ""))
    except ValueError: return err("Select a valid date")
    if d > date.today(): return err("Cannot mark attendance for a future date")
    tin, tout = (j.get("in") or "").strip(), (j.get("out") or "").strip()
    for t in (tin, tout):
        if t and not valid_hhmm(t): return err("Time must be a valid 24-hour HH:MM value")
    ds = d.isoformat(); row = conn.execute("SELECT * FROM punches WHERE intern_id=? AND work_date=?", (i["id"], ds)).fetchone()
    if row:
        if row["punch_out"]: return err("This day already has a complete record - use 'Override a day' to change it")
        if not tout: return err(f"{i['name']} already punched in at {row['punch_in'][11:16]}. Enter the punch-out time to complete it")
        if f"{ds} {tout}:00" <= row["punch_in"]: return err("Punch-out must be after punch-in")
        conn.execute("UPDATE punches SET punch_out=?, marked_by='admin' WHERE id=?", (f"{ds} {tout}:00", row["id"]))
    else:
        if not tin: return err("Enter the punch-in time")
        if tout and tout <= tin: return err("Punch-out must be after punch-in")
        conn.execute("INSERT INTO punches(intern_id,work_date,punch_in,punch_out,marked_by) VALUES(?,?,?,?,'admin')",
                     (i["id"], ds, f"{ds} {tin}:00", f"{ds} {tout}:00" if tout else None))
    conn.commit(); return jsonify(ok=True, message=f"Attendance marked for {i['name']} on {ds}")

@app.post("/api/admin/attendance-edit")
@admin_required
def admin_attendance_edit():
    """Unified admin workflow: status override or punch creation/completion."""
    j = request.get_json(force=True); conn = db()
    i = conn.execute("SELECT * FROM interns WHERE id=?", (j.get("intern_id"),)).fetchone()
    if not i: return err("Select an intern")
    try: d = date.fromisoformat(j.get("date", ""))
    except (ValueError, TypeError): return err("Select a valid date")
    ds = d.isoformat(); tin, tout = (j.get("in") or "").strip(), (j.get("out") or "").strip()
    status = (j.get("status") or "").strip().upper()
    reason = str(j.get("reason", "")).strip()[:200]
    for t in (tin, tout):
        if t and not valid_hhmm(t): return err("Time must be a valid 24-hour HH:MM value")
    if status:
        if status not in ("P", "A", "H", "HOL"): return err("Status must be Present, Half day, Absent or Holiday")
        if tout and not tin: return err("Enter the punch-in time as well")
        if tin and tout and tout <= tin: return err("Punch-out must be after punch-in")
        if status in ("A", "HOL") and (tin or tout): return err("Absent or Holiday status cannot have punch times")
        if status in ("P", "H") and not tin and not tout:
            # Explicit status-only correction is allowed, including for removed interns and future dates.
            pass
        cur = conn.execute("DELETE FROM adjustments WHERE intern_id=? AND work_date=?", (i["id"], ds))
        # Clean up legacy auto-credits created by the old Force workflow, so a
        # status correction restores the original balance rather than leaving a grant behind.
        legacy = conn.execute("DELETE FROM excess_grants WHERE intern_id=? AND work_date=? AND reason='Auto-credit: admin forced apply'", (i["id"], ds))
        if cur.rowcount or legacy.rowcount:
            audit("remove_excess_during_override", i["id"], ds, f"excess adjustment/legacy forced credit removed for status={status}; balance restored")
        conn.execute("INSERT OR REPLACE INTO overrides(intern_id,work_date,status,punch_in,punch_out,reason,set_by,set_at) VALUES(?,?,?,?,?,?,?,?)",
                     (i["id"], ds, status, tin or None, tout or None, reason, "admin", datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
        audit("override_day", i["id"], ds, f"in={tin or '-'} out={tout or '-'} status={status} reason={reason or '-'}")
        conn.commit(); return jsonify(ok=True, message=f"Attendance status set to {status} for {i['name']} on {ds}; any excess used that day was returned to the balance")
    # Punch-time workflow: only active interns; punch records cannot be created in the future.
    if not i["active"]: return err("For a removed intern, choose an explicit attendance status instead of adding punch times")
    if d > date.today(): return err("Future dates can be pre-marked with an explicit status")
    if not tin and not tout: return err("Enter punch times or choose an attendance status")
    row = conn.execute("SELECT * FROM punches WHERE intern_id=? AND work_date=?", (i["id"], ds)).fetchone()
    if row:
        if row["punch_out"]: return err("This day already has a complete punch record. Choose a status to override it.")
        if not tout: return err(f"{i['name']} already punched in at {row['punch_in'][11:16]}. Enter punch-out to complete it")
        if f"{ds} {tout}:00" <= row["punch_in"]: return err("Punch-out must be after punch-in")
        conn.execute("UPDATE punches SET punch_out=?, marked_by='admin' WHERE id=?", (f"{ds} {tout}:00", row["id"]))
    else:
        if not tin: return err("Enter punch-in time for a new record")
        if tout and tout <= tin: return err("Punch-out must be after punch-in")
        conn.execute("INSERT INTO punches(intern_id,work_date,punch_in,punch_out,marked_by) VALUES(?,?,?,?,'admin')", (i["id"], ds, f"{ds} {tin}:00", f"{ds} {tout}:00" if tout else None))
    audit("admin_mark_attendance", i["id"], ds, f"in={tin or '-'} out={tout or '-'}")
    conn.commit(); return jsonify(ok=True, message=f"Attendance record saved for {i['name']} on {ds}")

@app.get("/api/admin/holidays")
@admin_required
def holidays():
    return jsonify([dict(r) for r in db().execute("SELECT * FROM holidays ORDER BY date")])

@app.post("/api/admin/holidays")
@admin_required
def add_holiday():
    j = request.get_json(force=True)
    try: d = date.fromisoformat(j.get("date", ""))
    except ValueError: return err("Select a valid date")
    if d.weekday() == 6: return err("Sundays are already holidays")
    name = str(j.get("name", "")).strip() or "Holiday"
    db().execute("INSERT OR REPLACE INTO holidays(date,name) VALUES(?,?)", (d.isoformat(), name)); db().commit()
    return jsonify(ok=True)

@app.delete("/api/admin/holidays/<ds>")
@admin_required
def del_holiday(ds):
    db().execute("DELETE FROM holidays WHERE date=?", (ds,)); db().commit(); return jsonify(ok=True)

@app.post("/api/admin/apply")
@admin_required
def admin_apply():
    j = request.get_json(force=True); conn = db()
    i = conn.execute("SELECT * FROM interns WHERE id=?", (j.get("intern_id"),)).fetchone()
    if not i: return err("Select an intern")
    if j.get("action") == "undo":
        ds = j.get("date", "")
        cur = conn.execute("DELETE FROM adjustments WHERE intern_id=? AND work_date=?", (i["id"], ds))
        legacy = conn.execute("DELETE FROM excess_grants WHERE intern_id=? AND work_date=? AND reason='Auto-credit: admin forced apply'", (i["id"], ds))
        if cur.rowcount or legacy.rowcount: audit("undo_excess", i["id"], ds, "adjustment removed and any legacy auto-credit reversed")
        conn.commit()
        return jsonify(ok=True, message="Excess removed from that day; balance restored") if cur.rowcount or legacy.rowcount else err("No excess was applied on that day")
    return apply_excess(i, j.get("date"), "admin", force=bool(j.get("force")))

# ---------------- admin overwrite ----------------
@app.post("/api/admin/override")
@admin_required
def admin_override():
    """Admin overwrites any day (even a complete record): replacement punch times and/or a forced status.
    The original punch rows are never altered; the override layer is applied on top and logged in admin_audit."""
    j = request.get_json(force=True); conn = db()
    i = conn.execute("SELECT * FROM interns WHERE id=?", (j.get("intern_id"),)).fetchone()
    if not i: return err("Select an intern")
    try: d = date.fromisoformat(j.get("date", ""))
    except (ValueError, TypeError): return err("Select a valid date")
    # Admin corrections are intentionally allowed on future dates too, so upcoming
    # days can be pre-marked as Present, Absent, Holiday, or Half day.
    tin, tout = (j.get("in") or "").strip(), (j.get("out") or "").strip()
    status = (j.get("status") or "").strip().upper()
    for t in (tin, tout):
        if t and not valid_hhmm(t): return err("Time must be a valid 24-hour HH:MM value")
    if status not in ("", "P", "H", "A", "HOL"): return err("Status must be Present, Half day, Absent or Holiday")
    if tout and not tin: return err("Enter the punch-in time as well")
    if tin and tout and tout <= tin: return err("Punch-out must be after punch-in")
    if not tin and not status: return err("Enter punch times or choose a status to override")
    if status in ("A", "HOL") and (tin or tout): return err("Absent or Holiday status cannot have punch times")
    if not tin and not status: return err("Enter punch times or choose a status to override")
    ds = d.isoformat(); reason = str(j.get("reason", "")).strip()[:200]
    # Correcting an excess-covered absence returns the spent excess day to the intern.
    if status:
        cur = conn.execute("DELETE FROM adjustments WHERE intern_id=? AND work_date=?", (i["id"], ds))
        if cur.rowcount:
            audit("remove_excess_during_override", i["id"], ds, f"excess adjustment removed for status={status}")
    conn.execute("INSERT OR REPLACE INTO overrides(intern_id,work_date,status,punch_in,punch_out,reason,set_by,set_at) VALUES(?,?,?,?,?,?,?,?)",
                 (i["id"], ds, status or None, tin or None, tout or None, reason, "admin", datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    audit("override_day", i["id"], ds, f"in={tin or '-'} out={tout or '-'} status={status or 'auto'} reason={reason or '-'}")
    conn.commit()
    return jsonify(ok=True, message=f"Day {ds} overwritten for {i['name']}")

@app.post("/api/admin/override/clear")
@admin_required
def admin_override_clear():
    j = request.get_json(force=True); conn = db(); ds = str(j.get("date", ""))
    cur = conn.execute("DELETE FROM overrides WHERE intern_id=? AND work_date=?", (j.get("intern_id"), ds))
    if not cur.rowcount: return err("No admin override exists on that day")
    audit("clear_override", j.get("intern_id"), ds, ""); conn.commit()
    return jsonify(ok=True, message=f"Override removed for {ds}; the original punches apply again")

# ---------------- total interns (live + left) ----------------
@app.get("/api/admin/interns/summary")
@admin_required
def interns_summary():
    r = db().execute("SELECT COUNT(*) t, COALESCE(SUM(active=1),0) a, COALESCE(SUM(active=0),0) l FROM interns").fetchone()
    return jsonify(all=r["t"], active=r["a"], left=r["l"])

@app.get("/api/admin/interns/export")
@admin_required
def interns_export():
    scope = request.args.get("scope", "all")
    where = {"all": "", "active": "WHERE active=1", "left": "WHERE active=0"}.get(scope)
    if where is None: return err("Choose all, active or left")
    rows = db().execute(f"SELECT * FROM interns {where} ORDER BY active DESC, code").fetchall()
    head = ["Intern ID", "Full Name as per Certificate", "Personal Contact", "Family Contact", "Email ID",
            "Internship Duration (Months)", "Start Date", "Planned Last Date", "Actual Last Working Date",
            "Working Duration", "Remark"] + (["Status"] if scope == "all" else [])
    table = [head]
    for r in rows:
        planned = r["planned_end_date"] or r["end_date"] or ""
        actual_end = (r["end_date"] if not r["active"] and r["end_date"] else min(date.today().isoformat(), planned or r["end_date"] or date.today().isoformat()))
        table.append([r["code"], r["certificate_name"] or r["name"], r["personal_contact"], r["family_contact"], r["email"],
                      r["duration_months"] if r["duration_months"] is not None else "", r["joined"], planned,
                      r["end_date"] if not r["active"] else "", duration_label(r["joined"], actual_end), r["remark"]] +
                     (["Live" if r["active"] else "Left"] if scope == "all" else []))
    buf = io.StringIO(); csv.writer(buf).writerows([[safe_csv(v) for v in row] for row in table])
    name = f"interns_{scope}_{date.today().isoformat()}.csv"
    return Response(buf.getvalue(), mimetype="text/csv", headers={"Content-Disposition": f"attachment; filename={name}"})

# ---------------- export ----------------
def shown_name(r):
    return r["name"] + (" (removed)" if r.get("left") else "")

def sheet_table(s):
    head = ["Intern ID", "Name"] + [d["date"] for d in s["days"]] + ["Present", "Half Day", "Absent", "Holidays", "Holiday Work (+)", "Excess Applied", "Final Present", "Excess Balance", "Status"]
    out = [head]
    for r in s["rows"]:
        t, st = r["totals"], r["stats"]
        cells = [(c["s"] + (f' {c["in"]}-{c["out"] or "--"}' if c["in"] else "")) for c in r["cells"]]
        out.append([r["code"], shown_name(r)] + cells + [t["P"], t["H"], t["A"] + t["AX"], t["HOL"] + t["OT"], st["earned"], st["used"], st["final"], st["balance"], st["status"]])
    return out

# HR sheet day cells: P / H / A / HOL only. Anything not listed (blank pre-join days) stays blank.
HR_CODE = {"P": "P", "IN": "P", "AX": "P",   # worked, or absence covered by excess -> P
           "H": "H",                          # half day stays H
           "A": "A",
           "HOL": "HD", "OT": "HD"}         # holiday (even if worked) -> HOL

class Formula(str):
    """A spreadsheet formula generated by this app (never user text) - exempt from the safe_csv '=' guard."""

def hr_sheet_table(s, scope="live"):
    """HR layout: Sr No, Interns Name, one column per payroll day (day-of-month only, 16..15),
    then Present, Absent, Holiday, Half Day, Total Working Days.
    Day cells hold only P, H, A or HOL (see HR_CODE) - no punch times.
    The five summary columns are live Excel formulas (COUNTIF over that row's day cells), as HR counts them:
      Total Working Days = COUNTIF(P) + COUNTIF(H)*0.5 + COUNTIF(HD)
    """
    nd = len(s["days"])
    first_col, last_col = openpyxl.utils.get_column_letter(3), openpyxl.utils.get_column_letter(2 + nd)   # C .. AF for 30 days
    head = ["Sr No", "Interns Name"] + [str(d["n"]) for d in s["days"]] + ["Present", "Absent", "Holiday", "Half Day", "Total Working Days"]
    out = [head]
    for n, r in enumerate(s["rows"], 1):
        rng = f"{first_col}{n + 1}:{last_col}{n + 1}"   # sheet row = data index + 1 (row 1 is the header)
        cnt = lambda code: f'COUNTIF({rng},"{code}")'
        out.append([n, shown_name(r) if scope == "all" else r["name"]] + [HR_CODE.get(c["s"], "") for c in r["cells"]] + [
            Formula("=" + cnt("P")), Formula("=" + cnt("A")), Formula("=" + cnt("HD")), Formula("=" + cnt("H")),
            Formula("=" + cnt("P") + "+" + cnt("H") + "*0.5+" + cnt("HD"))])
    return out

def safe_csv(value):
    """Protect against spreadsheet formula injection."""
    if isinstance(value, Formula): return value
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value

@app.get("/api/admin/export")
@admin_required
def export():
    try:
        y = int(request.args.get("year", date.today().year))
        if not 2000 <= y <= 2100: raise ValueError
    except (TypeError, ValueError):
        return err("Invalid export year")
    try: scope = parse_scope()
    except ValueError as e: return err(str(e))
    fmt = request.args.get("fmt", "xlsx")
    if fmt == "csv":
        try:
            m = int(request.args.get("month", date.today().month))
            if not 1 <= m <= 12: raise ValueError
        except (TypeError, ValueError):
            return err("Invalid export month")
        buf = io.StringIO()
        hr_view = request.args.get("view") == "hr"
        table = hr_sheet_table(sheet_data(y, m, scope), scope) if hr_view else sheet_table(sheet_data(y, m, scope))
        csv.writer(buf).writerows([[safe_csv(v) for v in row] for row in table])
        tag = "" if scope == "live" else f"_{scope}"
        name = f"attendance_HR_{MONTHS[m-1]}_{y}_16to15{tag}.csv" if hr_view else f"attendance_{MONTHS[m-1]}_{y}_16to15{tag}.csv"
        return Response(buf.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f"attachment; filename={name}"})
    wb = openpyxl.Workbook(); wb.remove(wb.active)
    fills = {"P": "C6EFCE", "H": "FFEB9C", "A": "FFC7CE", "HOL": "D9D9D9", "IN": "E2F0D9", "OT": "BDD7EE", "AX": "D9E8F7"}
    for m in range(1, 13):
        ws = wb.create_sheet(MONTHS[m - 1])
        table = sheet_table(sheet_data(y, m, scope))
        for r, row in enumerate(table, 1):
            ws.append(row)
            for c in ws[r]:
                if r == 1: c.font = Font(bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor="217346")
                elif isinstance(c.value, str) and c.value.split(" ")[0] in fills:
                    c.fill = PatternFill("solid", fgColor=fills[c.value.split(" ")[0]]); c.alignment = Alignment(horizontal="center")
        ws.column_dimensions["B"].width = 22; ws.freeze_panes = "C2"
        payroll_days = len(sheet_data(y, m, scope)["days"])
        for col in range(3, 3 + payroll_days): ws.column_dimensions[openpyxl.utils.get_column_letter(col)].width = 16
    bio = io.BytesIO(); wb.save(bio); bio.seek(0)
    return send_file(bio, as_attachment=True, download_name=f"attendance_payroll_periods_{y}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

init_db()
if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
