# WorkSuite — Unified Attendance + Annotation Dashboard

A single Python/Flask launcher that combines both supplied projects while preserving their features and data files.

## Run on Windows

1. Extract this ZIP.
2. Open PowerShell in the extracted `Unified_Attendance_Annotation` folder.
3. (Recommended) Create a virtual environment:
   ```powershell
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```
4. Install requirements:
   ```powershell
   py -m pip install -r requirements.txt
   ```
5. Start the app:
   ```powershell
   py launch.py
   ```
6. Open **http://127.0.0.1:5000/**

## Dashboards
- `/` — dark welcome page with dashboard switch cards
- `/attendance/` — attendance system (intern and admin views)
- `/annotation/` — annotation dashboard (intern/read-only view)
- `/annotation/editor` — editor dashboard (login required)

Use the dashboard's **Back to WorkSuite** link/button to return to the welcome page. Attendance dashboard's internal Intern/Admin switch is retained.

## Attendance admin login
Default credentials from the supplied project: `admin` / `admin123`. Change these with environment variables `ADMIN_USER`, `ADMIN_PASS`, and `SECRET_KEY` before exposing the app to a network.

## Annotation editor
On first use, open `/annotation/editor` or choose Editor login and create an editor ID/password. Existing `data.json`, `auth.json`, `secret.key`, and uploaded images are included from the supplied project archive.

## Data and backups
- Attendance records are stored in `attendance/attendance.db`.
- Annotation data and uploads are stored in `annotation_dashboard/data.json` and `annotation_dashboard/uploads/`.
- Back up these files before replacing or updating the project.

## Notes
The backend and launcher are Python. The user interface uses HTML/CSS/JavaScript assets retained from the original projects. Run this as a local application; do not expose it publicly without changing default secrets and reviewing deployment security.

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


## HR / internship certificate details (updated)

The Attendance > Admin > Interns section stores each intern's full name as printed on the certificate, personal and family contact numbers, email address, internship duration in months, automatically calculated planned last date, actual last working date when removed early, calculated working duration, and an admin remark/reason for leaving. The Total Interns CSV download includes these fields for All, Active, and Left intern selections.

For an early departure, choose **Remove** and enter the actual last working date and a remark. The planned last date remains separately stored for HR reference; the working duration is calculated inclusively from the start date through the actual last working date. Existing databases are upgraded automatically when the application starts; back up `attendance/attendance.db` before upgrading.
