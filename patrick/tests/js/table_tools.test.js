// Outils de tableau (static/table_tools.js) : lecture des nombres, tri, filtre, lignes repliées, export CSV.
"use strict";
const assert = require("node:assert/strict");
const { page, Event } = require("./dom.js");

const NAMES = ["Été", "abricot", "Zinc", "banane", "—", "cerise", "datte", "figue", "kiwi", "mangue"];
const VALUES = ["1 234,5", "−3,2", "12 %", "0,5", "—", "100", "7", "", "-10", "2"];
const table = (rows, attrs = "", head = "<th>Nom</th><th>Valeur</th>") => `<table class="data-table" ${attrs}><thead><tr>${head}</tr></thead><tbody>${rows}</tbody></table>`;
const rows = (n, more = () => "") => NAMES.slice(0, n).map((x, i) => `<tr ${more(i)}><td>${x}</td><td>${VALUES[i]}</td></tr>`).join("");
const load = (html, opts) => { const p = page(html, opts); p.run("table_tools.js"); return p; };
const column = (p, i) => p.document.querySelectorAll("tbody tr").map((tr) => tr.cells[i].textContent);
const visible = (p) => p.document.querySelectorAll("tbody tr").filter((tr) => !tr.hidden).map((tr) => tr.cells[0].textContent);

(async () => {
    // ---- nombres : espaces fines et insécables, moins typographique, virgule, pourcentage
    let p = load("<main></main>");
    const { toNumber, compare } = p.window.PatrickTableTools;
    for (const [text, value] of [["1 234,5", 1234.5], ["1\u202f234,5", 1234.5], ["1\u00a0234", 1234], ["−3,2", -3.2], ["12 %", 12], ["+4", 4], ["1e-3", 0.001], [".5", 0.5]]) {
        assert.equal(toNumber(text), value, text);
    }
    for (const text of ["", "—", "12 M", "2026-12-26", "AAPL"]) assert.ok(Number.isNaN(toNumber(text)), text);
    assert.ok(compare("9", "10") < 0 && compare("h5", "h10") < 0 && compare("été", "Ete") === 0);
    assert.ok(compare("—", "a") > 0 && compare("a", "") < 0);
    assert.equal(compare("", "—"), 0);

    // ---- sous 8 lignes, tableau replié ou zone exclue : rien n'est ajouté ; deux passages n'ajoutent qu'une barre
    assert.equal(load(table(rows(7))).document.querySelector(".table-tools"), null);
    assert.equal(load(`<div class="no-table-tools">${table(rows(9))}</div>`).document.querySelector(".table-tools"), null);
    p = load(table(rows(10)));
    p.window.PatrickTableTools.scan(p.document);
    assert.equal(p.document.querySelectorAll(".table-tools").length, 1);

    // ---- tri numérique au clic, puis inversé au clavier ; une seule colonne porte aria-sort
    const [name, value] = p.document.querySelectorAll("th");
    value.click();
    assert.deepEqual(column(p, 1), ["-10", "−3,2", "0,5", "2", "7", "12 %", "100", "1 234,5", "—", ""], "croissant, vides en dernier");
    assert.equal(value.getAttribute("aria-sort"), "ascending");
    assert.ok(p.key(value, "Enter").defaultPrevented);
    assert.equal(value.getAttribute("aria-sort"), "descending");
    assert.deepEqual(column(p, 1).filter((v) => v && v !== "—"), ["1 234,5", "100", "12 %", "7", "2", "0,5", "−3,2", "-10"]);
    name.click();
    assert.equal(value.getAttribute("aria-sort"), null);
    assert.deepEqual(column(p, 0), ["abricot", "banane", "cerise", "datte", "Été", "figue", "kiwi", "mangue", "Zinc", "—"], "ordre alphabétique français");

    // ---- filtre, compteur, retour à l'état complet
    const input = p.document.querySelector(".table-tools input"), count = p.document.querySelector(".table-tools-count");
    assert.equal(count.textContent, "10 lignes");
    p.set(input, " AN ", "input");
    assert.deepEqual(visible(p), ["banane", "mangue"]);
    assert.equal(count.textContent, "2 lignes");

    // ---- CSV : lignes filtrées, colonne masquée absente, guillemets et point-virgule protégés, BOM pour Excel
    const csv = async (q) => { q.document.querySelector(".table-tools-csv").click(); const b = Buffer.from(await q.window.blobs.at(-1).arrayBuffer()); return b.toString("utf8"); };
    assert.equal(await csv(p), "\ufeffNom;Valeur\nbanane;0,5\nmangue;2".replace("0,5", '"0,5"'));
    assert.equal(p.document.clicked.at(-1).download, "Page_d_essai.csv");
    p.set(input, "", "input");
    assert.equal(visible(p).length, 10);
    p.document.querySelectorAll("tr").forEach((tr) => { tr.cells[1].hidden = true; });
    p.document.querySelectorAll("tbody tr")[0].cells[0].textContent = 'dit "a;b"';
    const lines = (await csv(p)).split("\n");
    assert.equal(lines[0], "\ufeffNom");
    assert.equal(lines[1], '"dit ""a;b"""');
    assert.equal(lines.length, 11);

    // ---- lignes repliées : le tri garde le même nombre de lignes visibles, le filtre cherche aussi dans les lignes repliées
    p = load(`<div class="table-scroll">${table(rows(10, (i) => (i >= 4 ? "data-extra hidden" : "")))}</div><button data-rows-toggle aria-expanded="false"></button>`);
    const toggle = p.document.querySelector("[data-rows-toggle]");
    p.document.querySelectorAll("th")[1].click();
    assert.deepEqual(visible(p), ["kiwi", "abricot", "banane", "mangue"], "les 4 premières du nouvel ordre");
    p.set(p.document.querySelector(".table-tools input"), "zinc", "input");
    assert.deepEqual(visible(p), ["Zinc"]);
    assert.ok(toggle.hidden);
    p.set(p.document.querySelector(".table-tools input"), "", "input");
    assert.equal(visible(p).length, 4);
    toggle.setAttribute("aria-expanded", "true");
    toggle.click();
    assert.equal(visible(p).length, 10);

    // ---- tableau injecté après coup, page en anglais, tableau qui a déjà son champ de recherche
    p = load('<div id="zone"></div>', { lang: "en" });
    p.$("zone").innerHTML = table(rows(9), 'id="t"').replace("data-table", "data-table history-table");
    p.document.dispatchEvent(new Event("patrick:content", { target: p.$("zone") }));
    assert.equal(p.document.querySelector(".table-tools-count").textContent, "9 rows");
    assert.equal(p.document.querySelector(".table-tools input"), null);
    console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
