/* État de la page Exploration, sans DOM (testé sous Node) : adresse de la page <-> réglages, et historique des explorations.
   Un état = { symbols, years | start, end, freq, transform, tab, a, b, params }. `years` garde une période relative (« 5 ans » reste 5 ans
   quand on rouvre l'exploration un mois plus tard) ; `start` n'est lu que si `years` vaut null. `params` ne contient que les réglages
   d'onglet qui s'écartent de leur valeur par défaut. Exposé : `window.PatrickExplorationState`. */
(function (root) {
    "use strict";
    var MAX_RECENT = 40, MAX_FAVOURITES = 100, BUILDING_MS = 90000;
    var FREQS = ["D", "W", "M"], TRANSFORMS = ["auto", "log", "simple", "diff"], YEARS = [0, 1, 3, 5, 10];
    var ISO = /^\d{4}-\d{2}-\d{2}$/;

    function normal(raw) {
        raw = raw || {};
        var seen = {}, params = {};
        var symbols = (Array.isArray(raw.symbols) ? raw.symbols : []).filter(function (s) {
            if (typeof s !== "string" || !s || seen["$" + s]) return false;
            return (seen["$" + s] = true);
        });
        Object.keys(raw.params && typeof raw.params === "object" ? raw.params : {}).sort().forEach(function (k) {
            if (/^[a-z][a-z0-9-]*$/.test(k)) params[k] = String(raw.params[k]);
        });
        var start = ISO.test(raw.start || "") ? raw.start : "";
        var years = YEARS.indexOf(raw.years) >= 0 ? raw.years : (start ? null : 5);
        return { symbols: symbols, years: years, start: years === null ? start : "", end: ISO.test(raw.end || "") ? raw.end : "",
            freq: FREQS.indexOf(raw.freq) >= 0 ? raw.freq : "D", transform: TRANSFORMS.indexOf(raw.transform) >= 0 ? raw.transform : "auto",
            tab: typeof raw.tab === "string" && /^[a-z]+$/.test(raw.tab) ? raw.tab : "overview",
            a: typeof raw.a === "string" ? raw.a : "", b: typeof raw.b === "string" ? raw.b : "", params: params };
    }

    // ------------------------------------------------------------------ adresse
    function toQuery(state) {
        var s = normal(state), q = new URLSearchParams();
        if (s.symbols.length) q.set("symbols", s.symbols.join(","));
        if (s.years === null) q.set("start", s.start); else if (s.years !== 5) q.set("years", s.years);
        if (s.end) q.set("end", s.end);
        if (s.freq !== "D") q.set("freq", s.freq);
        if (s.transform !== "auto") q.set("transform", s.transform);
        if (s.tab !== "overview") q.set("tab", s.tab);
        if (s.a) q.set("a", s.a);
        if (s.b) q.set("b", s.b);
        Object.keys(s.params).forEach(function (k) { q.set("p." + k, s.params[k]); });
        return q.toString();
    }
    function fromQuery(search) {
        var q = new URLSearchParams(search || ""), params = {};
        q.forEach(function (v, k) { if (k.indexOf("p.") === 0) params[k.slice(2)] = v; });
        return normal({ symbols: (q.get("symbols") || "").split(","), years: q.has("years") ? Number(q.get("years")) : undefined, start: q.get("start") || "",
            end: q.get("end") || "", freq: q.get("freq"), transform: q.get("transform"), tab: q.get("tab"), a: q.get("a") || "", b: q.get("b") || "", params: params });
    }

    // Date de début d'une période relative, en date locale (`toISOString` rendait la veille après minuit).
    function startDate(years, now) {
        if (!years) return "";
        var d = new Date(now);
        d.setFullYear(d.getFullYear() - years);
        function two(n) { return (n < 10 ? "0" : "") + n; }
        return d.getFullYear() + "-" + two(d.getMonth() + 1) + "-" + two(d.getDate());
    }

    // ------------------------------------------------------------------ historique
    // Même sélection (dans n'importe quel ordre), même période, même fréquence = la même exploration : changer d'onglet ne la dédouble pas.
    function key(state) {
        var s = normal(state);
        return [s.symbols.slice().sort().join(","), s.years === null ? s.start : "y" + s.years, s.end, s.freq, s.transform].join("|");
    }
    function contains(big, small) { return big.length > small.length && small.every(function (s) { return big.indexOf(s) >= 0; }); }

    function trim(list) {
        var recent = 0, fav = 0;
        return list.filter(function (e) { return e.fav ? ++fav <= MAX_FAVOURITES : ++recent <= MAX_RECENT; });
    }
    // Ajoute ou remet en tête. Une sélection en cours de construction (un actif ajouté ou retiré dans la minute et demie) remplace l'étape
    // précédente : cocher six actifs un par un laisse une ligne, pas six. Un favori n'est jamais remplacé.
    function record(list, state, summary, now) {
        var s = normal(state), k = key(s), old = list.filter(function (e) { return key(e.state) === k; })[0];
        if (!s.symbols.length) return list;
        var rest = list.filter(function (e) { return e !== old; }), top = rest[0];
        if (!old && top && !top.fav && !top.name && now - top.t < BUILDING_MS
                && (contains(s.symbols, top.state.symbols) || contains(top.state.symbols, s.symbols))) rest = rest.slice(1);
        return trim([{ id: old ? old.id : now.toString(36) + Math.random().toString(36).slice(2, 6), t: now, fav: old ? old.fav : false,
            name: old ? old.name : "", state: s, summary: summary || (old && old.summary) || null }].concat(rest));
    }
    function patch(list, id, change) {
        return list.map(function (e) {
            if (e.id !== id) return e;
            var out = {};
            Object.keys(e).forEach(function (k) { out[k] = e[k]; });
            Object.keys(change).forEach(function (k) { out[k] = change[k]; });
            return out;
        });
    }
    function remove(list, id) { return list.filter(function (e) { return e.id !== id; }); }
    function clearRecent(list) { return list.filter(function (e) { return e.fav; }); }
    // Contenu relu du navigateur : une ligne abîmée est ignorée, jamais une page cassée.
    function sane(raw) {
        if (!Array.isArray(raw)) return [];
        return trim(raw.filter(function (e) { return e && typeof e.id === "string" && e.state && Array.isArray(e.state.symbols) && e.state.symbols.length; })
            .map(function (e) {
                return { id: e.id, t: Number(e.t) || 0, fav: e.fav === true, name: typeof e.name === "string" ? e.name : "", state: normal(e.state),
                    summary: e.summary && typeof e.summary === "object" ? e.summary : null };
            }));
    }

    var api = { normal: normal, toQuery: toQuery, fromQuery: fromQuery, startDate: startDate, key: key, record: record, patch: patch, remove: remove,
        clearRecent: clearRecent, sane: sane, MAX_RECENT: MAX_RECENT };
    if (typeof module !== "undefined" && module.exports) module.exports = api;
    root.PatrickExplorationState = api;
})(typeof window !== "undefined" ? window : globalThis);
