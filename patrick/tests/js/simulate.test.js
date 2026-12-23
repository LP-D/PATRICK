// Ticket d'ordre (static/simulate.js) : ordre d'arrivée des réponses, annulations, envoi. Le vrai script tourne dans un bac à sable Node avec
// un DOM minimal, des minuteries avancées à la main et des réponses réseau que le test livre quand il veut. Lancé par
// tests/webapp/test_simulate_js.py.
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const STATIC = path.join(__dirname, "..", "..", "patrick", "webapp", "static");
const SOURCE = ["plural.js", "send_key.js", "simulate.js"].map((f) => fs.readFileSync(path.join(STATIC, f), "utf8"));

class El {
    constructor(tag) {
        this.tagName = tag; this.children = []; this.attrs = {}; this.listeners = {}; this.style = {}; this.own = "";
        this.value = ""; this.hidden = false; this.disabled = false; this.checked = false; this.parentElement = null;
        const names = new Set();
        this.classList = { add: (c) => names.add(c), remove: (c) => names.delete(c), contains: (c) => names.has(c),
                           toggle: (c, on) => (on ? names.add(c) : names.delete(c)) };
    }
    get textContent() { return this.own + this.children.map((c) => c.textContent).join(" "); }
    set textContent(t) { this.children = []; this.own = String(t); }
    appendChild(c) { this.children.push(c); c.parentElement = this; return c; }
    insertBefore(c) { return this.appendChild(c); }
    setAttribute(k, v) { this.attrs[k] = String(v); }
    getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
    addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
    fire(t, ev) { return Promise.all((this.listeners[t] || []).map((f) => f(Object.assign({ target: this, preventDefault() {} }, ev)))); }
    querySelector() { return null; }
    querySelectorAll() { return []; }
    remove() {} focus() {} scrollIntoView() {} closest() { return null; }
}

function page(setup) {
    const ids = {}, el = (id, tag) => (ids[id] = Object.assign(new El(tag || "div"), { id }));
    ["fund-flash", "ticket-preview", "ticket-preview-body", "ticket-preview-status", "ticket-submit", "f-root", "f-contract", "f-leverage", "f-leverage-hint",
     "f-symbol-pick", "f-symbol-manual", "f-symbol-list"].forEach((id) => el(id));
    el("futures-data").own = "[]"; el("cfd-classes").own = "{}"; el("ticker-bank").own = "{}";
    ids["f-symbol-pick"].value = "MC.PA";
    ids["ticket-submit"].disabled = true;
    const form = el("ticket-form", "form"), fields = { strategy_id: "s1", instrument_kind: "equity", side: "long", date: "2026-01-16", fees_mode: "estimated", quantity: "" };
    form.symbol = new El("input");
    form.date = new El("input");
    form.limit_price = new El("input");
    form.quantity = new El("input");
    form.amount = new El("input");
    form.price = new El("input"); form.fees = new El("input");
    form.strategy_id = { options: [], selectedIndex: 0 };
    const short = new El("input"); short.parentElement = new El("label");
    form.querySelector = (sel) => (sel.includes(":checked") ? { value: fields.instrument_kind } : short);

    const timers = new Map(), requests = [], onWindow = {};
    let nextTimer = 0, now = 0;
    const window = {
        I18N: { fund_pv_updating: "mise à jour…", fund_preview_empty: "vide", fund_pv_quote_today: "aujourd'hui", fund_pv_quote_age: "il y a {n} jour(s)",
                fund_rule_name_funds: "Liquidités", fund_max_quantity: "passerait {q}", fund_max_quantity_use: "Utiliser",
                fund_pv_quote_day: "Date du cours", fund_pv_quote_read: "relevé à {h}" }, location: { href: "" },
        setTimeout: (f, ms) => { timers.set(++nextTimer, { f, at: now + ms }); return nextTimer; },
        clearTimeout: (id) => timers.delete(id),
        addEventListener: (t, f) => { onWindow[t] = f; },
    };
    const sandbox = {
        window, console, AbortController, encodeURIComponent, Intl,
        document: { getElementById: (id) => ids[id] || null, querySelectorAll: () => [], createElement: (t) => new El(t), documentElement: { lang: "fr" } },
        FormData: class { get(k) { return k in fields ? fields[k] : null; } },
        fetch: (url, opts) => new Promise((resolve, reject) => {
            const signal = opts && opts.signal;
            const r = { url, opts: opts || {}, signal, body: opts && opts.body ? JSON.parse(opts.body) : null };
            // Réponse livrée par le test. `late` : elle était déjà arrivée quand l'annulation est partie (l'annulation n'a plus d'effet).
            r.reply = async (data, status) => { resolve({ ok: !status || status < 400, status: status || 200, json: async () => data }); await settle(); };
            if (signal && !page.ignoreAbort) signal.addEventListener("abort", () => reject(Object.assign(new Error("aborted"), { name: "AbortError" })));
            requests.push(r);
        }),
    };
    window.document = sandbox.document;
    const store = {};
    window.localStorage = { getItem: (k) => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); }, removeItem: (k) => { delete store[k]; } };
    form.setAttribute("data-today", "2026-01-16");
    if (setup) setup({ el, store, form });
    vm.createContext(sandbox);
    SOURCE.forEach((s) => vm.runInContext(s, sandbox));
    const p = {
        ids, form, fields, requests, window, store,
        restore: () => onWindow.pageshow({ persisted: true }),
        submit: ids["ticket-submit"], status: ids["ticket-preview-status"], body: ids["ticket-preview-body"], options: ids["f-symbol-list"],
        text: () => ids["ticket-preview-body"].textContent.replace(/\u2011/g, "-"),
        async tick(ms) { now += ms; for (const [id, t] of [...timers]) if (t.at <= now) { timers.delete(id); t.f(); } await settle(); },
        async type(quantity) { fields.quantity = quantity; await form.fire("input"); },
        async search(q) { form.symbol.value = q; await form.symbol.fire("input"); },
        quotes: () => requests.filter((r) => r.url.endsWith("/quote")), searches: () => requests.filter((r) => r.url.includes("/search")),
        orders: () => requests.filter((r) => r.url.endsWith("/orders")),
    };
    return p;
}
async function settle() { for (let i = 0; i < 12; i++) await Promise.resolve(); }

function quote(quantity, extra) {
    return { ok: true, blocking: [], warnings: [], preview: Object.assign({ exec_day: "2026-01-16", provisional: true, price: 700, price_source: "market", currency: "EUR",
        fx_rate: 1, quantity, notional_local: null, notional_base: null, margin_required: null, fees: { total: 1, source: "manual", seed: null }, cash_after: 1,
        buying_power_after: 1, position_id: "pos_0123456789", leverage_cap: null, quote_day: "2026-01-16", quote_age_days: 0, quote_read_at: null }, extra) };
}
async function shown(p, quantity) { await p.type(String(quantity)); await p.tick(300); await p.quotes().at(-1).reply(quote(quantity)); }

const tests = {
    // `ignoreAbort` : la réponse était déjà arrivée au moment de l'annulation ; seule la garde d'ordre protège alors.
    async "CO1 : une réponse partie avant une frappe n'affiche rien et ne réactive pas l'envoi"() {
        page.ignoreAbort = true;
        const p = page();
        await p.type("1111"); await p.tick(300);
        await p.type("2222");                                                       // attente de 300 ms en cours
        await p.quotes()[0].reply(quote(1111));
        assert.equal(p.submit.disabled, true);
        assert.ok(!/1.?111,/.test(p.text()));
        await p.tick(300); await p.quotes()[1].reply(quote(2222));
        assert.equal(p.submit.disabled, false);
        assert.match(p.text(), /2.?222,/);
    },
    async "CO1 : l'envoi au clavier pendant l'attente n'envoie pas l'ancien aperçu"() {
        const p = page();
        await shown(p, 3);
        await p.type("4");
        p.form.fire("submit"); await settle();
        assert.equal(p.orders().length, 0);
    },
    async "CO1 : quitter le champ sans rien changer garde l'aperçu et le bouton (le clic qui suit compte)"() {
        const p = page();
        await shown(p, 3);
        await p.form.fire("change", { target: { id: "", name: "quantity" } });
        assert.equal(p.submit.disabled, false);
        await p.tick(300);
        assert.equal(p.quotes().length, 1);
    },
    async "CO1 : une saisie pendant un envoi refusé ne réactive pas le bouton, un aperçu non plus tant que l'envoi dure"() {
        const p = page();
        await shown(p, 3);
        p.form.fire("submit"); await settle();
        assert.equal(p.orders().length, 1);
        await p.type("4"); await p.tick(300); await p.quotes()[1].reply(quote(4));
        assert.equal(p.submit.disabled, true, "un envoi est déjà en cours");
        await p.type("5");
        await p.orders()[0].reply({ detail: "refusé" }, 422);
        assert.equal(p.submit.disabled, true, "l'aperçu de 5 n'est pas encore là");
        await p.tick(300); await p.quotes()[2].reply(quote(5));
        assert.equal(p.submit.disabled, false);
    },
    async "retour arrière après un ordre : le ticket redevient utilisable, avec une nouvelle position"() {
        const p = page();
        await shown(p, 3);
        p.form.fire("submit"); await settle(); await p.orders()[0].reply({});
        assert.match(p.window.location.href, /placed=1/);
        assert.equal(p.submit.disabled, true);
        p.restore();
        await shown(p, 3);
        assert.equal(p.quotes()[1].body.position_id, undefined);
        assert.equal(p.submit.disabled, false);
    },
    async "CO4 : un nouvel essai après une coupure garde la clé d'envoi, une autre saisie en prend une autre"() {
        const p = page();
        await shown(p, 3);
        p.form.fire("submit"); await settle(); await p.orders()[0].reply({ detail: "coupure" }, 503);
        p.form.fire("submit"); await settle(); await p.orders()[1].reply({ detail: "coupure" }, 503);
        await shown(p, 4);
        p.form.fire("submit"); await settle();
        const keys = p.orders().map((o) => o.body.request_id);
        assert.match(keys[0], /^[0-9a-f]{32}$/);
        assert.equal(keys[0], keys[1]);
        assert.notEqual(keys[0], keys[2]);
    },
    async "RA1 : une frappe annule l'aperçu en vol, sans message d'erreur"() {
        page.ignoreAbort = false;
        const p = page();
        await shown(p, 1111);
        await p.type("2"); await p.tick(300); await p.type("3"); await settle();
        assert.equal(p.quotes()[1].signal.aborted, true);
        assert.match(p.text(), /1.?111,/);
        assert.ok(!/abort/i.test(p.text() + p.ids["fund-flash"].textContent));
    },
    async "une erreur réseau s'affiche, et retaper la même valeur relance l'aperçu"() {
        const p = page();
        await p.type("3"); await p.tick(300); await p.quotes()[0].reply({ detail: "base occupée" }, 503);
        assert.match(p.text(), /base occupée/);
        assert.equal(p.submit.disabled, true);
        await p.type("3"); await p.tick(300);
        assert.equal(p.quotes().length, 2);
    },
    async "AF2 : l'ancien aperçu reste, estompé et annoncé, jusqu'au nouveau"() {
        const p = page();
        await shown(p, 1111);
        assert.equal(p.status.textContent, "");
        await p.type("2222");
        assert.match(p.text(), /1.?111,/);
        assert.equal(p.status.textContent, "mise à jour…");
        assert.equal(p.body.getAttribute("aria-busy"), "true");
        assert.ok(p.body.classList.contains("ra-busy"));
        await p.tick(300); await p.quotes()[1].reply(quote(2222));
        assert.equal(p.status.textContent, "");
        assert.equal(p.body.getAttribute("aria-busy"), "false");
        assert.ok(!p.body.classList.contains("ra-busy"));
    },
    async "AF2 : l'estompage part aussi après une erreur ou un ticket vidé"() {
        const p = page();
        await shown(p, 3);
        await p.type("4"); await p.tick(300); await p.quotes()[1].reply({}, 500);
        assert.ok(!p.body.classList.contains("ra-busy") && p.status.textContent === "");
        p.ids["f-symbol-pick"].value = "";
        await p.form.fire("change", { target: { id: "f-symbol-pick" } }); await p.tick(300);
        assert.ok(!p.body.classList.contains("ra-busy") && p.status.textContent === "");
        assert.match(p.text(), /vide/);
    },
    async "CO2 : une suggestion lente n'écrase pas la récente"() {
        page.ignoreAbort = true;
        const p = page();
        await p.search("AA"); await p.tick(250);
        await p.search("AAPL"); await p.tick(250);
        await p.searches()[1].reply({ results: [{ symbol: "AAPL", name: "Apple" }] });
        await p.searches()[0].reply({ results: [{ symbol: "AA", name: "Alcoa" }] });
        assert.deepEqual(p.options.children.map((o) => o.value), ["AAPL"]);
    },
    async "CO2 : la frappe suivante périme aussitôt la recherche en vol, même trop courte"() {
        const p = page();
        await p.search("AA"); await p.tick(250);
        await p.search("A");
        await p.searches()[0].reply({ results: [{ symbol: "AA", name: "Alcoa" }] });
        assert.equal(p.options.children.length, 0);
    },
    async "CO2 : changer de type d'instrument périme les suggestions de l'ancien type et relance la recherche"() {
        const p = page();
        await p.search("AAPL"); await p.tick(250);
        p.ids["f-symbol-pick"].value = "__other__";
        p.fields.instrument_kind = "etf";
        await p.form.fire("change", { target: { name: "instrument_kind" } });
        await p.searches()[0].reply({ results: [{ symbol: "AAPL", name: "Apple" }] });
        assert.equal(p.options.children.length, 0);
        await p.tick(250);
        assert.match(p.searches()[1].url, /kind=etf/);
    },
    async "CO3 : une réponse en erreur ne touche pas aux suggestions affichées"() {
        const p = page();
        await p.search("AA"); await p.tick(250);
        await p.searches()[0].reply({ results: [{ symbol: "AA", name: "Alcoa" }] });
        await p.search("AAP"); await p.tick(250);
        await p.searches()[1].reply({ detail: "panne", results: [{ symbol: "FAUX", name: "x" }] }, 500);
        assert.deepEqual(p.options.children.map((o) => o.value), ["AA"]);
    },
    async "RA1 : la recherche dépassée est annulée"() {
        page.ignoreAbort = false;
        const p = page();
        await p.search("AA"); await p.tick(250); await p.search("AAP"); await settle();
        assert.equal(p.searches()[0].signal.aborted, true);
        assert.equal(p.ids["fund-flash"].textContent, "");
    },
    async "AM2 : jour et âge du cours, accordés ; rien pour un prix saisi"() {
        const p = page();
        await shown(p, 1);
        assert.match(p.text(), /Date du cours 2026-01-16 · aujourd'hui/);
        await p.type("2"); await p.tick(300); await p.quotes()[1].reply(quote(2, { quote_day: "2026-01-15", quote_age_days: 1 }));
        assert.match(p.text(), /2026-01-15 · il y a 1 jour(?!s)/);
        await p.type("3"); await p.tick(300); await p.quotes()[2].reply(quote(3, { quote_day: "2026-01-07", quote_age_days: 9 }));
        assert.match(p.text(), /2026-01-07 · il y a 9 jours/);
        await p.type("4"); await p.tick(300); await p.quotes()[3].reply(quote(4, { quote_read_at: "2026-01-16T14:05:00+00:00" }));
        assert.match(p.text(), /relevé à \d\d:05/);
        await p.type("5"); await p.tick(300); await p.quotes()[4].reply(quote(5, { price_source: "manual", quote_day: null, quote_age_days: null }));
        assert.ok(!/Date du cours/.test(p.text()));
    },
    async "AM1 : un refus nomme sa règle et propose la quantité qui passerait"() {
        const p = page();
        await p.type("90"); await p.tick(300);
        await p.quotes()[0].reply(Object.assign(quote(90), { ok: false, blocking: ["trop cher"], max_quantity: 14,
            details: [{ rule: "funds", message: "trop cher", day: "2026-01-16" }] }));
        assert.match(p.text(), /Liquidités : trop cher/);
        assert.match(p.text(), /passerait 14 /);
        const button = p.body.children.flatMap((c) => c.children).find((c) => c.tagName === "button");
        p.form.amount.value = "5000";
        await button.fire("click");
        assert.equal(p.form.quantity.value, "14");
        assert.equal(p.form.amount.value, "");
    },
    async "IM1 : le ticket non envoyé est gardé, proposé au retour, effacé après l'envoi"() {
        const p = page();
        await p.type("7");
        const draft = JSON.parse(p.store["patrick-ticket-draft"]);
        assert.equal(draft.symbol, "MC.PA"); assert.equal(draft.quantity, "7"); assert.equal(draft.saved_on, "2026-01-16");
        const back = page(({ el, store }) => {
            store["patrick-ticket-draft"] = JSON.stringify(Object.assign({}, draft, { saved_on: "2026-01-15", date: "2026-01-15" }));
            ["ticket-draft", "ticket-draft-text", "ticket-draft-use", "ticket-draft-drop", "f-manual-price"].forEach((id) => el(id));
        });
        assert.equal(back.ids["ticket-draft"].hidden, false);
        assert.equal(back.requests.length, 0);                                       // proposé, jamais rempli d'office
        await back.ids["ticket-draft-use"].fire("click");
        assert.equal(back.form.quantity.value, "7");
        assert.equal(back.form.date.value, "2026-01-16");                            // brouillon du jour : repris à la date du jour
        assert.equal(back.ids["ticket-draft"].hidden, true);
        await shown(p, 7); p.form.fire("submit"); await settle(); await p.orders()[0].reply({});
        assert.equal(p.store["patrick-ticket-draft"], undefined);
    },
    async "IM3 : la taille calculée par le serveur est celle envoyée"() {
        const p = page();
        p.fields.max_loss = "500"; p.fields.loss_stop = "650";
        await p.type(""); await p.tick(300);
        assert.equal(p.quotes()[0].body.max_loss, "500"); assert.equal(p.quotes()[0].body.loss_stop, "650");
        await p.quotes()[0].reply(quote(9, { planned_loss: 480 }));
        p.form.fire("submit"); await settle();
        assert.equal(p.orders()[0].body.quantity, 9);
    },
    async "AF1 : les parts avant et après, liquidités comprises"() {
        const p = page();
        await p.type("1"); await p.tick(300);
        await p.quotes()[0].reply(quote(1, { allocation: { before: [{ symbol: "A", value: 25 }, { symbol: null, value: 75 }],
            after: [{ symbol: "A", value: 25 }, { symbol: "MC.PA", value: 50 }, { symbol: null, value: 25 }] } }));
        assert.match(p.text(), /MC.PA : 0,0 % → 50,0 %/);
        assert.match(p.text(), /A : 25,0 % → 25,0 %/);
        assert.match(p.text(), /fund_alloc_cash : 75,0 % → 25,0 %/);
    },
};

(async () => {
    let failed = 0;
    for (const [name, run] of Object.entries(tests)) {
        page.ignoreAbort = true;
        try { await run(); } catch (e) { failed++; console.error(`ÉCHEC ${name}\n  ${e.message.split("\n").slice(0, 6).join("\n  ")}`); }
    }
    console.log(`${Object.keys(tests).length - failed}/${Object.keys(tests).length}`);
    process.exit(failed ? 1 : 0);
})();
