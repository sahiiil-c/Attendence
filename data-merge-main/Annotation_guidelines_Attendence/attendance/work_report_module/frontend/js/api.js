/* Work Report - shared helpers: API client, escaping, icons, live updates (SSE), dialog. */
(function () {
  var WR = (window.WR = window.WR || {});
  WR.appBase = "";
  WR.setBase = function (b) { WR.appBase = b; };
  WR.esc = function (s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; });
  };
  WR.debounce = function (fn, ms) { var t; return function () { var a = arguments, s = this; clearTimeout(t); t = setTimeout(function () { fn.apply(s, a); }, ms); }; };
  WR.fmtDate = function (iso) { var p = String(iso || "").split("-"); return p.length === 3 ? p[2] + "/" + p[1] + "/" + p[0] : iso || ""; };
  WR.MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

  async function call(url, method, body) {
    var opt = { method: method || "GET", credentials: "same-origin", headers: {} };
    if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
    var r = await fetch(url, opt), d = null;
    try { d = await r.json(); } catch (e) { /* non-JSON */ }
    if (!r.ok) { var err = new Error((d && d.error) || "Request failed (" + r.status + ")"); err.status = r.status; throw err; }
    return d;
  }
  WR.api = function (path, method, body) { return call(WR.appBase + "/api/work-report" + path, method, body); };
  WR.hostApi = function (path, method, body) { return call(WR.appBase + path, method, body); };

  /* 16px outline icons (currentColor) - the admin picks one of these for the button */
  var P = {
    report: '<path d="M6 2h9l5 5v15H6z"/><path d="M14 2v6h6M9 13h8M9 17h8"/>',
    clipboard: '<rect x="6" y="4" width="12" height="18" rx="2"/><path d="M9 4V3h6v1M9 11h6M9 15h6"/>',
    briefcase: '<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M9 7V4h6v3M3 13h18"/>',
    edit: '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13 7l4 4"/>',
    list: '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
    chart: '<path d="M4 20V4M4 20h16M8 16v-5M13 16V8M18 16v-8"/>',
    check: '<circle cx="12" cy="12" r="9"/><path d="M8 12l3 3 5-6"/>',
    file: '<path d="M6 2h9l5 5v15H6z"/><path d="M14 2v6h6"/>'
  };
  WR.toast = function (msg, bad) {
    var t = document.createElement("div"); t.className = "wr-toast" + (bad ? " bad" : ""); t.textContent = msg; document.body.appendChild(t);
    setTimeout(function () { t.remove(); }, 2800);
  };
  WR.icon = function (name) {
    return '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + (P[name] || P.report) + "</svg>";
  };
  WR.badge = function (status) {
    var k = { "Submitted": "ok", "Submitted (Late)": "late", "Pending": "pending", "Absent": "absent" }[status] || "pending";
    return '<span class="wr-badge wr-s-' + k + '">' + WR.esc(status) + "</span>";
  };

  /* ---------- live updates: Server-Sent Events pushed by the backend whenever a report/config changes ---------- */
  WR.live = {
    es: null, listeners: [], statusListeners: [], status: "off",
    on: function (fn) { var L = this.listeners; L.push(fn); return function () { var i = L.indexOf(fn); if (i >= 0) L.splice(i, 1); }; },
    onStatus: function (fn) { var L = this.statusListeners; L.push(fn); fn(this.status); return function () { var i = L.indexOf(fn); if (i >= 0) L.splice(i, 1); }; },
    _set: function (s) { this.status = s; this.statusListeners.slice().forEach(function (f) { f(s); }); },
    start: function () {
      var self = this;
      if (self.es || !window.EventSource) return;
      var es = (self.es = new EventSource(WR.appBase + "/api/work-report/stream"));
      self._set("connecting");
      es.addEventListener("ready", function () { self._set("live"); });
      es.addEventListener("change", function (e) {
        var d = {}; try { d = JSON.parse(e.data); } catch (x) { /* ignore */ }
        self.listeners.slice().forEach(function (f) { f(d); });
      });
      es.onerror = function () {
        if (es.readyState === 2) { self.es = null; self._set("off"); } else self._set("connecting");   // 2 = closed for good (e.g. logged out)
      };
    },
    stop: function () { if (this.es) { this.es.close(); this.es = null; } this._set("off"); }
  };

  /* ---------- small modal dialog used by the admin page ---------- */
  WR.dialog = function (o) {
    var ov = document.createElement("div");
    ov.className = "wr-overlay wr-overlay-top";
    ov.innerHTML = '<div class="wr-dialog' + (o.wide ? " wr-dialog-wide" : "") + '" role="dialog" aria-modal="true"><header><h3>' + WR.esc(o.title) +
      '</h3><button type="button" class="wr-x" aria-label="Close">&times;</button></header><div class="wr-dialog-body"></div><footer></footer></div>';
    var body = ov.querySelector(".wr-dialog-body"), foot = ov.querySelector("footer");
    if (typeof o.body === "string") body.innerHTML = o.body; else if (o.body) body.appendChild(o.body);
    function close() { document.removeEventListener("keydown", key); ov.remove(); if (o.onClose) o.onClose(); }
    function key(e) { if (e.key === "Escape" && ov === document.body.lastElementChild) close(); }
    (o.actions || [{ label: "Close" }]).forEach(function (a) {
      var b = document.createElement("button"); b.type = "button"; b.className = "wr-b " + (a.primary ? "wr-b-primary" : ""); b.textContent = a.label;
      b.onclick = function () { if (a.onClick) a.onClick(close, b); else close(); };
      foot.appendChild(b);
    });
    ov.querySelector(".wr-x").onclick = close;
    ov.addEventListener("mousedown", function (e) { if (e.target === ov && !o.sticky) close(); });
    document.addEventListener("keydown", key);
    document.body.appendChild(ov);
    var first = body.querySelector("input,select,textarea,button"); if (first) first.focus();
    return { close: close, body: body, root: ov };
  };
})();
