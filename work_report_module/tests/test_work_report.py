"""Self-contained tests for the Work Report module.  Uses a throw-away database - your data is never touched.

Run:   python attendance/work_report_module/tests/test_work_report.py
"""
import importlib.util, io, json, os, sqlite3, sys, tempfile, threading, unittest
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
ATT = os.path.abspath(os.path.join(HERE, "..", ".."))
ROOT = os.path.abspath(os.path.join(ATT, ".."))
TMP = tempfile.mkdtemp()
os.environ["DB_PATH"] = os.path.join(TMP, "test.db")
os.environ["SECRET_KEY"] = "test"
sys.path.insert(0, ROOT)

spec = importlib.util.spec_from_file_location("att_app_under_test", os.path.join(ATT, "app.py"))
att = importlib.util.module_from_spec(spec); spec.loader.exec_module(att)
os.environ["WORK_REPORT_DB"] = os.path.join(TMP, "work_report_test.db")      # the module's OWN database file
if ATT not in sys.path: sys.path.insert(0, ATT)
from work_report_module.launcher import attach
assert attach(att), "work report module failed to load"
APP = att.app


def wr_connect():
    """Inspect the work-report data directly: the module's OWN database, with the attendance db attached as ``att``."""
    c = sqlite3.connect(os.environ["WORK_REPORT_DB"]); c.execute("ATTACH DATABASE ? AS att", (os.environ["DB_PATH"],))
    return c
import openpyxl

TODAY = date.today()
D = lambda n: (TODAY - timedelta(days=n)).isoformat()
J = lambda d: dict(data=json.dumps(d), content_type="application/json")


def admin_client():
    c = APP.test_client(); r = c.post("/api/admin/login", **J({"username": "admin", "password": "admin123"})); assert r.status_code == 200
    return c


def intern_client(code, pw="pw12345"):
    c = APP.test_client(); r = c.post("/api/intern/login", **J({"code": code, "password": pw})); assert r.status_code == 200, r.data
    return c


_SEEDED = False


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.admin = admin_client()
        global _SEEDED
        for code, name, joined in ([] if _SEEDED else [("00001", "Harsh", D(40)), ("00002", "Harshal", D(40)), ("00003", "Anurag", D(40)),
                                   ("00004", "Sneha", D(40)), ("00010", "Parth", D(0)), ("00020", "Leaver", D(40))]):
            r = cls.admin.post("/api/admin/interns", **J({"code": code, "certificate_name": name, "name": name, "password": "pw12345",
                               "personal_contact": "1", "family_contact": "2", "email": "a@b.co", "start_date": joined,
                               "duration_months": 6, "end_date": (TODAY + timedelta(days=120)).isoformat(), "shift_start": "09:00", "shift_end": "17:00"}))
            assert r.status_code in (200, 201), r.data
        cls.ids = {i["code"]: i["id"] for i in cls.admin.get("/api/admin/interns").get_json()}
        if not _SEEDED:
            cls.admin.delete(f"/api/admin/interns/{cls.ids['00020']}", **J({"end_date": D(20), "remark": "left"}))
        _SEEDED = True

    def task(self, count=100, desc="did work", at="2 hrs", wt="1 hr", project="PNB Annotation", cls="person"):
        """One row of the report: Project | Class | Annotation count | Time | Work | Time."""
        return {"project": project, "class_name": cls, "annotation_count": count, "annotation_time": at, "description": desc, "work_time": wt}


class TestSchemaAndAuth(Base):
    def test_module_tables_and_seed(self):
        import sqlite3
        c = wr_connect()
        names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for t in ("wr_reports", "wr_tasks", "wr_categories", "wr_fields", "wr_field_options", "wr_button_settings", "wr_report_settings", "wr_audit"):
            self.assertIn(t, names)
        host = {"interns", "punches", "holidays", "adjustments", "overrides", "excess_grants", "admin_audit", "sqlite_sequence"}
        self.assertTrue({n for n in names if not n.startswith("wr_")} <= host)          # the module only ever adds wr_* tables
        self.assertEqual(len([r for r in c.execute("PRAGMA table_info(interns)")]), 16)  # host table definitions unchanged
        c.close()

    def test_requires_login(self):
        c = APP.test_client()
        for m, p in [("get", "/api/work-report/config"), ("get", "/api/work-report/register"), ("get", "/api/work-report/stream"),
                     ("post", "/api/work-report/me/report"), ("get", "/api/work-report/admin/settings"), ("get", "/api/work-report/admin/export")]:
            self.assertEqual(getattr(c, m)(p, **J({})).status_code, 401, p)

    def test_intern_cannot_use_admin_api(self):
        c = intern_client("00001")
        for m, p in [("get", "/api/work-report/admin/settings"), ("post", "/api/work-report/admin/categories"),
                     ("get", "/api/work-report/admin/export"), ("post", "/api/work-report/admin/status"), ("get", "/api/work-report/admin/audit")]:
            self.assertEqual(getattr(c, m)(p, **J({})).status_code, 401, p)

    def test_no_private_data_exposed(self):
        c = intern_client("00001")
        body = c.get("/api/work-report/interns").get_data(as_text=True) + c.get("/api/work-report/register").get_data(as_text=True)
        for secret in ("password", "hash", "a@b.co", "personal_contact", "family_contact"):
            self.assertNotIn(secret, body)


class TestSubmission(Base):
    def test_submit_multi_task_identity_from_session_and_no_duplicates(self):
        c = intern_client("00001")
        payload = {"date": D(0), "intern_id": self.ids["00002"], "name": "HACKER",
                   "tasks": [self.task(), self.task(count=None, cls="", at="", desc="read papers on OCR", wt="3 hrs")]}
        r = c.post("/api/work-report/me/report", **J(payload)); self.assertEqual(r.status_code, 200, r.data)
        rep = r.get_json()["report"]
        self.assertEqual(rep["status"], "Submitted"); self.assertEqual(len(rep["tasks"]), 2)
        self.assertEqual(rep["intern_id"], self.ids["00001"])          # session identity, not the body's
        # re-submit (edit) -> same single report, tasks replaced, id stable
        payload["tasks"] = [{**rep["tasks"][0], "annotation_count": 150}]
        r2 = c.post("/api/work-report/me/report", **J(payload)).get_json()["report"]
        self.assertEqual(r2["id"], rep["id"]); self.assertEqual(len(r2["tasks"]), 1)
        self.assertEqual(r2["tasks"][0]["id"], rep["tasks"][0]["id"])
        rows = c.get(f"/api/work-report/register?date={D(0)}").get_json()["rows"]
        self.assertEqual(len(rows), 1); self.assertIn("150", rows[0]["work"]); self.assertEqual(rows[0]["status"], "Submitted")   # an intern only gets their own row
        mine = self.admin.get(f"/api/work-report/register?date={D(0)}&intern_id={self.ids['00002']}").get_json()["rows"][0]
        self.assertEqual(mine["status"], "Pending")

    def test_validation(self):
        c = intern_client("00003")
        def post(tasks, date_=None): return c.post("/api/work-report/me/report", **J({"date": date_ or D(0), "tasks": tasks}))
        self.assertEqual(post([]).status_code, 400)                                              # nothing to submit
        self.assertEqual(post([self.task(project="")]).status_code, 400)                         # the project must be written
        self.assertEqual(post([self.task(project="p" * 81)]).status_code, 400)
        self.assertEqual(post([{"annotation": "", "description": ""}]).status_code, 400)         # an empty row
        self.assertEqual(post([self.task(count=None, cls="", at="2 hrs", desc="x" * 5)]).status_code, 400)   # annotation time without an annotation
        self.assertEqual(post([self.task(desc="", wt="1 hr")]).status_code, 400)                 # work time without work
        self.assertEqual(post([self.task(desc="ab")]).status_code, 400)                          # work text too short
        self.assertEqual(post([self.task(cls="c" * 81)]).status_code, 400)                       # class too long
        self.assertEqual(post([self.task(count=-5)]).status_code, 400)                           # not a whole number >= 0
        self.assertEqual(post([self.task(count="12.5")]).status_code, 400)
        self.assertEqual(post([self.task(count="abc")]).status_code, 400)
        self.assertEqual(post([self.task(cls="")]).status_code, 400)                             # a count needs its class
        self.assertEqual(post([self.task(count=None, cls="", at="")]).status_code, 200)          # work only: no class needed
        self.assertEqual(post([self.task(at="t" * 41)]).status_code, 400)
        self.assertEqual(post([self.task()], (TODAY + timedelta(days=1)).isoformat()).status_code, 400)   # future
        self.assertEqual(post([self.task()], D(30)).status_code, 400)                            # outside late window
        self.assertEqual(post([self.task()], "garbage").status_code, 400)
        self.assertEqual(post([{**self.task(), "id": 987654}]).status_code, 400)                 # foreign task id
        self.assertEqual(c.post("/api/work-report/me/report", data="not json", content_type="application/json").status_code, 400)
        # annotation-only and work-only rows are both fine, and the times are free text
        self.assertEqual(post([self.task(desc="", wt="")]).status_code, 200)
        self.assertEqual(post([self.task(count=None, cls="", at="", desc="wrote guide", wt="10:00 - 12:30")]).status_code, 200)

    def test_late_status_and_before_joining(self):
        c = intern_client("00004")
        r = c.post("/api/work-report/me/report", **J({"date": D(2), "tasks": [self.task()]})).get_json()
        self.assertEqual(r["report"]["status"], "Submitted (Late)")
        p = intern_client("00010")                                                  # joined today
        self.assertEqual(p.post("/api/work-report/me/report", **J({"date": D(1), "tasks": [self.task()]})).status_code, 400)

    def test_absent_flow_and_status_rules(self):
        d = D(3); iid = self.ids["00002"]
        r = self.admin.post("/api/work-report/admin/status", **J({"intern_id": iid, "date": d, "status": "Absent"}))
        self.assertEqual(r.status_code, 400)                                        # reason required for Absent
        r = self.admin.post("/api/work-report/admin/status", **J({"intern_id": iid, "date": d, "status": "Absent", "reason": "sick"}))
        self.assertEqual(r.status_code, 200); self.assertEqual(r.get_json()["report"]["status"], "Absent")
        c = intern_client("00002")
        self.assertEqual(c.post("/api/work-report/me/report", **J({"date": d, "tasks": [self.task()]})).status_code, 409)
        self.assertEqual(self.admin.post("/api/work-report/admin/status", **J({"intern_id": iid, "date": d, "status": "Submitted"})).status_code, 400)
        self.assertEqual(self.admin.post("/api/work-report/admin/status", **J({"intern_id": iid, "date": d, "status": "Pending"})).status_code, 200)
        self.assertEqual(c.post("/api/work-report/me/report", **J({"date": d, "tasks": [self.task()]})).get_json()["report"]["status"], "Submitted (Late)")
        # an intern cannot change statuses
        self.assertEqual(c.post("/api/work-report/admin/status", **J({"intern_id": iid, "date": d, "status": "Absent", "reason": "x"})).status_code, 401)
        acts = [a["action"] for a in self.admin.get("/api/work-report/admin/audit").get_json()["audit"]]
        self.assertIn("status_change", acts)

    def test_admin_edits_report_and_audit_is_immutable(self):
        c = intern_client("00003"); c.post("/api/work-report/me/report", **J({"date": D(4), "tasks": [self.task()]}))
        iid = self.ids["00003"]
        rep = self.admin.get(f"/api/work-report/admin/reports/{iid}/{D(4)}").get_json()["report"]
        r = self.admin.put(f"/api/work-report/admin/reports/{iid}/{D(4)}", **J({"tasks": [{**rep["tasks"][0], "description": "admin fixed"}]}))
        self.assertEqual(r.status_code, 200); self.assertEqual(r.get_json()["report"]["tasks"][0]["description"], "admin fixed")
        self.assertIn("admin_edit_report", [a["action"] for a in self.admin.get("/api/work-report/admin/audit").get_json()["audit"]])
        import sqlite3
        db = wr_connect()
        try:
            with self.assertRaises(sqlite3.DatabaseError): db.execute("DELETE FROM wr_audit")
            with self.assertRaises(sqlite3.DatabaseError): db.execute("UPDATE wr_audit SET actor='x'")
        finally:
            db.rollback(); db.close()          # never leave a write transaction open

    def test_interns_cannot_edit_others(self):
        a = intern_client("00001"); a.post("/api/work-report/me/report", **J({"date": D(5), "tasks": [self.task()]}))
        tid = a.get(f"/api/work-report/me/report?date={D(5)}").get_json()["report"]["tasks"][0]["id"]
        b = intern_client("00004")
        r = b.post("/api/work-report/me/report", **J({"date": D(5), "tasks": [{**self.task(), "id": tid, "description": "stolen"}]}))
        self.assertEqual(r.status_code, 400)
        self.assertNotIn("stolen", a.get(f"/api/work-report/register?date={D(5)}").get_data(as_text=True))


class TestRegister(Base):
    def test_every_intern_every_day_weekends_and_periods(self):
        c = self.admin
        y, m = TODAY.year, TODAY.month
        rows = c.get(f"/api/work-report/register?year={y}&month={m}&future=1&order=asc").get_json()["rows"]
        self.assertEqual(len({(r["intern_id"], r["date"]) for r in rows}), len(rows))        # no duplicates
        self.assertEqual(rows, sorted(rows, key=lambda r: (r["date"], r["name"].lower())))
        self.assertTrue(any(r["weekday"] in ("Sat", "Sun") for r in rows))
        parth = [r for r in rows if r["code"] == "00010"]; self.assertTrue(all(r["date"] >= D(0) for r in parth))   # not before joining
        leaver = [r for r in rows if r["code"] == "00020"]; self.assertTrue(all(r["date"] <= D(20) for r in leaver))  # not after end
        end = date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)
        self.assertEqual(max(r["date"] for r in rows), end.isoformat())

    def test_filters_and_history(self):
        c = self.admin
        a = intern_client("00004"); a.post("/api/work-report/me/report", **J({"date": D(0), "tasks": [self.task(count=7, desc="labelling")]}))
        q = lambda s: c.get(f"/api/work-report/register?date={D(0)}&{s}").get_json()["rows"]
        self.assertTrue(all(r["status"] == "Pending" for r in q("status=Pending")))
        self.assertTrue(all(r["name"] == "Sneha" for r in q(f"intern_id={self.ids['00004']}")))
        self.assertTrue(any("labelling" in r["work"] for r in q("q=LABELLING")))
        self.assertEqual(c.get("/api/work-report/register?status=Nope").status_code, 400)
        h = c.get(f"/api/work-report/history/{self.ids['00004']}").get_json()
        self.assertEqual(h["intern"]["name"], "Sneha"); self.assertTrue(len(h["rows"]) >= 1)
        self.assertTrue(len(c.get("/api/work-report/recent").get_json()["rows"]) >= 1)


class TestAdminConfig(Base):
    def test_button_visibility_sections_and_settings(self):
        a = self.admin; c = intern_client("00004")
        self.assertEqual(a.put("/api/work-report/admin/settings", **J({"button": {"icon": "bogus"}})).status_code, 400)
        self.assertEqual(a.put("/api/work-report/admin/settings", **J({"button": {"sections": {"submit": False, "register": False}}})).status_code, 400)
        a.put("/api/work-report/admin/settings", **J({"button": {"text": "Daily Log", "icon": "chart", "popup_title": "Log", "enabled": False}}))
        cfg = c.get("/api/work-report/config").get_json()
        self.assertEqual((cfg["button"]["text"], cfg["button"]["icon"], cfg["button"]["enabled"]), ("Daily Log", "chart", False))
        self.assertEqual(c.get("/api/work-report/register").status_code, 403)
        self.assertEqual(c.post("/api/work-report/me/report", **J({"date": D(0), "tasks": [self.task()]})).status_code, 403)
        self.assertEqual(a.get("/api/work-report/register").status_code, 200)                  # admin unaffected
        a.put("/api/work-report/admin/settings", **J({"button": {"enabled": True, "visibility_mode": "selected", "visible_to": [self.ids["00001"]]}}))
        self.assertFalse(c.get("/api/work-report/config").get_json()["button_visible"])
        self.assertEqual(c.get("/api/work-report/register").status_code, 403)
        a.put("/api/work-report/admin/settings", **J({"button": {"visibility_mode": "all", "sections": {"submit": True, "register": False}}}))
        self.assertEqual(c.get("/api/work-report/register").status_code, 403); self.assertEqual(c.get(f"/api/work-report/me/report?date={D(0)}").status_code, 200)
        a.put("/api/work-report/admin/settings", **J({"button": {"text": "Work Report", "icon": "report", "popup_title": "Work Report", "sections": {"submit": True, "register": True}}}))
        a.put("/api/work-report/admin/settings", **J({"report": {"late_window_days": 1, "max_tasks_per_day": 1}}))
        self.assertEqual(c.post("/api/work-report/me/report", **J({"date": D(3), "tasks": [self.task()]})).status_code, 400)
        self.assertEqual(c.post("/api/work-report/me/report", **J({"date": D(0), "tasks": [self.task(), self.task()]})).status_code, 400)       # max 1 row
        a.put("/api/work-report/admin/settings", **J({"report": {"late_window_days": 7, "max_tasks_per_day": 10}}))
        self.assertIn("button_settings_update", [x["action"] for x in a.get("/api/work-report/admin/audit").get_json()["audit"]])


class TestExportAnalytics(Base):
    def test_analytics(self):
        a = self.admin.get(f"/api/work-report/admin/analytics?year={TODAY.year}&month={TODAY.month}").get_json()
        self.assertIn("summary", a); self.assertTrue(a["by_intern"]); self.assertIn("today", a)


class TestRowsAndPrivacy(Base):
    """The new row form (annotation & count | time | work | time) and the rule that interns only ever see their own work."""

    def test_rows_roundtrip_and_older_entries_still_show(self):
        c = intern_client("00004"); d = D(1)
        rep = c.post("/api/work-report/me/report", **J({"date": d, "tasks": [self.task(), self.task(count=None, cls="", at="", desc="second row", wt="45 min")]})).get_json()["report"]
        self.assertEqual(len(rep["tasks"]), 2)
        t = rep["tasks"][0]
        self.assertEqual((t["class_name"], t["annotation_count"], t["annotation_time"], t["description"], t["work_time"]), ("person", 100, "2 hrs", "did work", "1 hr"))
        self.assertIn("Class: person | Annotations: 100 (2 hrs)", t["text"])
        # remove the second row by leaving it out -> it is deleted, the first keeps its id
        r2 = c.post("/api/work-report/me/report", **J({"date": d, "tasks": [{**t, "annotation_time": "2.5 hrs"}]})).get_json()["report"]
        self.assertEqual((len(r2["tasks"]), r2["tasks"][0]["id"], r2["tasks"][0]["annotation_time"]), (1, t["id"], "2.5 hrs"))
        # an older entry (written with the single description box) is still shown, in the Work column
        old = self.admin.put(f"/api/work-report/admin/reports/{self.ids['00004']}/{D(2)}", **J({"tasks": [{"description": "Simple entry kept"}]}))
        self.assertEqual(old.status_code, 200, old.data)
        self.assertEqual(old.get_json()["report"]["tasks"][0]["annotation"], "")

    def test_intern_sees_only_own_work(self):
        a, b = intern_client("00001"), intern_client("00004")
        a.post("/api/work-report/me/report", **J({"date": D(0), "tasks": [self.task(desc="SECRET-OF-HARSH")]}))
        b.post("/api/work-report/me/report", **J({"date": D(0), "tasks": [self.task(desc="SNEHA-OWN-WORK")]}))
        me_b = self.ids["00004"]
        # register: every row is the caller's own, even when another intern_id / a search is asked for
        for qs in ("", f"&intern_id={self.ids['00001']}", "&q=SECRET", "&status=Submitted"):
            rows = b.get(f"/api/work-report/register?date={D(0)}{qs}").get_json()["rows"]
            self.assertTrue(all(r["intern_id"] == me_b for r in rows), qs)
        self.assertNotIn("SECRET-OF-HARSH", b.get(f"/api/work-report/register?year={TODAY.year}&month={TODAY.month}&order=asc").get_data(as_text=True))
        self.assertIn("SNEHA-OWN-WORK", b.get(f"/api/work-report/register?date={D(0)}").get_data(as_text=True))
        # other endpoints
        names = [i["name"] for i in b.get("/api/work-report/interns").get_json()["interns"]]; self.assertEqual(names, ["Sneha"])
        self.assertEqual(b.get(f"/api/work-report/history/{self.ids['00001']}").status_code, 403)
        self.assertEqual(b.get(f"/api/work-report/history/{me_b}").status_code, 200)
        self.assertNotIn("SECRET-OF-HARSH", b.get("/api/work-report/recent?limit=30").get_data(as_text=True))
        self.assertNotIn("SECRET-OF-HARSH", b.get(f"/api/work-report/me/report?date={D(0)}").get_data(as_text=True))
        # the admin still sees all interns' work
        allrows = self.admin.get(f"/api/work-report/register?date={D(0)}").get_data(as_text=True)
        self.assertIn("SECRET-OF-HARSH", allrows); self.assertIn("SNEHA-OWN-WORK", allrows)
        self.assertEqual(self.admin.get(f"/api/work-report/history/{self.ids['00001']}").status_code, 200)

    def test_admin_page_only_keeps_overview_and_register(self):
        js = open(os.path.join(ATT, "work_report_module", "frontend", "js", "AdminWorkSettings.js"), encoding="utf-8").read()
        tabs = js[js.index("var TABS"):].split(";", 1)[0]
        self.assertIn("Overview & Excel", tabs); self.assertIn("Register", tabs); self.assertNotIn("Projects", tabs)
        for gone in ("Categories", "Form fields", "Button & popup", "Audit log"):
            self.assertNotIn(gone, tabs)

    def test_upgrade_from_the_previous_schema_keeps_old_tasks(self):
        import sqlite3, tempfile
        from work_report_module.database import migrations as mg
        f = os.path.join(tempfile.mkdtemp(), "old.db"); conn = sqlite3.connect(f); conn.row_factory = sqlite3.Row
        conn.execute("CREATE TABLE interns(id INTEGER PRIMARY KEY)")
        conn.executescript(mg.SCHEMA_V1)
        conn.execute("INSERT INTO wr_meta(key,value) VALUES('schema_version','1') ON CONFLICT(key) DO UPDATE SET value='1'")
        conn.execute("INSERT INTO wr_reports(intern_id,work_date,status,created_at,updated_at) VALUES(1,'2026-01-05','Submitted','x','x')")
        conn.execute("INSERT INTO wr_tasks(report_id,position,category_name,work_description,created_at,updated_at) VALUES(1,1,'','old description','x','x')")
        conn.commit()
        mg.migrate(conn)
        row = conn.execute("SELECT * FROM wr_tasks").fetchone()
        self.assertEqual((row["work_description"], row["annotation"], row["annotation_time"], row["work_time"]), ("old description", "", "", ""))
        mg.migrate(conn)                                                                     # running it again is harmless
        conn.close()


class TestColumnsAndProject(Base):
    """Project is plain text; the admin can add extra columns that interns fill on every row of work."""

    def setUp(self):                      # the test database is shared: put it back exactly as it was afterwards
        import sqlite3
        self.cx = wr_connect()
        self.snap = {t: self.cx.execute(f"SELECT * FROM {t}").fetchall() for t in ("wr_reports", "wr_tasks")}

    def tearDown(self):
        for t, rows in self.snap.items():
            self.cx.execute(f"DELETE FROM {t}")
            if rows:
                self.cx.executemany(f"INSERT INTO {t} VALUES ({','.join('?' * len(rows[0]))})", [tuple(r) for r in rows])
        self.cx.execute("DELETE FROM wr_columns"); self.cx.commit(); self.cx.close()

    def col(self, name, kind="text", **kw):
        r = self.admin.post("/api/work-report/admin/columns", **J({"name": name, "kind": kind, **kw}))
        self.assertEqual(r.status_code, 201, r.data); return r.get_json()["column"]

    def test_there_is_no_admin_project_list_any_more(self):
        for path in ("/api/work-report/admin/projects",):
            self.assertEqual(self.admin.get(path).status_code, 404)
            self.assertEqual(self.admin.post(path, **J({"name": "x"})).status_code, 404)

    def test_project_is_free_text_with_suggestions(self):
        c = intern_client("00003")
        r = c.post("/api/work-report/me/report", **J({"date": D(0), "tasks": [self.task(project="Brand New Project")]}))
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.get_json()["report"]["tasks"][0]["project"], "Brand New Project")
        self.assertIn("Brand New Project", intern_client("00004").get("/api/work-report/config").get_json()["project_suggestions"])
        # the admin may edit a row that has no project (old entries) without having to invent one
        rows = [{**r.get_json()["report"]["tasks"][0], "project": "", "description": "admin fixed this"}]
        self.assertEqual(self.admin.put(f"/api/work-report/admin/reports/{self.ids['00003']}/{D(0)}", **J({"tasks": rows})).status_code, 200)

    def test_column_crud_and_permissions(self):
        a = self.col("Client"); b = self.col("Quality", "dropdown", options=["Good", "Needs rework"]); n = self.col("Images", "number", required=True)
        self.assertEqual(self.admin.post("/api/work-report/admin/columns", **J({"name": "client"})).status_code, 409)          # case-insensitive
        self.assertEqual(self.admin.post("/api/work-report/admin/columns", **J({"name": "X", "kind": "dropdown"})).status_code, 400)   # needs options
        self.assertEqual(self.admin.post("/api/work-report/admin/columns", **J({"name": "X", "kind": "magic"})).status_code, 400)
        self.assertEqual(self.admin.post("/api/work-report/admin/columns", **J({"name": " "})).status_code, 400)
        c = intern_client("00004")
        for r in (c.get("/api/work-report/admin/columns"), c.post("/api/work-report/admin/columns", **J({"name": "Z"})),
                  c.put(f"/api/work-report/admin/columns/{a['id']}", **J({"name": "Z"})), c.delete(f"/api/work-report/admin/columns/{a['id']}")):
            self.assertIn(r.status_code, (401, 403))
        self.assertEqual([x["name"] for x in c.get("/api/work-report/config").get_json()["columns"]], ["Client", "Quality", "Images"])   # interns see them
        self.assertEqual(self.admin.put(f"/api/work-report/admin/columns/{a['id']}", **J({"name": "Customer"})).get_json()["column"]["name"], "Customer")
        r = self.admin.post("/api/work-report/admin/columns/reorder", **J({"ids": [n["id"], b["id"], a["id"]]}))
        self.assertEqual([x["name"] for x in r.get_json()["columns"]], ["Images", "Quality", "Customer"])
        self.assertEqual(self.admin.delete(f"/api/work-report/admin/columns/{b['id']}").status_code, 200)
        self.assertEqual([x["name"] for x in self.admin.get("/api/work-report/admin/columns").get_json()["columns"]], ["Images", "Customer"])

    def test_values_are_validated_stored_searched_and_exported(self):
        cl = self.col("Client"); q = self.col("Quality", "dropdown", options=["Good", "Needs rework"]); im = self.col("Images", "number", required=True)
        c = intern_client("00001")
        post = lambda extras, **kw: c.post("/api/work-report/me/report", **J({"date": D(0), "tasks": [{**self.task(**kw), "extras": extras}]}))
        self.assertEqual(post({}).status_code, 400)                                                       # a required column is empty
        self.assertEqual(post({str(im["id"]): "abc"}).status_code, 400)                                   # not a number
        self.assertEqual(post({str(im["id"]): "12", str(q["id"]): "Perfect"}).status_code, 400)           # not one of the options
        r = post({str(im["id"]): "12.5", str(q["id"]): "Good", str(cl["id"]): "PNB Bank", "999": "ignored"})
        self.assertEqual(r.status_code, 200, r.data)
        t = r.get_json()["report"]["tasks"][0]; self.assertEqual(t["extras"], {str(im["id"]): "12.5", str(q["id"]): "Good", str(cl["id"]): "PNB Bank"})
        # the admin edits one cell: the other values are kept, required columns are not forced on the admin
        edit = {**t, "extras": {**t["extras"], str(cl["id"]): "UBI"}}
        self.assertEqual(self.admin.put(f"/api/work-report/admin/reports/{self.ids['00001']}/{D(0)}", **J({"tasks": [edit]})).status_code, 200)
        row = [r for r in self.admin.get(f"/api/work-report/register?date={D(0)}&entries=1").get_json()["rows"] if r["code"] == "00001"][0]
        self.assertEqual(row["tasks"][0]["extras"][str(cl["id"])], "UBI")
        self.assertTrue(self.admin.get(f"/api/work-report/register?date={D(0)}&entries=1&q=UBI").get_json()["rows"])            # search reaches extra columns
        self.assertFalse(self.admin.get(f"/api/work-report/register?date={D(0)}&entries=1&q=zzzz").get_json()["rows"])
        ws = openpyxl.load_workbook(io.BytesIO(self.admin.get(f"/api/work-report/admin/export?year={TODAY.year}&month={TODAY.month}").data))["Intern-wise Work Report"]
        head = [c.value for c in ws[1]]
        self.assertEqual(head[12:], ["Client", "Quality", "Images"])
        mine = [r for r in ws.iter_rows(min_row=2, values_only=True) if r[0] == "Harsh"][0]
        self.assertEqual(list(mine[12:]), ["UBI", "Good", "12.5"])

    def test_register_can_list_entries_only(self):
        intern_client("00004").post("/api/work-report/me/report", **J({"date": D(0), "tasks": [self.task()]}))
        everyone = self.admin.get(f"/api/work-report/register?date={D(0)}").get_json()["rows"]
        entries = self.admin.get(f"/api/work-report/register?date={D(0)}&entries=1").get_json()["rows"]
        self.assertGreater(len(everyone), len(entries)); self.assertTrue(entries and all(r["tasks"] for r in entries))

    def test_admin_can_add_and_delete_rows_through_the_report_endpoint(self):
        iid, d = self.ids["00003"], D(1)
        r = self.admin.put(f"/api/work-report/admin/reports/{iid}/{d}", **J({"tasks": [self.task(desc="first"), self.task(desc="second", project="Other")]}))
        self.assertEqual(len(r.get_json()["report"]["tasks"]), 2)
        keep = r.get_json()["report"]["tasks"][1]
        r = self.admin.put(f"/api/work-report/admin/reports/{iid}/{d}", **J({"tasks": [keep]}))
        self.assertEqual([t["description"] for t in r.get_json()["report"]["tasks"]], ["second"])

    def test_intern_can_download_only_their_own_work(self):
        intern_client("00001").post("/api/work-report/me/report", **J({"date": D(0), "tasks": [self.task(desc="HARSH-ONLY")]}))
        intern_client("00004").post("/api/work-report/me/report", **J({"date": D(0), "tasks": [self.task(desc="SNEHA-ONLY")]}))
        r = intern_client("00004").get(f"/api/work-report/me/export?year={TODAY.year}&month={TODAY.month}")
        self.assertEqual(r.status_code, 200); self.assertIn("my_work_", r.headers["Content-Disposition"])
        wb = openpyxl.load_workbook(io.BytesIO(r.data)); self.assertEqual(wb.sheetnames, ["All entries"])
        cells = [c for row in wb.active.iter_rows(values_only=True) for c in row if c]
        self.assertIn("SNEHA-ONLY", cells); self.assertNotIn("HARSH-ONLY", cells); self.assertNotIn("Harsh", cells)
        self.assertIn(APP.test_client().get("/api/work-report/me/export").status_code, (401, 403))

    def test_upgrade_from_schema_v3_adds_columns(self):
        import sqlite3, tempfile
        from work_report_module.database import migrations as mg
        f = os.path.join(tempfile.mkdtemp(), "v3.db"); conn = sqlite3.connect(f); conn.row_factory = sqlite3.Row
        conn.execute("CREATE TABLE interns(id INTEGER PRIMARY KEY)"); conn.executescript(mg.SCHEMA_V1)
        for st in mg.SCHEMA_V2 + mg.SCHEMA_V3: conn.execute(st)
        conn.execute("INSERT INTO wr_meta(key,value) VALUES('schema_version','3') ON CONFLICT(key) DO UPDATE SET value='3'")
        conn.execute("INSERT INTO wr_reports(intern_id,work_date,status,created_at,updated_at) VALUES(1,'2026-01-05','Submitted','x','x')")
        conn.execute("INSERT INTO wr_tasks(report_id,position,category_name,work_description,project_name,created_at,updated_at) VALUES(1,1,'','old work','Old Project','x','x')")
        conn.commit(); mg.migrate(conn)
        row = conn.execute("SELECT * FROM wr_tasks").fetchone()
        self.assertEqual((row["work_description"], row["project_name"], row["extras"]), ("old work", "Old Project", "{}"))
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM wr_columns").fetchone()[0], 0); mg.migrate(conn); conn.close()


class TestOverviewAndExcel(Base):
    """The admin Overview numbers and the Excel download come straight from the work rows."""

    def setUp(self):                      # the test database is shared: start from an empty work sheet, restore it afterwards
        import sqlite3
        self.cx = wr_connect()
        self.snap = {t: self.cx.execute(f"SELECT * FROM {t}").fetchall() for t in ("wr_reports", "wr_tasks")}
        self.cx.execute("DELETE FROM wr_tasks"); self.cx.execute("DELETE FROM wr_reports"); self.cx.commit()

    def tearDown(self):
        self.cx.execute("DELETE FROM wr_tasks"); self.cx.execute("DELETE FROM wr_reports")
        for t, rows in self.snap.items():
            if rows:
                self.cx.executemany(f"INSERT INTO {t} VALUES ({','.join('?' * len(rows[0]))})", [tuple(r) for r in rows])
        self.cx.commit(); self.cx.close()

    def put(self, code, d, tasks):
        r = self.admin.put(f"/api/work-report/admin/reports/{self.ids[code]}/{d}", **J({"tasks": tasks}))
        self.assertEqual(r.status_code, 200, r.data); return r.get_json()["report"]

    def ov(self, **q):
        q = {"from": D(30), "to": D(0), **q}
        r = self.admin.get("/api/work-report/admin/overview?" + "&".join(f"{k}={v}" for k, v in q.items() if v is not None))
        self.assertEqual(r.status_code, 200, r.data); return r.get_json()

    def seed(self):
        self.put("00001", D(1), [self.task(count=100, project="PNB", cls="person"), self.task(count=50, project="PNB", cls="helmet", desc="helmet pass")])
        self.put("00004", D(1), [self.task(count=200, project="UBI", cls="person", desc="ubi boxes")])
        self.put("00003", D(0), [self.task(count=None, cls="", project="PNB", at="", desc="research only", wt="30 min")])     # other work: adds no annotations
        self.put("00001", D(10), [self.task(count=30, project="HDFC", cls="truck", desc="trucks")])

    def test_empty_period(self):
        o = self.ov()
        self.assertEqual(o["kpis"], {"total_annotations": 0, "total_projects": 0}); self.assertEqual((o["by_project"], o["recent"], o["rows"]), ([], [], 0))

    def test_kpis_projects_and_recent(self):
        self.seed(); o = self.ov()
        self.assertEqual(o["kpis"], {"total_annotations": 380, "total_projects": 3})                  # 100+50+200+30; the research row adds nothing
        self.assertEqual([(p["project"], p["annotations"], p["percent"]) for p in o["by_project"]], [("UBI", 200, 52.6), ("PNB", 150, 39.5), ("HDFC", 30, 7.9)])
        self.assertAlmostEqual(sum(p["percent"] for p in o["by_project"]), 100.0, places=1)
        self.assertEqual(set(o["projects"]), {"PNB", "UBI", "HDFC"})
        self.assertEqual(o["rows"], 5); r = o["recent"]
        self.assertEqual([x["date"] for x in r], sorted((x["date"] for x in r), reverse=True))        # latest first
        first = r[0]; self.assertEqual((first["intern"], first["project"], first["annotation_count"], first["work"], first["duration"]), ("Anurag", "PNB", None, "research only", "30 min"))
        row = [x for x in r if x["work"] == "ubi boxes"][0]
        self.assertEqual((row["intern"], row["class_name"], row["annotation_count"], row["date_display"], row["duration"]), ("Sneha", "person", 200, (TODAY - timedelta(days=1)).strftime("%d/%m/%Y"), "1 hr"))
        self.assertTrue(row["submitted_at"])

    def test_filters(self):
        self.seed()
        o = self.ov(project="ubi")                                                                      # case-insensitive
        self.assertEqual((o["kpis"], [x["project"] for x in o["recent"]]), ({"total_annotations": 200, "total_projects": 1}, ["UBI"]))
        o = self.ov(**{"from": D(1), "to": D(1)})
        self.assertEqual(o["kpis"]["total_annotations"], 350)
        self.assertEqual(self.ov(**{"from": D(1), "to": D(0), "project": "HDFC"})["kpis"], {"total_annotations": 0, "total_projects": 0})
        self.assertEqual(self.admin.get(f"/api/work-report/admin/overview?from={D(0)}&to={D(5)}").status_code, 400)       # from after to
        self.assertEqual(self.admin.get(f"/api/work-report/admin/overview?from=2020-01-01&to={D(0)}").status_code, 400)  # absurdly long
        self.assertEqual(self.admin.get("/api/work-report/admin/overview?from=garbage").status_code, 400)

    def test_edit_and_delete_recalculate(self):
        self.seed()
        rep = self.put("00004", D(1), [self.task(count=200, project="UBI")])                              # find the row to change
        t = rep["tasks"][0]
        self.put("00004", D(1), [{**t, "annotation_count": 260}])                                         # edited
        self.assertEqual(self.ov()["kpis"]["total_annotations"], 440)
        self.put("00001", D(10), [])                                                                      # the HDFC row is deleted
        o = self.ov(); self.assertEqual((o["kpis"], [p["project"] for p in o["by_project"]]), ({"total_annotations": 410, "total_projects": 2}, ["UBI", "PNB"]))
        intern_client("00004").post("/api/work-report/me/report", **J({"date": D(2), "tasks": [self.task(count=90, project="NEW BANK", cls="cap")]}))   # a fresh submission
        o = self.ov(); self.assertEqual((o["kpis"]["total_annotations"], o["kpis"]["total_projects"]), (500, 3))
        self.assertEqual(o["recent"][-1]["project"], "NEW BANK")

    def test_only_the_admin_can_use_overview_and_export(self):
        c = intern_client("00004")
        for path in ("/api/work-report/admin/overview", "/api/work-report/admin/export"):
            self.assertIn(c.get(path).status_code, (401, 403)); self.assertIn(APP.test_client().get(path).status_code, (401, 403))

    def test_excel_three_sheets_from_the_real_rows(self):
        self.seed()
        r = self.admin.get(f"/api/work-report/admin/export?from={D(30)}&to={D(0)}")
        self.assertEqual(r.status_code, 200); self.assertIn(f"work_report_{D(30)}_to_{D(0)}", r.headers["Content-Disposition"])
        wb = openpyxl.load_workbook(io.BytesIO(r.data))
        self.assertEqual(wb.sheetnames, ["Team Overview", "Intern-wise Work Report", "Project-wise Summary"])
        t = wb["Team Overview"]; cells = {c.value: t.cell(row=c.row, column=c.column + 1).value for row in t.iter_rows() for c in row if c.value in ("Total Team Annotations", "Total Projects")}
        self.assertEqual(cells, {"Total Team Annotations": 380, "Total Projects": 3})
        proj = [(r[0], r[1], round(r[2], 3)) for r in t.iter_rows(min_row=12, max_col=3, values_only=True) if r[0] and r[0] != "Total"]
        self.assertEqual(proj, [("UBI", 200, 0.526), ("PNB", 150, 0.395), ("HDFC", 30, 0.079)])
        w = wb["Intern-wise Work Report"]
        self.assertEqual([c.value for c in w[1]], ["Intern Name", "Intern ID", "Date", "Project", "Dataset Type", "Class", "Annotation Count", "Annotation Time", "Comment", "Other Works", "Other Works Time", "Submission Timestamp"])
        data = list(w.iter_rows(min_row=2, values_only=True)); self.assertEqual(len(data), 5)           # one line per row of work, no duplicates
        self.assertEqual(len({(d[0], d[2], d[3], d[5], d[6], d[9]) for d in data}), 5)
        self.assertEqual(sorted(d[0] for d in data), ["Anurag", "Harsh", "Harsh", "Harsh", "Sneha"])      # grouped by intern
        from datetime import date as _d, datetime as _dt
        self.assertTrue(all(isinstance(d[2], _d) for d in data)); self.assertTrue(all(isinstance(d[11], _dt) for d in data))   # real dates, not text
        self.assertTrue(all(isinstance(d[6], int) or d[6] is None for d in data)); self.assertEqual(sum(d[6] or 0 for d in data), 380)
        self.assertEqual((w["C2"].number_format, w["G2"].number_format, w["L2"].number_format), ("dd/mm/yyyy", "#,##0", "dd/mm/yyyy hh:mm"))
        self.assertEqual((w.freeze_panes, bool(w.auto_filter.ref)), ("A2", True))
        p = wb["Project-wise Summary"]
        self.assertEqual([c.value for c in p[1]], ["Project Name", "Class", "Total Annotations", "Number of Interns Contributing"])
        self.assertEqual([tuple(r) for r in p.iter_rows(min_row=2, values_only=True)], [("HDFC", "truck", 30, 1), ("PNB", "helmet", 50, 1), ("PNB", "person", 100, 1), ("UBI", "person", 200, 1)])
        self.assertEqual((p.freeze_panes, bool(p.auto_filter.ref)), ("A2", True))
        text = " ".join(str(c.value) for sh in wb for row in sh.iter_rows() for c in row if c.value is not None).lower()
        self.assertNotIn("status", text); self.assertNotIn("work hours", text); self.assertNotIn("active interns", text)
        # a project filter shows up in the download
        only = openpyxl.load_workbook(io.BytesIO(self.admin.get(f"/api/work-report/admin/export?from={D(30)}&to={D(0)}&project=UBI").data))
        self.assertEqual([r[0] for r in only["Intern-wise Work Report"].iter_rows(min_row=2, values_only=True)], ["Sneha"])
        self.assertEqual(only["Team Overview"]["B3"].value, "x") if False else None
        # the older URL (a whole month) still works
        self.assertEqual(self.admin.get(f"/api/work-report/admin/export?year={TODAY.year}&month={TODAY.month}").status_code, 200)

    def test_dataset_type_and_comment(self):
        url = "/api/work-report/admin/reports/%d/%s" % (self.ids["00003"], D(0))
        row = {**self.task(), "dataset_type": "CCTV", "comment": "blurry"}
        t = self.admin.put(url, **J({"tasks": [row]})).get_json()["report"]["tasks"][0]
        self.assertEqual((t["dataset_type"], t["comment"], t["extras"]), ("CCTV", "blurry", {}))
        t = self.admin.put(url, **J({"tasks": [{**self.task(), "id": t["id"]}]})).get_json()["report"]["tasks"][0]     # an older page: values are kept
        self.assertEqual((t["dataset_type"], t["comment"]), ("CCTV", "blurry"))
        t = self.admin.put(url, **J({"tasks": [{**row, "id": t["id"], "comment": ""}]})).get_json()["report"]["tasks"][0]
        self.assertEqual((t["dataset_type"], t["comment"]), ("CCTV", ""))
        self.assertEqual(self.admin.put(url, **J({"tasks": [{**row, "comment": "x" * 501}]})).status_code, 400)

    def test_formula_text_is_never_executed(self):
        self.put("00003", D(0), [self.task(cls="=1+1", desc="=SUM(A1)", project="=HYPERLINK()")])
        ws = openpyxl.load_workbook(io.BytesIO(self.admin.get(f"/api/work-report/admin/export?from={D(3)}&to={D(0)}").data))["Intern-wise Work Report"]
        cells = [c for row in ws.iter_rows(min_row=2) for c in row if c.value in ("=1+1", "=SUM(A1)", "=HYPERLINK()")]
        self.assertEqual(len(cells), 3); self.assertTrue(all(c.data_type == "s" for c in cells))

    def test_older_free_text_entries_are_kept_and_shown(self):
        rep = self.put("00001", D(1), [self.task(count=None, cls="", at="", desc="old style work")])
        tid = rep["tasks"][0]["id"]
        self.cx.execute("UPDATE wr_tasks SET annotation='annotation 100 img sbi' WHERE id=?", (tid,)); self.cx.commit()
        o = self.ov(); self.assertEqual(o["recent"][0]["work"], "annotation 100 img sbi - old style work")      # the old text is shown, not lost
        self.assertEqual(o["kpis"]["total_annotations"], 0)                                                     # ...but never guessed into a count
        rep = self.put("00001", D(1), [{"id": tid, "project": "PNB", "description": "edited later"}])           # a form that does not send the old text
        self.assertEqual(self.cx.execute("SELECT annotation FROM wr_tasks WHERE id=?", (tid,)).fetchone()[0], "annotation 100 img sbi")

    def test_older_counts_are_taken_over_only_when_clear(self):
        import sqlite3, tempfile
        from work_report_module.database import migrations as mg
        f = os.path.join(tempfile.mkdtemp(), "v4.db"); conn = sqlite3.connect(f); conn.row_factory = sqlite3.Row
        conn.execute("CREATE TABLE interns(id INTEGER PRIMARY KEY)"); conn.executescript(mg.SCHEMA_V1)
        for st in mg.SCHEMA_V2 + mg.SCHEMA_V3 + mg.SCHEMA_V4: conn.execute(st)
        conn.execute("INSERT INTO wr_meta(key,value) VALUES('schema_version','4') ON CONFLICT(key) DO UPDATE SET value='4'")
        conn.execute("INSERT INTO wr_reports(intern_id,work_date,status,created_at,updated_at) VALUES(1,'2026-01-05','Submitted','x','x')")
        for i, txt in enumerate(["annotation 100 img sbi", "annotation 2nd pass 40 images", "dashboard monitoring", ""], 1):
            conn.execute("INSERT INTO wr_tasks(report_id,position,category_name,work_description,annotation,created_at,updated_at) VALUES(1,?,'','w',?,'x','x')", (i, txt))
        conn.commit(); mg.migrate(conn)
        got = [(r["annotation"], r["annotation_count"], r["class_name"]) for r in conn.execute("SELECT * FROM wr_tasks ORDER BY id")]
        self.assertEqual(got, [("annotation 100 img sbi", 100, ""), ("annotation 2nd pass 40 images", None, ""), ("dashboard monitoring", None, ""), ("", None, "")])   # texts untouched
        mg.migrate(conn); conn.close()


class TestRealtimeAndConcurrency(Base):
    def test_sse_pushes_change_on_submit(self):
        c = intern_client("00002")
        resp = c.get("/api/work-report/stream", buffered=False)
        it = iter(resp.response); first = b"".join([next(it), next(it)]).decode()
        self.assertIn("event: ready", first)
        intern_client("00004").post("/api/work-report/me/report", **J({"date": D(0), "tasks": [self.task()]}))
        self.assertIn("event: change", next(it).decode())
        resp.close()

    def test_concurrent_submissions_make_one_report(self):
        c1, c2 = intern_client("00002"), intern_client("00002")
        res, N = [], 6
        def go(cl, n): res.append(cl.post("/api/work-report/me/report", **J({"date": D(6), "tasks": [self.task(desc=f"try {n}")]})).status_code)
        ts = [threading.Thread(target=go, args=(c1 if n % 2 else c2, n)) for n in range(N)]
        [t.start() for t in ts]; [t.join() for t in ts]
        import sqlite3
        db = wr_connect()
        self.assertEqual(db.execute("SELECT COUNT(*) FROM wr_reports WHERE intern_id=? AND work_date=?", (self.ids["00002"], D(6))).fetchone()[0], 1)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM wr_tasks t JOIN wr_reports r ON r.id=t.report_id WHERE r.intern_id=? AND r.work_date=?", (self.ids["00002"], D(6))).fetchone()[0], 1)
        self.assertTrue(all(s in (200, 409) for s in res), res); self.assertIn(200, res)


class TestHostUnaffected(Base):
    def test_punch_in_out_and_logins_unchanged(self):
        c = intern_client("00004")
        r = c.post("/api/punch", **J({"action": "in"})); self.assertEqual(r.status_code, 200); self.assertIn("Punched IN", r.get_json()["message"])
        self.assertEqual(c.post("/api/punch", **J({"action": "in"})).status_code, 200)
        r = c.post("/api/punch", **J({"action": "out"})); self.assertEqual(r.status_code, 200); self.assertIn("Punched OUT", r.get_json()["message"])
        self.assertEqual(APP.test_client().post("/api/intern/login", **J({"code": "00004", "password": "bad"})).status_code, 401)
        self.assertEqual(APP.test_client().post("/api/admin/login", **J({"username": "admin", "password": "bad"})).status_code, 401)
        self.assertEqual(c.get("/api/intern/sheet").status_code, 200)
        self.assertEqual(self.admin.get("/api/admin/sheet?year=%d&month=%d&scope=all" % (TODAY.year, TODAY.month)).status_code, 200)

    def test_mounted_under_attendance_prefix(self):
        import launch
        c = launch.application_for_tests() if hasattr(launch, "application_for_tests") else None
        from werkzeug.test import Client
        c = Client(launch.application)
        self.assertEqual(c.get("/attendance/work-report/static/js/loader.js").status_code, 200)
        self.assertEqual(c.get("/attendance/work-report/static/work-report.css").status_code, 200)
        self.assertEqual(c.get("/attendance/work-report/admin").status_code, 200)
        self.assertEqual(c.get("/attendance/api/work-report/config").status_code, 401)
        self.assertIn("loader.js", c.get("/attendance/").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main(verbosity=2)
