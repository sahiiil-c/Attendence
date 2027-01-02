/* Work Report button - its own component.  Inserts itself right after Punch Out and follows the admin's settings.
 * Shown only while an intern is logged in (watches the host's #i-panel) - no change to the host's own scripts. */
(function () {
  var WR = window.WR, btn = null;

  function apply(cfg) {
    if (!btn || !cfg) return;
    var b = cfg.button;
    btn.innerHTML = '<span class="wr-btn-ic">' + WR.icon(b.icon) + '</span><span class="wr-btn-tx">' + WR.esc(b.text) + "</span>";
    btn.title = b.popup_title;
    btn.classList.toggle("wr-hide-mobile", !b.show_on_mobile);
    btn.hidden = !(b.enabled && cfg.button_visible && cfg.role === "intern");
  }

  async function refresh() {
    try { apply(await WR.api("/config")); } catch (e) { if (btn) btn.hidden = true; }
  }

  function mountButton() {
    var anchor = document.getElementById("p-out") || document.querySelector("#i-panel .ribbon .btn:last-of-type");
    if (!anchor || document.getElementById("wr-open")) return !!document.getElementById("wr-open");
    btn = document.createElement("button");
    btn.type = "button"; btn.id = "wr-open"; btn.setAttribute("data-cz", "wr_btn"); btn.className = "btn small wr-btn"; btn.hidden = true;
    anchor.insertAdjacentElement("afterend", btn);
    btn.addEventListener("click", function () { WR.Modal.open(btn); });
    return true;
  }

  function watchInternPanel() {
    var panel = document.getElementById("i-panel");
    if (!panel) return;
    function sync() {
      if (!panel.hidden) refresh();
      else { if (btn) btn.hidden = true; WR.Modal.close(true); }
    }
    new MutationObserver(sync).observe(panel, { attributes: true, attributeFilter: ["hidden"] });
    sync();
  }

  /* Admin entry point: the "Work Report" tab of the attendance page.  A host without that tab gets a plain link. */
  function watchAdminPanel() {
    var panel = document.getElementById("admin-panel");
    if (!panel) return;
    var tab = document.getElementById("wr-admin-tab");
    if (tab) { tab.hidden = false; return; }
    function sync() {
      var ribbon = panel.querySelector(".ribbon");
      if (panel.hidden || !ribbon || document.getElementById("wr-admin-link")) return;
      var a = document.createElement("a");
      a.id = "wr-admin-link"; a.setAttribute("data-cz", "wr_admin_link"); a.className = "btn small wr-btn";
      a.href = WR.appBase + "/work-report/admin";
      a.innerHTML = '<span class="wr-btn-ic">' + WR.icon("report") + '</span><span class="wr-btn-tx">Work Report (Admin)</span>';
      var logout = document.getElementById("a-logout");
      ribbon.insertBefore(a, logout || null);
    }
    new MutationObserver(sync).observe(panel, { attributes: true, attributeFilter: ["hidden"] });
    sync();
  }

  WR.Button = {
    apply: apply,
    refresh: refresh,
    init: function () {
      if (mountButton()) watchInternPanel();
      watchAdminPanel();
      document.addEventListener("visibilitychange", function () { if (!document.hidden && btn && !document.getElementById("i-panel").hidden) refresh(); });
    }
  };
})();
