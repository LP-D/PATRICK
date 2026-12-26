// CO10 et PE1 : une panne du serveur pendant un suivi se dit et se retente, dans news.js, earnings.js et macro_alfred.js ; cadence et fin de calcul
// de refresh_bar.js. Vrais scripts, horloge, réseau et page simulés. Lancé par tests/webapp/test_page_kit_js.py.
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const STATIC = path.join(__dirname, "..", "..", "patrick", "webapp", "static");
const load = (f) => { delete require.cache[require.resolve(path.join(STATIC, f))]; return require(path.join(STATIC, f)); };

let now = 0, seq = 0, timers = [], reply, asked, els, on, reloads;
globalThis.window = globalThis;
globalThis.location = { search: "", href: "", reload: () => { reloads += 1; } };
globalThis.setTimeout = (f, ms) => { timers.push({ id: ++seq, at: now + (ms || 0), f }); return seq; };
globalThis.clearTimeout = (id) => { timers = timers.filter((t) => t.id !== id); };
globalThis.CustomEvent = class { };
globalThis.localStorage = { getItem: () => null, setItem() {} };
globalThis.I18N = { watch_retry: "essai {n}/{max}", watch_lost: "perdu", watch_start_failed: "pas démarré {e}", news_refreshing: "collecte", news_refresh_failed: "échec {e}", news_refresh_done: "fini {added}",
    earn_snapshot_running: "{done}/{total}", earn_snapshot_done: "relevé {consensus}", earn_error_generic: "erreur {e}" };
globalThis.document = { hidden: false, documentElement: { lang: "fr" }, addEventListener: (k, f) => { (on[k] = on[k] || []).push(f); }, removeEventListener() {}, getElementById: (id) => els[id] || null,
    querySelector: (s) => els[s.replace("#", "")] || null, querySelectorAll: () => [], dispatchEvent() {}, scripts: [] };
globalThis.fetch = (url, o) => { asked.push([now, (o && o.method) || "GET", url]); return Promise.resolve().then(() => reply(url, o)); };
require(path.join(STATIC, "plural.js")); require(path.join(STATIC, "page_kit.js")); require(path.join(STATIC, "watch.js"));
const json = (d) => ({ ok: true, status: 200, json: () => Promise.resolve(d), text: () => Promise.resolve(d) });
const down = () => { throw new TypeError("Failed to fetch"); };
const settle = async () => { for (let i = 0; i < 4; i++) await new Promise((r) => setImmediate(r)); };
async function advance(ms) {
    const end = now + ms;
    for (;;) {
        const next = timers.filter((t) => t.at <= end).sort((a, b) => a.at - b.at)[0];
        if (!next) break;
        timers = timers.filter((t) => t !== next); now = next.at; next.f(); await settle();
    }
    now = end;
}
const reset = (e) => { now = 0; timers = []; asked = []; on = {}; reloads = 0; els = e; };
const node = (id, extra) => { const n = Object.assign({ id, textContent: "", disabled: false, dataset: {} }, extra); n.closest = (s) => (s === "button" || s === "#" + id ? n : null); return n; };
const click = (target) => on.click.forEach((f) => f({ target }));

(async () => {
    // ---- actualités
    const btn = node("news-refresh", { dataset: { url: "/go", statusUrl: "/state" } }), line = node("news-status");
    const fresh = () => { btn.disabled = false; reset({ "news-status": line }); load("news.js"); };
    fresh();
    reply = (u, o) => (o.method === "POST" ? json({}) : down());
    click(btn); await settle();
    assert.deepEqual([line.textContent, btn.disabled], ["collecte", true]);
    await advance(1500); assert.equal(line.textContent, "essai 1/3");
    reply = () => json({ running: true }); await advance(3000); assert.equal(line.textContent, "collecte");
    reply = () => json({ running: false, result: { added: 0 } }); await advance(1500);
    assert.deepEqual([line.textContent, btn.disabled], ["fini 0", false]);
    fresh(); reply = (u, o) => (o.method === "POST" ? json({}) : down());
    click(btn); await settle(); await advance(120000);
    assert.deepEqual([line.textContent, btn.disabled, asked.length], ["perdu", false, 5]);
    fresh(); reply = () => ({ ok: false, status: 503 });
    click(btn); await settle();
    assert.deepEqual([line.textContent, btn.disabled], ["échec HTTP 503", false]);

    // ---- résultats d'entreprises
    const snap = node("earn-snapshot"), say = node("earn-snapshot-status");
    reset({ "earn-snapshot": snap, "earn-snapshot-status": say }); load("earnings.js");
    reply = (u, o) => (o.method === "POST" ? json({}) : json({ snapshot: { running: true, done: 1, total: 9 } }));
    click(snap); await settle(); await advance(1200); assert.equal(say.textContent, "1/9");
    reply = down; await advance(1200); assert.deepEqual([say.textContent, snap.disabled], ["essai 1/3", true]);
    await advance(120000); assert.deepEqual([say.textContent, snap.disabled], ["perdu", false]);
    reply = (u, o) => (o.method === "POST" ? json({}) : json({ snapshot: { running: false, error: "quota" } }));
    click(snap); await settle(); await advance(1200); assert.equal(say.textContent, "erreur quota");

    // ---- macro : le compteur revient après une panne
    const host = {}, prog = node("alfred-progress", { textContent: "Calcul : 0 / 9 séries" });
    const section = node("alfred-vs-fred", { dataset: { running: "1" } }); section.closest = () => host;
    reset({ "alfred-vs-fred": section, "alfred-progress": prog }); load("macro_alfred.js");
    reply = down; on["patrick:content"][0]();
    await advance(3000); assert.equal(prog.textContent, "essai 1/3");
    reply = () => json({ running: true, done: 4, total: 9 }); await advance(6000); assert.equal(prog.textContent, "Calcul : 4 / 9 séries");
    reply = (u) => (/status/.test(u) ? json({ running: false }) : (section.dataset.running = "0", json("<p>fini</p>")));
    await advance(3000); assert.equal(host.innerHTML, "<p>fini</p>");
    section.dataset.running = "1"; reply = down; on["patrick:content"][0]();
    await advance(200000); assert.equal(prog.textContent, "perdu");
    const go = node("alfred-refresh", { textContent: "Calculer", dataset: { url: "/go", labelRunning: "Calcul…" } });
    click(go); await settle();
    assert.deepEqual([go.disabled, go.textContent, prog.textContent], [false, "Calculer", "pas démarré Failed to fetch"]);

    // ---- barre d'actualisation : 15 s au repos, 2 s pendant un calcul, un calcul jamais vu en cours se voit à sa date de fin
    const part = () => ({ textContent: "", style: {}, hidden: true, setAttribute() {}, removeAttribute() {}, addEventListener() {} });
    const makeBar = (data) => { const p = {}; return { hidden: true, dataset: Object.assign({ views: "a", tTitle: "{v}", tDone: "prêt" }, data), classList: { add() {}, remove() {} }, querySelector: (s) => (p[s] = p[s] || part()) }; };
    const view = (running, end) => () => json({ views: [{ name: "a", key: null, title: "A", running, fraction: 0.5, finished_at: end }], live: null });
    let bar = makeBar({});
    reset({ "refresh-bar": bar }); reply = view(false, "t0"); load("refresh_bar.js"); await settle();
    await advance(60000); assert.deepEqual([asked.length, bar.hidden], [5, true]);
    reply = view(true, "t0"); await advance(15000); assert.equal(bar.hidden, false);
    const before = asked.length; await advance(20000); assert.equal(asked.length - before, 10);
    reply = view(false, "t1"); await advance(2000);
    assert.deepEqual([bar.querySelector(".refresh-bar-label").textContent, bar.querySelector(".refresh-bar-reload").hidden], ["prêt", false]);
    bar = makeBar({});
    reset({ "refresh-bar": bar }); reply = view(false, "t0"); load("refresh_bar.js"); await settle();
    reply = view(false, "t1"); await advance(15000);
    assert.equal(bar.querySelector(".refresh-bar-label").textContent, "prêt", "calcul fini entre deux questions");
    // page « se prépare » : trois réponses vides, toujours à 2 s d'écart, puis elle se recharge
    reset({ "refresh-bar": makeBar({ autoReload: "1" }) }); reply = view(false, null); load("refresh_bar.js"); await settle();
    await advance(3999); assert.equal(reloads, 0); await advance(1); assert.equal(reloads, 1);
    console.log("tracking : ok");
})().catch((e) => { console.error(e); process.exit(1); });
