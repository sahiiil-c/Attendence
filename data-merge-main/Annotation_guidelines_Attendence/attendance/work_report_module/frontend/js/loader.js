/* Work Report - loader.  The ONLY thing the host page includes.
 * Derives the mount prefix from its own URL (works at /attendance/... and standalone), loads the module's
 * stylesheet and scripts in order, then mounts the button next to Punch In / Punch Out. */
(function () {
  var me = document.currentScript, src = new URL(me.src, location.href).pathname;
  var assetBase = src.replace(/\/js\/loader\.js.*$/, "");               // e.g. /attendance/work-report/static
  var appBase = assetBase.replace(/\/work-report\/static$/, "");        // e.g. /attendance
  var v = "?v=" + (me.src.split("?v=")[1] || "1");
  var link = document.createElement("link");
  link.rel = "stylesheet"; link.href = assetBase + "/work-report.css" + v; document.head.appendChild(link);
  var files = ["api.js", "WorkReportForm.js", "TeamWorkRegister.js", "WorkReportModal.js", "WorkReportButton.js"], i = 0;
  function next() {
    if (i === files.length) { window.WR.Button.init(); return; }
    var s = document.createElement("script");
    s.src = assetBase + "/js/" + files[i++] + v;
    s.onload = function () { if (files[i - 1] === "api.js") window.WR.setBase(appBase); next(); };
    s.onerror = function () { console.warn("Work Report: could not load " + s.src); };
    document.body.appendChild(s);
  }
  next();
})();
