import { JSDOM, CookieJar, VirtualConsole } from "jsdom";
import { EventSource } from "eventsource";
const BASE = "http://127.0.0.1:5055";
let pass = 0, fail = 0; const errors = [];
const ok = (c, m) => { c ? pass++ : fail++; console.log((c ? "  PASS " : "  FAIL ") + m); };
const sleep = ms => new Promise(r => setTimeout(r, ms));
async function waitFor(fn, what, ms = 8000) { const t = Date.now(); while (Date.now() - t < ms) { try { const v = fn(); if (v) return v; } catch (e) {} await sleep(50); } ok(false, "timeout waiting for: " + what); throw new Error("timeout: " + what); }
function makeFetch(jar) { return async (url, opt = {}) => { const abs = new URL(url, BASE).href; const headers = { ...(opt.headers || {}) }; const ck = jar.getCookieStringSync(abs); if (ck) headers.cookie = ck; const r = await fetch(abs, { ...opt, headers, redirect: "manual" }); for (const c of r.headers.getSetCookie()) jar.setCookieSync(c, abs); return r; }; }
function client() { const jar = new CookieJar(), f = makeFetch(jar); const j = async (p, m = "GET", b) => { const r = await f(BASE + p, { method: m, headers: b ? { "Content-Type": "application/json" } : {}, body: b ? JSON.stringify(b) : undefined }); let d = null; try { d = await r.json(); } catch (e) {} return { status: r.status, data: d }; }; return { jar, j }; }
async function openPage(path, jar) {
  const vc = new VirtualConsole(); vc.on("jsdomError", e => errors.push(path + ": " + e.message)); vc.on("error", e => errors.push("console.error: " + e));
  return JSDOM.fromURL(BASE + path, { runScripts: "dangerously", resources: "usable", pretendToBeVisual: true, cookieJar: jar, virtualConsole: vc,
    beforeParse(w) { w.fetch = makeFetch(jar); w.confirm = () => true; w.alert = () => {}; w.HTMLElement.prototype.scrollIntoView = () => {};
      w.EventSource = class extends EventSource { constructor(u) { super(new URL(u, BASE).href, { fetch: (i, init) => makeFetch(jar)(i, init) }); } }; } });
}
const $ = (d, s) => d.window.document.querySelector(s), $$ = (d, s) => [...d.window.document.querySelectorAll(s)];
const click = (d, el) => el.dispatchEvent(new d.window.MouseEvent("click", { bubbles: true, cancelable: true }));
const setv = (d, el, v, ev = "input") => { el.value = v; el.dispatchEvent(new d.window.Event(ev, { bubbles: true })); };
const text = (d, s) => ($(d, s)?.textContent || "").replace(/\s+/g, " ").trim();
const byText = (d, sel, t) => $$(d, sel).find(e => e.textContent.trim() === t);

async function internUI(code, name) {
  const c = client(); const d = await openPage("/attendance/", c.jar);
  await waitFor(() => d.window.WR && d.window.WR.Button, "module scripts loaded");
  setv(d, $(d, "#i-code"), code); setv(d, $(d, "#i-pass"), "pw12345"); click(d, $(d, "#i-loginbtn"));
  await waitFor(() => !$(d, "#i-panel").hidden, "intern panel visible");
  await waitFor(() => $(d, "#wr-open") && !$(d, "#wr-open").hidden, "Work Report button visible");
  return { d, c };
}

(async () => {
  const iso = (n = 0) => new Date(Date.now() - n * 864e5).toISOString().slice(0, 10);
  console.log("== setup (admin API)");
  const A = client(); ok((await A.j("/attendance/api/admin/login", "POST", { username: "admin", password: "admin123" })).status === 200, "admin login");
  for (const [code, name] of [["U0001", "Harsh"], ["U0002", "Anurag"], ["U0003", "Sneha"]])
    await A.j("/attendance/api/admin/interns", "POST", { code, certificate_name: name, name, password: "pw12345", personal_contact: "1", family_contact: "2", email: "a@b.co", start_date: iso(30), duration_months: 6, shift_start: "09:00", shift_end: "17:00" });

  console.log("== 1. button on the attendance dashboard");
  const I1 = await internUI("U0001"); const d1 = I1.d, btn = $(d1, "#wr-open");
  ok(btn.previousElementSibling && btn.previousElementSibling.id === "p-out", "Work Report button sits right after Punch Out");
  ok(!!$(d1, "#p-in") && !!$(d1, "#p-out"), "Punch In / Punch Out still present");

  console.log("== 2. big popup, simple submit box");
  click(d1, btn); await waitFor(() => $(d1, ".wr-stext") && !$(d1, ".wr-stext").disabled, "submit box unlocked");
  ok($(d1, ".wr-overlay").classList.contains("wr-overlay-full") && $(d1, ".wr-modal").classList.contains("wr-modal-full"), "popup uses the large full-screen layout");
  ok($$(d1, ".wr-tab").length === 0, "no tabs - submit box and sheet on one screen");
  ok(!$(d1, "#wr-cat") && !/Add Task|Add Another|Work category|Add a task/i.test(text(d1, ".wr-pane-submit")), "no category box, no Add Task");
  ok(/Harsh/.test(text(d1, ".wr-ident-line")) && /U0001/.test(text(d1, ".wr-ident-line")) && text(d1, ".wr-ident-line").includes(new Date().toLocaleDateString("en-GB")), "name, ID and today's date auto-filled");
  ok($$(d1, ".wr-pane-submit textarea").length === 1 && $$(d1, ".wr-pane-submit input:not([hidden])").length === 0, "the only thing to fill in is the work description");
  ok(text(d1, ".wr-ssubmit") === "Submit", "button reads Submit");
  click(d1, $(d1, ".wr-ssubmit")); ok(/Please write/.test(text(d1, ".wr-msg")), "empty submit is refused with a friendly message");

  console.log("== 3. submit");
  setv(d1, $(d1, ".wr-stext"), "Annotated 150 street images\nReviewed 40 labels");
  click(d1, $(d1, ".wr-ssubmit")); await waitFor(() => $(d1, ".wr-msg.ok"), "success confirmation");
  ok(/Work report submitted/.test(text(d1, ".wr-msg")) && /Submitted/.test(text(d1, ".wr-msg .wr-badge")), "clear confirmation: " + text(d1, ".wr-msg"));
  const rows = (await A.j(`/attendance/api/work-report/register?date=${iso()}`)).data.rows.filter(r => r.code === "U0001");
  ok(rows.length === 1 && rows[0].status === "Submitted" && rows[0].work === "Annotated 150 street images\nReviewed 40 labels", "saved once, exactly as typed, status Submitted");
  ok(text(d1, ".wr-ssubmit") === "Update", "after submitting the button becomes Update (one entry per day)");

  console.log("== 4. Excel-style, day-wise sheet");
  await waitFor(() => $(d1, ".wr-sheet .wr-day"), "sheet rendered");
  ok([...$$(d1, ".wr-sheet .wr-letters th")].map(t => t.textContent).join("") === "ABCDE", "column letters A-E like the attendance sheet");
  ok([...$$(d1, ".wr-sheet .wr-heads th")].map(t => t.textContent).slice(1).join("|") === "Intern Name|Intern ID|Date|Work|Status", "headings: Intern Name | Intern ID | Date | Work | Status");
  ok(!!$(d1, ".wr-formula .wr-fx"), "fx bar present");
  const banner = text(d1, ".wr-sheet .wr-day.wr-todayrow");
  ok(/\(today\)/.test(banner) && /intern/.test(banner) && /submitted/.test(banner) && /pending/.test(banner), "each day has a banner with counts: " + banner);
  const todayRows = () => $$(d1, ".wr-sheet tr.wr-row").filter(r => r.previousElementSibling && true);
  const rowOf = (d, name) => $$(d, ".wr-sheet tr.wr-row").find(r => r.textContent.includes(name));
  await waitFor(() => rowOf(d1, "Harsh").querySelector(".wr-c-ok"), "own sheet refreshes right after Submit", 3000);
  ok(true, "own submission shows green on the sheet straight away");
  ok(rowOf(d1, "Anurag").querySelector(".wr-c-pending") && rowOf(d1, "Sneha").querySelector(".wr-c-pending"), "interns who have not submitted show Pending (all interns listed every day)");
  click(d1, rowOf(d1, "Harsh").querySelector("td.wr-work")); ok(/Annotated 150 street images/.test(text(d1, ".wr-fxt")), "clicking a row shows the full text in the fx bar");

  console.log("== 5. second intern sees everyone's work, live");
  const I2 = await internUI("U0002"); const d2 = I2.d;
  click(d2, $(d2, "#wr-open")); await waitFor(() => $(d2, ".wr-stext") && !$(d2, ".wr-stext").disabled, "popup 2");
  await waitFor(() => rowOf(d2, "Harsh"), "register rows");
  ok(/Annotated 150 street images/.test(rowOf(d2, "Harsh").textContent), "another intern's submitted work is visible to everyone");
  ok(!rowOf(d2, "Harsh").querySelector('[data-act="edit"]') && !d2.window.document.querySelector(".wr-sheet [data-act=edit]"), "no edit controls on other interns' rows");
  await waitFor(() => /Live/.test(text(d2, ".wr-livepill")), "live indicator");
  setv(d1, $(d1, ".wr-stext"), "Annotated 150 street images\nReviewed 40 labels\nUpdated v2"); click(d1, $(d1, ".wr-ssubmit"));
  await waitFor(() => /Updated v2/.test(text(d2, ".wr-sheet")), "live update in other session", 10000);
  ok(true, "intern 2's open sheet updated by itself when intern 1 edited (no refresh)");
  setv(d2, $(d2, ".wr-stext"), "Tested the live dashboard for 2 hours"); click(d2, $(d2, ".wr-ssubmit")); await waitFor(() => $(d2, ".wr-msg.ok"), "submit 2");
  await waitFor(() => /Tested the live dashboard/.test(text(d1, ".wr-sheet")), "live update to session 1", 10000);
  ok(!!rowOf(d1, "Anurag").querySelector(".wr-c-ok"), "Pending flipped to Submitted on everyone's sheet automatically");
  ok(/2 submitted/.test(text(d1, ".wr-sheet .wr-day.wr-todayrow")), "day banner counts updated: " + text(d1, ".wr-sheet .wr-day.wr-todayrow"));

  console.log("== 6. filters / search / history");
  const f = (d, k) => $(d, `[data-f="${k}"]`);
  ok($(d2, ".wr-cat-filter").hidden, "category filter hidden in simple mode");
  setv(d2, f(d2, "status"), "Pending", "change"); await sleep(700);
  ok($$(d2, ".wr-sheet tr.wr-row").length > 0 && $$(d2, ".wr-sheet tr.wr-row").every(r => /Pending/.test(r.textContent)), "status filter");
  setv(d2, f(d2, "status"), "", "change"); setv(d2, f(d2, "q"), "Sneha"); await sleep(900);
  ok($$(d2, ".wr-sheet tr.wr-row").length > 0 && $$(d2, ".wr-sheet tr.wr-row").every(r => /Sneha/.test(r.textContent)), "search by name");
  setv(d2, f(d2, "q"), ""); await waitFor(() => $$(d2, '[data-act="history"]').length > 3, "rows back");
  click(d2, $$(d2, '[data-act="history"]')[0]); await waitFor(() => /Work history/.test(text(d2, ".wr-hist-head")), "history view");
  ok(true, "individual history: " + text(d2, ".wr-hist-head h3")); click(d2, $(d2, '[data-act="back"]'));

  console.log("== 7. admin settings page");
  const AD = await openPage("/attendance/work-report/admin", A.jar);
  await waitFor(() => $$(AD, ".wr-ptab").length === 6, "admin tabs");
  await waitFor(() => $$(AD, ".wr-tile").length >= 8, "overview"); ok(/Download Excel/.test(text(AD, "#o-x")), "overview + Excel download present");
  click(AD, byText(AD, ".wr-ptab", "Register")); await waitFor(() => $$(AD, ".wr-sheet tr.wr-row").length > 0, "admin sheet");
  ok(/Actions/.test(text(AD, ".wr-heads")) && $$(AD, '.wr-sheet [data-act="edit"]').length > 0, "admin sees the same sheet with Edit / Status actions");
  click(AD, $$(AD, '.wr-sheet [data-act="edit"]')[0]); await waitFor(() => $(AD, ".wr-dialog .wr-stext"), "admin edit dialog");
  ok(/Edit report/.test(text(AD, ".wr-dialog header")), "admin can edit any intern's report (same simple box)"); click(AD, byText(AD, ".wr-dialog footer .wr-b", "Close"));
  click(AD, byText(AD, ".wr-ptab", "Button & popup")); await waitFor(() => $(AD, "#r-sf"), "settings form");
  ok($(AD, "#r-sf").checked, "Simple form switch is ON by default");
  setv(AD, $(AD, "#b-tx"), "Daily Log"); click(AD, $(AD, "#st-save"));
  await waitFor(() => /Daily Log/.test(text(d1, "#wr-open")), "button text changed live", 10000); ok(true, "button text changed by admin appears live in an open session");
  $(AD, "#r-sf").checked = false; click(AD, $(AD, "#st-save"));
  await waitFor(() => $(d1, "#wr-cat"), "detailed form appears live", 10000); ok(true, "turning Simple form off switches open popups to the detailed (category) form");
  $(AD, "#r-sf").checked = true; setv(AD, $(AD, "#b-tx"), "Work Report"); click(AD, $(AD, "#st-save"));
  await waitFor(() => !$(d1, "#wr-cat") && $(d1, ".wr-stext"), "back to simple form", 10000); ok(true, "turning it back on restores the simple box");
  click(AD, byText(AD, ".wr-ptab", "Audit log")); await waitFor(() => /report settings update/.test(text(AD, "#a-list")), "audit"); ok(true, "audit log records the settings changes");

  console.log("== 8. disable + Punch regression");
  await A.j("/attendance/api/work-report/admin/settings", "PUT", { button: { enabled: false } });
  await waitFor(() => $(d1, "#wr-open").hidden && $(d1, ".wr-overlay").hidden, "popup closed", 10000); ok(true, "admin disabling the button closes the popup and hides the button");
  click(d2, $(d2, ".wr-overlay .wr-x"));
  click(d2, $(d2, "#p-in")); await waitFor(() => /Punched IN/i.test(text(d2, "#p-msg")), "punch in"); ok(true, "Punch In: " + text(d2, "#p-msg"));
  click(d2, $(d2, "#p-out")); await waitFor(() => /Punched OUT/i.test(text(d2, "#p-msg")), "punch out"); ok(true, "Punch Out: " + text(d2, "#p-msg"));

  console.log(errors.length ? "\nSCRIPT ERRORS:\n" + errors.join("\n") : "\nno script errors in any page");
  ok(errors.length === 0, "zero JavaScript errors across all pages");
  console.log(`\n${pass} passed, ${fail} failed`); process.exit(fail ? 1 : 0);
})().catch(e => { console.log("ABORT:", e.message); console.log(errors.join("\n")); process.exit(2); });
