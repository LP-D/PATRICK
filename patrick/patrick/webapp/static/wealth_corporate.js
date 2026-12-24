/* IM30 : opérations sur titres (page d'un compte). Aucun calcul ici : le serveur (wealth/corporate.py) rend l'effet (`preview: true`, rien
   n'est écrit) puis enregistre la même saisie. */
(function () {
    "use strict";

    var form = document.querySelector("form[data-corporate]");
    if (!form) return;
    var texts = JSON.parse(document.getElementById("wealth-i18n").textContent);
    var shown = form.querySelector("[data-corporate-preview]"), error = form.querySelector("[data-corporate-error]");
    var submit = form.querySelector("[type=submit]"), locale = document.documentElement.lang === "en" ? "en-GB" : "fr-FR";
    var timer = null, asked = 0;

    function number(v) { return new Intl.NumberFormat(locale, { maximumFractionDigits: 6 }).format(v); }
    function euros(v) { return new Intl.NumberFormat(locale, { style: "currency", currency: "EUR" }).format(v); }
    function fill(text, values) { return text.replace(/\{(\w+)\}/g, function (m, k) { return values[k] === undefined ? m : values[k]; }); }
    function fail(text) { error.textContent = text || ""; error.hidden = !text; }
    function visible(name) { return !form.elements[name].closest("label").hidden; }

    function syncFields() {
        var kind = form.elements.kind.value;
        form.querySelectorAll("label[data-for]").forEach(function (label) {
            var on = label.getAttribute("data-for").split(" ").indexOf(kind) !== -1;
            label.hidden = !on;
            label.querySelector("input").required = on && label.querySelector("input").name !== "cash_per_share";
        });
    }
    function body(isPreview) {
        var out = { preview: isPreview };
        ["kind", "ts", "symbol", "new_symbol", "ratio", "cost_share", "cash_per_share", "note"].forEach(function (k) {
            if (visible(k)) out[k] = form.elements[k].value.trim();
        });
        if (out.cost_share) out.cost_share = Number(out.cost_share.replace(/\s/g, "").replace(",", ".")) / 100;       // saisi en pour cent
        return out;
    }
    async function send(isPreview) {
        var res = await fetch(form.getAttribute("data-corporate"), { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body(isPreview)) });
        var data = {};
        try { data = await res.json(); } catch (e) { data = {}; }
        if (!res.ok) throw new Error(data.detail || ("HTTP " + res.status));
        return data;
    }
    function lines(positions) {
        return positions.map(function (p) { return fill(texts.wj_ca_line, { q: number(p.quantity), s: p.symbol, c: euros(p.cost) }); }).join(" + ") || "0";
    }
    function preview() {
        window.clearTimeout(timer);
        var mine = ++asked;                  // une réponse tardive ne remplace pas une saisie plus récente
        fail("");
        shown.textContent = "";
        if (!form.checkValidity()) return;
        timer = window.setTimeout(async function () {
            try {
                var d = await send(true);
                if (mine !== asked) return;
                shown.textContent = [fill(texts.wj_ca_preview, { b: lines(d.before), a: lines(d.after) }),
                                     d.cash ? fill(texts.wj_ca_cash, { c: euros(d.cash) }) : ""].concat(d.warnings).filter(Boolean).join(" ");
            } catch (e) { if (mine === asked) fail(String(e.message || e)); }
        }, 300);
    }

    form.addEventListener("input", function (ev) { if (ev.target.name === "kind") syncFields(); preview(); });
    form.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        window.clearTimeout(timer);
        asked++;
        submit.disabled = true;              // un double clic n'enregistre pas deux fois
        try { await send(false); window.location.reload(); }
        catch (e) { submit.disabled = false; fail(String(e.message || e)); }
    });
    syncFields();
})();
