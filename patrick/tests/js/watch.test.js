// Tests de static/watch.js (PE2) : une question à la fois, rien onglet caché, reprise au retour, trois nouveaux essais espacés puis un arrêt dit.
// Horloge et réseau simulés. Lancé par tests/webapp/test_page_kit_js.py.
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");

let now = 0, seq = 0, timers = [], calls = [], onVisible = [];
globalThis.window = globalThis;
globalThis.setTimeout = (f, ms) => { timers.push({ id: ++seq, at: now + (ms || 0), f }); return seq; };
globalThis.clearTimeout = (id) => { timers = timers.filter((t) => t.id !== id); };
globalThis.document = { hidden: false, addEventListener: (k, f) => { onVisible.push(f); }, removeEventListener: (k, f) => { onVisible = onVisible.filter((g) => g !== f); } };
globalThis.fetch = (url, opts) => new Promise((resolve, reject) => {
    calls.push({ at: now, url, ok: (data) => resolve({ ok: true, json: () => Promise.resolve(data) }), http: (status) => resolve({ ok: false, status }), fail: () => reject(new Error("réseau")) });
    if (opts.signal) opts.signal.addEventListener("abort", () => reject(new Error("trop long")));
});
require(path.join(__dirname, "..", "..", "patrick", "webapp", "static", "watch.js"));
const settle = () => new Promise((r) => setImmediate(r));
async function advance(ms) {
    const end = now + ms;
    for (;;) {
        const next = timers.filter((t) => t.at <= end).sort((a, b) => a.at - b.at)[0];
        if (!next) break;
        timers = timers.filter((t) => t !== next);
        now = next.at;
        next.f();
        await settle();
    }
    now = end;
}
const visible = async (yes) => { document.hidden = !yes; onVisible.slice().forEach((f) => f()); await settle(); };
const reset = () => { now = 0; timers = []; calls = []; onVisible = []; document.hidden = false; };
const last = () => calls[calls.length - 1];

(async () => {
    // une question à la fois, `every` après la réponse ; `false` finit
    let seen = [];
    PatrickWatch.start({ url: () => "/x", every: () => 1000, now: true, read: (d) => { seen.push(d.n); return d.n < 2; } });
    assert.equal(calls.length, 1);
    await advance(5000);
    assert.equal(calls.length, 1, "la réponse lente n'empile pas les questions");
    last().ok({ n: 1 }); await settle();
    await advance(999); assert.equal(calls.length, 1);
    await advance(1); assert.equal(calls.length, 2);
    last().ok({ n: 2 }); await settle();
    await advance(60000);
    assert.deepEqual([calls.length, seen, onVisible.length], [2, [1, 2], 0]);

    // onglet caché : plus un appel ; au retour, tout de suite
    reset();
    const w = PatrickWatch.start({ url: "/x", every: 1000, read: () => {} });
    await advance(1000); last().ok({}); await settle();
    await visible(false); await advance(600000);
    assert.equal(calls.length, 1);
    await visible(true);
    assert.equal(calls.length, 2);
    // caché pendant une question : sa réponse est lue, mais rien ne repart ; au retour, une seule question
    await visible(false); last().ok({}); await settle(); await advance(60000);
    assert.equal(calls.length, 2);
    await visible(true); await visible(true);
    assert.equal(calls.length, 3);
    w.stop(); last().ok({}); await settle(); await advance(60000);
    assert.deepEqual([calls.length, onVisible.length], [3, 0], "arrêté : plus rien, même une réponse en route");
    // démarré onglet caché
    reset(); document.hidden = true;
    PatrickWatch.start({ url: "/x", every: 1000, now: true, read: () => {} }).stop;
    await advance(5000); assert.equal(calls.length, 0);
    await visible(true); assert.equal(calls.length, 1);

    // pannes : essais de plus en plus espacés, `back` à la première réponse, compteur remis à zéro
    reset();
    let log = [];
    const o = { url: "/x", every: 1000, now: true, read: () => { log.push("lu"); }, miss: (n, max) => log.push(n + "/" + max), back: () => log.push("retour"), lost: () => log.push("perdu") };
    PatrickWatch.start(o);
    last().fail(); await settle(); await advance(2000); assert.equal(calls.length, 2);
    last().http(500); await settle(); await advance(3999); assert.equal(calls.length, 2); await advance(1); assert.equal(calls.length, 3);
    last().ok({}); await settle(); await advance(1000);
    assert.deepEqual(log, ["1/3", "2/3", "retour", "lu"]);
    log = [];
    for (let i = 0; i < 4; i++) { last().fail(); await settle(); await advance(30000); }
    assert.deepEqual(log, ["1/3", "2/3", "3/3", "perdu"]);
    const n = calls.length;
    await advance(600000); await visible(true);
    assert.equal(calls.length, n, "arrêté après trois nouveaux essais");

    // sans fin (barre d'actualisation) : jamais plus de 30 s entre deux essais ; une réponse qui ne vient pas compte comme une panne
    reset();
    PatrickWatch.start({ url: "/x", every: 2000, now: true, retries: Infinity, read: () => {}, lost: () => assert.fail() });
    for (let i = 0; i < 12; i++) { last().fail(); await settle(); await advance(30000); }
    assert.equal(calls.length, 13);
    await advance(20000); await advance(30000);
    assert.equal(calls.length, 14, "20 s sans réponse : abandonnée puis redemandée");

    // une erreur de la page dans `read` n'arrête pas le suivi, et n'est pas prise pour une panne du serveur
    reset();
    process.once("unhandledRejection", () => {});
    PatrickWatch.start({ url: "/x", every: 1000, now: true, read: () => { throw new Error("page"); }, miss: () => assert.fail() });
    last().ok({}); await settle(); await advance(1000);
    assert.equal(calls.length, 2);
    console.log("watch : ok");
})().catch((e) => { console.error(e); process.exit(1); });
