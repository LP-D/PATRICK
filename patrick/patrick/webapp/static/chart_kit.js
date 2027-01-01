/* Moteur de graphiques commun : courbes (axe du temps ou axe d'indices) et barres, sur toile HiDPI, sans dépendance. Exposé :
   `window.PatrickPlot.create(hôte, options)` — utilisé par l'aperçu de cible, les statistiques par actif, la dérive des phases, le
   fonds, le patrimoine et, via `PatrickCharts.lineChart/barChart`, les pages Exploration et Reinforcement learning.

   Interactions (toutes équivalentes au clavier et au tactile) :
     - glisser sur la zone de tracé : sélection rectangulaire puis zoom sur cette période ;
     - Maj + glisser, glissement d'un doigt (tactile) ou ← → : déplacer la fenêtre zoomée ;
     - Ctrl/⌘ + molette (ou pincement du pavé tactile), pincement à deux doigts, + / − : zoom centré sur le curseur ;
     - double-clic, Échap, Origine ou le bouton « Tout » : retour à la vue initiale ;
     - clic, appui du doigt ou Entrée : épingler la bulle ; un second point donne la mesure entre les deux (variation, durée, rendement
       annualisé) ; un troisième ou Échap efface. Au clavier, ← → (Maj + ← → une fois zoomé) déplacent le point lu.
   L'axe vertical est recalculé sur les points VISIBLES à chaque zoom ; la molette seule défile toujours la page.
   Les couleurs viennent des jetons CSS au moment du tracé (thème clair/sombre : redessin sur `patrick:themechange`). */
(function (root) {
    "use strict";

    var DAY = 86400000;
    // Rendu « finance » (défaut des courbes) : axe des valeurs à droite, grille horizontale en pointillés, aire dégradée sous une courbe seule,
    // étiquette du dernier point, réticule à pastilles. `trend` colore la courbe en vert / rouge selon la variation de la fenêtre ;
    // `quote` ajoute l'en-tête de cotation (valeur, variation) ; `ohlc` + `candles` : bougies ; `volume` : barres sous la courbe.
    var DEFAULTS = { type: "line", height: 240, zoomable: true, markers: "auto", legend: "auto", compact: false, connectGaps: false, ranges: false,
                     finance: true, area: "auto", trend: false, baseline: false, quote: false, candles: false };
    var syncGroups = {};      // `options.sync` : nom de groupe -> graphiques qui partagent leur réticule
    var live = [];            // graphiques montés (redessinés au changement de thème, élagués une fois détachés du document)

    // ------------------------------------------------------------------ outils purs (testés sous Node)
    function lowerBound(a, v) {            // premier indice dont a[i] >= v (a croissant)
        var lo = 0, hi = a.length;
        while (lo < hi) { var m = (lo + hi) >> 1; if (a[m] < v) lo = m + 1; else hi = m; }
        return lo;
    }
    // Premier indice dont a[i] > v. Jamais `lowerBound(a, v + 1e-9)` : une date en millisecondes (1,8e12) absorbe un si petit écart et le
    // dernier point sortait de la fenêtre (étiquette de fin, en-tête de cotation et variation lisaient l'avant-dernière séance).
    function upperBound(a, v) {
        var lo = 0, hi = a.length;
        while (lo < hi) { var m = (lo + hi) >> 1; if (a[m] <= v) lo = m + 1; else hi = m; }
        return lo;
    }
    function nearestIndex(a, v) {
        var i = lowerBound(a, v);
        if (i <= 0) return 0;
        if (i >= a.length) return a.length - 1;
        return (v - a[i - 1] <= a[i] - v) ? i - 1 : i;
    }

    function niceTicks(lo, hi, n) {
        if (!(hi > lo)) { lo -= 1; hi += 1; }
        var span = hi - lo, base = Math.pow(10, Math.floor(Math.log10(span / n))), step = base;
        // plus petit pas « rond » (1, 2, 5 × 10^k) dont le NOMBRE DE GRADUATIONS visibles tient dans n (et non span/pas, qui en perdait une ou deux)
        [1, 2, 5, 10].some(function (m) {
            step = base * m;
            return Math.floor(hi / step + 1e-9) - Math.ceil(lo / step - 1e-9) + 1 <= n;
        });
        var out = [], start = Math.ceil(lo / step - 1e-9) * step;
        for (var v = start; v <= hi + step * 1e-9; v += step) out.push(Math.abs(v) < step * 1e-9 ? 0 : +v.toPrecision(12));
        out.step = step;
        return out;
    }
    function visibleMarkers(list, x0, x1) {   // repères verticaux dont x tombe dans la fenêtre visible
        return (list || []).filter(function (l) { return l && l.x >= x0 && l.x <= x1; });
    }
    function peersOf(groups, name, self) {    // les autres graphiques encore montés du groupe `name`
        return ((name && groups[name]) || []).filter(function (c) { return c !== self && !c.isStale(); });
    }

    function decimalsFor(step) { return step >= 1 ? 0 : Math.min(8, Math.max(0, -Math.floor(Math.log10(step) + 1e-9))); }

    function parseDate(s) {                // « AAAA-MM-JJ », « AAAA-MM », « AAAA-MM-JJTHH:MM:SS » → ms UTC (NaN si illisible)
        if (typeof s === "number") return s;
        if (typeof s !== "string") return NaN;
        var m = /^(\d{4})-(\d{2})(?:-(\d{2}))?$/.exec(s);
        if (m) return Date.UTC(+m[1], +m[2] - 1, m[3] ? +m[3] : 1);
        return Date.parse(s);
    }

    var TIME_STEPS = [["d", 1], ["d", 2], ["d", 5], ["d", 7], ["d", 14], ["m", 1], ["m", 2], ["m", 3], ["m", 6], ["y", 1], ["y", 2], ["y", 5], ["y", 10], ["y", 20], ["y", 50]];
    function genTimeTicks(t0, t1, unit, n) {
        var out = [], d;
        if (unit === "d") {
            var span = n * DAY, off = n >= 7 ? 4 * DAY : 0;          // semaines alignées sur le lundi (1970-01-05)
            for (var t = Math.ceil((t0 - off) / span) * span + off; t <= t1; t += span) out.push(t);
        } else if (unit === "m") {
            d = new Date(t0);
            var mi = d.getUTCFullYear() * 12 + d.getUTCMonth();
            mi = Math.ceil(mi / n) * n;
            for (;; mi += n) { var tm = Date.UTC(Math.floor(mi / 12), mi % 12, 1); if (tm > t1) break; if (tm >= t0) out.push(tm); }
        } else {
            var y = Math.ceil(new Date(t0).getUTCFullYear() / n) * n;
            for (;; y += n) { var ty = Date.UTC(y, 0, 1); if (ty > t1) break; if (ty >= t0) out.push(ty); }
        }
        return out;
    }
    function timeTicks(t0, t1, maxTicks) {
        var best = null;
        for (var i = 0; i < TIME_STEPS.length; i++) {
            var ticks = genTimeTicks(t0, t1, TIME_STEPS[i][0], TIME_STEPS[i][1]);
            best = { ticks: ticks, unit: TIME_STEPS[i][0], n: TIME_STEPS[i][1] };
            if (ticks.length <= maxTicks) return best;
        }
        return best;
    }

    // Réduit une série à ≤ 4 points par colonne de pixels (premier, min, max, dernier) : le tracé reste fidèle, le coût devient borné.
    function decimate(xs, ys, i0, i1, X, plotW) {
        var n = i1 - i0 + 1;
        if (n <= plotW * 2) { var all = []; for (var i = i0; i <= i1; i++) all.push(i); return all; }
        var out = [], col = null, first = 0, last = 0, mn = 0, mx = 0;
        function flush() {
            var idx = [first, mn, mx, last].sort(function (a, b) { return a - b; });
            for (var k = 0; k < idx.length; k++) if (k === 0 || idx[k] !== idx[k - 1]) out.push(idx[k]);
        }
        for (var j = i0; j <= i1; j++) {
            var y = ys[j];
            if (y === null || y === undefined || !isFinite(y)) { if (col !== null) { flush(); col = null; } out.push(j); continue; }
            var c = Math.floor(X(xs[j]));
            if (c !== col) { if (col !== null) flush(); col = c; first = last = mn = mx = j; }
            else { last = j; if (y < ys[mn]) mn = j; if (y > ys[mx]) mx = j; }
        }
        if (col !== null) flush();
        return out;
    }

    // Bornes verticales d'une fenêtre [x0,x1] : points visibles seulement (les repères n'entrent que s'ils sont proches des données).
    function yExtent(series, x0, x1, extras, floors) {
        var lo = Infinity, hi = -Infinity;
        series.forEach(function (s) {
            if (s.hidden) return;
            var i0 = lowerBound(s.xs, x0), i1 = upperBound(s.xs, x1);
            for (var i = i0; i < i1; i++) { var v = s.ys[i]; if (v !== null && v !== undefined && isFinite(v)) { if (v < lo) lo = v; if (v > hi) hi = v; } }
        });
        if (!isFinite(lo)) return null;
        var span = (hi - lo) || Math.abs(hi) * 0.1 || 1;
        (extras || []).forEach(function (v) { if (v >= lo - span * 0.5 && v <= hi + span * 0.5) { if (v < lo) lo = v; if (v > hi) hi = v; } });
        (floors || []).forEach(function (v) { if (v < lo) lo = v; if (v > hi) hi = v; });
        return [lo, hi];
    }

    // Couleur (jeton résolu : « #rrggbb », « #rgb » ou « rgb(...) ») avec une opacité ; toute autre forme est rendue telle quelle.
    function withAlpha(c, a) {
        var m = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(c || "");
        if (m) {
            var h = m[1].length === 3 ? m[1].replace(/./g, "$&$&") : m[1], n = parseInt(h, 16);
            return "rgba(" + ((n >> 16) & 255) + "," + ((n >> 8) & 255) + "," + (n & 255) + "," + a + ")";
        }
        var r = /^rgba?\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+)/.exec(c || "");
        return r ? "rgba(" + r[1] + "," + r[2] + "," + r[3] + "," + a + ")" : c;
    }

    // Variation sur la fenêtre [x0, x1] : premier et dernier points valides visibles → { i0, i1, first, last, abs, pct } (null si aucun).
    function windowChange(xs, ys, x0, x1) {
        var lo = lowerBound(xs, x0), hi = upperBound(xs, x1) - 1, a = -1, b = -1, i;
        function ok(v) { return v !== null && v !== undefined && isFinite(v); }
        for (i = lo; i <= hi; i++) if (ok(ys[i])) { a = i; break; }
        for (i = hi; i >= lo; i--) if (ok(ys[i])) { b = i; break; }
        if (a < 0 || b < 0) return null;
        var first = ys[a], last = ys[b], abs = last - first;
        return { i0: a, i1: b, first: first, last: last, abs: abs, pct: first !== 0 ? abs / Math.abs(first) * 100 : null };
    }

    // Bornes verticales d'une fenêtre pour des bougies : plus bas des « bas », plus haut des « hauts ».
    function candleExtent(xs, highs, lows, x0, x1) {
        var lo = Infinity, hi = -Infinity, i0 = lowerBound(xs, x0), i1 = upperBound(xs, x1);
        for (var i = i0; i < i1; i++) {
            var h = highs[i], l = lows[i];
            if (h !== null && h !== undefined && isFinite(h) && h > hi) hi = h;
            if (l !== null && l !== undefined && isFinite(l) && l < lo) lo = l;
        }
        return isFinite(lo) && isFinite(hi) ? [lo, hi] : null;
    }

    // Étiquettes de fin de courbe : hauteurs écartées d'au moins `gap` et gardées dans [lo, hi], dans l'ordre donné (null si elles n'y
    // tiennent pas toutes : mieux vaut aucune étiquette qu'un tas illisible).
    function spreadLabels(ys, gap, lo, hi) {
        if ((ys.length - 1) * gap > hi - lo) return null;
        var order = ys.map(function (_, i) { return i; }).sort(function (a, b) { return ys[a] - ys[b] || a - b; }), out = ys.slice(), k;
        for (k = 0; k < order.length; k++) out[order[k]] = Math.max(k ? out[order[k - 1]] + gap : lo, ys[order[k]]);
        for (k = order.length - 1; k >= 0; k--) out[order[k]] = Math.min(k < order.length - 1 ? out[order[k + 1]] - gap : hi, out[order[k]]);
        return out;
    }

    // Mesure entre deux points, du plus ancien au plus récent. Rendement annualisé composé, seulement sur un an ou plus et entre deux valeurs
    // positives : extrapoler quelques semaines à une année ne mesure rien.
    function measure(xa, ya, xb, yb, timeAxis) {
        if (xb < xa) return measure(xb, yb, xa, ya, timeAxis);
        var days = timeAxis ? Math.round((xb - xa) / DAY) : null;
        return { abs: yb - ya, pct: ya !== 0 ? (yb - ya) / Math.abs(ya) * 100 : null, days: days,
                 annual: days !== null && days >= 365 && ya > 0 && yb > 0 ? (Math.pow(yb / ya, 365.25 / days) - 1) * 100 : null };
    }

    // Motif de chaque courbe : une forme répétée le long du trait, seulement quand une autre courbe a le même trait (plein ou pointillé).
    var SHAPES = ["circle", "square", "triangle", "diamond", "down", "cross"];
    function seriesShapes(series) {
        var key = function (sr) { return String(sr.dash || ""); }, n = 0;
        return series.map(function (sr) {
            var twins = series.filter(function (other) { return key(other) === key(sr); }).length;
            return twins > 1 ? SHAPES[n++ % SHAPES.length] : null;
        });
    }

    // Données d'un graphique en lignes [x, valeur de chaque série], la plus récente d'abord, `max` au plus (`total` : toutes).
    function seriesTable(series, max) {
        var seen = {}, xs = [];
        var maps = series.map(function (sr) {
            var m = {};
            sr.xs.forEach(function (x, i) { m[x] = sr.ys[i]; if (!seen[x]) { seen[x] = true; xs.push(x); } });
            return m;
        });
        xs.sort(function (a, b) { return b - a; });
        return { total: xs.length, rows: xs.slice(0, max).map(function (x) {
            return [x].concat(maps.map(function (m) { var v = m[x]; return v === undefined || v === null || !isFinite(v) ? null : v; }));
        }) };
    }

    // Mot-clé de couleur du système (« CanvasText ») : ce que valent les jetons en contraste élevé de Windows (patrick.css).
    function isSystemColor(c) { return /^[A-Z][A-Za-z]+$/.test(c || ""); }

    // Début d'année civile (ms UTC) de la dernière date : borne de la période « YTD ».
    function yearStart(t) { return Date.UTC(new Date(t).getUTCFullYear(), 0, 1); }
    // Vue d'une période de `days` jours (0 : depuis le début d'année) dans l'étendue `ext`. `last` : dernier point RÉEL quand le graphique
    // continue au-delà (cône de prévision) : la période se compte depuis lui, et le prolongement reste visible.
    function rangeView(days, ext, last) {
        var end = last === undefined || last === null ? ext[1] : last;
        return [days ? end - days * DAY : yearStart(end), ext[1]];
    }

    // ------------------------------------------------------------------ utilitaires d'environnement
    function lang() { return (root.document && root.document.documentElement.lang) || "fr"; }
    function tr(key, fallback) { var I = root.I18N || {}; return I[key] || fallback || key; }
    function fmtStr(text, params) { return (root.PatrickPlural ? root.PatrickPlural(text, params) : text).replace(/\{(\w+)\}/g, function (m, k) { return params[k] !== undefined ? params[k] : m; }); }
    var cssCache = null;
    function token(name) {
        if (!cssCache) cssCache = getComputedStyle(root.document.documentElement);
        var value = cssCache.getPropertyValue(name).trim();
        return isSystemColor(value) ? systemColor(value) : value;
    }
    function systemColor(keyword) {                          // la toile et `withAlpha` veulent des chiffres : le navigateur traduit le mot-clé
        var probe = root.document.createElement("i");
        probe.style.cssText = "position:absolute;forced-color-adjust:none;color:" + keyword;
        root.document.body.appendChild(probe);
        var m = /(\d+)\D+(\d+)\D+(\d+)/.exec(getComputedStyle(probe).color);
        probe.remove();
        return m ? "#" + [m[1], m[2], m[3]].map(function (v) { return (+v < 16 ? "0" : "") + (+v).toString(16); }).join("") : keyword;
    }
    function textScale() { return parseFloat(token("--fs-scale")) || 1; }      // taille du texte choisie sur /reglages
    function fontOf(size, weight) { return (weight ? weight + " " : "") + Math.round(size * textScale() * 10) / 10 + "px " + (token("--sans") || "monospace"); }
    function color(c) {
        if (!c) return token("--brand");
        var m = /^var\((--[\w-]+)\)$/.exec(c);
        if (m) return token(m[1]);
        return c.indexOf("--") === 0 ? token(c) : c;
    }
    function numFmt(v, d) {
        if (v === null || v === undefined || !isFinite(v)) return "—";
        return v.toLocaleString(lang(), { minimumFractionDigits: d, maximumFractionDigits: d });
    }
    function valFmt(v) { return numFmt(v, Math.abs(v) >= 1 ? 2 : 4); }
    function dateFmt(opts) { return new Intl.DateTimeFormat(lang(), Object.assign({ timeZone: "UTC" }, opts)); }
    function el(tag, cls, attrs) {
        var e = root.document.createElement(tag);
        if (cls) e.className = cls;
        Object.keys(attrs || {}).forEach(function (k) { if (k === "text") e.textContent = attrs[k]; else e.setAttribute(k, attrs[k]); });
        return e;
    }
    var ICONS = {
        in: '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3M11 8v6M8 11h6"/>',
        out: '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3M8 11h6"/>',
        reset: '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/>',
        left: '<path d="m15 18-6-6 6-6"/>',
        right: '<path d="m9 18 6-6-6-6"/>',
        png: '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-3.1-3.1a2 2 0 0 0-2.8 0L6 21"/>',
        csv: '<path d="M12 3v12"/><path d="m7 10 5 5 5-5"/><path d="M5 21h14"/>',
        log: '<path d="M4 20c4 0 6-2 8-6s4-10 8-10"/><path d="M4 4v16h16"/>',
        table: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M3 15h18M10 4v16"/>',
        full: '<path d="M8 3H5a2 2 0 0 0-2 2v3M21 8V5a2 2 0 0 0-2-2h-3M3 16v3a2 2 0 0 0 2 2h3M16 21h3a2 2 0 0 0 2-2v-3"/>',
    };

    // D23 (24/11) : données d'un graphique en CSV -- une ligne par abscisse (union des séries), une colonne par série ; dates ISO sur un
    // axe du temps, point décimal (lisible par Excel en anglais comme par pandas), cellule vide quand une série n'a pas de valeur.
    function seriesCsv(series, timeAxis, labels) {
        function cell(v) { var t = String(v); return /[",\n;]/.test(t) ? '"' + t.replace(/"/g, '""') + '"' : t; }
        var xs = [], seen = {};
        series.forEach(function (sr) { sr.xs.forEach(function (x) { if (!seen[x]) { seen[x] = true; xs.push(x); } }); });
        xs.sort(function (a, b) { return a - b; });
        var head = [timeAxis ? "date" : "x"].concat(series.map(function (sr, i) { return sr.name || ("serie_" + (i + 1)); }));
        var lookup = series.map(function (sr) { var m = {}; sr.xs.forEach(function (x, i) { m[x] = sr.ys[i]; }); return m; });
        var rows = [head.map(cell).join(",")];
        xs.forEach(function (x) {
            var first = timeAxis ? new Date(x).toISOString().slice(0, 10) : (labels && labels[x] !== undefined ? labels[x] : x);
            rows.push([cell(first)].concat(lookup.map(function (m) {
                var v = m[x]; return v === null || v === undefined || !isFinite(v) ? "" : String(v);
            })).join(","));
        });
        return rows.join("\n") + "\n";
    }
    function downloadBlob(blob, name) {
        var a = root.document.createElement("a");
        a.href = URL.createObjectURL(blob); a.download = name;
        root.document.body.appendChild(a); a.click();
        setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 0);
    }
    function iconBtn(kind, label) {
        var b = el("button", "pp-btn", { type: "button", "aria-label": label, title: label });
        b.innerHTML = '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">' + ICONS[kind] + "</svg>";
        return b;
    }

    // ------------------------------------------------------------------ graphique
    function create(host, userOpts) {
        var o = Object.assign({}, DEFAULTS, userOpts || {});
        var isBar = o.type === "bar";
        var series = normalise(o, isBar);
        if (!isBar && !o.compact) seriesShapes(series).forEach(function (shape, i) { series[i].shape = shape; });
        var timeAxis = !isBar && o.xKind === "time";
        var ext = extent(series, isBar);                  // [xmin, xmax] de la vue initiale
        var view = null;                                  // null = vue initiale, sinon [x0, x1]
        var minSpan = 1;
        var geo = null;                                   // géométrie du dernier tracé (pour la surcouche)
        var hover = null, drag = null, raf = 0, destroyed = false, pointers = {}, pinch = null;
        var pins = [], cursor = null, tap = null;         // points épinglés (0, 1 ou 2 valeurs de x), point lu au clavier, appui en cours
        var guideX = null;                                // réticule venu d'un autre graphique du même groupe `sync` (valeur de x, pas un pixel)
        var fin = o.finance !== false && !isBar;                                   // rendu « finance » (cf. DEFAULTS)
        var hasOhlc = !!(o.ohlc && o.ohlc.open && o.ohlc.high && o.ohlc.low && series[0] && timeAxis);
        var hasVol = !!(o.volume && o.volume.length && series[0] && timeAxis);
        var mode = hasOhlc && o.candles ? "candle" : "line";
        var canPin = !isBar && !o.compact;

        host.classList.add("pp");
        host.textContent = "";
        var bar = el("div", "pp-ranges");
        var stage = el("div", "pp-stage");
        var base = el("canvas", "pp-base");
        var over = el("canvas", "pp-over", { tabindex: "0", role: "img" });
        var tip = el("div", "chart-tooltip pp-tip hidden", { role: "presentation" });
        var tools = el("div", "pp-tools");
        var bOut = iconBtn("out", tr("chart_zoom_out", "Zoom out")), bIn = iconBtn("in", tr("chart_zoom_in", "Zoom in")), bReset = iconBtn("reset", tr("chart_reset", "Reset zoom"));
        if (o.zoomable) {
            tools.appendChild(el("span", "pp-hint", { text: tr("chart_hint", "Drag to zoom · double-click to reset") }));
            tools.appendChild(bOut); tools.appendChild(bIn); tools.appendChild(bReset);
        }
        // VI19 (25/11) : échelle logarithmique (longues périodes : une hausse de 10 % a la même hauteur en 2005 et en 2025) ;
        // VI25 : plein écran. Ni l'un ni l'autre sur une vignette ou un graphique en barres.
        var logY = !!o.logScale;
        if (!isBar && !o.compact) {
            var bLog = iconBtn("log", tr("chart_log", "Log scale")), bFull = iconBtn("full", tr("chart_full", "Full screen"));
            bLog.setAttribute("aria-pressed", logY ? "true" : "false");
            bLog.addEventListener("click", function () { logY = !logY; bLog.setAttribute("aria-pressed", logY ? "true" : "false"); schedule(); });
            bFull.addEventListener("click", function () {
                if (document.fullscreenElement) { document.exitFullscreen(); return; }
                if (host.requestFullscreen) host.requestFullscreen().catch(function () { /* refusé par le navigateur */ });
            });
            tools.appendChild(bLog);
            if (document.fullscreenEnabled) tools.appendChild(bFull);
            document.addEventListener("fullscreenchange", function () { if (!destroyed) schedule(); });
        }
        if (o.exportable !== false && !o.compact) {      // D23 : l'image telle qu'affichée, et les données en CSV (pas sur une vignette)
            var fileBase = String(o.exportName || o.title || "graphique").replace(/[^\w\-]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 60) || "graphique";
            var bPng = iconBtn("png", tr("chart_export_png", "Image (PNG)")), bCsv = iconBtn("csv", tr("chart_export_csv", "Data (CSV)"));
            bPng.addEventListener("click", function () { base.toBlob(function (b) { if (b) downloadBlob(b, fileBase + ".png"); }); });
            bCsv.addEventListener("click", function () {
                downloadBlob(new Blob(["\ufeff" + seriesCsv(series, timeAxis, o.labels)], { type: "text/csv;charset=utf-8" }), fileBase + ".csv");
            });
            tools.appendChild(bPng); tools.appendChild(bCsv);
        }
        // AF18 : les mêmes données en tableau, sous le graphique ; construit à l'ouverture seulement.
        var bTable = null, tableBox = null;
        if (!o.compact) {
            bTable = iconBtn("table", tr("chart_table", "Data table"));
            bTable.setAttribute("aria-expanded", "false");
            bTable.addEventListener("click", toggleTable);
            tools.appendChild(bTable);
        }
        var say = el("p", "visually-hidden", { role: "status" });              // valeur lue à voix haute, au clavier seulement
        stage.appendChild(base); stage.appendChild(over); stage.appendChild(tip); stage.appendChild(tools);
        var legend = el("div", "pp-legend");
        var quoteEl = null, qVal = null, qChg = null, qDate = null;
        if (o.quote && fin && timeAxis) {
            quoteEl = el("div", "pp-quote");
            var qId = el("div", "pp-quote-id");
            if (o.title && o.quoteTitle !== false) qId.appendChild(el("strong", "pp-quote-title", { text: o.title }));
            if (o.subtitle) qId.appendChild(el("span", "pp-quote-sub", { text: o.subtitle }));
            var qNum = el("div", "pp-quote-num");
            qVal = el("span", "pp-quote-val"); qChg = el("span", "pp-quote-chg"); qDate = el("span", "pp-quote-date");
            qNum.appendChild(qVal); qNum.appendChild(qChg); qNum.appendChild(qDate);
            quoteEl.appendChild(qId); quoteEl.appendChild(qNum);
            host.appendChild(quoteEl);
        }
        if ((o.ranges || hasOhlc) && timeAxis) host.appendChild(bar);
        host.appendChild(stage);
        host.appendChild(legend);
        host.appendChild(say);
        if (o.compact) host.classList.add("pp-compact");
        if (fin) host.classList.add("pp-fin");                  // axe à droite : les outils de zoom passent à gauche
        stage.style.height = o.height + "px";
        stage.setAttribute("data-zoomed", "false");

        function toggleTable() {
            if (tableBox) { tableBox.remove(); tableBox = null; bTable.setAttribute("aria-expanded", "false"); return; }
            var MAX = 500, fmt = o.tipFmt || o.yFmt || valFmt, cols = series.slice();
            if (hasOhlc) cols = ["open", "high", "low"].map(function (k) { return { name: tr("chart_ohlc_" + k, k), xs: series[0].xs, ys: o.ohlc[k] }; }).concat(cols);
            if (hasVol) cols.push({ name: tr("chart_volume", "Vol."), xs: series[0].xs, ys: o.volume, fmt: function (v) { return numFmt(v, 0); } });
            var data = seriesTable(cols, MAX), title = tr("chart_table", "Data table") + (o.title ? " · " + o.title : "");
            if (isBar) data.rows.reverse();                                    // des barres se lisent de gauche à droite
            var table = el("table", "data-table", { "aria-label": title }), head = el("tr"), thead = el("thead"), body = el("tbody");
            head.appendChild(el("th", null, { scope: "col", text: timeAxis ? tr("chart_date", "Date") : "x" }));
            cols.forEach(function (c, i) { head.appendChild(el("th", "num", { scope: "col", text: c.name || (cols.length > 1 ? String(i + 1) : tr("chart_value", "Value")) })); });
            data.rows.forEach(function (row) {
                var line = el("tr");
                line.appendChild(el("th", null, { scope: "row", text: isBar && o.labels && o.labels[row[0]] !== undefined ? String(o.labels[row[0]]) : xText(row[0], row[0]) }));
                cols.forEach(function (c, i) { var v = row[i + 1]; line.appendChild(el("td", "num", { text: v === null ? "—" : (c.fmt || fmt)(v) })); });
                body.appendChild(line);
            });
            thead.appendChild(head); table.appendChild(thead); table.appendChild(body);
            tableBox = el("div", "pp-table");
            var scroll = el("div", "table-scroll", { tabindex: "0", role: "region", "aria-label": title });
            scroll.appendChild(table); tableBox.appendChild(scroll);
            if (data.total > data.rows.length) tableBox.appendChild(el("p", "hint", { text: fmtStr(tr("chart_table_cap", "Last {n} of {total} rows; the CSV has them all."), { n: data.rows.length, total: data.total }) }));
            legend.insertAdjacentElement("afterend", tableBox);
            bTable.setAttribute("aria-expanded", "true");
            scroll.focus({ preventScroll: true });
        }

        // ----- état dérivé
        function span() { return ext[1] - ext[0]; }
        function computeMinSpan() {
            var best = Infinity;
            series.forEach(function (s) {
                var n = s.xs.length;
                if (n < 2) return;
                var d = (s.xs[n - 1] - s.xs[0]) / (n - 1);
                if (d > 0 && d < best) best = d;
            });
            minSpan = isBar ? 3 : (isFinite(best) ? best * 4 : span() / 10 || 1);
            if (minSpan > span()) minSpan = span();
        }
        computeMinSpan();

        function cur() { return view || ext; }
        function setView(x0, x1, keepWidth) {
            var w = x1 - x0;
            if (w < minSpan) { var c = (x0 + x1) / 2; x0 = c - minSpan / 2; x1 = c + minSpan / 2; w = minSpan; }
            if (w >= span() * 0.999) { view = null; }
            else {
                if (x0 < ext[0]) { x0 = ext[0]; if (keepWidth) x1 = x0 + w; }
                if (x1 > ext[1]) { x1 = ext[1]; if (keepWidth) x0 = x1 - w; }
                x0 = Math.max(ext[0], x0); x1 = Math.min(ext[1], x1);
                view = [x0, x1];
            }
            hover = null;
            schedule();
        }
        function zoomBy(factor, centre) {
            var v = cur(), c = centre === undefined ? (v[0] + v[1]) / 2 : centre;
            var f = (c - v[0]) / ((v[1] - v[0]) || 1);
            var w = (v[1] - v[0]) * factor;
            setView(c - w * f, c + w * (1 - f), true);
        }
        function panBy(frac) { var v = cur(), d = (v[1] - v[0]) * frac; if (view) setView(v[0] + d, v[1] + d, true); }
        function resetView() { view = null; hover = null; cursor = null; clearPins(); schedule(); }

        // ----- tracé
        var W = 0, H = 0, ratio = 1;
        function sizeCanvases() {
            var w = Math.round(stage.clientWidth), h = Math.round(stage.clientHeight);
            if (!w) return false;
            ratio = root.devicePixelRatio || 1;
            if (w === W && h === H && base.width === Math.round(w * ratio)) return true;
            W = w; H = h;
            [base, over].forEach(function (c) { c.width = Math.round(W * ratio); c.height = Math.round(H * ratio); c.style.width = W + "px"; c.style.height = H + "px"; });
            return true;
        }
        function schedule() { if (!raf && !destroyed) raf = root.requestAnimationFrame(function () { raf = 0; draw(); }); }

        var shown = false;                                // vrai dès que le graphique a été tracé dans le document
        function inkFor(bg) {                             // encre lisible (claire ou sombre) sur une pastille de couleur `bg`
            var m = /^#([0-9a-f]{6})$/i.exec(bg || ""), n = m ? parseInt(m[1], 16) : 0x5b8def;
            var lum = (0.299 * ((n >> 16) & 255) + 0.587 * ((n >> 8) & 255) + 0.114 * (n & 255)) / 255;
            return lum > 0.6 ? "#0a0c10" : "#ffffff";
        }
        function chipH() { return Math.round(18 * textScale()); }
        function chip(ctx, text, x, y, bg, fg, align) {   // pastille arrondie (valeur de l'axe, dernier point, date du réticule)
            ctx.save();
            ctx.font = fontOf(11, 600);
            var w = Math.ceil(ctx.measureText(text).width) + 12, h = chipH(), left = align === "center" ? x - w / 2 : (align === "right" ? x - w : x);
            left = Math.max(1, Math.min(left, W - w - 1));
            var top = Math.max(1, Math.min(y - h / 2, H - h - 1)), r = 4;
            ctx.fillStyle = bg; ctx.beginPath();
            ctx.moveTo(left + r, top); ctx.lineTo(left + w - r, top); ctx.quadraticCurveTo(left + w, top, left + w, top + r);
            ctx.lineTo(left + w, top + h - r); ctx.quadraticCurveTo(left + w, top + h, left + w - r, top + h);
            ctx.lineTo(left + r, top + h); ctx.quadraticCurveTo(left, top + h, left, top + h - r);
            ctx.lineTo(left, top + r); ctx.quadraticCurveTo(left, top, left + r, top); ctx.closePath(); ctx.fill();
            ctx.fillStyle = fg; ctx.textAlign = "left"; ctx.textBaseline = "middle"; ctx.fillText(text, left + 6, top + h / 2 + 0.5);
            ctx.restore();
        }
        function draw() {
            if (destroyed || !sizeCanvases()) return;
            if (host.isConnected) shown = true;
            var ctx = base.getContext("2d");
            ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
            ctx.clearRect(0, 0, W, H);
            var v = cur(), vx0 = v[0], vx1 = v[1];
            var visible = series.filter(function (s) { return !s.hidden; });
            var candle = mode === "candle" && hasOhlc;
            // Repères (lignes, bande, seuils) : toujours inclus à la vue initiale ; une fois zoomé, seuls ceux proches des données comptent,
            // sinon un repère lointain empêcherait le recalcul de l'échelle. Bornes imposées (yMin/yMax) : vue initiale seulement.
            var marks = (o.hlines || []).map(function (l) { return l.y; });
            if (o.band) marks = marks.concat(isBar ? [o.band, -o.band] : o.band);
            if (o.ribbon) marks = marks.concat(o.ribbon.low.concat(o.ribbon.high).filter(function (q) { return q !== null && q !== undefined; }));
            var always = isBar ? [0] : [];
            if (!view) {
                always = always.concat(marks);
                if (o.yMin !== undefined) always.push(o.yMin);
                if (o.yMax !== undefined) always.push(o.yMax);
            }
            var ye = candle ? candleExtent(series[0].xs, o.ohlc.high, o.ohlc.low, vx0, vx1) : yExtent(series, vx0, vx1, view ? marks : [], always);
            var muted = token("--text-3"), grid = token("--chart-grid"), line = token("--line-strong"), font = fontOf(11);
            if (!ye || !visible.length) {
                ctx.fillStyle = muted; ctx.font = font; ctx.textAlign = "left";
                ctx.fillText(o.empty || tr("chart_empty", "No data to plot."), 14, H / 2);
                geo = null; setAria(null); overClear(); updateChrome(); tip.classList.add("hidden"); return;
            }
            var lo = ye[0], hi = ye[1], pad = (hi - lo) * 0.06 || 0.5;
            var useLog = logY && !isBar && !candle && lo > 0;           // une valeur nulle ou négative n'a pas de logarithme : échelle linéaire
            if (useLog) { lo = ye[0] / 1.04; hi = ye[1] * 1.04; }
            else { lo -= (isBar && lo >= 0) ? 0 : pad; hi += pad; }
            var padT = 10, padB = Math.round(24 * textScale()), padR = 14, padL = 12;
            var volOn = fin && hasVol, fullH = H - padT - padB, volH = volOn ? Math.max(30, Math.round(fullH * 0.2)) : 0;
            var ph = fullH - (volOn ? volH + 8 : 0);                              // hauteur de la zone de prix (le volume est dessous)
            var yTicks = niceTicks(lo, hi, Math.max(2, Math.min(7, Math.floor(ph / 44))));
            var dec = decimalsFor(yTicks.step), yFmt = o.yFmt ? function (x) { return o.yFmt(x, dec); } : function (x) { return numFmt(x, dec); };
            ctx.font = font;
            var labelW = 12;
            yTicks.forEach(function (t) { labelW = Math.max(labelW, ctx.measureText(yFmt(t)).width + 14); });
            if (fin) { padL = 8; padR = Math.min(Math.max(labelW + 6, 54), W * 0.4); } else padL = Math.min(labelW, W * 0.4);
            var pw = W - padL - padR;
            function X(x) { return padL + (x - vx0) / (vx1 - vx0) * pw; }
            var lnLo = useLog ? Math.log(lo) : 0, lnSpan = useLog ? (Math.log(hi) - lnLo) || 1 : 0;
            function Y(y) { return useLog ? padT + (1 - (Math.log(Math.max(y, lo)) - lnLo) / lnSpan) * ph : padT + (1 - (y - lo) / (hi - lo)) * ph; }
            // variation de la fenêtre (en-tête, couleur de tendance, ligne de départ) sur la première série visible
            var ref0 = visible[0], ch = (fin && ref0) ? windowChange(ref0.xs, ref0.ys, vx0, vx1) : null;
            var trendCol = (fin && o.trend && ch) ? token(ch.abs >= 0 ? "--pos" : "--neg") : null;
            // grille et axe Y (à droite en rendu finance : grille horizontale en pointillés, rien de vertical)
            ctx.lineWidth = 1; ctx.textBaseline = "middle";
            yTicks.forEach(function (t) {
                var yy = Math.round(Y(t)) + 0.5;
                ctx.strokeStyle = grid; if (fin) ctx.setLineDash([2, 4]);
                ctx.beginPath(); ctx.moveTo(padL, yy); ctx.lineTo(W - padR, yy); ctx.stroke(); ctx.setLineDash([]);
                ctx.fillStyle = muted;
                if (fin) { ctx.textAlign = "left"; ctx.fillText(yFmt(t), W - padR + 8, yy); }
                else { ctx.textAlign = "right"; ctx.fillText(yFmt(t), padL - 8, yy); }
            });
            // axe X
            ctx.textBaseline = "alphabetic"; ctx.textAlign = "center";
            var xTicks = axisX(vx0, vx1, pw, ctx);
            if (fin) { ctx.strokeStyle = line; ctx.beginPath(); ctx.moveTo(padL, padT + fullH + 0.5); ctx.lineTo(W - padR, padT + fullH + 0.5); ctx.stroke(); }
            // VI18 (25/11) : trous de données grisés (plus de 4 jours sans point : jours fériés longs, série interrompue, cotation suspendue),
            // pour qu'une ligne droite tracée par-dessus un trou ne passe pas pour un mouvement réel. Les week-ends ordinaires ne sont pas grisés.
            if (timeAxis && visible[0] && o.gaps !== false) {
                var gxs = visible[0].xs, GAP = 4 * 86400000;
                ctx.fillStyle = token("--neutral-soft");
                for (var gi = 1; gi < gxs.length; gi++) {
                    var g0 = gxs[gi - 1], g1 = gxs[gi];
                    if (g1 - g0 > GAP && g1 > vx0 && g0 < vx1) {
                        var gx0 = Math.max(padL, X(g0)), gx1 = Math.min(W - padR, X(g1));
                        if (gx1 - gx0 >= 2) ctx.fillRect(gx0, padT, gx1 - gx0, ph);
                    }
                }
            }
            xTicks.forEach(function (tk) {
                var xx = Math.round(X(tk.x)) + 0.5;
                ctx.strokeStyle = grid;
                ctx.beginPath(); ctx.moveTo(xx, fin ? padT + fullH : padT); ctx.lineTo(xx, fin ? padT + fullH + 4 : padT + ph); ctx.stroke();
                ctx.fillStyle = muted; ctx.fillText(tk.label, Math.min(Math.max(xx, padL + 14), W - padR - 14), H - 7);
            });
            ctx.save(); ctx.beginPath(); ctx.rect(padL, padT - 1, pw, fullH + 2); ctx.clip();
            if (o.band) { ctx.fillStyle = token("--neutral-soft"); ctx.fillRect(padL, Y(o.band[1]), pw, Math.max(0, Y(o.band[0]) - Y(o.band[1]))); }
            if (o.ribbon && !isBar && series[0]) {                                // intervalle autour de la première série (`ribbon: {low, high}`, un point par x)
                var rxs = series[0].xs, up = [], down = [];
                for (var ri = 0; ri < rxs.length; ri++) {
                    if (o.ribbon.low[ri] === null || o.ribbon.high[ri] === null || o.ribbon.low[ri] === undefined) continue;
                    up.push([X(rxs[ri]), Y(o.ribbon.high[ri])]); down.unshift([X(rxs[ri]), Y(o.ribbon.low[ri])]);
                }
                if (up.length > 1) {
                    ctx.fillStyle = token("--neutral-soft"); ctx.beginPath();
                    up.concat(down).forEach(function (pt, k) { if (k) ctx.lineTo(pt[0], pt[1]); else ctx.moveTo(pt[0], pt[1]); });
                    ctx.closePath(); ctx.fill();
                }
            }
            if (isBar && o.band) {
                [o.band, -o.band].forEach(function (b) { ctx.strokeStyle = muted; ctx.setLineDash([4, 4]); ctx.beginPath(); ctx.moveTo(padL, Y(b)); ctx.lineTo(W - padR, Y(b)); ctx.stroke(); ctx.setLineDash([]); });
            }
            (o.hlines || []).forEach(function (l) {
                ctx.strokeStyle = color(l.color || "--text-3"); ctx.lineWidth = l.width || 1;
                ctx.setLineDash(dashOf(l.dash, [4, 4])); ctx.beginPath(); ctx.moveTo(padL, Y(l.y)); ctx.lineTo(W - padR, Y(l.y)); ctx.stroke(); ctx.setLineDash([]);
                if (l.label) { ctx.fillStyle = muted; ctx.font = font; ctx.textAlign = l.start ? "left" : "right"; ctx.textBaseline = "bottom"; ctx.fillText(l.label, l.start ? padL + 6 : W - padR - 6, Y(l.y) - 3); ctx.textBaseline = "alphabetic"; }
            });
            var marks = visibleMarkers(o.vlines, vx0, vx1);
            marks.forEach(function (l) {             // événements datés (frontière de pli, début du holdout, promotion...) : x dans l'unité de l'axe
                var px = Math.round(X(l.x)) + 0.5;
                ctx.strokeStyle = color(l.color || "--text-3"); ctx.lineWidth = l.width || 1;
                ctx.setLineDash(dashOf(l.dash, [2, 3])); ctx.beginPath(); ctx.moveTo(px, padT); ctx.lineTo(px, padT + ph); ctx.stroke(); ctx.setLineDash([]);
            });
            // Étiquettes sans chevauchement : deux rangées ; les repères `minor` (calendrier économique) seulement s'il reste de la place.
            // Sans place, la ligne reste, sans étiquette.
            ctx.font = font; ctx.fillStyle = muted; ctx.textAlign = "left"; ctx.textBaseline = "top";
            var labelRows = [[], []];
            marks.filter(function (l) { return l.label; }).sort(function (a, b) { return ((a.minor ? 1 : 0) - (b.minor ? 1 : 0)) || (a.x - b.x); })
                .forEach(function (l) {
                    var lx = Math.round(X(l.x)) + 4.5, rx = lx + ctx.measureText(l.label).width + 4;
                    for (var r = 0; r < labelRows.length; r++) {
                        var free = labelRows[r].every(function (seg) { return rx <= seg[0] || lx >= seg[1]; });
                        if (free) { labelRows[r].push([lx, rx]); ctx.fillText(l.label, lx, padT + 2 + r * 13); return; }
                    }
                });
            ctx.textBaseline = "alphabetic";
            if (fin && ch && (o.baseline || o.trend)) {                           // niveau de départ de la période (comme la « clôture précédente »)
                ctx.strokeStyle = withAlpha(muted, 0.8); ctx.lineWidth = 1; ctx.setLineDash([5, 4]);
                ctx.beginPath(); ctx.moveTo(padL, Math.round(Y(ch.first)) + 0.5); ctx.lineTo(W - padR, Math.round(Y(ch.first)) + 0.5); ctx.stroke(); ctx.setLineDash([]);
            }
            if (volOn) drawVolume(ctx, X, vx0, vx1, padT + fullH, volH);
            if (isBar) drawBars(ctx, X, Y, vx0, vx1, pw);
            else if (candle) drawCandles(ctx, X, Y, vx0, vx1);
            else {
                var wantArea = fin && o.area !== false && (o.area === true || visible.length === 1);
                visible.forEach(function (s, k) { drawLine(ctx, s, X, Y, vx0, vx1, pw, k === 0 ? trendCol : null, wantArea && k === 0, padT + ph); });
                if (visible.length) drawPoints(ctx, visible[0], X, Y, vx0, vx1);
            }
            ctx.restore();
            if (isBar) { ctx.strokeStyle = line; ctx.beginPath(); ctx.moveTo(padL, Math.round(Y(0)) + 0.5); ctx.lineTo(W - padR, Math.round(Y(0)) + 0.5); ctx.stroke(); }
            // valeur finale de chaque courbe sur l'axe de droite (autant qu'il en tient) ; un fil pointillé jusqu'à elle s'il y en a trois au plus
            var lastTags = [], tagGap = chipH() + 1, few = visible.length <= 3;
            if (fin && (few || (!o.compact && visible.length <= 12))) {
                visible.forEach(function (s, k) {
                    var wc = windowChange(s.xs, s.ys, vx0, vx1);
                    if (!wc) return;
                    var col = (k === 0 && trendCol) ? trendCol : color(s.color);
                    lastTags.push({ y: Y(wc.last), v: wc.last, x: X(s.xs[wc.i1]), col: col });
                });
                if (few) lastTags.forEach(function (tg) {
                    ctx.save(); ctx.beginPath(); ctx.rect(padL, padT - 1, pw + 1, fullH + 2); ctx.clip();
                    ctx.strokeStyle = withAlpha(tg.col, 0.55); ctx.lineWidth = 1; ctx.setLineDash([2, 3]);
                    ctx.beginPath(); ctx.moveTo(Math.max(padL, tg.x), Math.round(tg.y) + 0.5); ctx.lineTo(W - padR, Math.round(tg.y) + 0.5); ctx.stroke();
                    ctx.restore();
                });
                var at = spreadLabels(lastTags.map(function (tg) { return tg.y; }), tagGap, padT + chipH() / 2, H - padB - chipH() / 2);
                if (at) lastTags.forEach(function (tg, k) { chip(ctx, (o.tipFmt || o.yFmt || valFmt)(tg.v), W - padR + 3, at[k], tg.col, inkFor(tg.col), "left"); });
            }
            geo = { padL: padL, padR: padR, padT: padT, pw: pw, ph: ph, hit: fullH, X: X, Y: Y, vx0: vx0, vx1: vx1, lo: lo, hi: hi, yFmt: yFmt, ch: ch, trendCol: trendCol, candle: candle, vol: volOn };
            setAria(ye);
            updateChrome(); drawOver();
        }

        function dashOf(d, fallback) {
            if (d === undefined || d === null) return fallback;
            if (Array.isArray(d)) return d;
            var a = String(d).split(/\s+/).map(Number).filter(function (x) { return isFinite(x); });
            return (a.length === 1 && a[0] === 0) ? [] : (a.length ? a : fallback);
        }

        function axisX(vx0, vx1, pw, ctx) {
            var out = [];
            if (timeAxis) {
                var tk = timeTicks(vx0, vx1, Math.max(2, Math.floor(pw / 88)));
                var fmt = tk.unit === "y" ? dateFmt({ year: "numeric" }) : tk.unit === "m" ? dateFmt({ month: "short", year: "numeric" }) : dateFmt({ day: "numeric", month: "short" });
                var crossYear = tk.unit === "d" && new Date(vx0).getUTCFullYear() !== new Date(vx1).getUTCFullYear();
                var fmtY = dateFmt({ day: "numeric", month: "short", year: "2-digit" });
                tk.ticks.forEach(function (t) { out.push({ x: t, label: (crossYear ? fmtY : fmt).format(t) }); });
                return out;
            }
            var n = series[0].xs.length, labelOf = o.xLabel || function (i) { return String(i); };
            var lo = Math.max(0, Math.ceil(vx0 - 1e-9)), hi = Math.min(n - 1, Math.floor(vx1 + 1e-9));
            if (hi < lo) return out;
            var widest = 0, probe = Math.max(1, Math.ceil((hi - lo + 1) / 12));
            for (var q = lo; q <= hi; q += probe) widest = Math.max(widest, ctx.measureText(String(labelOf(q))).width);
            var maxT = Math.max(2, Math.floor(pw / (widest + 16))), stride = Math.max(1, Math.ceil((hi - lo + 1) / maxT));
            if (!isBar) stride = Math.max(1, Math.round(niceTicks(lo, hi, maxT).step));          // pas « rond » : 5, 10, 20…
            var first = isBar ? lo : Math.ceil(lo / stride) * stride;
            for (var b = first; b <= hi; b += stride) out.push({ x: b, label: String(labelOf(b)) });
            return out;
        }

        // Forme d'une courbe (AF21), centrée en (x, y) ; bord de la couleur du fond pour rester lisible sur un croisement.
        function drawShape(ctx, shape, x, y, size) {
            var a = size;
            ctx.beginPath();
            if (shape === "square") ctx.rect(x - a * 0.85, y - a * 0.85, a * 1.7, a * 1.7);
            else if (shape === "triangle") { ctx.moveTo(x, y - a * 1.15); ctx.lineTo(x + a * 1.1, y + a * 0.8); ctx.lineTo(x - a * 1.1, y + a * 0.8); ctx.closePath(); }
            else if (shape === "down") { ctx.moveTo(x, y + a * 1.15); ctx.lineTo(x + a * 1.1, y - a * 0.8); ctx.lineTo(x - a * 1.1, y - a * 0.8); ctx.closePath(); }
            else if (shape === "diamond") { ctx.moveTo(x, y - a * 1.25); ctx.lineTo(x + a * 1.25, y); ctx.lineTo(x, y + a * 1.25); ctx.lineTo(x - a * 1.25, y); ctx.closePath(); }
            else if (shape === "cross") {
                var t = a * 0.4, l = a * 1.15;
                ctx.moveTo(x - t, y - l); ctx.lineTo(x + t, y - l); ctx.lineTo(x + t, y - t); ctx.lineTo(x + l, y - t); ctx.lineTo(x + l, y + t); ctx.lineTo(x + t, y + t);
                ctx.lineTo(x + t, y + l); ctx.lineTo(x - t, y + l); ctx.lineTo(x - t, y + t); ctx.lineTo(x - l, y + t); ctx.lineTo(x - l, y - t); ctx.lineTo(x - t, y - t); ctx.closePath();
            } else ctx.arc(x, y, a, 0, Math.PI * 2);
        }
        // `options.points` : évènements datés posés sur la première courbe ({ x, up, down, text }), triangle vers le haut et / ou vers le bas.
        function drawPoints(ctx, s, X, Y, vx0, vx1) {
            visibleMarkers(o.points, vx0, vx1).forEach(function (p) {
                var at = nearestIndex(s.xs, p.x), v = s.ys[at];
                if (v === null || v === undefined || !isFinite(v)) return;
                ctx.strokeStyle = token("--chart-bg"); ctx.lineWidth = 1.5;
                [["up", "triangle", 9, "--pos"], ["down", "down", -9, "--neg"]].forEach(function (k) {
                    if (!p[k[0]]) return;
                    ctx.fillStyle = token(k[3]);
                    drawShape(ctx, k[1], X(s.xs[at]), Y(v) + k[2], 4.5); ctx.stroke(); ctx.fill();
                });
            });
        }
        function drawLine(ctx, s, X, Y, vx0, vx1, pw, override, area, baseY) {
            var n = s.xs.length;
            if (!n) return;
            var i0 = Math.max(0, lowerBound(s.xs, vx0) - 1), i1 = Math.min(n - 1, lowerBound(s.xs, vx1));
            var idx = decimate(s.xs, s.ys, i0, i1, X, pw), col = override || color(s.color);
            var segs = [], seg = null;
            for (var k = 0; k < idx.length; k++) {
                var j = idx[k], yv = s.ys[j];
                if (yv === null || yv === undefined || !isFinite(yv)) { if (!o.connectGaps) seg = null; continue; }   // trou honnête : jamais de valeur inventée
                if (!seg) { seg = []; segs.push(seg); }
                seg.push([X(s.xs[j]), Y(yv)]);
            }
            if (area) {                                                             // aire sous la courbe : dégradé de la couleur vers le transparent
                var gr = ctx.createLinearGradient(0, 0, 0, baseY);
                gr.addColorStop(0, withAlpha(col, 0.30)); gr.addColorStop(1, withAlpha(col, 0));
                ctx.fillStyle = gr;
                segs.forEach(function (sg) {
                    if (sg.length < 2) return;
                    ctx.beginPath(); ctx.moveTo(sg[0][0], baseY);
                    sg.forEach(function (pt) { ctx.lineTo(pt[0], pt[1]); });
                    ctx.lineTo(sg[sg.length - 1][0], baseY); ctx.closePath(); ctx.fill();
                });
            }
            ctx.strokeStyle = col; ctx.lineWidth = s.width; ctx.lineJoin = "round"; ctx.lineCap = "round";
            ctx.setLineDash(dashOf(s.dash, []));
            ctx.beginPath();
            segs.forEach(function (sg) { sg.forEach(function (pt, m) { if (m === 0) ctx.moveTo(pt[0], pt[1]); else ctx.lineTo(pt[0], pt[1]); }); });
            ctx.stroke(); ctx.setLineDash([]);
            if (o.markers === true || (o.markers === "auto" && i1 - i0 < 60 && pw / Math.max(1, i1 - i0) > 14)) {   // points marqués quand ils sont espacés
                ctx.fillStyle = col;
                for (var m = i0; m <= i1; m++) {
                    var mv = s.ys[m];
                    if (mv === null || mv === undefined || !isFinite(mv)) continue;
                    drawShape(ctx, s.shape, X(s.xs[m]), Y(mv), s.shape ? 3.4 : 2.4); ctx.fill();
                }
            } else if (s.shape) {                                                   // trop de points : une forme de loin en loin, décalée d'une courbe à l'autre
                var STEP = 96, off = STEP * ((series.indexOf(s) * 0.37) % 1);
                ctx.fillStyle = col; ctx.strokeStyle = token("--chart-bg"); ctx.lineWidth = 1.5;
                for (var px = X(vx0) + off + 8; px < X(vx1) - 4; px += STEP) {
                    var at = nearestIndex(s.xs, vx0 + (px - X(vx0)) / pw * (vx1 - vx0)), av = s.ys[at];
                    if (av === null || av === undefined || !isFinite(av) || Math.abs(X(s.xs[at]) - px) > STEP / 2) continue;
                    drawShape(ctx, s.shape, X(s.xs[at]), Y(av), 4); ctx.stroke(); ctx.fill();
                }
            }
        }

        // Largeur d'une barre / d'une bougie : 70 % de l'écart en pixels entre deux points voisins de la fenêtre.
        function slotWidth(X, xs, i0, i1) {
            var a = Math.max(0, i0), b = Math.min(xs.length - 1, Math.max(a + 1, i1));
            return b > a ? Math.abs(X(xs[b]) - X(xs[a])) / (b - a) : 6;
        }
        function drawCandles(ctx, X, Y, vx0, vx1) {
            var xs = series[0].xs, cl = series[0].ys, O = o.ohlc.open, Hh = o.ohlc.high, L = o.ohlc.low;
            var i0 = Math.max(0, lowerBound(xs, vx0) - 1), i1 = Math.min(xs.length - 1, lowerBound(xs, vx1));
            var slot = slotWidth(X, xs, i0, i1), bw = Math.max(1, Math.min(18, slot * 0.7));
            var up = token("--pos"), down = token("--neg");
            for (var i = i0; i <= i1; i++) {
                var op = O[i], hh = Hh[i], ll = L[i], c = cl[i];
                if ([op, hh, ll, c].some(function (z) { return z === null || z === undefined || !isFinite(z); })) continue;
                var col = c >= op ? up : down, x = X(xs[i]);
                ctx.strokeStyle = col; ctx.fillStyle = col; ctx.lineWidth = 1;
                var xm = Math.round(x) + 0.5;
                ctx.beginPath(); ctx.moveTo(xm, Y(hh)); ctx.lineTo(xm, Y(ll)); ctx.stroke();
                if (bw > 1.6) { var top = Math.min(Y(op), Y(c)); ctx.fillRect(Math.round(x - bw / 2), top, Math.max(1, Math.round(bw)), Math.max(1, Math.abs(Y(op) - Y(c)))); }
            }
        }
        function drawVolume(ctx, X, vx0, vx1, bottom, vh) {
            var xs = series[0].xs, vol = o.volume, cl = series[0].ys;
            var i0 = Math.max(0, lowerBound(xs, vx0) - 1), i1 = Math.min(xs.length - 1, lowerBound(xs, vx1)), vmax = 0, i;
            for (i = i0; i <= i1; i++) if (isFinite(vol[i]) && vol[i] > vmax) vmax = vol[i];
            if (!(vmax > 0)) return;
            var slot = slotWidth(X, xs, i0, i1), bw = Math.max(1, Math.min(18, slot * 0.7)), up = token("--pos"), down = token("--neg");
            for (i = i0; i <= i1; i++) {
                var vv = vol[i];
                if (vv === null || vv === undefined || !isFinite(vv) || vv <= 0) continue;
                var prev = i > 0 ? cl[i - 1] : cl[i], rising = hasOhlc ? cl[i] >= o.ohlc.open[i] : cl[i] >= prev;
                ctx.fillStyle = withAlpha(rising ? up : down, 0.42);
                var h = Math.max(1, vv / vmax * vh);
                ctx.fillRect(Math.round(X(xs[i]) - bw / 2), bottom - h, Math.max(1, Math.round(bw)), h);
            }
        }

        function drawBars(ctx, X, Y, vx0, vx1, pw) {
            var s = series[0], slot = pw / (vx1 - vx0), bw = Math.max(2, Math.min(40, slot * 0.7)), y0 = Y(0);
            var from = Math.max(0, Math.ceil(vx0 - 0.5)), to = Math.min(s.xs.length - 1, Math.floor(vx1 + 0.5));
            for (var i = from; i <= to; i++) {
                var vv = s.ys[i];
                if (vv === null || vv === undefined || !isFinite(vv)) continue;
                var strong = o.strong ? o.strong[i] : true;
                var col = o.color ? o.color(vv, i) : (vv >= 0 ? "--brand" : "--neg");
                ctx.globalAlpha = strong ? 0.95 : 0.4; ctx.fillStyle = color(col);
                var yy = Y(vv);
                ctx.fillRect(X(i) - bw / 2, Math.min(y0, yy), bw, Math.max(1, Math.abs(yy - y0)));
            }
            ctx.globalAlpha = 1;
        }

        // ----- surcouche : repère, points survolés, sélection
        function overClear() { var c = over.getContext("2d"); c.setTransform(ratio, 0, 0, ratio, 0, 0); c.clearRect(0, 0, W, H); }
        function drawOver() {
            if (!geo) { tip.classList.add("hidden"); return; }
            overClear();
            var c = over.getContext("2d"), hitH = geo.hit || geo.ph;
            if (drag && drag.mode === "select") {
                var a = Math.max(geo.padL, Math.min(drag.x0, drag.x1)), b = Math.min(geo.padL + geo.pw, Math.max(drag.x0, drag.x1));
                c.fillStyle = token("--brand-soft"); c.strokeStyle = token("--brand"); c.lineWidth = 1;
                c.fillRect(a, geo.padT, b - a, hitH); c.strokeRect(a + 0.5, geo.padT + 0.5, b - a, hitH);
                tip.classList.add("hidden");
                return;
            }
            var pinX = pins.length === 2 ? pins[1] : (!hover && pins.length ? pins[0] : null);          // deux points : la mesure reste affichée
            pins.forEach(function (x, k) { drawPin(c, x, k); });
            if (!hover && pinX === null) {
                tip.classList.add("hidden"); paintQuote(null);
                if (guideX !== null && guideX >= geo.vx0 && guideX <= geo.vx1) {         // le curseur est sur un autre graphique du groupe : même date, ici
                    var gx = Math.round(geo.X(guideX)) + 0.5;
                    c.strokeStyle = token("--text-3"); c.lineWidth = 1; c.setLineDash([3, 3]);
                    c.beginPath(); c.moveTo(gx, geo.padT); c.lineTo(gx, geo.padT + hitH); c.stroke(); c.setLineDash([]);
                }
                return;
            }
            if (pinX !== null && (pinX < geo.vx0 || pinX > geo.vx1)) { tip.classList.add("hidden"); paintQuote(null); return; }
            var hx = pinX !== null ? geo.X(pinX) : hover.px;
            var vis = series.filter(function (s) { return !s.hidden && s.xs.length; });
            if (!vis.length) return;
            var xv = geo.vx0 + (hx - geo.padL) / geo.pw * (geo.vx1 - geo.vx0);
            var ref = vis[0], ri = nearestIndex(ref.xs, xv), rx = ref.xs[ri];
            var sx = geo.X(rx);
            var guide = token("--text-3");
            c.strokeStyle = fin ? withAlpha(guide, 0.9) : guide; c.lineWidth = 1; c.setLineDash(fin ? [] : [3, 3]);
            c.beginPath(); c.moveTo(Math.round(sx) + 0.5, geo.padT); c.lineTo(Math.round(sx) + 0.5, geo.padT + hitH); c.stroke(); c.setLineDash([]);
            var rows = [];
            vis.forEach(function (s) {
                var i = nearestIndex(s.xs, rx), yv = s.ys[i];
                if (yv === null || yv === undefined || !isFinite(yv)) return;
                rows.push({ s: s, v: yv, i: i });
                if (!isBar) {
                    c.fillStyle = (rows.length === 1 && geo.trendCol) ? geo.trendCol : color(s.color);
                    c.beginPath(); c.arc(geo.X(s.xs[i]), geo.Y(yv), 3.4, 0, Math.PI * 2); c.fill();
                    if (fin) { c.strokeStyle = token("--chart-bg"); c.lineWidth = 1.5; c.stroke(); }
                }
            });
            if (isBar && rows.length) {                      // la barre survolée
                var r0 = rows[0], bw = Math.max(2, Math.min(40, geo.pw / (geo.vx1 - geo.vx0) * 0.7));
                c.strokeStyle = token("--text"); c.lineWidth = 1.2;
                c.strokeRect(geo.X(r0.i) - bw / 2 + 0.5, Math.min(geo.Y(0), geo.Y(r0.v)), bw, Math.max(1, Math.abs(geo.Y(r0.v) - geo.Y(0))));
            }
            if (fin && rows.length) {                        // réticule : fil horizontal + pastilles sur l'axe des valeurs et sur l'axe du temps
                var rr = rows[0], ry = geo.Y(rr.v), chipBg = token("--text"), chipFg = token("--bg");
                c.strokeStyle = withAlpha(guide, 0.6); c.lineWidth = 1; c.setLineDash([3, 3]);
                c.beginPath(); c.moveTo(geo.padL, Math.round(ry) + 0.5); c.lineTo(W - geo.padR, Math.round(ry) + 0.5); c.stroke(); c.setLineDash([]);
                chip(c, (o.tipFmt || valFmt)(rr.v), W - geo.padR + 3, ry, chipBg, chipFg, "left");
                chip(c, xText(rx, ri), sx, geo.padT + geo.hit + 12, chipBg, chipFg, "center");
            }
            paintQuote(rows.length ? rows[0] : null);
            // infobulle (nœuds texte : jamais d'innerHTML sur des données) ; l'en-tête de cotation la remplace pour une courbe seule
            var from = pins.length && pins[0] !== rx ? pins[0] : null;
            if (quoteEl && !geo.candle && vis.length === 1 && !pins.length) { tip.classList.add("hidden"); return; }
            tip.textContent = "";
            var headTxt = isBar ? ((o.labels && o.labels[ri]) || String(ri)) : xText(rx, ri);
            tip.appendChild(el("strong", "pp-tip-head", { text: from === null ? headTxt : xText(Math.min(from, rx), nearestIndex(ref.xs, Math.min(from, rx))) + " → " + xText(Math.max(from, rx), nearestIndex(ref.xs, Math.max(from, rx))) }));
            if (from !== null) measureRows(rows, from, rx);
            else if (geo.candle) {                                // bougie survolée : ouverture, plus haut, plus bas, clôture, volume
                [["O", o.ohlc.open[ri]], ["H", o.ohlc.high[ri]], ["L", o.ohlc.low[ri]], ["C", ref.ys[ri]]].forEach(function (kv) {
                    var row = el("div", "pp-tip-row");
                    row.appendChild(el("span", "pp-tip-k", { text: kv[0] })); row.appendChild(el("span", null, { text: (o.tipFmt || valFmt)(kv[1]) }));
                    tip.appendChild(row);
                });
            } else rows.forEach(function (r) {
                var row = el("div", "pp-tip-row");
                if (!isBar && (series.length > 1 || r.s.name)) { row.appendChild(dotOf(r.s)); }
                var label = r.s.name ? r.s.name + " " : "";
                row.appendChild(el("span", null, { text: label + (o.tipFmt || o.yFmt || valFmt)(r.v) }));
                tip.appendChild(row);
            });
            if (from === null && hasVol && o.volume[ri] !== null && o.volume[ri] !== undefined && isFinite(o.volume[ri])) {
                var vr = el("div", "pp-tip-row");
                vr.appendChild(el("span", "pp-tip-k", { text: tr("chart_volume", "Vol.") })); vr.appendChild(el("span", null, { text: numFmt(o.volume[ri], 0) }));
                tip.appendChild(vr);
            }
            if (from === null) (o.points || []).forEach(function (p) {
                if (nearestIndex(ref.xs, p.x) !== ri || !p.text) return;
                var pr = el("div", "pp-tip-row");
                pr.appendChild(el("span", null, { text: p.text })); tip.appendChild(pr);
            });
            tip.classList.remove("hidden");
            var tw = tip.offsetWidth, th = tip.offsetHeight;
            var left = sx + 12; if (left + tw > W - geo.padR - 4) left = sx - tw - 12;
            var py = pinX === null ? hover.py : (rows.length ? geo.Y(rows[0].v) : geo.padT);
            var top = Math.max(4, Math.min(py - th - 10, H - th - 4)); if (top < 4) top = 4;
            tip.style.left = Math.max(4, left) + "px"; tip.style.top = top + "px";
        }

        // ----- points épinglés et mesure (AF23, AF24)
        function valueAt(s, x) {
            var v = s.xs.length ? s.ys[nearestIndex(s.xs, x)] : null;
            return v === null || v === undefined || !isFinite(v) ? null : v;
        }
        function drawPin(c, x, k) {
            if (x < geo.vx0 || x > geo.vx1) return;
            var px = Math.round(geo.X(x)) + 0.5;
            c.strokeStyle = token("--text"); c.lineWidth = 1; c.setLineDash([]);
            c.beginPath(); c.moveTo(px, geo.padT); c.lineTo(px, geo.padT + (geo.hit || geo.ph)); c.stroke();
            series.forEach(function (s) {
                var v = s.hidden ? null : valueAt(s, x);
                if (v === null) return;
                c.fillStyle = color(s.color); c.strokeStyle = token("--text"); c.lineWidth = 1.5;
                c.beginPath(); c.arc(px, geo.Y(v), 4, 0, Math.PI * 2); c.fill(); c.stroke();
            });
            if (k === 0 || pins.length === 2) chip(c, xText(x, nearestIndex(series[0].xs, x)), px, geo.padT + geo.hit + 12, token("--text"), token("--bg"), "center");
        }
        function signed(v, digits, unit) { return (v > 0 ? "+" : "") + numFmt(v, digits) + (unit || ""); }
        function spanText(days) {
            if (days < 60) return fmtStr(tr("chart_span_days", "{n} d"), { n: days });
            if (days < 730) return fmtStr(tr("chart_span_months", "{n} months"), { n: Math.round(days / 30.44) });
            return fmtStr(tr("chart_span_years", "{n} years"), { n: numFmt(days / 365.25, 1) });
        }
        function measureRows(rows, from, to) {
            var days = null;
            rows.forEach(function (r) {
                var other = valueAt(r.s, from);
                if (other === null) return;
                var m = measure(from, other, to, r.v, timeAxis), fmt = o.tipFmt || o.yFmt || valFmt;
                var first = from < to ? other : r.v, last = from < to ? r.v : other, percent = /%/.test(fmt(r.v));
                days = m.days;
                var row = el("div", "pp-tip-row");
                if (series.length > 1 || r.s.name) row.appendChild(dotOf(r.s));
                row.appendChild(el("span", null, { text: (r.s.name ? r.s.name + " " : "") + fmt(first) + " → " + fmt(last) }));
                // une série déjà en % : l'écart est en points, un « % de % » ou un rendement annualisé n'y ont pas de sens
                var gap = percent ? fmt(m.abs).replace(/%/, tr("chart_points", "pt")) : (m.pct === null ? signed(m.abs, 2) : signed(m.pct, 2, " %"));
                if (percent && m.abs > 0 && gap.charAt(0) !== "+") gap = "+" + gap;
                row.appendChild(el("strong", m.abs > 0 ? "pos" : m.abs < 0 ? "neg" : null, { text: gap }));
                if (!percent && m.annual !== null) row.appendChild(el("span", "pp-tip-k", { text: fmtStr(tr("chart_per_year", "{v} / year"), { v: signed(m.annual, 1, " %") }) }));
                tip.appendChild(row);
            });
            if (days !== null) tip.appendChild(el("div", "pp-tip-row pp-tip-span", { text: spanText(days) }));
        }
        function pinAt(px) {                                   // premier point, second point, puis on efface
            if (!canPin || !geo) return;
            var ref = series.filter(function (s) { return !s.hidden && s.xs.length; })[0];
            if (!ref) return;
            var x = ref.xs[nearestIndex(ref.xs, xAt(px))];
            if (pins.length === 2 || pins[0] === x) pins = []; else pins.push(x);
            stage.setAttribute("data-pins", String(pins.length));
            drawOver();
        }
        function clearPins() { pins = []; stage.setAttribute("data-pins", "0"); }
        function moveCursor(step) {                            // point suivant ou précédent de la première courbe visible
            var ref = series.filter(function (s) { return !s.hidden && s.xs.length; })[0];
            if (!ref || !geo) return;
            var n = ref.xs.length, first = lowerBound(ref.xs, geo.vx0), last = upperBound(ref.xs, geo.vx1) - 1;
            var i = cursor === null ? (step > 0 ? first : last) : nearestIndex(ref.xs, cursor) + step;
            i = Math.max(first, Math.min(last, Math.max(0, Math.min(n - 1, i))));
            cursor = ref.xs[i];
            var v = valueAt(ref, cursor);
            hover = { px: geo.X(cursor), py: v === null ? geo.padT : geo.Y(v) };
            drawOver(); broadcast(cursor); speak();
        }
        function speak() {                                     // la bulle, lue à voix haute (elle peut être masquée au profit de l'en-tête de cotation)
            var text = tip.classList.contains("hidden") && qVal ? qDate.textContent + " " + qVal.textContent + " " + qChg.textContent
                : Array.prototype.map.call(tip.children, function (n) { return n.textContent; }).join(", ");
            say.textContent = text;
        }

        // En-tête de cotation : dernière valeur de la fenêtre et variation depuis son début ; au survol, la valeur du point survolé.
        function paintQuote(point) {
            if (!quoteEl || !geo || !geo.ch) return;
            var ch = geo.ch, ref = series.filter(function (s) { return !s.hidden && s.xs.length; })[0];
            if (!ref) return;
            var val = point ? point.v : ch.last, at = point ? ref.xs[point.i] : ref.xs[ch.i1];
            var abs = val - ch.first, pct = ch.first !== 0 ? abs / Math.abs(ch.first) * 100 : null;
            qVal.textContent = (o.tipFmt || valFmt)(val);
            var sign = abs > 0 ? "+" : "";
            qChg.textContent = sign + numFmt(abs, Math.abs(abs) >= 1 ? 2 : 4) + (pct === null ? "" : "  (" + sign + numFmt(pct, 2) + " %)");
            qChg.className = "pp-quote-chg " + (abs > 0 ? "pp-up" : abs < 0 ? "pp-down" : "pp-flat");
            qDate.textContent = dateFmt({ day: "numeric", month: "short", year: "numeric" }).format(at);
        }

        function xText(x, i) {
            if (o.xFmt) return o.xFmt(x, i);
            if (timeAxis) return dateFmt({ day: "numeric", month: "short", year: "numeric" }).format(x);
            return o.xLabel ? String(o.xLabel(Math.round(x))) : String(x);
        }

        // ----- accessibilité et chrome
        function setAria(ye) {
            var s0 = series.find(function (s) { return !s.hidden && s.xs.length; });
            if (!ye || !s0) { over.setAttribute("aria-label", (o.title || "") + " — " + tr("chart_empty", "No data to plot.")); return; }
            var n = s0.xs.length, v = cur();
            var i0 = Math.max(0, lowerBound(s0.xs, v[0])), i1 = Math.min(n - 1, upperBound(s0.xs, v[1]) - 1);
            over.setAttribute("aria-label", fmtStr(tr("chart_aria", "{title}: {n} points from {from} to {to}, from {min} to {max}. Drag to zoom; double-click to reset."), {
                title: o.title || "", n: Math.max(0, i1 - i0 + 1),
                from: xText(s0.xs[i0], i0), to: xText(s0.xs[Math.max(i0, i1)], Math.max(i0, i1)),
                min: valFmt(ye[0]), max: valFmt(ye[1]) }));
        }
        function updateChrome() {
            var zoomed = !!view;
            stage.setAttribute("data-zoomed", zoomed ? "true" : "false");
            bReset.disabled = !zoomed; bOut.disabled = !zoomed; bIn.disabled = !!(view && (view[1] - view[0]) <= minSpan * 1.001);
            bar.querySelectorAll("button[data-ytd]").forEach(function (b) {
                b.classList.toggle("active", !!(zoomed && Math.abs(view[1] - ext[1]) < DAY * 2 && Math.abs(view[0] - rangeView(0, ext, o.lastReal)[0]) < DAY * 4));
            });
            bar.querySelectorAll("button[data-days]").forEach(function (b) {
                var d = b.getAttribute("data-days"), on = d === "all" ? !zoomed : (zoomed && Math.abs(view[1] - ext[1]) < DAY * 2 && Math.abs(view[0] - rangeView(+d, ext, o.lastReal)[0]) < DAY * 3);
                b.classList.toggle("active", on);
            });
            if (o.onview) o.onview(view ? view.slice() : null);
        }

        // ----- barre de périodes (axe du temps seulement)
        function syncMode() {
            bar.querySelectorAll("button[data-mode]").forEach(function (b) {
                var on = b.getAttribute("data-mode") === mode;
                b.classList.toggle("active", on); b.setAttribute("aria-pressed", on ? "true" : "false");
            });
        }
        function buildRanges() {
            if (!(timeAxis && (o.ranges || hasOhlc))) return;
            bar.textContent = "";
            bar.className = "pp-ranges";
            if (o.ranges) {
                var box = el("div", "preview-range-buttons"), total = span() / DAY;
                [["1m", 30], ["3m", 91], ["6m", 182], ["ytd", 0], ["1y", 365], ["5y", 1826]].forEach(function (r) {
                    if (r[0] === "ytd") {
                        var from = rangeView(0, ext, o.lastReal)[0];
                        if (total < 100 || from <= ext[0]) return;
                        var by = el("button", "range-btn", { type: "button", "data-ytd": "1", text: tr("chart_range_ytd", "YTD") });
                        by.addEventListener("click", function () { setView(from, ext[1], false); });
                        box.appendChild(by);
                        return;
                    }
                    if (r[1] >= total * 0.9) return;
                    var b = el("button", "range-btn", { type: "button", "data-days": String(r[1]), text: tr("chart_range_" + r[0], r[0].toUpperCase()) });
                    b.addEventListener("click", function () { var v = rangeView(r[1], ext, o.lastReal); setView(v[0], v[1], false); });
                    box.appendChild(b);
                });
                var all = el("button", "range-btn", { type: "button", "data-days": "all", text: tr("chart_range_all", "All") });
                all.addEventListener("click", resetView);
                box.appendChild(all);
                bar.appendChild(box);
            }
            if (hasOhlc) {
                var modeBox = el("div", "segmented pp-mode", { role: "group", "aria-label": tr("chart_mode", "Display") });
                [["line", tr("chart_mode_line", "Line")], ["candle", tr("chart_mode_candle", "Candles")]].forEach(function (m) {
                    var bm = el("button", "range-btn", { type: "button", "data-mode": m[0], text: m[1] });
                    bm.addEventListener("click", function () { mode = m[0]; syncMode(); schedule(); });
                    modeBox.appendChild(bm);
                });
                bar.appendChild(modeBox);
                syncMode();
            }
        }
        buildRanges();

        function dotOf(s) {                                   // pastille de légende : la couleur et la forme de la courbe
            var dot = el("span", "pp-dot", s.shape ? { "data-shape": s.shape } : {});
            dot.style.background = color(s.color);
            return dot;
        }
        function buildLegend() {
            legend.textContent = "";
            var show = o.legend === true || (o.legend === "auto" && !isBar && series.length > 1 && series.every(function (s) { return s.name; }));
            legend.hidden = !show;
            if (!show) return;
            series.forEach(function (s) {
                var b = el("button", "pp-legend-item", { type: "button", "aria-pressed": s.hidden ? "false" : "true", title: tr("chart_toggle_series", "Show / hide this series") });
                var sw = dotOf(s);
                b.appendChild(sw); b.appendChild(el("span", null, { text: s.name }));
                b.addEventListener("click", function () { s.hidden = !s.hidden; b.setAttribute("aria-pressed", s.hidden ? "false" : "true"); schedule(); });
                legend.appendChild(b);
            });
        }
        buildLegend();

        // ----- interactions
        function pos(ev) { var r = over.getBoundingClientRect(); return { x: ev.clientX - r.left, y: ev.clientY - r.top }; }
        function inPlot(p) { return geo && p.x >= geo.padL && p.x <= geo.padL + geo.pw && p.y >= geo.padT && p.y <= geo.padT + (geo.hit || geo.ph); }
        function xAt(px) { return geo.vx0 + (px - geo.padL) / geo.pw * (geo.vx1 - geo.vx0); }
        function broadcast(x) {                           // groupe `sync` : tous les graphiques qui le portent montrent la même date sous le curseur
            peersOf(syncGroups, o.sync, api).forEach(function (peer) { peer.setGuide(x); });
        }

        over.addEventListener("pointermove", function (ev) {
            var p = pos(ev);
            if (ev.pointerType === "touch") { touchMove(ev, p); return; }
            if (drag) {
                if (drag.mode === "pan") {
                    var dx = (p.x - drag.last) / geo.pw * (geo.vx1 - geo.vx0);
                    drag.last = p.x; setView(geo.vx0 - dx, geo.vx1 - dx, true);
                } else if (drag.mode === "select") { drag.x1 = p.x; if (Math.abs(drag.x1 - drag.x0) > 4) drag.moved = true; drawOver(); }
                return;
            }
            hover = inPlot(p) ? { px: p.x, py: p.y } : null; drawOver();
            broadcast(hover ? xAt(p.x) : null);
        });
        over.addEventListener("pointerdown", function (ev) {
            if ((!o.zoomable && !canPin) || !geo) return;
            var p = pos(ev);
            cursor = null;
            if (ev.pointerType === "touch") { touchDown(ev, p); return; }
            if (ev.button !== 0 || !inPlot(p)) return;
            over.setPointerCapture(ev.pointerId);
            drag = !o.zoomable ? { mode: "tap", x0: p.x, x1: p.x } : ev.shiftKey && view ? { mode: "pan", last: p.x } : { mode: "select", x0: p.x, x1: p.x, moved: false };
            hover = null;
        });
        over.addEventListener("pointerup", function (ev) {
            if (ev.pointerType === "touch") { touchUp(ev); return; }
            if (!drag) return;
            var d = drag; drag = null;
            if (d.mode === "select" && d.moved && geo) {
                var a = Math.max(geo.padL, Math.min(d.x0, d.x1)), b = Math.min(geo.padL + geo.pw, Math.max(d.x0, d.x1));
                if (b - a > 6) { setView(xAt(a), xAt(b), false); return; }
            } else if (d.mode !== "pan") {                     // un clic sans glisser
                var p = pos(ev);
                hover = inPlot(p) ? { px: p.x, py: p.y } : null;
                pinAt(d.x0);
                return;
            }
            drawOver();
        });
        over.addEventListener("pointercancel", function (ev) { delete pointers[ev.pointerId]; pinch = null; drag = null; tap = null; drawOver(); });
        over.addEventListener("pointerleave", function (ev) { if (ev.pointerType !== "touch" && !drag) { hover = null; drawOver(); broadcast(null); } });
        over.addEventListener("dblclick", function () { if (o.zoomable) resetView(); });
        over.addEventListener("wheel", function (ev) {
            if (!o.zoomable || !geo) return;
            var p = pos(ev);
            if (ev.ctrlKey || ev.metaKey) {
                ev.preventDefault();
                zoomBy(ev.deltaY < 0 ? 0.8 : 1.25, inPlot(p) ? xAt(p.x) : undefined);
            } else if (ev.shiftKey || Math.abs(ev.deltaX) > Math.abs(ev.deltaY)) {
                if (!view) return;                                    // rien à déplacer : la page défile
                ev.preventDefault();
                panBy((ev.deltaX || ev.deltaY) > 0 ? 0.15 : -0.15);
            }
        }, { passive: false });
        over.addEventListener("keydown", function (ev) {
            var k = ev.key, handled = true;
            if (!isBar && (k === "ArrowLeft" || k === "ArrowRight") && (ev.shiftKey || !view)) moveCursor(k === "ArrowLeft" ? -1 : 1);
            else if (canPin && (k === "Enter" || k === " ") && cursor !== null) { pinAt(geo.X(cursor)); speak(); }
            else if (k === "Escape" && pins.length) { clearPins(); drawOver(); say.textContent = ""; }
            else if (!o.zoomable) handled = false;
            else if (k === "+" || k === "=") zoomBy(0.7);
            else if (k === "-" || k === "_") zoomBy(1 / 0.7);
            else if (k === "ArrowLeft") panBy(-0.2);
            else if (k === "ArrowRight") panBy(0.2);
            else if (k === "Home" || k === "Escape" || k === "0") resetView();
            else handled = false;
            if (handled) ev.preventDefault();
        });
        over.addEventListener("blur", function () { if (cursor !== null) { cursor = null; hover = null; drawOver(); broadcast(null); } });
        // tactile : un appui bref épingle ; un doigt déplace la fenêtre zoomée (le défilement vertical de la page reste libre : touch-action: pan-y), deux doigts pincent
        function touchDown(ev, p) {
            pointers[ev.pointerId] = p;
            var ids = Object.keys(pointers);
            if (ids.length === 2) { var a = pointers[ids[0]], b = pointers[ids[1]]; pinch = { d: Math.abs(a.x - b.x) || 1, c: (a.x + b.x) / 2 }; }
            else hover = inPlot(p) ? { px: p.x, py: p.y } : null;
            tap = ids.length === 1 && inPlot(p) ? { x: p.x, y: p.y, at: Date.now() } : null;
            if (ids.length === 1) { try { over.setPointerCapture(ev.pointerId); } catch (e) { /* pointeur déjà relâché */ } pointers[ev.pointerId].last = p.x; }
            drawOver();
        }
        function touchMove(ev, p) {
            if (!pointers[ev.pointerId]) return;
            if (tap && Math.abs(p.x - tap.x) + Math.abs(p.y - tap.y) > 10) tap = null;
            if (!o.zoomable) return;
            var prev = pointers[ev.pointerId]; pointers[ev.pointerId] = { x: p.x, y: p.y, last: prev.x };
            var ids = Object.keys(pointers);
            if (ids.length === 2 && pinch) {
                var a = pointers[ids[0]], b = pointers[ids[1]], d = Math.abs(a.x - b.x) || 1;
                zoomBy(pinch.d / d, xAt((a.x + b.x) / 2)); pinch.d = d;
            } else if (ids.length === 1) {
                if (view && Math.abs(p.x - prev.x) > 0) { var dx = (p.x - prev.x) / geo.pw * (geo.vx1 - geo.vx0); setView(geo.vx0 - dx, geo.vx1 - dx, true); }
                else { hover = inPlot(p) ? { px: p.x, py: p.y } : null; drawOver(); }
            }
        }
        function touchUp(ev) {
            delete pointers[ev.pointerId]; pinch = null;
            var t = tap; tap = null;
            if (t && Date.now() - t.at < 500) pinAt(t.x);
        }
        over.style.touchAction = "pan-y";

        bIn.addEventListener("click", function () { zoomBy(0.6); });
        bOut.addEventListener("click", function () { zoomBy(1 / 0.6); });
        bReset.addEventListener("click", resetView);

        var ro = root.ResizeObserver ? new root.ResizeObserver(function () { schedule(); }) : null;
        if (ro) ro.observe(stage);
        else root.addEventListener("resize", schedule);

        var api = {
            redraw: schedule, draw: draw,
            reset: resetView,
            getView: function () { return view ? view.slice() : null; },
            setView: function (a, b) { setView(a, b, false); },
            extent: function () { return ext.slice(); },
            zoomBy: zoomBy,
            setMode: function (m) { if (hasOhlc && (m === "line" || m === "candle")) { mode = m; syncMode(); schedule(); } },
            destroy: function () { destroyed = true; if (ro) ro.disconnect(); },
            setGuide: function (x) { guideX = x; if (!hover) drawOver(); },
            isStale: function () { return destroyed || (shown && !host.isConnected); },
            host: host,
        };
        if (o.initialDays && timeAxis && span() > o.initialDays * DAY * 1.15) setView(rangeView(o.initialDays, ext, o.lastReal)[0], ext[1], false);   // vue de départ : les N derniers jours
        live = live.filter(function (c) { return !c.isStale(); });      // élague les graphiques d'une analyse remplacée (détachés après avoir été affichés)
        live.push(api);
        if (o.sync) { syncGroups[o.sync] = (syncGroups[o.sync] || []).filter(function (c) { return !c.isStale(); }); syncGroups[o.sync].push(api); }
        schedule();
        return api;
    }

    function normalise(o, isBar) {
        if (isBar) {
            var n = o.values.length, xs = [];
            for (var i = 0; i < n; i++) xs.push(i);
            return [{ name: o.name || "", color: "--brand", width: 1, xs: xs, ys: o.values, hidden: false }];
        }
        return (o.series || []).map(function (s) {
            return { name: s.name || "", color: s.color || "--brand", width: s.width || 1.8, dash: s.dash || null, hidden: false,
                     xs: s.xs || o.xs, ys: s.ys || s.values };
        });
    }
    function extent(series, isBar) {
        if (isBar) return [-0.5, series[0].xs.length - 0.5];
        var lo = Infinity, hi = -Infinity;
        series.forEach(function (s) {
            for (var i = 0; i < s.xs.length; i++) {
                var yv = s.ys[i];
                if (yv === null || yv === undefined || !isFinite(yv)) continue;
                if (s.xs[i] < lo) lo = s.xs[i];
                break;
            }
            for (var j = s.xs.length - 1; j >= 0; j--) {
                var yw = s.ys[j];
                if (yw === null || yw === undefined || !isFinite(yw)) continue;
                if (s.xs[j] > hi) hi = s.xs[j];
                break;
            }
        });
        if (!isFinite(lo)) return [0, 1];
        if (lo === hi) { lo -= 1; hi += 1; }
        return [lo, hi];
    }

    if (root.addEventListener) {
        root.addEventListener("patrick:themechange", function (ev) {
            live = live.filter(function (c) { return !c.isStale(); });
            live.forEach(function (c) { if (ev.detail && ev.detail.now) c.draw(); else c.redraw(); });
        });
    }

    var api = { create: create, parseDate: parseDate, _internals: { visibleMarkers: visibleMarkers, peersOf: peersOf, lowerBound: lowerBound, upperBound: upperBound, nearestIndex: nearestIndex, niceTicks: niceTicks, decimalsFor: decimalsFor, timeTicks: timeTicks, decimate: decimate, yExtent: yExtent, withAlpha: withAlpha, windowChange: windowChange, spreadLabels: spreadLabels, measure: measure, seriesShapes: seriesShapes, seriesTable: seriesTable, isSystemColor: isSystemColor, candleExtent: candleExtent, yearStart: yearStart, rangeView: rangeView, seriesCsv: seriesCsv } };
    if (typeof module !== "undefined" && module.exports) module.exports = api;
    root.PatrickPlot = api;
})(typeof window !== "undefined" ? window : globalThis);
