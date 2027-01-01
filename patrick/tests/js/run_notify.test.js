// static/run_notify.js : cloche de fin de run. Rien ne part tant qu'elle est coupée ; un run qui quitte la file est annoncé une fois, même
// terminé entre deux pages ; un run retiré de la file (404) ne l'est pas ; trois bandeaux au plus.
"use strict";
const assert = require("node:assert/strict");
const { page, settle, clock, server } = require("./dom.js");
const HTML = '<button id="notify-toggle"><span class="icon-bell-on" hidden></span><span class="icon-bell-off"></span></button>';
const TEXTS = { nt_toggle_on: "Activée", nt_toggle_off: "Coupée", nt_toggle_denied: "Refusée", nt_done: "{name} terminé", nt_error: "{name} en erreur", nt_body_done: "{kind}", nt_body_error: "{kind}",
                nt_open: "Ouvrir", nt_close: "Fermer", nt_test: "Cloche activée", nt_more: "et {n} de plus" };
const run = (id, more = {}) => ({ id, name: id.toUpperCase(), kind: "ml", ...more });

async function open({ on = false, known = null, routes = {}, permission = "granted" } = {}) {
    const time = clock(), net = server({ "/api/run-state": { queue: [] }, ...routes }), system = [];
    function Notification(title, options) { system.push({ title, ...options }); }
    Notification.permission = permission;
    Notification.requestPermission = async () => "granted";
    const p = page(HTML, { globals: { ...time.globals, fetch: net.fetch, I18N: TEXTS, Notification } });
    if (on) p.window.localStorage.setItem("patrick-notify", "1");
    if (known) p.window.sessionStorage.setItem("patrick-notify-known", JSON.stringify(known));
    p.run("plural.js", "run_notify.js");
    await settle();
    return { ...p, net, time, system, toasts: () => p.document.querySelectorAll(".run-toast").map((t) => t.querySelector("span").textContent) };
}

(async () => {
    // ---- coupée : aucun appel, même après plusieurs minutes
    let p = await open();
    await p.time.advance(300000);
    assert.equal(p.net.calls.length, 0);
    assert.equal(p.$("notify-toggle").getAttribute("aria-label"), "Coupée");

    // ---- activée : choix retenu, bandeau d'essai, puis une question toutes les 15 s ; coupée de nouveau, plus rien
    p.$("notify-toggle").click();
    await settle();
    assert.equal(p.window.localStorage.getItem("patrick-notify"), "1");
    assert.equal(p.$("notify-toggle").getAttribute("aria-pressed"), "true");
    assert.deepEqual(p.toasts(), ["Cloche activée"]);
    await p.time.advance(45000);
    assert.equal(p.net.calls.length, 4);
    p.$("notify-toggle").click();
    await p.time.advance(60000);
    assert.equal(p.net.calls.length, 4);
    assert.deepEqual(p.toasts(), [], "le bandeau d'essai s'est retiré seul au bout de 15 s");

    // ---- fin d'un run : annoncée une seule fois, avec un lien vers sa page
    p = await open({ on: true, routes: { "/api/run-state": { active_run: run("a b"), queue: [run("x")] }, "/runs/a%20b/status": { status: "done" } } });
    p.net.routes["/api/run-state"] = { active_run: run("x"), queue: [] };
    await p.time.advance(15000);
    assert.deepEqual(p.toasts(), ["A B terminé"]);
    assert.equal(p.document.querySelector(".run-toast a").href, "/runs/a%20b");
    assert.deepEqual(p.system.map((n) => [n.title, n.body]), [["A B terminé", "ML"]]);
    await p.time.advance(30000);
    assert.equal(p.system.length, 1);

    // ---- terminé pendant qu'on changeait de page ; erreur dite comme telle ; retiré de la file ou encore en cours : silence
    p = await open({ on: true, known: { bad: run("bad"), gone: run("gone"), still: run("still") },
                     routes: { "/runs/bad/status": { status: "error" }, "/runs/gone/status": 404, "/runs/still/status": { status: "running" } } });
    assert.deepEqual(p.toasts(), ["BAD en erreur"]);
    assert.ok(p.document.querySelector(".run-toast").classList.contains("run-toast-error"));

    // ---- cinq fins d'un coup : trois bandeaux, le reste compté ; notification du système refusée : les bandeaux restent
    const five = Object.fromEntries(["a", "b", "c", "d", "e"].map((id) => [id, run(id)]));
    p = await open({ on: true, known: five, permission: "denied", routes: { "/runs/": { status: "done" } } });
    assert.deepEqual(p.toasts(), ["A terminé", "B terminé", "C terminé", "et 2 de plus"]);
    assert.equal(p.system.length, 0);
    assert.equal(p.$("notify-toggle").title, "Refusée");

    // ---- serveur arrêté : rien d'affiché, la file connue est gardée et la fin est annoncée à son retour
    p = await open({ on: true, known: { a: run("a") }, routes: { "/api/run-state": new Error("arrêté"), "/runs/a/status": { status: "done" } } });
    assert.deepEqual(p.toasts(), []);
    p.net.routes["/api/run-state"] = { queue: [] };
    await p.time.advance(15000);
    assert.deepEqual(p.toasts(), ["A terminé"]);

    // ---- onglet caché : une question par minute au lieu de quatre, et une tout de suite au retour
    p = await open({ on: true });
    p.document.hidden = true;
    await p.time.advance(15000);
    const before = p.net.calls.length;
    await p.time.advance(120000);
    assert.equal(p.net.calls.length, before + 2);
    p.document.hidden = false;
    p.document.dispatchEvent(new p.window.Event("visibilitychange"));
    assert.equal(p.net.calls.length, before + 3);
    console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
