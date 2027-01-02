// Fonctions pures de la page Risque (static/risque.js). Lancé par tests/webapp/test_page_scripts_js.py ; sans DOM.
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const R = require(path.join(__dirname, "..", "..", "patrick", "webapp", "static", "risque.js"));

// ---- point le plus proche d'une survolée, tableau croissant
assert.equal(R.nearest([], 3), -1);
assert.equal(R.nearest([10], 99), 0);
const xs = [1, 4, 9, 16, 25];
for (let v = -2; v < 30; v += 0.5) {
    const best = Math.min(...xs.map((x) => Math.abs(x - v)));
    assert.equal(Math.abs(xs[R.nearest(xs, v)] - v), best, `v = ${v}`);
}

// ---- un seul chiffre significatif : une probabilité de queue n'est qu'un ordre de grandeur
assert.deepEqual([1, 9.6, 14, 27, 31, 149, 151, 9600].map(R.rough), [1, 10, 10, 30, 30, 100, 200, 10000]);

// ---- cascade : chaque barre part de la fin de la précédente ; l'étendue contient zéro
const steps = [{ v: -0.3 }, { v: -0.1 }, { v: 0.15 }];
const range = R.cascade(steps);
const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-12, `${a} != ${b}`);
near(steps[1].from, -0.3); near(steps[2].from, -0.4); near(range.lo, -0.4);
assert.equal(range.hi, 0);
assert.deepEqual(R.cascade([{ v: 0.2 }, { v: -0.1 }]), { lo: 0, hi: 0.2 });
console.log("ok");
