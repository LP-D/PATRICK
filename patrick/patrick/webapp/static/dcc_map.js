/* D35 (200 idées, 2026-12-08) : curseur de date de la carte des corrélations dynamiques (fragment `_dcc_map.html`, chargé après la page).
   Délégation sur le document : le fragment arrive après le chargement du script. Les cases changent de classe de couleur (tranches de
   0,1, `dcc-b-10` à `dcc-b10`) et de valeur ; aucune couleur n'est écrite en ligne. */
(function () {
    "use strict";
    var cache = new WeakMap();
    var LANG = document.documentElement.lang || "fr";   // mêmes séparateurs que le filtre serveur `num` (D23)
    var FMT = { minimumFractionDigits: 2, maximumFractionDigits: 2 };
    function dataOf(root) {
        if (cache.has(root)) return cache.get(root);
        var node = root.querySelector(".dcc-data");
        var data = null;
        try { data = node ? JSON.parse(node.textContent) : null; } catch (e) { data = null; }
        cache.set(root, data);
        return data;
    }
    document.addEventListener("input", function (e) {
        var slider = e.target;
        if (!slider.classList || !slider.classList.contains("dcc-slider")) return;
        var root = slider.closest("[data-dcc]");
        var data = root && dataOf(root);
        if (!data) return;
        var k = Math.max(0, Math.min(data.dates.length - 1, parseInt(slider.value, 10) || 0));
        var out = root.querySelector(".dcc-date");
        if (out) out.textContent = data.dates[k];
        slider.setAttribute("aria-valuetext", data.dates[k]);
        root.querySelectorAll(".dcc-cell").forEach(function (td) {
            var i = +td.getAttribute("data-i"), j = +td.getAttribute("data-j");
            var cls = data.classes[k][i][j];
            td.className = td.className.replace(/\bdcc-b-?\d+\b/, cls);
            td.textContent = data.matrices[k][i][j].toLocaleString(LANG, FMT);
        });
    });
})();
