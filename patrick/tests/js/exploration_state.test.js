// État et historique de la page Exploration (static/exploration_state.js), sans navigateur.
const assert = require("node:assert");
const S = require("../../patrick/webapp/static/exploration_state.js");

const base = { symbols: ["^GSPC", "GC=F", "DX-Y.NYB"], years: 5 };
const T0 = Date.UTC(2026, 11, 25, 10);

// adresse : aller-retour, y compris symboles à caractères spéciaux et réglages d'onglet
const full = S.normal({ symbols: ["^GSPC", "GC=F"], years: null, start: "2020-01-02", end: "2021-03-04", freq: "W", transform: "simple", tab: "link",
    a: "GC=F", b: "^GSPC", params: { "link-lags": "12", "corr-view": "rank" } });
assert.deepStrictEqual(S.fromQuery("?" + S.toQuery(full)), full);
assert.strictEqual(S.toQuery(base), "symbols=" + encodeURIComponent("^GSPC,GC=F,DX-Y.NYB"));      // les valeurs par défaut ne chargent pas l'adresse
assert.strictEqual(S.fromQuery("?symbols=A&years=0").years, 0);
assert.strictEqual(S.fromQuery("?symbols=A&start=2020-01-01").years, null);

// adresse abîmée : valeurs par défaut, jamais une exception
const bad = S.fromQuery("?symbols=A,A,&years=7&freq=Z&end=hier&tab=<b>&p.X Y=1");
assert.deepStrictEqual([bad.symbols, bad.years, bad.freq, bad.end, bad.tab, bad.params], [["A"], 5, "D", "", "overview", {}]);
assert.deepStrictEqual(S.normal(null).symbols, []);

// période relative
assert.strictEqual(S.startDate(5, new Date(2026, 11, 25, 0, 30)), "2021-12-25");
assert.strictEqual(S.startDate(0, new Date()), "");

// historique : changer d'onglet ou l'ordre des actifs met la même ligne à jour
let list = S.record([], base, { n: 10 }, T0);
list = S.record(list, { ...base, symbols: base.symbols.slice().reverse(), tab: "corr" }, null, T0 + 1000);
assert.strictEqual(list.length, 1);
assert.strictEqual(list[0].state.tab, "corr");
assert.strictEqual(list[0].summary.n, 10);

// une sélection en construction ne laisse qu'une ligne ; passé le délai, ou pour une autre période, elle en ajoute une
let build = S.record([], { symbols: ["A"] }, null, T0);
build = S.record(build, { symbols: ["A", "B"] }, null, T0 + 5000);
build = S.record(build, { symbols: ["A", "B", "C"] }, null, T0 + 9000);
assert.strictEqual(build.length, 1);
assert.strictEqual(S.record(build, { symbols: ["A", "B", "C", "D"] }, null, T0 + 9e6).length, 2);
assert.strictEqual(S.record(build, { symbols: ["A", "B", "C"], years: 1 }, null, T0 + 9500).length, 2);
assert.strictEqual(S.record(build, { symbols: ["X"] }, null, T0 + 9500).length, 2);

// favori ou renommé : jamais remplacé, jamais effacé avec le reste
const fav = S.patch(build, build[0].id, { fav: true });
assert.strictEqual(S.record(fav, { symbols: ["A", "B"] }, null, T0 + 9500).length, 2);
assert.strictEqual(S.record(S.patch(build, build[0].id, { name: "test" }), { symbols: ["A", "B"] }, null, T0 + 9500).length, 2);
assert.strictEqual(build[0].fav, false, "patch ne modifie pas la liste d'origine (Annuler s'appuie dessus)");
let many = fav;
for (let i = 0; i < 80; i++) many = S.record(many, { symbols: ["S" + i] }, null, T0 + 1e6 * (i + 1));
assert.strictEqual(many.length, S.MAX_RECENT + 1);
assert.deepStrictEqual(S.clearRecent(many).map((e) => e.id), [fav[0].id]);
assert.strictEqual(S.remove(many, fav[0].id).length, S.MAX_RECENT);

// contenu relu du navigateur
assert.deepStrictEqual(S.sane("x"), []);
assert.strictEqual(S.sane([null, { id: "a" }, { id: "b", state: { symbols: [] } }, { id: "c", state: { symbols: ["A"], freq: "??" } }])[0].state.freq, "D");
console.log("exploration_state : ok");
