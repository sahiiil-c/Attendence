/* Admin Work Report page: Overview + Excel download, and the Register - the whole work sheet, edited directly:
 * click a cell to change it, add rows, add / change / delete columns, download the Excel.
 * Categories / Form fields / Button & popup / Audit log / Projects were removed on purpose. */
(function () {
  var WR = window.WR, esc = WR.esc, app = document.getElementById("app"), cfg, current = null, tab = "overview", offLive = null;
  WR.setBase(location.pathname.replace(/\/work-report\/admin\/?$/, ""));

  var TABS = [["overview", "Overview & Excel"], ["register", "Register"]];

  function toast(msg, bad) {
    var t = document.createElement("div"); t.className = "wr-toast" + (bad ? " bad" : ""); t.textContent = msg; document.body.appendChild(t);
    setTimeout(function () { t.remove(); }, 2800);
  }
  async function guard(fn) { try { return await fn(); } catch (e) { if (e.status === 401) { boot(); return; } toast(e.message, true); } }
  async function reloadCfg() { cfg = await WR.api("/config"); }

  /* ---------------- login gate / shell ---------------- */
  async function boot() {
    document.getElementById("wr-logout").hidden = true;
    if (current && current.destroy) current.destroy(); current = null;
    try { var me = await WR.hostApi("/api/admin/me"); if (me.admin) return start(); } catch (e) { /* show login */ }
    app.innerHTML = '<div class="wr-card wr-login"><h3>Admin login</h3><p class="wr-hint">Use the same admin ID and password as the Attendance Book.</p>' +
      '<label>Admin ID<input id="wr-u" autocomplete="username"></label><label>Password<input id="wr-p" type="password" autocomplete="current-password"></label>' +
      '<button type="button" class="wr-b wr-b-primary" id="wr-go">Login</button> <span class="wr-error" id="wr-lerr"></span></div>';
    var go = async function () {
      try { await WR.hostApi("/api/admin/login", "POST", { username: document.getElementById("wr-u").value, password: document.getElementById("wr-p").value }); start(); }
      catch (e) { document.getElementById("wr-lerr").textContent = e.message; }
    };
    document.getElementById("wr-go").onclick = go;
    document.getElementById("wr-p").onkeydown = function (e) { if (e.key === "Enter") go(); };
  }
  document.getElementById("wr-logout").onclick = async function () { try { await WR.hostApi("/api/admin/logout", "POST", {}); } catch (e) { /* ignore */ } WR.live.stop(); boot(); };

  async function start() {
    await reloadCfg();
    document.getElementById("wr-logout").hidden = false;
    app.innerHTML = '<nav class="wr-ptabs" role="tablist"></nav><div class="wr-ppane" role="tabpanel"></div>';
    app.querySelector(".wr-ptabs").innerHTML = TABS.map(function (t) { return '<button type="button" role="tab" class="wr-ptab" data-t="' + t[0] + '">' + t[1] + "</button>"; }).join("");
    app.querySelector(".wr-ptabs").onclick = function (e) { var b = e.target.closest("[data-t]"); if (b) show(b.dataset.t); };
    if (offLive) offLive();
    var refresh = WR.debounce(function () { if (current && current.refresh) current.refresh(); }, 400);
    offLive = WR.live.on(async function (d) { if (d.config_seq !== cfg.config_seq) await reloadCfg().catch(function () {}); refresh(); });
    WR.live.start();
    show(tab);
  }

  function show(t) {
    tab = t;
    if (current && current.destroy) current.destroy();
    [].forEach.call(app.querySelectorAll(".wr-ptab"), function (b) { var on = b.dataset.t === t; b.classList.toggle("active", on); b.setAttribute("aria-selected", on); });
    var pane = app.querySelector(".wr-ppane"); pane.innerHTML = "";
    current = { overview: overview, register: register }[t](pane) || {};
  }

  function selectOptions(list, sel) { return list.map(function (o) { return '<option value="' + esc(o[0]) + '"' + (String(o[0]) === String(sel) ? " selected" : "") + ">" + esc(o[1]) + "</option>"; }).join(""); }
  var monthOpts = function (m) { return selectOptions(WR.MONTHS.map(function (n, i) { return [i + 1, n]; }), m); };
  var yearOpts = function (y) { var l = []; for (var i = y - 3; i <= y + 1; i++) l.push([i, i]); return selectOptions(l, y); };

  /* ---------------- overview: three numbers and two views, all from the real work rows ---------------- */
  var PALETTE = ["#118DFF", "#01B8AA", "#FE9666", "#A66999", "#F2C80F", "#FD625E", "#5F6B6D", "#8AD4EB", "#12A150", "#374649"];
  var fmtN = function (n) { return Number(n || 0).toLocaleString(); };
  function iso(d) { return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0"); }
  function nice(isoDate) { var p = isoDate.split("-"); return +p[2] + " " + WR.MONTHS[+p[1] - 1].slice(0, 3) + " " + p[0]; }

  function overview(pane) {
    var S = { preset: "month", from: "", to: "", project: "" }, chart = null, alive = true, seq = 0, firstLoad = true;
    function presetRange(p) {
      var t = new Date(cfg.today + "T00:00:00");
      if (p === "week") { var f = new Date(t); f.setDate(t.getDate() - ((t.getDay() + 6) % 7)); return [iso(f), cfg.today]; }
      return [cfg.today.slice(0, 8) + "01", cfg.today];
    }
    var r0 = presetRange("month"); S.from = r0[0]; S.to = r0[1];
    pane.innerHTML =
      '<div class="ov">' +
      '<div class="ov-filters"><div class="ov-f"><span>Period</span><div class="ov-seg" role="group" aria-label="Period">' +
      '<button type="button" data-p="week">This week</button><button type="button" data-p="month" class="on">This month</button><button type="button" data-p="custom">Custom</button></div></div>' +
      '<label class="ov-f"><span>From</span><input type="date" id="o-from"></label><label class="ov-f"><span>To</span><input type="date" id="o-to"></label>' +
      '<label class="ov-f"><span>Project</span><select id="o-proj"><option value="">All projects</option></select></label>' +
      '<span class="ov-grow"></span><button type="button" class="wr-b wr-b-primary" id="o-x">&#8681; Download Excel</button></div>' +
      '<div class="ov-msg" id="o-msg" hidden></div><div class="ov-body" id="o-body"></div></div>';
    var q = function (sel) { return pane.querySelector(sel); }, body = q("#o-body");
    q("#o-from").value = S.from; q("#o-to").value = S.to;

    function skeleton() {
      body.innerHTML = '<div class="ov-kpis"><div class="ov-kpi"><div class="sk" style="height:14px;width:55%"></div><div class="sk" style="height:38px;width:40%;margin-top:10px"></div><div class="sk" style="height:12px;width:70%;margin-top:10px"></div></div>' +
        '<div class="ov-kpi"><div class="sk" style="height:14px;width:50%"></div><div class="sk" style="height:38px;width:25%;margin-top:10px"></div><div class="sk" style="height:12px;width:65%;margin-top:10px"></div></div></div>' +
        '<div class="ov-grid"><div class="ov-card"><div class="sk" style="height:16px;width:50%;margin-bottom:14px"></div><div class="sk" style="height:190px;width:190px;border-radius:50%;margin:10px auto"></div></div>' +
        '<div class="ov-card"><div class="sk" style="height:16px;width:35%;margin-bottom:14px"></div><div class="sk" style="height:230px"></div></div></div>';
    }
    function setProjects(list) {
      var sel = q("#o-proj"), cur = S.project;
      sel.innerHTML = '<option value="">All projects</option>' + list.map(function (p) { return '<option value="' + esc(p) + '"' + (p.toLowerCase() === cur.toLowerCase() ? " selected" : "") + ">" + esc(p) + "</option>"; }).join("");
    }
    function render(d) {
      var k = d.kpis, period = nice(d.from) + (d.from === d.to ? "" : " – " + nice(d.to));
      var more = !!cfg.dataset_comment, dash = '<span class="wr-muted">—</span>';      // the server knows the dataset type and the comment
      var rows = d.recent.map(function (r) {
        return "<tr><td><b>" + esc(r.intern) + '</b></td><td class="nw">' + esc(r.date_display) + "</td><td>" + (r.project ? '<span class="ov-pill">' + esc(r.project) + "</span>" : '<span class="wr-muted">—</span>') + "</td>" +
          (more ? "<td>" + (r.dataset_type ? esc(r.dataset_type) : dash) + "</td>" : "") + "<td>" + (r.class_name ? '<span class="ov-cls">' + esc(r.class_name) + "</span>" : '<span class="wr-muted">—</span>') + '</td><td class="num">' + (r.annotation_count == null ? '<span class="wr-muted">—</span>' : "<b>" + fmtN(r.annotation_count) + "</b>") + "</td>" +
          (more ? '<td class="cm">' + (r.comment ? esc(r.comment) : dash) + "</td>" : "") + '<td class="wk">' + esc(r.work) + '</td><td class="nw">' + (r.duration ? esc(r.duration) : '<span class="wr-muted">—</span>') + "</td></tr>";
      }).join("");
      var legend = d.by_project.map(function (p, i) {
        return '<div><i style="background:' + PALETTE[i % PALETTE.length] + '"></i><span class="nm">' + esc(p.project) + '</span><b>' + fmtN(p.annotations) + '</b><span class="pc">' + p.percent.toFixed(1) + "%</span></div>";
      }).join("");
      body.innerHTML =
        '<div class="ov-kpis"><div class="ov-kpi"><div class="lbl">Total Team Annotations</div><div class="num">' + fmtN(k.total_annotations) + '</div><div class="sub">' +
        (k.total_annotations ? "Combined annotations submitted &middot; " + esc(period) : "No annotations submitted in this period") + "</div></div>" +
        '<div class="ov-kpi ov-kpi-2"><div class="lbl">Total Projects</div><div class="num">' + fmtN(k.total_projects) + '</div><div class="sub">Projects with submitted work</div></div></div>' +
        '<div class="ov-grid"><div class="ov-card"><h3>Annotations by project</h3><div class="ov-hint">Share of all annotations in the period</div>' +
        (d.by_project.length ? '<div class="ov-donut"><canvas id="o-c" aria-label="Annotations by project"></canvas></div><div class="ov-legend">' + legend + "</div>"
          : '<div class="ov-empty"><div class="ico">&#127849;</div><b>No annotations yet</b><span>The chart appears as soon as interns submit work with an annotation count.</span></div>') + "</div>" +
        '<div class="ov-card"><h3>Recent work submissions</h3><div class="ov-hint">Latest first</div>' +
        (d.recent.length ? '<div class="ov-tbl"><table><thead><tr><th>Intern</th><th>Date</th><th>Project</th>' + (more ? "<th>Dataset type</th>" : "") + '<th>Class</th><th class="num">Annotations</th>' + (more ? "<th>Comment</th>" : "") + '<th>Other works</th><th>Time</th></tr></thead><tbody>' + rows + "</tbody></table></div>"
          : '<div class="ov-empty"><div class="ico">&#128202;</div><b>No work submitted in this period</b><span>Try a wider date range or choose &ldquo;All projects&rdquo;.</span></div>') + "</div></div>";
      if (chart) { chart.destroy(); chart = null; }
      var cv = q("#o-c");
      if (cv && window.Chart) {
        var total = k.total_annotations;
        chart = new Chart(cv, { type: "doughnut",
          data: { labels: d.by_project.map(function (p) { return p.project; }), datasets: [{ data: d.by_project.map(function (p) { return p.annotations; }),
            backgroundColor: d.by_project.map(function (p, i) { return PALETTE[i % PALETTE.length]; }), borderColor: "#fff", borderWidth: 3, hoverOffset: 8 }] },
          options: { cutout: "64%", responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false },
            tooltip: { callbacks: { label: function (c) { var p = d.by_project[c.dataIndex]; return " " + fmtN(p.annotations) + " annotations (" + p.percent.toFixed(1) + "%)"; } } } } },
          plugins: [{ id: "center", afterDraw: function (ch) { var c = ch.ctx, a = ch.chartArea, x = (a.left + a.right) / 2, y = (a.top + a.bottom) / 2; c.save(); c.textAlign = "center";
            c.fillStyle = "#201f1e"; c.font = '600 26px "Segoe UI",system-ui,sans-serif'; c.fillText(fmtN(total), x, y + 4);
            c.fillStyle = "#605e5c"; c.font = '12px "Segoe UI",system-ui,sans-serif'; c.fillText("annotations", x, y + 22); c.restore(); } }] });
      }
    }
    async function load() {
      if (!alive) return;
      var mine = ++seq, msg = q("#o-msg");
      if (S.from > S.to) { msg.hidden = false; msg.textContent = "'From' must not be after 'To'."; return; }
      msg.hidden = true; body.classList.add("is-loading"); if (firstLoad) skeleton();
      try {
        var d = await WR.api("/admin/overview?from=" + S.from + "&to=" + S.to + (S.project ? "&project=" + encodeURIComponent(S.project) : ""));
        if (!alive || mine !== seq) return;
        firstLoad = false; setProjects(d.projects); render(d);
      } catch (e) {
        if (!alive || mine !== seq) return;
        if (e.status === 401) { boot(); return; }
        body.innerHTML = '<div class="ov-card"><div class="ov-empty"><div class="ico">&#9888;</div><b>Could not load the overview</b><span>' + esc(e.message) + '</span><button type="button" class="wr-b" id="o-retry">Try again</button></div></div>';
        var rt = q("#o-retry"); if (rt) rt.onclick = function () { firstLoad = true; load(); };
      }
      body.classList.remove("is-loading");
    }
    function setPreset(p) {
      S.preset = p;
      [].forEach.call(pane.querySelectorAll(".ov-seg button"), function (b) { b.classList.toggle("on", b.dataset.p === p); });
      if (p !== "custom") { var r = presetRange(p); S.from = r[0]; S.to = r[1]; q("#o-from").value = S.from; q("#o-to").value = S.to; load(); }
      else q("#o-from").focus();
    }
    pane.querySelector(".ov-seg").onclick = function (e) { var b = e.target.closest("[data-p]"); if (b) setPreset(b.dataset.p); };
    q("#o-from").onchange = q("#o-to").onchange = function () {
      if (!q("#o-from").value || !q("#o-to").value) return;
      S.from = q("#o-from").value; S.to = q("#o-to").value; S.preset = "custom";
      [].forEach.call(pane.querySelectorAll(".ov-seg button"), function (b) { b.classList.toggle("on", b.dataset.p === "custom"); }); load();
    };
    q("#o-proj").onchange = function () { S.project = this.value; load(); };
    q("#o-x").onclick = function () {
      location.href = WR.appBase + "/api/work-report/admin/export?from=" + S.from + "&to=" + S.to + (S.project ? "&project=" + encodeURIComponent(S.project) : "");
    };
    var off = WR.live.on(WR.debounce(function () { load(); }, 400));      // a new, edited or deleted report refreshes every number
    load();
    return { destroy: function () { alive = false; off(); if (chart) chart.destroy(); }, refresh: load };
  }

  function addRowDialog() {                       // the admin can write a row of work for ANY intern on ANY day
    var box = document.createElement("div"), form = null, ints = [];
    box.innerHTML = '<div class="wr-toolbar"><label>Intern<select id="a-i"><option value="">Loading…</option></select></label><label>Date<input type="date" id="a-d"></label></div><div id="a-f"></div>';
    var dlg = WR.dialog({ title: "Add a row of work", body: box, wide: true, sticky: true, actions: [{ label: "Close", onClick: function (close) { if (form && form.isDirty() && !confirm("Discard unsaved changes?")) return; if (form) form.destroy(); close(); } }] });
    var sel = box.querySelector("#a-i"), din = box.querySelector("#a-d"), holder = box.querySelector("#a-f");
    din.value = cfg.today; din.max = cfg.today;
    function mount() {
      if (form) { form.destroy(); form = null; }
      holder.innerHTML = "";
      var it = ints.filter(function (x) { return String(x.id) === sel.value; })[0];
      if (!it || !din.value) { holder.innerHTML = '<p class="wr-hint">Choose an intern and a date.</p>'; return; }
      form = WR.Form.mount(holder, { config: cfg, mode: "admin", intern: { id: it.id, name: it.name, code: it.code }, date: din.value, onSaved: function () { toast("Rows saved"); if (current && current.refresh) current.refresh(); } });
    }
    WR.api("/interns").then(function (d) {
      ints = d.interns.filter(function (i) { return !i.left; });
      sel.innerHTML = '<option value="">Choose intern…</option>' + ints.map(function (i) { return '<option value="' + i.id + '">' + esc(i.name) + " (" + esc(i.code) + ")</option>"; }).join("");
      mount();
    }).catch(function (e) { toast(e.message, true); });
    sel.onchange = din.onchange = function () {
      if (form && form.isDirty() && !confirm("Switching will discard what you typed. Continue?")) return;
      mount();
    };
  }

  /* ---------------- extra columns: the admin adds them, interns fill them on every row of work ---------------- */
  function columnDialog(mode, col, done) {
    var box = document.createElement("div"), edit = mode === "edit";
    box.className = "wr-colform";
    box.innerHTML = '<label>Column name<input id="c-name" maxlength="40" autocomplete="off" placeholder="e.g. Client, Batch ID, Quality"></label>' +
      '<label>What goes in it?<select id="c-kind"><option value="text">Text - interns type anything</option><option value="number">Number - only digits</option><option value="dropdown">Dropdown - interns pick from a list</option></select></label>' +
      '<label id="c-opt-l" hidden>Options <span class="wr-hint">(one per line)</span><textarea id="c-opt" rows="4" placeholder="Good&#10;Needs rework"></textarea></label>' +
      '<label class="wr-check"><input type="checkbox" id="c-req"> Interns must fill this column</label><div class="wr-error" id="c-err"></div>';
    var q = function (id) { return box.querySelector(id); };
    if (edit) { q("#c-name").value = col.name; q("#c-kind").value = col.kind; q("#c-opt").value = col.options.join("\n"); q("#c-req").checked = col.required; }
    var sync = function () { q("#c-opt-l").hidden = q("#c-kind").value !== "dropdown"; }; q("#c-kind").onchange = sync; sync();
    WR.dialog({ title: edit ? 'Edit column "' + col.name + '"' : "Add a column", body: box, actions: [{ label: "Cancel" }, { label: edit ? "Save" : "Add column", primary: true, onClick: async function (close) {
      var body = { name: q("#c-name").value.trim(), kind: q("#c-kind").value, options: q("#c-opt").value, required: q("#c-req").checked };
      try { await (edit ? WR.api("/admin/columns/" + col.id, "PUT", body) : WR.api("/admin/columns", "POST", body)); close(); toast(edit ? "Column updated" : 'Column "' + body.name + '" added'); done(); }
      catch (e) { q("#c-err").textContent = e.message; }
    } }] });
    setTimeout(function () { q("#c-name").focus(); }, 50);
  }

  function register(pane) {
    var reg;
    var after = async function () { await reloadCfg().catch(function () {}); reg.update(cfg); reg.reload(); };
    reg = WR.Register.mount(pane, {
      config: cfg, admin: true, notify: toast,
      onAddRow: addRowDialog,
      onColumn: function (mode, col) {
        if (mode === "delete") {
          if (!confirm('Delete the column "' + col.name + '" from the work sheet? Its values disappear from the sheet and the Excel.')) return;
          guard(function () { return WR.api("/admin/columns/" + col.id, "DELETE"); }).then(function (r) { if (r) { toast("Column deleted"); after(); } });
        } else columnDialog(mode, col, after);
      }
    });
    return { destroy: function () { reg.destroy(); }, refresh: function () { reg.update(cfg); reg.reload(); } };
  }

  boot();
})();
