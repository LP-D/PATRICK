/* Page /news : bouton « Actualiser » (collecte en arrière-plan, suivie par `watch.js`) et étude d'événement au clic. */
(function () {
    "use strict";
    var I = window.I18N || {};
    var watching = null;

    // `?lang=` dans l'adresse de la page (sans cookie de langue) vaut aussi pour ce qu'elle demande ensuite, comme dans lazy.js.
    function inLang(url) {
        var lang = new URLSearchParams(window.location.search).get("lang");
        return lang && url.indexOf("lang=") === -1 ? url + (url.indexOf("?") === -1 ? "?" : "&") + "lang=" + encodeURIComponent(lang) : url;
    }

    function fmt(template, values) { return window.PatrickKit.fill(template, values, ""); }

    function status(text) {
        var el = document.getElementById("news-status");
        if (el) el.textContent = text;
    }

    function finish(s, btn) {
        watching = null;
        btn.disabled = false;
        if (s.error) { status(fmt(I.news_refresh_failed, { e: s.error })); return; }
        var r = s.result || {};
        var msg = fmt(I.news_refresh_done, { added: r.added || 0, scored: r.scored || 0 });
        if (r.errors && r.errors.length) msg += " " + fmt(I.news_refresh_errors, { names: r.errors.map(function (e) { return e[0]; }).join(", ") });
        status(msg);
        if (r.added) setTimeout(function () { window.location.reload(); }, 1200);
    }

    function poll(btn) {
        if (watching) return;
        watching = window.PatrickWatch.start({
            url: btn.dataset.statusUrl, every: 1500,
            read: function (s) { if (s.running) return true; finish(s, btn); return false; },
            miss: function (n, max) { status(fmt(I.watch_retry, { n: n, max: max })); },
            back: function () { status(I.news_refreshing || ""); },
            lost: function () { watching = null; btn.disabled = false; status(I.watch_lost || ""); }
        });
    }

    /* Suite du fil : le serveur rend la page suivante du même tableau ; ses lignes rejoignent le tableau affiché. */
    function loadMore(btn) {
        var card = btn.closest(".lazy-block") || btn.closest("section");
        var body = card.querySelector("tbody");
        var say = card.querySelector("[data-news-more-status]");
        btn.disabled = true;
        fetch(inLang(btn.dataset.newsMore), { credentials: "same-origin" }).then(function (r) {
            if (!r.ok) throw new Error(r.status);
            return r.text();
        }).then(function (html) {
            var next = new DOMParser().parseFromString(html, "text/html");
            var rows = Array.prototype.slice.call(next.querySelectorAll("tbody tr"));
            rows.forEach(function (row) { body.appendChild(document.adoptNode(row)); });
            var more = next.querySelector("[data-news-more]");
            if (more) { btn.dataset.newsMore = more.dataset.newsMore; btn.disabled = false; } else { btn.remove(); }
            say.textContent = fmt(I.news_feed_more_done, { n: rows.length });
            // table_tools.js : le tri choisi ne vaut plus pour les lignes ajoutées, et le filtre recompte
            Array.prototype.forEach.call(card.querySelectorAll("th[aria-sort]"), function (th) { th.removeAttribute("aria-sort"); });
            var filter = card.querySelector(".table-tools input");
            if (filter) filter.dispatchEvent(new Event("input"));
            if (rows.length) { rows[0].tabIndex = -1; rows[0].focus({ preventScroll: true }); }
            document.dispatchEvent(new CustomEvent("patrick:content", { detail: body }));
        }).catch(function () { btn.disabled = false; say.textContent = I.news_feed_more_failed || ""; say.classList.remove("visually-hidden"); });
    }

    /* Fragment demandé au clic, placé dans `host` ; `btn` reste grisé pendant le calcul. */
    function load(url, host, btn) {
        btn.disabled = true;
        fetch(inLang(url), { credentials: "same-origin" }).then(function (r) {
            if (!r.ok) throw new Error(r.status);
            return r.text();
        }).then(function (html) {
            host.innerHTML = html;
            document.dispatchEvent(new CustomEvent("patrick:content", { detail: host }));
        }).catch(function () { host.textContent = I.news_load_failed || ""; }).then(function () { btn.disabled = false; });
    }

    document.addEventListener("submit", function (event) {
        var form = event.target;
        if (!form.dataset || !form.dataset.newsCompare) return;
        event.preventDefault();
        load(form.dataset.newsCompare + "?doc=" + encodeURIComponent(form.elements.doc.value),
            form.parentNode.querySelector("[data-news-compare-result]"), form.querySelector("[type=submit]"));
    });

    document.addEventListener("click", function (event) {
        var more = event.target.closest && event.target.closest("[data-news-more]");
        if (more && !more.disabled) { loadMore(more); return; }
        var lazy = event.target.closest && event.target.closest("[data-news-load]");
        if (lazy && !lazy.disabled) { load(lazy.dataset.newsLoad, lazy.parentNode.nextElementSibling, lazy); return; }
        var refresh = event.target.closest && event.target.closest("#news-refresh");
        if (refresh && !refresh.disabled) {
            refresh.disabled = true;
            status(I.news_refreshing || "");
            fetch(refresh.dataset.url, { method: "POST", credentials: "same-origin" }).then(function (r) {
                if (!r.ok) throw new Error("HTTP " + r.status);
                poll(refresh);
            }).catch(function (e) { refresh.disabled = false; status(fmt(I.news_refresh_failed, { e: e.message })); });
            return;
        }
        var study = event.target.closest && event.target.closest("#news-es-run");
        if (study && !study.disabled) {
            load(study.dataset.url, document.getElementById("news-es"), study);
        }
    });
})();
