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

## Excess present (manual)
- Working on a holiday earns excess present: +1 full day, +0.5 short day (code OT). It is only banked; nothing is auto-filled.
- The balance carries forward through all later months and years.
- To use it, the intern clicks "Use excess" next to an absent day in their own sheet, or the admin uses
  "Apply excess" (and "Undo") in the Attendance Sheet tab. Each use spends 1 full day of balance and turns that absent day into AX.
- Interns cannot undo an applied excess; only the admin can.
- Final present = present + 0.5 x half days (normal days) + absent days with excess applied.

**Attendance payroll cycle:** attendance sheets and exports are grouped from the 16th of the previous month through the 15th of the selected month (for example, the May sheet covers 16 April–15 May). In the payroll period containing an intern's joining date, dates before their join date are marked Absent.

**CSV exports (Admin view):** two buttons export the selected payroll month (16th–15th).
- *CSV (this month)* – the original detailed sheet (Intern ID, Name, per-day status with in/out times, totals, excess columns, Status).
- *HR CSV (this month)* – HR layout only: `Sr No, Interns Name, <day 16 … day 15>, Present, Absent, Holiday, Half Day, Total Working Days`. Day cells hold only `P`, `H`, `A` or `HOL` (excess-covered AX days and in-progress days show as P; worked holidays show as HOL). The five summary columns are live Excel formulas: `COUNTIF(range,"P")`, `"A"`, `"HOL"`, `"H"`, and Total Working Days = `COUNTIF(P) + COUNTIF(H)*0.5 + COUNTIF(HD)`. API: `/attendance/api/admin/export?fmt=csv&view=hr&year=YYYY&month=M`.

## Admin features added in the latest round
- **Admin overwrite (everything).** In *Admin View > Attendance Sheet*:
  - *Override a day*: change punch-in / punch-out of ANY day (even a completed one) and/or force the status to Present, Half day or Absent. Click a day cell to load it into the form; *Clear override* restores the original punches. Original punch rows are never altered - the override is a layer on top, and every action is written to the append-only `admin_audit` table.
  - *Apply excess* has a **Force** checkbox: applies excess even with no balance (1 excess day is credited automatically). *Undo* still works.
  - *Excess present credit*: add or deduct whole/half days of excess for an intern (negative number = deduct; a deduction larger than the balance is refused).
- **Start date and End date** are asked when an intern is created (both required; end cannot be before start) and can be edited later in the Interns tab. Days after an intern's end date are not auto-marked absent. Existing databases are upgraded automatically (new `end_date` column).
- **Total Interns** button: popup with three CSV downloads (Intern ID, Name, Start Date, End Date): *All interns* (live + left, with a Status column), *Active interns only*, *Left interns only*. Left = removed. Removing an intern asks for their last working day (default today); days after it are blank, days up to it stay counted.
- **Attendance sheet filter:** *Show interns* = Live / Removed / All. Only interns who punched in/out (or were overwritten by the admin) in that payroll period are listed. Removing an intern never deletes their working days - they stay visible under *Removed interns* / *All* (marked "(removed)"). The normal CSV and XLSX follow the sheet filter; the **HR CSV** button asks Live / Left / All (`&scope=live|left|all`, default live).
- The server rebuilds `attendance.db` automatically if the file is deleted while running.
