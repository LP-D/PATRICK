// Achat / vente depuis une position (static/wealth_trade.js), dans la vraie boîte rendue par le serveur (chemin en argument).
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { page, settle, Event } = require("./dom.js");
const html = fs.readFileSync(process.argv[2], "utf8");
const answer = { quantity: 2, unit_price: 0.9125, net: 1825.5, held_after: 2, cash_after: 10 };

function open(side, symbol, opts = {}) {
    const calls = [], waiting = [];
    const fetch = (url, o) => {
        calls.push({ url, body: JSON.parse(o.body) });
        const reply = { ok: !opts.refuse, status: 400, json: async () => (opts.refuse ? { detail: opts.refuse } : { ...answer, net: answer.net + calls.length - 1 }) };
        return opts.slow ? new Promise((done) => waiting.push(() => done(reply))) : Promise.resolve(reply);
    };
    const p = page(html, { lang: opts.lang || "fr", globals: { fetch, Intl, Option: function (text, value) { const o = p.document.createElement("option"); o.textContent = text; o.value = value; return o; } } });
    const form = p.document.querySelector("[data-trade-form]");
    form.elements = new Proxy({}, { get: (_, name) => form.querySelector(`[name="${String(name)}"]`) });
    form.reset = () => form.querySelectorAll("input").forEach((i) => { i.value = ""; });
    p.run("wealth_trade.js");
    p.document.dispatchEvent(new Event("click", { target: p.document.querySelector(`[data-trade-symbol="${symbol}"]`).querySelector(`[data-trade="${side}"]`) }));
    const type = (name, value) => p.set(form.elements[name], value, "input");
    return { p, form, calls, waiting, type, dialog: p.$("trade-dialog"), recap: (k) => p.document.querySelector(`[data-recap="${k}"]`).textContent.replace(/[\u00a0\u202f]/g, " ") };
}

(async () => {
    // ---- rien n'est demandé au serveur tant que la saisie est incomplète ; espaces retirés, aperçu seulement
    let t = open("buy", "MC.PA");
    assert.ok(t.dialog.hasAttribute("open"));
    assert.equal(t.calls.length, 0);
    t.type("quantity", "1 234,5");
    assert.equal(t.calls.length, 0);
    t.type("total", "2 000");
    await settle();
    assert.equal(t.calls.length, 1);
    assert.deepEqual([t.calls[0].body.quantity, t.calls[0].body.total, t.calls[0].body.side, t.calls[0].body.preview], ["1234,5", "2000", "buy", true]);
    assert.equal(t.recap("net"), "1 825,50 €");
    assert.equal(t.recap("unit_price"), "0,9125 €");

    // ---- une obligation se lit en % du nominal, au prix proposé comme dans l'aperçu
    t = open("sell", "FR0000000001");
    t.p.document.querySelector('[data-trade-mode="amount"]').click();
    assert.equal(t.form.elements.price.value, "90");
    t.type("total", "1825,5");
    await settle();
    assert.equal(t.recap("unit_price"), "91,25 %");

    // ---- « tout vendre » reprend la quantité exacte, avec la virgule en français et le point en anglais
    for (const [lang, want] of [["fr", "3,123456789"], ["en", "3.123456789"]]) {
        t = open("sell", "MC.PA", { lang });
        const all = t.p.document.querySelector("[data-trade-all]");
        assert.equal(all.hidden, false);
        all.click();
        assert.equal(t.form.elements.quantity.value, want);
    }
    assert.equal(open("buy", "MC.PA").p.document.querySelector("[data-trade-all]").hidden, true);

    // ---- une réponse tardive ne remplace pas une saisie plus récente
    t = open("buy", "MC.PA", { slow: true });
    t.type("quantity", "1"); t.type("total", "10"); t.type("total", "20");
    await settle();
    assert.equal(t.calls.length, 2);
    t.waiting[1](); await settle();
    assert.equal(t.recap("net"), "1 826,50 €");
    t.waiting[0](); await settle();
    assert.equal(t.recap("net"), "1 826,50 €");

    // ---- un refus s'affiche et retire l'aperçu
    t = open("sell", "MC.PA", { refuse: "quantité invalide" });
    t.type("quantity", "9"); t.type("total", "10");
    await settle();
    const error = t.p.document.querySelector("[data-trade-error]");
    assert.equal(error.textContent, "quantité invalide");
    assert.ok(!error.hidden && t.p.document.querySelector("[data-trade-recap]").hidden);
    console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
