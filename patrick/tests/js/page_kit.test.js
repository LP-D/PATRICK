// Tests de static/page_kit.js (PR5) : le comportement commun, relevé sur les copies réunies (charts, analysis_kit, strategies, placements,
// news, wealth_charts…) avant leur fusion ; et de static/vitals.js (PE10). Lancé par tests/webapp/test_page_kit_js.py.
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const STATIC = path.join(__dirname, "..", "..", "patrick", "webapp", "static");
globalThis.document = { documentElement: { lang: "fr" }, scripts: [] };
require(path.join(STATIC, "plural.js"));
const K = require(path.join(STATIC, "page_kit.js"));

// ---- échappement : le plus strict des anciens (guillemets simples et inversés compris)
assert.equal(K.esc("<a href='x' title=\"y\">&`"), "&lt;a href=&#39;x&#39; title=&quot;y&quot;&gt;&amp;&#96;");
assert.deepEqual([K.esc(null), K.esc(undefined), K.esc(0), K.esc(false)], ["", "", "0", "false"]);

// ---- textes : accord, clé inconnue gardée ou remplacée, valeur jamais relue comme un gabarit
assert.equal(K.fill("{n} run(s) sur {max}", { n: 1, max: 3 }), "1 run sur 3");
assert.equal(K.fill("{n} run(s)", { n: 2 }), "2 runs");
assert.equal(K.fill("{a} {b}", { a: 1 }), "1 {b}");
assert.equal(K.fill("{a} {b}", { a: 1 }, ""), "1 ");
assert.equal(K.fill("{a}", { a: "$& {b}", b: 2 }), "$& {b}");
assert.equal(K.fill(undefined, {}), "");
assert.equal(K.fill("{a}", undefined, ""), "");

// ---- nombres
const flat = (s) => s.replace(/[\u202f\u00a0]/g, " ");
assert.equal(flat(K.num(1234.5)), "1 234,50");
assert.equal(K.num(1.25, 0), "1");
assert.equal(flat(K.pct(0.1234)), "12,3 %");
assert.equal(flat(K.pct(-1, 0)), "-100 %");
[null, undefined, NaN, Infinity].forEach((v) => assert.deepEqual([K.num(v), K.pct(v)], ["—", "—"]));
document.documentElement.lang = "en";
assert.equal(K.num(1234.5), "1,234.50");

// ---- éléments : jamais de HTML interprété, attributs absents ignorés
const made = [];
document.createElement = (tag) => {
    const el = { tag, attrs: {}, children: [], on: {}, css: {}, setAttribute: (k, v) => { el.attrs[k] = v; }, getAttribute: (k) => el.attrs[k], addEventListener: (k, f) => { el.on[k] = f; },
        appendChild: (c) => el.children.push(c), style: { setProperty: (k, v) => { el.css[k] = v; } }, remove() { made.splice(made.indexOf(el), 1); } };
    return el;
};
document.createTextNode = (t) => ({ text: t });
const click = () => {};
const el = K.h("div", { class: "a", text: "<b>", hidden: true, title: null, disabled: false, id: undefined, onclick: click, style: { "--w": "3%" }, "data-n": 0 }, ["x", 2, null, false, K.h("i")]);
assert.deepEqual([el.className, el.textContent, el.attrs, el.on.click === click, el.css], ["a", "<b>", { hidden: "", "data-n": 0 }, true, { "--w": "3%" }]);
assert.deepEqual(el.children.map((c) => c.text || c.tag), ["x", "2", "i"]);
assert.equal(K.h("p", { style: "color:red" }).attrs.style, "color:red");

(async () => {
    // ---- scripts à la demande : une fois chacun, déjà posés ignorés, échec retentable
    document.head = { appendChild: (s) => made.push(s) };
    document.scripts = [{ getAttribute: () => "/static/chart_kit.js?v=1" }];
    const urls = ["/static/chart_kit.js?v=1", "/static/r.js?v=2"];
    const first = K.load(urls);
    K.load(urls).catch(() => {});
    assert.deepEqual(made.map((s) => [s.src, s.async]), [["/static/r.js?v=2", false]]);
    made[0].onerror();
    await assert.rejects(first);
    const again = K.load(urls);
    assert.equal(made.length, 1);
    made[0].onload();
    await again;
    await K.load(urls);
    assert.equal(made.length, 1);

    // ---- une seule demande utile à la fois (IV12) : la nouvelle interrompt la précédente, une saisie n'en fait partir qu'une
    const one = K.latest(), got = [], signals = [];
    const ask = (name, wait) => one((signal) => { signals.push([name, signal]); return new Promise((ok) => setTimeout(() => ok(name), 5)); }, wait).then((v) => got.push(v));
    ask("a"); ask("b"); ask("c", 20); ask("d", 20);
    await new Promise((r) => setTimeout(r, 60));
    assert.deepEqual([got, signals.map((s) => [s[0], s[1].aborted])], [["d"], [["a", true], ["b", true], ["d", false]]]);
    await assert.rejects(one(() => Promise.reject(new Error("panne"))), /panne/);

    // ---- vitesse ressentie : ni symbole ni numéro, 40 ouvertures par page, 4 versions
    const V = require(path.join(STATIC, "vitals.js"));
    // IV9 : compteur des pages ouvertes, gardé d'une version à l'autre ; une page à paramètre (adresse vide) n'y entre pas.
    let pages = V.opened(null, "/ml", 1000);
    pages = V.opened(V.opened(pages, "/ml", 2000), "", 3000);
    assert.deepEqual(pages, { since: 1000, pages: { "/ml": 2 } });
    assert.deepEqual(V.neverOpened(pages, ["/", "/ml", "/dl"]), ["/", "/dl"]);
    assert.deepEqual(V.neverOpened(null, ["/"]), ["/"]);
    assert.deepEqual(["/", "/ml", "/targets/AAPL", "/runs/42/analyse"].map(V.pageName), ["/", "/ml", "/targets/…", "/runs/…"]);
    let store = null;
    for (let i = 1; i <= 50; i++) store = V.add(store, "v1", "/ml", { lcp: i * 10, react: i === 50 ? 80 : undefined });
    assert.deepEqual(V.summary(store), [{ version: "v1", page: "/ml", n: 40, lcp50: 300, lcp75: 400, react75: 80, server50: null }]);
    ["v2", "v3", "v4", "v5"].forEach((v) => { store = V.add(store, v, "/", { lcp: 5 }); });
    assert.deepEqual(store.versions.map((v) => v.id), ["v5", "v4", "v3", "v2"]);
    assert.deepEqual(V.summary("abîmé"), []);
    console.log("page_kit : ok");
})().catch((e) => { console.error(e); process.exit(1); });
