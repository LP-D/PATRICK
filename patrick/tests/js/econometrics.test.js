// Page Économétrie (static/econometrics.js) sur le VRAI gabarit : page rendue par le serveur, passée en argument par
// tests/webapp/test_page_scripts_js.py. Réponses du serveur simulées ; les graphiques sont remplacés par un relevé de leurs réglages.
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { page, settle } = require("./dom.js");
const HTML = fs.readFileSync(process.argv[2], "utf8");
const SERIES = '<optgroup label="Essai"><option value="^GSPC" data-text="^gspc s&amp;p 500">S&amp;P 500</option><option value="MC.PA" data-text="mc.pa lvmh">LVMH</option></optgroup>';

const META = { n_obs: 2500, start: "2016-01-04", end: "2026-01-02", periodicity: "daily", transform: { kind: "logret" }, seasonal_period: null, ohlc_possible: false };
const seriesBody = (meta) => ({ meta: { ...META, ...meta }, result: { dates: ["2016-01-04", "2016-01-05"], values: [0.1, -0.2] } });
const test1 = (over) => ({ stat: -3.2, pvalue: 0.0004, lags: 2, null: "unit_root", reject: true, ...over });
const UNITROOT = { result: { unit_root: { verdict: "stationary", n_obs: 2500, tests: { adf: test1(), kpss: test1({ null: "stationary", reject: false, pvalue: 0.1 }), pp: test1(), dfgls: { error: "série trop courte", null: "unit_root" } } } } };
const ONLINE = { result: { breaks: [], dates: [], recent: [], threshold: 0.5, recent_window: 20, warmup: 100, n_obs: 2500 }, cached: true };

function load({ hash = "", answers = {}, copy = async () => {} } = {}) {
    const calls = [], charts = [];
    const p = page(HTML, { hash, globals: {
        I18N: {}, PatrickPlural: (t, params) => t + (params ? JSON.stringify(params) : ""), navigator: { clipboard: { writeText: copy } },
        PatrickPlot: { parseDate: (d) => Date.parse(d), create: (_host, o) => charts.push(o) },
        fetch: (url) => {
            const u = new URL(url, "http://localhost"), study = u.pathname.split("/").pop();
            const call = { study, params: Object.fromEntries(u.searchParams) };
            calls.push(call);
            const a = answers[study];
            if (a === "attente") return new Promise((done) => { call.reply = (body, ok = true) => done({ ok, json: async () => body }); });
            return Promise.resolve({ ok: !(a && a.error), json: async () => a || (study === "series" ? seriesBody() : UNITROOT) });
        },
    } });
    p.$("eco-series").innerHTML = SERIES;
    p.$("eco-series").value = "";
    p.run("page_kit.js", "charts.js", "econometrics_guide.js", "econometrics.js");
    return Object.assign(p, { calls, charts, text: (id) => p.$(id).textContent, pick: async (s) => { p.set(p.$("eco-series"), s); await settle(); } });
}

(async () => {
    // ---- sans série : rien n'est demandé, la page dit quoi faire
    let p = load();
    assert.equal(p.calls.length, 0);
    p.$("eco-ur-run").click();
    assert.equal(p.text("eco-ur-out"), "eco_pick_first");
    p.$("eco-share").click();
    assert.equal(p.text("eco-share-status"), "eco_pick_first");
    assert.equal(p.calls.length, 0);

    // ---- choisir une série la charge, puis lance les tests de stationnarité ; dix ans par défaut
    await p.pick("^GSPC");
    assert.deepEqual(p.calls.map((c) => c.study), ["series", "unitroot"]);
    const wanted = new Date(); wanted.setFullYear(wanted.getFullYear() - 10);
    assert.equal(p.calls[0].params.start, wanted.toISOString().slice(0, 10));
    assert.equal(p.calls[0].params.symbol, "^GSPC");
    assert.ok(!("d_frac" in p.calls[0].params));
    assert.match(p.text("eco-status"), /"n":2500/);
    assert.match(p.text("eco-ur-out"), /^eco_v_stationary/, "le verdict vient en premier");
    assert.match(p.text("eco-ur-out"), /<0,001/);
    assert.match(p.text("eco-ur-out"), /série trop courte/, "un test impossible est dit, les autres restent");
    assert.match(p.window.location.hash, /study=unitroot/);
    const proxies = p.document.querySelectorAll("#eco-var-proxy option");
    assert.deepEqual(proxies.filter((o) => o.disabled).map((o) => o.value), ["parkinson", "garman_klass"], "pas d'OHLC : ces mesures sont grisées");
    assert.ok(p.$("eco-seasonal-wrap").hidden);

    // ---- différenciation fractionnaire, période
    p.set(p.$("eco-transform"), "fracdiff");
    await settle();
    assert.ok(!p.$("eco-frac-wrap").hidden);
    assert.equal(p.calls.at(-1).params.d_frac, "0.4");
    p.document.querySelector(".range-btn[data-years=0]").click();
    await settle();
    assert.ok(!("start" in p.calls.at(-1).params), "toute la période : aucun début envoyé");
    assert.deepEqual(p.document.querySelectorAll(".range-btn.active").map((b) => b.dataset.years), ["0"]);

    // ---- résultat servi par le cache, erreur du serveur, réponse illisible
    p = load({ answers: { online_breaks: ONLINE, dependence: { error: "moins de 100 points" } } });
    await p.pick("MC.PA");
    p.$("eco-ob-run").click();
    p.$("eco-dep-run").click();
    await settle();
    assert.match(p.text("eco-ob-out"), /^eco_ob_v_none.*eco_cached$/);
    assert.match(p.text("eco-dep-out"), /moins de 100 points/);
    assert.equal(p.document.querySelector("#eco-dep-out .banner-error").getAttribute("role"), "alert");

    // ---- une réponse en retard n'écrase pas la dernière demande
    p = load({ answers: { online_breaks: "attente" } });
    await p.pick("MC.PA");
    p.$("eco-ob-run").click();
    p.$("eco-ob-run").click();
    const [first, second] = p.calls.filter((c) => c.study === "online_breaks");
    second.reply(ONLINE);
    await settle();
    first.reply({ error: "ancienne réponse" }, false);
    await settle();
    assert.match(p.text("eco-ob-out"), /^eco_ob_v_none/);

    // ---- grille et prévision : rien n'est lancé sans aucun modèle coché, sinon la liste part entière
    const sent = () => p.calls.filter((c) => c.study === "variance_grid");
    const models = p.document.querySelectorAll(".eco-grid-model");
    models.forEach((b) => { b.checked = false; });
    p.$("eco-grid-run").click();
    assert.equal(sent().length, 0);
    models[0].checked = models[1].checked = true;
    p.$("eco-grid-run").click();
    assert.equal(sent()[0].params.models, models[0].value + "," + models[1].value);
    p.document.querySelectorAll("#eco-fc-specs input").forEach((b) => { b.checked = false; });
    p.$("eco-fc-run").click();
    assert.ok(!p.calls.some((c) => c.study === "forecast"));

    // ---- onglets : un seul panneau visible, flèches du clavier en boucle
    const tabs = p.document.querySelectorAll(".exp-tabs [role=tab]");
    const shown = () => p.document.querySelectorAll(".exp-panel").filter((x) => !x.hidden).map((x) => x.id);
    tabs[2].click();
    assert.deepEqual(shown(), ["eco-panel-mean"]);
    tabs[0].click();
    p.key(tabs[0], "ArrowLeft");
    assert.deepEqual(shown(), ["eco-panel-" + tabs.at(-1).dataset.panel]);
    assert.equal(p.document.activeElement, tabs.at(-1));
    assert.deepEqual(tabs.map((t) => t.tabIndex), [-1, -1, -1, -1, -1, 0]);

    // ---- filtre de la liste : un groupe sans série trouvée disparaît
    p.set(p.$("eco-filter"), " LVMH", "input");
    assert.deepEqual(p.$("eco-series").options.map((o) => o.hidden), [true, false]);
    p.set(p.$("eco-filter"), "rien", "input");
    assert.ok(p.document.querySelector("#eco-series optgroup").hidden);

    // ---- adresse partagée : série, réglages et onglet repris, l'étude demandée est lancée (et pas la stationnarité)
    p = load({ hash: "#s=MC.PA&t=logret&from=&study=online_breaks&p.mean_run=9999999", answers: { online_breaks: ONLINE } });
    const before = p.$("eco-ob-run-len").value;
    await settle();
    assert.deepEqual(p.calls.map((c) => c.study), ["series", "online_breaks"]);
    assert.equal(p.calls[0].params.symbol, "MC.PA");
    assert.equal(p.calls[1].params.mean_run, before, "un réglage hors bornes est ignoré");
    p = load({ hash: "#s=INCONNU&study=har" });
    await settle();
    assert.equal(p.calls.length, 0);
    assert.match(p.text("eco-share-status"), /eco_share_unknown.*INCONNU/);

    // ---- assistant : chaque question propose au moins un test ; copie refusée : l'adresse est affichée
    p = load({ copy: async () => { throw new Error("refusé"); } });
    const guide = p.$("eco-guide");
    assert.ok(guide.options.length > 10);
    for (const o of guide.options.slice(1)) {
        p.set(guide, o.value);
        assert.ok(p.document.querySelectorAll("#eco-guide-out tbody tr").length >= 1, o.value);
    }
    await p.pick("^GSPC");
    p.$("eco-share").click();
    await settle();
    assert.match(p.text("eco-share-status"), /^eco_share_failed http/);
    console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
