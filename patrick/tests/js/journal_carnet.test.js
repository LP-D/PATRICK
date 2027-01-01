// static/journal.js et static/carnet.js, dans leurs pages rendues par le serveur (arguments 1 et 2). Sans textes chargés, `T("clé")` rend la clé.
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { clock, page, settle, server } = require("./dom.js");
const [JOURNAL, CARNET] = process.argv.slice(2).map((f) => fs.readFileSync(f, "utf8"));

async function open(html, script, routes, globals = {}) {
    const net = server(routes), p = page(html, { globals: { fetch: net.fetch, I18N: {}, ...globals } });
    p.run("plural.js", "page_kit.js", "analysis_kit.js", script);
    await settle();
    const rows = (id) => p.$(id).querySelectorAll("tbody tr").map((tr) => tr.cells.map((c) => c.textContent));
    return { ...p, net, rows, button: (id, text) => p.$(id).querySelectorAll("button").find((b) => b.textContent === text) };
}

const pair = { target: "^GSPC", horizon: 5, signals: 40, judged: 30, pending: 10, hit_rate: 0.6, last_hit: null, calibration: { ece: 0.05, brier: 0.24, base_brier: 0.25 }, first: "2026-10-01", last: "2026-12-31", models: 2, backfill: 0 };
const overview = { n_entries: 250, n_signals: 200, n_outcomes: 50, n_models: 2, n_backfill: 3, n_divergences: 0, n_checked: 100, first_at: "2026-10-01T08:00", last_at: "2026-12-31T22:00", pairs: [pair, { ...pair, target: "AAPL", calibration: null, hit_rate: null }], divergences: [] };
const entry = { journal_id: 7, recorded_at: "2026-12-31T22:00:01.5", kind: "signal", origin: "live", target: "<b>X</b>", horizon: 5, signal_date: "2026-12-31", y_pred: 3, p_up: 0.61, y_true: null, model_hash: "0123456789abcdef", entry_hash: null };
const journal = (more = {}, globals) => open(JOURNAL, "journal.js", { "/api/journal/overview": overview, "/api/journal/entries": { total: 250, items: [entry] }, ...more }, globals);

async function testJournal() {
    // ---- vue d'ensemble : valeurs absentes écrites « — », lignes reprises signalées, texte jamais lu comme du HTML
    let p = await journal();
    assert.deepEqual(p.$("aj-kpis").querySelectorAll(".metric-value").map((v) => v.className.split("status-")[1]), ["neutral", "neutral", "neutral", "warning", "ok"]);
    const [gspc, aapl] = p.rows("aj-pairs");
    assert.equal(gspc[0], "^GSPC");
    assert.match(gspc[7], /^0[.,]050$/);
    assert.deepEqual([aapl[5], aapl[6], aapl[7], aapl[8]], ["—", "—", "—", "—"]);
    assert.equal(p.$("aj-pairs").querySelector("a").href, "/targets/%5EGSPC");
    const line = p.rows("aj-entries")[0];
    assert.equal(line[4], "<b>X</b>");
    assert.equal(p.$("aj-entries").querySelector("td b"), null);
    assert.deepEqual([line[1], line[9], line[10], line[11]], ["2026-12-31T22:00:01", "—", "0123456789", "—"]);

    // ---- pages de 100 lignes : bornes, puis retour à la première quand la cible change
    const asked = () => p.net.to("/api/journal/entries").at(-1).url.split("?")[1];
    assert.ok(p.button("aj-pager", "ah_prev").disabled);
    for (let i = 0; i < 2; i++) { p.button("aj-pager", "ah_next").click(); await settle(); }
    assert.equal(asked(), "limit=100&offset=200");
    assert.ok(p.button("aj-pager", "ah_next").disabled);
    p.set(p.$("aj-filters").querySelector("select"), "^GSPC"); await settle();
    assert.equal(asked(), "limit=100&offset=0&target=%5EGSPC");

    // ---- vérifier la chaîne : intacte, rompue (ligne nommée), serveur en erreur ; le bouton se rend toujours
    const verify = async (answer) => { p = await journal({ "/api/journal/verify": answer }); p.button("aj-actions", "aj_verify").click(); assert.ok(p.button("aj-actions", "aj_verify").disabled); await settle(); assert.ok(!p.button("aj-actions", "aj_verify").disabled); return p.$("aj-chain").children[0]; };
    assert.equal((await verify({ ok: true, n: 250, head: "abc" })).getAttribute("role"), "status");
    assert.equal((await verify({ ok: false, first_bad: 12, reason: "hash" })).textContent, "aj_broken");
    assert.match((await verify(500)).textContent, /HTTP 500/);

    // ---- sceller : rien sans confirmation
    for (const answer of [false, true]) {
        p = await journal({ "/api/journal/seal": { sealed: 2, outcomes: 1 } }, { patrickDialog: { confirm: async () => answer } });
        p.button("aj-actions", "aj_seal").click(); await settle();
        assert.equal(p.net.to("/api/journal/seal").length, answer ? 1 : 0);
        assert.equal(p.net.to("/api/journal/overview").length, answer ? 2 : 1, "la page se relit après le scellement");
    }

    // ---- journal vide, puis lecture impossible
    p = await journal({ "/api/journal/overview": { ...overview, pairs: [], first_at: null, last_at: null }, "/api/journal/entries": { total: 0, items: [] } });
    assert.equal(p.$("aj-pairs").textContent, "aj_no_pairs");
    assert.equal(p.$("aj-pager").children.length, 0);
    p = await journal({ "/api/journal/overview": 503 });
    assert.equal(p.$("aj-pairs").children[0].getAttribute("role"), "alert");
}

const note = { note_id: 4, kind: "hypothesis", status: "open", title: "<i>Or</i>", body: "texte", target: "GC=F", horizon: 5, run_id: "r 1", before_run: false, tags: ["or"], created_at: "2026-12-01T10:00:00", revisions: 0 };
const stats = { by_kind: { hypothesis: 3, note: 1 }, hypotheses: { open: 1, confirmed: 2, refuted: 0 }, confirmation_rate: 1, decided: 2 };
const carnet = (more = {}, globals) => open(CARNET, "carnet.js", { "/api/carnet/stats": stats, "/api/carnet/notes": { notes: [note, { ...note, note_id: 5, kind: "note", status: "archived", tags: [], run_id: null, target: null }] }, ...more }, globals);

async function testCarnet() {
    // ---- une note : texte jamais lu comme du HTML ; une hypothèse ouverte se tranche, une note archivée n'offre plus rien
    let p = await carnet();
    const [open1, archived] = p.$("cn-list").children;
    assert.equal(open1.querySelector("strong").textContent, "<i>Or</i>");
    assert.deepEqual(open1.querySelectorAll("a").map((a) => a.href), ["/targets/GC%3DF", "/runs/r%201/analyse"]);
    assert.deepEqual(open1.querySelectorAll("button").map((b) => b.textContent), ["cn_confirm", "cn_refute", "cn_archive"]);
    assert.equal(archived.querySelectorAll("button").length, 0);
    p.net.routes["/api/carnet/notes/4"] = { ok: true };
    open1.querySelectorAll("button")[1].click(); await settle();
    assert.deepEqual(p.net.to("/api/carnet/notes/4")[0].body, { status: "refuted" });
    assert.equal(p.net.to("/api/carnet/stats").length, 2, "liste et compteurs relus");

    // ---- refus du serveur : dit sous la note, sans s'empiler
    p = await carnet({ "/api/carnet/notes/4": { httpStatus: 400, detail: "bad_status" } });
    const first = p.$("cn-list").children[0];
    for (let i = 0; i < 2; i++) { first.querySelectorAll("button")[0].click(); await settle(); }
    assert.deepEqual(first.querySelectorAll(".banner-error").map((b) => b.textContent), ["cn_err_bad_status"]);

    // ---- nouvelle note : tous les champs partent, type compris ; enregistrée, le texte se vide ; refusée, il reste
    p = await carnet();
    const form = p.$("cn-form").querySelector("form"), [title, tags, target, run] = form.querySelectorAll('input[type="text"]');
    p.set(form.querySelector("select"), "decision");
    title.value = "Titre"; tags.value = "a, b"; target.value = "AAPL"; run.value = "";
    form.querySelector("textarea").value = "Corps";
    form.querySelector('input[type="number"]').value = "20";
    const submit = async () => { form.dispatchEvent(new p.window.Event("submit")); await settle(); };
    p.net.routes["/api/carnet/notes"] = (url, o) => (o.method === "POST" ? { httpStatus: 400, detail: "empty_title" } : { notes: [] });
    await submit();
    assert.equal(form.querySelector(".banner-error").textContent, "cn_err_empty_title");
    assert.equal(title.value, "Titre");
    p.net.routes["/api/carnet/notes"] = (url, o) => (o.method === "POST" ? { note_id: 9 } : { notes: [] });
    await submit();
    assert.deepEqual(p.net.calls.filter((c) => c.method === "POST").at(-1).body, { kind: "decision", title: "Titre", body: "Corps", tags: "a, b", target: "AAPL", horizon: 20, run_id: null });
    assert.equal(title.value + form.querySelector("textarea").value, "");
    assert.equal(p.$("cn-list").textContent, "cn_none");

    // ---- filtres : dans l'adresse demandée, sans les vides
    p = await carnet();
    const box = p.$("cn-filters");
    p.set(box.querySelector('input[type="search"]'), "or & argent", "input");
    p.set(box.querySelectorAll("select")[0], "hypothesis");
    p.set(box.querySelector('input[type="text"]'), "#or");
    box.querySelector('input[type="checkbox"]').click(); await settle();
    assert.equal(p.net.to("/api/carnet/notes?").at(-1).url, "/api/carnet/notes?q=or%20%26%20argent&kind=hypothesis&tag=or&archived=1");

    // ---- un mot tapé d'un trait : une seule demande, une fois la frappe finie ; les compteurs ne sont pas relus
    const time = clock();
    p = await carnet({}, time.globals);
    for (const word of ["o", "or", "or "]) { p.set(p.$("cn-filters").querySelector('input[type="search"]'), word, "input"); await time.advance(100); }
    assert.equal(p.net.to("/api/carnet/notes").length, 1);
    await time.advance(250);
    assert.deepEqual([p.net.to("/api/carnet/notes").length, p.net.to("/api/carnet/stats").length], [2, 1]);

    // ---- lecture impossible : dite
    p = await carnet({ "/api/carnet/notes": 500 });
    assert.equal(p.$("cn-list").children[0].getAttribute("role"), "alert");
}

testJournal().then(testCarnet).then(() => console.log("ok")).catch((e) => { console.error(e); process.exit(1); });
