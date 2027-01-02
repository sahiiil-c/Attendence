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
let dragId = null;
function renderTabs() {
  const bar = $("#tabs"); bar.innerHTML = "";
  state.sheets.forEach(s => {
    const isActive = s.id === cur().id;
    const b = document.createElement("button");
    b.type = "button"; b.className = "tab" + (isActive ? " active" : "");
    const label = document.createElement("span"); label.textContent = s.name; b.append(label);
    b.onclick = () => {
      const changed = activeId !== s.id;
      activeId = s.id;
      try { localStorage.setItem("ag_sheet", activeId); } catch (e) {}
      renderTabs(); render(); if (changed) pulseRows();
    };
    if (EDITOR) {
      b.draggable = true;
      b.title = "Drag to move this sheet. Double-click to rename";
      b.addEventListener("dragstart", e => { dragId = s.id; b.classList.add("dragging"); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", s.id); });
      b.addEventListener("dragend", () => { dragId = null; bar.querySelectorAll(".tab").forEach(t => t.classList.remove("dragging", "drop-before", "drop-after")); });
      b.addEventListener("dragover", e => {
        if (!dragId || dragId === s.id) return;
        e.preventDefault(); e.dataTransfer.dropEffect = "move";
        const r = b.getBoundingClientRect(), before = e.clientX < r.left + r.width / 2;
        bar.querySelectorAll(".tab").forEach(t => t.classList.remove("drop-before", "drop-after"));
        b.classList.add(before ? "drop-before" : "drop-after");
        const br = bar.getBoundingClientRect();                            // slide the bar when dragging near its edges
        if (e.clientX < br.left + 50) bar.scrollLeft -= 14; else if (e.clientX > br.right - 50) bar.scrollLeft += 14;
      });
      b.addEventListener("drop", async e => {
        e.preventDefault(); if (!dragId || dragId === s.id) return;
        const r = b.getBoundingClientRect(), before = e.clientX < r.left + r.width / 2;
        const ids = state.sheets.map(z => z.id).filter(i => i !== dragId);
        ids.splice(ids.indexOf(s.id) + (before ? 0 : 1), 0, dragId);
        dragId = null;
        await api("/api/sheet/reorder", jsonOpts("POST", { ids })); await reload();
      });
      b.ondblclick = async () => {
        const n = await ask("Rename sheet", s.name);
        if (n && n !== s.name) { await api(`/api/sheet/${s.id}`, jsonOpts("PUT", { name: n })); await reload(); }
      };
      if (isActive) {
        const idx = state.sheets.findIndex(z => z.id === s.id);
        const tb = (txt, title, fn, off) => {
          const t = document.createElement("span"); t.className = "tab-ctl" + (off ? " off" : ""); t.textContent = txt; t.title = title; t.setAttribute("role", "button");
          t.onclick = async ev => { ev.stopPropagation(); if (!off) await fn(); }; b.append(t);
        };
        tb("\u270E", "Rename this sheet", async () => {
          const n = await ask("Rename sheet", s.name);
          if (n && n !== s.name) { await api(`/api/sheet/${s.id}`, jsonOpts("PUT", { name: n })); await reload(); }
        });
      }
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

/* ---------- new sheet: your sheets, each with its own classes ---------- */
const newDlg = $("#newDlg");
const DEFAULT_COLS = [{ key: "do", name: "How to annotate", tone: "ok", kind: "full" }, { key: "dont", name: "How NOT to annotate", tone: "no", kind: "full" }];
const colsOf = sheet => (sheet && sheet.columns && sheet.columns.length ? sheet.columns : DEFAULT_COLS);
const imgKeys = c => Object.keys(c).filter(k => Array.isArray(c[k]));
const countItems = c => imgKeys(c).reduce((n, k) => n + c[k].length, 0);
const hasData = c => countItems(c) > 0 || Object.keys(c).some(k => k.endsWith("_note") && String(c[k] || "").trim());
let newChosen = new Set();                       // "sheetId:classId"
const pickKey = (sh, c) => `${sh.id}:${c.id}`;
const idNum = c => { const n = parseInt(c.class_id, 10); return isNaN(n) ? 1e9 : n; };      // ID 0 is a real number
const sortById = list => [...list].sort((a, b) => idNum(a) - idNum(b));

function updateNewCount() { $("#newCount").textContent = `${newChosen.size} selected`; }
function paintNewGrid() {
  const q = $("#newSearch").value.trim().toLowerCase();
  const root = $("#newGrid"); root.innerHTML = "";
  let any = false;
  state.sheets.forEach(sh => {
    const list = sortById(sh.classes).filter(c => !q || `${c.class_id} ${c.name}`.toLowerCase().includes(q));
    if (!list.length && (q || sh.classes.length)) return;
    any = true;
    if (!list.length) {                                   // a sheet with no classes yet is still shown
      const sec = document.createElement("div"); sec.className = "sheet-sec";
      sec.innerHTML = `<div class="sheet-sec-head"><b></b><span class="muted">No classes yet</span></div>`;
      sec.querySelector("b").textContent = sh.name; root.append(sec); return;
    }
    const sec = document.createElement("div"); sec.className = "sheet-sec";
    const head = document.createElement("div"); head.className = "sheet-sec-head";
    head.innerHTML = `<b></b><span class="muted"></span><span class="spacer"></span>`;
    head.querySelector("b").textContent = sh.name;
    head.querySelector(".muted").textContent = `${list.length} class${list.length === 1 ? "" : "es"}`;
    const mkLink = (txt, fn) => { const b = document.createElement("button"); b.type = "button"; b.className = "rt"; b.textContent = txt; b.onclick = fn; head.append(b); };
    mkLink("Select all", () => { list.forEach(c => newChosen.add(pickKey(sh, c))); paintNewGrid(); });
    mkLink("Clear", () => { list.forEach(c => newChosen.delete(pickKey(sh, c))); paintNewGrid(); });
    sec.append(head);
    const grid = document.createElement("div"); grid.className = "cls-grid";
    list.forEach(c => {
      const lab = document.createElement("label"); lab.className = "cls-opt";
      const cb = document.createElement("input"); cb.type = "checkbox"; cb.checked = newChosen.has(pickKey(sh, c));
      cb.onchange = () => { cb.checked ? newChosen.add(pickKey(sh, c)) : newChosen.delete(pickKey(sh, c)); updateNewCount(); };
      const id = document.createElement("span"); id.className = "cid"; id.textContent = c.class_id;
      const nm = document.createElement("span"); nm.className = "nm"; nm.textContent = c.name;
      lab.append(cb, id, nm);
      const n = countItems(c);
      if (n) { const t = document.createElement("span"); t.className = "has n"; t.textContent = `${n} img`; lab.append(t); }
      grid.append(lab);
    });
    sec.append(grid); root.append(sec);
  });
  if (!any) root.innerHTML = `<p class="copy-hint">${q ? "No class matches your search." : "There are no classes in your sheets yet."}</p>`;
  updateNewCount();
}
function openNewSheet() {
  $("#newName").value = ""; $("#newSearch").value = ""; $("#newBring").checked = true;
  newChosen = new Set();
  paintNewGrid(); newDlg.showModal(); $("#newName").focus();
}
$("#addSheet").onclick = openNewSheet;
$("#newSearch").oninput = paintNewGrid;
$("#newNone").onclick = () => { newChosen = new Set(); paintNewGrid(); };
$("#newCancel").onclick = () => newDlg.close();
$("#newX").onclick = () => newDlg.close();
$("#newForm").onsubmit = async e => {
  e.preventDefault();
  const name = $("#newName").value.trim();
  if (!name) return toast("Enter a sheet name");
  const bring = $("#newBring").checked, picked = [];
  state.sheets.forEach(sh => sortById(sh.classes).forEach(c => { if (newChosen.has(pickKey(sh, c))) picked.push({ sh, c }); }));
  const classes = picked.map(({ sh, c }) => ({ class_id: c.class_id, name: c.name, from_sheet: bring ? sh.id : "" }));
  toast(bring && classes.length ? "Copying images and descriptions..." : "Creating sheet...", 15000);
  const s = await api("/api/sheet", jsonOpts("POST", { name, classes }));     // new sheets always start with "How to annotate" + "How NOT to annotate"; every sheet keeps its OWN instructions and class list
  newDlg.close();
  activeId = s.id; try { localStorage.setItem("ag_sheet", activeId); } catch (e) {}
  await reload();
  toast(s.classes.length ? `Sheet "${name}" created with ${s.classes.length} classes${bring ? " (images and descriptions copied)" : ""}` : `Empty sheet "${name}" created. Use "+ Add class row" to add classes`);
};

/* ---------- copy one class from another sheet ---------- */
const copyDlg = $("#copyDlg");
let copyCtx = null;   // { mode: "row" | "new", target?: class, index?: number }
function copyInfo() {
  const src = state.sheets.find(x => x.id === $("#copySheet").value);
  const c = src && src.classes.find(x => x.id === $("#copyClass").value);
  if (!c) { $("#copyInfo").textContent = "This sheet has no classes to copy."; return; }
  const n = countItems(c);
  const what = n || hasData(c) ? `${n} image${n === 1 ? "" : "s"} with all descriptions (every column)` : "no images or descriptions yet (empty class)";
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

/* ---------- columns: How to annotate / How NOT to annotate / anything the editor adds ---------- */
const colDlg = $("#colDlg");
let colCtx = null;       // { mode: "new" } or { mode: "edit", col }
/* ---------- colour palette for columns (14 ready colours + any custom colour) ---------- */
const TONE_HEX = { ok: "#059669", no: "#E11D48", info: "#2563EB", neutral: "#64748B", purple: "#7C3AED", orange: "#EA580C", teal: "#0D9488",
  amber: "#CA8A04", pink: "#DB2777", indigo: "#4F46E5", brown: "#92400E", lime: "#65A30D", cyan: "#0891B2", slate: "#0F172A" };
const TONE_NAME = { ok: "Green", no: "Red", info: "Blue", neutral: "Grey", purple: "Purple", orange: "Orange", teal: "Teal", amber: "Amber",
  pink: "Pink", indigo: "Indigo", brown: "Brown", lime: "Lime", cyan: "Cyan", slate: "Black" };
const CLASSIC = new Set(["ok", "no", "info", "neutral"]);                       // these four keep their own (light / dark aware) styles
const toneHex = t => TONE_HEX[t] || (/^#[0-9a-f]{6}$/i.test(String(t)) ? t : "#64748B");
const inkFor = hex => { const n = parseInt(hex.slice(1), 16), r = n >> 16, g = (n >> 8) & 255, b = n & 255; return 0.299 * r + 0.587 * g + 0.114 * b > 165 ? "#1f2937" : "#fff"; };
function applyTone(el, tone, prefix) {                                           // prefix: "h-" for headings, "c-" for cells
  if (CLASSIC.has(tone)) { el.className = (el.className + " " + prefix + tone).trim(); return; }
  const hex = toneHex(tone);
  el.classList.add("tone-x"); el.style.setProperty("--tc", hex); el.style.setProperty("--tc-ink", inkFor(hex));
}
let colTone = "info";
function paintSwatches() {
  const box = $("#colTone"); box.innerHTML = "";
  Object.keys(TONE_HEX).forEach(t => {
    const b = document.createElement("button"); b.type = "button"; b.className = "sw" + (colTone === t ? " on" : "");
    b.style.setProperty("--c", TONE_HEX[t]); b.title = TONE_NAME[t]; b.setAttribute("role", "radio"); b.setAttribute("aria-checked", colTone === t);
    b.onclick = () => { colTone = t; paintSwatches(); }; box.append(b);
  });
  const custom = !TONE_HEX[colTone];
  const lab = document.createElement("label"); lab.className = "sw sw-custom" + (custom ? " on" : ""); lab.title = "Pick any colour";
  lab.style.setProperty("--c", custom ? colTone : "#ffffff");
  const inp = document.createElement("input"); inp.type = "color"; inp.value = custom ? colTone : "#7c3aed";
  inp.oninput = () => { colTone = inp.value; $("#colToneName").textContent = "Custom colour " + inp.value.toUpperCase(); lab.style.setProperty("--c", inp.value); box.querySelectorAll(".sw.on").forEach(x => x.classList.remove("on")); lab.classList.add("on"); };
  lab.append(inp, Object.assign(document.createElement("span"), { textContent: custom ? "" : "+" })); box.append(lab);
  $("#colToneName").textContent = custom ? "Custom colour " + String(colTone).toUpperCase() : TONE_NAME[colTone];
}
function openColDlg(ctx) {
  colCtx = ctx; const edit = ctx.mode === "edit";
  $("#colTitle").textContent = edit ? `Edit column "${ctx.col.name}"` : "Add a column";
  $("#colOk").textContent = edit ? "Save changes" : "Add column";
  $("#colName").value = edit ? ctx.col.name : "";
  const kind = edit ? (ctx.col.kind || "full") : "full";
  colDlg.querySelectorAll('input[name=kind]').forEach(r => { r.checked = r.value === kind; r.disabled = edit; });   // the type is fixed once the column exists
  colTone = edit ? ctx.col.tone : "info"; paintSwatches();
  $("#colHint").textContent = edit
    ? "The images and descriptions in this column stay. Only the name and colour change (the type cannot be changed)."
    : "The new column appears in every class row of this sheet.";
  colDlg.showModal(); $("#colName").focus(); $("#colName").select();
}
$("#colCancel").onclick = () => colDlg.close();
$("#colX").onclick = () => colDlg.close();
$("#colForm").onsubmit = async e => {
  e.preventDefault();
  const name = $("#colName").value.trim(), tone = colTone || "neutral";
  const kind = (colDlg.querySelector("input[name=kind]:checked") || {}).value || "full";
  if (!name) return toast("Enter a column name");
  try {
    if (colCtx.mode === "edit") await api(`/api/sheet/${cur().id}/column/${colCtx.col.key}`, jsonOpts("PUT", { name, tone }));
    else await api(`/api/sheet/${cur().id}/column`, jsonOpts("POST", { name, tone, kind }));
    colDlg.close(); await reload(); toast(colCtx.mode === "edit" ? "Column updated" : `Column "${name}" added`);
  } catch (err) { /* api() shows the message */ }
};
$("#addCol").onclick = () => openColDlg({ mode: "new" });

function renderHead(sheet) {
  const cols = colsOf(sheet), heads = $("#headsRow"), letters = $("#lettersRow");
  [...heads.children].slice(3).forEach(x => x.remove());
  [...letters.children].slice(3).forEach(x => x.remove());
  cols.forEach((col, i) => {
    const th = document.createElement("th"); applyTone(th, col.tone, "h-");
    const nm = document.createElement("span"); nm.className = "hname"; nm.textContent = col.name; th.append(nm);
    if (EDITOR) {
      const ctl = document.createElement("span"); ctl.className = "col-ctl";
      const mk = (txt, title, fn, off) => { const b = document.createElement("button"); b.type = "button"; b.textContent = txt; b.title = title; b.disabled = !!off; b.onclick = fn; ctl.append(b); };
      mk("\u270E", "Rename / change colour", () => openColDlg({ mode: "edit", col }));
      const mv = async dir => { await api(`/api/sheet/${sheet.id}/column/${col.key}/move`, jsonOpts("POST", { dir })); await reload(); };
      mk("\u25C0", "Move column left", () => mv("left"), i === 0); mk("\u25B6", "Move column right", () => mv("right"), i === cols.length - 1);
      mk("\u00D7", "Delete this column and its images", async () => {
        if (!confirm(`Delete the column "${col.name}" with ALL its images and descriptions in this sheet?`)) return;
        await api(`/api/sheet/${sheet.id}/column/${col.key}`, { method: "DELETE" }); await reload();
      }, cols.length <= 1);
      th.append(ctl);
    }
    heads.append(th);
    const l = document.createElement("th"); l.textContent = String.fromCharCode(68 + i); letters.append(l);
  });
  const tbl = $("table.sheet"); if (tbl) tbl.style.minWidth = Math.max(1100, 330 + 430 * cols.length) + "px";
}
const placeholderFor = col => col.key === "do" ? "Overall: how to annotate this class" : col.key === "dont" ? "Overall: what interns must avoid" : `Overall: ${col.name}`;

function textCell(td, c, col) {
  const key = col.key + "_note", val = c[key] || "";
  if (EDITOR) {
    const ta = document.createElement("textarea"); ta.className = "note textonly"; ta.value = val; ta.placeholder = `Write the ${col.name.toLowerCase()} here`;
    ta.onchange = async () => { await api(`${cbase()}/${c.id}`, jsonOpts("PUT", { [key]: ta.value })); c[key] = ta.value; toast("Saved"); };
    td.append(ta);
  } else {
    const p = document.createElement("p"); p.className = val.trim() ? "note-read" : "note-read none"; p.textContent = val.trim() ? val : "No description"; td.append(p);
  }
}
function pulseRows() { const r = $("#rows"); r.classList.remove("anim"); void r.offsetWidth; r.classList.add("anim"); }

function render() {
  const sheet = cur(); if (!sheet) return;
  const cols = colsOf(sheet);
  renderHead(sheet);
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
      const moveRow = async dir => { await api(`${cbase()}/${c.id}/move`, jsonOpts("POST", { dir })); await reload(); };
      mk("\u2191 Move up", "", () => moveRow("up")); mk("\u2193 Move down", "", () => moveRow("down"));
      mk("Copy from sheet", "", () => openCopy({ mode: "row", target: c }));
      mk("Delete row", "danger", async () => {
        if (!confirm(`Delete class "${c.name}" and its images?`)) return;
        await api(`${cbase()}/${c.id}`, { method: "DELETE" }); await reload();
      });
      nm.append(tools);
    }
    tr.append(nm);

    cols.forEach(col => {
      if (!Array.isArray(c[col.key])) c[col.key] = [];
      const d = document.createElement("td"); applyTone(d, col.tone, "c-");
      const kind = col.kind || "full";
      if (kind === "text") textCell(d, c, col);                                           // only a description
      else imageCell(d, c, col.key, kind === "images" ? { captions: false }                // only images
        : { captions: true, noteKey: col.key + "_note", placeholder: placeholderFor(col) });  // images + descriptions + overall
      tr.append(d);
    });
    body.append(tr);
  });
  if (!sheet.classes.length) {
    const tr = document.createElement("tr"), td = document.createElement("td");
    td.colSpan = 3 + cols.length; td.className = "empty-sheet";
    td.textContent = EDITOR ? 'This sheet has no classes yet. Use "+ Add class row at the end" or "+ Add class from another sheet" below.' : "This sheet has no classes yet.";
    tr.append(td); body.append(tr);
  }
  $("#count").textContent = `${shown} of ${sheet.classes.length} classes`;
  $("#sheetSub").textContent = `Sheet: ${sheet.name}`;
}

async function reload() {
  state = await api("/api/data");
  if (!state.sheets.find(s => s.id === activeId)) activeId = state.sheets[0].id;
  renderTabs(); render();
  refreshHistory();
}

/* ---------- undo / redo (editor) ---------- */
async function refreshHistory() {
  const u = $("#undoBtn"), r = $("#redoBtn"); if (!u || !r) return;
  try {
    const h = await fetch(API_PREFIX + "/api/history").then(x => x.json());
    u.disabled = !h.undo; r.disabled = !h.redo;
    u.title = h.undo ? `Undo: ${h.undo_label}  (Ctrl+Z)` : "Nothing to undo";
    r.title = h.redo ? `Redo: ${h.redo_label}  (Ctrl+Y)` : "Nothing to redo";
  } catch (e) { /* not critical */ }
}
async function stepHistory(kind) {
  const btn = $(kind === "undo" ? "#undoBtn" : "#redoBtn"); if (!btn || btn.disabled) return;
  try {
    const r = await api(`/api/${kind}`, { method: "POST" });
    await reload();
    toast(`${kind === "undo" ? "Undone" : "Redone"}: ${r.label}`);
  } catch (e) { /* api() already showed the reason */ }
}
if (EDITOR) {
  $("#undoBtn").onclick = () => stepHistory("undo");
  $("#redoBtn").onclick = () => stepHistory("redo");
  document.addEventListener("keydown", e => {
    if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
    const t = e.target, typing = t && (/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) || t.isContentEditable);
    if (typing || document.querySelector("dialog[open]")) return;      // keep the normal text undo inside boxes
    const k = e.key.toLowerCase();
    if (k === "z" && !e.shiftKey) { e.preventDefault(); stepHistory("undo"); }
    else if (k === "y" || (k === "z" && e.shiftKey)) { e.preventDefault(); stepHistory("redo"); }
  });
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

/* ---------- Classes of this sheet + folders (same simple layout as Instructions) ---------- */
const clDlg = $("#classesDlg");
function parseClasses(text) {            // same rules as the server and the script: "0 person", "0: person", "0,person" or just "person"
  const out = []; let nxt = 0;
  String(text || "").split(/\r?\n/).forEach(raw => {
    const line = raw.trim(); if (!line || line.startsWith("#")) return;
    const m = line.match(/^(\d+)\s*(?:[:,;\t\-=]|\s)\s*(\S.*?)\s*$/);
    if (m) { out.push([String(parseInt(m[1], 10)), m[2]]); nxt = parseInt(m[1], 10) + 1; } else { out.push([String(nxt), line]); nxt++; }
  });
  return out;
}
const generatedClasses = sh => sortById(sh.classes).map(c => `${c.class_id} ${c.name}`).join("\n");
const effectiveClasses = sh => ((sh.classes_txt || "").trim() ? sh.classes_txt : generatedClasses(sh));      // each sheet has its OWN list
const fmtSize = n => (n < 1024 ? `${n} B` : n < 1048576 ? `${Math.round(n / 1024)} KB` : `${(n / 1048576).toFixed(1)} MB`);
function setClEditing(on) { clDlg.classList.toggle("editing", on); $("#clEditBtn").textContent = on ? "Save" : "Edit"; }

function paintClassList() {
  const sh = cur(), list = parseClasses(effectiveClasses(sh)), box = $("#clBody"); box.innerHTML = "";
  if (!list.length) { const p = document.createElement("p"); p.className = "cl-empty"; p.textContent = EDITOR ? 'No classes yet. Press "Edit" to paste the client\'s class list.' : "No classes have been added to this sheet yet."; box.append(p); }
  else {
    const ul = document.createElement("ul"); ul.className = "cl-list";
    list.forEach(([id, name]) => { const li = document.createElement("li"); const b = document.createElement("b"); b.textContent = id; li.append(b, " " + name); ul.append(li); });
    box.append(ul);
  }
  $("#clDl").href = `${API_PREFIX}/api/sheet/${sh.id}/classes.txt`;
  $("#clImport").hidden = !(sh.classes_txt || "").trim();
}
function folderCard(o) {
  const el = document.createElement("div"); el.className = "folder";
  el.innerHTML = '<div class="folder-ico" aria-hidden="true">&#128193;</div><div class="folder-main"><div class="folder-name"></div><div class="folder-desc"></div><div class="folder-meta"></div></div><div class="folder-act"></div>';
  el.querySelector(".folder-name").textContent = o.name;
  const d = el.querySelector(".folder-desc"); d.textContent = o.description || (EDITOR ? "No description yet. Press Edit to say what this folder is." : ""); if (!o.description) d.classList.add("none");
  el.querySelector(".folder-meta").textContent = o.meta;
  const act = el.querySelector(".folder-act");
  const dl = document.createElement("a"); dl.className = "btn solid sm"; dl.href = o.href; dl.download = ""; dl.textContent = "\u21E9 Download"; act.append(dl);
  if (EDITOR && o.f) {
    const mk = (txt, cls, fn) => { const b = document.createElement("button"); b.type = "button"; b.className = "btn ghost sm " + cls; b.textContent = txt; b.onclick = fn; act.append(b); };
    mk("Edit", "", () => openFolderDlg(o.f));
    mk("Delete", "danger", async () => {
      if (!confirm(`Delete the folder "${o.f.name}"?`)) return;
      await api(`/api/sheet/${cur().id}/folders/${o.f.id}`, { method: "DELETE" }); await reload(); paintFolders(); toast("Folder deleted");
    });
  }
  return el;
}
function paintFolders() {
  const sh = cur(), box = $("#clFolders"); box.innerHTML = "";
  box.append(folderCard({ name: "Auto-annotation script", description: "Draws first-pass boxes on your images using this sheet's class list. Unzip it, open the folder in VS Code and press F5, then check and fix every box.",
    meta: "Python script \u00B7 includes this sheet's classes.txt", href: `${API_PREFIX}/api/sheet/${sh.id}/auto-annotate.zip` }));
  (sh.folders || []).forEach(f => box.append(folderCard({ name: f.name, description: f.description, f,
    meta: `${f.files} file${f.files === 1 ? "" : "s"} \u00B7 ${fmtSize(f.size)} \u00B7 added ${f.added}`, href: `${API_PREFIX}/api/sheet/${sh.id}/folders/${f.id}/download` })));
}
function fillClasses() { $("#clTitle").textContent = `Classes · ${cur().name}`; paintClassList(); paintFolders(); setClEditing(false); }
$("#classesBtn").onclick = () => { fillClasses(); clDlg.showModal(); };
$("#clEditBtn").onclick = async () => {
  if (!clDlg.classList.contains("editing")) { $("#clEdit").value = effectiveClasses(cur()); setClEditing(true); $("#clEdit").focus(); return; }
  await api(`/api/sheet/${cur().id}/classes-txt`, jsonOpts("PUT", { text: $("#clEdit").value }));
  await reload(); fillClasses(); toast("Class list saved for this sheet");
};
$("#clClose").onclick = () => clDlg.close(); $("#clX").onclick = () => clDlg.close();
clDlg.addEventListener("click", e => { if (e.target === clDlg) clDlg.close(); });
clDlg.addEventListener("close", () => setClEditing(false));
$("#clCopy").onclick = async () => {
  try { await navigator.clipboard.writeText(effectiveClasses(cur())); } catch (e) { const t = document.createElement("textarea"); t.value = effectiveClasses(cur()); document.body.append(t); t.select(); document.execCommand("copy"); t.remove(); }
  toast("Class list copied");
};
$("#clFile").onchange = async e => {
  const f = e.target.files[0]; e.target.value = ""; if (!f) return;
  if (f.size > 2e5) return toast("That file is too big for a class list");
  $("#clEdit").value = (await f.text()).replace(/^\uFEFF/, ""); setClEditing(true);
  toast(`Loaded ${parseClasses($("#clEdit").value).length} classes from ${f.name}. Press "Save" to keep them`, 6000);
};
$("#clImport").onclick = async () => {
  const n = parseClasses(cur().classes_txt).length;
  if (!n || !confirm(`Create class rows from the ${n} classes in the list? Classes whose ID is already in this sheet are left as they are.`)) return;
  const r = await api(`/api/sheet/${cur().id}/classes-txt/import`, jsonOpts("POST", {}));
  await reload(); fillClasses(); toast(`${r.added} class row${r.added === 1 ? "" : "s"} added` + (r.skipped_count ? `, ${r.skipped_count} already existed` : ""), 5000);
};

/* ---------- add / edit a folder ---------- */
const fdDlg = $("#folderDlg");
let fdCtx = null, fdFiles = [];
function openFolderDlg(f) {
  fdCtx = f || null; fdFiles = [];
  $("#fdTitle").textContent = f ? "Edit folder" : "Add folder"; $("#fdOk").textContent = f ? "Save changes" : "Add folder";
  $("#fdName").value = f ? f.name : ""; $("#fdDesc").value = f ? f.description : "";
  $("#fdPickBox").hidden = !!f; $("#fdPicked").textContent = "Nothing chosen yet.";
  fdDlg.showModal(); $("#fdName").focus();
}
function pickedFiles(files, label) {
  fdFiles = [...files];
  const total = fdFiles.reduce((n, f) => n + f.size, 0);
  $("#fdPicked").textContent = `${fdFiles.length} file${fdFiles.length === 1 ? "" : "s"} \u00B7 ${fmtSize(total)} \u2014 ${label}`;
  if (!$("#fdName").value.trim()) $("#fdName").value = label;
}
$("#addFolder").onclick = () => openFolderDlg(null);
$("#fdPickDirBtn").onclick = () => { $("#fdPickDir").value = ""; $("#fdPickDir").click(); };
$("#fdPickZipBtn").onclick = () => { $("#fdPickZip").value = ""; $("#fdPickZip").click(); };
$("#fdPickDir").onchange = e => { const fs = [...e.target.files]; if (fs.length) pickedFiles(fs, (fs[0].webkitRelativePath || "").split("/")[0] || "folder"); };
$("#fdPickZip").onchange = e => { const f = e.target.files[0]; if (f) pickedFiles([f], f.name.replace(/\.zip$/i, "")); };
$("#fdCancel").onclick = () => fdDlg.close(); $("#fdX").onclick = () => fdDlg.close();
$("#folderForm").onsubmit = async e => {
  e.preventDefault();
  const name = $("#fdName").value.trim(), description = $("#fdDesc").value.trim();
  if (!name) return toast("Give the folder a name");
  try {
    if (fdCtx) await api(`/api/sheet/${cur().id}/folders/${fdCtx.id}`, jsonOpts("PUT", { name, description }));
    else {
      if (!fdFiles.length) return toast("Choose a folder or a .zip file");
      if (fdFiles.reduce((n, f) => n + f.size, 0) > 50 * 1048576) return toast("That folder is larger than 50 MB");
      const fd = new FormData(); fd.append("name", name); fd.append("description", description);
      fdFiles.forEach(f => fd.append("file", f, f.webkitRelativePath || f.name));
      toast("Uploading the folder...", 30000);
      await api(`/api/sheet/${cur().id}/folders`, { method: "POST", body: fd });
    }
    fdDlg.close(); await reload(); paintFolders(); toast(fdCtx ? "Folder updated" : `Folder "${name}" added`);
  } catch (err) { /* api() shows the message */ }
};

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
if (window.Customizer) Customizer.init({
  canEdit: !!EDITOR, title: "Customize this screen",
  load: () => api("/api/ui"), save: c => api("/api/ui", jsonOpts("PUT", c)),
});
const wel = $("#welcome");
if (wel) {
  let seen = false; try { seen = localStorage.getItem("ag_welcome") === "1"; } catch (e) {}
  wel.hidden = seen;
  $("#welcomeX").onclick = () => { wel.hidden = true; try { localStorage.setItem("ag_welcome", "1"); } catch (e) {} };
}

reload();
