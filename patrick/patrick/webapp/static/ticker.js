/* Bandeau des plus fortes variations (5 jours), au-dessus de la barre du haut sur la Synthèse, les classes d'actifs et les pages de
   lancement (`base_v2.html`). Immobile : les premières variations se lisent d'un coup d'œil, la suite se fait défiler de côté.
   Données : `/api/movers` (calculées côté serveur toutes les 30 min). Le gabarit pose la liste ; ce script ne la reconstruit que si le
   classement a changé, pour ne pas ramener au début quelqu'un qui la parcourt.

   Un clic sur un symbole : sur /ml, /dl et /rl il AJOUTE la cible à la sélection en cours (on compose un lot depuis le bandeau) ;
   ailleurs le lien ouvre la fiche de la cible. */
(function () {
    "use strict";
    var bar = document.getElementById("market-ticker");
    if (!bar) return;
    var viewport = bar.querySelector(".ticker-viewport");
    var track = document.getElementById("ticker-track");

    var I18N = window.I18N || {};
    function tr(key, fallback) { return I18N[key] || fallback || key; }
    function fmtStr(str, params) {
        return str.replace(/\{(\w+)\}/g, function (m, k) { return params[k] !== undefined ? params[k] : m; });
    }

    var REFRESH_MS = 5 * 60 * 1000;
    var RETRY_MS = 30 * 1000;       // le classement peut ne pas être encore calculé au démarrage du serveur
    var signature = null;

    function itemFor(row, sign) {
        var li = document.createElement("li");
        var a = document.createElement("a");
        a.className = "ticker-item movers-pick";
        a.href = "/targets/" + encodeURIComponent(row.symbol);
        a.dataset.symbol = row.symbol;
        a.title = row.symbol;
        var sym = document.createElement("span");
        sym.className = "ticker-sym";
        sym.textContent = (window.PatrickNames ? window.PatrickNames.label(row.symbol) : row.symbol);
        var pct = document.createElement("span");
        pct.className = "ticker-pct " + (sign > 0 ? "movers-up" : "movers-down");
        var value = Number(row.pct);
        var lang = document.documentElement.lang || "fr";
        pct.textContent = (sign > 0 ? "▲ +" : "▼ ") + value.toLocaleString(lang, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + (lang === "en" ? "%" : "\u00a0%");
        a.append(sym, pct);
        li.appendChild(a);
        return li;
    }

    function fill(data) {
        var ul = document.createElement("ul");
        ul.className = "ticker-group";
        (data.gainers || []).forEach(function (r) { ul.appendChild(itemFor(r, 1)); });
        (data.losers || []).forEach(function (r) { ul.appendChild(itemFor(r, -1)); });
        track.replaceChildren(ul);
    }

    function apply(data) {
        var has = (data.gainers && data.gainers.length) || (data.losers && data.losers.length);
        bar.hidden = !has;
        if (!has) return false;
        viewport.title = data.updated_at ? fmtStr(tr("movers_updated_at", "Updated at {time}"), { time: data.updated_at }) : "";
        var next = (data.gainers || []).concat(data.losers || []).map(function (r) { return r.symbol + ":" + r.pct; }).join("|");
        if (next !== signature) {
            signature = next;
            fill(data);
        }
        return true;
    }

    function refresh() {
        fetch("/api/movers").then(function (r) { return r.json(); }).then(function (data) {
            setTimeout(refresh, apply(data) ? REFRESH_MS : RETRY_MS);
        }).catch(function () { setTimeout(refresh, RETRY_MS); });
    }

    // Clic : sur une page de lancement, ajouter la cible à la sélection (additif, jamais un remplacement) ; sinon le lien fait son travail.
    bar.addEventListener("click", function (ev) {
        var link = ev.target.closest ? ev.target.closest(".ticker-item") : null;
        if (!link) return;
        var select = document.getElementById("target_symbols") || document.getElementById("rl-targets");
        if (!select) return;
        var symbol = link.dataset.symbol;
        var option = Array.prototype.find.call(select.options, function (o) { return o.value === symbol; });
        if (!option || option.disabled) return;
        ev.preventDefault();
        option.selected = true;
        // `change` : recharge l'aperçu de marché, le récapitulatif et l'aperçu du nom ; poser `.selected` seul ne prévient personne.
        select.dispatchEvent(new Event("change", { bubbles: true }));
        select.focus({ preventScroll: false });
    });

    // Le gabarit pose déjà la liste (premier affichage sans attente) ; l'API la tient à jour.
    refresh();
})();
