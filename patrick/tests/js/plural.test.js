"use strict";
/* Mêmes cas que tests/webapp/test_i18n_plural.py : les deux implémentations doivent donner le même texte. */
const assert = require("node:assert");
const path = require("node:path");
const { agree } = require(path.join(__dirname, "..", "..", "patrick", "webapp", "static", "plural.js"));

const CASES = [
    ["{n} run(s)", { n: 5 }, "fr", "{n} runs"],
    ["{n} run(s)", { n: 1 }, "fr", "{n} run"],
    ["{n} échec(s)", { n: 0 }, "fr", "{n} échec"],
    ["{n} failure(s)", { n: 0 }, "en", "{n} failures"],
    ["{n} an(s)", { n: 1.5 }, "fr", "{n} an"],
    ["{n} signal(aux) arrivé(s)", { n: 3 }, "fr", "{n} signaux arrivés"],
    ["{n} signal(aux) arrivé(s)", { n: 1 }, "fr", "{n} signal arrivé"],
    ["{n} entry(ies) · {g} categor(ies)", { n: 2, g: 1 }, "en", "{n} entries · {g} category"],
    ["{n} modèle(s) ne (sait|savent) plus", { n: 1 }, "fr", "{n} modèle ne sait plus"],
    ["{n} modèle(s) ne (sait|savent) plus", { n: 4 }, "fr", "{n} modèles ne savent plus"],
    ["{n} cible(s) · {never} jamais lancée(s)", { n: 20, never: 1 }, "fr", "{n} cibles · {never} jamais lancée"],
    ["{n} essai(s)", { n: "1 001" }, "fr", "{n} essais"],
    ["{n} modèle(s) : {s} a disparu, (le|les) relancer", { n: 1, s: "OJ=F (1)" }, "fr", "{n} modèle : {s} a disparu, le relancer"],
    ["{s} run(s)", { s: "abc" }, "fr", "{s} run(s)"],
    ["f(x) = P(s)", { n: 3 }, "fr", "f(x) = P(s)"],
];
for (const [template, values, lang, expected] of CASES) assert.strictEqual(agree(template, values, lang), expected);
assert.strictEqual(agree("sans variable (s)", null, "fr"), "sans variable (s)");
console.log(CASES.length + " cas");
