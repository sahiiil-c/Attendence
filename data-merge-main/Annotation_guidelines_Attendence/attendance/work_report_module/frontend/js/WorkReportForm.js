/* Work Report form - one ROW per piece of work:
 *   [ Project ] [ Dataset type ] [ Class ] [ Annotation count ] [ Time ] [ Comment ] [ Other works ] [ Time ] [ the admin's extra columns ... ]
 * Project and Class are plain text (what was typed before is suggested), the count is a whole number.  The times are free
 * text ("2 hrs", "10:00 - 12:30").
 * Add as many rows as needed.  Name, ID and date come from the login.  One report per day: submitting again updates it. */
(function () {
  var WR = window.WR, esc = WR.esc, uid = 0;

  function blank(project) { return { id: null, project: project || "", dataset_type: "", comment: "", class_name: "", annotation_count: "", annotation: "", annotation_time: "", description: "", work_time: "", extras: {} }; }
  function clean(r) {
    var ex = {};
    Object.keys(r.extras || {}).forEach(function (k) { var v = String(r.extras[k] == null ? "" : r.extras[k]).trim(); if (v) ex[k] = v; });
    return { id: r.id, project: r.project.trim(), dataset_type: r.dataset_type.trim(), comment: r.comment.trim(), class_name: r.class_name.trim(), annotation_count: String(r.annotation_count).trim() === "" ? null : String(r.annotation_count).trim(),
      annotation: r.annotation, annotation_time: r.annotation_time.trim(), description: r.description.trim(), work_time: r.work_time.trim(), extras: ex };
  }
  function norm(rows) {            // what is sent / compared; a row with nothing typed is ignored (a project alone does not count)
    return rows.map(clean).filter(function (r) { return r.class_name || r.annotation_count !== null || r.annotation_time || r.comment || r.description || r.work_time || Object.keys(r.extras).length; });
  }

  function mount(container, opts) {
    var cfg = opts.config, admin = opts.mode === "admin", ac = new AbortController(), listId = "wr-proj-" + (++uid);
    var S = { loadSeq: 0, date: opts.date || cfg.today, who: opts.intern || cfg.me, report: null, status: null, absent: false, busy: false, rows: [blank()], orig: "[]" };
    var maxRows = function () { return cfg.report.max_tasks_per_day || 10; };
    var cols = function () { return cfg.columns || []; };
    var more = function () { return !!cfg.dataset_comment; };      // the server can store the dataset type and the comment

    container.innerHTML =
      '<div class="wr-rowsform">' +
      '<div class="wr-sline"><span class="wr-ident-line"></span><span class="wr-snote" aria-live="polite"></span></div>' +
      '<div class="wr-rgrid wr-rhead"></div>' +
      '<div class="wr-rows"></div>' +
      '<datalist id="' + listId + '"></datalist><datalist id="' + listId + 'c"></datalist><datalist id="' + listId + 'd"></datalist>' +
      '<div class="wr-rfoot"><button type="button" class="wr-b wr-b-sm wr-addrow" data-cz="wr_add" data-cz-only="rename">+ Add row</button>' +
      '<span class="wr-spacer"></span><button type="button" class="wr-b wr-b-primary wr-b-lg wr-ssubmit">Submit</button></div>' +
      '<div class="wr-msg" aria-live="polite"></div></div>';
    var R = { form: container.querySelector(".wr-rowsform"), ident: container.querySelector(".wr-ident-line"), note: container.querySelector(".wr-snote"), head: container.querySelector(".wr-rhead"),
              rows: container.querySelector(".wr-rows"), list: container.querySelector("datalist"), clist: container.querySelectorAll("datalist")[1], dlist: container.querySelectorAll("datalist")[2], add: container.querySelector(".wr-addrow"),
              btn: container.querySelector(".wr-ssubmit"), msg: container.querySelector(".wr-msg") };

    function template() {                                   // one grid for the heading and every row
      return "minmax(100px,.8fr) " + (more() ? "minmax(95px,.7fr) " : "") + "minmax(85px,.7fr) minmax(84px,.5fr) minmax(68px,.34fr) " + (more() ? "minmax(120px,1.1fr) " : "") + "minmax(140px,1.6fr) minmax(68px,.34fr)" + cols().map(function () { return " minmax(110px,.7fr)"; }).join("") + " 34px";
    }
    function dirty() { return JSON.stringify(norm(S.rows)) !== S.orig; }

    function paintHead() {
      R.form.style.setProperty("--wr-cols", template());
      R.head.innerHTML = '<span data-cz="wr_h_proj" data-cz-only="rename">Project</span>' + (more() ? '<span data-cz="wr_h_ds" data-cz-only="rename">Dataset type</span>' : "") + '<span data-cz="wr_h_class" data-cz-only="rename">Class</span><span data-cz="wr_h_ann" data-cz-only="rename">Annotation count</span><span data-cz="wr_h_at" data-cz-only="rename">Time</span>' + (more() ? '<span data-cz="wr_h_cm" data-cz-only="rename">Comment</span>' : "") +
        '<span data-cz="wr_h_work" data-cz-only="rename">Other works</span><span data-cz="wr_h_wt" data-cz-only="rename">Time</span>' +
        cols().map(function (c) { return "<span>" + esc(c.name) + (c.required ? ' <b class="wr-req" title="Required">*</b>' : "") + "</span>"; }).join("") + "<span></span>";
      R.list.innerHTML = (cfg.project_suggestions || []).map(function (p) { return '<option value="' + esc(p) + '">'; }).join("");
      R.dlist.innerHTML = (cfg.dataset_suggestions || []).map(function (p) { return '<option value="' + esc(p) + '">'; }).join("");
      R.clist.innerHTML = (cfg.class_suggestions || []).map(function (p) { return '<option value="' + esc(p) + '">'; }).join("");
    }
    function paintIdent() {
      var me = S.who || {}, date = "<b>" + WR.fmtDate(S.date) + "</b>";
      if (!admin) date = '<input type="date" class="wr-datein" aria-label="Report date" title="Choose the day" min="' + esc(cfg.me.min_date) + '" max="' + esc(cfg.me.max_date) + '" value="' + esc(S.date) + '">';
      R.ident.innerHTML = "<b>" + esc(me.name) + '</b> <span class="wr-muted">(' + esc(me.code) + ")</span> &nbsp;&middot;&nbsp; Date: " + date;
      var din = R.ident.querySelector(".wr-datein"), typed = false;
      if (!din) return;
      var pick = function () {
        typed = false;
        if (din.value === S.date) return;
        if (!din.value || din.value < din.min || din.value > din.max) {
          din.value = S.date; say("You can report only from " + WR.fmtDate(din.min) + " to " + WR.fmtDate(din.max) + ".", "bad"); return;
        }
        if (dirty() && !confirm("Switching the day will discard what you typed. Continue?")) { din.value = S.date; return; }
        S.date = din.value; load();
      };
      din.onclick = function () { try { din.showPicker(); } catch (e) { /* older browser: its own calendar icon still works */ } };
      din.onkeydown = function (e) { if (e.key === "Enter") pick(); else if (e.key !== "Tab") typed = true; };      // while typing a date, wait until it is complete
      din.onchange = function () { if (!typed) pick(); };
      din.onblur = function () { if (typed) pick(); };
    }
    function paintNote() {
      var late = !admin && S.date !== cfg.today, h = "";
      if (S.absent) h = '<span class="wr-note wr-note-bad">Marked <b>Absent</b> by the admin - please contact the admin.</span>';
      else if (S.status === "Submitted" || S.status === "Submitted (Late)") h = '<span class="wr-note wr-note-ok">Already submitted - change any row and press Update.</span>';
      else if (late) h = '<span class="wr-note">Earlier day - this will be saved as a late entry.</span>';
      R.note.innerHTML = h;
    }
    function paintBtn() {
      var done = S.status === "Submitted" || S.status === "Submitted (Late)";
      R.btn.textContent = S.busy ? "Saving…" : admin ? "Save" : done ? "Update" : "Submit";
      R.btn.disabled = S.busy || S.absent; R.add.disabled = S.busy || S.absent || S.rows.length >= maxRows();
    }
    function say(html, kind) { R.msg.className = "wr-msg " + (kind || ""); R.msg.innerHTML = html || ""; }

    function extraInput(c, r, i, dis) {
      var v = (r.extras || {})[c.id] || "", label = esc(c.name) + ", row " + (i + 1);
      if (c.kind === "dropdown") {
        var opts = c.options.slice(); if (v && opts.indexOf(v) < 0) opts.push(v);
        return '<select class="wr-in" data-x="' + c.id + '" aria-label="' + label + '"' + dis + '><option value="">—</option>' + opts.map(function (o) { return '<option value="' + esc(o) + '"' + (o === v ? " selected" : "") + ">" + esc(o) + "</option>"; }).join("") + "</select>";
      }
      return '<input class="wr-in" data-x="' + c.id + '" type="' + (c.kind === "number" ? "number" : "text") + '"' + (c.kind === "number" ? ' step="any"' : ' maxlength="200"') + ' aria-label="' + label + '" value="' + esc(v) + '"' + dis + ">";
    }
    function paintRows(focusLast) {
      paintHead();
      R.rows.innerHTML = S.rows.map(function (r, i) {
        var dis = S.busy || S.absent ? " disabled" : "";
        return '<div class="wr-rgrid wr-rrow" data-i="' + i + '">' +
          '<input class="wr-in wr-proj" data-k="project" list="' + listId + '" maxlength="80" placeholder="e.g. PNB Annotation" autocomplete="off" aria-label="Project, row ' + (i + 1) + '" value="' + esc(r.project) + '"' + dis + ">" +
          (more() ? '<input class="wr-in" data-k="dataset_type" list="' + listId + 'd" maxlength="80" placeholder="e.g. Images" autocomplete="off" aria-label="Dataset type, row ' + (i + 1) + '" value="' + esc(r.dataset_type) + '"' + dis + ">" : "") +
          '<input class="wr-in" data-k="class_name" list="' + listId + 'c" maxlength="80" placeholder="e.g. person" autocomplete="off" aria-label="Class, row ' + (i + 1) + '" value="' + esc(r.class_name) + '"' + dis + ">" +
          '<input class="wr-in" data-k="annotation_count" type="number" min="0" step="1" inputmode="numeric" placeholder="e.g. 100" aria-label="Annotation count, row ' + (i + 1) + '" value="' + esc(r.annotation_count) + '"' + dis + ">" +
          '<input class="wr-in" data-k="annotation_time" maxlength="40" placeholder="e.g. 2 hrs" aria-label="Annotation time, row ' + (i + 1) + '" value="' + esc(r.annotation_time) + '"' + dis + ">" +
          (more() ? '<textarea class="wr-in wr-cmt" data-k="comment" rows="2" maxlength="500" placeholder="Comment on the annotation" aria-label="Comment, row ' + (i + 1) + '"' + dis + ">" + esc(r.comment) + "</textarea>" : "") +
          '<textarea class="wr-in" data-k="description" rows="2" maxlength="' + cfg.report.description_max_length + '" placeholder="Any other work you did" aria-label="Other works, row ' + (i + 1) + '"' + dis + ">" + esc(r.description) + "</textarea>" +
          '<input class="wr-in" data-k="work_time" maxlength="40" placeholder="e.g. 1 hr" aria-label="Other works time, row ' + (i + 1) + '" value="' + esc(r.work_time) + '"' + dis + ">" +
          cols().map(function (c) { return extraInput(c, r, i, dis); }).join("") +
          '<button type="button" class="wr-b wr-b-sm wr-rdel" data-act="del" title="Remove this row" aria-label="Remove row ' + (i + 1) + '"' + (S.rows.length < 2 ? " disabled" : "") + dis + ">&times;</button></div>";
      }).join("");
      if (focusLast) { var l = R.rows.querySelector(".wr-rrow:last-child .wr-in"); if (l) l.focus(); }
      paintBtn();
    }
    function lastProject() { return S.rows.length ? S.rows[S.rows.length - 1].project : ""; }

    async function load() {
      var seq = ++S.loadSeq;
      S.busy = true; say(""); paintIdent(); paintBtn();
      try {
        var d = await WR.api(admin ? "/admin/reports/" + S.who.id + "/" + S.date : "/me/report?date=" + encodeURIComponent(S.date));
        if (seq !== S.loadSeq) return;
        S.report = d.report; S.status = d.report ? d.report.status : null; S.absent = !admin && S.status === "Absent";
        var tasks = d.report ? d.report.tasks : [];
        S.rows = tasks.length ? tasks.map(function (t) {
          // reports made with the older single-box form keep their text in the Work column
          return { id: t.id, project: t.project || "", dataset_type: t.dataset_type || "", comment: t.comment || "", class_name: t.class_name || "", annotation_count: t.annotation_count == null ? "" : t.annotation_count, annotation: t.annotation || "",
            annotation_time: t.annotation_time || "", description: t.description || "", work_time: t.work_time || "", extras: Object.assign({}, t.extras || {}) };
        }) : [blank()];
        S.orig = JSON.stringify(norm(S.rows));
      } catch (e) { say(esc(e.message), "bad"); }
      S.busy = false; paintIdent(); paintNote(); paintRows();
    }

    function check(tasks) {                                  // friendly checks before sending (the server checks again)
      for (var i = 0; i < tasks.length; i++) {
        var t = tasks[i], n = "Row " + (i + 1) + ": ";
        if (!t.annotation && t.annotation_count === null && !t.description) return n + "write the annotation count or the other works you did.";
        if (t.annotation_count !== null && !/^\d{1,7}$/.test(t.annotation_count)) return n + "the annotation count must be a whole number.";
        if (!admin && !t.project) return n + "write the project.";
        if (!admin && t.annotation_count && !t.class_name) return n + "write the class you annotated.";
        if (!admin) for (var j = 0; j < cols().length; j++) { var c = cols()[j]; if (c.required && !t.extras[c.id]) return n + "fill in " + c.name + "."; }
      }
      return "";
    }
    async function submit() {
      if (S.busy || S.absent) return;
      var tasks = norm(S.rows);
      if (!tasks.length && !admin) { say("Please fill at least one row: the project, and the class with its annotation count or the other works you did.", "bad"); var f = R.rows.querySelector(".wr-in"); if (f) f.focus(); return; }
      var problem = check(tasks);
      if (problem) { say(esc(problem), "bad"); return; }
      S.busy = true; paintRows(); say("");
      try {
        var res = admin ? await WR.api("/admin/reports/" + S.who.id + "/" + S.date, "PUT", { tasks: tasks })
                        : await WR.api("/me/report", "POST", { date: S.date, tasks: tasks });
        S.busy = false;
        await load();
        say('<span class="wr-tick">&#10004;</span> ' + esc(res.message || "Saved") +
            (opts.onViewWork ? ' <button type="button" class="wr-link" data-act="viewwork">View my work</button>' : ""), "ok");
        if (opts.onSaved) opts.onSaved(res.report);
      } catch (e) {
        S.busy = false; paintRows(); say(esc(e.message), "bad");
        if (e.status === 409 || e.status === 403) load().then(function () { say(esc(e.message), "bad"); });
      }
    }

    R.btn.addEventListener("click", submit, { signal: ac.signal });
    R.msg.addEventListener("click", function (e) { if (e.target.closest('[data-act="viewwork"]') && opts.onViewWork) opts.onViewWork(); }, { signal: ac.signal });
    R.add.addEventListener("click", function () { if (S.rows.length < maxRows()) { S.rows.push(blank(lastProject())); paintRows(true); } }, { signal: ac.signal });
    function onEdit(e) {
      var row = e.target.closest(".wr-rrow"); if (!row) return;
      var r = S.rows[+row.dataset.i];
      if (e.target.dataset.k) r[e.target.dataset.k] = e.target.value;
      else if (e.target.dataset.x) r.extras[e.target.dataset.x] = e.target.value;
      else return;
      if (R.msg.classList.contains("bad")) say("");
    }
    R.rows.addEventListener("input", onEdit, { signal: ac.signal });
    R.rows.addEventListener("change", onEdit, { signal: ac.signal });
    R.rows.addEventListener("click", function (e) {
      var b = e.target.closest('[data-act="del"]'); if (!b || b.disabled) return;
      var i = +b.closest(".wr-rrow").dataset.i; S.rows.splice(i, 1); if (!S.rows.length) S.rows.push(blank()); paintRows();
    }, { signal: ac.signal });
    R.rows.addEventListener("keydown", function (e) { if ((e.ctrlKey || e.metaKey) && e.key === "Enter") submit(); }, { signal: ac.signal });

    paintIdent(); paintNote(); paintRows(); load();
    return {
      isDirty: dirty,
      update: function (next) { cfg = next; if (!S.busy) paintRows(); else paintBtn(); },
      destroy: function () { ac.abort(); container.innerHTML = ""; }
    };
  }

  WR.Form = { mount: mount };
})();
