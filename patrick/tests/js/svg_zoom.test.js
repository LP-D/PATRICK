"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const Z = require(path.join(__dirname, "../../patrick/webapp/static/svg_zoom.js"));
const W = require(path.join(__dirname, "../../patrick/webapp/static/wealth_charts.js"));

// axe : la sélection remplit la fenêtre, le point visé ne bouge pas, le dessin couvre toujours le cadre
let a = Z.axisSelect({ k: 1, t: 0 }, 100, 200, 0, 400);
assert.equal(a.k, 4);
assert.equal(a.k * 100 + a.t, 0);
assert.equal(a.k * 200 + a.t, 400);
a = Z.axisZoom({ k: 1, t: 0 }, 2, 300, 0, 400);
assert.equal(a.k * 300 + a.t, 300);
assert.deepEqual(Z.axisZoom(a, 0.01, 50, 0, 400), { k: 1, t: 0 });
a = Z.axisFit(2, 9999, 10, 400);
assert.equal(a.k * 10 + a.t, 10);

// viewBox : proportions gardées, jamais hors de l'image, retour exact à la vue entière
const full = [0, 0, 400, 200];
assert.deepEqual(Z.boxZoom(full, 2, { x: 100, y: 100 }, full), [50, 50, 200, 100]);
assert.deepEqual(Z.boxFit([-50, 900, 200], full), [0, 100, 200, 100]);
assert.deepEqual(Z.boxZoom([50, 50, 200, 100], 0.1, { x: 0, y: 0 }, full), full);
const s = Z.boxSelect({ x: 100, y: 50 }, { x: 200, y: 60 }, full);
assert.equal(s[2] / s[3], 2);
assert.ok(s[0] <= 100 && s[0] + s[2] >= 200);

// patrimoine : une période d'au moins huit dates, prise dans les données
assert.deepEqual(W.span(10, 40, 100), [10, 40]);
assert.deepEqual(W.span(98, 99, 100), [92, 99]);
assert.deepEqual(W.span(-20, 500, 100), [0, 99]);
const cut = W.slice({ dates: ["a", "b", "c"], kinds: ["x"], labels: {}, values: { x: [1, 2, 3] } }, [1, 2]);
assert.deepEqual([cut.dates, cut.values.x], [["b", "c"], [2, 3]]);
console.log("ok");
