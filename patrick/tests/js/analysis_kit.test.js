// Tableau équivalent d'un graphique d'analyse (static/analysis_kit.js, `PK.chartRows`) : une ligne par abscisse, une colonne par série.
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
global.window = { I18N: { ra_data_date: "Date", ra_data_x: "x", ra_data_lo: "bas", ra_data_hi: "haut", ra_data_series: "Série {n}" }, PatrickPlural: (t) => t };
global.window.PatrickKit = require(path.join(__dirname, "..", "..", "patrick", "webapp", "static", "page_kit.js"));
global.document = { documentElement: { lang: "en" } };
require(path.join(__dirname, "..", "..", "patrick", "webapp", "static", "analysis_kit.js"));
const PK = global.window.PK;
const node = { nextElementSibling: null, previousElementSibling: null, parentElement: null };
const day = (d) => Date.UTC(2026, 0, d);

let out = PK.chartRows({ node, series: [
    { name: null, color: null, xs: [day(1), day(2), day(3)], columns: [[1, null, 3]] },
    { name: "Bande", color: null, xs: [day(2), day(3)], columns: [[0, 1], [4, 5]] },
] }, { x: { type: "time" }, y: { fmt: (v) => v + " u" } });
assert.deepEqual(out.headers, ["Date", "Série 1", "Bande · bas", "Bande · haut"]);
assert.deepEqual(out.rows, [["2026-01-01", "1 u", "—", "—"], ["2026-01-02", "—", "0 u", "4 u"], ["2026-01-03", "3 u", "1 u", "5 u"]]);

// nuage : deux points au même x restent deux lignes ; au-delà de 300 lignes, premier et dernier point gardés et le total est dit
out = PK.chartRows({ node, series: [{ name: null, color: null, xs: [1, 1], columns: [[5, 6]] }] }, { x: { type: "linear" }, y: { label: "AUC" } });
assert.equal(out.rows.length, 2);
assert.equal(out.headers[1], "AUC");
const xs = Array.from({ length: 1000 }, (_, i) => i);
out = PK.chartRows({ node, series: [{ name: "a", color: null, xs, columns: [xs] }] }, { x: { type: "linear", fmt: String }, y: { fmt: String } });
assert.equal(out.rows.length, 300);
assert.equal(out.total, 1000);
assert.deepEqual([out.rows[0][0], out.rows[299][0]], ["0", "999"]);

// graphique dessiné à la main : ses propres lignes, à la place de celles des séries
const own = { node, series: [{ name: "repère", color: null, xs: [1], columns: [[1]] }], dataButton: { hidden: true } };
PK.setTable(own, ["Actif", "n"], Array.from({ length: 400 }, (_, i) => ["A" + i, i]));
assert.equal(own.dataButton.hidden, false);
out = PK.chartRows(own, { x: {}, y: {} });
assert.deepEqual([out.headers, out.rows.length, out.total, out.rows[299][0]], [["Actif", "n"], 300, 400, "A399"]);
console.log("ok");
