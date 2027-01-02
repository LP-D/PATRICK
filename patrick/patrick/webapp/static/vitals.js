/* Vitesse ressentie, mesurée dans ce navigateur (PE10, docs/design/suivi-et-vitesse-ressentie.md) : à chaque ouverture de page, temps jusqu'au plus gros élément affiché (LCP),
   pire réaction à un clic ou à une touche, et temps passé côté serveur. Gardé dans le stockage local, par version de PATRICK : RIEN n'est
   envoyé, ni au serveur ni ailleurs. L'adresse est réduite à sa rubrique (`/targets/…`) : ni symbole, ni numéro, ni paramètre.
   Lu par `diagnostics.js` (`window.PatrickVitals.summary()`) et par `reglages.js` (pages jamais ouvertes, `never()`). */
(function (root) {
    "use strict";
    var KEY = "patrick-vitals", KEEP = 40, VERSIONS = 4;

    function pageName(path) {
        var parts = String(path || "/").split("/").filter(Boolean);
        return "/" + (parts[0] || "") + (parts.length > 1 ? "/…" : "");
    }
    function quantile(values, q) {
        var v = values.slice().sort(function (a, b) { return a - b; });
        return v.length ? v[Math.min(v.length - 1, Math.ceil(q * v.length) - 1)] : null;
    }
    // Ajoute une ouverture : les 40 dernières de chaque page, pour les 4 dernières versions.
    function add(store, version, page, visit) {
        var list = (store && Array.isArray(store.versions) ? store.versions : []).filter(function (v) { return v.id !== version; });
        var mine = (store && Array.isArray(store.versions) ? store.versions : []).filter(function (v) { return v.id === version; })[0] || { id: version, pages: {} };
        mine.pages[page] = (mine.pages[page] || []).concat([visit]).slice(-KEEP);
        return { versions: [mine].concat(list).slice(0, VERSIONS) };
    }
    // Une ligne par version et par page : nombre d'ouvertures, médiane et 75e centile (la valeur que 3 ouvertures sur 4 ne dépassent pas).
    function summary(store) {
        var out = [];
        ((store && store.versions) || []).forEach(function (v) {
            Object.keys(v.pages).sort().forEach(function (page) {
                var visits = v.pages[page];
                function of(k) { return visits.map(function (x) { return x[k]; }).filter(function (x) { return typeof x === "number"; }); }
                out.push({ version: v.id, page: page, n: visits.length, lcp50: quantile(of("lcp"), 0.5), lcp75: quantile(of("lcp"), 0.75),
                           react75: quantile(of("react"), 0.75), server50: quantile(of("server"), 0.5) });
            });
        });
        return out;
    }
    // IV9 : pages ouvertes au moins une fois dans ce navigateur, toutes versions confondues (les temps ci-dessus n'en gardent que quatre).
    // `page` : l'adresse donnée par le serveur pour une page sans paramètre, rien sinon. Ni symbole, ni numéro de run.
    var OPENED = "patrick-pages-opened";
    function opened(store, page, now) {
        var s = store && store.pages ? store : { since: now, pages: {} };
        if (page) s.pages[page] = (s.pages[page] || 0) + 1;
        return s;
    }
    function neverOpened(store, known) { return known.filter(function (path) { return !(store && store.pages && store.pages[path]); }); }
    function readOpened() { try { return JSON.parse(root.localStorage.getItem(OPENED) || "null"); } catch (e) { return null; } }
    function read() { try { return JSON.parse(root.localStorage.getItem(KEY) || "null"); } catch (e) { return null; } }

    var api = { pageName: pageName, add: add, summary: summary, opened: opened, neverOpened: neverOpened };
    if (typeof module === "object" && module.exports) { module.exports = api; return; }
    root.PatrickVitals = { summary: function () { return summary(read()); },
        never: function (known) { var s = readOpened(); return { since: s && s.since, pages: neverOpened(s, known) }; },
        clear: function () { try { root.localStorage.removeItem(KEY); } catch (e) { /* stockage bloqué */ } } };

    var doc = root.document, version = doc.currentScript && doc.currentScript.dataset.version;
    if (version && !doc.documentElement.hasAttribute("data-embed")) {
        try { root.localStorage.setItem(OPENED, JSON.stringify(opened(readOpened(), doc.currentScript.dataset.page, Date.now()))); } catch (e) { /* stockage plein ou bloqué */ }
    }
    // Page ouverte dans un onglet caché ou dans un volet : son temps d'affichage ne veut rien dire.
    if (!version || doc.hidden || doc.documentElement.hasAttribute("data-embed") || !root.PerformanceObserver) return;
    var visit = {}, saved = false;
    function watch(type, each, extra) {
        try { new root.PerformanceObserver(function (l) { l.getEntries().forEach(each); }).observe(Object.assign({ type: type, buffered: true }, extra)); } catch (e) { /* mesure inconnue de ce navigateur */ }
    }
    watch("largest-contentful-paint", function (e) { visit.lcp = Math.round(e.startTime); });
    watch("event", function (e) { if (e.interactionId) visit.react = Math.max(visit.react || 0, Math.round(e.duration)); }, { durationThreshold: 16 });
    function save() {
        if (saved || !doc.hidden) return;
        saved = true;
        var nav = root.performance.getEntriesByType("navigation")[0];
        ((nav && nav.serverTiming) || []).forEach(function (s) { if (s.name === "total") visit.server = Math.round(s.duration); });
        if (visit.lcp === undefined) return;
        try { root.localStorage.setItem(KEY, JSON.stringify(add(read(), version, pageName(root.location.pathname), visit))); } catch (e) { /* stockage plein ou bloqué */ }
    }
    doc.addEventListener("visibilitychange", save);          // aussi émis quand on quitte la page
})(typeof window !== "undefined" ? window : globalThis);
