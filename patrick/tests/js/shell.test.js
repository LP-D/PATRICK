// static/shell.js : recherche de la palette Ctrl K, épingles et pages récentes, puces « machine » et « nuit », redémarrage du serveur, dates
// relatives, raccourcis clavier. Le vrai script, dans la page rendue par le serveur (argument 1), réseau et horloge simulés.
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { page, settle, clock, server } = require("./dom.js");
const HTML = fs.readFileSync(process.argv[2], "utf8");
const NOW = Date.UTC(2027, 0, 1, 12);

const TEXTS = { cmdk_empty: "Aucun résultat", pins_title: "Épingles", recent_title: "Récents", pin_add: "Épingler", pin_remove: "Retirer", chip_queue: "file {n}",
                dur_short_lt: "< 1 min", dur_short_min: "{m} min", dur_short_h: "{h} h {m}", dur_short_d: "{d} j {h} h", restart_wait: "PATRICK redémarre",
                restart_gone: "PATRICK ne répond plus", restart_done: "PATRICK est revenu", restart_reload: "Recharger",
                night_chip_failed: "Nuit : échec", night_chip_title: "{start} / {steps}", night_chip_none: "aucune" };
const PALETTE = [{ url: "/", label: "Accueil", group: "Marché", slug: "home" }, { url: "/runs", label: "Historique", group: "Modèles", slug: "runs" },
                 { url: "/simulate", label: "Simulateur", group: "Modèles", slug: "simulate" }, { url: "/macro", label: "Macro", group: "Marché", slug: "macro" }];
const ASSETS = [{ s: "RUN", n: "Action · Sunrun", g: "Actions" }, { s: "AAPL", n: "Action · Apple", g: "Actions" }, { s: "RY.PA", n: "Action · Crédit Agricole", g: "Actions" }];
const EXTRA = [{ u: "/connaissances/dictionnaire#term-auc", l: "AUC", g: "notion", k: "notion", a: "aire courbe" }];

async function open({ routes = {}, html = HTML, before, ...options } = {}) {
    const time = clock(NOW);
    const net = server({ "/api/run-state": { queue: [] }, "/api/app/boot": { boot_id: "a" }, "/api/night-status": {}, "/api/asset-index": ASSETS, "/api/search-index": EXTRA, ...routes });
    const p = page(html, { pathname: "/runs", globals: { ...time.globals, fetch: net.fetch, I18N: TEXTS, PATRICK_PALETTE: PALETTE, performance: { getEntriesByType: () => [] } }, ...options });
    if (before) before(p);
    p.run("watch.js", "shell.js");
    await settle();
    return { ...p, net, time, labels: () => p.document.querySelectorAll("#cmdk-list .cmdk-item").map((li) => li.querySelector("span").textContent) };
}
const press = (p, key, more = {}) => { const ev = new p.window.Event("keydown", { bubbles: true, key, ...more }); ev.target = p.document.body; p.document.dispatchEvent(ev); return ev; };

(async () => {
    // ---- palette : rien avant la saisie, puis symbole exact > début > nom ; accents et casse ignorés ; lettres dispersées en dernier recours
    let p = await open();
    assert.equal(p.net.to("/api/asset-index").length, 0, "l'index des actifs n'est lu qu'à l'ouverture");
    p.$("cmdk-open").click();
    await settle();
    assert.deepEqual(p.labels(), ["Accueil", "Historique", "Simulateur", "Macro"]);
    assert.deepEqual(p.net.to("/api/asset-index").map((c) => c.url), ["/api/asset-index?lang=fr"]);
    const search = (text) => { p.set(p.$("cmdk-input"), text, "input"); return p.labels(); };
    assert.equal(search("run")[0], "Action · Sunrun", "symbole exact avant l'adresse /runs");
    assert.ok(p.labels().includes("Historique"), "une page se trouve aussi par son adresse");
    assert.deepEqual(search("CRÉDIT"), ["Action · Crédit Agricole"]);
    assert.deepEqual(search("credit"), ["Action · Crédit Agricole"]);
    assert.deepEqual(search("hst"), ["Historique"]);
    assert.deepEqual(search("auc"), ["AUC"]);
    assert.deepEqual(search("zzz"), []);
    assert.equal(p.$("cmdk-list").textContent, "Aucun résultat");
    search("sim");
    assert.ok(p.key(p.$("cmdk-input"), "Enter").defaultPrevented);
    assert.equal(p.window.location.href, "/simulate");
    press(p, "Escape");
    assert.ok(p.$("cmdk").hidden);

    // ---- impression : palette claire le temps de l'impression, sans redessiner les courbes (Edge les laisserait blanches), puis retour
    for (const chosen of ["dark", "light", null]) {
        const q = await open(), root = q.document.documentElement, say = (type) => q.window.dispatchEvent(new q.window.Event(type));
        if (chosen) root.setAttribute("data-theme", chosen); else root.removeAttribute("data-theme");
        q.window.addEventListener("patrick:themechange", () => assert.fail("aucun graphique redessiné pendant l'impression"));
        say("beforeprint");
        say("beforeprint");
        assert.equal(root.getAttribute("data-theme"), "light");
        assert.equal(root.getAttribute("data-print-from"), chosen || "dark");
        say("afterprint");
        assert.equal(root.getAttribute("data-theme"), chosen);
        assert.equal(root.getAttribute("data-print-from"), null);
    }

    // ---- 30 actifs au plus ; une seconde page reprend l'index gardé, sans le redemander
    p = await open({ routes: { "/api/asset-index": Array.from({ length: 50 }, (_, i) => ({ s: "ZZ" + i, n: "Action · ZZ" + i, g: "Actions" })) } });
    press(p, "/");
    await settle();
    assert.ok(!p.$("cmdk").hidden, "« / » ouvre la palette");
    p.set(p.$("cmdk-input"), "zz", "input");
    assert.equal(p.labels().length, 30);
    const kept = p.window.sessionStorage;
    p = await open({ before: (q) => { q.window.sessionStorage = kept; } });
    press(p, "k", { ctrlKey: true });
    await settle();
    assert.equal(p.net.to("/api/asset-index").length, 0);

    // ---- épingler : touche P, étoile, liste de la barre latérale, tête de palette ; relue abîmée, la liste repart de zéro
    p = await open({ search: "?vue=analyses" });
    press(p, "p");
    assert.deepEqual(JSON.parse(p.window.localStorage.getItem("patrick-pins")).map((x) => x.url), ["/runs?vue=analyses"]);
    assert.equal(p.$("pin-toggle").getAttribute("aria-pressed"), "true");
    assert.ok(!p.$("sidebar-pins").hidden);
    p.$("cmdk-open").click();
    assert.equal(p.document.querySelector("#cmdk-list .cmdk-group").textContent, "Épingles");
    p.$("pins-list").querySelector("button").click();
    assert.ok(p.$("sidebar-pins").hidden && p.$("pin-toggle").getAttribute("aria-pressed") === "false");
    p = await open({ before: (q) => q.window.localStorage.setItem("patrick-pins", "{abîmé") });
    assert.ok(p.$("sidebar-pins").hidden);

    // ---- pages récentes : la dernière en tête, sans doublon, huit au plus ; un volet de /split n'est pas une visite
    const visited = Array.from({ length: 9 }, (_, i) => ({ url: i === 3 ? "/runs" : "/p" + i, title: "P" + i }));
    p = await open({ before: (q) => q.window.localStorage.setItem("patrick-recent", JSON.stringify(visited)) });
    const recent = JSON.parse(p.window.localStorage.getItem("patrick-recent")).map((x) => x.url);
    assert.deepEqual(recent, ["/runs", "/p0", "/p1", "/p2", "/p4", "/p5", "/p6", "/p7"]);
    p = await open({ before: (q) => q.document.documentElement.setAttribute("data-embed", "") });
    assert.equal(p.window.localStorage.getItem("patrick-recent"), null);

    // ---- raccourcis : « ? » ouvre et ferme la liste, rien ne part quand on écrit dans un champ
    p = await open();
    press(p, "?");
    assert.ok(!p.$("kbd-help").hidden);
    press(p, "Escape");
    assert.ok(p.$("kbd-help").hidden);
    const typing = new p.window.Event("keydown", { bubbles: true, key: "p" });
    p.$("cmdk-input").dispatchEvent(typing);
    assert.equal(p.window.localStorage.getItem("patrick-pins"), null);

    // ---- puce « machine » : cachée sans travail, sinon run, avancement, file et durée
    assert.ok(p.$("machine-chip").hidden);
    const chip = async (state) => { const q = await open({ routes: { "/api/run-state": state } }); return [q.$("machine-chip").querySelector(".machine-chip-text").textContent, q.$("machine-chip")]; };
    const run = { name: "GSPC", kind: "dl", progress: { done: 1, total: 3 } };
    let [text, el] = await chip({ active_run: run, queue: [{}, {}], queue_eta: { total_s: 2 * 3600 + 5 * 60 } });
    assert.equal(text, "▶ GSPC · 33 % · file 2 · ≈ 2 h 05");
    assert.equal(el.href, "/dl#machine-card");
    [text, el] = await chip({ active_run: { ...run, status: "paused" }, queue: [] });
    assert.ok(text.startsWith("❚❚ GSPC") && el.classList.contains("is-paused"));
    for (const [seconds, label] of [[20, "< 1 min"], [90, "2 min"], [59 * 60, "59 min"], [47 * 3600, "47 h 00"], [50 * 3600, "2 j 2 h"]]) {
        assert.equal((await chip({ queue: [{}], queue_eta: { total_s: seconds } }))[0], "file 1 · ≈ " + label);
    }

    // ---- puce « nuit » : seulement quand la nuit s'est mal passée
    assert.ok(p.$("night-chip").hidden);
    p = await open({ routes: { "/api/night-status": { status: "failed", started: "2026-12-31T22:00", failed_steps: ["fonds"] } } });
    assert.ok(!p.$("night-chip").hidden && p.$("night-chip").classList.contains("is-alert"));
    assert.equal(p.$("night-chip").title, "2026-12-31 22:00 / fonds");

    // ---- serveur relancé : page rechargée, sauf si une saisie serait perdue
    p = await open();
    p.net.routes["/api/app/boot"] = { boot_id: "b" };
    await p.time.advance(15000);
    assert.equal(p.window.reloaded, 1);
    p = await open();
    p.document.dispatchEvent(new p.window.Event("input", { isTrusted: true }));
    p.net.routes["/api/app/boot"] = new Error("arrêté");
    await p.time.advance(17000);
    assert.equal(p.document.querySelector(".restart-note").textContent, "PATRICK redémarre");
    await p.time.advance(5 * 60000);
    assert.equal(p.document.querySelector(".restart-note").textContent, "PATRICK ne répond plus");
    p.net.routes["/api/app/boot"] = { boot_id: "b" };
    await p.time.advance(2000);
    assert.equal(p.window.reloaded, undefined);
    assert.equal(p.document.querySelector(".restart-note").textContent, "PATRICK est revenuRecharger");
    p.document.querySelector(".restart-note button").click();
    assert.equal(p.window.reloaded, 1);

    // ---- dates relatives, dans la langue de la page
    const at = (ms) => `<time class="rel-time" datetime="${new Date(NOW - ms).toISOString()}"></time>`;
    const times = `<main>${at(20000)}${at(5 * 60000)}${at(3 * 3600000)}${at(-2 * 86400000)}<time class="rel-time" datetime="bientôt">x</time></main>`;
    p = await open({ html: times });
    assert.deepEqual(p.document.querySelectorAll("time").map((t) => t.textContent), ["maintenant", "il y a 5 minutes", "il y a 3 heures", "après-demain", "x"]);
    p = await open({ html: times, lang: "en" });
    assert.equal(p.document.querySelectorAll("time")[1].textContent, "5 minutes ago");
    console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
