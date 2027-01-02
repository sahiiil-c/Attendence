> **Own database (current version).** All work-report data is stored in `work_report_module/data/work_report.db`
> (override: env `WORK_REPORT_DB`). `attendance.db` is attached **read-only** only to look up interns and is never written.
> Mount it from `launch.py` with `from work_report_module.launcher import attach; attach(attendance_module)`.
> See `INTEGRATION_STEPS.md`.

# Intern Work Report module

An **independent add-on** for the Attendance dashboard. Interns click **Work Report** (next to Punch In / Punch Out),
type the work they completed and press **Submit**. The same large popup shows an Excel-style sheet, day by day, of what
every intern submitted (and who has not). Admins control everything from a separate settings page.

No extra install: it uses the packages the project already needs (Flask, openpyxl).
Run the project as usual (`python launch.py`) - the module creates its own tables on first start.

* Intern: log in on the Attendance page -> **Work Report** button -> write the work -> **Submit**. The sheet below shows everyone's work per day.
* Admin: log in on the Attendance page -> **Work Report Settings** (added to the admin ribbon), or open
  `http://127.0.0.1:5000/attendance/work-report/admin` directly (same admin login).

## What was changed in existing files (nothing else was touched)

| File | Change |
|---|---|
| `attendance/app.py` | **+12 lines at the very end** (before `if __name__ == "__main__"`): one guarded `register(...)` call. If the module ever fails to load, a warning is printed and the attendance app starts exactly as before. |
| `attendance/templates/index.html` | **+1 line**: `<script src="/attendance/work-report/static/js/loader.js">`. The button inserts itself right after `#p-out`; no other markup changed. |

Punch In/Out, login, attendance calculations and existing tables are not modified. The module only adds `wr_*` tables.
To remove it: delete the folder, revert those two edits (tables may stay or be dropped).

## Structure

```
work_report_module/
  __init__.py              register(app, host_db, admin_required, intern_required, db_path)  <- the only integration point
  backend/
    context.py             bridge to the host (its DB accessor + its auth decorators)
    models.py  validators.py
    routes/                intern_routes (+SSE stream), admin_routes, page_routes   (thin controllers)
    services/              config_service, report_service, register_service, analytics_service, audit_service, events
  database/                migrations.py (versioned, automatic), seed.py (default categories/fields, seeded once)
  exports/excel_export.py  monthly workbook
  frontend/
    work-report.css                              (all selectors prefixed wr-)
    admin.html                                   Admin Work Report Settings page
    js/ loader.js  api.js  WorkReportButton.js  WorkReportModal.js  WorkReportForm.js  TeamWorkRegister.js  AdminWorkSettings.js
  tests/                   test_work_report.py (backend, 24 tests)  ui/ui_test.mjs (real pages in jsdom)
```

## How it behaves

* **Identity** always comes from the logged-in session (the host's `intern_required`). Names/IDs sent by a browser are ignored.
* **One daily report per intern per date** (`UNIQUE(intern_id, work_date)` + `BEGIN IMMEDIATE`), holding several tasks.
  Saving again updates the same report; concurrent submissions cannot create duplicates.
* **Statuses** are decided by the backend: *Pending* (no report), *Submitted* (reported on the work date),
  *Submitted (Late)* (reported for an earlier day), *Absent* (admin only). Interns cannot change statuses; they cannot
  submit onto a day the admin marked Absent. Admin corrections require a reason for Absent and are audited.
* **Late window**: interns may report today or up to *N* past days (default 7, admin-configurable). Dates before joining or
  after the intern's end date, and future dates, are rejected.
* **Team sheet**: styled like the attendance sheet (column letters, row numbers, `fx` bar - click a row to read its full text,
  same status colours) and grouped **day by day**: a green banner per date with counts, then one row per intern (weekends
  included, Pending included) from the joining date to the end date; former interns keep their history. Filters: month/year,
  single day, intern, status, search. Click a name for that intern's history. The popup shows days up to today; the **Excel export covers every day of the month**.
* **Simple form (default)**: the intern sees one box, *Work description*, and a Submit button - no categories, no Add Task.
  One entry per day; pressing the button again (it then reads *Update*) changes it. The admin can switch **Simple form** off
  (Button & popup tab) to bring back the detailed form below; entries made in either mode are kept.
* **Dynamic form (when Simple form is off)**: categories, fields (text, long text, number, duration, date, dropdown, multi-select, checkbox),
  required/optional, order, options and numeric limits live in the database and are loaded when the popup opens - and
  pushed to open popups. Disabling/archiving a category or removing a field never deletes history (reports keep a label snapshot).
  A field's *type* is fixed after creation (add a new field instead).
* **Real-time**: Server-Sent Events (`/api/work-report/stream`). Every write bumps a counter in the database and wakes the
  open streams; other worker processes are noticed within ~2 s. The register, recent list, admin overview/audit and the
  button settings refresh by themselves.
* **Excel** (`Admin -> Overview & Excel`): one worksheet `Work Register <Month> <Year>`, a section per day
  (`29 July 2026`), headings repeated, every applicable intern listed, 3 blank rows between days, built from the database.
* **Audit** (`wr_audit`): submissions, report edits, status changes and every configuration change; the table rejects
  UPDATE/DELETE.

## API (all under `/attendance/api/work-report`)

Intern/admin: `GET /config`, `GET|POST /me/report`, `GET /register`, `GET /interns`, `GET /history/<id>`, `GET /recent`, `GET /stream`  
Admin only: `GET|PUT /admin/settings`, `GET|POST /admin/categories`, `PUT /admin/categories/<id>`, `POST /admin/categories/reorder`,
`GET|POST /admin/fields`, `PUT|DELETE /admin/fields/<id>`, `POST /admin/fields/reorder`,
`GET|PUT /admin/reports/<intern>/<date>`, `POST /admin/status`, `GET /admin/analytics`, `GET /admin/audit`, `GET /admin/export?year=&month=`

## Tests

```
python attendance/work_report_module/tests/test_work_report.py          # backend, throw-away DB
# UI (real pages in jsdom against a running server; uses a throw-away DB):
PORT=5055 DB_PATH=/tmp/ui.db python launch.py &                          # terminal 1
cd attendance/work_report_module/tests/ui && npm install && node ui_test.mjs   # terminal 2
```

## Notes / assumptions

* Times use the server's local clock, like the rest of the Attendance Book.
* An intern's active period is `joined` .. `end_date` (the same dates the attendance sheet uses). If an intern keeps working
  past the planned end date, extend the end date in the Attendance admin.
* Each open popup holds one streaming connection; the bundled server is threaded. Behind a reverse proxy, disable response
  buffering for `/api/work-report/stream` (`X-Accel-Buffering: no` is already sent).
* First start adds the `wr_*` tables to `attendance.db` - keep a backup of the database as you would for any upgrade.
