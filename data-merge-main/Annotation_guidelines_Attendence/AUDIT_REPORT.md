# WorkSuite Attendance Module Audit

## Scope

Reviewed the combined Flask project, focusing on `attendance/app.py`, `attendance/static/app.js`, `attendance/templates/index.html`, payroll-period handling, punch records, holiday handling, excess-present adjustments, and CSV/XLSX exports. The Annotation Dashboard and welcome page were retained.

## Fixes included in this build

- Preserved the 16th-to-15th payroll cycle and the joining-period pre-join absence policy.
- Preserved explicit admin-marked attendance over the automatic pre-join absence rule.
- Preserved an excess-present adjustment as `AX` instead of allowing automatic absence to hide it.
- Serialized excess-present balance checks and inserts in an immediate SQLite transaction, preventing concurrent requests from spending the same available balance twice. Duplicate applications now return a clear error rather than an HTTP 500.
- Strictly validate clock inputs as real 24-hour `HH:MM` values before saving punches or shift times. This prevents malformed values such as `99:99` from being stored and later breaking sheet calculations.
- Validate payroll year/month parameters and export year/month before calculations, returning a client error rather than an unhandled server exception.
- (Updated) The sheet lists interns who punched in/out (or were overwritten by the admin) in that payroll period, with a Live / Removed / All filter; removed interns keep all their working days and can be shown or exported on demand.
- Protect CSV exports against spreadsheet formula injection from values beginning with `=`, `+`, `-`, `@`, tab, or carriage return.
- Fixed the holiday loader/logout wiring, kept holiday load/delete errors visible, and improved attendance-sheet/intern-list error reporting instead of silently logging the user out.
- Use the computer's local calendar date for the admin mark-date default instead of UTC `toISOString()`, which could select the wrong date near midnight in some time zones.
- Corrected payroll date-column sizing in Excel exports for the actual 16th–15th date count.
- Kept annotation mounted URLs, project launcher, data files, and uploaded annotation images intact.

## Checks performed in this environment

- `python -m py_compile` on project Python files: passed.
- `node --check` on both dashboard JavaScript files: passed.
- `python verify_project.py`: 35 static checks passed.
- Targeted attendance logic checks using an isolated lightweight test harness: payroll boundaries, pre-join absence, excess-applied `AX`, explicit admin attendance override, and strict clock validation passed.
- ZIP integrity checked after packaging.

## Runtime limitation

This environment does not have Flask installed and cannot reach the package index, so a live Flask test client/browser test against a real attendance database could not be run here. Static checks and targeted logic tests do not prove every UI/API/database path end-to-end. After extracting this ZIP on Windows, run `py verify_project.py`, start with `py launch.py`, and test intern/admin login, punch in/out, admin marking, excess apply/undo, holiday add/remove, payroll views, and CSV/XLSX export.

## Data preservation

Back up `attendance/attendance.db` and the Annotation Dashboard's `data.json`, `auth.json`, `secret.key`, and `uploads/` before replacing an existing installation. Do not overwrite an active database without a backup.


## HR certificate data update (2026-10-26)

- Added backward-compatible SQLite migrations for certificate name, personal/family contacts, email, internship duration, planned last date, and remark.
- Planned last date is calculated as the start date plus the selected number of calendar months, minus one day.
- Early departure stores an actual last working date separately from the planned last date and calculates inclusive working duration.
- Total Interns CSV includes HR fields for all/live/left scopes.
- Added email and duration validation and updated the verifier to check these source-level requirements.
- Static syntax checks can be run with `py verify_project.py`; this is not a substitute for live browser/database testing.
