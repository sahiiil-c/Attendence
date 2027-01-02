"""Static integrity checks for WorkSuite. Run: py verify_project.py
This does not replace an end-to-end test with dependencies installed.
"""
from pathlib import Path
import ast
import json
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
ERRORS = []
PASSED = []

REQUIRED = [
    "launch.py", "requirements.txt", "templates/home.html", "static/home.css",
    "attendance/app.py", "attendance/templates/index.html",
    "attendance/static/app.js", "attendance/static/style.css",
    "annotation_dashboard/app.py", "annotation_dashboard/templates/index.html",
    "annotation_dashboard/templates/login.html", "annotation_dashboard/static/app.js",
    "annotation_dashboard/static/style.css", "annotation_dashboard/data.json",
    "annotation_dashboard/auth.json", "annotation_dashboard/secret.key",
]
for item in REQUIRED:
    if (ROOT / item).is_file():
        PASSED.append(f"File exists: {item}")
    else:
        ERRORS.append(f"Missing required file: {item}")

for path in ROOT.rglob("*.py"):
    try:
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        PASSED.append(f"Python syntax: {path.relative_to(ROOT)}")
    except Exception as exc:
        ERRORS.append(f"Python syntax error in {path.relative_to(ROOT)}: {exc}")

for path in ROOT.rglob("*.json"):
    try:
        json.loads(path.read_text(encoding="utf-8"))
        PASSED.append(f"JSON valid: {path.relative_to(ROOT)}")
    except Exception as exc:
        ERRORS.append(f"Invalid JSON in {path.relative_to(ROOT)}: {exc}")

node = shutil.which("node")
if node:
    for path in ROOT.rglob("*.js"):
        result = subprocess.run([node, "--check", str(path)], capture_output=True, text=True)
        if result.returncode == 0:
            PASSED.append(f"JavaScript syntax: {path.relative_to(ROOT)}")
        else:
            ERRORS.append(f"JavaScript syntax error in {path.relative_to(ROOT)}: {result.stderr.strip()}")
else:
    print("NOTE: Node.js not found; JavaScript syntax checks skipped.")


attendance_py = (ROOT / "attendance/app.py").read_text(encoding="utf-8")
if 'c["s"] = "AX" if ds in adj else "A"' in attendance_py and "Auto-absence must not overwrite an excess-present adjustment" in attendance_py:
    PASSED.append("Excess-present adjustments are preserved against pre-joining auto-absence")
else:
    ERRORS.append("Excess-present adjustment can still be overridden by pre-joining auto-absence")

for label, condition in [
    ("Strict HH:MM validation exists", "def valid_hhmm(value):" in attendance_py and "Time must be in valid HH:MM 24-hour format" in attendance_py),
    ("Payroll query year/month validation exists", "def parse_period_args():" in attendance_py and "Invalid payroll year or month" in attendance_py),
    ("Sheet has live / removed / all intern filter and lists only interns who punched in the period", "def parse_scope():" in attendance_py and 'cond = {"live": "active=1", "left": "active=0", "all": "1=1"}' in attendance_py and "SELECT intern_id FROM overrides WHERE work_date BETWEEN ? AND ?" in attendance_py),
    ("Admin can overwrite days and excess (override + excess-grant routes)", "/api/admin/override" in attendance_py and "/api/admin/excess-grant" in attendance_py),
    ("Interns have start/end dates and Total Interns CSV (all/active/left) exists", "end_date" in attendance_py and "/api/admin/interns/export" in attendance_py),
    ("HR certificate fields are migrated and exported", all(x in attendance_py for x in ["certificate_name", "personal_contact", "family_contact", "duration_months", "planned_end_date", "working_duration", "remark"])),
    ("Internship planned last date is calculated from duration", "def planned_last_date(start, duration_months):" in attendance_py and "planned_last_date(sd, duration)" in attendance_py),
    ("Total Interns CSV includes contact, duration, working duration and remark columns", all(x in attendance_py for x in ["Personal Contact", "Family Contact", "Internship Duration (Months)", "Working Duration", "Remark"])),
    ("Deleted database is rebuilt without a restart", "def ensure_db():" in attendance_py),
    ("CSV formula injection guard exists", "def safe_csv(value):" in attendance_py),
    ("Concurrent excess applications are serialized", 'conn.execute("BEGIN IMMEDIATE")' in attendance_py),
    ("Attendance marking validates actual clock ranges", "if t and not valid_hhmm(t): return err" in attendance_py),
    ("Invalid payroll parameters return client errors", "except ValueError as e: return err(str(e))" in attendance_py),
    ("HR CSV export (separate column set) exists", "def hr_sheet_table(" in attendance_py and 'request.args.get("view") == "hr"' in attendance_py),
    ("Holiday and attendance calculations use 16th-to-15th periods", "def payroll_period(year, month):" in attendance_py and "date(prev_last.year, prev_last.month, 16), end" in attendance_py),
]:
    (PASSED if condition else ERRORS).append(label if condition else "Missing check: " + label)

attendance_js = (ROOT / "attendance/static/app.js").read_text(encoding="utf-8")
if '$("#i-logout").onclick = () => setView("intern");' in attendance_js and "async function loadHolidays()" in attendance_js:
    PASSED.append("Attendance logout and holiday loader are separately defined")
else:
    ERRORS.append("Attendance holiday loader/logout wiring is not correct")

annotation_js = (ROOT / "annotation_dashboard/static/app.js").read_text(encoding="utf-8")
if 'location.href = "/annotation/login"' in annotation_js and "/annotation/export.xlsx?name=" in annotation_js:
    PASSED.append("Annotation login redirect and export URL include mounted prefix")
else:
    ERRORS.append("Annotation mounted-prefix redirect/export URL check failed")

print(f"WorkSuite checks: {len(PASSED)} passed, {len(ERRORS)} failed")
for item in PASSED:
    print("[PASS]", item)
for item in ERRORS:
    print("[FAIL]", item)
print("\nThese are static checks only. To verify live database/API behavior, install requirements and test both dashboards in a browser.")
sys.exit(1 if ERRORS else 0)
