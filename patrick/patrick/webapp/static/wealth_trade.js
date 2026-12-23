/* Achat / vente depuis une position (_wealth_trade.html). Aucun calcul ici : le serveur (wealth/trade.py) renvoie l'aperçu
   (`preview: true`, rien n'est écrit) puis enregistre la même saisie. Les boutons sont écoutés sur le document : le tableau peut
   être remplacé après le chargement. */
(function () {
    "use strict";

    var dialog = document.getElementById("trade-dialog");
    if (!dialog) return;
    var form = dialog.querySelector("[data-trade-form]");
    var recap = dialog.querySelector("[data-trade-recap]");
    var error = dialog.querySelector("[data-trade-error]");
    var submit = form.querySelector("[type=submit]");
    var locale = document.documentElement.lang === "en" ? "en-GB" : "fr-FR";
    var state = { side: "buy", mode: "quantity", symbol: "", bond: false, accounts: [] };
    var timer = null, asked = 0;

    function field(name) { return form.elements[name]; }
    function account() {
        return state.accounts.find(function (a) { return a.id === field("account_id").value; }) || state.accounts[0];
    }
    function number(v, digits) { return new Intl.NumberFormat(locale, { maximumFractionDigits: digits }).format(v); }
    function euros(v) { return new Intl.NumberFormat(locale, { style: "currency", currency: "EUR" }).format(v); }
    function typed(v) { return locale === "fr-FR" ? String(v).replace(".", ",") : String(v); }
    function fail(text) { error.textContent = text || ""; error.hidden = !text; }

    /* Doublon signalé avant l'enregistrement, comme dans la saisie d'un mouvement (wealth.js). Il informe, il ne bloque jamais. */
    async function confirmDuplicate(found) {
        if (!found || !found.length) return true;
        var texts = JSON.parse(document.getElementById("wealth-i18n").textContent), m = found[0];
        var what = number(m.quantity, 6) + " × " + number(m.price, 6);
        return window.patrickDialog.confirm(texts.wj_dup_confirm.replace("{d}", m.ts).replace("{what}", what), texts.wj_dup_save, false);
    }

    function setMode(mode) {
        state.mode = mode;
        form.querySelectorAll("[data-trade-mode]").forEach(function (b) {
            var on = b.getAttribute("data-trade-mode") === mode;
            b.classList.toggle("active", on);
            b.setAttribute("aria-pressed", on ? "true" : "false");
        });
        form.querySelectorAll("[data-trade-for]").forEach(function (el) { el.hidden = el.getAttribute("data-trade-for") !== mode; });
        form.querySelectorAll("[data-recap-for]").forEach(function (el) { el.hidden = el.getAttribute("data-recap-for") !== mode; });
        form.querySelector("[data-trade-all]").hidden = !(state.side === "sell" && mode === "quantity");
        preview();
    }
    function defaultPrice() {
        var p = account().price;
        field("price").value = p ? typed(Number((state.bond ? p * 100 : p).toPrecision(8))) : "";
    }
    function body(isPreview) {
        var out = { side: state.side, mode: state.mode, symbol: state.symbol, preview: isPreview };
        ["quantity", "total", "price", "fees", "ts"].forEach(function (k) { out[k] = field(k).value.replace(/\s/g, ""); });
        return out;
    }
    async function send(isPreview) {
        var res = await fetch("/api/wealth/accounts/" + encodeURIComponent(account().id) + "/trade", {
            method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body(isPreview)),
        });
        var data = {};
        try { data = await res.json(); } catch (e) { data = {}; }
        if (!res.ok) throw new Error(data.detail || ("HTTP " + res.status));
        return data;
    }
    function complete() { return field(state.mode === "quantity" ? "quantity" : "price").value.trim() && field("total").value.trim() && field("ts").value; }

    function preview() {
        window.clearTimeout(timer);
        var mine = ++asked;              // une réponse tardive ne remplace pas une saisie plus récente
        fail("");
        if (!complete()) { recap.hidden = true; return; }
        timer = window.setTimeout(async function () {
            try {
                var d = await send(true);
                if (mine !== asked) return;
                var values = {
                    quantity: number(d.quantity, 6), held_after: number(d.held_after, 6), net: euros(d.net), cash_after: euros(d.cash_after),
                    unit_price: state.bond ? number(d.unit_price * 100, 4) + " %" : number(d.unit_price, 4) + " €",
                };
                recap.querySelectorAll("[data-recap]").forEach(function (el) { el.textContent = values[el.getAttribute("data-recap")]; });
                recap.hidden = false;
            } catch (e) {
                if (mine !== asked) return;
                recap.hidden = true;
                fail(String(e.message || e));
            }
        }, 250);
    }

    function open(btn) {
        var row = btn.closest("[data-trade-symbol]");
        state.side = btn.getAttribute("data-trade");
        state.symbol = row.getAttribute("data-trade-symbol");
        state.bond = row.hasAttribute("data-trade-bond");
        state.accounts = JSON.parse(row.getAttribute("data-trade-accounts"));
        form.reset();
        var select = field("account_id");
        select.replaceChildren.apply(select, state.accounts.map(function (a) { return new Option(a.name, a.id); }));
        form.querySelector("[data-trade-account-row]").hidden = state.accounts.length < 2;
        var title = dialog.querySelector("#trade-title");
        title.textContent = title.getAttribute("data-" + state.side) + " · " + row.getAttribute("data-trade-name");
        submit.textContent = submit.getAttribute("data-" + state.side);
        var net = form.querySelector("[data-recap-net]");
        net.textContent = net.getAttribute("data-" + state.side);
        form.querySelectorAll("[data-trade-label]").forEach(function (el) {
            el.textContent = el.getAttribute(state.bond ? "data-bond" : "data-plain");
        });
        var now = new Date();
        field("ts").value = field("ts").max = new Date(now - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
        defaultPrice();
        submit.disabled = false;
        setMode("quantity");
        dialog.showModal();
        field("quantity").focus();
    }

    document.addEventListener("click", function (ev) {
        var btn = ev.target.closest && ev.target.closest("[data-trade]");
        if (btn) open(btn);
    });
    form.addEventListener("click", function (ev) {
        var mode = ev.target.closest("[data-trade-mode]");
        if (mode) setMode(mode.getAttribute("data-trade-mode"));
        if (ev.target.closest("[data-trade-all]")) { field("quantity").value = typed(account().quantity); preview(); field("total").focus(); }
    });
    form.addEventListener("input", function (ev) {
        if (ev.target.name === "account_id") defaultPrice();
        preview();
    });
    form.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        window.clearTimeout(timer);
        asked++;
        submit.disabled = true;          // un double clic n'enregistre pas deux fois
        try {
            if (!(await confirmDuplicate((await send(true)).duplicates))) { submit.disabled = false; return; }
            await send(false);
            window.location.reload();
        } catch (e) {
            submit.disabled = false;
            fail(String(e.message || e));
        }
    });
})();
