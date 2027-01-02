const $ = (s, el = document) => el.querySelector(s);
const EDITOR = !!window.EDITOR;
let state = { sheets: [], master: [] };
let activeId = null;
try { activeId = localStorage.getItem("ag_sheet"); } catch (e) {}
let pending = null;   // {cid, field} for the file picker
let hovered = null;   // cell under the mouse (for Ctrl+V paste)

const cur = () => state.sheets.find(s => s.id === activeId) || state.sheets[0];
const cbase = () => `/annotation/api/sheet/${cur().id}/class`;
const jsonOpts = (method, body) => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

function toast(msg, ms = 2500) {
  const t = $("#toast"); t.textContent = msg; t.hidden = false;
  clearTimeout(toast.t); toast.t = setTimeout(() => (t.hidden = true), ms);
}
async function api(url, opts) {
  const r = await fetch(url, opts);
  const j = await r.json().catch(() => ({}));
  if (r.status === 401) { toast("Session expired. Please log in again."); setTimeout(() => (location.href = "/annotation/login"), 1200); throw new Error("401"); }
  if (!r.ok) { toast(j.error || "Something went wrong"); throw new Error(j.error || r.status); }
  return j;
}

/* ---------- one-field dialog ---------- */
function ask(title, value = "", okLabel = "Save") {
  return new Promise(resolve => {
    const d = $("#askDlg"), inp = $("#askInput");
    $("#askTitle").textContent = title; $("#askOk").textContent = okLabel; inp.value = value;
    d.returnValue = "";
    d.onclose = () => resolve(d.returnValue === "ok" ? inp.value.trim() : null);
    d.showModal(); inp.focus(); inp.select();
  });
}
$("#askCancel").onclick = () => $("#askDlg").close("cancel");

/* ---------- bottom sheet tabs ---------- */
function renderTabs() {
  const bar = $("#tabs"); bar.innerHTML = "";
  state.sheets.forEach(s => {
    const isActive = s.id === cur().id;
    const b = document.createElement("button");
    b.type = "button"; b.className = "tab" + (isActive ? " active" : "");
    const label = document.createElement("span"); label.textContent = s.name; b.append(label);
    b.onclick = () => {
      activeId = s.id;
      try { localStorage.setItem("ag_sheet", activeId); } catch (e) {}
      renderTabs(); render();
    };
    if (EDITOR) {
      b.title = "Double-click to rename";
      b.ondblclick = async () => {
        const n = await ask("Rename sheet", s.name);
        if (n && n !== s.name) { await api(`/annotation/api/sheet/${s.id}`, jsonOpts("PUT", { name: n })); await reload(); }
      };
      if (isActive && state.sheets.length > 1) {
        const x = document.createElement("span"); x.className = "tab-x"; x.textContent = "×"; x.title = "Delete this sheet";
        x.onclick = async ev => {
          ev.stopPropagation();
          if (!confirm(`Delete sheet "${s.name}" with all its rows and images?`)) return;
          await api(`/annotation/api/sheet/${s.id}`, { method: "DELETE" }); activeId = null; await reload();
        };
        b.append(x);
      }
    }
    bar.append(b);
  });
}

/* ---------- new sheet: choose classes ---------- */
const newDlg = $("#newDlg");
function updateNewCount() {
  $("#newCount").textContent = `${newDlg.querySelectorAll("#newGrid input:checked").length} selected`;
}
function openNewSheet() {
  $("#newName").value = "";
  const grid = $("#newGrid"); grid.innerHTML = "";
  state.master.forEach(m => {
    const lab = document.createElement("label"); lab.className = "cls-opt";
    const cb = document.createElement("input"); cb.type = "checkbox"; cb.value = m.id;
    const id = document.createElement("span"); id.className = "cid"; id.textContent = m.id;
    const nm = document.createElement("span"); nm.className = "nm"; nm.textContent = m.name;
    lab.append(cb, id, nm); grid.append(lab);
  });
  updateNewCount(); newDlg.showModal(); $("#newName").focus();
}
$("#addSheet").onclick = openNewSheet;
$("#newGrid").onchange = updateNewCount;
$("#newAll").onclick = () => { newDlg.querySelectorAll("#newGrid input").forEach(c => (c.checked = true)); updateNewCount(); };
$("#newNone").onclick = () => { newDlg.querySelectorAll("#newGrid input").forEach(c => (c.checked = false)); updateNewCount(); };
$("#newCancel").onclick = () => newDlg.close();
$("#newX").onclick = () => newDlg.close();
$("#newForm").onsubmit = async e => {
  e.preventDefault();
  const name = $("#newName").value.trim();
  const ids = [...newDlg.querySelectorAll("#newGrid input:checked")].map(c => c.value);
  if (!name) return toast("Enter a sheet name");
  if (!ids.length) return toast("Select at least one class");
  const s = await api("/annotation/api/sheet", jsonOpts("POST", { name, class_ids: ids }));
  newDlg.close();
  activeId = s.id; try { localStorage.setItem("ag_sheet", activeId); } catch (e) {}
  await reload(); toast(`Sheet "${name}" created with ${ids.length} classes`);
};

/* ---------- uploads ---------- */
async function uploadFiles(cid, field, fileList) {
  const files = [...fileList].filter(f => f.type.startsWith("image/"));
  if (!files.length) return toast("Please choose image files");
  const fd = new FormData(); files.forEach(f => fd.append("file", f));
  toast(`Uploading ${files.length} image${files.length > 1 ? "s" : ""}...`, 15000);
  await api(`${cbase()}/${cid}/image/${field}`, { method: "POST", body: fd });
  toast(`${files.length} image${files.length > 1 ? "s" : ""} added`);
  await reload();
}
$("#picker").onchange = async e => {
  if (pending && e.target.files.length) await uploadFiles(pending.cid, pending.field, e.target.files);
  pending = null;
};
document.addEventListener("paste", e => {
  if (!EDITOR || !hovered) return;
  const imgs = [...(e.clipboardData?.files || [])].filter(f => f.type.startsWith("image/"));
  if (imgs.length) { e.preventDefault(); uploadFiles(hovered.cid, hovered.field, imgs); }
});

/* ---------- image pieces ---------- */
const galleryOf = (c, field) => c[field].map(it => ({ file: it.file, desc: it.desc || "", title: c.name }));

function thumbBox(c, field, it, idx) {
  const t = document.createElement("div"); t.className = "thumb";
  const img = document.createElement("img");
  img.src = "/annotation/uploads/" + it.file; img.alt = it.desc || `${c.name} image ${idx + 1}`; img.loading = "lazy";
  img.title = "Click to zoom";
  img.onclick = () => openBox(galleryOf(c, field), idx);
  t.append(img);
  if (EDITOR) {
    const d = document.createElement("button");
    d.className = "del"; d.type = "button"; d.textContent = "×"; d.title = "Remove image";
    d.onclick = async () => {
      if (!confirm("Remove this image?")) return;
      await api(`${cbase()}/${c.id}/image/${field}/${it.file}`, { method: "DELETE" }); await reload();
    };
    t.append(d);
  }
  return t;
}

function imageCell(td, c, field, o = {}) {
  if (EDITOR) {
    td.onmouseenter = () => (hovered = { cid: c.id, field });
    td.onmouseleave = () => (hovered = null);
    td.ondragover = e => { e.preventDefault(); td.classList.add("drop"); };
    td.ondragleave = () => td.classList.remove("drop");
    td.ondrop = e => { e.preventDefault(); td.classList.remove("drop"); uploadFiles(c.id, field, e.dataTransfer.files); };
  }
  const items = c[field];
  if (!items.length) {
    const e = document.createElement("div"); e.className = "empty";
    e.textContent = EDITOR ? "No image yet" : "No images"; td.append(e);
  } else if (o.captions) {
    const wrap = document.createElement("div"); wrap.className = "cards";
    items.forEach((it, idx) => {
      const card = document.createElement("div"); card.className = "card";
      const no = document.createElement("div"); no.className = "card-no"; no.textContent = `Image ${idx + 1}`;
      card.append(no, thumbBox(c, field, it, idx));
      if (EDITOR) {
        const ta = document.createElement("textarea");
        ta.className = "cap"; ta.value = it.desc || ""; ta.placeholder = "Describe this image";
        ta.onchange = async () => {
          await api(`${cbase()}/${c.id}/image/${field}/${it.file}`, jsonOpts("PUT", { desc: ta.value }));
          it.desc = ta.value; toast("Description saved");
        };
        card.append(ta);
      } else if ((it.desc || "").trim()) {
        const p = document.createElement("p"); p.className = "cap-read"; p.textContent = it.desc; card.append(p);
      }
      wrap.append(card);
    });
    td.append(wrap);
  } else {
    const wrap = document.createElement("div"); wrap.className = "thumbs";
    items.forEach((it, idx) => wrap.append(thumbBox(c, field, it, idx)));
    td.append(wrap);
  }
  if (EDITOR) {
    const b = document.createElement("button");
    b.type = "button"; b.className = "add"; b.textContent = "+ Add images";
    b.onclick = () => { pending = { cid: c.id, field }; $("#picker").value = ""; $("#picker").click(); };
    td.append(b);
  }
  if (o.noteKey) {                       // overall description (kept for knowledge)
    const val = c[o.noteKey] || "";
    if (EDITOR || val.trim()) {
      const box = document.createElement("div"); box.className = "overall";
      const lb = document.createElement("span"); lb.className = "lbl"; lb.textContent = "Overall description";
      box.append(lb);
      if (EDITOR) {
        const ta = document.createElement("textarea");
        ta.className = "note"; ta.value = val; ta.placeholder = o.placeholder || "";
        ta.onchange = async () => { await api(`${cbase()}/${c.id}`, jsonOpts("PUT", { [o.noteKey]: ta.value })); c[o.noteKey] = ta.value; toast("Saved"); };
        box.append(ta);
      } else {
        const p = document.createElement("p"); p.className = "note-read"; p.textContent = val; box.append(p);
      }
      td.append(box);
    }
  }
}

/* ---------- table ---------- */
function makeEditable(el, c, key) {
  if (!EDITOR) return;
  el.contentEditable = true; el.spellcheck = false;
  el.onblur = async () => {
    const v = el.textContent.trim();
    if (v && v !== c[key]) { await api(`${cbase()}/${c.id}`, jsonOpts("PUT", { [key]: v })); c[key] = v; toast("Saved"); }
    else el.textContent = c[key];
  };
  el.onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); el.blur(); } };
}

async function insertRow(index) {
  const n = await ask("New class name", "", "Insert row");
  if (!n) return;
  await api(cbase(), jsonOpts("POST", { name: n, index })); await reload();
}

function render() {
  const sheet = cur(); if (!sheet) return;
  const q = $("#search").value.trim().toLowerCase();
  const body = $("#rows"); body.innerHTML = "";
  let shown = 0;
  sheet.classes.forEach((c, i) => {
    if (q && !`${c.name} ${c.class_id}`.toLowerCase().includes(q)) return;
    shown++;
    const tr = document.createElement("tr");

    const sr = document.createElement("td"); sr.textContent = i + 1; tr.append(sr);

    const idTd = document.createElement("td");
    const idEl = document.createElement("span"); idEl.className = "cid"; idEl.textContent = c.class_id;
    makeEditable(idEl, c, "class_id"); idTd.append(idEl); tr.append(idTd);

    const nm = document.createElement("td");
    const nd = document.createElement("div"); nd.className = "cname"; nd.textContent = c.name;
    makeEditable(nd, c, "name"); nm.append(nd);
    if (EDITOR) {
      const tools = document.createElement("div"); tools.className = "rowtools";
      const mk = (label, cls, fn) => { const b = document.createElement("button"); b.type = "button"; b.className = "rt " + cls; b.textContent = label; b.onclick = fn; tools.append(b); };
      mk("+ Row above", "", () => insertRow(i));
      mk("+ Row below", "", () => insertRow(i + 1));
      mk("Delete row", "danger", async () => {
        if (!confirm(`Delete class "${c.name}" and its images?`)) return;
        await api(`${cbase()}/${c.id}`, { method: "DELETE" }); await reload();
      });
      nm.append(tools);
    }
    tr.append(nm);

    const s = document.createElement("td"); imageCell(s, c, "sample"); tr.append(s);
    const d = document.createElement("td"); d.className = "c-ok";
    imageCell(d, c, "do", { captions: true, noteKey: "do_note", placeholder: "Overall: how to annotate this class" }); tr.append(d);
    const n = document.createElement("td"); n.className = "c-no";
    imageCell(n, c, "dont", { captions: true, noteKey: "dont_note", placeholder: "Overall: what interns must avoid" }); tr.append(n);
    body.append(tr);
  });
  $("#count").textContent = `${shown} of ${sheet.classes.length} classes`;
  $("#sheetSub").textContent = `Sheet: ${sheet.name}`;
}

async function reload() {
  state = await api("/annotation/api/data");
  if (!state.sheets.find(s => s.id === activeId)) activeId = state.sheets[0].id;
  renderTabs(); render();
}

$("#addEnd").onclick = () => insertRow(cur().classes.length);
$("#search").oninput = render;

$("#dlBtn").onclick = async () => {
  const n = await ask("Excel file name", "annotation_guidelines", "Download");
  if (n) location.href = `/annotation/export.xlsx?name=${encodeURIComponent(n)}`;
};

/* ---------- image viewer with zoom ---------- */
const lb = { list: [], i: 0, s: 1, x: 0, y: 0 };
const box = $("#lightbox"), stage = $("#lbStage"), limg = $("#lbImg");
function applyT() {
  limg.style.transform = `translate(${lb.x}px,${lb.y}px) scale(${lb.s})`;
  $("#lbPct").textContent = Math.round(lb.s * 100) + "%";
}
function resetZoom() { lb.s = 1; lb.x = 0; lb.y = 0; applyT(); }
function zoomBy(f) { lb.s = Math.min(8, Math.max(0.25, lb.s * f)); applyT(); }
function showImg() {
  const it = lb.list[lb.i];
  limg.src = "/annotation/uploads/" + it.file;
  $("#lbCaption").textContent = it.desc ? `${it.title}: ${it.desc}` : it.title;
  const multi = lb.list.length > 1;
  $("#lbPrev").style.display = $("#lbNext").style.display = multi ? "" : "none";
  resetZoom();
}
function openBox(list, i) { lb.list = list; lb.i = i; showImg(); box.hidden = false; }
function closeBox() { box.hidden = true; limg.src = ""; }
function step(d) { if (lb.list.length > 1) { lb.i = (lb.i + d + lb.list.length) % lb.list.length; showImg(); } }
$("#lbIn").onclick = () => zoomBy(1.25);
$("#lbOut").onclick = () => zoomBy(1 / 1.25);
$("#lbReset").onclick = resetZoom;
$("#lbClose").onclick = closeBox;
$("#lbPrev").onclick = () => step(-1);
$("#lbNext").onclick = () => step(1);
stage.addEventListener("wheel", e => { e.preventDefault(); zoomBy(e.deltaY < 0 ? 1.15 : 1 / 1.15); }, { passive: false });
limg.addEventListener("dblclick", () => { lb.s > 1.01 ? resetZoom() : (lb.s = 2.5, applyT()); });
let drag = null;
stage.addEventListener("pointerdown", e => {
  drag = { px: e.clientX, py: e.clientY, x: lb.x, y: lb.y, moved: 0 };
  stage.setPointerCapture(e.pointerId); stage.classList.add("drag");
});
stage.addEventListener("pointermove", e => {
  if (!drag) return;
  const dx = e.clientX - drag.px, dy = e.clientY - drag.py;
  drag.moved = Math.max(drag.moved, Math.abs(dx) + Math.abs(dy));
  lb.x = drag.x + dx; lb.y = drag.y + dy; applyT();
});
stage.addEventListener("pointerup", e => {
  const wasClick = drag && drag.moved < 5 && e.target === stage;
  drag = null; stage.classList.remove("drag");
  if (wasClick) closeBox();                 // click on empty background closes
});
document.addEventListener("keydown", e => {
  if (box.hidden) return;
  if (e.key === "Escape") closeBox();
  else if (e.key === "+" || e.key === "=") zoomBy(1.25);
  else if (e.key === "-" || e.key === "_") zoomBy(1 / 1.25);
  else if (e.key === "0") resetZoom();
  else if (e.key === "ArrowLeft") step(-1);
  else if (e.key === "ArrowRight") step(1);
});

/* ---------- instructions pop-up ---------- */
const dlg = $("#instrDlg");
function renderInstructions(text) {
  const out = $("#instrBody"); out.innerHTML = "";
  let list = null, kind = null;
  const closeList = () => { list = null; kind = null; };
  text.split("\n").forEach(raw => {
    const line = raw.trimEnd(); let m;
    if (!line.trim()) { closeList(); return; }
    if (line.startsWith("# ")) { closeList(); const h = document.createElement("h3"); h.textContent = line.slice(2); out.append(h); }
    else if (line.startsWith("- ")) {
      if (kind !== "ul") { list = document.createElement("ul"); kind = "ul"; out.append(list); }
      const li = document.createElement("li"); li.textContent = line.slice(2); list.append(li);
    } else if ((m = line.match(/^\d+\.\s+(.*)/))) {
      if (kind !== "ol") { list = document.createElement("ol"); kind = "ol"; out.append(list); }
      const li = document.createElement("li"); li.textContent = m[1]; list.append(li);
    } else { closeList(); const p = document.createElement("p"); p.textContent = line; out.append(p); }
  });
}
function setEditing(on) { dlg.classList.toggle("editing", on); $("#instrEditBtn").textContent = on ? "Save" : "Edit"; }
$("#instrBtn").onclick = () => {
  const s = cur();
  $("#instrTitle").textContent = `Instructions · ${s.name}`;
  renderInstructions(s.instructions); setEditing(false); dlg.showModal();
};
$("#instrEditBtn").onclick = async () => {
  if (!dlg.classList.contains("editing")) { $("#instrEdit").value = cur().instructions; setEditing(true); $("#instrEdit").focus(); }
  else {
    await api(`/annotation/api/sheet/${cur().id}`, jsonOpts("PUT", { instructions: $("#instrEdit").value }));
    await reload(); renderInstructions(cur().instructions); setEditing(false); toast("Instructions saved");
  }
};
$("#instrCancel").onclick = () => dlg.close();
$("#instrX").onclick = () => dlg.close();
dlg.addEventListener("click", e => { if (e.target === dlg) dlg.close(); });
dlg.addEventListener("close", () => setEditing(false));

/* ---------- editor account (change ID / password) ---------- */
if (EDITOR && $("#acctBtn")) {
  const ad = $("#acctDlg");
  $("#acctBtn").onclick = () => {
    $("#acctId").value = window.EDITOR_ID;
    ["#acctNew", "#acctConf", "#acctCur"].forEach(s => ($(s).value = ""));
    ad.showModal();
  };
  $("#acctCancel").onclick = () => ad.close();
  $("#acctX").onclick = () => ad.close();
  $("#acctForm").onsubmit = async e => {
    e.preventDefault();
    if ($("#acctNew").value !== $("#acctConf").value) return toast("New passwords do not match");
    if (!$("#acctCur").value) return toast("Enter your current password");
    const r = await api("/annotation/api/auth/change", jsonOpts("POST", {
      new_id: $("#acctId").value, new_password: $("#acctNew").value, current_password: $("#acctCur").value,
    }));
    window.EDITOR_ID = r.user; $("#whoChip").textContent = `Editor: ${r.user}`;
    ad.close(); toast("Login details updated");
  };
}

reload();
