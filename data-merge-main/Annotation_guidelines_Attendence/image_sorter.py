#!/usr/bin/env python3
"""
Image Sorter - a browser dashboard to sort images (and their .txt labels) into folders.

    python3 image_sorter.py                      # open on this computer
    python3 image_sorter.py --host 0.0.0.0       # open from another computer on the network
    python3 image_sorter.py --folder /my/images  # start in a folder

Open the full link it prints (the ?t=... part is the access key).
Needs Python 3.8+. Pillow is recommended for fast thumbnails: pip install pillow
"""
import argparse
import io
import json
import mimetypes
import os
import re
import secrets
import shutil
import socket
import sys
import threading
import webbrowser
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

try:
    from PIL import Image, ImageOps
except ImportError:
    Image = None

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".tif", ".tiff", ".jfif"}
NOT_IN_BROWSER = {".tif", ".tiff"}      # converted before being shown
STATE_FILE = Path.home() / ".image_sorter.json"
MAX_UNDO = 200

LOCK = threading.RLock()
STATE = {"folder": "", "dests": [], "history": []}
TOKEN = secrets.token_urlsafe(16)


class UserError(Exception):
    """A problem to show to the user as a message."""


# ---------------------------------------------------------------- state

def load_state():
    try:
        saved = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        for key, default in list(STATE.items()):
            if isinstance(saved.get(key), type(default)):
                STATE[key] = saved[key]
    except (OSError, ValueError, AttributeError):
        pass


def save_state():
    tmp = STATE_FILE.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(STATE), encoding="utf-8")
        os.replace(tmp, STATE_FILE)
    except OSError as e:
        print("Could not save settings:", e, file=sys.stderr)


# ---------------------------------------------------------------- files

def natural_key(name):
    return [(0, int(p), "") if p.isdecimal() else (1, 0, p)
            for p in re.split(r"(\d+)", name.lower()) if p]


def clean_dir(path):
    text = str(path or "").strip().strip('"')
    if not text:
        raise UserError("Enter a folder path.")
    p = Path(os.path.abspath(os.path.expanduser(text)))
    if not p.is_dir():
        raise UserError(f"Folder not found: {p}")
    return p


def scan(folder):
    """Return (image names, {stem: label file name}) for one folder."""
    images, labels = [], {}
    with os.scandir(folder) as entries:
        for e in entries:
            stem, ext = os.path.splitext(e.name)
            ext = ext.lower()
            if (ext in IMAGE_EXTS or ext == ".txt") and e.is_file():
                if ext == ".txt":
                    labels[stem] = e.name
                else:
                    images.append(e.name)
    images.sort(key=natural_key)
    return images, labels


def list_images(folder):
    images, labels = scan(folder)
    items = []
    for name in images:
        try:
            version = os.stat(folder / name).st_mtime_ns
        except OSError:
            continue
        items.append({"name": name, "v": str(version),
                      "txt": os.path.splitext(name)[0] in labels})
    return items


def move_images(folder, names, dest):
    if os.path.realpath(folder) == os.path.realpath(dest):
        raise UserError("The destination is the same as the open folder.")
    images, labels = scan(folder)
    present = set(images)
    per_stem = {}
    for n in images:
        s = os.path.splitext(n)[0]
        per_stem[s] = per_stem.get(s, 0) + 1
    d_images, d_labels = scan(dest)
    taken = {os.path.splitext(n)[0].lower() for n in d_images} | {s.lower() for s in d_labels}

    ops, moved, errors, renamed, label_count = [], [], [], 0, 0
    for name in dict.fromkeys(names):
        if name not in present:
            errors.append(f"{name}: not in the folder any more")
            continue
        stem, ext = os.path.splitext(name)
        # Never overwrite: use the same new name for the image and its label.
        new, i = stem, 1
        while new.lower() in taken:
            new, i = f"{stem}_{i}", i + 1
        done = []
        try:
            label = labels.get(stem)
            if label:
                src, dst = folder / label, dest / (new + os.path.splitext(label)[1])
                # a.jpg and a.png can share a.txt: copy it while another image needs it.
                if per_stem[stem] > 1:
                    shutil.copy2(src, dst)
                    done.append(["copy", str(src), str(dst)])
                else:
                    shutil.move(str(src), str(dst))
                    done.append(["move", str(src), str(dst)])
            src, dst = folder / name, dest / (new + ext)
            shutil.move(str(src), str(dst))
            done.append(["move", str(src), str(dst)])
        except OSError as e:
            errors.append(f"{name}: {e.strerror or e}")
            for op in reversed(done):
                revert(op)
            continue
        ops += done
        moved.append(name)
        taken.add(new.lower())
        per_stem[stem] -= 1
        renamed += new != stem
        label_count += bool(label)

    if ops:
        STATE["history"].append({"folder": str(folder), "dest": str(dest),
                                 "count": len(moved), "ops": ops})
        del STATE["history"][:-MAX_UNDO]
        save_state()
    return {"moved": moved, "labels": label_count, "renamed": renamed, "errors": errors}


def revert(op):
    """Undo one file operation. Returns an error text or None."""
    kind, src, dst = op
    try:
        if not os.path.exists(dst):
            return None if kind == "copy" else f"{os.path.basename(dst)}: no longer in the destination"
        if kind == "copy":
            os.remove(dst)
        else:
            if os.path.exists(src):
                return f"{os.path.basename(src)}: a file with this name is already in the original folder"
            os.makedirs(os.path.dirname(src), exist_ok=True)
            shutil.move(dst, src)
    except OSError as e:
        return f"{os.path.basename(dst)}: {e.strerror or e}"
    return None


def undo():
    if not STATE["history"]:
        raise UserError("Nothing to undo.")
    batch = STATE["history"].pop()
    restored, errors, keep = [], [], []
    for op in reversed(batch["ops"]):
        err = revert(op)
        if err:
            errors.append(err)
            if os.path.exists(op[2]):       # can be tried again
                keep.insert(0, op)
        elif os.path.splitext(op[1])[1].lower() in IMAGE_EXTS:
            restored.append(os.path.basename(op[1]))
    if keep:
        left = sum(os.path.splitext(o[1])[1].lower() in IMAGE_EXTS for o in keep)
        STATE["history"].append({**batch, "ops": keep, "count": left})
    save_state()
    return {"folder": batch["folder"], "restored": restored, "errors": errors}


def undo_info():
    if not STATE["history"]:
        return None
    b = STATE["history"][-1]
    return {"count": b["count"], "dest": os.path.basename(b["dest"]) or b["dest"],
            "steps": len(STATE["history"])}


def dest_info():
    return [{"path": d, "name": os.path.basename(d) or d, "ok": os.path.isdir(d)}
            for d in STATE["dests"]]


# ---------------------------------------------------------------- API

def api(action, data):
    if action == "state":
        return {"folder": STATE["folder"], "dests": dest_info(), "undo": undo_info(),
                "home": str(Path.home())}
    if action == "open":
        folder = clean_dir(data.get("path"))
        items = list_images(folder)
        STATE["folder"] = str(folder)
        save_state()
        return {"folder": str(folder), "items": items}
    if action == "browse":
        p = clean_dir(data.get("path") or Path.home())
        dirs, count = [], 0
        with os.scandir(p) as entries:
            for e in entries:
                try:
                    if e.is_dir():
                        if not e.name.startswith("."):
                            dirs.append(e.name)
                    elif os.path.splitext(e.name)[1].lower() in IMAGE_EXTS:
                        count += 1
                except OSError:
                    pass
        dirs.sort(key=natural_key)
        return {"path": str(p), "parent": str(p.parent), "sep": os.sep,
                "dirs": [{"name": d, "path": str(p / d)} for d in dirs], "images": count}
    if action == "mkdir":
        name = str(data.get("name") or "").strip()
        if not name or name in (".", "..") or re.search(r'[\\/:*?"<>|\0]', name):
            raise UserError("Enter a valid folder name.")
        new = clean_dir(data.get("path")) / name
        try:
            new.mkdir()
        except FileExistsError:
            raise UserError(f"{name} already exists.")
        return {"path": str(new)}
    if action == "add_dest":
        p = str(clean_dir(data.get("path")))
        if p in STATE["dests"]:
            raise UserError("That destination is already added.")
        STATE["dests"].append(p)
        save_state()
        return {"dests": dest_info()}
    if action == "remove_dest":     # removes the button only, never the folder
        STATE["dests"] = [d for d in STATE["dests"] if d != data.get("path")]
        save_state()
        return {"dests": dest_info()}
    if action == "move":
        result = move_images(clean_dir(data.get("folder")),
                             [str(n) for n in data.get("names") or []],
                             clean_dir(data.get("dest")))
        return {**result, "undo": undo_info()}
    if action == "undo":
        result = undo()
        return {**result, "undo": undo_info()}
    raise UserError("Unknown action.")


def render(path, width):
    """Return (bytes, mime). width=0 means full size."""
    ext = path.suffix.lower()
    if Image and (width or ext in NOT_IN_BROWSER):
        try:
            with Image.open(path) as im:
                if width:
                    im.draft("RGB", (width, width))
                im = ImageOps.exif_transpose(im)
                if im.mode.startswith("I;16") or im.mode in ("I", "F"):
                    lo, hi = im.convert("F").getextrema()
                    scale = 255 / ((hi - lo) or 1)
                    im = im.convert("F").point(lambda v: v * scale + -lo * scale)
                if im.mode not in ("RGB", "L"):
                    rgba = im.convert("RGBA")
                    im = Image.new("RGB", rgba.size, (60, 60, 60))
                    im.paste(rgba, mask=rgba.getchannel("A"))
                if width:
                    im.thumbnail((width, width))
                out = io.BytesIO()
                im.convert("RGB").save(out, "JPEG", quality=82 if width else 92)
                return out.getvalue(), "image/jpeg"
        except Exception:
            pass        # fall back to the original file
    return path.read_bytes(), mimetypes.guess_type(path.name)[0] or "application/octet-stream"


# ---------------------------------------------------------------- web server

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    @property
    def cookie_name(self):
        return f"image_sorter_{self.server.server_address[1]}"

    def allowed(self):
        try:
            morsel = SimpleCookie(self.headers.get("Cookie", "")).get(self.cookie_name)
        except Exception:
            return False
        return bool(morsel) and secrets.compare_digest(morsel.value.encode(), TOKEN.encode())

    def send(self, code, body, mime="application/json", **headers):
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
        if isinstance(body, str):
            body = body.encode("utf-8", "surrogateescape")
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in {"Cache-Control": "no-store", **{
                k.replace("_", "-"): v for k, v in headers.items()}}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        try:
            url = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            html = "text/html; charset=utf-8"
            if url.path == "/":
                if secrets.compare_digest(q.get("t", "").encode(), TOKEN.encode()):
                    return self.send(303, "", html, Location="/", Set_Cookie=(
                        f"{self.cookie_name}={TOKEN}; HttpOnly; SameSite=Strict; Path=/"))
                if not self.allowed():
                    return self.send(403, "<h2>Open the full link printed in the terminal "
                                          "(it ends with ?t=...).</h2>", html)
                return self.send(200, PAGE, html)
            if url.path == "/img" and self.allowed():
                p = Path(q.get("p", ""))
                if p.suffix.lower() in IMAGE_EXTS and p.is_file():
                    width = min(max(int(q.get("w", 0)), 0), 2000)
                    body, mime = render(p, width)
                    return self.send(200, body, mime, Cache_Control="private, max-age=86400")
            self.send(404, "Not found", "text/plain")
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except (OSError, ValueError) as e:
            self.send(500, str(e), "text/plain")

    def do_POST(self):
        try:
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            # The JSON content type stops other websites from sending requests here.
            if not self.allowed() or "application/json" not in self.headers.get("Content-Type", ""):
                return self.send(403, {"error": "Not allowed. Open the full link from the terminal again."})
            try:
                with LOCK:
                    result = api(self.path.replace("/api/", "", 1), json.loads(raw or b"{}"))
                self.send(200, result)
            except UserError as e:
                self.send(400, {"error": str(e)})
            except PermissionError as e:
                self.send(400, {"error": f"No permission: {e.filename}"})
            except (OSError, ValueError) as e:
                self.send(400, {"error": str(e)})
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True


# ---------------------------------------------------------------- page

PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Image Sorter</title>
<style>
:root{--bg:#1b1c1e;--panel:#26282b;--line:#3a3d41;--text:#eceded;--dim:#a4a8ad;--accent:#f2b544;--on:#201804;--bad:#ff8b7b}
*{box-sizing:border-box}
[hidden]{display:none!important}
body{margin:0;height:100vh;display:flex;flex-direction:column;background:var(--bg);color:var(--text);font:14px/1.4 system-ui,"Segoe UI",sans-serif;overflow:hidden}
button,input{font:inherit;color:inherit}
button{background:#34373b;border:1px solid var(--line);border-radius:6px;padding:5px 11px;cursor:pointer;white-space:nowrap}
button:hover:not(:disabled){background:#43474c}
button:disabled{opacity:.45;cursor:default}
button.main{background:var(--accent);border-color:var(--accent);color:var(--on);font-weight:600}
button.main:hover:not(:disabled){background:#ffc85f}
input{background:#17181a;border:1px solid var(--line);border-radius:6px;padding:5px 8px;min-width:0}
:focus-visible{outline:2px solid var(--accent);outline-offset:1px}
header{display:flex;align-items:center;gap:8px;padding:6px 10px;background:var(--panel);border-bottom:1px solid var(--line)}
#path{flex:1;min-width:60px;color:var(--dim);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#count{color:var(--dim);white-space:nowrap;font-variant-numeric:tabular-nums}
.seg{display:flex}
.seg button{border-radius:0;margin-left:-1px;padding:5px 10px}
.seg button:first-child{border-radius:6px 0 0 6px}.seg button:last-child{border-radius:0 6px 6px 0}
.seg button[aria-pressed=true]{background:var(--accent);color:var(--on);font-weight:600}
main{flex:1;display:flex;min-height:0}
#stage{flex:1;position:relative;min-width:0}
#scroll{position:absolute;inset:0;overflow-y:auto;padding:8px;outline:none}
#grid{position:relative}
#empty{position:absolute;inset:0;display:flex;flex-direction:column;gap:12px;align-items:center;justify-content:center;color:var(--dim);pointer-events:none}
#empty button{pointer-events:auto}
.card{position:absolute;display:flex;flex-direction:column;background:#111213;border-radius:5px;overflow:hidden;cursor:pointer;user-select:none;box-shadow:0 0 0 1px var(--line)}
.card img{flex:1;min-height:0;width:100%;object-fit:contain;-webkit-user-drag:none}
.card .cap{height:24px;padding:2px 7px;font-size:12px;color:var(--dim);display:flex;gap:6px;background:var(--panel)}
.card .cap span:first-child{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.card .num{position:absolute;left:5px;top:5px;background:#000c;color:#fff;font-weight:700;font-size:15px;border-radius:4px;padding:0 7px;font-variant-numeric:tabular-nums}
.card .tick{position:absolute;right:0;top:0;width:38px;height:38px;padding:0;background:none;border:0}
.card .tick::after{content:"";position:absolute;right:6px;top:6px;width:22px;height:22px;line-height:20px;border-radius:4px;border:1px solid #fff9;background:#0008;color:var(--on);font-weight:800}
.card.sel{box-shadow:0 0 0 3px var(--accent)}
.card.sel .num{background:var(--accent);color:var(--on)}
.card.sel .tick::after{content:"\2713";background:var(--accent);border-color:var(--accent)}
.card.cur{outline:1px dashed #fff;outline-offset:-3px}
aside{width:216px;background:var(--panel);border-left:1px solid var(--line);display:flex;flex-direction:column;min-height:0}
aside>div:first-child{padding:8px;border-bottom:1px solid var(--line)}
aside>div:first-child button{width:100%}
#dests{flex:1;overflow-y:auto;padding:8px;display:flex;flex-direction:column;gap:12px}
#dests p{color:var(--dim);margin:4px}
.dest .top{display:flex;gap:4px}
.dest .go{flex:1;min-width:0;text-align:left;padding:7px 10px;font-weight:600;line-height:1.25}
.dest .go b,.dest .go small{display:block;overflow:hidden;text-overflow:ellipsis}
.dest .go small{font-weight:400;color:var(--dim)}
.dest .x{padding:0 8px;color:var(--dim);border-color:transparent;background:none}
.dest input{width:100%;margin-top:4px}
.dest.missing .go small{color:var(--bad)}
#view{position:absolute;inset:0;background:#0e0f10;display:flex;flex-direction:column;z-index:5}
#vbar{display:flex;gap:8px;align-items:center;padding:6px 10px;background:var(--panel)}
#vname{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#vbox{flex:1;min-height:0;overflow:hidden;position:relative}
#vimg{width:100%;height:100%;object-fit:contain;transform-origin:0 0;user-select:none}
#toast{position:fixed;left:16px;bottom:16px;max-width:560px;background:#f3f3f1;color:#1b1c1e;padding:10px 14px;border-radius:6px;white-space:pre-line;z-index:20;box-shadow:0 4px 18px #0008}
#toast.bad{background:#ffd9d2}
dialog{width:min(640px,94vw);background:var(--panel);color:var(--text);border:1px solid var(--line);border-radius:8px;padding:14px}
dialog::backdrop{background:#000a}
dialog h2{margin:0 0 10px;font-size:17px}
.row{display:flex;gap:6px;margin-bottom:8px}.row input{flex:1}
#dirs{height:44vh;overflow-y:auto;border:1px solid var(--line);border-radius:6px;background:var(--bg)}
#dirs>div{display:flex;align-items:center;padding:0 6px 0 0;border-bottom:1px solid #2b2d30}
#dirs .nm{flex:1;text-align:left;background:none;border:0;border-radius:0;padding:7px 10px;overflow:hidden;text-overflow:ellipsis}
#dirs .nm:hover{background:#303338}
#dirs p{padding:0 12px;color:var(--dim)}
#pinfo{flex:1;color:var(--dim);align-self:center}
</style></head><body>
<header>
  <button id="open" class="main">Open folder</button>
  <span id="path">No folder open</span>
  <button id="reload" title="Read the folder again and renumber the images">Refresh</button>
  <span id="count"></span>
  <button id="all" title="Ctrl+A">Select all</button>
  <button id="none" title="Esc">Clear</button>
  <div class="seg" id="cols" role="group" aria-label="Images per row"></div>
  <button id="undo" title="Ctrl+Z" disabled>Undo</button>
  <button id="side" title="Show or hide the destination panel">Hide panel</button>
</header>
<main>
  <div id="stage">
    <div id="scroll" tabindex="0" aria-label="Images"><div id="grid"></div></div>
    <div id="empty"><span id="emsg"></span><button id="open2">Open folder</button></div>
    <div id="view" hidden>
      <div id="vbar"><span id="vname"></span>
        <button id="vsel"></button><button id="vprev">Previous</button><button id="vnext">Next</button>
        <button id="vclose" title="Esc">Close</button></div>
      <div id="vbox"><img id="vimg" alt="" draggable="false"></div>
    </div>
  </div>
  <aside id="aside">
    <div><button id="add">Add destination</button></div>
    <div id="dests"></div>
  </aside>
</main>
<div id="toast" role="status" hidden></div>
<dialog id="pick">
  <h2 id="ptitle"></h2>
  <form class="row" id="pform"><input id="ppath" aria-label="Folder path" spellcheck="false"><button>Go</button><button type="button" id="pup">Up</button></form>
  <div id="dirs"></div>
  <form class="row" id="mform" style="margin-top:8px"><input id="mname" placeholder="New folder name" aria-label="New folder name"><button>Create folder</button></form>
  <div class="row" style="margin:0"><span id="pinfo"></span><button id="pcancel">Close</button><button id="puse" class="main"></button></div>
</dialog>
<script>
"use strict";
const $=id=>document.getElementById(id), GAP=8, CAP=24;
let folder="", items=[], shown=[], sel=new Set(), dests=[], home="", undoInfo=null;
let cur=-1, anchor=-1, base=new Set(), view=-1, busy=false;
let cols=+localStorage.getItem("sorter_cols")||4;
const cards=new Map(), numText={};

async function call(action,data={}){
  let r;
  try{ r=await fetch("/api/"+action,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)}); }
  catch{ throw new Error("Cannot reach the program. Is it still running in the terminal?"); }
  const j=await r.json();
  if(!r.ok) throw new Error(j.error||"Something went wrong");
  return j;
}
let toastTimer;
function toast(msg,bad){
  const t=$("toast"); t.textContent=msg; t.className=bad?"bad":""; t.hidden=false;
  clearTimeout(toastTimer); toastTimer=setTimeout(()=>t.hidden=true,bad?9000:4000);
}
const guard=fn=>async(...a)=>{ try{ await fn(...a);}catch(e){ toast(e.message,true);} };
const errorText=l=>l.length?"\n"+l.slice(0,5).join("\n")+(l.length>5?`\n...and ${l.length-5} more`:""):"";
const plural=(n,w)=>`${n} ${w}${n===1?"":"s"}`;
const src=(it,w)=>`/img?p=${encodeURIComponent(folder.replace(/[\\/]$/,"")+"/"+it.name)}&w=${w}&v=${it.v}`;

/* ---------- grid: only the rows on screen exist, so big folders stay fast ---------- */
function geometry(){
  const w=$("grid").clientWidth, cw=(w-GAP*(cols-1))/cols, ch=Math.round(cw*.72)+CAP;
  return {cw,ch,row:ch+GAP};
}
function draw(){
  const g=geometry(), sc=$("scroll");
  const rows=Math.ceil(shown.length/cols);
  $("grid").style.height=Math.max(0,rows*g.row-GAP)+"px";
  const first=Math.max(0,Math.floor(sc.scrollTop/g.row)-1)*cols;
  const last=Math.min(shown.length,(Math.ceil((sc.scrollTop+sc.clientHeight)/g.row)+1)*cols);
  const want=new Set(shown.slice(first,last));
  for(const [it,el] of cards) if(!want.has(it)){ el.remove(); cards.delete(it); }
  const need=g.cw*(window.devicePixelRatio||1), size=need<=360?360:need<=720?720:1200;
  for(let i=first;i<last;i++){
    const it=shown[i]; let el=cards.get(it);
    if(!el){ el=makeCard(it); cards.set(it,el); $("grid").append(el); }
    if(el.size!==size){ el.size=size; el.querySelector("img").src=src(it,size); }
    el.style.cssText=`left:${(i%cols)*(g.cw+GAP)}px;top:${Math.floor(i/cols)*g.row}px;width:${g.cw}px;height:${g.ch}px`;
    el.className="card"+(sel.has(it)?" sel":"")+(i===cur?" cur":"");
  }
  $("count").textContent=items.length?`${sel.size} selected of ${shown.length}`:"";
  $("all").disabled=!shown.length; $("none").disabled=!sel.size; $("reload").disabled=!folder;
  $("empty").hidden=shown.length>0;
  $("emsg").textContent=!folder?"Open a folder to see its images."
    :items.length?"All images in this folder have been moved.":"There are no images in this folder.";
  labels();
}
function makeCard(it){
  const el=document.createElement("div");
  el.innerHTML='<img alt="" draggable="false"><span class="num"></span><button class="tick" tabindex="-1" aria-label="Select image"></button><div class="cap"><span></span><span></span></div>';
  el.querySelector(".num").textContent=it.n;
  const [name,txt]=el.querySelectorAll(".cap span");
  name.textContent=name.title=it.name; txt.textContent=it.txt?".txt":"";
  el.onclick=e=>{
    const i=shown.indexOf(it);
    if(e.shiftKey) extend(i,e.ctrlKey||e.metaKey);
    else if(e.ctrlKey||e.metaKey||e.target.className==="tick") toggle(i);
    else single(i);
    $("scroll").focus({preventScroll:true});
  };
  el.ondblclick=e=>{ if(e.target.className!=="tick") openView(shown.indexOf(it)); };
  return el;
}
function refreshShown(){ shown=items.filter(i=>!i.gone); }

/* ---------- selection, as in a file manager ---------- */
function single(i){ sel=new Set([shown[i]]); cur=anchor=i; base=new Set(); draw(); }
function toggle(i){ const it=shown[i]; sel.has(it)?sel.delete(it):sel.add(it); cur=anchor=i; base=new Set(sel); draw(); }
function extend(i,keep){
  if(anchor<0) anchor=Math.max(cur,0);
  sel=keep?new Set([...base,...sel]):new Set();
  for(let k=Math.min(anchor,i);k<=Math.max(anchor,i);k++) sel.add(shown[k]);
  cur=i; draw();
}
function selectAll(){ sel=new Set(shown); base=new Set(); draw(); }
function clearSel(){ sel.clear(); base=new Set(); draw(); }
function reveal(i){
  const g=geometry(), sc=$("scroll"), top=Math.floor(i/cols)*g.row;
  if(top<sc.scrollTop) sc.scrollTop=top;
  else if(top+g.row+GAP>sc.scrollTop+sc.clientHeight) sc.scrollTop=top+g.row+GAP-sc.clientHeight;
}
document.addEventListener("keydown",e=>{
  if($("pick").open || e.target.tagName==="INPUT") return;
  const ctrl=e.ctrlKey||e.metaKey, k=e.key;
  if(ctrl&&k.toLowerCase()==="z"){ e.preventDefault(); doUndo(); return; }
  if(view>=0){
    if(k==="Escape") closeView();
    else if(k==="ArrowRight"||k==="ArrowDown") openView(Math.min(view+1,shown.length-1));
    else if(k==="ArrowLeft"||k==="ArrowUp") openView(Math.max(view-1,0));
    else if(k===" "&&e.target.tagName!=="BUTTON"){ toggle(view); openView(view); }
    else return;
    e.preventDefault(); return;
  }
  if(!shown.length) return;
  if(ctrl&&k.toLowerCase()==="a"){ e.preventDefault(); selectAll(); return; }
  if(k==="Escape"){ clearSel(); return; }
  if(e.target.tagName==="BUTTON"&&(k==="Enter"||k===" ")) return;
  if(k==="Enter"&&cur>=0){ e.preventDefault(); openView(cur); return; }
  if(k===" "&&cur>=0){ e.preventDefault(); toggle(cur); return; }
  const page=Math.max(1,Math.floor($("scroll").clientHeight/geometry().row))*cols;
  const step={ArrowLeft:-1,ArrowRight:1,ArrowUp:-cols,ArrowDown:cols,PageUp:-page,PageDown:page,Home:-1e9,End:1e9}[k];
  if(!step) return;
  e.preventDefault();
  const i=cur<0?0:Math.max(0,Math.min(shown.length-1,cur+step));
  if(e.shiftKey) extend(i,ctrl); else if(ctrl){ cur=i; draw(); } else single(i);
  reveal(i); draw();
});

/* ---------- destinations ---------- */
function parseNumbers(text){
  const out=new Set(), byN=new Map(items.map(i=>[i.n,i]));
  for(const part of text.replace(/\s*-\s*/g,"-").split(/[\s,;]+/).filter(Boolean)){
    const m=part.match(/^(\d+)(?:-(\d+))?$/);
    if(!m) throw new Error(`"${part}" is not a number. Use numbers like 3, 7, 10-15.`);
    let a=+m[1], b=m[2]?+m[2]:a; if(a>b)[a,b]=[b,a];
    if(!byN.has(a)||!byN.has(b)) throw new Error(`There is no image ${byN.has(a)?b:a}. Nothing was moved.`);
    if(a===b&&byN.get(a).gone) throw new Error(`Image ${a} was already moved. Nothing was moved now.`);
    for(let n=a;n<=b;n++) if(!byN.get(n).gone) out.add(byN.get(n));
  }
  return [...out];
}
function hint(d){
  if(!d.ok) return "Folder not found";
  if((numText[d.path]||"").trim()) return "Move the numbers below";
  if(view>=0) return `Move image ${shown[view].n}`;
  return sel.size?`Move ${sel.size} selected`:"Nothing selected";
}
function labels(){ document.querySelectorAll(".dest").forEach((el,i)=>{ if(dests[i]) el.querySelector("small").textContent=hint(dests[i]); }); }
function drawDests(){
  const box=$("dests"); box.textContent="";
  if(!dests.length){ const p=document.createElement("p"); p.textContent="Add the folders you want to sort images into. Each one becomes a button here."; box.append(p); }
  for(const d of dests){
    const el=document.createElement("div"); el.className="dest"+(d.ok?"":" missing");
    el.innerHTML='<div class="top"><button class="go"><b></b><small></small></button><button class="x" title="Remove this button (the folder is kept)" aria-label="Remove button">&times;</button></div><input placeholder="Numbers: 3, 7, 10-15" spellcheck="false">';
    el.querySelector("b").textContent=d.name;
    const go=el.querySelector(".go"), inp=el.querySelector("input");
    go.title=d.path; inp.value=numText[d.path]||""; inp.setAttribute("aria-label","Image numbers for "+d.name);
    inp.oninput=()=>{ numText[d.path]=inp.value; labels(); };
    inp.onkeydown=e=>{ if(e.key==="Enter"&&inp.value.trim()) moveTo(d,inp); };
    go.onclick=()=>moveTo(d,inp);
    el.querySelector(".x").onclick=guard(async()=>{ dests=(await call("remove_dest",{path:d.path})).dests; drawDests(); });
    box.append(el);
  }
  labels();
}
const moveTo=guard(async(d,inp)=>{
  if(busy) return;
  const byNumber=inp.value.trim();
  const list=byNumber?parseNumbers(inp.value):view>=0?[shown[view]]:shown.filter(i=>sel.has(i));
  if(!list.length) throw new Error("Select images first, or type their numbers under the button.");
  busy=true;
  try{
    const r=await call("move",{folder,names:list.map(i=>i.name),dest:d.path});
    const done=new Set(r.moved);
    for(const it of list) if(done.has(it.name)){ it.gone=true; sel.delete(it); }
    if(byNumber&&!r.errors.length){ inp.value=""; delete numText[d.path]; }
    undoInfo=r.undo; afterChange();
    toast(`Moved ${plural(r.moved.length,"image")} and ${plural(r.labels,".txt file")} to ${d.name}`
      +(r.renamed?`\n${r.renamed} renamed because the name was already used there`:"")+errorText(r.errors),r.errors.length>0);
  } finally{ busy=false; }
});
const doUndo=guard(async()=>{
  if(busy||!undoInfo) return;
  busy=true;
  try{
    const r=await call("undo"); undoInfo=r.undo;
    if(r.folder===folder){
      const back=new Set(r.restored), known=new Set(items.map(i=>i.name));
      if(r.restored.some(n=>!known.has(n))) await load(folder);
      else{ for(const it of items) if(back.has(it.name)) it.gone=false; afterChange(); }
    } else afterChange();
    toast(`Put back ${plural(r.restored.length,"image")}`+(r.folder===folder?"":` in ${r.folder}`)+errorText(r.errors),r.errors.length>0);
  } finally{ busy=false; }
});
function afterChange(){
  const viewed=view>=0?shown[view]:null;
  refreshShown();
  cur=Math.min(cur,shown.length-1); anchor=cur; base=new Set();
  if(viewed){
    let i=shown.indexOf(viewed);
    if(i<0){ i=shown.findIndex(x=>x.n>viewed.n); if(i<0) i=shown.length-1; }
    i<0?closeView():openView(i);
  }
  draw(); drawUndo();
}
function drawUndo(){
  $("undo").disabled=!undoInfo;
  $("undo").textContent=undoInfo?`Undo (${undoInfo.steps})`:"Undo";
  $("undo").title=undoInfo?`Put back ${plural(undoInfo.count,"image")} from ${undoInfo.dest} (Ctrl+Z)`:"Nothing to undo";
}

/* ---------- single image preview ---------- */
let zoom=1,px=0,py=0,drag=null;
function applyZoom(){ $("vimg").style.transform=`translate(${px}px,${py}px) scale(${zoom})`; $("vbox").style.cursor=zoom>1?"grab":""; }
function openView(i){
  if(i<0||!shown[i]) return;
  const it=shown[i]; view=cur=i; if(anchor<0) anchor=i;
  $("view").hidden=false; zoom=1; px=py=0; applyZoom();
  const url=src(it,0); if($("vimg").getAttribute("src")!==url) $("vimg").src=url;
  $("vname").textContent=`${it.n}   ${it.name}${it.txt?"   + .txt":""}`;
  $("vsel").textContent=sel.has(it)?"Unselect":"Select";
  $("vprev").disabled=i===0; $("vnext").disabled=i===shown.length-1;
  reveal(i); draw();
}
function closeView(){ view=-1; $("view").hidden=true; $("vimg").removeAttribute("src"); draw(); $("scroll").focus({preventScroll:true}); }
$("vbox").addEventListener("wheel",e=>{
  e.preventDefault();
  const r=$("vbox").getBoundingClientRect(), x=e.clientX-r.left, y=e.clientY-r.top;
  const z=Math.max(1,Math.min(20,zoom*(e.deltaY<0?1.25:.8)));
  px=x-(x-px)*z/zoom; py=y-(y-py)*z/zoom; zoom=z; if(z===1) px=py=0; applyZoom();
},{passive:false});
$("vbox").onpointerdown=e=>{ if(zoom>1){ drag=[e.clientX-px,e.clientY-py]; $("vbox").setPointerCapture(e.pointerId); } };
$("vbox").onpointermove=e=>{ if(drag){ px=e.clientX-drag[0]; py=e.clientY-drag[1]; applyZoom(); } };
$("vbox").onpointerup=$("vbox").onpointercancel=()=>drag=null;
$("vbox").ondblclick=closeView;

/* ---------- folder window ---------- */
let mode="", here="", browseId=0;
const browse=async path=>{
  const id=++browseId, r=await call("browse",{path});
  if(id!==browseId) return;      // a newer request replaced this one
  here=r.path; $("ppath").value=r.path;
  $("pinfo").textContent=plural(r.images,"image")+" in this folder";
  $("pup").onclick=guard(()=>browse(r.parent));
  const box=$("dirs"); box.textContent=""; box.scrollTop=0;
  if(!r.dirs.length){ const p=document.createElement("p"); p.textContent="No folders inside this one."; box.append(p); }
  for(const d of r.dirs){
    const row=document.createElement("div"), nm=document.createElement("button");
    nm.className="nm"; nm.textContent=d.name; nm.onclick=guard(()=>browse(d.path)); row.append(nm);
    if(mode==="dest"){
      const b=document.createElement("button"), has=dests.some(x=>x.path===d.path);
      b.textContent=has?"Added":"Add"; b.disabled=has;
      b.onclick=guard(async()=>{ await addDest(d.path); b.textContent="Added"; b.disabled=true; }); row.append(b);
    }
    box.append(row);
  }
};
async function addDest(path){ dests=(await call("add_dest",{path})).dests; drawDests(); }
const picker=guard(async m=>{
  mode=m;
  $("ptitle").textContent=m==="dest"?"Add destination folders":"Open image folder";
  $("puse").textContent=m==="dest"?"Add this folder":"Open this folder";
  $("mform").hidden=m!=="dest"; $("dirs").textContent="";
  $("pick").showModal();
  try{ await browse(here||folder||home); }catch{ await browse(home); }
});
$("pform").onsubmit=guard(async e=>{ e.preventDefault(); await browse($("ppath").value); });
$("mform").onsubmit=guard(async e=>{
  e.preventDefault(); const r=await call("mkdir",{path:here,name:$("mname").value});
  $("mname").value=""; await addDest(r.path); await browse(here); toast("Folder created and added as a destination");
});
$("puse").onclick=guard(async()=>{
  const path=$("ppath").value;
  if(mode==="dest") await addDest(path); else await load(path);
  $("pick").close();
});
$("pcancel").onclick=()=>$("pick").close();

async function load(path){
  const r=await call("open",{path});
  folder=r.folder; items=r.items.map((x,i)=>({...x,n:i+1}));
  if(view>=0) closeView();
  sel.clear(); base=new Set(); cur=anchor=-1; cards.forEach(c=>c.remove()); cards.clear();
  refreshShown(); $("path").textContent=$("path").title=folder; $("scroll").scrollTop=0;
  draw(); drawUndo();
}

/* ---------- buttons ---------- */
for(const c of [2,3,4,6]){
  const b=document.createElement("button"); b.textContent=c; b.title=c+" images per row"; b.setAttribute("aria-pressed",c===cols);
  b.onclick=()=>{
    const keep=cur>=0?cur:Math.floor($("scroll").scrollTop/geometry().row)*cols;
    cols=c; localStorage.setItem("sorter_cols",c);
    [...$("cols").children].forEach(x=>x.setAttribute("aria-pressed",x===b)); draw(); reveal(keep); draw();
  };
  $("cols").append(b);
}
$("open").onclick=$("open2").onclick=()=>picker("open");
$("add").onclick=()=>picker("dest");
$("reload").onclick=guard(()=>load(folder));
$("all").onclick=selectAll; $("none").onclick=clearSel; $("undo").onclick=doUndo;
$("side").onclick=()=>{ const h=$("aside").hidden=!$("aside").hidden; $("side").textContent=h?"Show panel":"Hide panel"; };
$("vsel").onclick=()=>{ toggle(view); openView(view); };
$("vprev").onclick=()=>openView(view-1); $("vnext").onclick=()=>openView(view+1); $("vclose").onclick=closeView;
let queued=false;
$("scroll").onscroll=()=>{ if(!queued){ queued=true; requestAnimationFrame(()=>{ queued=false; draw(); }); } };
new ResizeObserver(()=>draw()).observe($("stage"));
guard(async()=>{
  const s=await call("state"); dests=s.dests; home=s.home; undoInfo=s.undo; drawDests(); drawUndo(); draw();
  if(s.folder) await load(s.folder);
})();
</script></body></html>
"""


# ---------------------------------------------------------------- start

class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"


def lan_ip():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))     # UDP: nothing is sent, it only picks the interface
            return s.getsockname()[0]
        except OSError:
            return "127.0.0.1"


def main():
    ap = argparse.ArgumentParser(description="Sort images and their .txt files into folders.")
    ap.add_argument("--host", default="127.0.0.1", help="0.0.0.0 allows other computers on the network")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--folder", help="image folder to open first")
    args = ap.parse_args()

    load_state()
    if args.folder:
        try:
            STATE["folder"] = str(clean_dir(args.folder))
        except UserError as e:
            sys.exit(str(e))

    for port in range(args.port, args.port + 20):
        try:
            server = Server((args.host, port), Handler)
            break
        except OSError as e:
            error = e
    else:
        sys.exit(f"Could not start on port {args.port}: {error}")

    host = lan_ip() if args.host == "0.0.0.0" else args.host
    url = f"http://{host}:{port}/?t={TOKEN}"
    print(f"\n  Image Sorter is running. Open this link:\n\n  {url}\n\n  Press Ctrl+C to stop.\n", flush=True)
    if Image is None:
        print("  Tip: 'pip install pillow' makes thumbnails much faster.\n", flush=True)
    if os.name == "nt" or sys.platform == "darwin" or os.environ.get("DISPLAY"):
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
