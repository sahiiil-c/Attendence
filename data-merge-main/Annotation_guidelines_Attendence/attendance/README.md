# Attendance Book v4 (Flask + SQLite)

    pip install -r requirements.txt
    python app.py        # standalone only; unified launch uses ../launch.py

Admin login: `admin` / `admin123` (env vars ADMIN_USER, ADMIN_PASS, SECRET_KEY; optional GRACE_MIN, PORT, DB_PATH).
Older databases upgrade automatically.

## Behaviour
- Switching between Intern View and Admin View logs both sides out, so credentials are asked every time.
- Intern: login, punch in/out, month sheet (one row per day) with a summary at the end.
- Admin: sheet of all interns with status and in/out times in each cell; mark attendance for a forgetful intern
  (adds a record or fills a missing punch-out; complete records are never edited; admin entries show `*`);
  Holidays tab (festival holidays); Interns tab; CSV/XLSX export.
- Holidays = all Sundays + festival days marked by admin. Interns can still punch in/out on holidays.
- Full day = shift length minus grace (default 10 min); less, or missing punch-out on a past day = Half day.
- **Date format:** every date shown on screen, typed into a form, or written to a CSV/Excel file uses **DD/MM/YYYY**
  (e.g. 05/01/2026). Date fields accept typing (slashes are inserted automatically) or the calendar button.
  The JSON API and database keep ISO dates internally; the API also accepts DD/MM/YYYY.

## Excess present (manual)
- Working on a holiday is an OT (Over Time) day. The actual login → logout duration decides the code:
  worked the full assigned OT duration → **OT** (+1 excess); logged out earlier (or no logout recorded) → **HOT**
  (Halfday Over Time, +0.5 excess). The assigned OT duration defaults to the intern's shift length minus grace;
  set env var `OT_MIN` (minutes) to use a fixed OT duration instead. A logout earlier than the login is taken as past midnight.
  Excess is only banked; nothing is auto-filled. The admin can override OT/HOT (or any status) manually.
- The balance carries forward through all later months and years.
- To use it, the intern clicks "Use excess" next to an absent day in their own sheet, or the admin uses
  "Apply excess" (and "Undo") in the Attendance Sheet tab. Each use spends 1 full day of balance and turns that absent day into AX.
- Interns cannot undo an applied excess; only the admin can.
- Final present = present + 0.5 x half days (normal days) + absent days with excess applied.

**Attendance payroll cycle:** attendance sheets and exports are grouped from the 16th of the previous month through the 15th of the selected month (for example, the May sheet covers 16 April–15 May). In the payroll period containing an intern's joining date, dates before their join date are marked Absent.

**Exports (Admin view):** two buttons export the selected payroll month (16th–15th).
- *CSV (this month)* – the original detailed sheet (Intern ID, Name, per-day status with in/out times, totals, excess columns, Status).
- *HR Excel (this month)* – a formatted, e-mail ready report (`fmt=xlsx&view=hr`), file name like
  `Intern_Attendance_16Oct2026_to_15Nov2026.xlsx`:
  - Title block: report month, payroll period, total days, Sundays, other holidays, working days, intern count, generated date.
  - Header with every day of the period (16 … 15) and a weekday row; Sunday columns are red, other holidays amber (hover for the name).
  - Day codes, colour coded: `P` present (green), `A` absent (red), `HD` Sunday (yellow), `HOL` holiday that is not a Sunday (yellow),
    `H` half day (orange), `NA` not applicable – after the intern's end / last working date (grey).
  - Per intern: Present, Absent, Holiday (= HD + HOL), Half Day, Total Working Days (= Present + Holiday + Half Day × 0.5) as live formulas,
    plus a Total row (present per day and column totals), legend, frozen Sr No / Name / header, A4 landscape one-page-wide printing.
  - Results are pre-filled so totals show in mail/phone previews; Excel recalculates on open, and colours/totals update if HR edits a code
    (cells offer a P/A/H/HD/HOL/NA drop-down).
- *HR CSV* (`fmt=csv&view=hr`) uses the same codes and summary formulas, without formatting. API: `/attendance/api/admin/export?fmt=csv&view=hr&year=YYYY&month=M`.

## Admin features added in the latest round
- **Admin overwrite (everything).** In *Admin View > Attendance Sheet*:
  - *Manage attendance*: set any status manually - Present, Absent, Holiday, Half Day, OT, HOT - on any date (past or future),
    for live or removed interns. Any In/Out time is accepted with no shift/grace/order rules (Out before In = past midnight);
    times can be saved with any status. Leave the status on *Auto* to calculate it from the times entered.
  - *Override a day*: change punch-in / punch-out of ANY day (even a completed one) and/or force the status. Click a day cell to load it into the form; *Clear override* restores the original punches. Original punch rows are never altered - the override is a layer on top, and every action is written to the append-only `admin_audit` table.
  - *Apply excess* has a **Force** checkbox: applies excess even with no balance (1 excess day is credited automatically). *Undo* still works.
  - *Excess present credit*: add or deduct whole/half days of excess for an intern (negative number = deduct; a deduction larger than the balance is refused).
- **Internship start date, duration and end date** are asked when an intern is created (all required; end cannot be before start)
  and can be edited later in the Interns tab. The end date is entered manually by the admin - it is never calculated from the
  start date or duration and is not changed when those fields change. Days after an intern's end date are not auto-marked absent. Existing databases are upgraded automatically (new `end_date` column).
- **Total Interns** button: popup with three CSV downloads (Intern ID, Name, Start Date, End Date): *All interns* (live + left, with a Status column), *Active interns only*, *Left interns only*. Left = removed. Removing an intern asks for their last working day (default today); days after it are blank, days up to it stay counted.
- **Fixed columns:** on the admin attendance sheet the Intern ID and Intern Name columns stay visible while scrolling horizontally or vertically.
- **Attendance sheet filter:** *Show interns* = Live / Removed / All. Only interns who punched in/out (or were overwritten by the admin) in that payroll period are listed. Removing an intern never deletes their working days - they stay visible under *Removed interns* / *All* (marked "(removed)"). The normal CSV and XLSX follow the sheet filter; the **HR Excel** button asks Live / Left / All (`&scope=live|left|all`, default live).
- The server rebuilds `attendance.db` automatically if the file is deleted while running.
