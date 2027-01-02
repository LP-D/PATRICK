// Tests des fonctions pures du moteur de graphiques (static/chart_kit.js) : échelles, graduations, décimation, bornes de zoom.
// Lancé par tests/webapp/test_chart_kit_js.py (`node tests/js/chart_kit.test.js`) ; sans DOM : seul `create` en a besoin.
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const kit = require(path.join(__dirname, "..", "..", "patrick", "webapp", "static", "chart_kit.js"));
const K = kit._internals;
const DAY = 86400000;

// ---- recherche dichotomique
assert.equal(K.lowerBound([1, 3, 5, 7], 5), 2);
assert.equal(K.lowerBound([1, 3, 5, 7], 4), 2);
assert.equal(K.lowerBound([1, 3, 5, 7], 0), 0);
assert.equal(K.lowerBound([1, 3, 5, 7], 99), 4);
assert.equal(K.nearestIndex([1, 3, 5, 7], 3.9), 1);
assert.equal(K.nearestIndex([1, 3, 5, 7], 4.1), 2);
assert.equal(K.nearestIndex([1, 3, 5, 7], -10), 0);
assert.equal(K.nearestIndex([1, 3, 5, 7], 10), 3);

// ---- graduations « rondes » et décimales cohérentes
let t = K.niceTicks(0, 9, 5);
assert.deepEqual(Array.from(t), [0, 2, 4, 6, 8]);
assert.equal(t.step, 2);
t = K.niceTicks(-0.3, 0.3, 4);
assert.ok(t.includes(0) && t.every((v) => v >= -0.3 - 1e-9 && v <= 0.3 + 1e-9));
assert.ok(t.length >= 3 && t.length <= 6);
t = K.niceTicks(1, 1, 5);                       // plage nulle : jamais de division par zéro
assert.ok(t.length >= 2);
t = K.niceTicks(98.43, 103.61, 5);
assert.ok(t.length >= 3 && t.every((v) => Number.isFinite(v)));
assert.equal(K.decimalsFor(1), 0);
assert.equal(K.decimalsFor(50), 0);
assert.equal(K.decimalsFor(0.5), 1);
assert.equal(K.decimalsFor(0.02), 2);
assert.equal(K.decimalsFor(0.005), 3);

// ---- dates
assert.equal(kit.parseDate("2024-03-15"), Date.UTC(2024, 2, 15));
assert.equal(kit.parseDate("2024-03"), Date.UTC(2024, 2, 1));
assert.ok(Number.isFinite(kit.parseDate("2024-03-15T10:30:00")));
assert.ok(Number.isNaN(kit.parseDate("pas une date")));
assert.ok(Number.isNaN(kit.parseDate(null)));

// ---- graduations du temps : alignées sur le calendrier, bornées en nombre, plus fines quand on zoome
const y5 = K.timeTicks(Date.UTC(2020, 0, 1), Date.UTC(2025, 0, 1), 8);
assert.equal(y5.unit, "y");
assert.ok(y5.ticks.length <= 8 && y5.ticks.every((x) => new Date(x).getUTCMonth() === 0 && new Date(x).getUTCDate() === 1));
const m6 = K.timeTicks(Date.UTC(2024, 0, 10), Date.UTC(2024, 6, 20), 8);
assert.equal(m6.unit, "m");
assert.ok(m6.ticks.every((x) => new Date(x).getUTCDate() === 1));
const w2 = K.timeTicks(Date.UTC(2024, 4, 1), Date.UTC(2024, 4, 20), 8);
assert.equal(w2.unit, "d");
assert.ok(w2.ticks.length >= 2 && w2.ticks.length <= 8);
const mon = K.timeTicks(Date.UTC(2024, 4, 1), Date.UTC(2024, 5, 30), 6);         // pas de 7 jours : lundis
if (mon.unit === "d" && mon.n === 7) assert.ok(mon.ticks.every((x) => new Date(x).getUTCDay() === 1));
assert.ok(K.timeTicks(0, 3 * DAY, 2).ticks.length >= 1);

// ---- décimation : le tracé reste borné et garde les extrêmes de chaque colonne
const N = 20000, xs = [], ys = [];
for (let i = 0; i < N; i++) { xs.push(i); ys.push(Math.sin(i / 300) * 10 + (i === 12345 ? 500 : 0) + (i === 777 ? -400 : 0)); }
const W = 200, X = (x) => x / N * W;
const idx = K.decimate(xs, ys, 0, N - 1, X, W);
assert.ok(idx.length <= W * 4 + 8, `trop de points : ${idx.length}`);
assert.ok(idx.includes(12345) && idx.includes(777), "les pics doivent survivre à la décimation");
assert.deepEqual(idx, idx.slice().sort((a, b) => a - b), "ordre croissant conservé");
const few = K.decimate([0, 1, 2], [1, 2, 3], 0, 2, (x) => x * 50, 300);
assert.deepEqual(few, [0, 1, 2]);
const withGap = K.decimate(xs, ys.map((v, i) => (i === 5000 ? null : v)), 0, N - 1, X, W);
assert.ok(withGap.includes(5000), "un trou doit rester visible pour couper le trait");

// ---- bornes verticales : seuls les points visibles comptent ; un repère lointain ne gêne pas le recalcul
const series = [{ xs: [0, 1, 2, 3, 4, 5], ys: [10, 11, 12, 100, 101, 102], hidden: false }];
assert.deepEqual(K.yExtent(series, 0, 2, [], []), [10, 12]);
assert.deepEqual(K.yExtent(series, 3, 5, [], []), [100, 102]);
assert.deepEqual(K.yExtent(series, 0, 2, [500], []), [10, 12], "repère lointain ignoré");
assert.deepEqual(K.yExtent(series, 0, 2, [12.5], []), [10, 12.5], "repère proche pris en compte");
assert.deepEqual(K.yExtent(series, 0, 2, [], [0]), [0, 12], "plancher imposé toujours inclus");
assert.equal(K.yExtent(series, 10, 20, [], []), null, "aucun point visible");
series[0].hidden = true;
assert.equal(K.yExtent(series, 0, 5, [], []), null, "série masquée ignorée");
const withNulls = [{ xs: [0, 1, 2], ys: [null, 4, NaN], hidden: false }];
assert.deepEqual(K.yExtent(withNulls, 0, 2, [], []), [4, 4]);

// ---- rendu « cotation » : couleurs, variation de la fenêtre, bougies, YTD
assert.equal(K.withAlpha("#5B8DEF", 0.3), "rgba(91,141,239,0.3)");
assert.equal(K.withAlpha("#fff", 0.5), "rgba(255,255,255,0.5)");
assert.equal(K.withAlpha("rgb(10, 20, 30)", 0.2), "rgba(10,20,30,0.2)");
assert.equal(K.withAlpha("rgba(10,20,30,0.9)", 0.2), "rgba(10,20,30,0.2)");
assert.equal(K.withAlpha("red", 0.5), "red", "forme inconnue rendue telle quelle");

const wx = [0, 1, 2, 3, 4, 5], wy = [null, 10, 12, NaN, 15, null];
let wc = K.windowChange(wx, wy, 0, 5);
assert.deepEqual([wc.i0, wc.i1, wc.first, wc.last, wc.abs], [1, 4, 10, 15, 5], "trous ignorés aux deux bouts");
assert.equal(Math.round(wc.pct), 50);
wc = K.windowChange(wx, wy, 2, 5);
assert.deepEqual([wc.first, wc.last], [12, 15], "seule la fenêtre compte");
// dates en millisecondes : le dernier point de la fenêtre compte (x + 1e-9 === x à cette échelle)
const days = ["2026-12-09", "2026-12-10", "2026-12-11"].map((d) => Date.parse(d));
assert.equal(K.windowChange(days, [100, 110, 121], days[0], days[2]).last, 121, "dernière séance incluse");
assert.equal(K.upperBound(days, days[2]), 3);
assert.equal(K.upperBound([1, 3, 5], 3), 2);
assert.equal(K.windowChange(wx, wy, 20, 30), null, "aucun point visible");
assert.equal(K.windowChange([0, 1], [0, 5], 0, 1).pct, null, "départ nul : pas de pourcentage");
assert.ok(K.windowChange([0, 1], [10, 8], 0, 1).abs < 0, "baisse : variation négative");

assert.deepEqual(K.candleExtent([0, 1, 2, 3], [5, 9, 7, 12], [4, 3, 6, 2], 0, 2), [3, 9], "bornes des bougies visibles");
assert.deepEqual(K.candleExtent([0, 1, 2], [null, 9, NaN], [null, 3, NaN], 0, 2), [3, 9], "cases vides ignorées");
assert.equal(K.candleExtent([0, 1], [5, 6], [4, 3], 10, 20), null);

assert.equal(K.yearStart(Date.UTC(2026, 9, 22)), Date.UTC(2026, 0, 1));
assert.equal(K.yearStart(Date.UTC(2024, 0, 1)), Date.UTC(2024, 0, 1));
{   // IV5 : une période se compte depuis le dernier cours, pas depuis la fin du cône de prévision dessiné après lui
    const last = Date.UTC(2026, 11, 31), cone = Date.UTC(2027, 0, 28);
    assert.deepEqual(K.rangeView(30, [0, cone], last), [last - 30 * DAY, cone]);
    assert.deepEqual(K.rangeView(0, [0, cone], last), [Date.UTC(2026, 0, 1), cone], "« YTD » garde l'année du dernier cours");
    assert.deepEqual(K.rangeView(30, [0, last]), [last - 30 * DAY, last], "sans prolongement, rien ne change");
}

// ---- repères verticaux d'événements et réticule synchronisé
assert.deepEqual(K.visibleMarkers([{ x: 1 }, { x: 5 }, { x: 9 }, null], 2, 9).map((l) => l.x), [5, 9], "seuls les repères de la fenêtre, bornes comprises");
assert.deepEqual(K.visibleMarkers(undefined, 0, 1), []);
const live = { isStale: () => false }, gone = { isStale: () => true }, me = { isStale: () => false };
assert.deepEqual(K.peersOf({ g: [me, live, gone] }, "g", me), [live], "ni soi-même ni un graphique détaché");
assert.deepEqual(K.peersOf({ g: [me, live] }, "autre", me), [], "un autre groupe n'est pas concerné");
assert.deepEqual(K.peersOf({ g: [me, live] }, undefined, me), [], "sans groupe, rien n'est partagé");

console.log("chart_kit : tous les tests passent");

// ---- D23 : export CSV (union des abscisses, cellule vide sans valeur, dates ISO, échappement)
{
    const t0 = Date.UTC(2026, 0, 5), t1 = t0 + DAY, t2 = t0 + 2 * DAY;
    const csv = K.seriesCsv([{ name: "Prix", xs: [t0, t1, t2], ys: [1.5, null, 2] }, { name: 'Brut, "net"', xs: [t1, t2], ys: [3, 4] }], true);
    assert.equal(csv, 'date,Prix,"Brut, ""net"""\n2026-01-05,1.5,\n2026-01-06,,3\n2026-01-07,2,4\n');
    assert.equal(K.seriesCsv([{ name: "", xs: [0, 1], ys: [5, 6] }], false, ["janv.", "févr."]), "x,serie_1\njanv.,5\nfévr.,6\n");
}
console.log("chart_kit export CSV : ok");

// ---- AF22 : étiquettes de fin de courbe, jamais l'une sur l'autre ni hors du cadre
{
    const apart = (ys, gap) => { const s = ys.slice().sort((a, b) => a - b); return s.every((y, i) => !i || y - s[i - 1] >= gap - 1e-9); };
    assert.deepEqual(K.spreadLabels([10, 100, 200], 19, 0, 240), [10, 100, 200], "déjà espacées : rien ne bouge");
    const low = K.spreadLabels([236, 235, 234], 19, 0, 240);
    assert.ok(apart(low, 19) && Math.max(...low) <= 240, "groupées en bas : elles remontent au lieu de sortir du cadre");
    assert.ok(low[0] > low[1] && low[1] > low[2], "l'ordre des courbes est gardé");
    assert.ok(apart(K.spreadLabels([50, 50, 50, 50], 19, 0, 240), 19));
    assert.equal(K.spreadLabels([1, 2, 3], 19, 0, 30), null, "pas la place : aucune étiquette plutôt qu'un tas illisible");
}
// ---- AF24 : mesure entre deux points
{
    const a = Date.UTC(2024, 0, 1), b = Date.UTC(2026, 0, 1);
    const m = K.measure(a, 100, b, 121, true);
    assert.equal(m.abs, 21); assert.ok(Math.abs(m.pct - 21) < 1e-9); assert.equal(m.days, 731);
    assert.ok(Math.abs(m.annual - 9.99) < 0.05, "21 % en deux ans = 10 % par an, composé");
    assert.deepEqual(K.measure(b, 121, a, 100, true), m, "le sens du geste ne change pas la mesure");
    assert.equal(K.measure(a, 100, a + 90 * DAY, 110, true).annual, null, "moins d'un an : pas de rendement annualisé");
    assert.equal(K.measure(a, -5, b, 5, true).annual, null, "valeurs négatives : pas de rendement");
    assert.equal(K.measure(a, 0, b, 5, true).pct, null);
    assert.equal(K.measure(0, 1, 5, 2, false).days, null, "axe d'indices : pas de durée");
}
// ---- AF21 : un motif seulement quand deux courbes ont le même trait
{
    assert.deepEqual(K.seriesShapes([{ dash: null }, { dash: [4, 4] }]), [null, null], "le pointillé suffit à les distinguer");
    assert.deepEqual(K.seriesShapes([{ dash: null }]), [null]);
    const s = K.seriesShapes([{ dash: null }, { dash: null }, { dash: [4, 4] }, { dash: null }]);
    assert.equal(s[2], null); assert.equal(new Set([s[0], s[1], s[3]]).size, 3, "trois formes différentes");
}
// ---- AF18 : tableau équivalent (les plus récentes d'abord, borné)
{
    const t0 = Date.UTC(2026, 0, 5);
    const t = K.seriesTable([{ name: "Prix", xs: [t0, t0 + DAY], ys: [1.5, null] }, { name: "", xs: [t0 + DAY], ys: [3] }], 500);
    assert.deepEqual(t.rows, [[t0 + DAY, null, 3], [t0, 1.5, null]]); assert.equal(t.total, 2);
    const big = K.seriesTable([{ name: "a", xs: [0, 1, 2, 3], ys: [1, 2, 3, 4] }], 2);
    assert.deepEqual(big.rows, [[3, 4], [2, 3]]); assert.equal(big.total, 4);
}
// ---- CO23 : couleur du système résolue avant d'arriver sur la toile
assert.equal(K.isSystemColor("CanvasText"), true);
assert.equal(K.isSystemColor("#fff"), false);
assert.equal(K.isSystemColor("rgba(0,0,0,.1)"), false);
console.log("chart_kit étiquettes, mesure, motifs et tableau : ok");
