const $ = s => document.querySelector(s);
const MONTHS = ["January","February","March","April","May","June","July","August","September","October","November","December"];
const now = new Date();
const initialPeriod = now.getDate() >= 16 ? new Date(now.getFullYear(), now.getMonth() + 1, 1) : new Date(now.getFullYear(), now.getMonth(), 1);
const S = {view: "intern", tab: "sheet", year: initialPeriod.getFullYear(), month: initialPeriod.getMonth() + 1, internIn: false, adminIn: false, scope: "live"};
const todayStr = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
function jumpToPeriod(ds) {   // payroll sheets are keyed by their ending month: 16 Oct belongs to Nov
  const dt = new Date(ds + "T00:00:00"), key = dt.getDate() >= 16 ? new Date(dt.getFullYear(), dt.getMonth() + 1, 1) : new Date(dt.getFullYear(), dt.getMonth(), 1);
  S.year = key.getFullYear(); S.month = key.getMonth() + 1;
}
const esc = t => String(t ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const dayName = (ds, c) => ["Sun","Mon","Tue","Wed","Thu","Fri","Sat"][new Date(ds + "T00:00:00").getDay()];
const periodLabel = (year, month) => { const end = new Date(year, month - 1, 15); const start = new Date(year, month - 2, 16); const fmt = d => `${d.getDate()} ${MONTHS[d.getMonth()].slice(0,3)}`; return `${fmt(start)} – ${fmt(end)}`; };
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
  await Promise.all([api("/attendance/api/admin/logout", "POST"), api("/attendance/api/intern/logout", "POST")]).catch(() => {});
  S.view = v; S.internIn = S.adminIn = false;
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
$("#i-loginbtn").onclick = async () => {
  try {
    const d = await api("/attendance/api/intern/login", "POST", {code: $("#i-code").value, password: $("#i-pass").value});
    S.internIn = true; $("#i-pass").value = ""; $("#i-login").hidden = true; $("#i-panel").hidden = false;
    $("#i-welcome").textContent = `${d.name} (${d.code})`; loadInternSheet();
  } catch (e) { say($("#i-lmsg"), e.message, false); }
};
$("#i-pass").onkeydown = e => { if (e.key === "Enter") $("#i-loginbtn").click(); };
$("#i-logout").onclick = () => setView("intern");

/* ---------- HOLIDAYS ---------- */
async function loadHolidays() {
  try {
    const l = await api("/attendance/api/admin/holidays");
    let h = `<tr><th class="rn">1</th><th>Date</th><th>Day</th><th>Holiday name</th><th>Action</th></tr>`;
    l.forEach((x, i) => h += `<tr><td class="rn">${i + 2}</td><td>${esc(x.date)}</td><td>${dayName(x.date)}</td><td class="left">${esc(x.name)}</td><td><button class="btn small" data-d="${esc(x.date)}">Remove</button></td></tr>`);
    if (!l.length) h += `<tr><td class="rn">2</td><td colspan="4" class="left">No festival holidays yet (Sundays are automatic).</td></tr>`;
    $("#hol-grid").innerHTML = h;
    $("#hol-grid").onclick = async e => {
      const d = e.target.dataset.d;
      if (!d || !confirm("Remove holiday on " + d + "?")) return;
      try { await api("/attendance/api/admin/holidays/" + encodeURIComponent(d), "DELETE"); await loadHolidays(); }
      catch (err) { say($("#h-msg"), err.message, false); }
    };
  } catch (err) {
    $("#hol-grid").innerHTML = `<tr><td class="left">Could not load holidays: ${esc(err.message)}. Please log in as admin and try again.</td></tr>`;
    say($("#h-msg"), "Could not load holidays: " + err.message, false);
  }
}
$("#h-add").onclick = async () => {
  try { await api("/attendance/api/admin/holidays", "POST", {date: $("#h-date").value, name: $("#h-name").value}); say($("#h-msg"), "Holiday marked", true); $("#h-name").value = ""; await loadHolidays(); }
  catch (e) { say($("#h-msg"), e.message, false); }
};

setView("intern");
async function punch(action) {
  try { const d = await api("/attendance/api/punch", "POST", {action}); $("#p-msg").textContent = d.message; $("#p-msg").className = "ok"; loadInternSheet(); }
  catch (e) { $("#p-msg").textContent = e.message; $("#p-msg").className = "bad"; }
}
$("#p-in").onclick = () => punch("in"); $("#p-out").onclick = () => punch("out");

async function loadInternSheet() {
  let d;
  try { d = await api(`/attendance/api/intern/sheet?year=${S.year}&month=${S.month}`); }
  catch (e) { $("#p-msg").textContent = `Could not load attendance sheet: ${e.message}`; $("#p-msg").className = "bad"; return; }
  let h = `<tr><th class="rn"></th>` + "ABCDEF".split("").map(l => `<th>${l}</th>`).join("") + `</tr>`;
  h += `<tr><th class="rn h2">1</th>` + ["Date","Day","Punch In","Punch Out","Hours Worked","Status"].map(t => `<th class="h2">${t}</th>`).join("") + `</tr>`;
  let r = 2;
  d.cells.forEach(c => {
    const lbl = {P: "Present", H: "Half Day", A: "Absent", AX: "Absent (excess applied)", OT: "Worked on holiday (+excess)", HOL: "Holiday" + (c.holiday ? " - " + c.holiday : ""), IN: "Punched In"}[c.s] || "";
    h += `<tr><td class="rn">${r++}</td><td>${new Date(c.date + "T00:00:00").getDate()} ${MONTHS[new Date(c.date + "T00:00:00").getMonth()].slice(0, 3)} ${new Date(c.date + "T00:00:00").getFullYear()}</td><td>${dayName(c.date)}</td>
      <td>${c.in ? c.in + (c.admin ? " *" : "") : ""}</td><td>${c.out || ""}</td><td>${hm(c.mins)}</td><td class="${c.s ? "c-" + c.s : ""}">${lbl}${c.s === "A" && d.stats.available >= 1 ? ` <button class="btn small use" data-d="${c.date}">Use excess</button>` : ""}</td></tr>`;
  });
  const s = d.stats, t = d.totals, row = (a, b, cls = "") => `<tr><td class="rn">${r++}</td><td colspan="5" class="sumlbl">${a}</td><td class="sumval ${cls}">${b}</td></tr>`;
  h += `<tr class="sumhead"><td class="rn" style="background:#217346"></td><td colspan="6">SUMMARY - ${MONTHS[S.month - 1]} ${S.year} (${periodLabel(S.year, S.month)})</td></tr>`;
  h += row("Total Present Days (normal days)", t.P) + row("Half Days", t.H) + row("Absent Days", t.A + t.AX) + row("Holidays (Sundays + festivals)", t.HOL + t.OT);
  h += row("Worked on holidays - excess present earned this month", s.earned) + row("Excess brought forward from earlier months", s.carry_in);
  h += row("Excess applied to absent days this month", s.used) + row("Uncovered absent days", s.uncovered) + row("Final Present Count (normal days + applied excess)", s.final);
  h += row("Excess balance at end of this month", s.balance) + row("Excess available to use now", s.available) + row("Status", esc(s.status), statCls(s.status));
  $("#i-grid").innerHTML = h;
  $("#i-grid").onclick = async e => {
    const ds = e.target.dataset.d; if (!e.target.classList.contains("use")) return;
    if (!confirm("Use 1 day of your excess present to cover absent day " + ds + "? This cannot be undone by you.")) return;
    try { const r = await api("/attendance/api/intern/apply", "POST", {date: ds}); $("#p-msg").textContent = r.message; $("#p-msg").className = "ok"; }
    catch (er) { $("#p-msg").textContent = er.message; $("#p-msg").className = "bad"; }
    loadInternSheet();
  };
  $("#st-left").textContent = `Intern View - ${d.name}`;
  $("#st-mid").textContent = `Payroll ${periodLabel(S.year, S.month)}  |  Present: ${t.P}  Half: ${t.H}  Absent: ${t.A + t.AX}  Holidays: ${t.HOL + t.OT}  Worked on holidays: ${t.OT}  |  ${s.status}`;
  renderBottom();
}

/* ---------- ADMIN ---------- */
$("#a-login").onclick = async () => {
  try {
    await api("/attendance/api/admin/login", "POST", {username: $("#a-user").value, password: $("#a-pass").value});
    S.adminIn = true; $("#a-pass").value = ""; $("#admin-login").hidden = true; $("#admin-panel").hidden = false; showTab("sheet");
  } catch (e) { say($("#a-msg"), e.message, false); }
};
$("#a-pass").onkeydown = e => { if (e.key === "Enter") $("#a-login").click(); };
$("#a-logout").onclick = () => setView("admin");
document.querySelectorAll(".rtab").forEach(b => b.onclick = () => showTab(b.dataset.tab));
function showTab(t) {
  S.tab = t;
  document.querySelectorAll(".rtab").forEach(b => b.classList.toggle("active", b.dataset.tab === t));
  ["sheet", "holidays", "interns"].forEach(x => $("#tab-" + x).hidden = x !== t);
  if (t === "sheet") { loadSheet(); fillMarkList(); return; }
  if (t === "interns") loadInterns(); else loadHolidays();
  $("#st-left").textContent = "Admin View - " + (t === "interns" ? "Interns" : "Holidays"); $("#st-mid").textContent = ""; renderBottom();
}

async function loadSheet() {
  let d;
  try { d = await api(`/attendance/api/admin/sheet?year=${S.year}&month=${S.month}&scope=${S.scope}`); }
  catch (e) { say($("#a-msg"), `Could not load attendance sheet: ${e.message}`, false); return; }
  const nd = d.days.length;
  let h = `<tr><th class="rn"></th>`; for (let i = 0; i < nd + 11; i++) h += `<th>${colLetter(i)}</th>`;
  h += `</tr><tr><th class="rn h2">1</th><th class="h2">Intern ID</th><th class="h2">Name</th>`;
  d.days.forEach(x => { const dt = new Date(x.date + "T00:00:00"); h += `<th class="h2 ${x.holiday ? "hol" : ""}" title="${esc(x.holiday || "")}">${dt.getDate()}<br><small>${["Sun","Mon","Tue","Wed","Thu","Fri","Sat"][dt.getDay()]}</small><small style="display:block">${MONTHS[dt.getMonth()].slice(0,3)}</small></th>`; });
  ["Present","Half","Absent","Holidays","Holiday Work (+)","Excess Applied","Final Present","Excess Balance","Status"].forEach(t => h += `<th class="h2">${t}</th>`);
  h += `</tr>`;
  const T = {P: 0, H: 0, A: 0};
  d.rows.forEach((r, ri) => {
    h += `<tr><td class="rn">${ri + 2}</td><td>${esc(r.code)}</td><td class="left">${esc(r.name)}${r.left ? ' <small style="color:#9c0006">(removed)</small>' : ""}</td>`;
    r.cells.forEach(c => {
      const body = c.s ? `<b>${c.s}${c.forced ? "*" : ""}</b>` + (c.in ? `<div class="tm">${c.in}${c.admin ? "*" : ""}<br>${c.out || "--"}</div>` : "") : "";
      h += `<td class="dc ${c.s ? "c-" + c.s : ""}" data-i="${r.id}" data-n="${esc(r.code + " - " + r.name)}" data-d="${c.date}" data-in="${c.in || ""}" data-out="${c.out || ""}" data-s="${c.s}" data-f="${c.forced ? 1 : 0}" title="${c.in ? `${c.in} - ${c.out || "no punch-out"}${c.mins != null ? " (" + hm(c.mins) + ")" : ""}` : ""}">${body}</td>`;
    });
    const t = r.totals, s = r.stats;
    h += `<td>${t.P}</td><td>${t.H}</td><td>${t.A + t.AX}</td><td>${t.HOL + t.OT}</td><td>${s.earned}</td><td>${s.used}</td><td><b>${s.final}</b></td><td>${s.balance}</td><td class="left ${statCls(s.status)}">${esc(s.status)}</td></tr>`;
    T.P += t.P; T.H += t.H; T.A += t.A + t.AX;
  });
  if (!d.rows.length) h += `<tr><td class="rn">2</td><td colspan="${nd + 10}" class="left">No ${S.scope === "left" ? "removed" : S.scope === "all" ? "" : "live"} intern has punched in or out during this payroll period.</td></tr>`;
  $("#sheet-grid").innerHTML = h;
  $("#sheet-grid").onclick = e => {   // click a day cell -> load it into the override form
    const td = e.target.closest("td.dc"); if (!td) return;
    document.querySelectorAll("td.sel").forEach(x => x.classList.remove("sel")); td.classList.add("sel");
    ["#o-intern", "#g-intern", "#x-intern"].forEach(sel => {   // a removed intern is not in the live list: add them so the admin can still correct their days
      if (![...$(sel).options].some(o => o.value === td.dataset.i)) $(sel).add(new Option(td.dataset.n, td.dataset.i));
      $(sel).value = td.dataset.i;
    });
    $("#o-date").value = $("#g-date").value = $("#x-date").value = td.dataset.d;
    $("#o-in").value = td.dataset.in; $("#o-out").value = td.dataset.out;
    $("#o-status").value = td.dataset.f === "1" ? (td.dataset.s === "AX" ? "A" : td.dataset.s) : "";
  };
  $("#st-left").textContent = "Admin View - Attendance Sheet";
  $("#st-mid").textContent = `Payroll ${periodLabel(S.year, S.month)}  |  Interns: ${d.rows.length}  |  Present: ${T.P}  Half: ${T.H}  Absent: ${T.A}`;
  renderBottom();
}
async function fillMarkList() {
  try {
    const l = await api("/attendance/api/admin/interns");
    $("#m-intern").innerHTML = $("#x-intern").innerHTML = $("#o-intern").innerHTML = $("#g-intern").innerHTML = l.map(i => `<option value="${i.id}">${esc(i.code)} - ${esc(i.name)}</option>`).join("") || `<option value="">No interns</option>`;
    if (!$("#m-date").value) {
      const nowLocal = new Date();
      $("#m-date").value = todayStr();
    }
    if (!$("#o-date").value) $("#o-date").value = $("#g-date").value = todayStr();
  } catch (e) { say($("#m-msg"), `Could not load intern list: ${e.message}`, false); }
}
$("#m-btn").onclick = async () => {
  try {
    const d = await api("/attendance/api/admin/mark", "POST", {intern_id: +$("#m-intern").value, date: $("#m-date").value, in: $("#m-in").value, out: $("#m-out").value});
    say($("#m-msg"), d.message, true); $("#m-in").value = $("#m-out").value = "";
    const dt = new Date($("#m-date").value + "T00:00:00");
    // Payroll sheets are keyed by their ending month: 16 Oct belongs to Nov.
    const key = dt.getDate() >= 16 ? new Date(dt.getFullYear(), dt.getMonth() + 1, 1) : new Date(dt.getFullYear(), dt.getMonth(), 1);
    S.year = key.getFullYear(); S.month = key.getMonth() + 1;
    await loadSheet();
  } catch (e) { say($("#m-msg"), e.message, false); }
};
async function excessAction(action) {
  try {
    const d = await api("/attendance/api/admin/apply", "POST", {intern_id: +$("#x-intern").value, date: $("#x-date").value, action, force: $("#x-force").checked});
    say($("#x-msg"), d.message, true);
    if ($("#x-date").value) { const dt = new Date($("#x-date").value + "T00:00:00"); const key = dt.getDate() >= 16 ? new Date(dt.getFullYear(), dt.getMonth() + 1, 1) : dt; S.year = key.getFullYear(); S.month = key.getMonth() + 1; }
    loadSheet();
  } catch (e) { say($("#x-msg"), e.message, false); }
}
$("#x-apply").onclick = () => excessAction("apply"); $("#x-undo").onclick = () => excessAction("undo");
$("#x-csv").onclick = () => location.href = `/attendance/api/admin/export?fmt=csv&scope=${S.scope}&year=${S.year}&month=${S.month}`;
$("#x-hrcsv").onclick = () => $("#hr-modal").hidden = false;
$("#hr-close").onclick = () => $("#hr-modal").hidden = true;
$("#hr-modal").onclick = e => { if (e.target.id === "hr-modal") $("#hr-modal").hidden = true; };
document.querySelectorAll("#hr-modal [data-hrscope]").forEach(b => b.onclick = () => { $("#hr-modal").hidden = true; location.href = `/attendance/api/admin/export?fmt=csv&view=hr&scope=${b.dataset.hrscope}&year=${S.year}&month=${S.month}`; });
$("#f-scope").onchange = () => { S.scope = $("#f-scope").value; loadSheet(); };
$("#x-xlsx").onclick = () => location.href = `/attendance/api/admin/export?fmt=xlsx&scope=${S.scope}&year=${S.year}`;

/* ---------- ADMIN OVERWRITE ---------- */
$("#o-save").onclick = async () => {
  try {
    const d = await api("/attendance/api/admin/override", "POST", {intern_id: +$("#o-intern").value, date: $("#o-date").value, in: $("#o-in").value, out: $("#o-out").value, status: $("#o-status").value, reason: $("#o-note").value});
    say($("#o-msg"), d.message, true); jumpToPeriod($("#o-date").value); await loadSheet();
  } catch (e) { say($("#o-msg"), e.message, false); }
};
$("#o-clear").onclick = async () => {
  try {
    const d = await api("/attendance/api/admin/override/clear", "POST", {intern_id: +$("#o-intern").value, date: $("#o-date").value});
    say($("#o-msg"), d.message, true); jumpToPeriod($("#o-date").value); await loadSheet();
  } catch (e) { say($("#o-msg"), e.message, false); }
};
$("#g-btn").onclick = async () => {
  try {
    const d = await api("/attendance/api/admin/excess-grant", "POST", {intern_id: +$("#g-intern").value, date: $("#g-date").value, days: $("#g-days").value, reason: $("#g-note").value});
    say($("#g-msg"), d.message, true); jumpToPeriod($("#g-date").value); await loadSheet();
  } catch (e) { say($("#g-msg"), e.message, false); }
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
function calculatePlannedEnd(startValue, durationValue) {
  if (!startValue || !durationValue) return "";
  const [y, m, d] = startValue.split("-").map(Number);
  const months = Number(durationValue);
  if (!Number.isInteger(months) || months < 1 || months > 120) return "";
  // End date is inclusive: start + N calendar months - one day.
  const targetMonthIndex = (m - 1) + months;
  const targetYear = y + Math.floor(targetMonthIndex / 12);
  const targetMonth = targetMonthIndex % 12;
  const targetLastDay = new Date(targetYear, targetMonth + 1, 0).getDate();
  const targetDay = Math.min(d, targetLastDay);
  const target = new Date(targetYear, targetMonth, targetDay);
  target.setDate(target.getDate() - 1);
  return `${target.getFullYear()}-${String(target.getMonth()+1).padStart(2,"0")}-${String(target.getDate()).padStart(2,"0")}`;
}
function refreshPlannedEnd() { $("#n-ed").value = calculatePlannedEnd($("#n-sd").value, $("#n-duration").value); }
$("#n-sd").addEventListener("change", refreshPlannedEnd);
$("#n-duration").addEventListener("input", refreshPlannedEnd);

async function loadInterns() {
  const list = await api("/attendance/api/admin/interns");
  let h = `<tr><th>Intern ID</th><th>Full name as per certificate</th><th>Personal contact</th><th>Family contact</th><th>Email</th><th>Start date</th><th>Duration (months)</th><th>Planned last date</th><th>Working duration</th><th>Remark / reason for leaving</th><th>Shift start</th><th>Shift end</th><th>New password</th><th>Actions</th></tr>`;
  list.forEach((i) => h += `<tr data-id="${i.id}">
    <td>${esc(i.code)}</td><td><input class="cert-name" value="${esc(i.certificate_name || i.name)}" style="min-width:190px"></td>
    <td><input class="personal" value="${esc(i.personal_contact || "")}" style="min-width:125px"></td>
    <td><input class="family" value="${esc(i.family_contact || "")}" style="min-width:125px"></td>
    <td><input type="email" class="email" value="${esc(i.email || "")}" style="min-width:180px"></td>
    <td><input type="date" class="sd" value="${esc(i.joined)}"></td>
    <td><input type="number" class="duration" min="1" max="120" value="${i.duration_months || ""}" style="width:80px"></td>
    <td><input type="date" class="planned" value="${esc(i.planned_end_date || i.end_date || "")}" readonly></td>
    <td>${esc(i.working_duration || "")}${i.active ? " (to date)" : ""}</td>
    <td><input class="remark" value="${esc(i.remark || "")}" style="min-width:220px" placeholder="Reason / remarks"></td>
    <td><input type="time" class="s" value="${i.shift_start}"></td><td><input type="time" class="e" value="${i.shift_end}"></td>
    <td><input class="pw" type="password" placeholder="(unchanged)" style="width:110px"></td>
    <td><button class="btn small save">Save</button> <button class="btn small rm">Remove</button></td></tr>`);
  $("#intern-grid").innerHTML = h;
  // Recalculate planned end date in each editable row whenever start date or duration changes.
  $("#intern-grid").onchange = e => {
    const tr = e.target.closest("tr[data-id]");
    if (tr && (e.target.classList.contains("sd") || e.target.classList.contains("duration"))) {
      tr.querySelector(".planned").value = calculatePlannedEnd(tr.querySelector(".sd").value, tr.querySelector(".duration").value);
    }
  };
  $("#intern-grid").onclick = async e => {
    const tr = e.target.closest("tr[data-id]"); if (!tr) return; const id = tr.dataset.id;
    try {
      if (e.target.classList.contains("save")) {
        await api("/attendance/api/admin/interns/" + id, "PUT", {
          certificate_name: tr.querySelector(".cert-name").value,
          personal_contact: tr.querySelector(".personal").value,
          family_contact: tr.querySelector(".family").value,
          email: tr.querySelector(".email").value,
          start_date: tr.querySelector(".sd").value,
          duration_months: tr.querySelector(".duration").value,
          shift_start: tr.querySelector(".s").value,
          shift_end: tr.querySelector(".e").value,
          password: tr.querySelector(".pw").value,
          remark: tr.querySelector(".remark").value
        });
        say($("#n-msg"), "Intern HR details updated", true); await loadInterns();
      } else if (e.target.classList.contains("rm")) {
        const last = prompt("Remove this intern.\nTheir working days will be retained.\n\nActual last working date (YYYY-MM-DD):", todayStr());
        if (!last) return;
        const remark = prompt("Remark / reason for leaving (leave blank to keep the current remark):", tr.querySelector(".remark").value || "");
        if (remark === null) return;
        await api("/attendance/api/admin/interns/" + id, "DELETE", {end_date: last.trim(), remark});
        say($("#n-msg"), "Intern marked as left; working duration recalculated", true); await loadInterns();
      }
    } catch (er) { say($("#n-msg"), er.message, false); }
  };
}
$("#n-sd").value = todayStr();
refreshPlannedEnd();
$("#n-add").onclick = async () => {
  try {
    if (!$("#n-sd").value) throw new Error("Start date is required");
    refreshPlannedEnd();
    if (!$("#n-ed").value) throw new Error("Choose an internship duration between 1 and 120 months");
    await api("/attendance/api/admin/interns", "POST", {
      code: $("#n-code").value, certificate_name: $("#n-name").value, name: $("#n-name").value,
      password: $("#n-pass").value, personal_contact: $("#n-personal").value,
      family_contact: $("#n-family").value, email: $("#n-email").value,
      shift_start: $("#n-s").value, shift_end: $("#n-e").value,
      start_date: $("#n-sd").value, duration_months: $("#n-duration").value, remark: $("#n-remark").value
    });
    ["#n-code", "#n-name", "#n-pass", "#n-personal", "#n-family", "#n-email", "#n-remark"].forEach(sel => $(sel).value = "");
    $("#n-sd").value = todayStr(); $("#n-duration").value = "3"; refreshPlannedEnd();
    say($("#n-msg"), "Intern added; planned last date calculated automatically", true); await loadInterns();
  } catch (e) { say($("#n-msg"), e.message, false); }
};

setView("intern");
