"""Module-specific, versioned schema migrations (all tables are prefixed ``wr_``).

Nothing here alters an existing attendance table.  Migrations are idempotent and are applied
automatically on start-up and (cheaply re-checked) on every request, so a deleted/rebuilt
attendance.db is repaired without a restart.
"""
import sqlite3
import threading

LATEST = 5
_lock = threading.Lock()

SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS wr_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
INSERT OR IGNORE INTO wr_meta(key,value) VALUES('change_seq','0');
INSERT OR IGNORE INTO wr_meta(key,value) VALUES('config_seq','0');
INSERT OR IGNORE INTO wr_meta(key,value) VALUES('seeded','0');

-- configuration (values are JSON encoded)
CREATE TABLE IF NOT EXISTS wr_button_settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS wr_report_settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS wr_categories(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL COLLATE NOCASE UNIQUE,
  sort_order INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','disabled','archived')),
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);

-- category_id NULL = a global field shown for every category
CREATE TABLE IF NOT EXISTS wr_fields(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  category_id INTEGER REFERENCES wr_categories(id),
  field_key TEXT NOT NULL, label TEXT NOT NULL,
  field_type TEXT NOT NULL CHECK(field_type IN ('text','textarea','number','duration','date','select','multiselect','checkbox')),
  required INTEGER NOT NULL DEFAULT 0, config TEXT NOT NULL DEFAULT '{}',
  sort_order INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','disabled','removed')),
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS wr_fields_key ON wr_fields(IFNULL(category_id,0), field_key);

CREATE TABLE IF NOT EXISTS wr_field_options(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  field_id INTEGER NOT NULL REFERENCES wr_fields(id),
  value TEXT NOT NULL, label TEXT NOT NULL, sort_order INTEGER NOT NULL DEFAULT 0,
  active INTEGER NOT NULL DEFAULT 1, UNIQUE(field_id, value));

-- one daily report per intern per date (the UNIQUE constraint prevents duplicates under concurrency)
CREATE TABLE IF NOT EXISTS wr_reports(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  intern_id INTEGER NOT NULL,          -- id of the intern in attendance.db (a different database file: no FOREIGN KEY)
  work_date TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'Pending' CHECK(status IN ('Pending','Submitted','Absent','Submitted (Late)')),
  submitted_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  UNIQUE(intern_id, work_date));
CREATE INDEX IF NOT EXISTS wr_reports_date ON wr_reports(work_date);

-- the tasks of one daily report: work_category / work_description / work_metrics
CREATE TABLE IF NOT EXISTS wr_tasks(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  report_id INTEGER NOT NULL REFERENCES wr_reports(id),
  position INTEGER NOT NULL,
  category_id INTEGER REFERENCES wr_categories(id),
  category_name TEXT NOT NULL,
  work_description TEXT NOT NULL DEFAULT '',
  work_metrics TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS wr_tasks_report ON wr_tasks(report_id, position);

-- append-only audit trail (admin changes, status corrections, configuration, report edits)
CREATE TABLE IF NOT EXISTS wr_audit(
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
  entity TEXT NOT NULL, entity_id INTEGER, intern_id INTEGER, work_date TEXT, details TEXT);
CREATE TRIGGER IF NOT EXISTS wr_audit_no_delete BEFORE DELETE ON wr_audit
BEGIN SELECT RAISE(ABORT,'Audit records cannot be deleted'); END;
CREATE TRIGGER IF NOT EXISTS wr_audit_no_update BEFORE UPDATE ON wr_audit
BEGIN SELECT RAISE(ABORT,'Audit records cannot be edited'); END;
"""


# v2: every task row now carries an annotation (+count) with its own time, and a time for the work itself
SCHEMA_V2 = [
    "ALTER TABLE wr_tasks ADD COLUMN annotation TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE wr_tasks ADD COLUMN annotation_time TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE wr_tasks ADD COLUMN work_time TEXT NOT NULL DEFAULT ''",
]


# v3: projects (admin-managed list; every row of work belongs to one)
SCHEMA_V3 = [
    """CREATE TABLE IF NOT EXISTS wr_projects(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        sort_order INTEGER NOT NULL DEFAULT 0,
        active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT, updated_at TEXT)""",
    "ALTER TABLE wr_tasks ADD COLUMN project_id INTEGER",
    "ALTER TABLE wr_tasks ADD COLUMN project_name TEXT NOT NULL DEFAULT ''",
]


# v4: admin-defined extra columns for the work report; their values live in wr_tasks.extras (JSON {column id: value})
SCHEMA_V4 = [
    """CREATE TABLE IF NOT EXISTS wr_columns(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        kind TEXT NOT NULL DEFAULT 'text',
        options TEXT NOT NULL DEFAULT '[]',
        required INTEGER NOT NULL DEFAULT 0,
        sort_order INTEGER NOT NULL DEFAULT 0,
        created_at TEXT, updated_at TEXT)""",
    "ALTER TABLE wr_tasks ADD COLUMN extras TEXT NOT NULL DEFAULT '{}'",
]


# v5: real fields for the class and a NUMERIC annotation count (the Overview and the Excel add them up)
SCHEMA_V5 = [
    "ALTER TABLE wr_tasks ADD COLUMN class_name TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE wr_tasks ADD COLUMN annotation_count INTEGER",
]


def current_version(conn):
    try:
        r = conn.execute("SELECT value FROM wr_meta WHERE key='schema_version'").fetchone()
        return int(r[0]) if r else 0
    except sqlite3.OperationalError:
        return 0


def migrate(conn):
    """Bring the module schema up to date.  Safe to call repeatedly and from several threads."""
    if current_version(conn) >= LATEST:
        return
    with _lock:
        v = current_version(conn)
        if v >= LATEST:
            return
        if conn.in_transaction:
            conn.commit()
        if v < 1:
            conn.executescript(SCHEMA_V1)
            from .seed import seed_defaults
            seed_defaults(conn)
            conn.execute("INSERT OR REPLACE INTO wr_meta(key,value) VALUES('schema_version','1')")
        if v < 2:
            have = {r[1] for r in conn.execute("PRAGMA table_info(wr_tasks)")}
            for stmt in SCHEMA_V2:
                col = stmt.split("ADD COLUMN ")[1].split()[0]
                if col not in have:
                    conn.execute(stmt)
            # the popup text used to promise "what the rest of the team has done" - interns now only see their own work
            conn.execute("UPDATE wr_button_settings SET value=? WHERE key='popup_description' AND value=?",
                         ('"Submit the work you have completed today. Only you can see your own entries."',
                          '"Submit the work you have completed and see what the rest of the team has done."'))
            conn.execute("INSERT OR REPLACE INTO wr_meta(key,value) VALUES('schema_version','2')")
        if v < 3:
            have = {r[1] for r in conn.execute("PRAGMA table_info(wr_tasks)")}
            for stmt in SCHEMA_V3:
                if stmt.startswith("ALTER") and stmt.split("ADD COLUMN ")[1].split()[0] in have:
                    continue
                conn.execute(stmt)
            conn.execute("INSERT OR REPLACE INTO wr_meta(key,value) VALUES('schema_version','3')")
        if v < 4:
            have = {r[1] for r in conn.execute("PRAGMA table_info(wr_tasks)")}
            for stmt in SCHEMA_V4:
                if stmt.startswith("ALTER") and stmt.split("ADD COLUMN ")[1].split()[0] in have:
                    continue
                conn.execute(stmt)
            conn.execute("INSERT OR REPLACE INTO wr_meta(key,value) VALUES('schema_version','4')")
        if v < 5:
            have = {r[1] for r in conn.execute("PRAGMA table_info(wr_tasks)")}
            for stmt in SCHEMA_V5:
                if stmt.split("ADD COLUMN ")[1].split()[0] not in have:
                    conn.execute(stmt)
            # Older rows kept "annotation 100 img sbi" as free text.  When that text holds exactly ONE number it is taken as
            # the count (the original text is never touched); anything less clear stays uncounted instead of being guessed.
            import re as _re
            for r in conn.execute("SELECT id, annotation FROM wr_tasks WHERE annotation_count IS NULL AND annotation<>''").fetchall():
                nums = _re.findall(r"\d+", r["annotation"])
                if len(nums) == 1:
                    conn.execute("UPDATE wr_tasks SET annotation_count=? WHERE id=?", (int(nums[0]), r["id"]))
            conn.execute("INSERT OR REPLACE INTO wr_meta(key,value) VALUES('schema_version','5')")
        conn.commit()
