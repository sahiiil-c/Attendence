"""
Annotation Guidelines Dashboard  (v3)
-------------------------------------
- Opens on the INTERN page (read only).  Editor page needs ID + password.
- Multiple sheets (UBI, SBI ...), each with classes picked from the master list.
- Per-image descriptions + overall description, class IDs, zoomable images.

Run:   python app.py
Open:  http://127.0.0.1:5000          -> intern page
       http://127.0.0.1:5000/editor   -> editor page (asks for login)
"""
import copy
import hmac
import io
import json
import os
import shutil
import re
import secrets
import threading
import time
import uuid
import zipfile

from flask import (Flask, abort, g, jsonify, redirect, render_template, request,
                   send_file, send_from_directory, session, url_for)
from openpyxl import Workbook
from openpyxl.drawing.image import Image as XLImage
from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, OneCellAnchor
from openpyxl.drawing.xdr import XDRPositiveSize2D
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils.units import pixels_to_EMU
from PIL import Image as PILImage
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
DATA_FILE = os.path.join(BASE_DIR, "data.json")
AUTH_FILE = os.path.join(BASE_DIR, "auth.json")      # editor ID + hashed password
SECRET_FILE = os.path.join(BASE_DIR, "secret.key")   # keeps login sessions valid across restarts
ALLOWED_EXT = {"png", "jpg", "jpeg", "gif", "webp", "bmp"}
FIELDS = ("sample", "do", "dont")             # legacy keys (kept for old data files)
TONES = ("ok", "no", "info", "neutral", "purple", "orange", "teal", "amber", "pink", "indigo", "brown", "lime", "cyan", "slate")
HEX_TONE = re.compile(r"^#[0-9a-fA-F]{6}$")    # ...or any custom colour picked in the colour box


def valid_tone(t):
    return t in TONES or bool(HEX_TONE.match(str(t)))
COL_KINDS = ("full", "images", "text")        # images + descriptions + overall | images only | description only
DEFAULT_COLUMNS = [{"key": "do", "name": "How to annotate", "tone": "ok", "kind": "full"},
                   {"key": "dont", "name": "How NOT to annotate", "tone": "no", "kind": "full"}]
COL_KEY = re.compile(r"^(do|dont|c[0-9a-f]{6})$")
MAX_UPLOAD_MB = 60

# ---- MASTER CLASS LIST (the predefined 19 classes with their class IDs) ----
MASTER_NAMES = [
    "person", "helmet", "face_uncover", "pagdi", "fire", "weapon", "knife",
    "UPS", "Cylinder", "bags", "Handbags", "Suitcase", "cartons", "Batteries",
    "mask", "burka", "cap", "scarf", "others",
]
MASTER_CLASSES = [{"id": str(i), "name": n} for i, n in enumerate(MASTER_NAMES)]  # IDs 0..18

DEFAULT_INSTRUCTIONS = """# Before you start
1. Pick your sheet (UBI, SBI ...) from the tabs at the bottom of the screen.
2. Find the class in the table. The green column shows the correct way to draw the box. The red column shows common mistakes.
3. Click any image to zoom in. Use the mouse wheel or the + / - buttons to zoom.

# General rules
- Draw the box tightly around the visible part of the object.
- Annotate every object of the listed classes, even if it is small or partly hidden.
- Never merge two objects into one box.
- Use "others" only when no listed class fits.

# Before you submit
- Re-check every frame for missed objects.
- Ask your lead if you are unsure. Do not guess."""

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

app = Flask(
    __name__,
    root_path=BASE_DIR,
    template_folder=os.path.join(BASE_DIR, "templates"),
    static_folder=os.path.join(BASE_DIR, "static")
)
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_MB * 1024 * 1024
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_NAME"] = "annotation_session"   # own cookie: must not replace the attendance login
_lock = threading.Lock()
os.makedirs(UPLOAD_DIR, exist_ok=True)


def _secret():
    if not os.path.exists(SECRET_FILE):
        with open(SECRET_FILE, "w") as f:
            f.write(secrets.token_hex(32))
    with open(SECRET_FILE) as f:
        return f.read().strip()


app.secret_key = _secret()


# ------------------------------------------------------------------- auth
def load_auth():
    if not os.path.exists(AUTH_FILE):
        return None
    with open(AUTH_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def save_auth(user, password):
    with open(AUTH_FILE, "w", encoding="utf-8") as f:
        json.dump({"user": user, "hash": generate_password_hash(password)}, f)


_fails = {}


def _locked(ip):
    now = time.time()
    _fails[ip] = [t for t in _fails.get(ip, []) if now - t < 300]
    return len(_fails[ip]) >= 5


def is_editor():
    return bool(session.get("editor")) and load_auth() is not None


LABELS = {"api_add_sheet": "Add sheet", "api_delete_sheet": "Delete sheet", "api_update_sheet": "Rename sheet",
          "api_reorder_sheets": "Reorder sheets", "api_add_class": "Add row", "api_update_class": "Edit row",
          "api_delete_class": "Delete row", "api_move_class": "Move row", "api_import_class": "Add class from another sheet",
          "api_copy_into_class": "Copy data into row", "api_add_image": "Add images", "api_delete_image": "Delete image",
          "api_describe_image": "Edit image description", "api_add_column": "Add column", "api_update_column": "Edit column",
          "api_delete_column": "Delete column", "api_move_column": "Move column", "api_save_classes_txt": "Save class list",
          "api_import_classes_txt": "Create rows from class list", "api_upload_script": "Upload script",
          "api_reset_script": "Reset script", "api_add_folder": "Add folder", "api_update_folder": "Edit folder",
          "api_delete_folder": "Delete folder"}
_NO_HISTORY = ("/api/auth/", "/api/ui", "/api/undo", "/api/redo")


def _read_data_bytes():
    try:
        with open(DATA_FILE, "rb") as f:
            return f.read()
    except OSError:
        return b""


@app.before_request
def guard():
    p = request.path
    if p.startswith("/api/") and not p.startswith("/api/auth/") and request.method != "GET":
        if not is_editor():
            return jsonify(error="Editor login required"), 401
        if not p.startswith(_NO_HISTORY):
            g.hist_before = _read_data_bytes()


@app.after_request
def record_history(resp):
    """Keep the state from BEFORE every successful change, so the editor can press Undo."""
    before = g.pop("hist_before", None)
    if before is not None and resp.status_code < 400 and _read_data_bytes() != before:
        _hist_push("undo", before, LABELS.get(request.endpoint, "last change"))
        _hist_clear("redo")
    return resp


def _hist_dir(kind):
    d = os.path.join(HIST_DIR, kind)
    os.makedirs(d, exist_ok=True)
    return d


def _hist_files(kind):
    d = _hist_dir(kind)
    return sorted(os.path.join(d, f) for f in os.listdir(d) if f.endswith(".json"))


def _hist_push(kind, raw_bytes, label):
    path = os.path.join(_hist_dir(kind), f"{int(time.time() * 1000):016d}.json")
    n = 0
    while os.path.exists(path):                      # two changes in the same millisecond
        n += 1
        path = path[:-5] + f"_{n}.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"label": label, "data": raw_bytes.decode("utf-8")}, f)
    files = _hist_files(kind)
    for old in files[:-MAX_UNDO]:
        os.remove(old)
    if kind == "undo":
        purge_trash()


def _hist_clear(kind):
    for f in _hist_files(kind):
        os.remove(f)


def _restore_files(data):
    """After Undo / Redo: bring back any image (or custom script) that was moved to the trash."""
    for sh in data.get("sheets", []):
        for c in sh.get("classes", []):
            for val in c.values():
                if isinstance(val, list):
                    for it in val:
                        if isinstance(it, dict) and it.get("file"):
                            dst = os.path.join(UPLOAD_DIR, it["file"])
                            src = os.path.join(TRASH_DIR, "uploads", it["file"])
                            if not os.path.exists(dst) and os.path.exists(src):
                                shutil.move(src, dst)
        for f in sh.get("folders", []):
            dst = os.path.join(FOLDERS_DIR, sh["id"], f["id"] + ".zip")
            src = os.path.join(TRASH_DIR, "folders", f["id"] + ".zip")
            if not os.path.exists(dst) and os.path.exists(src):
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.move(src, dst)
        if sh.get("script_name"):
            dst = os.path.join(SCRIPTS_DIR, sh["id"] + ".zip")
            src = os.path.join(TRASH_DIR, "scripts", sh["id"] + ".zip")
            if not os.path.exists(dst) and os.path.exists(src):
                os.makedirs(SCRIPTS_DIR, exist_ok=True)
                shutil.move(src, dst)


def _step(from_kind, to_kind):
    with _lock:
        files = _hist_files(from_kind)
        if not files:
            return None
        with open(files[-1], "r", encoding="utf-8") as f:
            entry = json.load(f)
        _hist_push(to_kind, _read_data_bytes(), entry["label"])      # so the opposite button can undo this step
        os.remove(files[-1])
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            f.write(entry["data"])
        _restore_files(json.loads(entry["data"]))
    return entry["label"]


def _top_label(kind):
    files = _hist_files(kind)
    if not files:
        return ""
    with open(files[-1], "r", encoding="utf-8") as f:
        return json.load(f).get("label", "")


@app.get("/api/history")
def api_history():
    if not is_editor():
        return jsonify(undo=0, redo=0, undo_label="", redo_label="")
    return jsonify(undo=len(_hist_files("undo")), redo=len(_hist_files("redo")),
                   undo_label=_top_label("undo"), redo_label=_top_label("redo"))


@app.post("/api/undo")
def api_undo():
    label = _step("undo", "redo")
    if label is None:
        return jsonify(error="Nothing to undo"), 400
    return jsonify(ok=True, label=label)


@app.post("/api/redo")
def api_redo():
    label = _step("redo", "undo")
    if label is None:
        return jsonify(error="Nothing to redo"), 400
    return jsonify(ok=True, label=label)


@app.route("/login", methods=["GET", "POST"])
def login():
    auth = load_auth()
    setup = auth is None
    error = ""
    if request.method == "POST":
        uid = request.form.get("user", "").strip()
        pw = request.form.get("password", "")
        if setup:
            if len(uid) < 3:
                error = "Editor ID must be at least 3 characters."
            elif len(pw) < 6:
                error = "Password must be at least 6 characters."
            elif pw != request.form.get("confirm", ""):
                error = "Passwords do not match."
            else:
                save_auth(uid, pw)
                session["editor"] = True
                return redirect(url_for("editor"))
        else:
            ip = request.remote_addr
            if _locked(ip):
                error = "Too many wrong attempts. Please wait 5 minutes."
            elif hmac.compare_digest(uid, auth["user"]) and check_password_hash(auth["hash"], pw):
                _fails.pop(ip, None)
                session["editor"] = True
                return redirect(url_for("editor"))
            else:
                _fails.setdefault(ip, []).append(time.time())
                time.sleep(1)
                error = "Wrong editor ID or password."
    return render_template("login.html", setup=setup, error=error)


@app.get("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))


@app.post("/api/auth/change")
def api_auth_change():
    if not is_editor():
        return jsonify(error="Editor login required"), 401
    body = request.json or {}
    auth = load_auth()
    if not check_password_hash(auth["hash"], body.get("current_password", "")):
        return jsonify(error="Current password is wrong"), 400
    new_id = (body.get("new_id") or "").strip() or auth["user"]
    new_pw = body.get("new_password") or ""
    if len(new_id) < 3:
        return jsonify(error="Editor ID must be at least 3 characters"), 400
    if new_pw and len(new_pw) < 6:
        return jsonify(error="New password must be at least 6 characters"), 400
    save_auth(new_id, new_pw or body["current_password"])
    return jsonify(user=new_id)


# ----------------------------------------------------------------- storage
def new_class(name, class_id):
    return {"id": uuid.uuid4().hex[:10], "class_id": str(class_id), "name": name,
            "sample": [], "do": [], "dont": [], "do_note": "", "dont_note": ""}


def new_sheet(name, master_ids=None):
    ids = set(master_ids or [])
    classes = [new_class(m["name"], m["id"]) for m in MASTER_CLASSES if m["id"] in ids]
    return {"id": uuid.uuid4().hex[:8], "name": name,
            "instructions": DEFAULT_INSTRUCTIONS, "classes": classes,
            "columns": copy.deepcopy(DEFAULT_COLUMNS), "classes_txt": "", "folders": []}


def columns_of(sheet):
    if not sheet.get("columns"):
        sheet["columns"] = copy.deepcopy(DEFAULT_COLUMNS)
    for col in sheet["columns"]:
        col.setdefault("kind", "full")
    return sheet["columns"]


def col_keys(sheet):
    return [c["key"] for c in columns_of(sheet)]


def fit_class(sheet, c):
    """Make sure a class has an image list and a note for every column of its sheet."""
    changed = False
    for k in col_keys(sheet):
        if not isinstance(c.get(k), list):
            c[k] = []
            changed = True
        if not isinstance(c.get(k + "_note"), str):
            c[k + "_note"] = ""
            changed = True
    return changed


def class_has_data(c, key):
    return bool(c.get(key)) or bool((c.get(key + "_note") or "").strip())


def next_class_id(sheet):
    nums = [int(c["class_id"]) for c in sheet["classes"] if str(c.get("class_id", "")).isdigit()]
    return str(max(nums + [len(MASTER_CLASSES) - 1]) + 1)


def migrate(data):
    """Bring older data.json files up to the current format. Returns True if changed."""
    changed = False
    if "sheets" not in data:                               # v1: single table
        ubi = new_sheet("UBI")
        ubi["classes"] = data.get("classes", [])
        data.clear()
        data["sheets"] = [ubi, new_sheet("SBI", [m["id"] for m in MASTER_CLASSES])]
        changed = True
    by_name = {m["name"].lower(): m["id"] for m in MASTER_CLASSES}
    for s in data["sheets"]:
        if not s.get("columns") or "classes_txt" not in s or "folders" not in s or any("kind" not in c for c in s["columns"]):
            columns_of(s); s.setdefault("classes_txt", ""); s.setdefault("folders", []); changed = True     # v4: column kinds + folders
        for c in s["classes"]:
            if fit_class(s, c):
                changed = True
            for f in FIELDS:                               # v2: file names -> {file, desc}
                fixed = [x if isinstance(x, dict) else {"file": x, "desc": ""} for x in c.get(f, [])]
                if fixed != c.get(f):
                    c[f] = fixed
                    changed = True
            if "class_id" not in c:                        # v2: no class id
                c["class_id"] = by_name.get(c["name"].lower()) or next_class_id(s)
                changed = True
    return changed


def load():
    if not os.path.exists(DATA_FILE):
        data = {"sheets": [new_sheet(n, [m["id"] for m in MASTER_CLASSES]) for n in ("UBI", "SBI")]}
        save(data)
        return data
    with open(DATA_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    if migrate(data):
        save(data)
    return data


def save(data):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def find_sheet(data, sid):
    for s in data["sheets"]:
        if s["id"] == sid:
            return s
    abort(404, "sheet not found")


def find_class(sheet, cid):
    for c in sheet["classes"]:
        if c["id"] == cid:
            return c
    abort(404, "class not found")


def allowed(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXT


TRASH_DIR = os.path.join(BASE_DIR, "trash")          # deleted images wait here (30 days) so Undo can restore them
HIST_DIR = os.path.join(BASE_DIR, "history")        # Undo / Redo snapshots of data.json
MAX_UNDO = 50


def trash_file(path, kind="uploads"):
    """'Delete' a file the undoable way: move it to trash/<kind>/ instead of erasing it."""
    if not os.path.exists(path):
        return
    dst = os.path.join(TRASH_DIR, kind)
    os.makedirs(dst, exist_ok=True)
    shutil.move(path, os.path.join(dst, os.path.basename(path)))


def purge_trash(days=30):
    cutoff = time.time() - days * 86400
    for root, _d, files in os.walk(TRASH_DIR):
        for fn in files:
            f = os.path.join(root, fn)
            try:
                if os.path.getmtime(f) < cutoff:
                    os.remove(f)
            except OSError:
                pass


def remove_files(cls):
    """Delete (to the trash) every image file the class owns, whatever column it is in."""
    for key, val in list(cls.items()):
        if isinstance(val, list):
            for it in val:
                if isinstance(it, dict) and it.get("file"):
                    trash_file(os.path.join(UPLOAD_DIR, it["file"]))


def clone_images(items, new_cid, field):
    """Duplicate image files so the copy is independent of the original."""
    out = []
    for it in items:
        src = os.path.join(UPLOAD_DIR, it["file"])
        if not os.path.exists(src):
            continue
        ext = it["file"].rsplit(".", 1)[-1]
        name = f"{new_cid}_{field}_{uuid.uuid4().hex[:8]}.{ext}"
        shutil.copy2(src, os.path.join(UPLOAD_DIR, name))
        out.append({"file": name, "desc": it.get("desc", "")})
    return out


def copy_class(src, class_id=None, name=None, keys=None):
    """Full copy of a class: id/name, all images (new files) and every description, in every column
    (or only in the columns listed in ``keys``)."""
    c = new_class(name or src["name"], class_id if class_id is not None else src["class_id"])
    for key, val in src.items():
        base = key[:-5] if key.endswith("_note") else key
        if keys is not None and base not in keys:
            continue
        if isinstance(val, list):
            c[key] = clone_images([x for x in val if isinstance(x, dict) and x.get("file")], c["id"], key)
        elif key.endswith("_note"):
            c[key] = val
    return c


def adopt_columns(dst, src_sheet, cls):
    """A class copied from another sheet keeps its data: add the source columns it uses to the destination sheet."""
    have = set(col_keys(dst))
    for col in columns_of(src_sheet):
        if col["key"] not in have and class_has_data(cls, col["key"]):
            columns_of(dst).append(copy.deepcopy(col))
            have.add(col["key"])
            for other in dst["classes"]:
                fit_class(dst, other)


def place_class(dst, cls, src_sheet=None):
    """Prepare a (copied) class for sheet ``dst``: adopt the columns it needs and fill in the missing keys."""
    if src_sheet is not None:
        adopt_columns(dst, src_sheet, cls)
    fit_class(dst, cls)
    return cls


def find_class_by_cid(sheet, class_id):
    for c in sheet["classes"]:
        if str(c.get("class_id")) == str(class_id):
            return c
    return None


# ------------------------------------------------------------------ pages
@app.route("/")
def index():
    return render_template("index.html", editor=False, editor_id="")


@app.route("/editor")
def editor():
    auth = load_auth()
    if not auth or not session.get("editor"):
        return redirect(url_for("login"))
    return render_template("index.html", editor=True, editor_id=auth["user"])


@app.route("/uploads/<path:filename>")
def uploads(filename):
    return send_from_directory(UPLOAD_DIR, filename)


# -------------------------------------------------------------- sheets API
# ------------------------------------------------------------- screen customisation (labels / order / hidden)
UI_FILE = os.path.join(BASE_DIR, "ui.json")
_KEY = re.compile(r"^[A-Za-z0-9_.\-]{1,60}$")


def load_ui():
    try:
        with open(UI_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    return {"labels": d.get("labels") or {}, "order": d.get("order") or {}, "hidden": d.get("hidden") or []}


@app.get("/api/ui")
def api_ui_get():
    return jsonify(load_ui())


@app.put("/api/ui")
def api_ui_put():
    """Editor only (see guard): rename / reorder / hide buttons and headings for everyone."""
    j = request.json or {}
    labels, order, hidden = j.get("labels") or {}, j.get("order") or {}, j.get("hidden") or []
    if not (isinstance(labels, dict) and isinstance(order, dict) and isinstance(hidden, list)):
        return jsonify(error="Invalid customisation data"), 400
    clean = {"labels": {}, "order": {}, "hidden": []}
    for k, v in labels.items():
        if _KEY.match(str(k)) and isinstance(v, str) and v.strip():
            clean["labels"][str(k)] = v.strip()[:120]
    for g, keys in order.items():
        if _KEY.match(str(g)) and isinstance(keys, list):
            clean["order"][str(g)] = [str(x) for x in keys if _KEY.match(str(x))][:80]
    clean["hidden"] = [str(x) for x in hidden if _KEY.match(str(x))][:200]
    with _lock:
        with open(UI_FILE, "w", encoding="utf-8") as f:
            json.dump(clean, f, ensure_ascii=False)
    return jsonify(clean)


@app.get("/api/data")
def api_data():
    with _lock:
        d = load()
    return jsonify(sheets=d["sheets"], master=MASTER_CLASSES)


def free_class_id(used):
    nums = [int(x) for x in used if str(x).isdigit()]
    return str(max(nums + [len(MASTER_CLASSES) - 1]) + 1)


def _id_sort(c):
    cid = str(c["class_id"])
    return (0, int(cid), "") if cid.isdigit() else (1, 0, cid.lower())


def _clean_columns(raw):
    """Columns picked in the new-sheet dialog: [{key, name, tone, kind}] -> a clean list (or [] when nothing valid)."""
    out, seen = [], set()
    for c in raw if isinstance(raw, list) else []:
        if not isinstance(c, dict):
            continue
        key, name, tone, kind = str(c.get("key", "")), str(c.get("name", "")).strip(), c.get("tone", "neutral"), c.get("kind", "full")
        if not COL_KEY.match(key) or key in seen or not name or len(name) > 60 or not valid_tone(tone) or kind not in COL_KINDS:
            continue
        seen.add(key)
        out.append({"key": key, "name": name, "tone": tone, "kind": kind})
    return out[:12]


def find_sheet_opt(data, sid):
    return next((x for x in data["sheets"] if x["id"] == sid), None)


@app.post("/api/sheet")
def api_add_sheet():
    """Create a sheet.  Classes are optional.  ``classes`` = [{class_id, name, from_sheet?}] - any class that exists in
    ANY earlier sheet (or the master list) may be picked; with ``from_sheet`` its images and descriptions come along."""
    body = request.json or {}
    name = str(body.get("name", "")).strip()
    if not name:
        return jsonify(error="Sheet name is required"), 400
    master = {m["id"]: m["name"] for m in MASTER_CLASSES}
    with _lock:
        data = load()
        default_src = find_sheet_opt(data, body.get("copy_from") or "")
        wanted = body.get("classes")
        if wanted is None:                                           # older clients: plain ids
            wanted = [{"class_id": str(i)} for i in body.get("class_ids", [])]
        s = new_sheet(name)                           # its own instructions and class list: nothing is shared with other sheets
        chosen = _clean_columns(body.get("columns"))
        if chosen:
            s["columns"] = chosen
        elif default_src:                              # older clients: take the columns of the sheet they copy from
            s["columns"] = copy.deepcopy(columns_of(default_src))
        explicit = bool(chosen)
        used, seen = set(), []
        for w in wanted if isinstance(wanted, list) else []:
            if not isinstance(w, dict):
                continue
            cid, nm = str(w.get("class_id", "")).strip(), str(w.get("name", "")).strip()
            src_sheet = find_sheet_opt(data, w.get("from_sheet") or (default_src["id"] if default_src else ""))
            src_cls = None
            if src_sheet:
                src_cls = next((c for c in src_sheet["classes"] if str(c["class_id"]) == cid and (not nm or c["name"].lower() == nm.lower())), None)
            nm = nm or (src_cls["name"] if src_cls else master.get(cid, ""))
            if not cid or not nm or len(cid) > 12:
                continue
            if any(u[0] == cid and u[1] == nm.lower() for u in seen):
                continue                                              # same class picked from two sheets: create it once
            seen.append((cid, nm.lower()))
            new_id = cid if cid not in used else free_class_id(used)
            if src_cls:
                c = place_class(s, copy_class(src_cls, class_id=new_id, name=nm, keys=set(col_keys(s)) if explicit else None),
                                None if explicit else src_sheet)
            else:
                c = new_class(nm, new_id); fit_class(s, c)
            s["classes"].append(c); used.add(new_id)
        s["classes"].sort(key=_id_sort)
        data["sheets"].append(s)
        save(data)
    return jsonify(s)


@app.post("/api/sheet/reorder")
def api_reorder_sheets():
    """Set the order of the sheet tabs: body {"ids": [sheet ids in the new order]}."""
    ids = (request.json or {}).get("ids")
    with _lock:
        data = load()
        by = {x["id"]: x for x in data["sheets"]}
        if not isinstance(ids, list) or set(ids) != set(by) or len(ids) != len(by):
            return jsonify(error="Send every sheet id exactly once"), 400
        data["sheets"] = [by[i] for i in ids]
        save(data)
    return jsonify(ok=True)


@app.put("/api/sheet/<sid>")
def api_update_sheet(sid):
    body = request.json or {}
    with _lock:
        data = load()
        s = find_sheet(data, sid)
        if "name" in body:
            if not str(body["name"]).strip():
                return jsonify(error="Sheet name is required"), 400
            s["name"] = str(body["name"]).strip()
        if "instructions" in body:
            s["instructions"] = str(body["instructions"])
        save(data)
    return jsonify(s)


@app.delete("/api/sheet/<sid>")
def api_delete_sheet(sid):
    with _lock:
        data = load()
        s = find_sheet(data, sid)
        if len(data["sheets"]) <= 1:
            return jsonify(error="At least one sheet is required"), 400
        for c in s["classes"]:
            remove_files(c)
        for f in s.get("folders", []):
            trash_file(_folder_path(s, f["id"]), "folders")
        data["sheets"] = [x for x in data["sheets"] if x["id"] != sid]
        save(data)
    return jsonify(ok=True)


# ------------------------------------------------------------- classes API
@app.post("/api/sheet/<sid>/class")
def api_add_class(sid):
    body = request.json or {}
    name = body.get("name", "").strip()
    if not name:
        return jsonify(error="Class name is required"), 400
    with _lock:
        data = load()
        s = find_sheet(data, sid)
        cid_new = str(body.get("class_id") or "").strip() or next_class_id(s)
        if len(cid_new) > 12:
            return jsonify(error="Class ID is too long (max 12 characters)"), 400
        used = find_class_by_cid(s, cid_new)
        if used:
            return jsonify(error=f"Class ID {cid_new} is already used by \"{used['name']}\". Choose another ID."), 409
        c = new_class(name, cid_new)
        fit_class(s, c)
        idx = body.get("index")
        if isinstance(idx, int):
            s["classes"].insert(max(0, min(idx, len(s["classes"]))), c)
        else:
            s["classes"].append(c)
        save(data)
    return jsonify(c)


@app.put("/api/sheet/<sid>/class/<cid>")
def api_update_class(sid, cid):
    body = request.json or {}
    with _lock:
        data = load()
        c = find_class(find_sheet(data, sid), cid)
        sheet = find_sheet(data, sid)
        for key in ("name", "class_id"):
            if key in body:
                v = str(body[key]).strip()
                if not v:
                    return jsonify(error=("Class ID" if key == "class_id" else "Class name") + " cannot be empty"), 400
                if key == "class_id":
                    if len(v) > 12:
                        return jsonify(error="Class ID is too long (max 12 characters)"), 400
                    used = find_class_by_cid(sheet, v)
                    if used and used is not c:
                        return jsonify(error=f"Class ID {v} is already used by \"{used['name']}\". Choose another ID."), 409
                c[key] = v
        for k in col_keys(sheet):
            if k + "_note" in body:
                c[k + "_note"] = str(body[k + "_note"])
        save(data)
    return jsonify(c)


@app.delete("/api/sheet/<sid>/class/<cid>")
def api_delete_class(sid, cid):
    with _lock:
        data = load()
        s = find_sheet(data, sid)
        remove_files(find_class(s, cid))
        s["classes"] = [x for x in s["classes"] if x["id"] != cid]
        save(data)
    return jsonify(ok=True)


# ------------------------------------------------------------- columns (How to annotate, How NOT to annotate, anything else)
def _col_args(body, need_name=True):
    name = str(body.get("name", "")).strip()
    tone = body.get("tone", "neutral")
    if need_name and not name:
        return None, None, ("Column name is required", 400)
    if len(name) > 60:
        return None, None, ("Column name is too long (max 60 characters)", 400)
    if not valid_tone(tone):
        return None, None, ("Choose a colour from the palette or pick your own", 400)
    return name, tone, None


def _col_kind(body):
    kind = body.get("kind", "full")
    return kind if kind in COL_KINDS else None


@app.post("/api/sheet/<sid>/column")
def api_add_column(sid):
    body = request.json or {}
    name, tone, err = _col_args(body)
    if err:
        return jsonify(error=err[0]), err[1]
    with _lock:
        data = load()
        sheet = find_sheet(data, sid)
        cols = columns_of(sheet)
        if len(cols) >= 12:
            return jsonify(error="A sheet can have at most 12 columns"), 400
        kind = _col_kind(body)
        if kind is None:
            return jsonify(error="Choose what the column holds: images + descriptions, only images, or only a description"), 400
        col = {"key": "c" + uuid.uuid4().hex[:6], "name": name, "tone": tone, "kind": kind}
        idx = body.get("index")
        cols.insert(max(0, min(idx, len(cols))) if isinstance(idx, int) else len(cols), col)
        for c in sheet["classes"]:
            fit_class(sheet, c)
        save(data)
    return jsonify(col)


@app.put("/api/sheet/<sid>/column/<key>")
def api_update_column(sid, key):
    body = request.json or {}
    with _lock:
        data = load()
        col = next((c for c in columns_of(find_sheet(data, sid)) if c["key"] == key), None)
        if not col:
            abort(404, "column not found")
        name, tone, err = _col_args({"name": body.get("name", col["name"]), "tone": body.get("tone", col["tone"])})
        if err:
            return jsonify(error=err[0]), err[1]
        col["name"], col["tone"] = name, tone
        save(data)
    return jsonify(col)


@app.delete("/api/sheet/<sid>/column/<key>")
def api_delete_column(sid, key):
    with _lock:
        data = load()
        sheet = find_sheet(data, sid)
        cols = columns_of(sheet)
        if key not in [c["key"] for c in cols]:
            abort(404, "column not found")
        if len(cols) <= 1:
            return jsonify(error="A sheet needs at least one column"), 400
        for c in sheet["classes"]:                       # its images go too
            for it in c.get(key, []):
                if it.get("file"):
                    trash_file(os.path.join(UPLOAD_DIR, it["file"]))
            c.pop(key, None); c.pop(key + "_note", None)
        sheet["columns"] = [c for c in cols if c["key"] != key]
        save(data)
    return jsonify(ok=True)


@app.post("/api/sheet/<sid>/column/<key>/move")
def api_move_column(sid, key):
    d = (request.json or {}).get("dir")
    with _lock:
        data = load()
        cols = columns_of(find_sheet(data, sid))
        keys = [c["key"] for c in cols]
        if key not in keys or d not in ("left", "right"):
            return jsonify(error="Nothing to move"), 400
        i = keys.index(key)
        j = max(0, min(len(cols) - 1, i - 1 if d == "left" else i + 1))
        cols.insert(j, cols.pop(i))
        save(data)
    return jsonify(ok=True)


# ------------------------------------------------------------- folders (a short description + a download for the viewers)
FOLDERS_DIR = os.path.join(BASE_DIR, "folders")
MAX_FOLDER_BYTES = 50 * 1024 * 1024
MAX_FOLDER_FILES = 2000
_JUNK = ("__MACOSX", ".DS_Store", "Thumbs.db", ".git")


def _clean_rel(path):
    parts = [x for x in str(path).replace("\\", "/").lstrip("/").split("/") if x not in ("", ".")]
    if not parts or ".." in parts or any(x in _JUNK for x in parts):
        return None
    return "/".join(parts)


def _folder_path(sheet, fid):
    return os.path.join(FOLDERS_DIR, sheet["id"], fid + ".zip")


def _find_folder(sheet, fid):
    f = next((x for x in sheet.get("folders", []) if x["id"] == fid), None)
    if not f:
        abort(404, "folder not found")
    return f


@app.post("/api/sheet/<sid>/folders")
def api_add_folder(sid):
    """Add a folder for the viewers: pick a whole folder (many files) or a .zip, give it a name and a short description."""
    name, desc = request.form.get("name", "").strip(), request.form.get("description", "").strip()
    if not name:
        return jsonify(error="Give the folder a name"), 400
    if len(name) > 60 or len(desc) > 300:
        return jsonify(error="The name (60) or the description (300 characters) is too long"), 400
    files = request.files.getlist("file")
    if not files:
        return jsonify(error="Choose a folder or a .zip file"), 400
    if len(files) == 1 and (files[0].filename or "").lower().endswith(".zip"):
        raw = files[0].read(MAX_FOLDER_BYTES + 1)
        if len(raw) > MAX_FOLDER_BYTES:
            return jsonify(error="The folder is larger than 50 MB"), 400
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                if z.testzip() is not None or not z.namelist():
                    raise zipfile.BadZipFile()
                count = len([n for n in z.namelist() if not n.endswith("/")])
        except zipfile.BadZipFile:
            return jsonify(error="That is not a valid zip file"), 400
    else:
        buf, count, total = io.BytesIO(), 0, 0
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for f in files:
                rel = _clean_rel(f.filename or "")
                if not rel:
                    continue
                data = f.read()
                total += len(data)
                count += 1
                if total > MAX_FOLDER_BYTES:
                    return jsonify(error="The folder is larger than 50 MB"), 400
                if count > MAX_FOLDER_FILES:
                    return jsonify(error="The folder has too many files (max 2000)"), 400
                z.writestr(rel, data)
        if count == 0:
            return jsonify(error="There was nothing to add in that folder"), 400
        raw = buf.getvalue()
    with _lock:
        data = load()
        sheet = find_sheet(data, sid)
        entry = {"id": uuid.uuid4().hex[:8], "name": name, "description": desc, "files": count, "size": len(raw),
                 "added": time.strftime("%Y-%m-%d")}
        os.makedirs(os.path.join(FOLDERS_DIR, sheet["id"]), exist_ok=True)
        with open(_folder_path(sheet, entry["id"]), "wb") as out:
            out.write(raw)
        sheet.setdefault("folders", []).append(entry)
        save(data)
    return jsonify(entry)


@app.put("/api/sheet/<sid>/folders/<fid>")
def api_update_folder(sid, fid):
    body = request.json or {}
    with _lock:
        data = load()
        f = _find_folder(find_sheet(data, sid), fid)
        name, desc = str(body.get("name", f["name"])).strip(), str(body.get("description", f["description"])).strip()
        if not name or len(name) > 60 or len(desc) > 300:
            return jsonify(error="Give the folder a name (max 60) and a short description (max 300 characters)"), 400
        f["name"], f["description"] = name, desc
        save(data)
    return jsonify(f)


@app.delete("/api/sheet/<sid>/folders/<fid>")
def api_delete_folder(sid, fid):
    with _lock:
        data = load()
        sheet = find_sheet(data, sid)
        _find_folder(sheet, fid)
        trash_file(_folder_path(sheet, fid), "folders")
        sheet["folders"] = [x for x in sheet["folders"] if x["id"] != fid]
        save(data)
    return jsonify(ok=True)


@app.get("/api/sheet/<sid>/folders/<fid>/download")
def api_download_folder(sid, fid):
    with _lock:
        sheet = find_sheet(load(), sid)
        f = _find_folder(sheet, fid)
    path = _folder_path(sheet, fid)
    if not os.path.exists(path):
        abort(404, "the folder file is missing")
    return send_file(path, as_attachment=True, download_name=_safe_name(f["name"], "folder") + ".zip", mimetype="application/zip")


# ------------------------------------------------------------- class list (classes.txt) + auto-annotation script
TEMPLATE_DIR = os.path.join(BASE_DIR, "auto_annotation_template")
SCRIPTS_DIR = os.path.join(BASE_DIR, "scripts")
_LINE = re.compile(r"^\s*(\d+)\s*(?:[:,;\t\-=]|\s)\s*(\S.*?)\s*$")


def parse_classes_txt(text):
    """One class per line.  Accepts ``0 person``, ``0: person``, ``0,person`` or just ``person`` (id = its line number)."""
    out, nxt = [], 0
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = _LINE.match(line)
        if m:
            cid, name = m.group(1), m.group(2)
            nxt = int(cid) + 1
        else:
            cid, name = str(nxt), line
            nxt += 1
        out.append((str(int(cid)), name[:80]))
    return out


def sheet_classes_text(sheet):
    """The saved list; if nobody pasted one, build it from the class rows of the sheet."""
    t = (sheet.get("classes_txt") or "").strip()
    if t:
        return t + "\n"
    return "".join(f"{c['class_id']} {c['name']}\n" for c in sorted(sheet["classes"], key=_id_sort))


def _safe_name(text, fallback="sheet"):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(text)).strip("._") or fallback


@app.put("/api/sheet/<sid>/classes-txt")
def api_save_classes_txt(sid):
    text = str((request.json or {}).get("text", ""))
    if len(text) > 200000:
        return jsonify(error="The class list is too long"), 400
    with _lock:
        data = load()
        find_sheet(data, sid)["classes_txt"] = text
        save(data)
    return jsonify(ok=True, count=len(parse_classes_txt(text)))


@app.post("/api/sheet/<sid>/classes-txt/import")
def api_import_classes_txt(sid):
    """Create class rows from the list (rows that already exist are left alone)."""
    body = request.json or {}
    with _lock:
        data = load()
        sheet = find_sheet(data, sid)
        text = body.get("text")
        if text is None:
            text = sheet.get("classes_txt", "")
        else:
            sheet["classes_txt"] = str(text)
        added, skipped = 0, []
        for cid, name in parse_classes_txt(text):
            used = find_class_by_cid(sheet, cid)
            if used:
                skipped.append(f"{cid} {name}" + ("" if used["name"].lower() == name.lower() else f" (ID already used by {used['name']})"))
                continue
            c = new_class(name, cid); fit_class(sheet, c)
            sheet["classes"].append(c); added += 1
        sheet["classes"].sort(key=_id_sort)
        save(data)
    return jsonify(added=added, skipped=skipped[:50], skipped_count=len(skipped))


@app.get("/api/sheet/<sid>/classes.txt")
def api_download_classes_txt(sid):
    with _lock:
        sheet = find_sheet(load(), sid)
    return send_file(io.BytesIO(sheet_classes_text(sheet).encode("utf-8")), as_attachment=True,
                     download_name="classes.txt", mimetype="text/plain")


def _read_template():
    out = {}
    for root, _dirs, files in os.walk(TEMPLATE_DIR):
        for fn in files:
            full = os.path.join(root, fn)
            rel = os.path.relpath(full, TEMPLATE_DIR).replace(os.sep, "/")
            with open(full, "rb") as f:
                out[rel] = f.read()
    return out


@app.get("/api/sheet/<sid>/auto-annotate.zip")
def api_auto_annotate_zip(sid):
    """The ready-to-run folder interns open in VS Code: script + this sheet's classes.txt."""
    with _lock:
        sheet = find_sheet(load(), sid)
    classes = sheet_classes_text(sheet).encode("utf-8")
    custom = os.path.join(SCRIPTS_DIR, sheet["id"] + ".zip")
    buf = io.BytesIO()
    top = "auto_annotation"
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        if sheet.get("script_name") and os.path.exists(custom):
            with zipfile.ZipFile(custom) as src:
                names = [n for n in src.namelist() if n and not n.startswith("/") and ".." not in n.split("/")]
                tops = {n.split("/")[0] for n in names if "/" in n}
                prefix = (next(iter(tops)) + "/") if len(tops) == 1 and all("/" in n for n in names) else ""
                for n in names:
                    if n.endswith("/") or n == prefix + "classes.txt":
                        continue
                    z.writestr(f"{top}/{n[len(prefix):]}", src.read(n))
        else:
            for rel, blob in _read_template().items():
                if rel == "classes.txt":                  # replaced by this sheet's list below
                    continue
                if rel.endswith(".md") or rel.endswith(".bat"):
                    blob = blob.decode("utf-8").replace("{{SHEET}}", sheet["name"]).encode("utf-8")
                if rel.endswith(".bat"):
                    blob = blob.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")      # Windows batch files want CRLF
                z.writestr(f"{top}/{rel}", blob)
        z.writestr(f"{top}/classes.txt", classes)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f"auto_annotation_{_safe_name(sheet['name'])}.zip",
                     mimetype="application/zip")


@app.post("/api/sheet/<sid>/auto-annotate/upload")
def api_upload_script(sid):
    f = request.files.get("file")
    if not f or not f.filename.lower().endswith(".zip"):
        return jsonify(error="Choose a .zip file with your script folder"), 400
    raw = f.read(30 * 1024 * 1024 + 1)
    if len(raw) > 30 * 1024 * 1024:
        return jsonify(error="The zip is larger than 30 MB"), 400
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            if z.testzip() is not None or not z.namelist():
                raise zipfile.BadZipFile()
    except zipfile.BadZipFile:
        return jsonify(error="That file is not a valid zip"), 400
    os.makedirs(SCRIPTS_DIR, exist_ok=True)
    with _lock:
        data = load()
        sheet = find_sheet(data, sid)
        with open(os.path.join(SCRIPTS_DIR, sheet["id"] + ".zip"), "wb") as out:
            out.write(raw)
        sheet["script_name"] = os.path.basename(f.filename)[:80]
        save(data)
    return jsonify(script_name=sheet["script_name"])


@app.delete("/api/sheet/<sid>/auto-annotate")
def api_reset_script(sid):
    with _lock:
        data = load()
        sheet = find_sheet(data, sid)
        trash_file(os.path.join(SCRIPTS_DIR, sheet["id"] + ".zip"), "scripts")
        sheet.pop("script_name", None)
        save(data)
    return jsonify(ok=True)


@app.post("/api/sheet/<sid>/class/<cid>/move")
def api_move_class(sid, cid):
    """Move a row: body {"dir": "up" | "down"} or {"to": new 0-based position}."""
    body = request.json or {}
    with _lock:
        data = load()
        sheet = find_sheet(data, sid)
        c = find_class(sheet, cid)
        rows = sheet["classes"]
        i = rows.index(c)
        if body.get("dir") == "up":
            j = i - 1
        elif body.get("dir") == "down":
            j = i + 1
        elif isinstance(body.get("to"), int):
            j = body["to"]
        else:
            return jsonify(error="Say where to move the row"), 400
        j = max(0, min(j, len(rows) - 1))
        rows.insert(j, rows.pop(i))
        save(data)
    return jsonify(ok=True, index=j)


@app.post("/api/sheet/<sid>/class/import")
def api_import_class(sid):
    """Add a full copy of a class from another sheet as a NEW row."""
    body = request.json or {}
    with _lock:
        data = load()
        dst = find_sheet(data, sid)
        src_sheet = find_sheet(data, body.get("from_sheet", ""))
        src = find_class(src_sheet, body.get("from_class", ""))
        if find_class_by_cid(dst, src["class_id"]):
            return jsonify(error=f"Class {src['class_id']} ({src['name']}) is already in this sheet. "
                                 "Use 'Copy from sheet' on its row to replace its data."), 409
        c = place_class(dst, copy_class(src), src_sheet)
        idx = body.get("index")
        if isinstance(idx, int):
            dst["classes"].insert(max(0, min(idx, len(dst["classes"]))), c)
        else:
            dst["classes"].append(c)
        save(data)
    return jsonify(c)


@app.post("/api/sheet/<sid>/class/<cid>/copy-from")
def api_copy_into_class(sid, cid):
    """Replace this row's images and descriptions with a copy from another sheet's class."""
    body = request.json or {}
    with _lock:
        data = load()
        dsheet = find_sheet(data, sid)
        dst = find_class(dsheet, cid)
        ssheet = find_sheet(data, body.get("from_sheet", ""))
        src = find_class(ssheet, body.get("from_class", ""))
        if src is dst:
            return jsonify(error="Choose a different sheet to copy from"), 400
        fresh = copy_class(src)                               # copy first, so a failure keeps old data
        remove_files(dst)
        for k in col_keys(dsheet):
            dst[k], dst[k + "_note"] = [], ""
        for key, val in fresh.items():
            if isinstance(val, list) or key.endswith("_note"):
                dst[key] = val
        adopt_columns(dsheet, ssheet, dst)
        fit_class(dsheet, dst)
        save(data)
    return jsonify(dst)


@app.post("/api/sheet/<sid>/class/<cid>/image/<field>")
def api_add_image(sid, cid, field):
    files = request.files.getlist("file")
    if not files:
        return jsonify(error="No file received"), 400
    added = 0
    with _lock:
        data = load()
        sheet = find_sheet(data, sid)
        c = find_class(sheet, cid)
        if field not in col_keys(sheet):
            abort(400)
        for f in files:
            if not f.filename or not allowed(f.filename):
                continue
            ext = f.filename.rsplit(".", 1)[1].lower()
            name = f"{cid}_{field}_{uuid.uuid4().hex[:8]}.{ext}"
            f.save(os.path.join(UPLOAD_DIR, name))
            c[field].append({"file": name, "desc": ""})
            added += 1
        save(data)
    if not added:
        return jsonify(error="Only png, jpg, jpeg, gif, webp, bmp allowed"), 400
    return jsonify(c)


@app.put("/api/sheet/<sid>/class/<cid>/image/<field>/<filename>")
def api_describe_image(sid, cid, field, filename):
    """Edit the description of ONE image."""
    desc = str((request.json or {}).get("desc", ""))
    with _lock:
        data = load()
        sheet = find_sheet(data, sid)
        c = find_class(sheet, cid)
        if field not in col_keys(sheet):
            abort(400)
        for it in c[field]:
            if it["file"] == filename:
                it["desc"] = desc
                break
        else:
            abort(404, "image not found")
        save(data)
    return jsonify(c)


@app.delete("/api/sheet/<sid>/class/<cid>/image/<field>/<filename>")
def api_delete_image(sid, cid, field, filename):
    with _lock:
        data = load()
        sheet = find_sheet(data, sid)
        c = find_class(sheet, cid)
        if field not in col_keys(sheet):
            abort(400)
        c[field] = [it for it in c[field] if it["file"] != filename]
        trash_file(os.path.join(UPLOAD_DIR, filename))
        save(data)
    return jsonify(c)


# ------------------------------------------------------------ Excel export
THUMB_W, THUMB_H, GAP, PER_LINE, MAX_LINES = 130, 130, 6, 3, 4


def _add_images(ws, row, items, col_idx):
    """Place thumbnails in a grid (3 per line, up to 12) inside one cell."""
    for i, it in enumerate(items[:PER_LINE * MAX_LINES]):
        path = os.path.join(UPLOAD_DIR, it["file"])
        if not os.path.exists(path):
            continue
        with PILImage.open(path) as im:
            im = im.convert("RGB")
            im.thumbnail((THUMB_W, THUMB_H))
            buf = io.BytesIO()
            im.save(buf, "PNG")
            buf.seek(0)
            w, h = im.size
        xl = XLImage(buf)
        xl.width, xl.height = w, h
        marker = AnchorMarker(col=col_idx, row=row - 1,
                              colOff=pixels_to_EMU(4 + (i % PER_LINE) * (THUMB_W + GAP)),
                              rowOff=pixels_to_EMU(4 + (i // PER_LINE) * (THUMB_H + GAP)))
        xl.anchor = OneCellAnchor(_from=marker,
                                  ext=XDRPositiveSize2D(pixels_to_EMU(w), pixels_to_EMU(h)))
        ws.add_image(xl)


def _safe_title(name, used):
    base = re.sub(r"[\[\]:*?/\\]", "-", name).strip()[:31] or "Sheet"
    t, i = base, 2
    while t.lower() in used:
        suffix = f" ({i})"
        t = base[:31 - len(suffix)] + suffix
        i += 1
    used.add(t.lower())
    return t


def _desc_text(items, note):
    parts = []
    if note.strip():
        parts.append("Overall: " + note.strip())
    for i, it in enumerate(items, start=1):
        if it.get("desc", "").strip():
            parts.append(f"Image {i}: {it['desc'].strip()}")
    return "\n".join(parts)


TONE_COLORS = {"ok": "059669", "no": "E11D48", "info": "2563EB", "neutral": "64748B", "purple": "7C3AED", "orange": "EA580C",
               "teal": "0D9488", "amber": "CA8A04", "pink": "DB2777", "indigo": "4F46E5", "brown": "92400E", "lime": "65A30D",
               "cyan": "0891B2", "slate": "0F172A"}


def tone_hex(tone):
    return TONE_COLORS.get(tone) or (str(tone)[1:].upper() if HEX_TONE.match(str(tone)) else "64748B")


def _ink(hex6):                                   # white text on dark colours, dark text on light ones
    r, g, b = (int(hex6[i:i + 2], 16) for i in (0, 2, 4))
    return "1F2937" if (0.299 * r + 0.587 * g + 0.114 * b) > 165 else "FFFFFF"


def _fill_sheet(ws, sheet):
    cols = columns_of(sheet)
    specs = []                                              # (column, "img" | "txt") in sheet order
    for col in cols:
        kind = col.get("kind", "full")
        if kind != "text":
            specs.append((col, "img"))
        if kind != "images":
            specs.append((col, "txt"))
    headers = ["Sr No", "Class ID", "Class"]
    widths = [8, 10, 18]
    colors = ["334155"] * 3
    for col, part in specs:
        full = col.get("kind", "full") == "full"
        headers.append((f"{col['name']} (images)" if part == "img" else f"{col['name']} (descriptions)") if full else col["name"])
        widths.append(3 * 23 + 4 if part == "img" else 42)
        colors.append(tone_hex(col["tone"]))
    thin = Side(style="thin", color="BFBFBF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for i, (h, w) in enumerate(zip(headers, widths), start=1):
        cell = ws.cell(row=1, column=i, value=h)
        cell.font = Font(bold=True, color=_ink(colors[i - 1]))
        cell.fill = PatternFill("solid", fgColor=colors[i - 1])
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border
        ws.column_dimensions[cell.column_letter].width = w
    ws.row_dimensions[1].height = 30
    ws.freeze_panes = "D2"
    img_cols = [col for col, part in specs if part == "img"]
    for n, c in enumerate(sheet["classes"], start=1):
        r = n + 1
        lines = max([1] + [-(-min(len(c.get(col["key"], [])), PER_LINE * MAX_LINES) // PER_LINE) for col in img_cols])
        ws.row_dimensions[r].height = max(110 if img_cols else 60, (lines * (THUMB_H + GAP) + 8) * 0.75 if img_cols else 60)
        vals = [n, c["class_id"], c["name"]]
        for col, part in specs:
            if part == "img":
                vals.append("")
            elif col.get("kind", "full") == "text":
                vals.append(c.get(col["key"] + "_note", ""))
            else:
                vals.append(_desc_text(c.get(col["key"], []), c.get(col["key"] + "_note", "")))
        for ci, v in enumerate(vals, start=1):
            cell = ws.cell(row=r, column=ci, value=v)
            cell.border = border
            cell.alignment = Alignment(vertical="top", wrap_text=True, horizontal="center" if ci <= 3 else "left")
        ws.cell(row=r, column=3).font = Font(bold=True)
        for j, (col, part) in enumerate(specs):
            if part == "img":
                _add_images(ws, r, c.get(col["key"], []), 3 + j)


def _fill_instructions(ws, sheet):
    ws.column_dimensions["A"].width = 110
    for r, line in enumerate(sheet["instructions"].splitlines(), start=1):
        head = line.startswith("# ")
        cell = ws.cell(row=r, column=1, value=line[2:] if head else line)
        cell.alignment = Alignment(wrap_text=True, vertical="top")
        if head:
            cell.font = Font(bold=True, size=13)


@app.get("/export.xlsx")
def export_xlsx():
    name = re.sub(r"[^\w\-. ()]", "", request.args.get("name", "")).strip()
    if name.lower().endswith(".xlsx"):
        name = name[:-5]
    name = name.strip(" .") or "annotation_guidelines"
    with _lock:
        data = load()
    wb = Workbook()
    wb.remove(wb.active)
    used = set()
    for s in data["sheets"]:
        _fill_sheet(wb.create_sheet(_safe_title(s["name"], used)), s)
    for s in data["sheets"]:
        _fill_instructions(wb.create_sheet(_safe_title(f"{s['name']} instructions", used)), s)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f"{name}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)
