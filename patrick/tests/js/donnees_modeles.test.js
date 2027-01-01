// static/donnees.js et static/model_registry.js, dans leurs pages rendues par le serveur : /donnees, /modeles, fiche d'un couple (arguments 1 à 3).
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { page, settle, server } = require("./dom.js");
const [DONNEES, MODELES, FICHE] = process.argv.slice(2).map((f) => fs.readFileSync(f, "utf8"));

async function open(html, script, routes, globals = {}) {
    const net = server(routes), p = page(html, { globals: { fetch: net.fetch, I18N: {}, ...globals } });
    p.run("plural.js", "page_kit.js", "analysis_kit.js", script);
    await settle();
    const button = (el, text) => el.querySelectorAll("button").find((b) => b.textContent === text);
    return { ...p, net, button, column: (id, i) => p.$(id).querySelectorAll("tbody tr").map((tr) => tr.cells[i].textContent) };
}
const later = () => { let give; const wait = new Promise((r) => { give = r; }); return { wait, give }; };

// ================================================================ /donnees
const key = (k, kind) => ({ key: k, kind, n_snapshots: 2, rows: 10, cols: 3, date_min: "2020-01-01", date_max: "2026-12-31", created_at: "2026-12-31T22:00", pit_version: null });
const LAKE = { n_keys: 3, n_snapshots: 6, root: "D:/x", keys: [key("raw_GSPC", "raw"), key("user_or", "user"), key("RAW_aapl", "raw")] };
const snap = (id) => ({ snapshot_id: id, created_at: "2026-12-30T22:00", rows: 10, hash: "h" + id });
const col = (column, status) => ({ column, status, last_value: 1234.5, last_change: "2026-12-31", stale_days: 3, typical_days: 1, coverage_252: 0.5, first_date: "2020-01-01" });
const FRAME = { key: "raw_GSPC", snapshot_id: "s2", as_of: "2026-12-31", date_min: "2020-01-01", date_max: "2026-12-31", rows: 10, n_columns: 2, visible_rows: 10, known_snapshot: null, counts: { ok: 1, stale: 1, empty: 0 }, snapshots: [snap("s1"), snap("s2")], columns: [col("close", "ok"), col("vix", "stale")] };
const lists = [{ watchlist_id: 1, name: "Indices", symbols: ["^GSPC"], tags: [], note: "" }];
const donnees = (more = {}, globals) => open(DONNEES, "donnees.js", { "/api/donnees/lake": LAKE, "/api/donnees/frame": FRAME, "/api/donnees/symbols": [], "/api/donnees/revision-journal": { n: 0, rows: [] }, "/api/donnees/watchlists": lists, "/api/donnees/watchlists/1/overview": { tags: [], rows: [] }, ...more }, globals);

async function testDonnees() {
    // ---- onglets : un panneau à la fois, chargé à sa première ouverture seulement
    let p = await donnees({ "/api/donnees/quarantine": { n: 0 } });
    const tab = async (name) => { p.button(p.$("dx-tabs"), "dx_tab_" + name).click(); await settle(); };
    assert.deepEqual(p.net.calls.map((c) => c.url), ["/api/donnees/lake"]);
    await tab("quar"); await tab("lake"); await tab("quar");
    assert.equal(p.net.to("/api/donnees/quarantine").length, 1);
    assert.deepEqual(p.document.querySelectorAll("[data-panel]").filter((s) => !s.hidden).map((s) => s.dataset.panel), ["quar"]);
    assert.equal(p.$("dx-quar").textContent, "dx_u_none");

    // ---- lac : recherche sans casse, croisée avec le genre ; une clé ouvre le point dans le temps
    await tab("lake");
    const filters = p.$("dx-lake-controls");
    p.set(filters.querySelector("input"), "Raw_", "input");
    assert.deepEqual(p.column("dx-lake", 0), ["raw_GSPC", "RAW_aapl"]);
    p.set(filters.querySelector("select"), "user");
    assert.deepEqual(p.column("dx-lake", 0), []);
    p.set(filters.querySelector("select"), "all");
    p.$("dx-lake").querySelector("a[data-key]").click(); await settle();
    assert.ok(!p.$("dx-p-pit").hidden);
    assert.equal(p.net.to("/api/donnees/frame").at(-1).url, "/api/donnees/frame?key=raw_GSPC");

    // ---- colonnes : filtre par nom et « périmées seulement »
    assert.deepEqual(p.column("dx-pit", 0), ["close", "vix"]);
    p.$("dx-pit").querySelector('input[type="checkbox"]').click();
    assert.deepEqual(p.column("dx-pit", 0), ["vix"]);
    p.set(p.$("dx-pit").querySelector('input[type="text"]'), "clo", "input");
    assert.deepEqual(p.column("dx-pit", 0), []);

    // ---- changer de date pendant une lecture : la réponse en retard est ignorée
    const slow = later();
    p.net.routes["/api/donnees/frame"] = (url) => (url.includes("as_of=2026-01-01") ? slow.wait : { ...FRAME, columns: [col("nouveau", "stale")] });
    const ask = (day) => { const d = p.$("dx-pit-controls").querySelector('input[type="date"]'); p.set(d, day); };
    p.set(p.$("dx-pit").querySelector('input[type="text"]'), "", "input");
    ask("2026-01-01"); ask("2026-06-01"); await settle();
    slow.give({ ...FRAME, columns: [col("ancien", "stale")] }); await settle();
    assert.deepEqual(p.column("dx-pit", 0), ["nouveau"]);

    // ---- révisions : il faut deux instantanés
    p = await donnees({ "/api/donnees/frame": { ...FRAME, snapshots: [snap("s1")] } });
    p.$("dx-lake").querySelector("a[data-key]").click(); await settle();
    await tab("rev");
    assert.equal(p.$("dx-rev").textContent, "dx_need_two");

    // ---- quarantaine : la décision part pour la bonne séance, puis la liste se relit ; un refus se dit sans perdre la liste
    const bar = { symbol: "AAPL", date: "2026-12-30", kind: "pic", previous: 1, value: 9, z: 8, status: "a_valider" };
    p = await donnees({ "/api/donnees/quarantine": (url, o) => (o.method === "POST" ? { ok: true } : { n: 2, n_pending: 1, rows: [bar, { ...bar, date: "2026-12-29", status: "gardee" }] }) });
    await tab("quar");
    const choices = p.$("dx-quar").querySelectorAll("tbody tr").map((tr) => tr.querySelectorAll("button").map((b) => b.textContent));
    assert.deepEqual(choices, [["dx_u_reject", "dx_u_keep"], ["dx_u_undo"]]);
    p.button(p.$("dx-quar"), "dx_u_reject").click(); await settle();
    assert.deepEqual(p.net.calls.find((c) => c.method === "POST").body, { symbol: "AAPL", date: "2026-12-30", decision: "rejetee" });
    assert.equal(p.net.to("/api/donnees/quarantine").length, 3);
    p.net.routes["/api/donnees/quarantine"] = { httpStatus: 400, detail: "trop tard" };
    p.button(p.$("dx-quar"), "dx_u_keep").click(); await settle();
    assert.ok(p.$("dx-quar").textContent.includes("trop tard") && p.$("dx-quar").querySelector("tbody"));

    // ---- catalogue FRED : plusieurs mots, accents ignorés
    const fred = (id, name) => ({ id, name, domain: "taux", trained: id === "DGS10", stopped: null, periodicity: "D", first: "1962-01-02", delay: null });
    p = await donnees({ "/api/donnees/fred-catalog": { checked_on: "2026-12-26", rows: [fred("DGS10", "Taux américain à 10 ans"), fred("DGS2", "Taux américain à 2 ans")] } });
    await tab("fred");
    p.set(p.$("dx-fred-controls").querySelector("input"), "10 AMERICAIN", "input");
    assert.deepEqual(p.column("dx-fred", 0), ["DGS10"]);
    p.set(p.$("dx-fred-controls").querySelector("input"), "zzz", "input");
    assert.ok(p.$("dx-fred").textContent.includes("dx_f_none"));

    // ---- listes de suivi : supprimer demande confirmation
    for (const answer of [false, true]) {
        p = await donnees({}, { patrickDialog: { confirm: async () => answer } });
        await tab("watch");
        p.button(p.$("dx-watch-form"), "dx_w_delete").click(); await settle();
        assert.equal(p.net.calls.filter((c) => c.method === "DELETE").length, answer ? 1 : 0);
    }

    // ---- lecture impossible : dite dans le panneau
    p = await donnees({ "/api/donnees/lake": 500 });
    assert.equal(p.$("dx-lake").children[0].getAttribute("role"), "alert");
}

// ================================================================ /modeles
const model = (target, more = {}) => ({ target, horizon: 5, algo: "xgb", n_features: 20, implicit: false, n_versions: 1, panel_test: { AUC_dir: 0.55 }, panel_holdout: { AUC_dir: 0.52 }, holdout_measurable: true, live_judged: 0, live_hit: null, drift: "ok", age_days: 10, data_age_days: 2, data_end: "2026-12-30", artifact_exists: true, ...more });
const ITEMS = [model("MSFT", { panel_holdout: { AUC_dir: 0.6 } }), model("AAPL", { age_days: 91 }), model("XOM", { panel_holdout: null, artifact_exists: false }), model("BTC", { implicit: true, holdout_measurable: false, panel_holdout: { AUC_dir: 0.99 }, age_days: null })];
const modeles = (more = {}) => open(MODELES, "model_registry.js", { "/api/modeles/overview": { items: ITEMS, counts: { pairs: 4, explicit: 3, stale: 1, no_file: 1 }, stale_days: 90 }, ...more });

async function testModeles() {
    let p = await modeles();
    const names = () => p.column("am-table", 0), head = (label) => p.$("am-table").querySelectorAll("th").find((th) => th.textContent === label);
    assert.deepEqual(names(), ["AAPL", "BTC", "MSFT", "XOM"]);
    assert.deepEqual(p.$("am-table").querySelectorAll("tbody a").map((a) => a.href)[0], "/modeles/fiche?target=AAPL&horizon=5");

    // ---- tri par mesure : sans holdout, ou holdout trop court (BTC à 0,99), toujours en dernier, dans les deux sens
    head("pm_AUC_dir").click();
    assert.deepEqual(names(), ["AAPL", "MSFT", "XOM", "BTC"]);
    p.key(head("pm_AUC_dir"), "Enter");
    assert.deepEqual(names(), ["MSFT", "AAPL", "XOM", "BTC"]);
    assert.equal(head("pm_AUC_dir").getAttribute("aria-sort"), "descending");
    assert.match(p.column("am-table", 5)[3], /am_short_holdout/);

    // ---- filtres
    const status = (v) => { p.set(p.$("am-filters").querySelector("select"), v); return names().sort(); };
    assert.deepEqual(status("implicit"), ["BTC"]);
    assert.deepEqual(status("stale"), ["AAPL"]);
    assert.deepEqual(status("nofile"), ["XOM"]);
    status("");
    p.set(p.$("am-filters").querySelector("input"), " ms ", "input");
    assert.deepEqual(names(), ["MSFT"]);

    // ---- 50 lignes par page ; un filtre qui réduit la liste ramène à une page qui existe
    p = await modeles({ "/api/modeles/overview": { items: Array.from({ length: 120 }, (_, i) => model("T" + String(i).padStart(3, "0"))), counts: {}, stale_days: 90 } });
    p.button(p.$("am-pager"), "ah_next").click(); p.button(p.$("am-pager"), "ah_next").click();
    assert.equal(names().length, 20);
    assert.ok(p.button(p.$("am-pager"), "ah_next").disabled);
    p.set(p.$("am-filters").querySelector("input"), "t00", "input");
    assert.equal(names().length, 10);

    p = await modeles({ "/api/modeles/overview": 500 });
    assert.equal(p.$("am-table").children[0].getAttribute("role"), "alert");
}

const version = (run_id, more = {}) => ({ run_id, started_at: "2026-12-01T10:00", algo: "xgb", n_features: 20, panel_test: {}, panel_holdout: {}, live_judged: 0, artifact_exists: true, current: false, ...more });
const CARD = { current: { ...version("r1"), implicit: false, promoted_at: "2026-12-02", reason: "duel" }, metrics: {}, live: { judged: 0, n: 0 }, drift: {}, limits: [], data: { top_features: [], calibration: null }, guardrails: null,
               versions: [version("r1", { current: true }), version("r2"), version("r3", { artifact_exists: false })], archive: [] };
async function testFiche() {
    const fiche = (answer, more = {}) => open(FICHE, "model_registry.js", { "/api/modeles/card": CARD, ...more }, { patrickDialog: { confirm: async () => answer } });
    // ---- promouvoir : pas le modèle en titre, pas une version sans fichier, rien sans confirmation
    let p = await fiche(false);
    const promote = () => p.$("am-card").querySelectorAll("button").filter((b) => b.textContent === "am_promote");
    assert.deepEqual(promote().map((b) => b.disabled), [false, true]);
    promote()[0].click(); await settle();
    assert.equal(p.net.to("/api/modeles/promote").length, 0);
    p = await fiche(true, { "/api/modeles/promote": { ok: true } });
    promote()[0].click(); await settle();
    assert.deepEqual(p.net.to("/api/modeles/promote")[0].body, { target: "AAPL", horizon: 5, run_id: "r2" });
    assert.equal(p.net.to("/api/modeles/card").length, 2);
    p = await fiche(true, { "/api/modeles/promote": { httpStatus: 409, detail: "busy" } });
    promote()[0].click(); await settle();
    assert.equal(p.$("am-card").children[0].textContent, "am_err_busy");
    // ---- couple inconnu : l'erreur remplace l'attente
    p = await fiche(true, { "/api/modeles/card": 404 });
    assert.equal(p.$("am-card").children[0].getAttribute("role"), "alert");
}

testDonnees().then(testModeles).then(testFiche).then(() => console.log("ok")).catch((e) => { console.error(e); process.exit(1); });
