// Évolution empilée par enveloppe (static/wealth_charts.js), fonctions pures. Lancé par tests/webapp/test_wealth_charts_js.py.
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const C = require(path.join(__dirname, "..", "..", "patrick", "webapp", "static", "wealth_charts.js"));

const data = { kinds: ["PEA", "CTO"], dates: ["2024-01-01", "2024-07-01", "2025-01-01"], labels: { PEA: "<b>PEA</b>" },
               values: { PEA: [100, 100, 200], CTO: [0, 50, -10] } };
const b = C.bands(data);
assert.deepEqual(b.bands[1].low, [100, 100, 200]);
assert.deepEqual(b.bands[1].high, [100, 150, 200]);          // une valeur négative ne creuse pas la pile
assert.deepEqual(b.total, [100, 150, 190]);                  // le total affiché, lui, la compte
assert.equal(b.top, 200);

const svg = C.stackSvg(data, 400, 240, (v) => v + " <€>");
assert.equal((svg.match(/fill-opacity/g) || []).length, 2);
assert.ok(svg.includes("&#60;€&#62;") && !svg.includes("<€>"), "le texte est échappé");
assert.ok(!svg.includes("NaN"));
assert.equal(C.stackSvg({ kinds: ["PEA"], dates: ["2024-01-01", "2024-01-02"], values: { PEA: [0, 0] }, labels: {} }, 400, 240, String), "");

assert.equal(C.nearest(data, 0, 400), 0);
assert.equal(C.nearest(data, 399, 400), 2);
const r = C.readout(data, 1, { money: String });
assert.equal(r.total, "150");
assert.deepEqual(r.rows.map((x) => x.label), ["CTO", "<b>PEA</b>"]);     // du haut de la pile vers le bas
console.log("ok");
// ---- IM33 : mois de dépenses couverts
assert.equal(C.monthsCovered(9000, 1500), 6);
assert.equal(C.monthsCovered(0, 1500), 0);
assert.equal(C.monthsCovered(9000, 0), null);
assert.equal(C.monthsCovered(NaN, 1500), null);
