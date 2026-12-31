/* Work Report panel - opens inside the intern page, in place of the attendance sheet, with the punch buttons still on top.
 * Two tabs: Submit work and My work.  The admin can turn either section off. */
(function () {
  var WR = window.WR, root, panel, refs, cfg, form, reg, unsubscribe = [], opener = null, tab = "submit";

  function build() {
    root = document.createElement("div"); panel = document.getElementById("i-panel");
    root.className = "wr-inline"; root.hidden = true;
    root.innerHTML =
      '<div class="wr-modal wr-modal-full" data-cz-section="Work Report" role="region" tabindex="-1" aria-labelledby="wr-title">' +
      '<header class="wr-head"><div class="wr-head-tx"><h2 id="wr-title" data-cz="wr_title" data-cz-only="rename" data-cz-orig="Work Report"></h2><p class="wr-desc" data-cz="wr_desc" data-cz-only="rename" data-cz-orig="Submit the work you have completed today. Only you can see your own entries."></p></div>' +
      '<span class="wr-livepill" title="Updates arrive automatically"><i></i><span>Connecting</span></span>' +
      '<button type="button" class="wr-b wr-back">&larr; Back to attendance</button></header>' +
      '<div class="wr-tabs" role="tablist"><button type="button" role="tab" class="wr-tab on" data-tab="submit">&#9998; Submit work</button>' +
      '<button type="button" role="tab" class="wr-tab" data-tab="register">&#128203; My work</button><span class="wr-spacer"></span>' +
      '<button type="button" class="wr-b wr-b-sm wr-dl" hidden>&#8681; Download my work (Excel)</button></div>' +
      '<div class="wr-pane wr-pane-submit" data-pane="submit"></div><div class="wr-pane wr-pane-register" data-pane="register"></div></div>';
    panel.appendChild(root);
    refs = { box: root.querySelector(".wr-modal"), title: root.querySelector("#wr-title"), desc: root.querySelector(".wr-desc"), live: root.querySelector(".wr-livepill"),
             submit: root.querySelector('[data-pane="submit"]'), register: root.querySelector('[data-pane="register"]'),
             tabs: root.querySelector(".wr-tabs"), dl: root.querySelector(".wr-dl") };
    refs.tabs.addEventListener("click", function (e) { var b = e.target.closest("[data-tab]"); if (b) setTab(b.dataset.tab); });
    refs.dl.onclick = function () {
      var p = reg ? reg.period() : { year: new Date().getFullYear(), month: new Date().getMonth() + 1 };
      location.href = WR.appBase + "/api/work-report/me/export?year=" + p.year + "&month=" + p.month;
    };
    root.querySelector(".wr-back").onclick = function () { close(); };
  }

  function paintHeader() {
    refs.title.textContent = cfg.button.popup_title;
    refs.desc.textContent = cfg.button.popup_description || "";
    refs.desc.hidden = !cfg.button.popup_description;
  }

  function setTab(t) {                       // one pane at a time, so "My work" gets the whole window
    tab = t;
    refs.submit.classList.toggle("wr-tab-off", tab !== "submit");
    refs.register.classList.toggle("wr-tab-off", tab !== "register");
    [].forEach.call(refs.tabs.querySelectorAll(".wr-tab"), function (b) { var on = b.dataset.tab === tab; b.classList.toggle("on", on); b.setAttribute("aria-selected", on); });
    refs.dl.hidden = tab !== "register";
    if (tab === "register" && reg) reg.reload();
  }

  function paintPanes(prevSimple) {
    var s = cfg.button.sections;
    refs.submit.hidden = !s.submit; refs.register.hidden = !s.register;
    refs.tabs.hidden = !(s.submit && s.register);                       // a single section needs no tabs
    if (!s.register) tab = "submit"; else if (!s.submit) tab = "register";
    if (!s.submit && form) { form.destroy(); form = null; }
    if (!s.register && reg) { reg.destroy(); reg = null; }
    if (form && prevSimple !== undefined && prevSimple !== cfg.report.simple_form) { form.destroy(); form = null; }   // admin switched the form style
    if (s.submit && !form) form = WR.Form.mount(refs.submit, { config: cfg, mode: "intern", onSaved: function () { if (reg) reg.reload(); },   // own sheet refreshes at once
      onViewWork: s.register ? function () { setTab("register"); } : null });
    if (s.register && !reg) reg = WR.Register.mount(refs.register, { config: cfg });
    refs.box.classList.toggle("wr-only-submit", s.submit && !s.register);
    setTab(tab);
  }

  function destroyPanes() {
    if (form) { form.destroy(); form = null; }
    if (reg) { reg.destroy(); reg = null; }
    refs.submit.innerHTML = refs.register.innerHTML = "";
  }

  async function onLive(d) {                       // admin changed the configuration while the popup is open
    if (!cfg || d.config_seq === cfg.config_seq) return;
    try {
      var next = await WR.api("/config");
      WR.Button.apply(next);
      if (!next.button.enabled || !next.button_visible) { close(true); alert("The Work Report was just disabled by the admin."); return; }
      var prevSimple = cfg.report.simple_form;
      cfg = next; paintHeader();
      if (form) form.update(cfg);
      if (reg) reg.update(cfg);
      paintPanes(prevSimple);
    } catch (e) { /* ignore transient errors */ }
  }

  async function open(from) {
    if (root && !root.hidden) { close(); return; }                    // the button also switches back to the sheet
    if (!root) build();
    opener = from || document.getElementById("wr-open");
    root.hidden = false; panel.classList.add("wr-open");
    refs.title.textContent = "Loading…"; refs.desc.hidden = true;
    try { cfg = await WR.api("/config"); }
    catch (e) { refs.submit.hidden = false; refs.submit.innerHTML = '<p class="wr-error">' + WR.esc(e.message) + "</p>"; return; }
    WR.Button.apply(cfg);
    if (!cfg.button.enabled || !cfg.button_visible) { close(true); return; }
    tab = "submit"; destroyPanes(); paintHeader(); paintPanes();
    unsubscribe.push(WR.live.onStatus(function (s) {
      refs.live.className = "wr-livepill wr-live-" + s;
      refs.live.querySelector("span").textContent = { live: "Live", connecting: "Connecting", off: "Offline" }[s];
    }));
    unsubscribe.push(WR.live.on(onLive));
    WR.live.start();
    var ta = refs.submit.querySelector("input,textarea"); (ta && !ta.disabled ? ta : refs.box).focus();
  }

  function close(force) {
    if (!root || root.hidden) return;
    if (!force && form && form.isDirty() && !confirm("You have not submitted what you typed. Close and discard it?")) return;
    root.hidden = true; panel.classList.remove("wr-open");
    unsubscribe.forEach(function (u) { u(); }); unsubscribe = [];
    WR.live.stop(); destroyPanes();
    if (opener && opener.focus && !opener.hidden) opener.focus();
    document.dispatchEvent(new CustomEvent("wr:closed"));               // the attendance sheet reloads its Data Fill column
  }

  WR.Modal = { open: open, close: close };
})();
