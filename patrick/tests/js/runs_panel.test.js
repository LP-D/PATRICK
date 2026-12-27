// Page /runs (static/runs_panel.js) : panneau latéral, boîtes de dialogue, groupes, recherches gardées, colonnes au choix, comparaison.
"use strict";
const assert = require("node:assert/strict");
const { page, settle, Event } = require("./dom.js");

const row = (id) => `<tr class="history-row" data-run-id="${id}" data-name="Nom ${id}" data-tags="x, y" tabindex="0"><td class="hc-check"><input type="checkbox" class="compare-run-checkbox" form="cmp" value="${id}"></td>
  <td><a href="/runs/${id}">lien</a><button data-run-menu="${id === "c" ? "open" : "open rename tags delete"}" aria-expanded="false">…</button></td>
  <td>0,55</td><td>0,51</td><td>0,61</td></tr>`;
const HTML = `
<aside id="run-panel" hidden><button id="run-panel-close"></button><div id="run-panel-body"></div></aside>
<div id="run-menu" role="menu" hidden data-label="Actions du run {r}"><a data-act="open" href="/runs">o</a><button type="button" data-act="rename">r</button>
<button type="button" data-act="tags">t</button><button type="button" data-act="delete">s</button></div>
<form id="run-delete-form" data-text-cls="Supprimer ?" data-text-rl="RL ?" data-text-rl-error="RL en erreur ?"></form>
<dialog id="rename-dialog"><form id="rename-form"><input id="rename-input"><button type="button" id="rename-cancel"></button></form></dialog>
<dialog id="tags-dialog"><form id="tags-form"><input id="tags-input"><button type="button" data-close-dialog></button></form></dialog>
<dialog id="search-dialog"><form id="search-form"><input id="search-name"></form></dialog>
<div id="history-tools" data-remove="Retirer" hidden><button id="save-search"></button><span id="history-saved"></span>
<details id="history-columns"><div class="history-columns-list"></div></details></div>
<button class="history-group-toggle" aria-expanded="true" aria-controls="g1"></button>
<form id="cmp" class="compare-run-actions"><button type="submit" disabled></button><span class="hint">Choisir 2 à 4 runs</span></form>
<table class="history-table" aria-label="ML"><thead><tr><th class="hc-check"></th><th class="hc-name">Run</th><th class="num hc-auc">AUC</th><th class="hc-ci">IC bas</th><th class="hc-ci">IC haut</th></tr></thead>
<tbody id="g1">${["a", "b", "c", "d", "e/é"].map(row).join("")}</tbody></table>`;

function load(opts = {}) {
    const asked = [], bad = new Set(), contexts = [];
    const p = page(HTML, { ...opts, globals: {
        I18N: { compare_runs_selection: "{count} choisis", js_summary_unavailable: "Indisponible" }, PatrickPlural: (t) => t, ...opts.globals,
        fetch: async (url) => { asked.push(url); return { ok: !bad.has(url), status: 500, text: async () => `<p class="hint">fiche ${url}</p><button data-rp-remove="${decodeURIComponent(url.split("/")[2])}"></button>` }; },
    } });
    p.document.addEventListener("patrick:run-context", (ev) => contexts.push(ev.detail.runId));
    p.run("runs_panel.js");
    const tr = (id) => p.document.querySelectorAll(".history-row").find((x) => x.dataset.runId === id);
    const act = (id, what) => { tr(id).querySelector("[data-run-menu]").click(); p.document.querySelector(`#run-menu [data-act=${what}]`).click(); };
    return Object.assign(p, { asked, bad, contexts, tr, act, sections: () => p.document.querySelectorAll(".run-panel-section").map((s) => s.dataset.runId) });
}

(async () => {
    // ---- panneau : trois runs au plus, le plus ancien sort ; un run déjà lu n'est pas redemandé
    let p = load();
    for (const id of ["a", "b", "c", "e/é"]) { p.tr(id).cells[2].click(); await settle(); }
    assert.deepEqual(p.sections(), ["b", "c", "e/é"]);
    assert.equal(p.asked.at(-1), "/runs/e%2F%C3%A9/panel", "identifiant échappé dans l'adresse");
    assert.equal(p.contexts.at(-1), "e/é");
    assert.ok(!p.$("run-panel").hidden && p.document.body.classList.contains("has-run-panel"));
    assert.ok(p.tr("b").classList.contains("is-selected") && !p.tr("a").classList.contains("is-selected"));
    p.document.querySelector("[data-rp-remove=b]").click();
    assert.deepEqual(p.sections(), ["c", "e/é"]);
    p.tr("a").cells[2].click();
    assert.equal(p.asked.length, 4, "la fiche de « a » était gardée");
    p.tr("a").querySelector("a").click();
    assert.deepEqual(p.sections(), ["c", "e/é", "a"], "un lien de la ligne n'ouvre ni ne ferme le panneau");

    // ---- clavier ; Échap ferme, sauf si une boîte de dialogue est ouverte
    assert.ok(p.key(p.tr("a"), " ").defaultPrevented);
    assert.deepEqual(p.sections(), ["c", "e/é"]);
    const more = p.tr("a").querySelector("[data-run-menu]"), menu = p.$("run-menu"), shown = () => menu.children.filter((x) => !x.hidden).map((x) => x.dataset.act);
    more.click();
    assert.ok(!menu.hidden && more.getAttribute("aria-expanded") === "true");
    assert.equal(menu.getAttribute("aria-label"), "Actions du run a");
    assert.equal(p.$("run-delete-form").action, "/runs/a/delete");
    assert.equal(p.$("run-delete-form").getAttribute("data-confirm"), "Supprimer ?");
    assert.deepEqual(p.sections(), ["c", "e/é"], "le menu n'ouvre pas la fiche");
    more.click();
    assert.ok(menu.hidden && more.getAttribute("aria-expanded") === "false", "un second clic ferme le menu");
    p.tr("c").querySelector("[data-run-menu]").click();
    assert.deepEqual(shown(), ["open"], "seules les actions permises pour ce run");
    p.tr("e/é").querySelector("[data-run-menu]").click();
    assert.equal(p.document.querySelector("#run-menu [data-act=open]").href, "/runs/e%2F%C3%A9/analyse", "identifiant échappé dans l'adresse");
    p.key(menu, "Escape");
    assert.ok(menu.hidden && p.sections().length === 2, "Échap ferme le menu, pas la fiche");
    p.act("a", "rename");
    assert.ok(menu.hidden);
    assert.ok(p.$("rename-dialog").hasAttribute("open"));
    assert.equal(p.$("rename-form").action, "/runs/a/rename");
    assert.equal(p.$("rename-input").value, "Nom a");
    p.key(p.document.body, "Escape");
    assert.equal(p.sections().length, 2);
    p.$("rename-cancel").click();
    p.key(p.document.body, "Escape");
    assert.ok(p.$("run-panel").hidden && !p.document.body.classList.contains("has-run-panel"));

    // ---- étiquettes, groupe replié, fiche en erreur
    p.act("b", "tags");
    assert.equal(p.$("tags-form").action, "/runs/b/tags");
    assert.equal(p.$("tags-input").value, "x, y");
    p.document.querySelector("[data-close-dialog]").click();
    assert.ok(!p.$("tags-dialog").hasAttribute("open"));
    const toggle = p.document.querySelector(".history-group-toggle");
    toggle.click();
    assert.ok(p.$("g1").hidden && toggle.getAttribute("aria-expanded") === "false");
    toggle.click();
    assert.ok(!p.$("g1").hidden);
    p.bad.add("/runs/d/panel");
    p.tr("d").cells[2].click();
    await settle();
    assert.equal(p.$("run-panel-body").textContent, "Indisponible");

    // ---- recherches gardées : sans page ni paramètre vide, un nom remplace le précédent, retrait au clic
    assert.ok(p.$("save-search").hidden, "rien à garder sans filtre");
    p = load({ search: "?symbol=AAPL&page=3&groupes=0&algo=&family=ml" });
    assert.ok(!p.$("save-search").hidden && !p.$("history-tools").hidden);
    const keep = (name) => { p.$("search-name").value = name; p.$("search-form").dispatchEvent(new Event("submit")); };
    keep("  Apple "); keep("Apple"); keep("   ");
    assert.deepEqual(JSON.parse(p.window.localStorage.getItem("patrick.runs.searches")), [{ name: "Apple", query: "family=ml&symbol=AAPL" }]);
    const link = p.document.querySelector(".history-saved-item a");
    assert.equal(link.href, "/runs?family=ml&symbol=AAPL");
    assert.equal(link.getAttribute("aria-current"), "page");
    p.document.querySelector(".history-saved-item button").click();
    assert.ok(p.$("history-saved").hidden);
    assert.equal(p.document.activeElement, p.$("save-search"), "le focus n'est pas perdu");

    // ---- colonnes : case, nom et actions toujours visibles ; deux colonnes liées = une case ; choix gardé
    const labels = p.document.querySelectorAll(".history-columns-list label");
    assert.deepEqual(labels.map((l) => l.textContent.trim()), ["AUC", "IC bas / IC haut"]);
    labels[1].querySelector("input").click();
    assert.deepEqual(p.tr("a").cells.map((c) => c.hidden), [false, false, false, true, true]);
    assert.equal(p.window.localStorage.getItem("patrick.runs.columns.cls"), '["hc-ci"]');
    labels[1].querySelector("input").click();
    assert.ok(p.tr("a").cells.every((c) => !c.hidden));

    // ---- stockage du navigateur refusé : la page marche quand même
    const refuse = () => { throw new Error("refusé"); };
    p = load({ search: "?symbol=AAPL", globals: { localStorage: { getItem: refuse, setItem: refuse } } });
    assert.ok(!p.$("history-tools").hidden);

    // ---- comparaison : bouton actif de 2 à 4 cases, la 5e est bloquée ; `?compare=` coche le run
    p = load({ search: "?compare=b" });
    const boxes = p.document.querySelectorAll(".compare-run-checkbox"), button = p.document.querySelector("#cmp button"), hint = p.document.querySelector("#cmp .hint");
    assert.ok(boxes[1].checked && p.tr("b").classList.contains("is-picked") && button.disabled);
    boxes[0].click();
    assert.ok(!button.disabled);
    boxes[2].click(); boxes[3].click();
    assert.ok(boxes[4].disabled && !button.disabled);
    assert.equal(hint.textContent, "4 choisis");
    boxes.slice(0, 4).forEach((b) => b.click());
    assert.ok(button.disabled && !boxes[4].disabled);
    assert.equal(hint.textContent, "Choisir 2 à 4 runs");
    console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
