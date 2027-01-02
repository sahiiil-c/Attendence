"""Attendance System v2 - Flask + SQLite.
Run:  python app.py   ->  http://127.0.0.1:5000
Admin login defaults: admin / admin123  (override with ADMIN_USER / ADMIN_PASS env vars)
"""
import os, io, csv, json, sqlite3, calendar, re, threading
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
# Assigned OT duration in minutes. Default (unset): the intern's own shift length minus grace, i.e. a full OT day.
# Working less than this on an OT (holiday) day gives HOT (Halfday Over Time) instead of OT.
OT_MIN = int(os.environ["OT_MIN"]) if os.environ.get("OT_MIN") else None
STATUS_CODES = ("P", "A", "HOL", "H", "OT", "HOT")      # statuses the admin may set manually
STATUS_NAMES = {"P": "Present", "A": "Absent", "HOL": "Holiday", "H": "Half Day", "OT": "Over Time", "HOT": "Halfday Over Time"}
OT_CREDIT = {"OT": 1, "HOT": 0.5}                       # excess present earned by an OT / HOT day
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

def norm_time(value):
    """Admin-friendly time parser -> 'HH:MM' ('' when empty). Accepts 9:30, 09:30, 0930, 9.30, 09:30:00,
    9:30 PM, 9pm. Only the *format* is checked; there are no timing rules (any time of day is accepted)."""
    v = str(value or "").strip().upper().replace(".", ":").replace(" ", "")
    if not v: return ""
    m = re.fullmatch(r"(\d{1,2}):?(\d{2})?(?::\d{2})?(AM|PM|A:M:|P:M:)?", v)
    if not m: raise ValueError(f"'{value}' is not a valid time (use HH:MM)")
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "")[:1]
    if ap:
        if not 1 <= h <= 12: raise ValueError(f"'{value}' is not a valid time")
        h = (h % 12) + (12 if ap == "P" else 0)
    if h > 23 or mi > 59: raise ValueError(f"'{value}' is not a valid time (use HH:MM)")
    return f"{h:02d}:{mi:02d}"

def parse_date(value):
    """Accept the system format DD/MM/YYYY (also D/M/YYYY, DD-MM-YYYY) and ISO YYYY-MM-DD. Returns a date."""
    v = str(value or "").strip()
    m = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", v)
    if m: return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v): return date.fromisoformat(v)
    raise ValueError("Enter the date as DD/MM/YYYY")

def fmt_date(value):
    """Standard display format for the whole system: DD/MM/YYYY ('' for empty)."""
    if not value: return ""
    if isinstance(value, str):
        try: value = date.fromisoformat(value[:10])
        except ValueError: return value
    return value.strftime("%d/%m/%Y")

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
def ot_required_minutes(i): return OT_MIN if OT_MIN else required_minutes(i)
def worked_minutes(punch_in, punch_out):
    """Actual minutes between login and logout; a logout earlier than the login is taken as the next day."""
    mins = int((datetime.fromisoformat(punch_out) - datetime.fromisoformat(punch_in)).total_seconds() // 60)
    return mins + 1440 if mins < 0 else mins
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

def cells_for(i, joined, pmap, year, month, today, hol, adj, forced=None, end_date=None, ovt=None):
    req = required_minutes(i); ot_req = ot_required_minutes(i)
    first, last = payroll_period(year, month)
    cells = []; tot = {"P": 0, "H": 0, "A": 0, "AX": 0, "HOL": 0, "OT": 0, "HOT": 0}; credit = 0.0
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
                c["mins"] = worked_minutes(p["punch_in"], p["punch_out"])
            full = c["mins"] is not None and c["mins"] >= req
            if hname:
                # OT schedule (holiday work): the actual login->logout duration decides the code.
                # Worked the full assigned OT duration -> OT (+1 excess); logged out earlier -> HOT (+0.5).
                if p["punch_out"]:
                    c["s"] = "OT" if c["mins"] >= ot_req else "HOT"; c["credit"] = OT_CREDIT[c["s"]]
                elif d == today: c["s"] = "IN"
                else: c["s"] = "HOT"; c["credit"] = OT_CREDIT["HOT"]   # no logout recorded -> less than OT duration
            elif p["punch_out"]: c["s"] = "P" if full else "H"
            else: c["s"] = "IN" if d == today else "H"
        elif hname: c["s"] = "HOL"
        elif d < today: c["s"] = "AX" if ds in adj else "A"
        f = (forced or {}).get(ds)
        if f:   # Admin-forced status (P / A / HOL / H / OT / HOT) always wins over punches and auto rules.
            t_in, t_out = (ovt or {}).get(ds) or (None, None)
            if t_in or t_out:   # times typed by the admin are shown exactly as entered, whatever the status
                c["in"], c["out"] = t_in, t_out
                c["mins"] = worked_minutes(f"{ds} {t_in}:00", f"{ds} {t_out}:00") if t_in and t_out else None
            elif f in ("A", "HOL"):
                c["in"] = c["out"] = c["mins"] = None
            c["s"] = f
            c["credit"] = OT_CREDIT.get(f, 0); c["admin"] = True; c["forced"] = True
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
    forced = {}; ovt = {}
    for ds, o in load_overrides(i["id"]).items():   # admin overwrites replace the real punch for that day
        if o["punch_in"]:
            # set_by 'intern' = a later punch-out by the intern, not an admin correction
            by = pmap[ds]["marked_by"] if o["set_by"] == "intern" and ds in pmap else "admin"
            pmap[ds] = {"punch_in": f"{ds} {o['punch_in']}:00", "marked_by": by,
                        "punch_out": f"{ds} {o['punch_out']}:00" if o["punch_out"] else None}
        if o["status"]:
            forced[ds] = o["status"]
            if o["punch_in"] or o["punch_out"]: ovt[ds] = (o["punch_in"], o["punch_out"])
    grants = [(date.fromisoformat(r["work_date"]), r["days"]) for r in load_grants(i["id"])]
    joined = date.fromisoformat(i["joined"])
    end_date = date.fromisoformat(i["end_date"]) if i["end_date"] else None
    relevant_dates = [joined] + [date.fromisoformat(k) for k in pmap] + [date.fromisoformat(k) for k in forced] + [g_[0] for g_ in grants]
    start_key = min(period_key(d) for d in relevant_dates)
    y, m = min(start_key, cap or end); balance = 0.0
    while (y, m) <= end:
        cells, tot, earned = cells_for(i, joined, pmap, y, m, today, hol, adj, forced, end_date, ovt)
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
        rows.append({"id": i["id"], "code": i["code"], "name": i["name"], "left": not i["active"], "end_date": i["end_date"],
                     "shift": f'{i["shift_start"]}-{i["shift_end"]}', "joined": i["joined"], "cells": cells, "totals": tot, "stats": stats})
    return {"year": year, "month": month, "period_start": first.isoformat(), "period_end": last.isoformat(), "days": days, "rows": rows}

def apply_excess(i, ds, by, force=False):
    """Manually spend one full day of excess on an absent working day.

    The immediate SQLite transaction serializes concurrent requests so two
    clicks cannot spend the same remaining excess balance at the same time.
    """
    try:
        d = parse_date(ds); ds = d.isoformat()
    except (ValueError, TypeError):
        return err("Select a valid date (DD/MM/YYYY)")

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
        return jsonify(ok=True, message=f"Excess present applied to {fmt_date(ds)} for {i['name']}")
    except sqlite3.IntegrityError:
        conn.rollback()
        return err("Excess is already applied to this day")
    except Exception:
        conn.rollback()
        raise

# ---------------- pages ----------------
@app.route("/")
def index(): return render_template("index.html")

# ---------------- front page login: one form for interns and the admin ----------------
@app.post("/api/login")
def front_login():
    j = request.get_json(force=True); code, pw = str(j.get("id", "")).strip(), str(j.get("password", ""))
    session.pop("admin", None); session.pop("intern", None)
    if code == ADMIN_USER and pw == ADMIN_PASS:
        session["admin"] = True; return jsonify(role="admin")
    i = db().execute("SELECT * FROM interns WHERE code=? AND active=1", (code,)).fetchone()
    if not i or not check_password_hash(i["password_hash"], pw): return err("Wrong ID or password", 401)
    session["intern"] = i["id"]
    return jsonify(role="intern")

@app.get("/api/me")
def who_am_i():
    if session.get("admin"): return jsonify(role="admin")
    i = db().execute("SELECT name,code FROM interns WHERE id=? AND active=1", (session.get("intern"),)).fetchone()
    return jsonify(role="intern", name=i["name"], code=i["code"]) if i else jsonify(role=None)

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

def _save_later_punch_out(conn, iid, ds, tin, tout):
    """The punches table only lets a punch-out be written once, so a later one is kept in the existing overrides
    table with set_by='intern'. The first punch-out stays in punches. An admin's own override is never replaced."""
    cur = conn.execute(
        "INSERT INTO overrides(intern_id,work_date,status,punch_in,punch_out,reason,set_by,set_at) VALUES(?,?,NULL,?,?,?,'intern',?) "
        "ON CONFLICT(intern_id,work_date) DO UPDATE SET punch_in=excluded.punch_in, punch_out=excluded.punch_out, set_at=excluded.set_at "
        "WHERE overrides.set_by='intern'",
        (iid, ds, tin, tout, "Last punch-out of the day", datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    return cur.rowcount > 0

@app.post("/api/punch")
@intern_required
def punch():
    j = request.get_json(force=True); conn = db(); i = g.intern
    now = datetime.now(); ds = now.date().isoformat(); stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    row = conn.execute("SELECT * FROM punches WHERE intern_id=? AND work_date=?", (i["id"], ds)).fetchone()
    if j.get("action") == "in":
        if row: return jsonify(message=f"Already punched in. Your first punch-in at {row['punch_in'][11:16]} stays as today's login time.")
        try:
            conn.execute("INSERT INTO punches(intern_id,work_date,punch_in) VALUES(?,?,?)", (i["id"], ds, stamp)); conn.commit()
        except sqlite3.IntegrityError:   # double click / two tabs: the first request already punched in
            conn.rollback()
            row = conn.execute("SELECT * FROM punches WHERE intern_id=? AND work_date=?", (i["id"], ds)).fetchone()
            if not row: return err("Could not save the punch-in, please try again")
            return jsonify(message=f"Already punched in. Your first punch-in at {row['punch_in'][11:16]} stays as today's login time.")
        return jsonify(message=f"Punched IN at {stamp[11:19]}")
    if j.get("action") == "out":
        if not row: return err("You have not punched in today")
        if row["punch_out"]:   # punched out again: the last punch-out of the day counts
            if not _save_later_punch_out(conn, i["id"], ds, row["punch_in"][11:16], stamp[11:16]):
                conn.rollback(); return err("The admin has already set your attendance for today. Please contact the admin to change it.")
            audit("intern_punch_out_again", i["id"], ds, f"in={row['punch_in'][11:16]} out={stamp[11:16]}")
            conn.commit()
        else:
            conn.execute("UPDATE punches SET punch_out=? WHERE id=?", (stamp, row["id"])); conn.commit()
        mins = int((now - datetime.fromisoformat(row["punch_in"])).total_seconds() // 60)
        if holiday_of(now.date(), load_holidays()):   # OT schedule: actual duration decides OT or HOT
            note = " - OT (Over Time) completed." if mins >= ot_required_minutes(i) else \
                   " - logged out before the assigned OT duration, today counts as HOT (Halfday Over Time)."
        else:
            note = "" if mins >= required_minutes(i) else " - working hours incomplete, today counts as HALF DAY."
        return jsonify(message=f"Punched OUT at {stamp[11:19]} (worked {fmt_dur(mins)}){note}")
    return err("Invalid action")

@app.get("/api/intern/sheet")
@intern_required
def intern_sheet():
    try: y, m = parse_period_args()
    except ValueError as e: return err(str(e))
    cells, tot, stats = month_view(g.intern, y, m, load_holidays())
    mark_data_fill(g.intern["id"], cells)
    end = g.intern["planned_end_date"] or g.intern["end_date"]
    return jsonify(name=g.intern["name"], code=g.intern["code"], shift=f'{g.intern["shift_start"]}-{g.intern["shift_end"]}',
                   year=y, month=m, cells=cells, totals=tot, stats=stats,
                   internship={"start": g.intern["joined"], "end": end, "remaining": remaining_label(g.intern["joined"], end)})

def mark_data_fill(iid, cells):
    """Column G of the intern sheet: c['fill'] = 'filled' / 'missing' for each day worked, None when it does not apply.
    The lookup is registered by the Work Report module; without the module the column stays empty."""
    lookup = app.extensions.get("work_report_fill")
    days = {}
    if lookup:
        try: days = lookup(iid, cells[0]["date"], cells[-1]["date"])
        except sqlite3.Error: app.logger.exception("Work report lookup failed")
    for c in cells:
        d = days.get(c["date"]) or {}
        c["fill"], c["annotations"] = d.get("fill"), d.get("annotations")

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

def parse_duration(value):
    """Internship duration in months, entered by the admin (None when blank). It is informational only:
    the internship end date is entered separately and is never derived from it."""
    if value in (None, ""): return None
    try: n = int(str(value).strip())
    except ValueError: raise ValueError("Internship duration must be a whole number of months")
    if not 1 <= n <= 120: raise ValueError("Internship duration must be between 1 and 120 months")
    return n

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

def remaining_label(start_text, end_text):
    """Days left in the internship, counted from today to the end date."""
    if not end_text: return ""
    today, start, end = date.today(), date.fromisoformat(start_text), date.fromisoformat(end_text)
    if end < today: return "Completed"
    if end == today: return "Last day today"
    if start > today: return "Not started"
    n = (end - today).days
    return f"{n} day" + ("s" if n != 1 else "")

# ---------------- current passwords (admin only) ----------------
# attendance.db holds only one-way password hashes. The passwords the admin sets are also kept in this separate file
# so that they can be shown on the Interns tab. Readable only by the account that runs the server.
PASSWORD_FILE = os.environ.get("PASSWORD_FILE", os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), "intern_passwords.json"))
_pw_lock = threading.Lock()

def load_passwords():
    try:
        with open(PASSWORD_FILE, encoding="utf-8") as f: return json.load(f)
    except (FileNotFoundError, ValueError): return {}

def remember_password(iid, pw, pw_hash):
    """Keep the password next to the hash it belongs to, so a stale one is never shown."""
    with _pw_lock:
        data = load_passwords(); data[str(iid)] = {"password": pw, "hash": pw_hash}
        tmp = PASSWORD_FILE + ".tmp"
        if os.path.exists(tmp): os.remove(tmp)
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f: json.dump(data, f)
        os.replace(tmp, PASSWORD_FILE)

@app.get("/api/admin/passwords")
@admin_required
def current_passwords():
    saved = load_passwords(); out = {}
    for r in db().execute("SELECT id,password_hash FROM interns WHERE active=1"):
        s = saved.get(str(r["id"]))
        if s and s["hash"] == r["password_hash"]: out[r["id"]] = s["password"]
    resp = jsonify(out); resp.headers["Cache-Control"] = "no-store"
    return resp

def intern_payload(r):
    planned = r["planned_end_date"] if "planned_end_date" in r.keys() else None
    end = r["end_date"]
    actual_end = (end if not r["active"] and end else min(date.today().isoformat(), planned or end or date.today().isoformat()))
    return dict(code=r["code"], id=r["id"], name=r["name"], certificate_name=(r["certificate_name"] or r["name"]),
                personal_contact=r["personal_contact"], family_contact=r["family_contact"], email=r["email"],
                duration_months=r["duration_months"], shift_start=r["shift_start"], shift_end=r["shift_end"],
                joined=r["joined"], end_date=end, actual_last_working_date=(end if not r["active"] else None), planned_end_date=planned,
                working_duration=duration_label(r["joined"], actual_end),
                remaining_days=remaining_label(r["joined"], planned or end) if r["active"] else "", remark=r["remark"], active=r["active"])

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
    try:
        ss, se = norm_time(j.get("shift_start") or "09:00"), norm_time(j.get("shift_end") or "17:00")
        start_min, end_min = hm_to_min(ss), hm_to_min(se)
    except (ValueError, AttributeError): return err("Shift times must be valid 24-hour HH:MM values")
    if end_min <= start_min: return err("Shift end must be after shift start")
    # Start date, duration and end date are three independent admin entries: the end date is NOT calculated.
    try: sd = parse_date(j.get("start_date"))
    except (ValueError, TypeError): return err("Enter a valid internship start date (DD/MM/YYYY)")
    try: duration = parse_duration(j.get("duration_months"))
    except ValueError as e: return err(str(e))
    if duration is None: return err("Enter the internship duration (months)")
    try: planned = parse_date(j.get("end_date"))
    except (ValueError, TypeError): return err("Enter the internship end date (DD/MM/YYYY)")
    if planned < sd: return err("Internship end date cannot be before the start date")
    if conn.execute("SELECT 1 FROM interns WHERE code=?", (code,)).fetchone(): return err("This intern ID already exists")
    pw_hash = generate_password_hash(pw)
    cur = conn.execute("""INSERT INTO interns(code,name,password_hash,shift_start,shift_end,joined,end_date,
        certificate_name,personal_contact,family_contact,email,duration_months,planned_end_date,remark)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (code, name, pw_hash, ss, se, sd.isoformat(), planned.isoformat(), name,
         personal, family, email, duration, planned.isoformat(), remark))
    conn.commit(); remember_password(cur.lastrowid, pw, pw_hash)
    return jsonify(ok=True, planned_end_date=planned.isoformat())

@app.put("/api/admin/interns/<int:iid>")
@admin_required
def edit_intern(iid):
    j = request.get_json(force=True); conn = db()
    cur = conn.execute("SELECT * FROM interns WHERE id=?", (iid,)).fetchone()
    if not cur: return err("Intern not found", 404)
    try:
        ss, se = norm_time(j.get("shift_start") or cur["shift_start"]), norm_time(j.get("shift_end") or cur["shift_end"])
        start_min, end_min = hm_to_min(ss), hm_to_min(se)
    except (ValueError, AttributeError): return err("Shift times must be valid 24-hour HH:MM values")
    if end_min <= start_min: return err("Shift end must be after shift start")
    name = str(j.get("certificate_name", j.get("name", cur["certificate_name"] or cur["name"]))).strip()
    if not name: return err("Full name as per certificate is required")
    email = str(j.get("email", cur["email"] or "")).strip()
    if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email): return err("Enter a valid email address")
    try: sd = parse_date(j.get("start_date") or cur["joined"])
    except (ValueError, TypeError): return err("Enter a valid internship start date (DD/MM/YYYY)")
    try: duration = parse_duration(j.get("duration_months", cur["duration_months"]))
    except ValueError as e: return err(str(e))
    # The internship end date is whatever the admin typed. Changing the start date or the duration
    # never recalculates or modifies it.
    raw_end = j.get("end_date", cur["planned_end_date"] or cur["end_date"])
    try: planned = parse_date(raw_end) if raw_end else None
    except (ValueError, TypeError): return err("Enter a valid internship end date (DD/MM/YYYY)")
    if planned and planned < sd: return err("Internship end date cannot be before the start date")
    # A removed (left) intern keeps the actual last working day recorded at removal;
    # for a live intern the entered end date is also the operational end date.
    actual_end = cur["end_date"] if not cur["active"] else (planned.isoformat() if planned else cur["end_date"])
    conn.execute("""UPDATE interns SET name=?,certificate_name=?,personal_contact=?,family_contact=?,email=?,
        duration_months=?,planned_end_date=?,joined=?,end_date=?,shift_start=?,shift_end=?,remark=? WHERE id=?""",
        (name, name, str(j.get("personal_contact", cur["personal_contact"] or "")).strip(),
         str(j.get("family_contact", cur["family_contact"] or "")).strip(), email, duration,
         planned.isoformat() if planned else None, sd.isoformat(), actual_end, ss, se,
         str(j.get("remark", cur["remark"] or "")).strip(), iid))
    pw_hash = generate_password_hash(j["password"]) if j.get("password") else None
    if pw_hash: conn.execute("UPDATE interns SET password_hash=? WHERE id=?", (pw_hash, iid))
    conn.commit()
    if pw_hash: remember_password(iid, j["password"], pw_hash)
    return jsonify(ok=True, planned_end_date=planned.isoformat() if planned else None,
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
        try: end = parse_date(raw).isoformat()
        except ValueError: return err("Last working day must be a valid date (DD/MM/YYYY)")
        if end < i["joined"]: return err("Last working day cannot be before the start date")
    else:
        end = i["end_date"] if i["end_date"] and i["end_date"] < today else today
    remark = str((request.get_json(silent=True) or {}).get("remark", i["remark"] or "")).strip()
    conn.execute("UPDATE interns SET active=0, end_date=?, remark=? WHERE id=?", (end, remark, iid))
    audit("remove_intern", iid, end, i["name"]); conn.commit(); return jsonify(ok=True, working_duration=duration_label(i["joined"], end))

def _admin_day_input(j, conn):
    """Shared parsing for admin attendance entry: intern, date, free-form times, optional status."""
    i = conn.execute("SELECT * FROM interns WHERE id=?", (j.get("intern_id"),)).fetchone()
    if not i: raise ValueError("Select an intern")
    try: d = parse_date(j.get("date"))
    except (ValueError, TypeError): raise ValueError("Select a valid date (DD/MM/YYYY)")
    tin, tout = norm_time(j.get("in")), norm_time(j.get("out"))   # format only - any time of day is accepted
    status = (j.get("status") or "").strip().upper()
    status = {"PRESENT": "P", "ABSENT": "A", "HOLIDAY": "HOL", "HD": "H", "HALF": "H", "HALF DAY": "H", "OVERTIME": "OT"}.get(status, status)
    if status and status not in STATUS_CODES:
        raise ValueError("Status must be Present, Absent, Holiday, Half Day, OT or HOT")
    return i, d, d.isoformat(), tin, tout, status, str(j.get("reason", "")).strip()[:200]

def _save_override(conn, i, ds, status, tin, tout, reason):
    """Admin overwrite layer: original punch rows are never altered; logged in admin_audit."""
    if status:   # correcting a day returns any excess spent on it
        cur = conn.execute("DELETE FROM adjustments WHERE intern_id=? AND work_date=?", (i["id"], ds))
        legacy = conn.execute("DELETE FROM excess_grants WHERE intern_id=? AND work_date=? AND reason='Auto-credit: admin forced apply'", (i["id"], ds))
        if cur.rowcount or legacy.rowcount:
            audit("remove_excess_during_override", i["id"], ds, f"excess adjustment/legacy forced credit removed for status={status}; balance restored")
    conn.execute("INSERT OR REPLACE INTO overrides(intern_id,work_date,status,punch_in,punch_out,reason,set_by,set_at) VALUES(?,?,?,?,?,?,?,?)",
                 (i["id"], ds, status or None, tin or None, tout or None, reason, "admin", datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    audit("override_day", i["id"], ds, f"in={tin or '-'} out={tout or '-'} status={status or 'auto'} reason={reason or '-'}")

def _times_note(tin, tout):
    return f" ({tin or '--'} to {tout or '--'})" if tin or tout else ""

@app.post("/api/admin/mark")
@admin_required
def admin_mark():
    """Older endpoint kept for compatibility - same rules as the unified admin attendance entry."""
    return admin_attendance_edit()

@app.post("/api/admin/attendance-edit")
@admin_required
def admin_attendance_edit():
    """Unified admin manual attendance entry.
    - Any status: Present, Absent, Holiday, Half Day, OT (Over Time), HOT (Halfday Over Time).
    - Any times: no shift/grace rules, punch-out may be earlier than punch-in (taken as past midnight),
      times may be stored with any status, any date (past or future), live or removed interns.
    - With a status, the status is forced. Without one, the status is calculated from the times
      (holiday -> OT/HOT by actual duration, normal day -> Present/Half day)."""
    j = request.get_json(force=True); conn = db()
    try: i, d, ds, tin, tout, status, reason = _admin_day_input(j, conn)
    except ValueError as e: return err(str(e))
    when = fmt_date(d)
    if status:
        _save_override(conn, i, ds, status, tin, tout, reason); conn.commit()
        return jsonify(ok=True, message=f"{STATUS_NAMES[status]} ({status}) saved for {i['name']} on {when}{_times_note(tin, tout)}")
    if not tin and not tout: return err("Enter a time or choose an attendance status")
    row = conn.execute("SELECT * FROM punches WHERE intern_id=? AND work_date=?", (i["id"], ds)).fetchone()
    # Normal case: add a new punch record / fill a missing punch-out (same as before).
    if i["active"] and d <= date.today():
        if row and not row["punch_out"] and tout and (not tin or tin == row["punch_in"][11:16]) and f"{ds} {tout}:00" > row["punch_in"]:
            conn.execute("UPDATE punches SET punch_out=?, marked_by='admin' WHERE id=?", (f"{ds} {tout}:00", row["id"]))
            audit("admin_mark_attendance", i["id"], ds, f"in={row['punch_in'][11:16]} out={tout}")
            conn.commit(); return jsonify(ok=True, message=f"Punch-out {tout} saved for {i['name']} on {when}")
        if not row and tin and (not tout or tout > tin):
            conn.execute("INSERT INTO punches(intern_id,work_date,punch_in,punch_out,marked_by) VALUES(?,?,?,?,'admin')",
                         (i["id"], ds, f"{ds} {tin}:00", f"{ds} {tout}:00" if tout else None))
            audit("admin_mark_attendance", i["id"], ds, f"in={tin} out={tout or '-'}")
            conn.commit(); return jsonify(ok=True, message=f"Attendance saved for {i['name']} on {when}{_times_note(tin, tout)}")
    # Everything else (a complete record, a future date, a removed intern, an overnight shift, only a punch-out...)
    # is saved as an admin override instead of being refused.
    if not tin and row: tin = row["punch_in"][11:16]          # only the punch-out was typed: keep the recorded login
    if not tin: return err("Enter the punch-in time too, or choose an attendance status")
    _save_override(conn, i, ds, "", tin, tout, reason); conn.commit()
    return jsonify(ok=True, message=f"Attendance saved for {i['name']} on {when}{_times_note(tin, tout)}; status calculated from these times")

@app.get("/api/admin/holidays")
@admin_required
def holidays():
    return jsonify([dict(r) for r in db().execute("SELECT * FROM holidays ORDER BY date")])

@app.post("/api/admin/holidays")
@admin_required
def add_holiday():
    j = request.get_json(force=True)
    try: d = parse_date(j.get("date"))
    except (ValueError, TypeError): return err("Select a valid date (DD/MM/YYYY)")
    if d.weekday() == 6: return err("Sundays are already holidays")
    name = str(j.get("name", "")).strip() or "Holiday"
    db().execute("INSERT OR REPLACE INTO holidays(date,name) VALUES(?,?)", (d.isoformat(), name)); db().commit()
    return jsonify(ok=True)

@app.delete("/api/admin/holidays/<ds>")
@admin_required
def del_holiday(ds):
    try: ds = parse_date(ds).isoformat()
    except ValueError: return err("Select a valid date (DD/MM/YYYY)")
    db().execute("DELETE FROM holidays WHERE date=?", (ds,)); db().commit(); return jsonify(ok=True)

@app.post("/api/admin/apply")
@admin_required
def admin_apply():
    j = request.get_json(force=True); conn = db()
    i = conn.execute("SELECT * FROM interns WHERE id=?", (j.get("intern_id"),)).fetchone()
    if not i: return err("Select an intern")
    if j.get("action") == "undo":
        try: ds = parse_date(j.get("date")).isoformat()
        except (ValueError, TypeError): return err("Select a valid date (DD/MM/YYYY)")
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
    """Admin overwrites any day (even a complete record): replacement punch times and/or a forced status
    (P / A / HOL / H / OT / HOT). No timing rules apply. Original punch rows are never altered."""
    j = request.get_json(force=True); conn = db()
    try: i, d, ds, tin, tout, status, reason = _admin_day_input(j, conn)
    except ValueError as e: return err(str(e))
    if not tin and not tout and not status: return err("Enter punch times or choose a status to override")
    if not status and not tin: return err("Enter the punch-in time too, or choose a status")
    _save_override(conn, i, ds, status, tin, tout, reason); conn.commit()
    return jsonify(ok=True, message=f"Day {fmt_date(d)} overwritten for {i['name']}")

@app.post("/api/admin/override/clear")
@admin_required
def admin_override_clear():
    j = request.get_json(force=True); conn = db()
    try: d = parse_date(j.get("date")); ds = d.isoformat()
    except (ValueError, TypeError): return err("Select a valid date (DD/MM/YYYY)")
    cur = conn.execute("DELETE FROM overrides WHERE intern_id=? AND work_date=? AND set_by<>'intern'", (j.get("intern_id"), ds))
    if not cur.rowcount: return err("No admin override exists on that day")
    # The override may have replaced the intern's own later punch-out: bring that one back.
    last = conn.execute("SELECT details FROM admin_audit WHERE action='intern_punch_out_again' AND intern_id=? AND work_date=? ORDER BY id DESC LIMIT 1",
                        (j.get("intern_id"), ds)).fetchone()
    m = re.fullmatch(r"in=(\d\d:\d\d) out=(\d\d:\d\d)", last["details"]) if last else None
    if m: _save_later_punch_out(conn, j.get("intern_id"), ds, m.group(1), m.group(2))
    audit("clear_override", j.get("intern_id"), ds, ""); conn.commit()
    return jsonify(ok=True, message=f"Override removed for {fmt_date(d)}; the original punches and automatic status apply again")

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
                      r["duration_months"] if r["duration_months"] is not None else "", fmt_date(r["joined"]), fmt_date(planned),
                      fmt_date(r["end_date"]) if not r["active"] else "", duration_label(r["joined"], actual_end), r["remark"]] +
                     (["Live" if r["active"] else "Left"] if scope == "all" else []))
    buf = io.StringIO(); csv.writer(buf).writerows([[safe_csv(v) for v in row] for row in table])
    name = f"interns_{scope}_{date.today().isoformat()}.csv"
    return Response(buf.getvalue(), mimetype="text/csv", headers={"Content-Disposition": f"attachment; filename={name}"})

# ---------------- export ----------------
def shown_name(r):
    return r["name"] + (" (removed)" if r.get("left") else "")

def sheet_table(s):
    head = ["Intern ID", "Name"] + [fmt_date(d["date"]) for d in s["days"]] + ["Present", "Half Day", "Absent", "Holidays", "Holiday Work (+)", "Excess Applied", "Final Present", "Excess Balance", "Status"]
    out = [head]
    for r in s["rows"]:
        t, st = r["totals"], r["stats"]
        cells = [(c["s"] + (f' {c["in"] or "--"}-{c["out"] or "--"}' if c["in"] or c["out"] else "")) for c in r["cells"]]
        out.append([r["code"], shown_name(r)] + cells + [t["P"], t["H"], t["A"] + t["AX"], t["HOL"] + t["OT"] + t["HOT"], st["earned"], st["used"], st["final"], st["balance"], st["status"]])
    return out

# HR sheet day cells: P / H / A / HOL only. Anything not listed (blank pre-join days) stays blank.
# HR sheet day codes:
#   P   present (also excess-covered absence, day in progress, OT/HOT forced on a normal working day)
#   A   absent
#   H   half day
#   HD  Sunday (holiday on a Sunday, worked or not)
#   HOL holiday that is not a Sunday (festival / admin-marked holiday, worked or not)
#   NA  not applicable - day after the intern's internship end / last working date
HR_CODE = {"P": "P", "IN": "P", "AX": "P", "H": "H", "A": "A"}
HR_CODE_WORKDAY = {"OT": "P", "HOT": "H"}
HR_HOLIDAY_CODES = ("HD", "HOL")

def hr_code(c, end_date=None):
    d = date.fromisoformat(c["date"]); st = c["s"]
    if not st:
        return "NA" if end_date and c["date"] > end_date else ""
    if st == "HOL" or (st in HR_CODE_WORKDAY and c.get("holiday")):
        return "HD" if d.weekday() == 6 else "HOL"
    if st in HR_CODE_WORKDAY: return HR_CODE_WORKDAY[st]
    return HR_CODE.get(st, "")

class Formula(str):
    """A spreadsheet formula generated by this app (never user text) - exempt from the safe_csv '=' guard."""

def hr_rows(s, scope="live"):
    """[(sr_no, display name, [day codes])] for the HR sheet."""
    return [(n, shown_name(r) if scope == "all" else r["name"], [hr_code(c, r.get("end_date")) for c in r["cells"]])
            for n, r in enumerate(s["rows"], 1)]

def hr_sheet_table(s, scope="live"):
    """HR CSV layout: Sr No, Interns Name, one column per payroll day (16..15),
    then Present, Absent, Holiday, Half Day, Total Working Days (live COUNTIF formulas):
      Holiday = COUNTIF(HD) + COUNTIF(HOL);  Total Working Days = P + Holiday + H*0.5
    """
    nd = len(s["days"])
    first_col, last_col = openpyxl.utils.get_column_letter(3), openpyxl.utils.get_column_letter(2 + nd)
    head = ["Sr No", "Interns Name"] + [str(d["n"]) for d in s["days"]] + ["Present", "Absent", "Holiday", "Half Day", "Total Working Days"]
    out = [head]
    for n, name, codes in hr_rows(s, scope):
        rng = f"{first_col}{n + 1}:{last_col}{n + 1}"   # sheet row = data index + 1 (row 1 is the header)
        cnt = lambda code: f'COUNTIF({rng},"{code}")'
        hol = f'{cnt("HD")}+{cnt("HOL")}'
        out.append([n, name] + codes + [Formula("=" + cnt("P")), Formula("=" + cnt("A")), Formula("=" + hol),
                                         Formula("=" + cnt("H")), Formula(f'={cnt("P")}+{hol}+{cnt("H")}*0.5')])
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
    if request.args.get("view") == "hr" and fmt == "xlsx":
        try:
            m = int(request.args.get("month", date.today().month))
            if not 1 <= m <= 12: raise ValueError
        except (TypeError, ValueError):
            return err("Invalid export month")
        return hr_xlsx(y, m, scope)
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
    fills = {"P": "C6EFCE", "H": "FFEB9C", "A": "FFC7CE", "HOL": "D9D9D9", "IN": "E2F0D9", "OT": "BDD7EE", "HOT": "DDEBF7", "AX": "D9E8F7"}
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

# ---------------- HR Excel (professional, e-mail ready) ----------------
HR_STYLE = {   # code: (fill, font colour, meaning shown in the legend)
    "P":   ("C6EFCE", "006100", "Present"),
    "A":   ("FFC7CE", "9C0006", "Absent"),
    "HD":  ("FFEB84", "7F6000", "Sunday"),
    "HOL": ("FFEB84", "7F6000", "Holiday (not Sunday)"),
    "H":   ("FCD5B4", "974706", "Half Day"),
    "NA":  ("EDEDED", "7F7F7F", "Not applicable (after end date)"),
}
HR_NAVY, HR_SUNDAY, HR_FESTIVAL, HR_SUB = "1F4E78", "C00000", "FFC000", "DDEBF7"

def _fill_cached_values(xlsx_bytes, values):
    """openpyxl cannot store formula results, so mail/phone previewers would show empty totals.
    Write the results we already computed into the sheet XML as cached values; Excel still recalculates
    on open (fullCalcOnLoad), so the formulas stay live if HR edits a day code."""
    import zipfile
    src = zipfile.ZipFile(io.BytesIO(xlsx_bytes)); out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                xml = data.decode("utf-8")
                def put(mt):
                    ref = mt.group(1); v = values.get(ref)
                    return mt.group(0) if v is None else f'<c r="{ref}"{mt.group(2)}><f>{mt.group(3)}</f><v>{num(v)}</v></c>'
                xml = re.sub(r'<c r="([A-Z]+\d+)"([^>]*)><f>(.*?)</f><v\s*/?>(?:</v>)?</c>', put, xml)
                data = xml.encode("utf-8")
            dst.writestr(item, data)
    return out.getvalue()

def hr_xlsx(y, m, scope):
    """HR attendance workbook laid out like the HR team's monthly sheet: title block, day-number header with
    weekday row (Sundays in red), colour-coded day codes, per-intern totals as live formulas, a grand-total row,
    legend, frozen panes and print setup (A4 landscape, one page wide)."""
    from openpyxl.styles import Border, Side
    from openpyxl.formatting.rule import CellIsRule
    from openpyxl.worksheet.datavalidation import DataValidation
    from openpyxl.comments import Comment
    gl = openpyxl.utils.get_column_letter
    s = sheet_data(y, m, scope); days = s["days"]; nd = len(days); rows = hr_rows(s, scope)
    first, last = payroll_period(y, m)
    FD, LD = 3, 2 + nd                                   # first / last day column
    C_P, C_A, C_HOL, C_H, C_T = range(LD + 1, LD + 6)   # summary columns
    LASTC = C_T
    T1, T2, T3, H1, H2 = 1, 2, 3, 5, 6                 # title rows, header rows
    R0 = H2 + 1                                          # first intern row
    RT = R0 + len(rows)                                  # grand total row
    font = lambda **k: Font(name="Arial", size=k.pop("size", 10), **k)
    fill = lambda c: PatternFill("solid", fgColor=c)
    thin = Side(style="thin", color="A6A6A6"); med = Side(style="medium", color=HR_NAVY)
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)

    wb = openpyxl.Workbook(); ws = wb.active
    ws.title = f"{MONTHS[first.month-1][:3]}-{MONTHS[last.month-1][:3]} {last.year}"
    ws.sheet_view.showGridLines = False; ws.sheet_view.zoomScale = 90

    # ---- title block ----
    sundays = sum(1 for d in days if date.fromisoformat(d["date"]).weekday() == 6)
    festivals = sum(1 for d in days if d["holiday"] and date.fromisoformat(d["date"]).weekday() != 6)
    who = {"live": "Live interns", "left": "Left interns", "all": "All interns (live + left)"}[scope]
    for r_, text, f_, h in (
            (T1, f"INTERN ATTENDANCE REPORT  |  {MONTHS[first.month-1].upper()} – {MONTHS[last.month-1].upper()} {last.year}", font(size=15, bold=True, color="FFFFFF"), 28),
            (T2, f"Payroll period: {fmt_date(first)} to {fmt_date(last)}     |     Total days: {nd}     |     Sundays: {sundays}     |     "
                 f"Other holidays: {festivals}     |     Working days: {nd - sundays - festivals}     |     Interns: {len(rows)}", font(size=10, bold=True, color=HR_NAVY), 20),
            (T3, f"{who}  •  Generated on {fmt_date(date.today())}", font(size=9, italic=True, color="595959"), 16)):
        ws.merge_cells(start_row=r_, start_column=1, end_row=r_, end_column=LASTC)
        c = ws.cell(r_, 1, text); c.font = f_; c.alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[r_].height = h
    for col in range(1, LASTC + 1):
        ws.cell(T1, col).fill = fill(HR_NAVY); ws.cell(T2, col).fill = fill(HR_SUB)
    ws.row_dimensions[4].height = 6

    # ---- two-row header: day number + weekday; Sundays red, other holidays amber ----
    for col, text in ((1, "Sr No"), (2, "Interns Name"), (C_P, "Present"), (C_A, "Absent"), (C_HOL, "Holiday"),
                      (C_H, "Half Day"), (C_T, "Total Working Days")):
        ws.merge_cells(start_row=H1, start_column=col, end_row=H2, end_column=col)
        ws.cell(H1, col, text)
    for k, d in enumerate(days):
        dt = date.fromisoformat(d["date"]); col = FD + k
        ws.cell(H1, col, dt.day); ws.cell(H2, col, dt.strftime("%a")[:2])
    for r_ in (H1, H2):
        ws.row_dimensions[r_].height = 22 if r_ == H1 else 16
        for col in range(1, LASTC + 1):
            c = ws.cell(r_, col); c.alignment = center; c.border = box
            c.font = font(bold=True, color="FFFFFF", size=10 if r_ == H1 else 8); c.fill = fill(HR_NAVY)
            if FD <= col <= LD:
                d = days[col - FD]; sun = date.fromisoformat(d["date"]).weekday() == 6
                if sun: c.fill = fill(HR_SUNDAY)
                elif d["holiday"]: c.fill = fill(HR_FESTIVAL); c.font = font(bold=True, color="000000", size=c.font.size)
    for k, d in enumerate(days):   # holiday name on hover
        if d["holiday"] and date.fromisoformat(d["date"]).weekday() != 6:
            ws.cell(H1, FD + k).comment = Comment(f"{fmt_date(d['date'])}: {d['holiday']}", "HR")

    # ---- intern rows ----
    rng = lambda r_: f"{gl(FD)}{r_}:{gl(LD)}{r_}"
    cached = {}
    for idx, (n, name, codes) in enumerate(rows):
        r_ = R0 + idx; ws.row_dimensions[r_].height = 18
        ws.cell(r_, 1, n); ws.cell(r_, 2, safe_csv(name))
        for k, code in enumerate(codes):
            c = ws.cell(r_, FD + k, code or None)
            if code in HR_STYLE:
                f_, fc, _ = HR_STYLE[code]; c.fill = fill(f_); c.font = font(color=fc, bold=code in ("A", "H"))
        cnt = lambda code: f'COUNTIF({rng(r_)},"{code}")'
        hol = f'{cnt("HD")}+{cnt("HOL")}'
        P, A, HOL, H = (codes.count("P"), codes.count("A"), codes.count("HD") + codes.count("HOL"), codes.count("H"))
        for col, f_, v in ((C_P, cnt("P"), P), (C_A, cnt("A"), A), (C_HOL, hol, HOL), (C_H, cnt("H"), H),
                           (C_T, f'{cnt("P")}+{hol}+{cnt("H")}*0.5', P + HOL + H * 0.5)):
            ws.cell(r_, col, "=" + f_); cached[f"{gl(col)}{r_}"] = v
        for col in range(1, LASTC + 1):
            c = ws.cell(r_, col); c.border = box
            c.alignment = Alignment(horizontal="left" if col == 2 else "center", vertical="center", indent=1 if col == 2 else 0)
            if col < FD or col > LD:
                c.font = font(bold=col >= C_P, color={C_A: "9C0006", C_T: HR_NAVY}.get(col, "000000"))
            if col >= C_P: c.number_format = "0.##;-0.##;0"
        ws.cell(r_, C_T).fill = fill("F2F2F2")
    if not rows:
        ws.merge_cells(start_row=R0, start_column=1, end_row=R0, end_column=LASTC)
        ws.cell(R0, 1, "No intern attendance recorded in this payroll period.").font = font(italic=True)
        RT = R0 + 1

    # ---- grand total row: present count per day + column totals ----
    ws.merge_cells(start_row=RT, start_column=1, end_row=RT, end_column=2)
    ws.cell(RT, 1, "Total (present per day)"); ws.row_dimensions[RT].height = 20
    for k in range(nd):
        col = FD + k; L = gl(col)
        ws.cell(RT, col, f'=COUNTIF({L}{R0}:{L}{RT-1},"P")') if rows else None
        cached[f"{L}{RT}"] = sum(1 for _, _, codes in rows if codes[k] == "P")
    for col in (C_P, C_A, C_HOL, C_H, C_T):
        L = gl(col)
        if rows: ws.cell(RT, col, f"=SUM({L}{R0}:{L}{RT-1})")
        cached[f"{L}{RT}"] = sum(v for kk, v in cached.items() if re.fullmatch(rf"{L}\d+", kk) and R0 <= int(kk[len(L):]) < RT)
    for col in range(1, LASTC + 1):
        c = ws.cell(RT, col); c.fill = fill(HR_SUB); c.font = font(bold=True, color=HR_NAVY)
        c.alignment = center; c.number_format = "0.##;-0.##;0"
        c.border = Border(left=thin, right=thin, top=med, bottom=med)

    # ---- legend + formula note ----
    RL = RT + 2
    ws.cell(RL, 2, "Legend").font = font(bold=True, color=HR_NAVY)
    col = FD
    for code, (f_, fc, meaning) in HR_STYLE.items():
        c = ws.cell(RL, col, code); c.fill = fill(f_); c.font = font(bold=True, color=fc); c.alignment = center; c.border = box
        ws.merge_cells(start_row=RL, start_column=col + 1, end_row=RL, end_column=col + 5)
        d_ = ws.cell(RL, col + 1, meaning); d_.font = font(size=9); d_.alignment = Alignment(vertical="center", indent=1); col += 6
    ws.merge_cells(start_row=RL + 1, start_column=2, end_row=RL + 1, end_column=LASTC)
    ws.cell(RL + 1, 2, "Holiday = HD (Sundays) + HOL (other holidays).   Total Working Days = Present + Holiday + Half Day × 0.5.   "
                       "Red day headers are Sundays; amber headers are other holidays (hover for the name).").font = font(size=9, italic=True, color="595959")

    # ---- live colours if HR edits a code, input list, layout, printing ----
    if rows:
        area = f"{gl(FD)}{R0}:{gl(LD)}{RT-1}"
        for code, (f_, fc, _) in HR_STYLE.items():
            ws.conditional_formatting.add(area, CellIsRule(operator="equal", formula=[f'"{code}"'], fill=fill(f_), font=Font(name="Arial", color=fc)))
        dv = DataValidation(type="list", formula1='"' + ",".join(HR_STYLE) + '"', allow_blank=True,
                            error="Use P, A, H, HD, HOL or NA", errorTitle="Attendance code", showErrorMessage=True)
        ws.add_data_validation(dv); dv.add(area)
    ws.column_dimensions["A"].width = 6.5; ws.column_dimensions["B"].width = 30
    for col in range(FD, LD + 1): ws.column_dimensions[gl(col)].width = 5.4
    for col, w in ((C_P, 9.5), (C_A, 9.5), (C_HOL, 9.5), (C_H, 9.5), (C_T, 12)): ws.column_dimensions[gl(col)].width = w
    ws.freeze_panes = f"{gl(FD)}{R0}"                    # Sr No + Name and the headers stay visible
    ws.print_title_rows = f"{H1}:{H2}"
    ws.print_area = f"A1:{gl(LASTC)}{RL + 1}"
    ws.page_setup.orientation = "landscape"; ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1; ws.page_setup.fitToHeight = 0; ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_options.horizontalCentered = True
    ws.page_margins.left = ws.page_margins.right = 0.3; ws.page_margins.top = ws.page_margins.bottom = 0.5
    ws.oddFooter.center.text = "Page &P of &N"; ws.oddFooter.right.text = f"Payroll {fmt_date(first)} – {fmt_date(last)}"
    wb.calculation.fullCalcOnLoad = True

    bio = io.BytesIO(); wb.save(bio)
    data = _fill_cached_values(bio.getvalue(), cached)
    tag = "" if scope == "live" else f"_{scope}"
    name = f"Intern_Attendance_{first.strftime('%d%b%Y')}_to_{last.strftime('%d%b%Y')}{tag}.xlsx"
    return send_file(io.BytesIO(data), as_attachment=True, download_name=name,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

init_db()
if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
