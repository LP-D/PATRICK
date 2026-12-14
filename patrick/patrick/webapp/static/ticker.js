/* Bandeau des plus fortes variations (5 jours), au-dessus de la barre du haut sur la Synthèse, les classes d'actifs et les pages de
   lancement (`base_v2.html`). Il défile en boucle de droite à gauche, comme un panneau de Bourse, et s'arrête sous la souris ou au clavier.
   Données : `/api/movers` (calculées côté serveur toutes les 30 min). Le gabarit pose la liste ; ce script la répète pour une boucle sans
   coupure, règle la durée sur la largeur réelle (vitesse constante) et ne reconstruit la liste que si le classement a changé.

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

    var SPEED_PX_S = 45;            // vitesse de défilement (px par seconde) : lisible, sans fatigue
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
        loop(ul);
    }

    // La piste glisse de la moitié de sa largeur, puis recommence : il faut deux moitiés identiques, chacune au moins aussi large que
    // l'écran (sinon un vide passerait). Seule la première liste est lue et atteignable au clavier, les autres sont des copies visuelles.
    function loop(list) {
        track.replaceChildren(list);
        var width = list.getBoundingClientRect().width;
        if (!width) return;
        var half = Math.max(1, Math.ceil(viewport.clientWidth / width));
        for (var i = 1; i < 2 * half; i++) {
            var copy = list.cloneNode(true);
            copy.setAttribute("aria-hidden", "true");
            Array.prototype.forEach.call(copy.querySelectorAll("a"), function (a) { a.tabIndex = -1; });
            track.appendChild(copy);
        }
        var duration = half * width / SPEED_PX_S;
        bar.style.setProperty("--ticker-duration", duration.toFixed(2) + "s");
        // Calé sur l'horloge : d'une page à l'autre, le bandeau reprend là où il en était au lieu de repartir du début.
        bar.style.setProperty("--ticker-delay", "-" + (Date.now() / 1000 % duration).toFixed(2) + "s");
        bar.dataset.looping = "true";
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

    // Au clavier, le lien visé peut être hors du champ : la piste, arrêtée par le focus, se cale pour l'amener au bord gauche. Jamais à la
    // souris : le lien se déroberait sous le pointeur au milieu du clic.
    bar.addEventListener("focusin", function (event) {
        if (!event.target.matches(":focus-visible")) return;
        var anim = track.getAnimations ? track.getAnimations()[0] : null;
        if (!anim) { event.target.scrollIntoView({ block: "nearest", inline: "nearest" }); return; }      // mouvement réduit : liste immobile
        viewport.scrollLeft = 0;
        var box = viewport.getBoundingClientRect(), link = event.target.getBoundingClientRect();
        if (link.left >= box.left && link.right <= box.right) return;
        var offset = link.left - track.getBoundingClientRect().left;
        var timing = anim.effect.getComputedTiming();
        anim.currentTime = timing.delay + timing.duration + offset / SPEED_PX_S * 1000;     // un tour de plus : un temps négatif serait ignoré
    });

    // Écran élargi (fenêtre agrandie, rotation) : une moitié doit toujours couvrir toute la largeur.
    var seenWidth = viewport.clientWidth;
    window.addEventListener("resize", function () {
        if (viewport.clientWidth === seenWidth) return;
        seenWidth = viewport.clientWidth;
        if (track.firstElementChild && !bar.hidden) loop(track.firstElementChild);
    });

    // Le gabarit pose déjà la liste : elle défile tout de suite ; l'API la tient à jour.
    if (!bar.hidden && track.firstElementChild) loop(track.firstElementChild);
    refresh();
})();
