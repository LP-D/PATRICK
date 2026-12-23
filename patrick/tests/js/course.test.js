// Lecture d'un cours (static/course.js) : sections lues, position mémorisée, reprise. Fonctions pures, exécutées sous Node. Lancé par
// tests/webapp/test_knowledge_js.py.
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const STATIC = path.join(__dirname, "..", "..", "patrick", "webapp", "static");
const load = (file) => {
    const window = {};
    vm.runInNewContext(fs.readFileSync(path.join(STATIC, file), "utf8"),
        { window, document: { querySelectorAll: () => [], getElementById: () => null }, console });
    return window;
};
const plain = (x) => JSON.parse(JSON.stringify(x));
const C = load("course.js").PatrickCourse;

// une lecture continue marque les sections dépassées ; un saut par le plan ou une remontée, non
assert.deepEqual(plain(C.passed(0, 1, 200, 800)), [0]);
assert.deepEqual(plain(C.passed(2, 5, 900, 800)), [2, 3, 4]);
assert.deepEqual(plain(C.passed(0, 9, 12000, 800)), []);
assert.deepEqual(plain(C.passed(4, 2, -300, 800)), []);
assert.deepEqual(plain(C.passed(-1, 0, 100, 800)), []);

// position = dernier titre dépassé + nombre de blocs depuis ce titre
const blocks = [{ id: "a", top: -900 }, { id: "", top: -700 }, { id: "b", top: -300 }, { id: "", top: -100 }, { id: "", top: 60 }, { id: "", top: 400 }, { id: "c", top: 700 }];
assert.deepEqual(plain(C.locate(blocks, 90)), { id: "b", offset: 2, index: 4 });
assert.equal(C.locate(blocks, -5000), null);

// reprise : même paragraphe ; le cours a été raccourci -> dernier bloc de la section ; titre disparu -> pas de reprise
const ids = blocks.map((b) => b.id);
assert.equal(C.find(ids, { id: "b", offset: 2 }), 4);
assert.equal(C.find(ids, { id: "b", offset: 40 }), 5);
assert.equal(C.find(ids, { id: "c", offset: 3 }), 6);
assert.equal(C.find(ids, { id: "parti", offset: 0 }), -1);
assert.equal(C.find(ids, null), -1);

// une reprise proposée n'est pas effacée par quelques lignes relues au début
assert.equal(C.keepsOffer(4, 1), true);
assert.equal(C.keepsOffer(4, 5), false);
assert.equal(C.keepsOffer(-1, 0), false);

// recherche du dictionnaire : accents, casse, tirets et apostrophes sans effet ; tous les mots exigés ; un symbole seul reste cherché
const D = load("dictionary.js").PatrickDictionary;
const hay = D.norm("Écart type d'un rendement (value at risk) σ");
for (const q of ["écart-type", "ECART TYPE", "value-at-risk", "d’un rendement", "σ", ""]) assert.equal(D.matches(hay, D.tokens(q)), true, q);
assert.equal(D.matches(hay, D.tokens("ecart duration")), false);
assert.equal(D.matches(D.norm("Écart-type"), D.tokens("ecart type")), true);
