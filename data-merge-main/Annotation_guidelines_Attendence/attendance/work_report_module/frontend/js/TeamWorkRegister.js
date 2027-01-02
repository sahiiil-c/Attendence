/* Team work sheet - the real entries, grouped day by day.
 *   Intern Name | Intern ID | Date | Project | Dataset type | Class | Annotation Count | Time | Comment | Other Works | Time | <the admin's columns>
 * Interns see only their own rows (the server enforces it).
 * The admin (opts.admin) edits the sheet directly: click any cell to change it, "+ Add row", "+ Add column",
 * delete a row with its x, and download the Excel.  Updates itself live. */
(function () {
  var WR = window.WR, esc = WR.esc;
  var DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

  function dayTitle(iso) {
    var p = iso.split("-"), d = new Date(+p[0], +p[1] - 1, +p[2]);
    return DAYS[d.getDay()] + ", " + p[2] + " " + WR.MONTHS[+p[1] - 1].slice(0, 3) + " " + p[0];
  }

  function mount(container, opts) {
    var cfg = opts.config, admin = !!opts.admin, ac = new AbortController(), alive = true, editing = null;
    var t = cfg.today.split("-");
    var fresh = function () { return { year: +t[0], month: +t[1], date: "", intern_id: "", q: "", order: "desc" }; };
    var F = fresh();
    var S = { rows: [], interns: [], view: "list", hist: null, loading: false, updated: null };
    var cols = function () { return cfg.columns || []; };
    var more = function () { return !!cfg.dataset_comment; };      // the server can store the dataset type and the comment
    var workCols = function () { return (more() ? 8 : 6) + cols().length; };
    var notify = function (m, bad) { (opts.notify || WR.toast)(m, bad); };

    container.innerHTML =
      '<div class="wr-reg">' +
      (admin ? '<div class="wr-actions"><button type="button" class="wr-b wr-b-primary" data-act="addrow">+ Add row</button>' +
        '<button type="button" class="wr-b" data-act="addcol">+ Add column</button><span class="wr-hint">Click any cell to change it. Press Enter to save, Esc to cancel.</span>' +
        '<span class="wr-spacer"></span><button type="button" class="wr-b" data-act="download">&#8681; Download Excel</button></div>' : "") +
      '<form class="wr-filters" onsubmit="return false">' +
      '<label>Month<select data-f="month">' + WR.MONTHS.map(function (m, i) { return '<option value="' + (i + 1) + '">' + m + "</option>"; }).join("") + "</select></label>" +
      '<label>Year<select data-f="year"></select></label>' +
      '<label>Day<input type="date" data-f="date"></label>' +
      (admin ? '<label>Intern<select data-f="intern_id"><option value="">All interns</option></select></label>' : "") +
      '<label class="wr-grow">Search<input type="search" data-f="q" placeholder="' + (admin ? "Name, ID, project, work…" : "Search your work…") + '" autocomplete="off"></label>' +
      '<label>Order<select data-f="order"><option value="desc">Newest first</option><option value="asc">Oldest first</option></select></label>' +
      '<button type="button" class="wr-b" data-act="reset">Reset</button></form>' +
      '<div class="wr-formula"><span class="wr-fx">fx</span><span class="wr-fxt"></span></div>' +
      '<div class="wr-summary"></div><div class="wr-tablewrap"></div><datalist id="wr-reg-proj"></datalist><datalist id="wr-reg-cls"></datalist><datalist id="wr-reg-ds"></datalist></div>';
    var R = { filters: container.querySelector(".wr-filters"), fx: container.querySelector(".wr-fxt"), summary: container.querySelector(".wr-summary"),
              wrap: container.querySelector(".wr-tablewrap"), list: container.querySelector("#wr-reg-proj"), clist: container.querySelector("#wr-reg-cls"), dlist: container.querySelector("#wr-reg-ds") };
    var FX_HINT = "Click any row to read its full details here.";
    R.fx.textContent = FX_HINT;
    var ySel = R.filters.querySelector('[data-f="year"]');
    for (var y = +t[0] - 3; y <= +t[0] + 1; y++) ySel.add(new Option(y, y));

    function fillSuggestions() {
      R.list.innerHTML = (cfg.project_suggestions || []).map(function (p) { return '<option value="' + esc(p) + '">'; }).join("");
      R.dlist.innerHTML = (cfg.dataset_suggestions || []).map(function (p) { return '<option value="' + esc(p) + '">'; }).join("");
      R.clist.innerHTML = (cfg.class_suggestions || []).map(function (p) { return '<option value="' + esc(p) + '">'; }).join("");
    }
    function syncControls() {
      Object.keys(F).forEach(function (k) { var el = R.filters.querySelector('[data-f="' + k + '"]'); if (el && el.value !== String(F[k])) el.value = F[k]; });
      ["month", "year"].forEach(function (k) { R.filters.querySelector('[data-f="' + k + '"]').disabled = !!F.date; });
    }
    function fillInterns() {
      var sel = R.filters.querySelector('[data-f="intern_id"]'); if (!sel) return; var cur = sel.value;
      sel.innerHTML = '<option value="">All interns</option>' + S.interns.map(function (i) { return '<option value="' + i.id + '">' + esc(i.name) + " (" + esc(i.code) + ")" + (i.left ? " - left" : "") + "</option>"; }).join("");
      sel.value = cur;
    }
    function qs() {
      var p = new URLSearchParams(); p.set("entries", "1"); p.set("missing", "1");
      if (F.date) p.set("date", F.date); else { p.set("year", F.year); p.set("month", F.month); }
      ["intern_id", "q", "order"].forEach(function (k) { if (F[k]) p.set(k, F[k]); });
      return p.toString();
    }

    /* ---------- the sheet ---------- */
    function workOf(t) {                                  // older reports may still carry a category / extra fields / free-text annotation
      var w = (t.category && t.description ? t.category + " - " : "") + (t.description || t.category || "");
      if (t.annotation && t.annotation_count == null) w = t.annotation + (w ? " - " + w : "");
      var bits = (t.metrics || []).filter(function (m) { return m.display; }).map(function (m) { return m.label + ": " + m.display; });
      return w + (bits.length ? " [" + bits.join("; ") + "]" : "");
    }
    function ed(f, cls, value) { return '<td class="' + cls + (admin ? " wr-ed" : "") + '" data-f="' + f + '"' + (admin ? ' title="Click to edit"' : "") + ">" + esc(value) + "</td>"; }
    function taskCells(t) {
      return ed("project", "left wr-proj", t.project) + (more() ? ed("dataset_type", "left wr-cls", t.dataset_type) : "") + ed("class_name", "left wr-cls", t.class_name) + ed("annotation_count", "wr-cnt", t.annotation_count == null ? "" : t.annotation_count) + ed("annotation_time", "wr-tm", t.annotation_time) + (more() ? ed("comment", "left wr-cm", t.comment) : "") +
        ed("description", "wr-work left", workOf(t)) + ed("work_time", "wr-tm", t.work_time) +
        cols().map(function (c) { return ed("x:" + c.id, "left wr-xc", (t.extras || {})[c.id] || ""); }).join("");
    }
    function headCells(o) {
      var h = (o.noIntern ? ["Date"] : ["Intern Name", "Intern ID", "Date"]).concat(more() ? ["Project", "Dataset Type", "Class", "Annotation Count", "Time", "Comment", "Other Works", "Time"] : ["Project", "Class", "Annotation Count", "Time", "Other Works", "Time"]).map(function (c) { return "<th>" + c + "</th>"; }).join("");
      h += cols().map(function (c) {
        return "<th>" + esc(c.name) + (c.required ? " *" : "") + (admin ? ' <span class="wr-colctl"><button type="button" data-act="coledit" data-id="' + c.id + '" title="Edit column">&#9998;</button><button type="button" data-act="coldel" data-id="' + c.id + '" title="Delete column">&times;</button></span>' : "") + "</th>";
      }).join("");
      return h + (admin && !o.noIntern ? '<th class="wr-delh"></th>' : "");
    }

    function sheetHtml(rows, o) {
      o = o || {};
      var n = (o.noIntern ? 1 : 3) + workCols() + (admin && !o.noIntern ? 1 : 0);
      var h = '<table class="wr-sheet"><thead><tr class="wr-heads">' + headCells(o) + "</tr></thead><tbody>";
      if (!rows.length) return h + '<tr><td colspan="' + n + '" class="wr-empty">' + (o.noIntern ? "No work recorded yet." : "No work entries match these filters.") + "</td></tr></tbody></table>";
      var last = null;
      rows.forEach(function (r, i) {
        if (!o.noIntern && r.date !== last) {                         // a banner row per day, like a section in the Excel export
          last = r.date;
          var day = rows.filter(function (x) { return x.date === r.date; }), miss = day.filter(function (x) { return x.missing; }).length, cnt = day.length - miss, wk = new Date(r.date + "T00:00:00").getDay(); wk = wk === 0 || wk === 6;
          h += '<tr class="wr-day' + (wk ? " wr-wkend" : "") + (r.date === cfg.today ? " wr-todayrow" : "") + '"><td colspan="' + n + '">' + esc(dayTitle(r.date)) + (r.date === cfg.today ? " &nbsp;(today)" : "") +
            (admin ? ' <span class="wr-daysum">&mdash; ' + (miss ? cnt + " filled, " + miss + " not filled" : cnt + " intern" + (cnt === 1 ? "" : "s")) + "</span>" : "") + "</td></tr>";
        }
        var tasks = r.tasks.length ? r.tasks : [{ extras: {} }], span = tasks.length;
        tasks.forEach(function (tk, k) {                                // one table row per row of work, like the Excel export
          h += '<tr class="wr-row' + (r.mine ? " wr-mine" : "") + (k ? " wr-cont" : "") + '" data-i="' + i + '" data-k="' + k + '">';
          if (k === 0) {
            h += (o.noIntern ? "" : '<td class="left" rowspan="' + span + '"><button type="button" class="wr-link" data-act="history" data-id="' + r.intern_id + '" title="View the work history">' + esc(r.name) + "</button>" + (r.left ? ' <small class="wr-muted">(left)</small>' : "") + '</td><td rowspan="' + span + '">' + esc(r.code) + "</td>") +
              '<td rowspan="' + span + '">' + esc(r.date_display) + (o.noIntern ? ' <small class="wr-muted">' + esc(r.weekday) + "</small>" : "") + "</td>";
          }
          if (r.missing) h += '<td class="wr-missing" colspan="' + workCols() + '">Data not filled</td>';
          else h += taskCells(tk);
          if (admin && !o.noIntern) h += '<td class="wr-delc">' + (tk.id ? '<button type="button" class="wr-rowdel" data-act="deltask" title="Delete this row of work">&times;</button>' : "") + "</td>";
          h += "</tr>";
        });
      });
      return h + "</tbody></table>";
    }

    function paintSummary(extra) {
      var interns = {}, missing = 0; S.rows.forEach(function (r) { if (r.missing) missing++; else interns[r.intern_id] = 1; });
      var entries = S.rows.reduce(function (n, r) { return n + r.tasks.length; }, 0);
      R.summary.innerHTML = (extra != null ? extra : '<span class="wr-chip"><b>' + entries + "</b> row" + (entries === 1 ? "" : "s") + " of work</span>" +
        (admin ? '<span class="wr-chip"><b>' + Object.keys(interns).length + "</b> intern" + (Object.keys(interns).length === 1 ? "" : "s") + "</span>" : "") +
        (missing ? '<span class="wr-chip wr-chip-bad"><b>' + missing + "</b> day" + (missing === 1 ? "" : "s") + " data not filled</span>" : "")) +
        '<span class="wr-spacer"></span><span class="wr-updated">' + (S.updated ? "Updated " + S.updated : "") + "</span>";
    }
    function paintList() {
      R.filters.hidden = false; paintSummary();
      var keep = R.wrap.scrollTop, keepX = R.wrap.scrollLeft;
      R.wrap.innerHTML = S.loading && !S.rows.length ? '<p class="wr-hint" style="padding:12px">Loading…</p>' : sheetHtml(S.rows);
      R.wrap.scrollTop = keep; R.wrap.scrollLeft = keepX;
    }
    async function loadList() {
      if (!alive || S.view !== "list" || editing) return;
      S.loading = true;
      try {
        var d = await WR.api("/register?" + qs());
        if (!alive) return;
        S.rows = d.rows; S.updated = new Date().toLocaleTimeString();
      } catch (e) { R.wrap.innerHTML = '<p class="wr-error" style="padding:12px">' + esc(e.message) + "</p>"; S.loading = false; return; }
      S.loading = false; paintList();
    }
    async function loadInterns() { try { var d = await WR.api("/interns"); S.interns = d.interns; fillInterns(); } catch (e) { /* ignore */ } }

    /* ---------- one intern's history ---------- */
    async function openHistory(id, more) {
      S.view = "history"; R.filters.hidden = true;
      if (!more) { S.hist = { id: id, rows: [], offset: 0, done: false }; R.wrap.innerHTML = '<p class="wr-hint" style="padding:12px">Loading…</p>'; }
      try {
        var d = await WR.api("/history/" + id + "?limit=60&offset=" + S.hist.offset);
        S.hist.intern = d.intern; S.hist.rows = S.hist.rows.concat(d.rows.filter(function (r) { return r.tasks.length; })); S.hist.offset += d.rows.length; S.hist.done = d.rows.length < 60;
      } catch (e) { R.wrap.innerHTML = '<p class="wr-error" style="padding:12px">' + esc(e.message) + "</p>"; return; }
      var h = S.hist, i = h.intern;
      paintSummary('<span class="wr-chip"><b>' + h.rows.length + "</b> day" + (h.rows.length === 1 ? "" : "s") + " with work</span>");
      R.wrap.innerHTML = '<div class="wr-hist-head"><button type="button" class="wr-b" data-act="back">&larr; Back to sheet</button><h3>Work history &mdash; ' + esc(i.name) + " (" + esc(i.code) + ")" + (i.left ? ' <small class="wr-muted">left</small>' : "") + "</h3></div>" +
        sheetHtml(h.rows.map(function (r) { return Object.assign({ mine: !!(cfg.me && cfg.me.id === r.intern_id) }, r); }), { noIntern: true }) +
        (h.done ? "" : '<p class="wr-more"><button type="button" class="wr-b" data-act="more">Load older records</button></p>');
    }

    /* ---------- admin: edit a cell in place ---------- */
    function colById(id) { return cols().filter(function (c) { return String(c.id) === String(id); })[0]; }
    function valueOf(tk, f) { return f.indexOf("x:") === 0 ? (tk.extras || {})[f.slice(2)] || "" : tk[f] || ""; }
    function payload(row, mutate) {
      return row.tasks.map(function (tk, k) {
        var o = { id: tk.id, project: tk.project || "", class_name: tk.class_name || "", annotation_count: tk.annotation_count == null ? null : tk.annotation_count, annotation: tk.annotation || "", dataset_type: tk.dataset_type || "", comment: tk.comment || "",
          annotation_time: tk.annotation_time || "", description: tk.description || "", work_time: tk.work_time || "", extras: Object.assign({}, tk.extras || {}) };
        return mutate ? mutate(o, k) : o;
      }).filter(Boolean);
    }
    async function saveRow(row, tasks, okMsg) {
      try {
        await WR.api("/admin/reports/" + row.intern_id + "/" + row.date, "PUT", { tasks: tasks });
        notify(okMsg || "Saved");
      } catch (e) { notify(e.message, true); }
      editing = null; loadList();
    }
    function startEdit(td) {
      if (editing) return;
      var tr = td.closest("tr"), row = S.rows[+tr.dataset.i], tk = row && row.tasks[+tr.dataset.k], f = td.dataset.f;
      if (!tk || !tk.id) return;
      var val = valueOf(tk, f), c = f.indexOf("x:") === 0 ? colById(f.slice(2)) : null, ctl;
      if (c && c.kind === "dropdown") {
        ctl = document.createElement("select");
        var opts2 = c.options.slice(); if (val && opts2.indexOf(val) < 0) opts2.push(val);
        ctl.innerHTML = '<option value="">—</option>' + opts2.map(function (o) { return '<option value="' + esc(o) + '"' + (o === val ? " selected" : "") + ">" + esc(o) + "</option>"; }).join("");
      } else if (f === "description" || f === "comment") { ctl = document.createElement("textarea"); ctl.rows = 3; ctl.value = val; if (f === "comment") ctl.maxLength = 500; }
      else {
        ctl = document.createElement("input"); ctl.type = f === "annotation_count" || (c && c.kind === "number") ? "number" : "text";
        if (f === "annotation_count") { ctl.min = 0; ctl.step = 1; } else if (ctl.type === "number") ctl.step = "any";
        ctl.value = val; ctl.maxLength = f === "project" || f === "class_name" || f === "dataset_type" ? 80 : 200;
        if (f === "project") ctl.setAttribute("list", "wr-reg-proj"); if (f === "class_name") ctl.setAttribute("list", "wr-reg-cls"); if (f === "dataset_type") ctl.setAttribute("list", "wr-reg-ds");
      }
      ctl.className = "wr-cell-in"; td.classList.add("wr-editing"); td.textContent = ""; td.appendChild(ctl); ctl.focus(); if (ctl.select && ctl.tagName !== "SELECT") ctl.select();
      editing = { td: td, ctl: ctl, row: row, k: +tr.dataset.k, f: f, tk: tk, cancel: false };
      var done = function () {
        var e = editing; if (!e || e.finishing) return; e.finishing = true;
        var v = e.ctl.value.trim();
        if (e.cancel || v === String(valueOf(e.tk, e.f)).trim()) { editing = null; paintList(); return; }
        saveRow(e.row, payload(e.row, function (o, k) {
          if (k === e.k) { if (e.f.indexOf("x:") === 0) { if (v) o.extras[e.f.slice(2)] = v; else delete o.extras[e.f.slice(2)]; } else o[e.f] = v; }
          return o;
        }));
      };
      ctl.addEventListener("keydown", function (ev) {
        if (ev.key === "Escape") { editing.cancel = true; ctl.blur(); }
        else if (ev.key === "Enter" && !(ev.shiftKey && ctl.tagName === "TEXTAREA")) { ev.preventDefault(); ctl.blur(); }
      });
      ctl.addEventListener("blur", done);
      if (ctl.tagName === "SELECT") ctl.addEventListener("change", function () { ctl.blur(); });
    }

    /* ---------- events ---------- */
    var typing = WR.debounce(function () { F.q = R.filters.querySelector('[data-f="q"]').value.trim(); loadList(); }, 300);
    R.filters.addEventListener("input", function (e) { if (e.target.dataset.f === "q") typing(); }, { signal: ac.signal });
    R.filters.addEventListener("change", function (e) {
      var k = e.target.dataset.f; if (!k || k === "q") return;
      F[k] = e.target.value; if (k === "month" || k === "year") F[k] = +F[k];
      syncControls(); loadList();
    }, { signal: ac.signal });
    container.addEventListener("click", function (e) {
      var b = e.target.closest("[data-act]");
      if (!b) {
        var tr = e.target.closest("tr.wr-row"); if (!tr) return;
        var row = (S.view === "list" ? S.rows : S.hist.rows)[+tr.dataset.i]; if (!row) return;
        [].forEach.call(container.querySelectorAll("tr.wr-sel"), function (x) { x.classList.remove("wr-sel"); });
        [].forEach.call(container.querySelectorAll('tr.wr-row[data-i="' + tr.dataset.i + '"]'), function (x) { x.classList.add("wr-sel"); });
        R.fx.textContent = row.name + " (" + row.code + ") - " + row.date_display + (row.missing ? "\nPresent, but the work report data is not filled for this day." : row.tasks.length ? "\n" + row.tasks.map(function (tk, i) {
          var ex = cols().map(function (c) { var v = (tk.extras || {})[c.id]; return v ? c.name + ": " + v : ""; }).filter(Boolean).join(" | ");
          return (row.tasks.length > 1 ? (i + 1) + ". " : "") + tk.text + (ex ? " | " + ex : "");
        }).join("\n") : "");
        var td = e.target.closest("td.wr-ed"); if (td && admin && S.view === "list") startEdit(td);
        return;
      }
      var act = b.dataset.act;
      if (act === "reset") { F = fresh(); syncControls(); loadList(); }
      else if (act === "history") openHistory(+b.dataset.id);
      else if (act === "back") { S.view = "list"; paintList(); loadList(); }
      else if (act === "more") openHistory(S.hist.id, true);
      else if (act === "addrow" && opts.onAddRow) opts.onAddRow();
      else if (act === "addcol" && opts.onColumn) opts.onColumn("new");
      else if (act === "coledit" && opts.onColumn) opts.onColumn("edit", colById(b.dataset.id));
      else if (act === "coldel" && opts.onColumn) opts.onColumn("delete", colById(b.dataset.id));
      else if (act === "download") {                      // the period chosen in the filters (one day, or the whole month)
        var from, to;
        if (F.date) { from = to = F.date; }
        else { var mm = String(F.month).padStart(2, "0"); from = F.year + "-" + mm + "-01"; to = F.year + "-" + mm + "-" + String(new Date(F.year, F.month, 0).getDate()).padStart(2, "0"); }
        location.href = WR.appBase + "/api/work-report/admin/export?from=" + from + "&to=" + to;
      }
      else if (act === "deltask") {
        var tr2 = b.closest("tr"), row2 = S.rows[+tr2.dataset.i], k2 = +tr2.dataset.k; if (!row2) return;
        if (!confirm("Delete this row of work (" + row2.name + ", " + row2.date_display + ")?")) return;
        saveRow(row2, payload(row2, function (o, k) { return k === k2 ? null : o; }), "Row deleted");
      }
    }, { signal: ac.signal });

    var refresh = WR.debounce(function () {
      if (!alive || editing) return;
      if (S.view === "list") loadList(); else if (S.hist) { S.hist.rows = []; S.hist.offset = 0; openHistory(S.hist.id); }
    }, 350);
    var off = WR.live.on(function () { refresh(); });          // pushed by the server whenever anyone submits / the admin changes something

    fillSuggestions(); syncControls(); paintSummary(""); R.wrap.innerHTML = '<p class="wr-hint" style="padding:12px">Loading…</p>';
    loadInterns(); loadList();
    return {
      reload: function () { refresh(); },
      period: function () { return { year: +F.year, month: +F.month }; },
      update: function (next) { cfg = next; fillSuggestions(); if (S.view === "list" && !editing) paintList(); },
      destroy: function () { alive = false; off(); ac.abort(); container.innerHTML = ""; }
    };
  }

  WR.Register = { mount: mount };
})();
