// Liste des cibles du formulaire (bloc « grise les cibles » de static/app.js) : au seuil par défaut, une crypto est jugée sur les 5 ans de sa
// classe, comme sur le serveur ; un seuil choisi à la main vaut pour toutes. Lancé par tests/webapp/test_page_kit_js.py.
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "..", "..", "patrick", "webapp", "static", "app.js"), "utf8");
const from = source.indexOf("/* Page « Lancer » : grise les cibles");
assert.ok(from > 0, "bloc du grisé introuvable dans app.js");
const block = source.slice(from, source.indexOf("})();", from) + 5);

const yearsAgo = (y) => new Date(Date.now() - y * 365.25 * 86400000).toISOString().slice(0, 10);
const option = (first, minYears) => ({ dataset: minYears ? { first, minYears } : { first }, classList: { toggle() {} }, disabled: false, selected: false, title: "",
                                       removeAttribute() { this.title = ""; } });
const crypto = option(yearsAgo(6), "5"), young = option(yearsAgo(4), "5"), stock = option(yearsAgo(6)), old = option(yearsAgo(20));
let onInput;
const input = { value: "10", dataset: { defaultYears: "10" }, addEventListener: (_, f) => { onInput = f; } };
const window = { I18N: { target_short_history: "{years}" }, PatrickKit: { fill: (t, v) => t.replace(/\{(\w+)\}/g, (_, k) => v[k]) } };
const document = { getElementById: (id) => (id === "target_symbols" ? { options: [crypto, young, stock, old], dispatchEvent() {} } : null), querySelector: () => input };
vm.runInNewContext(block, { window, document, Event: class {} });
const greyed = () => [crypto, young, stock, old].map((o) => o.disabled);
assert.deepEqual(greyed(), [false, true, true, false]);
assert.equal(young.title, "5", "l'infobulle dit le seuil réellement appliqué");
assert.equal(stock.title, "10");
input.value = "7"; onInput();
assert.deepEqual(greyed(), [true, true, true, false], "seuil choisi à la main : il vaut aussi pour les cryptos");
input.value = "3"; onInput();
assert.deepEqual(greyed(), [false, false, false, false]);
console.log("ok");
