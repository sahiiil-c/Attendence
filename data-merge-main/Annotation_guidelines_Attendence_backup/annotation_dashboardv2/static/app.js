const $ = (s, el = document) => el.querySelector(s);
const EDITOR = !!window.EDITOR;
let state = { sheets: [], master: [] };
let activeId = null;
try { activeId = localStorage.getItem("ag_sheet"); } catch (e) {}
let pending = null;   // {cid, field} for the file picker
let hovered = null;   // cell under the mouse (for Ctrl+V paste)

const cur = () => state.sheets.find(s => s.id === activeId) || state.sheets[0];
const cbase = () => `/api/sheet/${cur().id}/class`;
const jsonOpts = (method, body) => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

function toast(msg, ms = 2500) {
  const t = $("#toast"); t.textContent = msg; t.hidden = false;
  clearTimeout(toast.t); toast.t = setTimeout(() => (t.hidden = true), ms);
}
const API_PREFIX = "/annotation";

async function api(url, opts) {
  const apiUrl = url.startsWith("/")
    ? API_PREFIX + url
    : url;

  const r = await fetch(apiUrl, opts);
  const j = await r.json().catch(() => ({}));

  if (r.status === 401) {
    toast("Session expired. Please log in again.");
    setTimeout(() => {
      location.href = API_PREFIX + "/login";
    }, 1200);
    throw new Error("401");
  }

  if (!r.ok) {
    toast(j.error || "Something went wrong");
    throw new Error(j.error || r.status);
  }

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
        if (n && n !== s.name) { await api(`/api/sheet/${s.id}`, jsonOpts("PUT", { name: n })); await reload(); }
      };
      if (isActive && state.sheets.length > 1) {
        const x = document.createElement("span"); x.className = "tab-x"; x.textContent = "×"; x.title = "Delete this sheet";
        x.onclick = async ev => {
          ev.stopPropagation();
          if (!confirm(`Delete sheet "${s.name}" with all its rows and images?`)) return;
          await api(`/api/sheet/${s.id}`, { method: "DELETE" }); activeId = null; await reload();
        };
        b.append(x);
      }
    }
    bar.append(b);
  });
}

/* ---------- new sheet: choose classes (optionally copy data from a sheet) ---------- */
const newDlg = $("#newDlg");
const countItems = c => (c.do || []).length + (c.dont || []).length;
const hasData = c => countItems(c) > 0 || (c.do_note || "").trim() || (c.dont_note || "").trim();
function updateNewCount() {
  $("#newCount").textContent = `${newDlg.querySelectorAll("#newGrid input:checked").length} selected`;
}
function buildNewGrid() {
  const src = state.sheets.find(x => x.id === $("#newCopy").value);
  const bySrc = {}; (src ? src.classes : []).forEach(c => (bySrc[String(c.class_id)] = c));
  const grid = $("#newGrid"); grid.innerHTML = "";
  const opts = state.master.map(m => ({ id: String(m.id), name: m.name }));
  if (src) src.classes.forEach(c => { if (!opts.some(o => o.id === String(c.class_id))) opts.push({ id: String(c.class_id), name: c.name }); });
  opts.forEach(m => {
    const lab = document.createElement("label"); lab.className = "cls-opt";
    const cb = document.createElement("input"); cb.type = "checkbox"; cb.value = m.id;
    const id = document.createElement("span"); id.className = "cid"; id.textContent = m.id;
    const nm = document.createElement("span"); nm.className = "nm"; nm.textContent = m.name;
    lab.append(cb, id, nm);
    const sc = bySrc[m.id];
    if (src && sc) {
      cb.checked = true;                                   // classes of the source sheet are pre-selected
      if (hasData(sc)) { const t = document.createElement("span"); t.className = "has"; t.textContent = `${countItems(sc)} img`; lab.append(t); }
    }
    grid.append(lab);
  });
  $("#newCopyHint").textContent = src
    ? `All classes of "${src.name}" are selected. Their images and descriptions are copied; untick any class you do not want. Classes not in "${src.name}" start empty.`
    : "Start with empty classes. Pick a sheet to bring its images and descriptions along.";
  updateNewCount();
}
function openNewSheet() {
  $("#newName").value = "";
  const sel = $("#newCopy"); sel.innerHTML = "";
  sel.append(new Option("Do not copy: start empty", ""));
  state.sheets.forEach(x => sel.append(new Option(`${x.name} (${x.classes.length} classes)`, x.id)));
  sel.value = "";
  buildNewGrid(); newDlg.showModal(); $("#newName").focus();
}
$("#addSheet").onclick = openNewSheet;
$("#newCopy").onchange = buildNewGrid;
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
  const copy_from = $("#newCopy").value;
  toast(copy_from ? "Copying images and descriptions..." : "Creating sheet...", 15000);
  const s = await api("/api/sheet", jsonOpts("POST", { name, class_ids: ids, copy_from }));
  newDlg.close();
  activeId = s.id; try { localStorage.setItem("ag_sheet", activeId); } catch (e) {}
  await reload(); toast(`Sheet "${name}" created with ${ids.length} classes${copy_from ? " (data copied)" : ""}`);
};

/* ---------- copy one class from another sheet ---------- */
const copyDlg = $("#copyDlg");
let copyCtx = null;   // { mode: "row" | "new", target?: class, index?: number }
function copyInfo() {
  const src = state.sheets.find(x => x.id === $("#copySheet").value);
  const c = src && src.classes.find(x => x.id === $("#copyClass").value);
  if (!c) { $("#copyInfo").textContent = "This sheet has no classes to copy."; return; }
  const n = countItems(c);
  const what = n || hasData(c) ? `${(c.do || []).length} "how to annotate" and ${(c.dont || []).length} "how NOT to annotate" images with all descriptions` : "no images or descriptions yet (empty class)";
  $("#copyInfo").textContent = (copyCtx.mode === "row"
    ? `This will replace the images and descriptions in "${copyCtx.target.name}" with a copy of ${what}.`
    : `A new row "${c.name}" will be added with a copy of ${what}.`) + " The original stays unchanged.";
}
function fillCopyClasses() {
  const src = state.sheets.find(x => x.id === $("#copySheet").value);
  const sel = $("#copyClass"); sel.innerHTML = "";
  const here = cur();
  (src ? src.classes : []).forEach(c => {
    const exists = copyCtx.mode === "new" && here.classes.some(x => String(x.class_id) === String(c.class_id));
    const o = new Option(`${c.class_id} - ${c.name}${exists ? " (already in this sheet)" : ""}${hasData(c) ? "" : " (empty)"}`, c.id);
    o.disabled = exists; sel.append(o);
  });
  if (copyCtx.mode === "row") {                            // preselect the same class
    const same = src && src.classes.find(c => String(c.class_id) === String(copyCtx.target.class_id));
    if (same) sel.value = same.id;
  } else {
    const first = [...sel.options].find(o => !o.disabled); if (first) sel.value = first.value;
  }
  copyInfo();
  const all = copyCtx.mode === "new" && sel.options.length && [...sel.options].every(o => o.disabled);
  $("#copyOk").disabled = !sel.value || sel.selectedOptions[0]?.disabled;
  if (all) $("#copyInfo").textContent = "Every class of that sheet is already in this sheet. To bring its images and descriptions into a row, use \"Copy from sheet\" under the class name.";
}
function openCopy(ctx) {
  const others = state.sheets.filter(x => x.id !== activeId);
  if (!others.length) return toast("Create another sheet first. There is nothing to copy from yet");
  copyCtx = ctx;
  $("#copyTitle").textContent = ctx.mode === "row" ? `Copy data into "${ctx.target.name}"` : "Add class from another sheet";
  $("#copyOk").textContent = ctx.mode === "row" ? "Copy data here" : "Add class";
  const ss = $("#copySheet"); ss.innerHTML = "";
  others.forEach(x => ss.append(new Option(`${x.name} (${x.classes.length} classes)`, x.id)));
  fillCopyClasses(); copyDlg.showModal();
}
$("#copySheet").onchange = fillCopyClasses;
$("#copyClass").onchange = () => { copyInfo(); $("#copyOk").disabled = !$("#copyClass").value || $("#copyClass").selectedOptions[0]?.disabled; };
$("#copyCancel").onclick = () => copyDlg.close();
$("#copyX").onclick = () => copyDlg.close();
$("#copyForm").onsubmit = async e => {
  e.preventDefault();
  const from_sheet = $("#copySheet").value, from_class = $("#copyClass").value;
  if (!from_class) return toast("Choose a class to copy");
  if (copyCtx.mode === "row" && countItems(copyCtx.target) && !confirm(`"${copyCtx.target.name}" already has ${countItems(copyCtx.target)} image(s). Replace them with the copied data?`)) return;
  toast("Copying images and descriptions...", 15000);
  if (copyCtx.mode === "row") await api(`${cbase()}/${copyCtx.target.id}/copy-from`, jsonOpts("POST", { from_sheet, from_class }));
  else await api(`${cbase()}/import`, jsonOpts("POST", { from_sheet, from_class }));
  copyDlg.close(); await reload(); toast("Copied. Images and descriptions are now in this sheet");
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
  img.src = API_PREFIX + "/uploads/" + it.file; img.alt = it.desc || `${c.name} image ${idx + 1}`; img.loading = "lazy";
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
      const side = document.createElement("div"); side.className = "card-side";
      const no = document.createElement("div"); no.className = "card-no"; no.textContent = `Image ${idx + 1}`;
      side.append(no);
      card.append(thumbBox(c, field, it, idx));
      if (EDITOR) {
        const ta = document.createElement("textarea");
        ta.className = "cap"; ta.value = it.desc || ""; ta.placeholder = "Describe this image";
        ta.onchange = async () => {
          await api(`${cbase()}/${c.id}/image/${field}/${it.file}`, jsonOpts("PUT", { desc: ta.value }));
          it.desc = ta.value; toast("Description saved");
        };
        side.append(ta);
      } else if ((it.desc || "").trim()) {
        const p = document.createElement("p"); p.className = "cap-read"; p.textContent = it.desc; side.append(p);
      } else {
        const p = document.createElement("p"); p.className = "cap-read none"; p.textContent = "No description"; side.append(p);
      }
      card.append(side);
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

/* ---------- add / edit a class (ID + name) ---------- */
const clsDlg = $("#clsDlg");
let clsCtx = null;   // { mode: "edit", c } or { mode: "new", index }
function suggestClassId() {
  const nums = cur().classes.map(c => parseInt(c.class_id, 10)).filter(n => !isNaN(n));
  return String(Math.max(state.master.length - 1, ...nums) + 1);
}
function openClassDlg(ctx) {
  clsCtx = ctx;
  const edit = ctx.mode === "edit";
  $("#clsTitle").textContent = edit ? `Edit class "${ctx.c.name}"` : "Add a new class";
  $("#clsOk").textContent = edit ? "Save changes" : "Add class";
  $("#clsId").value = edit ? ctx.c.class_id : suggestClassId();
  $("#clsName").value = edit ? ctx.c.name : "";
  $("#clsHint").textContent = edit
    ? "Change the ID or the name. The images and descriptions of this class stay as they are. Each Class ID must be unique in this sheet."
    : "The next free Class ID is filled in. You can type your own. Each Class ID must be unique in this sheet.";
  clsDlg.showModal(); (edit ? $("#clsName") : $("#clsName")).focus(); $("#clsName").select();
}
$("#clsCancel").onclick = () => clsDlg.close();
$("#clsX").onclick = () => clsDlg.close();
$("#clsForm").onsubmit = async e => {
  e.preventDefault();
  const class_id = $("#clsId").value.trim(), name = $("#clsName").value.trim();
  if (!class_id) return toast("Enter a Class ID");
  if (!name) return toast("Enter a class name");
  try {
    if (clsCtx.mode === "edit") {
      const c = clsCtx.c;
      if (class_id !== String(c.class_id) || name !== c.name)
        await api(`${cbase()}/${c.id}`, jsonOpts("PUT", { class_id, name }));
      toast("Class updated");
    } else {
      await api(cbase(), jsonOpts("POST", { name, class_id, index: clsCtx.index }));
      toast(`Class "${name}" added`);
    }
    clsDlg.close(); await reload();
  } catch (err) { /* api() already shows the server message */ }
};
function insertRow(index) { openClassDlg({ mode: "new", index }); }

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
    idTd.append(idEl);
    if (EDITOR) {
      const eb = document.createElement("button"); eb.type = "button"; eb.className = "edit-btn";
      eb.title = "Edit class ID and name"; eb.setAttribute("aria-label", `Edit class ${c.name}`); eb.textContent = "\u270E";
      eb.onclick = () => openClassDlg({ mode: "edit", c }); idTd.append(eb);
    }
    tr.append(idTd);

    const nm = document.createElement("td");
    const nd = document.createElement("div"); nd.className = "cname"; nd.textContent = c.name;
    nm.append(nd);
    if (EDITOR) {
      const tools = document.createElement("div"); tools.className = "rowtools";
      const mk = (label, cls, fn) => { const b = document.createElement("button"); b.type = "button"; b.className = "rt " + cls; b.textContent = label; b.onclick = fn; tools.append(b); };
      mk("+ Row above", "", () => insertRow(i));
      mk("+ Row below", "", () => insertRow(i + 1));
      mk("Copy from sheet", "", () => openCopy({ mode: "row", target: c }));
      mk("Delete row", "danger", async () => {
        if (!confirm(`Delete class "${c.name}" and its images?`)) return;
        await api(`${cbase()}/${c.id}`, { method: "DELETE" }); await reload();
      });
      nm.append(tools);
    }
    tr.append(nm);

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
  state = await api("/api/data");
  if (!state.sheets.find(s => s.id === activeId)) activeId = state.sheets[0].id;
  renderTabs(); render();
}

$("#addEnd").onclick = () => insertRow(cur().classes.length);
$("#importEnd").onclick = () => openCopy({ mode: "new" });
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
  limg.src = API_PREFIX + "/uploads/" + it.file;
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
    await api(`/api/sheet/${cur().id}`, jsonOpts("PUT", { instructions: $("#instrEdit").value }));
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
    const r = await api("/api/auth/change", jsonOpts("POST", {
      new_id: $("#acctId").value, new_password: $("#acctNew").value, current_password: $("#acctCur").value,
    }));
    window.EDITOR_ID = r.user; $("#whoChip").textContent = `Editor: ${r.user}`;
    ad.close(); toast("Login details updated");
  };
}

/* ---------- page size (zoom) + welcome guide ---------- */
function setZoom(z, save = true) {
  document.documentElement.style.setProperty("--z", z);
  document.querySelectorAll(".zoomsw button").forEach(b => b.classList.toggle("on", Math.abs(+b.dataset.z - z) < 0.001));
  if (save) try { localStorage.setItem("ag_zoom", z); } catch (e) {}
}
let z0 = 0.85; try { z0 = parseFloat(localStorage.getItem("ag_zoom")) || 0.85; } catch (e) {}
setZoom(z0, false);
document.querySelectorAll(".zoomsw button").forEach(b => (b.onclick = () => setZoom(+b.dataset.z)));
document.body.classList.toggle("is-editor", !!EDITOR);
const wel = $("#welcome");
if (wel) {
  let seen = false; try { seen = localStorage.getItem("ag_welcome") === "1"; } catch (e) {}
  wel.hidden = seen;
  $("#welcomeX").onclick = () => { wel.hidden = true; try { localStorage.setItem("ag_welcome", "1"); } catch (e) {} };
}

reload();
