// Page Économétrie, partie sans DOM : état <-> adresse (AM45), phrase de conclusion (AF45), assistant de choix du test (IM45).
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const fs = require("node:fs");
const STATIC = path.join(__dirname, "..", "..", "patrick", "webapp", "static");
const G = require(path.join(STATIC, "econometrics_guide.js"));

// ---- état <-> adresse : aller-retour, valeurs piégées, étude inconnue
const state = { symbol: "^GSPC", transform: "fracdiff", frac: "0.35", start: "2016-01-04", study: "forecast", params: { specs: "garch|normal,gjr|t", proxy: "r2", min_train: "750", refit_every: "60", window: "0" } };
assert.deepEqual(G.decodeState("#" + G.encodeState(state)), state);
assert.equal(G.decodeState("#" + G.encodeState({ ...state, start: "" })).start, "", "toute la période est un choix, pas une absence");
assert.equal(G.decodeState("#s=%5EGSPC&from=2016-13-45").start, null);
assert.equal(G.decodeState("#s=%5EGSPC&study=__proto__").study, null);
assert.deepEqual(G.decodeState("#s=%5EGSPC&study=har&p.model=garch&p.log=1").params, { log: "1" }, "un réglage d'une autre étude est ignoré");
assert.equal(G.decodeState("#eco-ur-out"), null);
assert.equal(G.decodeState(""), null);

assert.ok(G.accepts({ options: ["t", "normal"] }, "t") && !G.accepts({ options: ["t"] }, "<b>"));
assert.ok(G.accepts({ min: 0, max: 3 }, "3") && !G.accepts({ min: 0, max: 3 }, "4") && !G.accepts({ min: 0, max: 3 }, "") && !G.accepts({ min: 0, max: 3 }, "x"));

// ---- conclusions : `tr` rend la clé, `fmt` y joint les valeurs
const u = { tr: (k) => k, fmt: (t, p) => t + JSON.stringify(p), num: (v, d) => v.toFixed(d), pval: (p) => p.toFixed(3), model: (r) => r.model, spec: (n) => n };
const say = (study, res) => G.conclude(study, res, u).text;
const variance = { converged: true, persistence: 0.97, half_life: 22.8, diagnostics: { arch_lm_p: 0.4 } };
assert.match(say("variance", variance), /^eco_c_var_ok.*0\.400.*22\.8/);
assert.match(say("variance", { ...variance, diagnostics: { arch_lm_p: 0.01 } }), /^eco_c_var_left/);
assert.match(say("variance", { ...variance, half_life: null }), /eco_c_shock_never/);
assert.match(say("variance", { ...variance, persistence: null, half_life: null }), /eco_c_shock_na/);
assert.match(say("variance", { ...variance, converged: false }), /^eco_c_not_converged/);

const row = (model, bic, more) => ({ model, bic, converged: true, ...more });
assert.match(say("variance_grid", { rows: [row("a", 100), row("b", 101)] }), /^eco_c_grid_tie/);
assert.match(say("variance_grid", { rows: [row("b", 110), row("a", 100), row("c", 90, { converged: false }), row("d", null, { error: "x" })] }), /^eco_c_grid_gap.*"a":"a","b":"b","d":"10\.0"/);
assert.match(say("variance_grid", { rows: [] }), /^eco_c_grid_none/);

const har = { r2: 0.42, params: { daily: { p: 0.01 }, weekly: { p: 0.2 }, monthly: { p: 0.03 } } };
assert.match(say("har", har), /^eco_c_har\{"r":"42","c":"eco_c_har_daily, eco_c_har_monthly"/);
assert.match(say("har", { r2: 0.01, params: { daily: { p: 0.5 } } }), /^eco_c_har_none/);
assert.match(say("hmm", { n_states: 3, stress_state: 2, states: [{ state: 1, share: 0.8 }, { state: 2, share: 0.2 }] }), /^eco_c_hmm\{"k":3,"s":"20"/);

const fc = (kept) => ({ comparison: { mcs_size: 0.1, rows: kept.map((k, i) => ({ name: "m" + i, in_mcs: k })) } });
assert.match(say("forecast", fc([true, true])), /^eco_c_fc_all.*"l":"90"/);
assert.match(say("forecast", fc([true, false, true])), /^eco_c_fc_some\{"k":2,"n":3.*m0, m2/);
assert.match(say("forecast", fc([null, null])), /^eco_c_fc_unknown/);
assert.match(say("forecast", fc([true])), /^eco_c_fc_single/);
assert.equal(G.conclude("unitroot", {}, u), null, "le verdict existe déjà côté serveur");

// ---- assistant : chaque test ouvre une étude qui existe, et ses conditions se vérifient
G.QUESTIONS.forEach((q) => q.tests.forEach((t) => assert.ok(t.href || G.STUDIES[t.study], q.id)));
const minimum = { variance: 200 }, test = { study: "variance", min: "variance", daily: true };
assert.deepEqual(G.checks(test, { n_obs: 150, periodicity: "monthly" }, minimum).map((c) => c.ok), [false, false]);
assert.deepEqual(G.checks(test, { n_obs: 2000, periodicity: "daily" }, minimum).map((c) => c.ok), [true]);
assert.deepEqual(G.checks(test, null, minimum).map((c) => c.key), ["eco_q_length_needed"]);

// ---- chaque contrôle cité existe dans le gabarit
const html = fs.readFileSync(path.join(STATIC, "..", "templates", "econometrics.html"), "utf-8");
Object.values(G.STUDIES).forEach((s) => {
    [s.run, ...Object.values(s.controls).filter((c) => !G.isList(c))].forEach((id) => assert.ok(html.includes(`id="${id}"`), id));
    assert.ok(html.includes(`id="eco-panel-${s.panel}"`), s.panel);
});
console.log("econometrics_guide.test.js : ok");
