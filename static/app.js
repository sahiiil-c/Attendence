const $ = s => document.querySelector(s);
const MONTHS = ["January","February","March","April","May","June","July","August","September","October","November","December"];
const now = new Date();
const initialPeriod = now.getDate() >= 16 ? new Date(now.getFullYear(), now.getMonth() + 1, 1) : new Date(now.getFullYear(), now.getMonth(), 1);
const S = {view: "intern", tab: "sheet", year: initialPeriod.getFullYear(), month: initialPeriod.getMonth() + 1, internIn: false, adminIn: false, scope: "live"};
const todayStr = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };

/* ---------- standard date format: DD/MM/YYYY everywhere on screen; ISO (YYYY-MM-DD) only inside the API ---------- */
const p2 = n => String(n).padStart(2, "0");
const dmyOf = dt => `${p2(dt.getDate())}/${p2(dt.getMonth() + 1)}/${dt.getFullYear()}`;
const toDMY = iso => { const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || ""); return m ? `${m[3]}/${m[2]}/${m[1]}` : (iso || ""); };
function toISO(dmy) {   // "05/01/2026" (also 5/1/2026, 05-01-2026) -> "2026-01-05"; "" if not a real date
  const v = String(dmy || "").trim(); if (/^\d{4}-\d{2}-\d{2}$/.test(v)) return v;
  const m = /^(\d{1,2})[\/.-](\d{1,2})[\/.-](\d{4})$/.exec(v); if (!m) return "";
  const d = +m[1], mo = +m[2], y = +m[3], dt = new Date(y, mo - 1, d);
  return dt.getFullYear() === y && dt.getMonth() === mo - 1 && dt.getDate() === d ? `${y}-${p2(mo)}-${p2(d)}` : "";
}
const todayDMY = () => toDMY(todayStr());
function isoField(sel, label, required = true) {   // read a DD/MM/YYYY field as ISO, with a clear message if it is wrong
  const el = typeof sel === "string" ? $(sel) : sel, v = el.value.trim();
  if (!v) { if (required) throw new Error(`${label} is required (DD/MM/YYYY)`); return ""; }
  const iso = toISO(v); if (!iso) throw new Error(`${label} must be a valid date in DD/MM/YYYY format`);
  return iso;
}
function setDMY(el, isoOrDmy) { el.value = toDMY(isoOrDmy); el.classList.remove("bad"); }
/* Turn every input.dmy into a DD/MM/YYYY text field with a calendar button (the browser's own date input
   shows the computer's locale format, so it is only used as a hidden picker). */
function enhanceDates(root = document) {
  root.querySelectorAll("input.dmy:not([data-dmy])").forEach(inp => {
    inp.dataset.dmy = 1; inp.type = "text"; inp.placeholder = "DD/MM/YYYY"; inp.maxLength = 10; inp.inputMode = "numeric"; inp.autocomplete = "off";
    const wrap = document.createElement("span"); wrap.className = "dmy-wrap"; inp.replaceWith(wrap); wrap.append(inp);
    const pick = document.createElement("input"); pick.type = "date"; pick.className = "dmy-pick"; pick.tabIndex = -1; pick.setAttribute("aria-hidden", "true");
    const btn = document.createElement("button"); btn.type = "button"; btn.className = "dmy-btn"; btn.title = "Pick a date"; btn.innerHTML = "&#128197;";
    wrap.append(btn, pick);
    btn.onclick = () => { pick.value = toISO(inp.value) || ""; try { pick.showPicker(); } catch (e) { pick.focus(); pick.click(); } };
    pick.addEventListener("change", () => { if (pick.value) { setDMY(inp, pick.value); inp.dispatchEvent(new Event("change", {bubbles: true})); } });
    inp.addEventListener("input", e => {   // auto-insert the slashes while typing digits
      if (!e.inputType || !e.inputType.startsWith("insert")) return;
      const dg = inp.value.replace(/\D/g, "").slice(0, 8);
      if (/^\d{1,2}\/\d{1,2}\/\d{0,4}$/.test(inp.value)) return;
      inp.value = dg.length > 4 ? `${dg.slice(0, 2)}/${dg.slice(2, 4)}/${dg.slice(4)}` : dg.length > 2 ? `${dg.slice(0, 2)}/${dg.slice(2)}` : dg;
    });
    inp.addEventListener("blur", () => { const iso = toISO(inp.value); if (iso) inp.value = toDMY(iso); inp.classList.toggle("bad", !!inp.value.trim() && !iso); });
  });
}
function jumpToPeriod(ds) {   // payroll sheets are keyed by their ending month: 16 Oct belongs to Nov
  const dt = new Date(ds + "T00:00:00"), key = dt.getDate() >= 16 ? new Date(dt.getFullYear(), dt.getMonth() + 1, 1) : new Date(dt.getFullYear(), dt.getMonth(), 1);
  S.year = key.getFullYear(); S.month = key.getMonth() + 1;
}
const esc = t => String(t ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const dayName = (ds, c) => ["Sun","Mon","Tue","Wed","Thu","Fri","Sat"][new Date(ds + "T00:00:00").getDay()];
const periodLabel = (year, month) => { const end = new Date(year, month - 1, 15); const start = new Date(year, month - 2, 16); return `${dmyOf(start)} – ${dmyOf(end)}`; };
const colLetter = n => { let s = ""; n++; while (n > 0) { s = String.fromCharCode(65 + (n - 1) % 26) + s; n = Math.floor((n - 1) / 26); } return s; };
const hm = m => m == null ? "" : `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`;
const statCls = s => /Uncovered/.test(s) ? "stat-short" : /Excess|covered/.test(s) ? "stat-ex" : "";

async function api(url, method = "GET", body) {
  const r = await fetch(url, {method, headers: {"Content-Type": "application/json"}, body: body ? JSON.stringify(body) : undefined});
  let d = {}; try { d = await r.json(); } catch (e) {}
  if (!r.ok) throw new Error(d.error || "Request failed");
  return d;
}
function say(el, text, ok) { el.textContent = text; el.className = "msg " + (ok ? "ok" : "bad"); }

/* ---------- view switching: every switch logs both sides out, so credentials are asked again ---------- */
async function setView(v) {
  await api("/attendance/api/admin/logout", "POST").catch(() => {});   // one after the other: both change the same login cookie
  await api("/attendance/api/intern/logout", "POST").catch(() => {});
  paintView(v);
}
function paintView(v) {
  S.view = v; S.internIn = S.adminIn = false; if ($("#tab-work")) $("#tab-work").innerHTML = "";   // log the Work Report out too
  $("#btn-intern").classList.toggle("active", v === "intern"); $("#btn-admin").classList.toggle("active", v === "admin");
  $("#view-intern").hidden = v !== "intern"; $("#view-admin").hidden = v !== "admin";
  $("#i-login").hidden = false; $("#i-panel").hidden = true; $("#admin-login").hidden = false; $("#admin-panel").hidden = true;
  ["#i-pass", "#a-pass", "#i-code", "#a-user"].forEach(s => $(s).value = "");
  $("#i-lmsg").textContent = $("#a-msg").textContent = "";
  $("#st-left").textContent = v === "intern" ? "Intern login required" : "Admin login required"; $("#st-mid").textContent = "";
  renderBottom();
}
$("#btn-intern").onclick = () => { if (S.view !== "intern") setView("intern"); };
$("#btn-admin").onclick = () => { if (S.view !== "admin") setView("admin"); };

function renderBottom() {
  $("#sheettabs").innerHTML = MONTHS.map((m, i) => `<button class="stab ${i + 1 === S.month ? "active" : ""}" data-m="${i + 1}" title="Payroll period ${periodLabel(S.year, i + 1)}">${m}<small style="display:block;font-size:10px">${periodLabel(S.year, i + 1)}</small></button>`).join("");
  document.querySelectorAll(".stab").forEach(b => b.onclick = () => { S.month = +b.dataset.m; refresh(); });
  const sel = $("#st-year");
  if (!sel.options.length) {
    for (let y = now.getFullYear() - 3; y <= now.getFullYear() + 2; y++) sel.add(new Option(y, y));
    sel.onchange = () => { S.year = +sel.value; refresh(); };
  }
  sel.value = S.year;
}
function refresh() {
  if (S.view === "intern" && S.internIn) loadInternSheet();
  else if (S.view === "admin" && S.adminIn && S.tab === "sheet") loadSheet();
  else renderBottom();
}

/* ---------- INTERN ---------- */
setInterval(() => $("#clock").textContent = new Date().toLocaleTimeString(), 1000);
function openIntern(d) {
  S.internIn = true; $("#i-pass").value = ""; $("#i-login").hidden = true; $("#i-panel").hidden = false;
  $("#i-welcome").textContent = `${d.name} (${d.code})`; loadInternSheet();
}
$("#i-loginbtn").onclick = async () => {
  try {
    const d = await api("/attendance/api/intern/login", "POST", {code: $("#i-code").value, password: $("#i-pass").value});
    openIntern(d);
  } catch (e) { say($("#i-lmsg"), e.message, false); }
};
$("#i-pass").onkeydown = e => { if (e.key === "Enter") $("#i-loginbtn").click(); };
$("#i-logout").onclick = () => setView("intern");

/* ---------- HOLIDAYS ---------- */
async function loadHolidays() {
  try {
    const l = await api("/attendance/api/admin/holidays");
    let h = `<tr><th class="rn">1</th><th>Date</th><th>Day</th><th>Holiday name</th><th>Action</th></tr>`;
    l.forEach((x, i) => h += `<tr><td class="rn">${i + 2}</td><td>${esc(toDMY(x.date))}</td><td>${dayName(x.date)}</td><td class="left">${esc(x.name)}</td><td><button class="btn small" data-d="${esc(x.date)}">Remove</button></td></tr>`);
    if (!l.length) h += `<tr><td class="rn">2</td><td colspan="4" class="left">No festival holidays yet (Sundays are automatic).</td></tr>`;
    $("#hol-grid").innerHTML = h;
    $("#hol-grid").onclick = async e => {
      const d = e.target.dataset.d;
      if (!d || !confirm("Remove holiday on " + toDMY(d) + "?")) return;
      try { await api("/attendance/api/admin/holidays/" + encodeURIComponent(d), "DELETE"); await loadHolidays(); }
      catch (err) { say($("#h-msg"), err.message, false); }
    };
  } catch (err) {
    $("#hol-grid").innerHTML = `<tr><td class="left">Could not load holidays: ${esc(err.message)}. Please log in as admin and try again.</td></tr>`;
    say($("#h-msg"), "Could not load holidays: " + err.message, false);
  }
}
$("#h-add").onclick = async () => {
  try { await api("/attendance/api/admin/holidays", "POST", {date: isoField("#h-date", "Holiday date"), name: $("#h-name").value}); say($("#h-msg"), "Holiday marked", true); $("#h-name").value = ""; await loadHolidays(); }
  catch (e) { say($("#h-msg"), e.message, false); }
};

async function punch(action) {
  try { const d = await api("/attendance/api/punch", "POST", {action}); $("#p-msg").textContent = d.message; $("#p-msg").className = "ok"; loadInternSheet(); }
  catch (e) { $("#p-msg").textContent = e.message; $("#p-msg").className = "bad"; }
}
$("#p-in").onclick = () => punch("in"); $("#p-out").onclick = () => punch("out");

/* Column G: was the work report filled on a day the intern worked? */
function fillCell(c) {
  if (c.fill === "missing") return `<td class="c-MISSING">Data not filled</td>`;
  if (c.fill === "filled") return `<td class="c-FILLED">Filled${c.annotations != null ? ` (count: ${c.annotations})` : ""}</td>`;
  return `<td></td>`;
}
function paintTerm(t) {   // internship dates beside the Work Report button
  if (!$("#i-term")) return;
  $("#i-term").hidden = !t; if (!t) return;
  $("#i-term").innerHTML = [["Start date", toDMY(t.start)], ["End date", toDMY(t.end) || "-"], ["Remaining", t.remaining || "-"]].map(([k, v]) => `<span>${k}: <b>${esc(v)}</b></span>`).join("");
}
document.addEventListener("wr:closed", () => { if (S.internIn) loadInternSheet(); });

async function loadInternSheet() {
  let d;
  try { d = await api(`/attendance/api/intern/sheet?year=${S.year}&month=${S.month}`); }
  catch (e) { $("#p-msg").textContent = `Could not load attendance sheet: ${e.message}`; $("#p-msg").className = "bad"; return; }
  let h = `<tr><th class="rn"></th>` + "ABCDEFG".split("").map(l => `<th>${l}</th>`).join("") + `</tr>`;
  h += `<tr><th class="rn h2">1</th>` + ["Date","Day","Punch In","Punch Out","Hours Worked","Status","Data Fill"].map(t => `<th class="h2">${t}</th>`).join("") + `</tr>`;
  let r = 2;
  d.cells.forEach(c => {
    const lbl = {P: "Present", H: "Half Day", A: "Absent", AX: "Absent (excess applied)", OT: "Over Time - OT (+1 excess)", HOT: "Halfday Over Time - HOT (+0.5 excess)", HOL: "Holiday" + (c.holiday ? " - " + c.holiday : ""), IN: "Punched In"}[c.s] || "";
    h += `<tr><td class="rn">${r++}</td><td>${toDMY(c.date)}</td><td>${dayName(c.date)}</td>
      <td>${c.in ? c.in + (c.admin ? " *" : "") : ""}</td><td>${c.out || ""}</td><td>${hm(c.mins)}</td><td class="${c.s ? "c-" + c.s : ""}">${lbl}${c.s === "A" && d.stats.available >= 1 ? ` <button class="btn small use" data-d="${c.date}">Use excess</button>` : ""}</td>${fillCell(c)}</tr>`;
  });
  paintTerm(d.internship);
  const s = d.stats, t = d.totals, row = (a, b, cls = "") => `<tr><td class="rn">${r++}</td><td colspan="6" class="sumlbl">${a}</td><td class="sumval ${cls}">${b}</td></tr>`;
  h += `<tr class="sumhead"><td class="rn" style="background:#217346"></td><td colspan="7">SUMMARY - ${MONTHS[S.month - 1]} ${S.year} (${periodLabel(S.year, S.month)})</td></tr>`;
  h += row("Total Present Days (normal days)", t.P) + row("Half Days", t.H) + row("Absent Days", t.A + t.AX) + row("Holidays (Sundays + festivals)", t.HOL + t.OT + t.HOT);
  h += row("Worked on holidays - excess present earned this month", s.earned) + row("Excess brought forward from earlier months", s.carry_in);
  h += row("Excess applied to absent days this month", s.used) + row("Uncovered absent days", s.uncovered) + row("Final Present Count (normal days + applied excess)", s.final);
  h += row("Excess balance at end of this month", s.balance) + row("Excess available to use now", s.available) + row("Status", esc(s.status), statCls(s.status));
  $("#i-grid").innerHTML = h;
  $("#i-grid").onclick = async e => {
    const ds = e.target.dataset.d; if (!e.target.classList.contains("use")) return;
    if (!confirm("Use 1 day of your excess present to cover absent day " + toDMY(ds) + "? This cannot be undone by you.")) return;
    try { const r = await api("/attendance/api/intern/apply", "POST", {date: ds}); $("#p-msg").textContent = r.message; $("#p-msg").className = "ok"; }
    catch (er) { $("#p-msg").textContent = er.message; $("#p-msg").className = "bad"; }
    loadInternSheet();
  };
  $("#st-left").textContent = `Intern View - ${d.name}`;
  $("#st-mid").textContent = `Payroll ${periodLabel(S.year, S.month)}  |  Present: ${t.P}  Half: ${t.H}  Absent: ${t.A + t.AX}  Holidays: ${t.HOL + t.OT + t.HOT}  OT: ${t.OT}  HOT: ${t.HOT}  |  ${s.status}`;
  renderBottom();
}

/* ---------- ADMIN ---------- */
function openAdmin() { S.adminIn = true; $("#a-pass").value = ""; $("#admin-login").hidden = true; $("#admin-panel").hidden = false; showTab("sheet"); }
$("#a-login").onclick = async () => {
  try {
    await api("/attendance/api/admin/login", "POST", {username: $("#a-user").value, password: $("#a-pass").value});
    openAdmin();
  } catch (e) { say($("#a-msg"), e.message, false); }
};
$("#a-pass").onkeydown = e => { if (e.key === "Enter") $("#a-login").click(); };
$("#a-logout").onclick = () => setView("admin");
document.querySelectorAll(".rtab").forEach(b => b.onclick = () => showTab(b.dataset.tab));
function showTab(t) {
  S.tab = t;
  document.querySelectorAll(".rtab").forEach(b => b.classList.toggle("active", b.dataset.tab === t));
  ["sheet", "holidays", "interns", "work"].forEach(x => { const el = $("#tab-" + x); if (el) el.hidden = x !== t; });
  if (t === "sheet") { loadSheet(); fillMarkList(); return; }
  if (t === "work") {   // the Work Report opens inside this page
    if (!$("#wr-frame")) $("#tab-work").innerHTML = `<iframe id="wr-frame" title="Work Report" src="/attendance/work-report/admin?embed=1"></iframe>`;
    $("#st-left").textContent = "Admin View - Work Report"; $("#st-mid").textContent = ""; renderBottom(); return;
  }
  if (t === "interns") loadInterns(); else loadHolidays();
  $("#st-left").textContent = "Admin View - " + (t === "interns" ? "Interns" : "Holidays"); $("#st-mid").textContent = ""; renderBottom();
}

async function loadSheet() {
  let d;
  try { d = await api(`/attendance/api/admin/sheet?year=${S.year}&month=${S.month}&scope=${S.scope}`); }
  catch (e) { say($("#a-msg"), `Could not load attendance sheet: ${e.message}`, false); return; }
  const nd = d.days.length;
  let h = `<tr><th class="rn"></th>`; for (let i = 0; i < nd + 11; i++) h += `<th class="${i === 0 ? "stk1" : i === 1 ? "stk2" : ""}">${colLetter(i)}</th>`;
  h += `</tr><tr><th class="rn h2">1</th><th class="h2 stk1">Intern ID</th><th class="h2 stk2">Intern Name</th>`;
  d.days.forEach(x => { const dt = new Date(x.date + "T00:00:00"); h += `<th class="h2 ${x.holiday ? "hol" : ""}" title="${esc(toDMY(x.date) + (x.holiday ? " - " + x.holiday : ""))}">${dt.getDate()}<br><small>${["Sun","Mon","Tue","Wed","Thu","Fri","Sat"][dt.getDay()]}</small><small style="display:block">${toDMY(x.date)}</small></th>`; });
  ["Present","Half","Absent","Holidays","Holiday Work (+)","Excess Applied","Final Present","Excess Balance","Status"].forEach(t => h += `<th class="h2">${t}</th>`);
  h += `</tr>`;
  const T = {P: 0, H: 0, A: 0};
  d.rows.forEach((r, ri) => {
    h += `<tr><td class="rn">${ri + 2}</td><td class="stk1">${esc(r.code)}</td><td class="left stk2" title="${esc(r.name)}">${esc(r.name)}${r.left ? ' <small style="color:#9c0006">(removed)</small>' : ""}</td>`;
    r.cells.forEach(c => {
      const body = c.s ? `<b>${c.s}${c.forced ? "*" : ""}</b>` + (c.in || c.out ? `<div class="tm">${c.in || "--"}<br>${c.out || "--"}</div>` : "") : "";
      h += `<td class="dc ${c.s ? "c-" + c.s : ""}" data-i="${r.id}" data-n="${esc(r.code + " - " + r.name)}" data-d="${c.date}" data-in="${c.in || ""}" data-out="${c.out || ""}" data-s="${c.s}" data-f="${c.forced ? 1 : 0}" title="${toDMY(c.date)}${c.in || c.out ? ` | ${c.in || "--"} - ${c.out || "no punch-out"}${c.mins != null ? " (" + hm(c.mins) + ")" : ""}` : ""}">${body}</td>`;
    });
    const t = r.totals, s = r.stats;
    h += `<td>${t.P}</td><td>${t.H}</td><td>${t.A + t.AX}</td><td>${t.HOL + t.OT + t.HOT}</td><td>${s.earned}</td><td>${s.used}</td><td><b>${s.final}</b></td><td>${s.balance}</td><td class="left ${statCls(s.status)}">${esc(s.status)}</td></tr>`;
    T.P += t.P; T.H += t.H; T.A += t.A + t.AX;
  });
  if (!d.rows.length) h += `<tr><td class="rn">2</td><td colspan="${nd + 10}" class="left">No ${S.scope === "left" ? "removed" : S.scope === "all" ? "" : "live"} intern has punched in or out during this payroll period.</td></tr>`;
  $("#sheet-grid").innerHTML = h;
  pinColumns($("#sheet-grid"));
  $("#sheet-grid").onclick = e => {   // click a day cell -> load it into the override form
    const td = e.target.closest("td.dc"); if (!td) return;
    document.querySelectorAll("td.sel").forEach(x => x.classList.remove("sel")); td.classList.add("sel");
    ["#o-intern", "#x-intern"].forEach(sel => {   // a removed intern is not in the live list: add them so the admin can still correct their days
      if (![...$(sel).options].some(o => o.value === td.dataset.i)) $(sel).add(new Option(td.dataset.n, td.dataset.i));
      $(sel).value = td.dataset.i;
    });
    setDMY($("#o-date"), td.dataset.d); setDMY($("#x-date"), td.dataset.d);
    $("#o-in").value = td.dataset.in; $("#o-out").value = td.dataset.out;
    // Preselect a status only when the admin forced it; automatic statuses (incl. OT/HOT from punch times)
    // stay on "Auto" so that editing the times recalculates them. The admin can still pick any status.
    $("#o-status").value = td.dataset.f === "1" ? (({AX: "A"})[td.dataset.s] || td.dataset.s) : "";
  };
  $("#st-left").textContent = "Admin View - Attendance Sheet";
  $("#st-mid").textContent = `Payroll ${periodLabel(S.year, S.month)}  |  Interns: ${d.rows.length}  |  Present: ${T.P}  Half: ${T.H}  Absent: ${T.A}`;
  renderBottom();
}
async function fillMarkList() {
  try {
    const l = await api("/attendance/api/admin/interns");
    $("#x-intern").innerHTML = $("#o-intern").innerHTML = l.map(i => `<option value="${i.id}">${esc(i.code)} - ${esc(i.name)}</option>`).join("") || `<option value="">No interns</option>`;
    if (!$("#o-date").value) setDMY($("#o-date"), todayStr());
  } catch (e) { say($("#o-msg"), `Could not load intern list: ${e.message}`, false); }
}
$("#o-save").onclick = async () => {
  try {
    const ds = isoField("#o-date", "Date");
    const d = await api("/attendance/api/admin/attendance-edit", "POST", {intern_id: +$("#o-intern").value, date: ds, in: $("#o-in").value, out: $("#o-out").value, status: $("#o-status").value, reason: $("#o-note").value});
    say($("#o-msg"), d.message, true); $("#o-in").value = $("#o-out").value = ""; jumpToPeriod(ds); await loadSheet();
  } catch (e) { say($("#o-msg"), e.message, false); }
};
async function excessAction(action) {
  try {
    const ds = isoField("#x-date", "Date");
    const d = await api("/attendance/api/admin/apply", "POST", {intern_id: +$("#x-intern").value, date: ds, action});
    say($("#x-msg"), d.message, true); jumpToPeriod(ds);
    loadSheet();
  } catch (e) { say($("#x-msg"), e.message, false); }
}
$("#x-apply").onclick = () => excessAction("apply"); $("#x-undo").onclick = () => excessAction("undo");
$("#x-csv").onclick = () => location.href = `/attendance/api/admin/export?fmt=csv&scope=${S.scope}&year=${S.year}&month=${S.month}`;
$("#x-hrcsv").onclick = () => $("#hr-modal").hidden = false;
$("#hr-close").onclick = () => $("#hr-modal").hidden = true;
$("#hr-modal").onclick = e => { if (e.target.id === "hr-modal") $("#hr-modal").hidden = true; };
document.querySelectorAll("#hr-modal [data-hrscope]").forEach(b => b.onclick = () => { $("#hr-modal").hidden = true; location.href = `/attendance/api/admin/export?fmt=xlsx&view=hr&scope=${b.dataset.hrscope}&year=${S.year}&month=${S.month}`; });
$("#f-scope").onchange = () => { S.scope = $("#f-scope").value; loadSheet(); };
$("#x-xlsx").onclick = () => location.href = `/attendance/api/admin/export?fmt=xlsx&scope=${S.scope}&year=${S.year}`;

/* ---------- CLEAR STATUS OVERRIDE ---------- */
$("#o-clear").onclick = async () => {
  try {
    const ds = isoField("#o-date", "Date");
    const d = await api("/attendance/api/admin/override/clear", "POST", {intern_id: +$("#o-intern").value, date: ds});
    say($("#o-msg"), d.message, true); jumpToPeriod(ds); await loadSheet();
  } catch (e) { say($("#o-msg"), e.message, false); }
};


/* ---------- TOTAL INTERNS (live + left) ---------- */
$("#t-btn").onclick = async () => {
  try {
    const d = await api("/attendance/api/admin/interns/summary");
    $("#t-all").textContent = `(${d.all})`; $("#t-active").textContent = `(${d.active})`; $("#t-left").textContent = `(${d.left})`;
    $("#t-modal").hidden = false;
  } catch (e) { alert("Could not load intern totals: " + e.message); }
};
$("#t-close").onclick = () => $("#t-modal").hidden = true;
$("#t-modal").onclick = e => { if (e.target.id === "t-modal") $("#t-modal").hidden = true; };
document.querySelectorAll("#t-modal [data-scope]").forEach(b => b.onclick = () => location.href = `/attendance/api/admin/interns/export?scope=${b.dataset.scope}`);

/* ---------- INTERNS ---------- */
// Internship start date, duration and end date are entered independently by the admin.
// The end date is never calculated, filled in or changed when the start date or duration changes.
async function loadInterns() {
  const [list, pws] = await Promise.all([api("/attendance/api/admin/interns"), api("/attendance/api/admin/passwords").catch(() => ({}))]);
  let h = `<tr><th>Intern ID</th><th>Full name as per certificate</th><th>Personal contact</th><th>Family contact</th><th>Email</th><th>Internship start date</th><th>Duration (months)</th><th>Internship end date</th><th>Working duration</th><th>Remaining days</th><th>Remark / reason for leaving</th><th>Shift start</th><th>Shift end</th><th>Current password</th><th>New password</th><th>Actions</th></tr>`;
  list.forEach((i) => h += `<tr data-id="${i.id}">
    <td>${esc(i.code)}</td><td><input class="cert-name" value="${esc(i.certificate_name || i.name)}" style="min-width:190px"></td>
    <td><input class="personal" value="${esc(i.personal_contact || "")}" style="min-width:125px"></td>
    <td><input class="family" value="${esc(i.family_contact || "")}" style="min-width:125px"></td>
    <td><input type="email" class="email" value="${esc(i.email || "")}" style="min-width:180px"></td>
    <td><input class="sd dmy" value="${esc(toDMY(i.joined))}"></td>
    <td><input type="number" class="duration" min="1" max="120" value="${i.duration_months || ""}" style="width:80px"></td>
    <td><input class="planned dmy" value="${esc(toDMY(i.planned_end_date || i.end_date || ""))}"></td>
    <td>${esc(i.working_duration || "")}${i.active ? " (to date)" : ""}</td>
    <td><b>${esc(i.remaining_days || "-")}</b></td>
    <td><input class="remark" value="${esc(i.remark || "")}" style="min-width:220px" placeholder="Reason / remarks"></td>
    <td><input type="time" class="s" value="${i.shift_start}"></td><td><input type="time" class="e" value="${i.shift_end}"></td>
    <td>${pws[i.id] ? `<span class="pw-cur">${esc(pws[i.id])}</span>` : `<span class="pw-none" title="Old passwords cannot be read back. Type a password under New password and Save; it is shown here from then on.">Not saved - set it once</span>`}</td>
    <td><input class="pw" type="password" placeholder="(unchanged)" style="width:110px"></td>
    <td><button class="btn small save">Save</button> <button class="btn small rm">Remove</button></td></tr>`);
  $("#intern-grid").innerHTML = h;
  enhanceDates($("#intern-grid"));
  $("#intern-grid").onclick = async e => {
    const tr = e.target.closest("tr[data-id]"); if (!tr) return; const id = tr.dataset.id;
    try {
      if (e.target.classList.contains("save")) {
        await api("/attendance/api/admin/interns/" + id, "PUT", {
          certificate_name: tr.querySelector(".cert-name").value,
          personal_contact: tr.querySelector(".personal").value,
          family_contact: tr.querySelector(".family").value,
          email: tr.querySelector(".email").value,
          start_date: isoField(tr.querySelector(".sd"), "Internship start date"),
          duration_months: tr.querySelector(".duration").value,
          end_date: isoField(tr.querySelector(".planned"), "Internship end date", false),
          shift_start: tr.querySelector(".s").value,
          shift_end: tr.querySelector(".e").value,
          password: tr.querySelector(".pw").value,
          remark: tr.querySelector(".remark").value
        });
        say($("#n-msg"), "Intern HR details updated", true); await loadInterns();
      } else if (e.target.classList.contains("rm")) {
        const last = prompt("Remove this intern.\nTheir working days will be retained.\n\nActual last working date (DD/MM/YYYY):", todayDMY());
        if (!last) return;
        const lastIso = toISO(last); if (!lastIso) throw new Error("Last working date must be a valid date in DD/MM/YYYY format");
        const remark = prompt("Remark / reason for leaving (leave blank to keep the current remark):", tr.querySelector(".remark").value || "");
        if (remark === null) return;
        await api("/attendance/api/admin/interns/" + id, "DELETE", {end_date: lastIso, remark});
        say($("#n-msg"), "Intern marked as left; working duration recalculated", true); await loadInterns();
      }
    } catch (er) { say($("#n-msg"), er.message, false); }
  };
}
$("#n-add").onclick = async () => {
  try {
    const sd = isoField("#n-sd", "Internship start date");
    if (!$("#n-duration").value) throw new Error("Internship duration is required");
    const ed = isoField("#n-ed", "Internship end date");
    if (ed < sd) throw new Error("Internship end date cannot be before the start date");
    await api("/attendance/api/admin/interns", "POST", {
      code: $("#n-code").value, certificate_name: $("#n-name").value, name: $("#n-name").value,
      password: $("#n-pass").value, personal_contact: $("#n-personal").value,
      family_contact: $("#n-family").value, email: $("#n-email").value,
      shift_start: $("#n-s").value, shift_end: $("#n-e").value,
      start_date: sd, duration_months: $("#n-duration").value, end_date: ed, remark: $("#n-remark").value
    });
    ["#n-code", "#n-name", "#n-pass", "#n-personal", "#n-family", "#n-email", "#n-remark", "#n-ed"].forEach(sel => $(sel).value = "");
    setDMY($("#n-sd"), todayStr()); $("#n-duration").value = "3";
    say($("#n-msg"), "Intern added", true); await loadInterns();
  } catch (e) { say($("#n-msg"), e.message, false); }
};

/* ---------- fixed Intern ID / Intern Name columns on the admin sheet ---------- */
function pinColumns(table) {
  if (!table || table.rows.length < 2) return;
  const hdr = table.rows[1].cells; if (hdr.length < 3) return;
  const w0 = hdr[0].getBoundingClientRect().width, w1 = hdr[1].getBoundingClientRect().width;
  table.querySelectorAll(".stk1").forEach(c => c.style.left = w0 + "px");
  table.querySelectorAll(".stk2").forEach(c => c.style.left = (w0 + w1) + "px");
  const top2 = table.rows[0].getBoundingClientRect().height;
  table.querySelectorAll("th.h2").forEach(c => c.style.top = top2 + "px");
}
window.addEventListener("resize", () => pinColumns($("#sheet-grid")));

enhanceDates();
setDMY($("#n-sd"), todayStr());
/* Coming from the front page login (#session) the matching page opens at once; otherwise a login is asked as before. */
(async () => {
  const from = location.hash;
  if (from) history.replaceState(null, "", location.pathname);
  if (from === "#session") {
    const me = await api("/attendance/api/me").catch(() => ({}));
    if (me.role) { paintView(me.role); if (me.role === "admin") openAdmin(); else openIntern(me); return; }
  }
  setView(from === "#admin" ? "admin" : "intern");
})();
