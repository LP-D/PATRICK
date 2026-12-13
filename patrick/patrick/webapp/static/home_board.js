/* Synthèse : trace la courbe des bonnes directions en réel quand sa tuile arrive (`/fragments/home-live`, chargée par lazy.js).
   Une couleur suivie (bonne direction) ; la règle sans modèle et le hasard restent en gris ; la bande est l'intervalle à 95 %. */
(function () {
    "use strict";
    var LANG = document.documentElement.lang || "fr";
    function pct(v, d) { return v.toLocaleString(LANG, { style: "percent", minimumFractionDigits: d, maximumFractionDigits: d }); }
    function draw() {
        var host = document.getElementById("home-live-chart"), raw = document.getElementById("home-live-data");
        if (!host || !raw || host.hasAttribute("data-drawn") || !window.PatrickPlot) return;
        var s = JSON.parse(raw.textContent);
        if (s.weeks.length < 2) { host.remove(); return; }
        host.setAttribute("data-drawn", "");
        window.PatrickPlot.create(host, {
            type: "line", xKind: "time", xs: s.weeks.map(function (d) { return Date.parse(d); }), height: 280, zoomable: false, gaps: false, area: false,
            markers: false, legend: true, title: host.getAttribute("aria-label") || "",
            series: [{ name: host.dataset.lRate, values: s.rate, color: "--brand", width: 2.2 },
                     { name: host.dataset.lNaive, values: s.naive, color: "--text-3", width: 1.5, dash: "4 4" }],
            ribbon: { low: s.low, high: s.high },
            hlines: [{ y: 0.5, label: host.dataset.lChance, color: "--text-3", start: true }],
            yFmt: function (v) { return pct(v, 0); }, tipFmt: function (v) { return pct(v, 1); }
        });
    }
    document.addEventListener("patrick:content", draw);
    draw();
})();
