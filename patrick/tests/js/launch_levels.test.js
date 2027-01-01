// Niveau de réglage du lancement (static/launch_levels.js) : le choix est retenu, ce qui part au serveur est le même aux trois niveaux,
// et un réglage qui n'est plus à sa valeur par défaut reste marqué (la feuille de style le garde affiché en « Rapide »).
"use strict";
const assert = require("node:assert/strict");
const { page, Event } = require("./dom.js");

const KEY = "patrick-launch-settings-mode";
const html = (kind, thr) => `<form id="run-form" data-mode="quick"><p id="settings-mode-hint"></p>
<div id="settings-level">${["quick", "tuned", "expert"].map((k) => `<button type="button" data-level="${k}" data-hint="aide ${k}">${k}</button>`).join("")}</div>
<input name="horizons" value="5">
<label id="l-kind" data-from="tuned" data-default="raw"><select name="target_kind"><option value="raw"${kind === "raw" ? " selected" : ""}>a</option><option value="alpha"${kind === "alpha" ? " selected" : ""}>b</option></select></label>
<label id="l-thr" data-from="tuned" data-default="0.003"><input name="flat_thr" value="${thr}"></label>
<label id="l-reg" data-from="tuned" data-default="GLOBAL"><input name="regimes" value="GLOBAL"></label>
<details class="adv"><input name="n_trials" value="50"></details></form>`;

function open(saved, kind = "raw", thr = "0.003") {
    const p = page(html(kind, thr));
    if (saved) p.window.localStorage.setItem(KEY, saved);
    p.run("launch_levels.js");
    const $ = (id) => p.document.getElementById(id);
    return { p, $, mode: () => $("run-form").dataset.mode,
             pick: (k) => p.document.querySelectorAll("#settings-level button").find((b) => b.dataset.level === k).click(),
             sent: () => p.document.querySelectorAll("#run-form [name]").map((f) => [f.getAttribute("name"), f.value, !!f.disabled]) };
}

let o = open();
assert.equal(o.mode(), "quick");
const sent = o.sent();
assert.equal(sent.length, 5);
for (const level of ["tuned", "expert", "quick"]) {
    o.pick(level);
    assert.equal(o.mode(), level);
    assert.deepEqual(o.sent(), sent, "mêmes champs, mêmes valeurs, aucun désactivé : " + level);
    assert.equal(o.p.window.localStorage.getItem(KEY), level);
    assert.equal(o.$("settings-mode-hint").textContent, "aide " + level);
    assert.deepEqual(o.p.document.querySelectorAll("#settings-level button").filter((b) => b.getAttribute("aria-pressed") === "true").map((b) => b.dataset.level), [level]);
}
assert.equal(open("expert").mode(), "expert");
assert.equal(open("simple").mode(), "tuned", "ancien choix repris");
assert.equal(open("n'importe quoi").mode(), "quick");

const changed = (x) => ["l-kind", "l-thr", "l-reg"].filter((id) => x.$(id).classList.contains("is-changed"));
assert.deepEqual(changed(open()), []);
assert.deepEqual(changed(open(null, "alpha", "0.0030")), ["l-kind"], "0.0030 vaut 0.003");
o = open();
const reg = o.$("l-reg").querySelector("input");
reg.value = "";
reg.dispatchEvent(new Event("change", { bubbles: true }));
assert.deepEqual(changed(o), ["l-reg"], "un champ obligatoire vidé ne doit pas bloquer l'envoi en restant invisible");
console.log("ok");
