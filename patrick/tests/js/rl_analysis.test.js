// Tests de static/rl_analysis.js : blocs de position sous le cours (AF40). Lancé par tests/webapp/test_rl_displays.py, sans DOM.
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const isNum = (v) => typeof v === "number" && isFinite(v);
globalThis.window = { PK: { isNum }, RA: { render: {}, helpers: {} } };
require(path.join(__dirname, "..", "..", "patrick", "webapp", "static", "rl_analysis.js"));
const spans = window.RA.helpers.positionSpans;

assert.deepEqual(spans([0, 1, 1, 0.5, 0, 0, -1]), [[1, 3, 1], [3, 4, 0.5], [6, 7, -1]]);     // à plat = aucun bloc
assert.deepEqual(spans([1, 1, 1]), [[0, 3, 1]]);
assert.deepEqual(spans([]), []);
assert.deepEqual(spans([null, 1]), [[1, 2, 1]]);
assert.deepEqual(spans([0, 0]), []);
