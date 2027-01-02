// « Depuis ma dernière visite » (static/since_visit.js) : première visite muette, demi-heure entre deux visites, rechargement sans effet.
"use strict";
const assert = require("node:assert/strict");
const { page } = require("./dom.js");

const HTML = '<section id="since-visit" hidden><div data-since-url="/fragments/home-since"></div></section>';
const KEY = "patrick-last-visit", MIN = 60000;

function open(stored) {
    const p = page(HTML);
    if (stored !== undefined) p.window.localStorage.setItem(KEY, typeof stored === "string" ? stored : JSON.stringify(stored));
    p.run("since_visit.js");
    const box = p.document.getElementById("since-visit");
    return { shown: !box.hidden, url: box.querySelector("[data-since-url]").getAttribute("data-lazy-url"), kept: JSON.parse(p.window.localStorage.getItem(KEY)) };
}

const now = Date.now();
let r = open();
assert.ok(!r.shown && !r.url, "première visite : rien à comparer");
assert.ok(r.kept.seen >= now && r.kept.since === 0);

r = open({ seen: now - 5 * MIN, since: 0 });
assert.ok(!r.shown, "rechargement pendant la première visite");

r = open({ seen: now - 600 * MIN, since: 1 });
assert.ok(r.shown);
assert.equal(r.url, "/fragments/home-since?depuis=" + encodeURIComponent(new Date(now - 600 * MIN).toISOString()), "nouvelle visite : depuis la dernière ouverture");
assert.equal(r.kept.since, now - 600 * MIN);

r = open({ seen: now - 5 * MIN, since: now - 600 * MIN });
assert.equal(r.kept.since, now - 600 * MIN, "recharger la page ne change pas la date");
assert.ok(r.shown);

assert.ok(!open("{abîmé").shown, "stockage illisible : comme une première visite");
assert.ok(!open({ seen: now - 5 * MIN, since: now + 600 * MIN }).shown, "horloge reculée : pas de date à venir");
console.log("ok");
