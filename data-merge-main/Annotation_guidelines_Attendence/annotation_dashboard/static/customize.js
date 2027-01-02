/* Screen customizer - lets an editor / admin rename, reorder and hide buttons and headings.
 *
 *   <button data-cz="dl">Download Excel</button>            -> can be renamed / hidden
 *   <div data-cz-group="topbar"> ...data-cz children... </div> -> children can also be moved up / down
 *
 * Customizer.init({ canEdit, load: async () => cfg, save: async cfg => {}, registry: [{key, group, label}], title })
 * cfg = { labels: {key: text}, order: {group: [keys]}, hidden: [keys] }.  Everybody gets the saved layout; only
 * editors / admins get the panel.  Items that are not on screen right now (e.g. a popup) can be listed via `registry`. */
(function () {
  var cfg = { labels: {}, order: {}, hidden: [] }, opts = null, panel = null, open = false, applying = false, timer = null, saveT = null;

  var CSS = '.cz-hidden{display:none!important}.cz-dim{opacity:.4!important;outline:1px dashed #999!important}' +
    '#cz-panel{position:fixed;top:0;right:0;bottom:0;width:min(400px,100vw);z-index:2147483000;background:#fff;color:#1d1d1f;box-shadow:-6px 0 28px rgba(0,0,0,.28);display:flex;flex-direction:column;font:14px/1.4 system-ui,Segoe UI,Arial,sans-serif;zoom:calc(1 / var(--z,1))}' +
    '#cz-panel[hidden]{display:none}#cz-panel header{padding:14px 16px;background:#217346;color:#fff;display:flex;align-items:center;gap:8px}#cz-panel h2{margin:0;font-size:16px;flex:1}' +
    '#cz-panel .cz-x{background:none;border:0;color:#fff;font-size:22px;cursor:pointer;line-height:1}#cz-panel .cz-hint{padding:10px 16px;color:#555;font-size:12.5px;border-bottom:1px solid #e3e3e3}' +
    '#cz-panel .cz-body{flex:1;overflow:auto;padding:6px 12px 14px}#cz-panel h3{margin:14px 4px 6px;font-size:12px;letter-spacing:.05em;text-transform:uppercase;color:#217346}' +
    '#cz-panel .cz-row{display:flex;align-items:center;gap:5px;margin:4px 0}#cz-panel .cz-row input[type=text]{flex:1;min-width:0;padding:6px 8px;border:1px solid #c8c8c8;border-radius:6px;font:inherit}' +
    '#cz-panel .cz-row.off input[type=text]{opacity:.5;text-decoration:line-through}#cz-panel button.cz-b{border:1px solid #c8c8c8;background:#f6f6f6;border-radius:6px;width:28px;height:30px;cursor:pointer;font-size:13px;padding:0}' +
    '#cz-panel button.cz-b:hover:not(:disabled){background:#e4efe9}#cz-panel button.cz-b:disabled{opacity:.3;cursor:default}' +
    '#cz-panel footer{padding:10px 14px;border-top:1px solid #e3e3e3;display:flex;gap:8px;align-items:center}#cz-panel footer .cz-st{flex:1;font-size:12.5px;color:#217346}' +
    '#cz-panel footer button{padding:7px 14px;border-radius:7px;border:1px solid #c8c8c8;background:#fff;cursor:pointer;font:inherit}#cz-panel footer .cz-primary{background:#217346;color:#fff;border-color:#217346}';

  function css() { if (document.getElementById("cz-css")) return; var s = document.createElement("style"); s.id = "cz-css"; s.textContent = CSS; document.head.appendChild(s); }

  /* ---- label text helpers ---- */
  function labelNode(el) {
    if (/^(INPUT|TEXTAREA)$/.test(el.tagName)) return null;
    var w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT, null), n;
    while ((n = w.nextNode())) if (n.nodeValue.trim()) return n;
    return null;
  }
  function getText(el) {
    if (/^(INPUT|TEXTAREA)$/.test(el.tagName)) return el.getAttribute("placeholder") || "";
    var n = labelNode(el); return n ? n.nodeValue.trim() : "";
  }
  function setText(el, text) {
    if (/^(INPUT|TEXTAREA)$/.test(el.tagName)) { el.setAttribute("placeholder", text); return; }
    var n = labelNode(el); if (!n) return;
    var m = n.nodeValue.match(/^(\s*)[\s\S]*?(\s*)$/); n.nodeValue = (m ? m[1] : "") + text + (m ? m[2] : "");
  }
  function els() { return [].slice.call(document.querySelectorAll("[data-cz]")); }
  function orig(el) { if (el.dataset.czOrig === undefined) { var t = getText(el); if (t) el.dataset.czOrig = t; } return el.dataset.czOrig || ""; }

  /* ---- apply the saved layout ---- */
  function apply() {
    if (applying) return; applying = true;
    try {
      els().forEach(function (el) {
        var k = el.dataset.cz, o = orig(el), want = cfg.labels[k];
        if (want) { if (getText(el) !== want) setText(el, want); }
        else if (o && getText(el) !== o && el.dataset.czSet) setText(el, o);
        el.dataset.czSet = want ? "1" : "";
        var hide = cfg.hidden.indexOf(k) >= 0;
        el.classList.toggle("cz-hidden", hide && !open); el.classList.toggle("cz-dim", hide && open);
      });
      [].forEach.call(document.querySelectorAll("[data-cz-group]"), function (g) {
        var order = cfg.order[g.dataset.czGroup]; if (!order || !order.length) return;
        var kids = [].filter.call(g.children, function (c) { return c.dataset && c.dataset.cz; });
        var sorted = kids.slice().sort(function (a, b) {
          var i = order.indexOf(a.dataset.cz), j = order.indexOf(b.dataset.cz);
          return (i < 0 ? 1e6 + kids.indexOf(a) : i) - (j < 0 ? 1e6 + kids.indexOf(b) : j);
        });
        if (sorted.every(function (c, i) { return c === kids[i]; })) return;
        var marks = kids.map(function (c) { var m = document.createComment(""); g.replaceChild(m, c); return m; });
        marks.forEach(function (m, i) { g.replaceChild(sorted[i], m); });
      });
    } finally { applying = false; }
  }
  function schedule() { clearTimeout(timer); timer = setTimeout(apply, 120); }

  /* ---- the panel ---- */
  function items() {                         // what the panel lists: everything tagged on screen + the registry
    var map = {}, list = [];
    function add(key, group, def, groupTitle, canRename, only, section) { if (map[key]) return; map[key] = { key: key, group: group || "", def: def || "", groupTitle: groupTitle || "", canRename: canRename, only: only || "", section: section || "" }; list.push(map[key]); }
    els().forEach(function (el) {
      var g = el.parentElement && el.parentElement.hasAttribute("data-cz-group") ? el.parentElement : null, o = el.dataset.czName ? "" : orig(el);
      var sec = el.closest("[data-cz-section]"); add(el.dataset.cz, g && g.dataset.czGroup, o || el.dataset.czName || el.dataset.cz, g && g.dataset.czTitle, !!o, el.dataset.czOnly, sec && sec.dataset.czSection);
    });
    (opts.registry || []).forEach(function (r) { add(r.key, r.group, r.label, r.groupTitle, true, r.only, r.section); });
    return list;
  }
  function groupOrder(group, list) {          // keys of a group in their current (saved) order
    var keys = list.filter(function (i) { return i.group === group; }).map(function (i) { return i.key; });
    var saved = cfg.order[group] || [];
    return keys.sort(function (a, b) { var i = saved.indexOf(a), j = saved.indexOf(b); return (i < 0 ? 1e6 + keys.indexOf(a) : i) - (j < 0 ? 1e6 + keys.indexOf(b) : j); });
  }
  function persist() {
    var st = panel && panel.querySelector(".cz-st"); if (st) st.textContent = "Saving…";
    clearTimeout(saveT);
    saveT = setTimeout(function () {
      Promise.resolve(opts.save(JSON.parse(JSON.stringify(cfg)))).then(function () { if (st) st.textContent = "Saved for everyone"; }, function (e) { if (st) st.textContent = "Could not save: " + (e && e.message || e); });
    }, 450);
  }
  function build() {
    var list = items(), groups = [], seen = {};
    list.forEach(function (i) { if (i.group && !seen[i.group]) { seen[i.group] = 1; groups.push(i.group); } });
    var html = "";
    function row(it, idx, n, movable) {
      var off = cfg.hidden.indexOf(it.key) >= 0, val = cfg.labels[it.key] || it.def, only = it.only === "rename";
      return '<div class="cz-row' + (off ? " off" : "") + '" data-k="' + esc(it.key) + '">' +
        (it.canRename ? '<input type="text" value="' + esc(val) + '" maxlength="120" aria-label="Name of ' + esc(it.def) + '">' : '<span style="flex:1;padding:6px 8px;color:#555">' + esc(val) + '</span>') +
        (movable && !only ? '<button class="cz-b" data-a="up" title="Move earlier"' + (idx === 0 ? " disabled" : "") + '>&#9650;</button><button class="cz-b" data-a="down" title="Move later"' + (idx === n - 1 ? " disabled" : "") + '>&#9660;</button>' : "") +
        (only ? "" : '<button class="cz-b" data-a="hide" title="' + (off ? "Show" : "Hide") + '">' + (off ? "&#128065;" : "&#128584;") + '</button>') + '</div>';
    }
    groups.forEach(function (g) {
      var keys = groupOrder(g, list), title = (list.filter(function (i) { return i.group === g && i.groupTitle; })[0] || {}).groupTitle || g;
      html += "<h3>" + esc(title) + "</h3>";
      keys.forEach(function (k, i) { html += row(list.filter(function (x) { return x.key === k; })[0], i, keys.length, true); });
    });
    var loose = list.filter(function (i) { return !i.group; }), secs = [], sset = {};
    loose.forEach(function (i) { var s = i.section || "Other labels"; if (!sset[s]) { sset[s] = []; secs.push(s); } sset[s].push(i); });
    secs.forEach(function (s) { html += "<h3>" + esc(s) + "</h3>"; sset[s].forEach(function (it) { html += row(it, 0, 1, false); }); });
    panel.querySelector(".cz-body").innerHTML = html || '<p style="padding:10px;color:#666">Nothing to customize on this screen.</p>';
  }
  function esc(s) { return String(s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }

  function ensurePanel() {
    if (panel) return;
    css();
    panel = document.createElement("aside"); panel.id = "cz-panel"; panel.hidden = true; panel.setAttribute("role", "dialog"); panel.setAttribute("aria-label", "Customize this screen");
    panel.innerHTML = '<header><h2>' + esc(opts.title || "Customize this screen") + '</h2><button class="cz-x" aria-label="Close" data-a="close">&times;</button></header>' +
      '<div class="cz-hint">Rename buttons and headings, move them with the arrows, or hide them. Changes are saved for everyone straight away.</div>' +
      '<div class="cz-body"></div><footer><span class="cz-st"></span><button data-a="reset">Reset all</button><button class="cz-primary" data-a="close">Done</button></footer>';
    document.body.appendChild(panel);
    panel.addEventListener("input", function (e) {
      var r = e.target.closest(".cz-row"); if (!r || e.target.type !== "text") return;
      var k = r.dataset.k, def = (items().filter(function (i) { return i.key === k; })[0] || {}).def, v = e.target.value.trim();
      if (!v || v === def) delete cfg.labels[k]; else cfg.labels[k] = v;
      apply(); persist();
    });
    panel.addEventListener("click", function (e) {
      var b = e.target.closest("[data-a]"); if (!b || b.disabled) return; var a = b.dataset.a, r = b.closest(".cz-row");
      if (a === "close") return close();
      if (a === "reset") { if (!confirm("Reset every name, order and hidden item to the original?")) return; cfg = { labels: {}, order: {}, hidden: [] }; apply(); build(); persist(); return; }
      var k = r.dataset.k, list = items(), it = list.filter(function (i) { return i.key === k; })[0];
      if (a === "hide") { var i = cfg.hidden.indexOf(k); if (i >= 0) cfg.hidden.splice(i, 1); else cfg.hidden.push(k); }
      else if (it && it.group) {
        var keys = groupOrder(it.group, list), pos = keys.indexOf(k), to = a === "up" ? pos - 1 : pos + 1;
        if (to >= 0 && to < keys.length) { keys.splice(to, 0, keys.splice(pos, 1)[0]); cfg.order[it.group] = keys; }
      }
      apply(); build(); persist();
    });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape" && open) close(); });
  }
  function openPanel() { ensurePanel(); open = true; apply(); build(); panel.hidden = false; panel.querySelector(".cz-st").textContent = ""; var f = panel.querySelector("input"); if (f) f.focus(); }
  function close() { open = false; if (panel) panel.hidden = true; apply(); }

  window.Customizer = {
    init: function (o) {
      opts = o;
      Promise.resolve(o.load()).then(function (c) {
        cfg = { labels: (c && c.labels) || {}, order: (c && c.order) || {}, hidden: (c && c.hidden) || [] };
        apply();
        css(); new MutationObserver(function () { if (!applying) schedule(); }).observe(document.body, { childList: true, subtree: true, characterData: false });
      }).catch(function () {});
      var openers = document.querySelectorAll("[data-cz-open]");
      [].forEach.call(openers, function (b) { b.hidden = !o.canEdit; b.addEventListener("click", function (e) { e.preventDefault(); openPanel(); }); });
    },
    open: function () { openPanel(); },
    refresh: function () { apply(); }
  };
})();
