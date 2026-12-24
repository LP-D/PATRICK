/* Lignes repliables : un tableau long montre ses premières lignes et garde le reste derrière une flèche
   (`data_table(..., collapse_after=N)`, `fold_metrics_table`). Délégation d'événement : fonctionne aussi pour les tableaux
   injectés après coup (panneau latéral de /runs). */
(function () {
    "use strict";
    document.addEventListener("click", function (ev) {
        var btn = ev.target.closest("[data-rows-toggle]");
        if (!btn) return;
        var wrap = btn.previousElementSibling;       // le conteneur .table-scroll juste au-dessus du bouton
        var table = wrap && wrap.querySelector("table");
        if (!table) return;
        var open = btn.getAttribute("aria-expanded") !== "true";
        table.querySelectorAll("tr[data-extra]").forEach(function (tr) { tr.hidden = !open; });
        btn.setAttribute("aria-expanded", open ? "true" : "false");
        var label = btn.querySelector(".rows-toggle-label");
        if (label) label.textContent = open ? btn.dataset.less : btn.dataset.more;
        // Au clavier, les lignes révélées sont AVANT le bouton : le focus va à la première, sinon il faudrait remonter tout le tableau.
        var first = open && ev.detail === 0 && table.querySelector("tr[data-extra]");
        if (first) { if (!first.hasAttribute("tabindex")) first.tabIndex = -1; first.focus(); }
    });
})();

/* Lignes cliquables (`<tr tabindex="0">`) : un seul arrêt de tabulation par tableau, puis ↑ ↓ Début Fin d'une ligne à l'autre. Avant, Tab
   s'arrêtait sur chaque ligne en plus de ses liens. Les liens et cases d'une ligne restent dans l'ordre de tabulation. */
(function () {
    "use strict";
    var ROW = "tbody > tr[tabindex]:not([data-extra])";
    function rowsOf(table) {
        return Array.prototype.filter.call(table.querySelectorAll(ROW), function (tr) { return tr.offsetParent !== null; });
    }
    function setStop(table, row) {
        table.querySelectorAll(ROW).forEach(function (tr) { tr.tabIndex = tr === row ? 0 : -1; });
    }
    function sync() {                                        // une ligne filtrée ou retirée ne garde pas l'arrêt
        document.querySelectorAll("table").forEach(function (table) {
            var rows = rowsOf(table);
            if (rows.length < 2) return;
            var stops = rows.filter(function (tr) { return tr.tabIndex === 0; });
            if (stops.length !== 1) setStop(table, stops[0] || rows[0]);
        });
    }
    sync();
    document.addEventListener("focusin", function (ev) {
        var row = ev.target.closest && ev.target.closest(ROW);
        if (row) setStop(row.closest("table"), row);
    });
    document.addEventListener("keydown", function (ev) {
        if (ev.key === "Tab") { sync(); return; }
        if (["ArrowDown", "ArrowUp", "Home", "End"].indexOf(ev.key) < 0 || !ev.target.matches || !ev.target.matches(ROW)) return;
        var rows = rowsOf(ev.target.closest("table")), at = rows.indexOf(ev.target);
        var next = ev.key === "ArrowDown" ? at + 1 : ev.key === "ArrowUp" ? at - 1 : ev.key === "Home" ? 0 : rows.length - 1;
        ev.preventDefault();
        if (rows[next]) rows[next].focus();
    }, true);

    /* Résumé latéral de /runs (runs_panel.js) : à sa fermeture, le focus revient à la ligne d'où il a été ouvert. */
    var panel = document.getElementById("run-panel"), opened = null;
    if (!panel) return;
    document.addEventListener("focusin", function (ev) {
        var row = ev.target.closest && ev.target.closest(".history-row");
        if (row) opened = row;
    });
    new MutationObserver(function () {
        var at = document.activeElement;
        if (panel.hidden && opened && opened.isConnected && (!at || at === document.body || panel.contains(at))) opened.focus({ preventScroll: true });
    }).observe(panel, { attributes: true, attributeFilter: ["hidden"] });
    var close = document.getElementById("run-panel-close");
    if (close) close.addEventListener("click", function () { if (opened && opened.isConnected) opened.focus({ preventScroll: true }); });
})();
