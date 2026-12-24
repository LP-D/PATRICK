// Suivi d'un run : on exécute les vraies fonctions de `app.js` et `machine.js` (découpées dans leur source) avec un temps et un serveur simulés.
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const read = (f) => fs.readFileSync(path.join(__dirname, "..", "..", "patrick", "webapp", "static", f), "utf8").replace(/\r\n/g, "\n");
const cut = (src, from, to) => {
    const a = src.indexOf(from), b = src.indexOf(to, a);
    assert.ok(a >= 0 && b > a, `repère absent : ${from}`);
    return src.slice(a, b);
};
const settle = async () => { for (let i = 0; i < 12; i++) await Promise.resolve(); };

function clock() {
    let now = 0, next = 1, timers = new Map();
    return {
        now: () => now,
        set: (fn, ms) => { timers.set(next, { fn, at: now + ms }); return next++; },
        clear: (id) => timers.delete(id),
        async advance(ms) {
            const end = now + ms;
            for (;;) {
                const due = [...timers].filter(([, t]) => t.at <= end).sort((x, y) => x[1].at - y[1].at)[0];
                if (!due) break;
                now = due[1].at;
                timers.delete(due[0]);
                due[1].fn();
                await settle();
            }
            now = end;
        },
    };
}

function tracker({ stream }) {
    const src = read("app.js"), c = clock(), listeners = {}, env = { calls: 0, streams: [], hidden: false, answer: null };
    const document = { get hidden() { return env.hidden; }, addEventListener: (name, fn) => { listeners[name] = fn; } };
    class EventSource { constructor(url) { this.url = url; this.open = true; env.streams.push(this); } close() { this.open = false; } }
    const window = stream ? { EventSource } : {};
    const code = `
        let trackedRunId = null, runFinished = false, detailPollTimer = null, detailStream = null, progressPanel = null;
        const logTail = {}, statusLine = {}, tr = (k, f) => f;
        function setProgress() {} function renderSteps() {} function refreshResults() {}
        function renderStatus(data) { if (data.status === "done") { runFinished = true; stopTracking(); } }
        ${cut(src, "    function startTracking(runId)", "    // 95 -> ")}
        ${cut(src, "    // Un onglet caché n'interroge pas", "    // AF19 :")}
        return { startTracking, startDetailPolling };`;
    const fetch = async () => { env.calls += 1; return { json: async () => env.answer }; };
    const api = new Function("window", "document", "EventSource", "fetch", "setTimeout", "clearTimeout", "Date", code)(
        window, document, EventSource, fetch, c.set, c.clear, { now: c.now });
    return { env, api, clock: c, show(hidden) { env.hidden = hidden; listeners.visibilitychange(); } };
}

(async () => {
    const run = (done, status = "running") => ({ id: "a", status, phase: "scan", progress: { done, total: 9 }, log_tail: [] });

    // RA25 : un flux par onglet VISIBLE ; caché, il est fermé ; au retour, un seul flux et une lecture immédiate
    let t = tracker({ stream: true });
    t.env.answer = run(1);
    t.api.startTracking("a");
    const open = () => t.env.streams.filter((s) => s.open).length;
    assert.equal(open(), 1);
    t.show(true);
    assert.equal(open(), 0, "un onglet caché garde son flux");
    t.api.startTracking("a");
    assert.equal(open(), 0);
    const before = t.env.calls;
    t.show(false);
    await settle();
    assert.equal(open(), 1);
    assert.equal(t.env.calls, before + 1);
    // un flux qui tombe : retour à l'interrogation, pas de second flux
    t.env.streams.at(-1).onerror();
    await t.clock.advance(3000);
    assert.equal(open(), 0);
    assert.ok(t.env.calls > before + 2);

    // RA26 : une minute sans changement coûte bien moins de 40 lectures ; un changement ramène à 1,5 s ; la fin arrête tout
    t = tracker({ stream: false });
    t.env.answer = run(1);
    t.api.startTracking("a");
    await settle();
    await t.clock.advance(60000);
    assert.ok(t.env.calls >= 6 && t.env.calls <= 14, `${t.env.calls} lectures en une minute immobile`);
    t.env.answer = run(2);
    await t.clock.advance(10000);
    const moved = t.env.calls;
    t.env.answer = run(3);
    await t.clock.advance(10000);
    assert.ok(t.env.calls > moved);
    t.api.startDetailPolling();                          // action de l'utilisateur : lecture dans les 1,5 s, une seule chaîne de lectures
    const asked = t.env.calls;
    await t.clock.advance(1500);
    assert.equal(t.env.calls, asked + 1);
    t.env.answer = run(9, "done");
    await t.clock.advance(20000);
    const ended = t.env.calls;
    await t.clock.advance(60000);
    assert.equal(t.env.calls, ended, "un run fini est encore interrogé");

    // RA27 : « Arrêt demandé » tout de suite ; un refus rend les boutons ; un arrêt jamais constaté est dit
    const msrc = read("machine.js"), c = clock();
    const button = () => ({ dataset: {}, attrs: {}, setAttribute(k, v) { this.attrs[k] = v; }, addEventListener(_n, fn) { this.click = fn; } });
    const pauseBtn = button(), stopBtn = button(), errors = [];
    let reply, state = { active: { id: "a", status: "running" }, queue: [] };
    const code = `
        var activeJobId = null, stopping = null, STOP_SLOW_MS = 20000, actionListeners = [];
        var runControls = { classList: { toggle() {} } };
        function tr(k, f) { return k; } function showControlError(m) { if (m) errors.push(m); }
        async function poll() { renderControls(state.active); }
        ${cut(msrc, "    function renderControls(active)", "    // --- durées")}
        ${cut(msrc, "    async function sendJobControl", "    queueToggle.addEventListener")}
        return { renderControls };`;
    const st = { get active() { return state.active; } };
    const m = new Function("pauseBtn", "stopBtn", "errors", "state", "fetch", "Date", code)(pauseBtn, stopBtn, errors, st, () => reply, { now: c.now });
    m.renderControls(state.active);
    assert.equal(stopBtn.textContent, "run_stop");

    reply = Promise.resolve({ ok: false, json: async () => ({}) });
    stopBtn.click();
    assert.equal(stopBtn.textContent, "run_stopping", "la demande n'est pas visible tout de suite");
    assert.equal(pauseBtn.disabled, true);
    await settle();
    assert.equal(stopBtn.textContent, "run_stop");
    assert.equal(pauseBtn.disabled, false);
    assert.deepEqual(errors, ["run_control_error"]);

    reply = Promise.resolve({ ok: true });
    stopBtn.click();
    await settle();
    assert.equal(stopBtn.textContent, "run_stopping", "confirmé avant d'avoir été vérifié");
    await c.advance(21000);
    m.renderControls(state.active);
    assert.equal(stopBtn.textContent, "run_stop");
    assert.equal(errors.at(-1), "run_stop_slow");

    stopBtn.click();
    state.active = { id: "b", status: "running" };       // la file est passée au suivant : l'arrêt est constaté
    await settle();
    assert.equal(stopBtn.textContent, "run_stop");
    assert.equal(errors.length, 2);
    console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
