/* Petites fonctions communes des scripts de page (PR5, docs/design/suivi-et-vitesse-ressentie.md). Exposé : `window.PatrickKit`, ou `require` sous Node.
   Ne sont réunies ici que des fonctions qui faisaient déjà la même chose. Restent à part, parce qu'elles diffèrent vraiment : `h` de
   `charts.js` (écrit `false` et `null` dans l'attribut), `num` de `simulate.js` (toujours en français), les pourcentages au format `Intl`
   (`home_board.js`, `market_state.js`, `wealth.js`, `asset_stats.js`) et `T` d'`analysis_kit.js` (garde `{clé}` pour une valeur nulle). */
(function (root) {
    "use strict";
    var ENTITIES = { "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;", "`": "&#96;" };

    // Texte sans danger dans du HTML ou du SVG, valeur d'attribut comprise (guillemets simples, doubles ou inversés). Rien pour null.
    function esc(text) {
        return text === null || text === undefined ? "" : String(text).replace(/[&<>"'`]/g, function (c) { return ENTITIES[c]; });
    }

    // Remplit les `{clé}` d'un texte traduit, accordé par `plural.js`. Clé sans valeur : laissée telle quelle, ou remplacée par `missing`.
    function fill(text, values, missing) {
        return root.PatrickPlural(String(text || ""), values).replace(/\{(\w+)\}/g, function (all, k) {
            return values && values[k] !== undefined ? values[k] : (missing === undefined ? all : missing);
        });
    }

    function known(v) { return v !== null && v !== undefined && isFinite(v); }
    // Nombre dans la langue de la page, avec un nombre fixe de décimales (2) ; « — » pour ce qui n'est pas un nombre fini.
    function num(v, digits) {
        if (!known(v)) return "—";
        var d = digits === undefined ? 2 : digits, lang = (root.document && root.document.documentElement.lang) || "fr";
        return Number(v).toLocaleString(lang, { minimumFractionDigits: d, maximumFractionDigits: d });
    }
    // Fraction en pourcentage (1 décimale).
    function pct(v, digits) { return known(v) ? num(v * 100, digits === undefined ? 1 : digits) + " %" : "—"; }

    // Élément HTML. `text` et les enfants texte passent par le DOM : jamais interprétés comme du HTML.
    function h(tag, attrs, children) {
        var el = root.document.createElement(tag);
        Object.keys(attrs || {}).forEach(function (k) {
            var v = attrs[k];
            if (v === null || v === undefined || v === false) return;
            if (k === "text") el.textContent = v;
            else if (k === "class") el.className = v;
            else if (k.slice(0, 2) === "on" && typeof v === "function") el.addEventListener(k.slice(2), v);
            else if (k === "style" && typeof v === "object") Object.keys(v).forEach(function (p) { el.style.setProperty(p, v[p]); });
            else el.setAttribute(k, v === true ? "" : v);
        });
        [].concat(children === undefined ? [] : children).forEach(function (c) {
            if (c === null || c === undefined || c === false) return;
            el.appendChild(typeof c === "string" || typeof c === "number" ? root.document.createTextNode(String(c)) : c);
        });
        return el;
    }

    // Scripts chargés à la demande (PE5), lancés dans l'ordre donné, une fois chacun. Un échec peut être retenté.
    var loading = {};
    function load(urls) {
        return Promise.all(urls.map(function (url) {
            if (loading[url]) return loading[url];
            var placed = Array.prototype.some.call(root.document.scripts, function (s) { return s.getAttribute("src") === url; });
            loading[url] = placed ? Promise.resolve() : new Promise(function (resolve, reject) {
                var s = root.document.createElement("script");
                s.src = url;
                s.async = false;
                s.onload = function () { resolve(); };
                s.onerror = function () { delete loading[url]; s.remove(); reject(new Error(url)); };
                root.document.head.appendChild(s);
            });
            return loading[url];
        }));
    }

    /* Une seule demande utile à la fois (IV12). `var une = latest();` puis `une(function (signal) { return fetch(url, { signal: signal })… })` : la
       nouvelle demande interrompt la précédente, dont ni la réponse ni l'erreur n'arrivent plus. `wait` : millisecondes d'attente avant de
       partir, pour une saisie au clavier (une seule demande pour un mot tapé d'un trait). */
    function latest() {
        var current = null, timer = null;
        return function (job, wait) {
            if (current) current.abort();
            root.clearTimeout(timer);
            var mine = current = new root.AbortController();
            return new Promise(function (resolve, reject) {
                function go() {
                    job(mine.signal).then(function (v) { if (current === mine) resolve(v); }, function (e) { if (current === mine) reject(e); });
                }
                if (wait) timer = root.setTimeout(go, wait); else go();
            });
        };
    }

    var kit = { esc: esc, fill: fill, num: num, pct: pct, h: h, load: load, latest: latest };
    if (typeof module !== "undefined" && module.exports) module.exports = kit;
    root.PatrickKit = kit;
})(typeof window !== "undefined" ? window : globalThis);
