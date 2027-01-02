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

from flask import (Flask, abort, jsonify, redirect, render_template, request,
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
FIELDS = ("sample", "do", "dont")
MAX_UPLOAD_MB = 50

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


@app.before_request
def guard():
    p = request.path
    if p.startswith("/api/") and not p.startswith("/api/auth/") and request.method != "GET":
        if not is_editor():
            return jsonify(error="Editor login required"), 401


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
            "instructions": DEFAULT_INSTRUCTIONS, "classes": classes}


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
        for c in s["classes"]:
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


def remove_files(cls):
    for field in FIELDS:
        for it in cls[field]:
            p = os.path.join(UPLOAD_DIR, it["file"])
            if os.path.exists(p):
                os.remove(p)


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


def copy_class(src, class_id=None, name=None):
    """Full copy of a class: id/name, all images (new files) and every description."""
    c = new_class(name or src["name"], class_id if class_id is not None else src["class_id"])
    for f in FIELDS:
        c[f] = clone_images(src.get(f, []), c["id"], f)
    c["do_note"] = src.get("do_note", "")
    c["dont_note"] = src.get("dont_note", "")
    return c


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
@app.get("/api/data")
def api_data():
    with _lock:
        d = load()
    return jsonify(sheets=d["sheets"], master=MASTER_CLASSES)


@app.post("/api/sheet")
def api_add_sheet():
    body = request.json or {}
    name = body.get("name", "").strip()
    ids = [str(i) for i in body.get("class_ids", [])]
    copy_from = body.get("copy_from") or ""
    if not name:
        return jsonify(error="Sheet name is required"), 400
    with _lock:
        data = load()
        src = find_sheet(data, copy_from) if copy_from else None
        src_ids = {str(c["class_id"]) for c in src["classes"]} if src else set()
        master_ids = {m["id"] for m in MASTER_CLASSES}
        if not any(i in master_ids or i in src_ids for i in ids):
            return jsonify(error="Select at least one class"), 400
        s = new_sheet(name, [i for i in ids if i in master_ids])
        if src:
            s["instructions"] = src.get("instructions", DEFAULT_INSTRUCTIONS)
            # classes that exist in the source sheet are copied in full (images + descriptions)
            s["classes"] = [copy_class(find_class_by_cid(src, c["class_id"])) if find_class_by_cid(src, c["class_id"]) else c
                            for c in s["classes"]]
            have = {str(c["class_id"]) for c in s["classes"]}
            for c in src["classes"]:                       # custom classes that are not in the master list
                cid = str(c["class_id"])
                if cid in ids and cid not in have:
                    s["classes"].append(copy_class(c))
        data["sheets"].append(s)
        save(data)
    return jsonify(s)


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
        for key in ("do_note", "dont_note"):
            if key in body:
                c[key] = str(body[key])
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
        c = copy_class(src)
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
        dst = find_class(find_sheet(data, sid), cid)
        src = find_class(find_sheet(data, body.get("from_sheet", "")), body.get("from_class", ""))
        if src is dst:
            return jsonify(error="Choose a different sheet to copy from"), 400
        fresh = copy_class(src)                               # copy first, so a failure keeps old data
        remove_files(dst)
        for f in FIELDS:
            dst[f] = fresh[f]
        dst["do_note"], dst["dont_note"] = fresh["do_note"], fresh["dont_note"]
        save(data)
    return jsonify(dst)


@app.post("/api/sheet/<sid>/class/<cid>/image/<field>")
def api_add_image(sid, cid, field):
    if field not in FIELDS:
        abort(400)
    files = request.files.getlist("file")
    if not files:
        return jsonify(error="No file received"), 400
    added = 0
    with _lock:
        data = load()
        c = find_class(find_sheet(data, sid), cid)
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
    if field not in FIELDS:
        abort(400)
    desc = str((request.json or {}).get("desc", ""))
    with _lock:
        data = load()
        c = find_class(find_sheet(data, sid), cid)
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
    if field not in FIELDS:
        abort(400)
    with _lock:
        data = load()
        c = find_class(find_sheet(data, sid), cid)
        c[field] = [it for it in c[field] if it["file"] != filename]
        p = os.path.join(UPLOAD_DIR, filename)
        if os.path.exists(p):
            os.remove(p)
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


def _fill_sheet(ws, sheet):
    headers = ["Sr No", "Class ID", "Class", "How to annotate (images)",
               "How to annotate (descriptions)", "How NOT to annotate (images)",
               "How NOT to annotate (descriptions)"]
    widths = [8, 10, 18, 3 * 23 + 4, 42, 3 * 23 + 4, 42]
    colors = ["334155"] * 3 + ["059669"] * 2 + ["E11D48"] * 2
    thin = Side(style="thin", color="BFBFBF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for i, (h, w) in enumerate(zip(headers, widths), start=1):
        cell = ws.cell(row=1, column=i, value=h)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=colors[i - 1])
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border
        ws.column_dimensions[cell.column_letter].width = w
    ws.row_dimensions[1].height = 30
    ws.freeze_panes = "D2"
    for n, c in enumerate(sheet["classes"], start=1):
        r = n + 1
        lines = max(1, *[-(-min(len(c[f]), PER_LINE * MAX_LINES) // PER_LINE) for f in ("do", "dont")])
        ws.row_dimensions[r].height = max(110, (lines * (THUMB_H + GAP) + 8) * 0.75)
        vals = [n, c["class_id"], c["name"], "",
                _desc_text(c["do"], c["do_note"]), "", _desc_text(c["dont"], c["dont_note"])]
        for col, v in enumerate(vals, start=1):
            cell = ws.cell(row=r, column=col, value=v)
            cell.border = border
            cell.alignment = Alignment(vertical="top", wrap_text=True,
                                       horizontal="center" if col <= 3 else "left")
        ws.cell(row=r, column=3).font = Font(bold=True)
        _add_images(ws, r, c["do"], 3)
        _add_images(ws, r, c["dont"], 5)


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
