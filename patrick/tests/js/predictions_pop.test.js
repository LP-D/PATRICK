// static/predictions_pop.js : bulle des prédictions au survol, au clavier et au toucher ; détail demandé une fois, gardé ; jamais celui d'une autre case.
"use strict";
const assert = require("node:assert/strict");
const { page, settle, server } = require("./dom.js");
const HTML = `<table><tr><td id="in" class="pop-trigger">1<span class="pop-content"><b>Détail</b></span></td>
  <td id="a" class="pop-trigger" data-pop-url="/pop?s=A">2</td><td id="b" class="pop-trigger" data-pop-url="/pop?s=B">3</td><td id="off">4</td>
  <td id="rel" class="pop-trigger" data-rel-target="^GSPC" data-rel-horizon="5">5<span class="pop-content">Fiabilité</span></td></tr></table>`;
const BINS = { title: "Fiabilité", bins: [{ p: 0.25, freq: 0.5, n: 4 }, { p: 0.75, freq: 0.5, n: 16 }], axes: "axes", caption: "20 signaux", none: "Trop peu" };

function open(routes = {}, options = {}) {
    const net = server(routes), p = page(HTML, { globals: { fetch: net.fetch }, ...options });
    p.run("predictions_pop.js");
    const pop = p.document.querySelector(".pred-pop");
    return { ...p, net, pop, text: () => (pop.hidden ? null : pop.textContent),
             over: (id) => p.$(id).dispatchEvent(new p.window.Event("mouseover", { bubbles: true })),
             out: (id, to = null) => p.$(id).dispatchEvent(new p.window.Event("mouseout", { bubbles: true, relatedTarget: to })) };
}

(async () => {
    // ---- contenu déjà dans la page : aucun appel ; la bulle part avec le pointeur, sauf s'il reste dans la case
    let p = open();
    assert.equal(p.text(), null);
    p.over("in");
    assert.equal(p.text(), "Détail");
    p.out("in", p.$("in").querySelector("b"));
    assert.equal(p.text(), "Détail");
    p.out("in");
    assert.equal(p.text(), null);
    assert.equal(p.net.calls.length, 0);

    // ---- contenu demandé : une fois par case, puis gardé ; `?lang=` de la page transmis
    p = open({ "/pop?s=A": "<i>A</i>", "/pop?s=B": "<i>B</i>" }, { search: "?lang=en" });
    p.over("a"); await settle();
    assert.equal(p.text(), "A");
    p.out("a"); p.over("a"); await settle();
    assert.deepEqual(p.net.calls.map((c) => c.url), ["/pop?s=A&lang=en"]);

    // ---- réponse en retard : la case quittée n'écrase pas la bulle de la case en cours, et ne se rouvre pas seule
    let late;
    p = open({ "/pop?s=A": () => new Promise((r) => { late = r; }), "/pop?s=B": "<i>B</i>" });
    p.over("a"); p.over("b"); await settle();
    late("<i>A</i>"); await settle();
    assert.equal(p.text(), "B");
    p.out("b");
    assert.equal(p.text(), null);

    // ---- échec : pas de bulle vide, et la case redemande au passage suivant
    p = open({ "/pop?s=A": 500 });
    p.over("a"); await settle();
    assert.equal(p.text(), null);
    p.out("a");
    p.net.routes["/pop?s=A"] = "<i>A</i>";
    p.over("a"); await settle();
    assert.equal(p.text(), "A");

    // ---- clavier, toucher, Échap, défilement
    p = open();
    p.$("in").dispatchEvent(new p.window.Event("focusin", { bubbles: true }));
    assert.equal(p.text(), "Détail");
    p.key(p.$("in"), "Escape");
    assert.equal(p.text(), null);
    p.$("in").click();
    assert.equal(p.text(), "Détail");
    p.$("off").click();
    assert.equal(p.text(), null);
    p.over("in");
    p.document.dispatchEvent(new p.window.Event("scroll"));
    assert.equal(p.text(), null);

    // ---- bulle plus haute que la place sous la case : elle reste entière à l'écran (fenêtre de 1000 x 800)
    p = open();
    Object.assign(p.pop, { offsetWidth: 200, offsetHeight: 300 });
    p.$("in").getBoundingClientRect = () => ({ left: 950, width: 40, top: 700, bottom: 720 });
    p.over("in");
    assert.deepEqual([p.pop.style.left, p.pop.style.top], ["792px", "392px"]);

    // ---- diagramme de fiabilité : un point par tranche, à sa place, d'autant plus gros qu'elle compte de signaux
    p = open({ "/api/predictions/reliability?target=%5EGSPC&horizon=5": BINS });
    p.over("rel"); await settle();
    const dots = p.pop.querySelectorAll("circle").map((c) => ["cx", "cy", "r"].map((k) => +c.getAttribute(k)));
    assert.deepEqual(dots, [[33.5, 61, 3.5], [88.5, 61, 5]]);
    p.out("rel"); p.over("rel"); await settle();
    assert.equal(p.pop.querySelectorAll("svg").length, 1);
    assert.equal(p.net.calls.length, 1);
    p = open({ "/api/predictions/reliability": { ...BINS, bins: [] } });
    p.over("rel"); await settle();
    assert.equal(p.pop.querySelector("svg"), null);
    assert.ok(p.pop.textContent.includes("Trop peu"));
    console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
