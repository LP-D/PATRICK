/* Page Exploration : sélection d'actifs, appels /api/exploration/<étude>, graphiques SVG sans dépendance.
   L'état de la page (sélection, période, onglet, réglages) est écrit dans son adresse, repris à la visite suivante et rangé dans l'historique
   (exploration_state.js, stockage de ce navigateur). Un réglage d'AFFICHAGE redessine le résultat déjà reçu ; un réglage de calcul le redemande.
   Les couleurs viennent des variables CSS (thème clair/sombre sans redessin). Chaque résultat est affiché avec son nombre
   d'observations ; les notes interprétatives sont des `.hint` repliées derrière un « ? » par help.js. */
(function () {
    "use strict";

    var C = window.PatrickCharts;
    var tr = C.tr, fmtStr = C.fmtStr, num = C.num, pct = C.pct, pval = C.pval, h = C.h, s = C.s, chip = C.chip, note = C.note;
    var table = C.table, numCell = C.numCell, ST = window.PatrickExplorationState;
    // Taille des graphiques au choix de l'utilisateur : une seule échelle pour toute la page.
    var SCALE = { compact: 0.7, normal: 1, large: 1.8 };
    function sized(make, usual) {
        return function (o) {
            o.height = Math.round((o.height || usual) * (SCALE[prefs.size] || 1));
            return make(o);
        };
    }
    var lineChart = sized(C.lineChart, 240), barChart = sized(C.barChart, 200);
    function $(id) { return document.getElementById(id); }
    var prefs = { auto: true, size: "normal" };
    var PN = window.PatrickNames || { label: function (s) { return s; }, name: function (s) { return s; }, tip: function () { return ""; } };

    // ------------------------------------------------------------------ matrices
    // Grille commune des matrices : une case se lit au survol ou aux flèches (ligne de lecture sous la grille) et s'ouvre au clic ou avec Entrée.
    // `o.cell(i, j)` -> { fill, opacity, text } ; `o.read(i, j)` -> texte lu ; `o.open(i, j)` -> ouvre le couple.
    function gridSvg(syms, o) {
        var labels = syms.map(function (sym) { return PN.name(sym); }), n = labels.length;
        var cs = Math.max(18, Math.min(46, Math.floor(560 / n))) * (prefs.size === "large" ? 1.35 : 1);
        // axes : noms raccourcis (le nom complet est dans la ligne de lecture)
        var axis = labels.map(function (l) { return l.length > 22 ? l.slice(0, 21) + "…" : l; });
        var longest = axis.reduce(function (m, l) { return Math.max(m, l.length); }, 0);
        var ml = Math.min(150, longest * 6.4 + 12), mt = ml;
        var W = ml + n * cs + 8, H = mt + n * cs + 8;
        var svg = s("svg", { viewBox: "0 0 " + W + " " + H, width: W, height: H, class: "exp-heat", role: "group", tabindex: "0",
            "aria-label": fmtStr(tr("exp_chart_aria"), { t: o.title }) + ". " + tr("exp_cell_help") });
        var rows = [], cols = [];
        labels.forEach(function (lab, i) {
            rows.push(svg.appendChild(s("text", { x: ml - 6, y: mt + i * cs + cs / 2 + 3.5, "text-anchor": "end", class: "exp-axis", text: axis[i] })));
            cols.push(svg.appendChild(s("text", { x: 0, y: 0, class: "exp-axis", text: axis[i], transform: "translate(" + (ml + i * cs + cs / 2 + 3.5) + "," + (mt - 6) + ") rotate(-90)" })));
        });
        for (var i = 0; i < n; i++) for (var j = 0; j < n; j++) {
            var c = i === j ? { fill: "var(--surface-3)", opacity: 1 } : o.cell(i, j);
            svg.appendChild(s("rect", { x: ml + j * cs + 1, y: mt + i * cs + 1, width: cs - 2, height: cs - 2, rx: 3, fill: c.fill, "fill-opacity": c.opacity,
                "data-i": i, "data-j": j, class: i === j ? "" : "exp-hit" }));
            if (c.text && cs >= 28) svg.appendChild(s("text", { x: ml + j * cs + cs / 2, y: mt + i * cs + cs / 2 + 3.5, "text-anchor": "middle", class: "exp-cell", text: c.text }));
        }
        var ring = svg.appendChild(s("rect", { width: cs, height: cs, rx: 4, class: "exp-ring", visibility: "hidden" }));
        var idle = tr("exp_cell_help"), read = h("p", { class: "exp-meta exp-read", role: "status", "data-keep": "", text: idle }), at = null;
        function mark(i, j) {
            at = i === null || i === j ? null : [i, j];
            ring.setAttribute("visibility", i === null ? "hidden" : "visible");
            if (i !== null) { ring.setAttribute("x", ml + j * cs); ring.setAttribute("y", mt + i * cs); }
            rows.forEach(function (el, k) { el.classList.toggle("on", k === i); });
            cols.forEach(function (el, k) { el.classList.toggle("on", k === j); });
            read.textContent = i === null ? idle : (i === j ? labels[i] : o.read(i, j));
        }
        function open() { if (at) o.open(at[0], at[1]); }
        svg.addEventListener("mousemove", function (ev) {
            var d = ev.target.dataset;
            if (d && d.i !== undefined && (!at || at[0] !== +d.i || at[1] !== +d.j)) mark(+d.i, +d.j);
        });
        svg.addEventListener("mouseleave", function () { mark(null, null); });
        svg.addEventListener("click", function (ev) {
            var d = ev.target.dataset;
            if (d && d.i !== undefined) { mark(+d.i, +d.j); open(); }
        });
        var pos = [0, Math.min(1, n - 1)];
        svg.addEventListener("focus", function () { if (svg.matches(":focus-visible")) mark(pos[0], pos[1]); });
        svg.addEventListener("blur", function () { mark(null, null); });
        svg.addEventListener("keydown", function (ev) {
            var move = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }[ev.key];
            if (move) {
                ev.preventDefault();
                pos = [Math.max(0, Math.min(n - 1, pos[0] + move[0])), Math.max(0, Math.min(n - 1, pos[1] + move[1]))];
                mark(pos[0], pos[1]);
            } else if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); mark(pos[0], pos[1]); open(); }
        });
        return h("div", {}, [h("div", { class: "exp-heat-wrap" }, [svg]), read]);
    }

    // Affichage choisi pour une matrice (macro `matrix_view` du gabarit).
    function readView(prefix) {
        return { view: $(prefix + "-view").value, order: $(prefix + "-order").value, only: $(prefix + "-only").value, min: parseFloat($(prefix + "-min").value) || 0,
            values: $(prefix + "-values").checked };
    }
    function order(syms, how) {
        var idx = syms.map(function (_, i) { return i; }), chosen = selected();
        if (how === "alpha") idx.sort(function (i, j) { return PN.name(syms[i]).localeCompare(PN.name(syms[j])); });
        if (how === "selection") idx.sort(function (i, j) { return chosen.indexOf(syms[i]) - chosen.indexOf(syms[j]); });
        return idx;
    }

    // Matrice carrée en cases colorées. `o.symbol` : grandeur lue (ρ pour une corrélation) ; `o.title` : nom de l'étude ; `o.view` : affichage choisi.
    function heatmap(res, o) {
        o = o || {};
        var symbol = o.symbol || "ρ", v = o.view || { order: "cluster", min: 0, values: true }, idx = order(res.labels, v.order);
        var syms = idx.map(function (i) { return res.labels[i]; });
        function rho(i, j) { return res.matrix[idx[i]][idx[j]]; }
        function sig(i, j) { return res.significant ? res.significant[idx[i]][idx[j]] : true; }
        return gridSvg(syms, {
            title: o.title || tr("exp_tab_corr"),
            cell: function (i, j) {
                var r = rho(i, j), hidden = r === null || Math.abs(r) < v.min;
                return { fill: hidden ? "var(--surface-2)" : (r >= 0 ? "var(--brand)" : "var(--neg)"),
                    opacity: hidden ? 0.5 : Math.min(1, Math.abs(r) * 1.05) * (sig(i, j) === false ? 0.28 : 1),
                    text: v.values && !hidden ? num(r, 2).replace("-", "−") : "" };
            },
            read: function (i, j) { return pairLabel(syms[i], syms[j]) + " : " + symbol + " = " + num(rho(i, j), 2) + (sig(i, j) === false ? " (" + tr("exp_nonsig") + ")" : ""); },
            open: function (i, j) { openPair(syms[i], syms[j]); },
        });
    }

    // Les mêmes couples en classement : du lien le plus fort au plus faible, pour toute la sélection ou pour un seul actif.
    var RANK_MAX = 200;
    function ranking(res, o) {
        var rows = [], v = o.view;
        res.labels.forEach(function (a, i) {
            res.labels.forEach(function (b, j) {
                var r = res.matrix[i][j];
                if (j <= i || r === null || Math.abs(r) < v.min || (v.only && a !== v.only && b !== v.only)) return;
                rows.push({ a: v.only === b ? b : a, b: v.only === b ? a : b, r: r, sig: res.significant ? res.significant[i][j] : null });
            });
        });
        if (!rows.length) return h("p", { class: "hint", "data-keep": "", text: tr("exp_rank_none") });
        rows.sort(function (x, y) { return Math.abs(y.r) - Math.abs(x.r); });
        var box = h("div", {}, [table([tr("exp_dep_col_pair"), o.symbol || "ρ", tr("exp_rank_strength"), tr("exp_rank_sig")], rows.slice(0, RANK_MAX).map(function (r) {
            var bar = h("i", { class: r.r < 0 ? "neg" : "" });
            bar.style.width = Math.min(100, Math.abs(r.r) * 100) + "%";
            return [{ cell: pairButton(r.a, r.b) }, numCell(num(r.r, 2), r.r), { cell: h("span", { class: "exp-bar", "aria-hidden": "true" }, [bar]) },
                r.sig === null ? "—" : { cell: r.sig ? chip(tr("exp_sig"), "ok") : chip(tr("exp_nonsig"), "neutral") }];
        }))]);
        if (rows.length > RANK_MAX) box.appendChild(h("p", { class: "exp-meta", text: fmtStr(tr("exp_rank_cap"), { n: RANK_MAX, total: rows.length }) }));
        return box;
    }
    function matrixOr(res, o) { return o.view.view === "rank" ? ranking(res, o) : heatmap(res, o); }

    function pairButton(a, b, text) {
        var btn = h("button", { type: "button", class: "exp-open", title: tr("exp_open_pair"), text: text || pairLabel(a, b) });
        btn.addEventListener("click", function () { openPair(a, b); });
        return btn;
    }
    function openPair(a, b) {
        setPair(a, b);
        loaded.link = undefined;
        showPanel("link");
        $("exp-tab-link").focus({ preventScroll: true });
        $("exp-panel-link").scrollIntoView({ block: "start" });
    }

    // Matrice « qui mène qui » : ligne = cause, colonne = effet ; case pleine = lien significatif (plus foncée = p corrigée plus petite).
    function grangerHeat(res) {
        return gridSvg(res.labels, {
            title: tr("exp_gm_title"),
            cell: function (i, j) {
                var q = res.p_adj[i][j], sig = res.significant[i][j] === true;
                return { fill: sig ? "var(--brand)" : "var(--surface-2)", opacity: sig ? 0.4 + 0.6 * Math.min(1, -Math.log10(Math.max(q === null ? 1 : q, 1e-12)) / 8) : 0.8 };
            },
            read: function (i, j) {
                var g = res.gain[i][j];
                return fmtStr(tr("exp_gm_cell"), { a: PN.name(res.labels[i]), b: PN.name(res.labels[j]), q: pval(res.p_adj[i][j]), g: g === null ? "—" : pct(g, 2) });
            },
            open: function (i, j) { openPair(res.labels[i], res.labels[j]); },
        });
    }

    // ------------------------------------------------------------------ état
    var assets = $("exp-assets"), MAX = parseInt($("exp-picker").dataset.max, 10);
    var runId = 0, loaded = {}, activePanel = "overview", lastMeta = null, years = 5, pairState = { a: "", b: "" }, restoring = false;
    var NEED_TWO = { corr: true, dep: true, link: true, struct: true, multi: true };

    // Stockage du navigateur : refusé ou plein, la page marche sans mémoire.
    function read(key) { try { return JSON.parse(localStorage.getItem("patrick.exploration." + key)); } catch (e) { return null; } }
    function write(key, value) { try { localStorage.setItem("patrick.exploration." + key, JSON.stringify(value)); return true; } catch (e) { return false; } }

    function selected() { return Array.prototype.filter.call(assets.options, function (o) { return o.selected; }).map(function (o) { return o.value; }); }
    function select(syms) { Array.prototype.forEach.call(assets.options, function (o) { o.selected = syms.indexOf(o.value) >= 0; }); }

    // Liste à cases, construite sur la liste d'origine (qui reste la source : elle marche seule sans script) : un clic par actif, sans Ctrl.
    var picks = [];
    function buildPicker() {
        var list = $("exp-list");
        Array.prototype.forEach.call(assets.querySelectorAll("optgroup"), function (group) {
            var count = h("span", { class: "exp-group-n" }), body = h("div", { class: "exp-group-items" });
            var all = h("button", { type: "button", class: "queue-action", text: tr("exp_group_all") });
            var details = h("details", { class: "exp-group" }, [h("summary", {}, [h("span", { text: group.label }), count]), body]);
            var entry = { details: details, count: count, all: all, items: [], wasOpen: false };
            body.appendChild(all);
            Array.prototype.forEach.call(group.children, function (o) {
                var box = h("input", { type: "checkbox" }), row = h("label", { class: "exp-item", title: o.value }, [box, h("span", { text: o.textContent }), h("small", { text: o.value })]);
                box.addEventListener("change", function () { o.selected = box.checked; onSelectionChange(); });
                entry.items.push({ option: o, box: box, row: row });
                body.appendChild(row);
            });
            all.addEventListener("click", function () {
                var shown = entry.items.filter(function (it) { return !it.row.hidden; });
                var on = !shown.every(function (it) { return it.option.selected; });
                shown.forEach(function (it) { it.option.selected = on; });
                onSelectionChange();
            });
            picks.push(entry);
            list.appendChild(details);
        });
        assets.hidden = true;
        list.hidden = false;
    }
    function syncPicker() {
        picks.forEach(function (g) {
            var n = 0;
            g.items.forEach(function (it) { it.box.checked = it.option.selected; if (it.option.selected) n += 1; });
            g.count.textContent = (n ? n + " / " : "") + g.items.length;
            g.count.classList.toggle("on", n > 0);
            g.all.textContent = tr(g.items.every(function (it) { return it.row.hidden || it.option.selected; }) ? "exp_group_none" : "exp_group_all");
        });
    }
    var filtering = false;
    function filterPicker() {
        var q = $("exp-filter").value.trim().toLowerCase(), found = 0;
        picks.forEach(function (g) {
            var n = 0;
            if (q && !filtering) g.wasOpen = g.details.open;
            g.items.forEach(function (it) { it.row.hidden = q !== "" && it.option.dataset.text.indexOf(q) < 0; if (!it.row.hidden) n += 1; });
            g.details.hidden = !n;
            if (q) g.details.open = n > 0; else if (filtering) g.details.open = g.wasOpen;
            found += n;
        });
        filtering = q !== "";
        syncPicker();
        $("exp-list").classList.toggle("is-empty", !found);
        $("exp-list").dataset.empty = tr("exp_filter_none");
    }

    function renderChips() {
        var box = $("exp-chips"), syms = selected();
        box.replaceChildren();
        syms.forEach(function (sym) {
            var b = h("button", { type: "button", class: "exp-chip-btn", title: sym, "aria-label": fmtStr(tr("exp_remove"), { s: PN.label(sym) }) }, [PN.label(sym) + " ×"]);
            b.addEventListener("click", function () {
                select(selected().filter(function (x) { return x !== sym; }));
                onSelectionChange();
                (box.querySelector("button") || $("exp-filter")).focus();
            });
            box.appendChild(b);
        });
        $("exp-count").textContent = syms.length ? fmtStr(tr("exp_selected"), { n: syms.length }) + " / " + MAX : tr("exp_none_selected");
    }

    function refreshAssetSelects(only) {
        var syms = only || selected();
        function fill(sel, first) {
            sel.replaceChildren();
            if (first) sel.appendChild(h("option", { value: "", text: first }));
            syms.forEach(function (sym) { sel.appendChild(h("option", { value: sym, text: PN.label(sym), title: sym })); });
        }
        document.querySelectorAll(".exp-asset-select, .exp-any-asset").forEach(function (sel) {
            var previous = sel.value;
            fill(sel, sel.dataset.none);
            if (previous && syms.indexOf(previous) >= 0) sel.value = previous;
        });
        setPair(pairState.a, pairState.b);
    }
    // Un seul couple A / B pour toute la page : le choisir dans un onglet le choisit partout. A et B ne sont jamais le même actif.
    function setPair(a, b) {
        var syms = Array.prototype.map.call($("exp-link-a").options, function (o) { return o.value; });
        if (syms.indexOf(a) < 0) a = syms.filter(function (x) { return x !== b; })[0] || "";
        if (syms.indexOf(b) < 0 || b === a) b = syms.filter(function (x) { return x !== a; })[0] || a;
        if (a !== pairState.a || b !== pairState.b) {
            Object.keys(loaded).forEach(function (key) { if (key !== activePanel && document.querySelector("#exp-panel-" + key + " [id$='-a']")) loaded[key] = undefined; });
        }
        pairState = { a: a, b: b };
        document.querySelectorAll(".exp-asset-select[id$='-a']").forEach(function (sel) { sel.value = a; });
        document.querySelectorAll(".exp-asset-select[id$='-b']").forEach(function (sel) { sel.value = b; });
    }

    var timer = 0;
    function later(fn, ms) { clearTimeout(timer); timer = setTimeout(fn, ms); }
    function onSelectionChange() {
        cancelAll(); renderChips(); syncPicker(); refreshAssetSelects(); syncFav();
        later(function () { if (prefs.auto && !restoring) runAll(); }, 900);
    }

    // Réglages d'onglet : tout champ d'un panneau, sauf les listes d'actifs du couple (gardées à part).
    function controls() {
        return Array.prototype.filter.call(document.querySelectorAll(".exp-panel .exp-params input[id], .exp-panel .exp-params select[id]"),
            function (el) { return !/-[ab]$/.test(el.id); });
    }
    function usual(el) {
        if (el.type === "checkbox") return el.defaultChecked ? "1" : "0";
        if (el.tagName !== "SELECT") return el.defaultValue;
        var marked = Array.prototype.filter.call(el.options, function (o) { return o.defaultSelected; })[0] || el.options[0];
        return marked ? marked.value : "";
    }
    function valueOf(el) { return el.type === "checkbox" ? (el.checked ? "1" : "0") : el.value; }
    function put(el, value) {
        if (el.type === "checkbox") { el.checked = value === "1"; return; }
        var before = el.value;
        el.value = value;
        if (el.tagName === "SELECT" ? el.selectedIndex < 0 : (el.value === "" || !el.checkValidity())) el.value = el.tagName === "SELECT" ? before : usual(el);
    }
    function state() {
        var params = {}, syms = selected();
        controls().forEach(function (el) { if (valueOf(el) !== usual(el)) params[el.id.slice(4)] = valueOf(el); });
        return ST.normal({ symbols: syms, years: years, start: $("exp-start").value, end: $("exp-end").value, freq: $("exp-freq").value,
            transform: $("exp-transform").value, tab: activePanel, a: pairState.a === syms[0] ? "" : pairState.a, b: pairState.b === syms[1] ? "" : pairState.b, params: params });
    }
    function setYears(value) {
        years = value;
        if (value !== null) $("exp-start").value = ST.startDate(value, new Date());
        document.querySelectorAll(".exp-period-btns .range-btn").forEach(function (b) {
            var on = value !== null && parseInt(b.dataset.years, 10) === value;
            b.classList.toggle("active", on);
            b.setAttribute("aria-pressed", on ? "true" : "false");
        });
    }
    function apply(st) {
        restoring = true;
        select(st.symbols);
        setYears(st.years);
        if (st.years === null) $("exp-start").value = st.start;
        $("exp-end").value = st.end;
        $("exp-freq").value = st.freq;
        $("exp-transform").value = st.transform;
        $("exp-pick").open = !selected().length;                      // une exploration reprise montre ses résultats d'abord
        $("exp-more").open = Boolean(st.end || st.transform !== "auto");
        pairState = { a: st.a, b: st.b };
        onSelectionChange();
        clearTimeout(timer);
        controls().forEach(function (el) { put(el, st.params[el.id.slice(4)] === undefined ? usual(el) : st.params[el.id.slice(4)]); });
        syncControls();
        restoring = false;
        loaded = {};
        showPanel(document.getElementById("exp-panel-" + st.tab) ? st.tab : "overview", true);
        if (selected().length) runAll();
    }
    // Réglages sans objet dans l'affichage choisi : cachés plutôt que grisés.
    function syncControls() {
        askNeeds();
        $("exp-ov-window-box").hidden = $("exp-ov-view").value !== "vol";
        document.querySelectorAll(".exp-view [data-when]").forEach(function (el) {
            el.hidden = el.closest(".exp-view").querySelector("select[id$='-view']").value !== el.dataset.when;
        });
    }

    // Adresse, reprise à la prochaine visite et ligne d'historique : mises à jour ensemble, une fois qu'un résultat est arrivé.
    function remember() {
        if (!lastMeta || lastMeta._run !== runId || restoring) return;
        var st = state(), q = ST.toQuery(st);
        window.history.replaceState(window.history.state, "", window.location.pathname + (q ? "?" + q : ""));
        write("last", st);
        history = ST.record(history, st, { n: lastMeta.n_obs, start: lastMeta.start, end: lastMeta.end }, Date.now());
        saveHistory();
    }

    // ------------------------------------------------------------------ historique
    var history = ST.sane(read("history"));
    function saveHistory() { write("history", history); renderHistory(); syncFav(); }
    function titleOf(e) {
        if (e.name) return e.name;
        var names = e.state.symbols.slice(0, 3).map(PN.name);
        return names.join(", ") + (e.state.symbols.length > 3 ? " + " + (e.state.symbols.length - 3) : "");
    }
    function periodOf(st) {
        var from = st.years === null ? st.start : tr(st.years ? "exp_p_" + st.years + "y" : "exp_p_max");
        return from + (st.end ? " → " + st.end : "");
    }
    function detailOf(st) { return [periodOf(st), tr("exp_freq_" + st.freq), $("exp-tab-" + st.tab) ? $("exp-tab-" + st.tab).textContent : ""].filter(Boolean).join(" · "); }
    function when(t) { return new Date(t).toLocaleString(document.documentElement.lang || "fr", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }); }
    function currentEntry() { var k = ST.key(state()); return history.filter(function (e) { return ST.key(e.state) === k; })[0]; }

    function renderHistory() {
        var list = $("exp-history-list"), q = $("exp-history-filter").value.trim().toLowerCase(), now = selected().length ? currentEntry() : null;
        $("exp-history-title").textContent = tr("exp_history") + " (" + history.length + ")";
        var shown = history.filter(function (e) {
            return !q || (titleOf(e) + " " + e.state.symbols.map(function (x) { return x + " " + PN.name(x); }).join(" ")).toLowerCase().indexOf(q) >= 0;
        });
        shown.sort(function (x, y) { return (y.fav ? 1 : 0) - (x.fav ? 1 : 0) || y.t - x.t; });
        $("exp-history-clear").hidden = !history.some(function (e) { return !e.fav; });
        list.replaceChildren();
        if (!shown.length) list.appendChild(h("li", { class: "hint", "data-keep": "", text: tr(q ? "exp_history_nomatch" : "exp_history_empty") }));
        shown.forEach(function (e) { list.appendChild(historyRow(e, e === now)); });
    }
    function historyRow(e, current) {
        var open = h("button", { type: "button", class: "exp-open", text: titleOf(e), title: e.state.symbols.map(PN.name).join(", ") });
        if (current) open.setAttribute("aria-current", "true");
        open.addEventListener("click", function () { apply(e.state); });
        function action(label, fn, pressed) {
            var b = h("button", { type: "button", class: "queue-action", text: label, "aria-label": label + " : " + titleOf(e) });
            if (pressed !== undefined) b.setAttribute("aria-pressed", pressed ? "true" : "false");
            b.addEventListener("click", fn);
            return b;
        }
        var row = h("li", { "data-id": e.id }, [h("div", { class: "exp-history-main" }, [open, h("small", { text: detailOf(e.state) + " · " + when(e.t) })]),
            h("div", { class: "exp-history-actions" }, [
                action(e.fav ? "★" : "☆", function () { history = ST.patch(history, e.id, { fav: !e.fav }); saveHistory(); refocus(e.id, 0); }, e.fav),
                action(tr("exp_rename"), function () { rename(row, open, e); }),
                action(tr("exp_delete"), function () { undoable(ST.remove(history, e.id), tr("exp_deleted")); }),
            ])]);
        row.querySelector(".exp-history-actions button").setAttribute("aria-label", tr("exp_fav_add") + " : " + titleOf(e));
        return row;
    }
    function refocus(id, i) { var row = $("exp-history-list").querySelector("[data-id='" + id + "']"); if (row) row.querySelectorAll(".exp-history-actions button")[i].focus(); }
    function rename(row, open, e) {
        var field = h("input", { type: "text", maxlength: "80", "aria-label": tr("exp_rename") }), over = false;
        field.value = titleOf(e);
        function end(keep) {
            if (over) return;
            over = true;
            var name = field.value.trim();
            if (keep && name !== titleOf(e)) history = ST.patch(history, e.id, { name: name });
            saveHistory();
            refocus(e.id, 1);
        }
        field.addEventListener("keydown", function (ev) {
            if (ev.key === "Enter") { ev.preventDefault(); end(true); } else if (ev.key === "Escape") { ev.stopPropagation(); end(false); }
        });
        field.addEventListener("blur", function () { end(true); });
        open.replaceWith(field);
        field.focus(); field.select();
    }
    // Suppression sans question, mais réversible : « Annuler » remet la liste telle qu'elle était.
    function undoable(next, text) {
        var before = history, undo = h("button", { type: "button", class: "queue-action", text: tr("exp_undo") });
        history = next;
        saveHistory();
        undo.addEventListener("click", function () { history = before; $("exp-history-msg").replaceChildren(); saveHistory(); $("exp-history-filter").focus(); });
        $("exp-history-msg").replaceChildren(text + " ", undo);
        undo.focus();
    }
    function syncFav() {
        var e = selected().length ? currentEntry() : null, b = $("exp-fav");
        b.disabled = !e;
        b.setAttribute("aria-pressed", e && e.fav ? "true" : "false");
        b.textContent = (e && e.fav ? "★ " : "☆ ") + tr(e && e.fav ? "exp_fav_on" : "exp_fav_add");
    }

    // ------------------------------------------------------------------ résultats gardés pour comparer (le temps de la visite)
    var pins = [], PINS_MAX = 8;
    function headingOf(out) {
        var el = out.previousElementSibling;
        while (el && !/^H[34]$/.test(el.tagName)) el = el.previousElementSibling;
        if (!el) el = $("exp-tab-" + out.closest(".exp-panel").id.replace("exp-panel-", ""));
        var copy = el.cloneNode(true);
        copy.querySelectorAll("button, .pop-content").forEach(function (n) { n.remove(); });
        return copy.textContent.trim();
    }
    function pinIt(out) {
        var last = out._last, st = state();
        if (pins.length >= PINS_MAX) pins.shift();
        pins.push({ title: headingOf(out), result: last.result, builder: last.builder,
            sub: [titleOf({ state: st }), periodOf(st), tr("exp_freq_" + (last.freq || st.freq))].concat(last.about || []).join(" · ") });
        renderPins();
    }
    function renderPins() {
        var grid = $("exp-pins-grid");
        $("exp-pins").hidden = !pins.length;
        grid.replaceChildren();
        pins.forEach(function (p) {
            var drop = h("button", { type: "button", class: "queue-action", text: tr("exp_pin_drop"), "aria-label": tr("exp_pin_drop") + " : " + p.title });
            drop.addEventListener("click", function () { pins.splice(pins.indexOf(p), 1); renderPins(); });
            if (!p.node) p.node = p.builder(p.result);
            grid.appendChild(h("article", { class: "exp-pin" }, [h("div", { class: "exp-pin-head" }, [h("h3", { text: p.title }), drop]), h("p", { class: "exp-meta", text: p.sub }), p.node]));
        });
    }

    // ------------------------------------------------------------------ API
    function baseParams() {
        var p = new URLSearchParams();
        p.set("symbols", selected().join(","));
        if ($("exp-start").value) p.set("start", $("exp-start").value);
        if ($("exp-end").value) p.set("end", $("exp-end").value);
        p.set("freq", $("exp-freq").value);
        p.set("transform", $("exp-transform").value);
        return p;
    }

    function api(study, extra, signal) {
        var p = baseParams();
        Object.keys(extra || {}).forEach(function (k) { p.set(k, extra[k]); });
        return fetch("/api/exploration/" + study + "?" + p.toString(), { headers: { Accept: "application/json" }, signal: signal })
            .then(function (r) { return r.json().catch(function () { return { error: tr("exp_load_error") }; }).then(function (body) { return { ok: r.ok, body: body }; }); })
            .then(function (res) {
                if (!res.ok) throw new Error((res.body && (res.body.error || res.body.detail)) || tr("exp_load_error"));
                if (!lastMeta || lastMeta._run !== runId) { lastMeta = res.body.meta; lastMeta._run = runId; showMeta(lastMeta); }
                return res.body.result;
            });
    }

    function showMeta(meta) {
        $("exp-status").textContent = fmtStr(tr("exp_status"), { n: meta.n_obs, start: meta.start, end: meta.end, k: meta.n_assets });
        var ul = $("exp-warnings");
        ul.replaceChildren();
        (meta.warnings || []).forEach(function (w) { ul.appendChild(h("li", { text: w })); });
        // Les listes A / B ne proposent que les actifs réellement chargés (un actif exclu y fabriquerait une erreur).
        var available = Object.keys(meta.transforms || {});
        if (available.length && available.length < selected().length) refreshAssetSelects(available);
        remember();
    }

    function paint(out, builder) {
        out._last = null;
        // D44 (200 idées) : un squelette de la taille du résultat plutôt qu'une ligne de texte, le temps du calcul
        out.replaceChildren(h("div", { class: "ra-skeleton exp-skeleton", role: "status", "aria-busy": "true", "aria-label": tr("exp_running") }, [
            h("p", { class: "exp-loading hint", text: tr("exp_running") }),
            h("div", { class: "skeleton-line sk-90" }), h("div", { class: "skeleton-line sk-70" }),
            h("div", { class: "skeleton-line sk-85" }), h("div", { class: "exp-skeleton-block" })]));
        return function (result) {
            out._last = { result: result, builder: builder, freq: lastMeta && lastMeta.freq, about: aboutOf(out) };
            redraw(out);
        };
    }
    // Redessine un résultat déjà reçu : changement d'affichage ou de taille, sans nouveau calcul.
    function redraw(out) {
        if (!out._last) return;
        var pin = h("button", { type: "button", class: "queue-action", text: tr("exp_pin"), "aria-label": tr("exp_pin") + " : " + headingOf(out) });
        pin.addEventListener("click", function () { pinIt(out); pin.textContent = tr("exp_pinned"); });
        out.replaceChildren(out._last.builder(out._last.result), h("div", { class: "exp-out-tools" }, [pin]));
        if (window.PatrickHelp) window.PatrickHelp.scan(out);
        if (anchor && out.closest(".exp-panel") === anchor.closest(".exp-panel")) anchor.scrollIntoView({ block: "start" });
    }
    // Section visée par une question : les résultats du dessus arrivent après et la poussent vers le bas, elle est donc remise en vue à
    // chaque arrivée, jusqu'au premier geste de l'utilisateur ou 15 secondes.
    var anchor = null, anchorTimer = 0;
    function release() { anchor = null; clearTimeout(anchorTimer); }
    function goTo(el) {
        release();
        anchor = el;
        anchorTimer = setTimeout(release, 15000);
        el.scrollIntoView({ block: "start" });
    }
    ["wheel", "touchstart", "pointerdown", "keydown"].forEach(function (type) { document.addEventListener(type, release, { passive: true, capture: true }); });
    // Réglages propres au résultat (« Fenêtre : 60 »), pour distinguer deux résultats gardés.
    function aboutOf(out) {
        var block = out.previousElementSibling;
        while (block && !(block.matches(".exp-params") && !block.matches(".exp-view"))) block = block.previousElementSibling;
        if (!block) return [];
        return Array.prototype.filter.call(block.querySelectorAll("select, input[type=number]"), function (el) { return el.value && !el.closest("label").hidden; })
            .map(function (el) { return el.tagName === "SELECT" ? el.selectedOptions[0].textContent : el.closest("label").firstChild.textContent.trim() + " " + el.value; });
    }
    function fail(out) {
        return function (err) { out._last = null; out.replaceChildren(h("p", { class: "banner banner-error", role: "alert", text: fmtStr(tr("exp_error"), { e: err.message }) })); };
    }
    // Une réponse n'est affichée que si aucune demande plus récente n'a été lancée pour la même zone (deux « Appliquer » rapprochés : la
    // réponse arrivée en dernier ne doit pas écraser la dernière demande).
    function job(outId, study, extra, builder) {
        var out = $(outId), seq = (out._seq = (out._seq || 0) + 1), done = paint(out, builder), failed = fail(out);
        if (out._abort) out._abort.abort();
        var abort = out._abort = new AbortController();
        return api(study, extra, abort.signal)
            .then(function (result) { if (out._seq === seq) done(result); })
            .catch(function (err) { if (out._seq === seq) failed(err); })
            .then(function () { if (out._abort === abort) out._abort = null; });
    }
    // RA35 : un réglage changé rend inutiles les calculs en cours qui en dépendent. La requête est coupée (le serveur ne lance pas une étude
    // que personne n'attend plus) et la zone le dit ; un résultat déjà affiché reste en place.
    function cancel(outs) {
        Array.prototype.forEach.call(outs, function (out) {
            if (!out._abort) return;
            out._seq += 1;
            out._abort.abort();
            out._abort = null;
            out._last = null;
            out.replaceChildren(h("p", { class: "hint", "data-keep": "", role: "status", text: tr("exp_cancelled") }));
            var panel = out.closest(".exp-panel");
            if (panel) loaded[panel.id.replace("exp-panel-", "")] = undefined;       // rouvrir l'onglet relance le calcul
        });
    }
    function cancelAll() { cancel(document.querySelectorAll(".exp-panel .exp-out")); }
    // Zones de résultat qui dépendent d'un bloc de réglages : celles qui le suivent, jusqu'au bloc suivant.
    function outputsOf(params) {
        if (params.dataset.scope === "panel") return params.closest(".exp-panel").querySelectorAll(".exp-out");
        var outs = [], el = params.nextElementSibling;
        while (el && !(el.classList.contains("exp-params") && !el.classList.contains("exp-view"))) {
            if (el.classList.contains("exp-out")) outs.push(el);
            el = el.nextElementSibling;
        }
        return outs;
    }
    function pair(prefix) {
        var a = $(prefix + "-a"), b = $(prefix + "-b");
        return { a: a ? a.value : "", b: b ? b.value : "" };
    }
    function needPair(outId, p) {
        if (!p.a || !p.b || p.a === p.b) {
            $(outId)._last = null;
            $(outId).replaceChildren(h("p", { class: "hint", "data-keep": "", text: tr("exp_pair_needs_two") }));
            return false;
        }
        return true;
    }

    // ------------------------------------------------------------------ rendus
    function pairList(title, rows) {
        if (!rows.length) return null;
        return h("div", { class: "exp-pairs" }, [h("h4", { text: title }), table(["", "ρ", "p"], rows.map(function (r) {
            return [{ cell: pairButton(r.a, r.b) }, numCell(num(r.rho, 2), r.rho), { cell: pval(r.p_adj), cls: "num pk-mono" }];
        }))]);
    }

    function renderCorrelation(res) {
        var box = h("div", {});
        var view = readView("exp-corr");
        box.appendChild(matrixOr(res, { view: view, title: tr("exp_tab_corr") }));
        var legend = h("div", { class: "exp-legend" }, [chip(tr("exp_legend_pos"), "pos"), chip(tr("exp_legend_neg"), "neg"),
            res.significant ? chip(tr("exp_legend_faded"), "faded") : null]);
        box.appendChild(legend);
        var meta = [fmtStr(tr("exp_obs"), { n: res.n_obs }), tr("exp_corr_mean_abs") + " " + num(res.mean_abs_corr, 2)];
        meta.push(res.significant ? fmtStr(tr("exp_corr_tests"), { n: res.n_tests }) : tr("exp_corr_no_sig"));
        box.appendChild(h("p", { class: "exp-meta", text: meta.join(" · ") }));
        var grid = h("div", { class: "exp-two" }, [pairList(tr("exp_corr_most_pos"), res.most_positive), pairList(tr("exp_corr_most_neg"), res.most_negative)]);
        if (view.view === "map") box.appendChild(grid);
        return box;
    }

    // Couleur d'une série : sa place dans la sélection (palette validée de 8 couleurs), puis un tireté différent quand la palette recommence.
    var DASHES = [null, "6 3", "2 3", "8 3 2 3", "1 4"];
    function renderOverview(res) {
        var box = h("div", {}), focus = $("exp-ov-focus").value, chosen = selected();
        var percent = res.view === "drawdown" || res.view === "vol";
        if (res.series.length) {
            box.appendChild(lineChart({ dates: res.dates, title: tr("exp_ov_" + res.view), height: 340, yFmt: percent ? function (v) { return pct(v, 1); } : undefined,
                hlines: res.view === "rebased" ? [{ y: 100, dash: "2 3" }] : [],
                series: res.series.map(function (sr) {
                    var i = Math.max(0, chosen.indexOf(sr.symbol)), other = focus && focus !== sr.symbol;
                    return { name: PN.name(sr.symbol), values: sr.values, color: other ? "--text-3" : "--ra-c" + (i % 8 + 1), width: other ? 0.8 : (focus ? 2.6 : 1.6),
                        dash: other ? null : DASHES[Math.floor(i / 8) % DASHES.length] };
                }) }));
        }
        var notes = [fmtStr(tr("exp_obs"), { n: res.n_obs })];
        if (res.step > 1) notes.push(fmtStr(tr("exp_ov_step"), { k: res.step }));
        box.appendChild(h("p", { class: "exp-meta", text: notes.join(" · ") }));
        if (res.skipped.length) box.appendChild(h("p", { class: "exp-meta" }, [chip(fmtStr(tr("exp_ov_skipped"), { s: res.skipped.map(PN.name).join(", ") }), "warn")]));
        var priced = res.rows.filter(function (r) { return r.price; });
        var annual = priced.filter(function (r) { return r.cagr !== null; });
        if (annual.length > 1) {
            box.appendChild(h("h4", { text: tr("exp_ov_map") }));
            box.appendChild(scatterPlot({ title: tr("exp_ov_map"), xLabel: tr("exp_col_vol"), yLabel: tr("exp_ov_cagr"), xFmt: function (v) { return pct(v, 0); }, yFmt: function (v) { return pct(v, 0); }, zero: true,
                points: annual.map(function (r) {
                    return { x: r.vol, y: r.cagr, label: annual.length <= 20 || focus === r.symbol ? PN.name(r.symbol) : "", on: focus === r.symbol, r: 5, color: "var(--ra-c" + (Math.max(0, chosen.indexOf(r.symbol)) % 8 + 1) + ")",
                        tip: PN.name(r.symbol) + " : " + tr("exp_ov_cagr") + " " + pct(r.cagr, 1) + ", " + tr("exp_col_vol") + " " + pct(r.vol, 1), open: function () { setFocus(r.symbol); } };
                }) }));
        }
        function maybe(v) { return v === null ? { cell: "—", cls: "num" } : numCell(pct(v, 1), v); }
        box.appendChild(table([tr("exp_col_asset"), tr("exp_ov_last"), tr("exp_ov_total"), tr("exp_ov_cagr"), tr("exp_col_vol"), tr("exp_col_dd")], res.rows.map(function (r) {
            var b = h("button", { type: "button", class: "exp-open", title: tr("exp_focus"), "aria-pressed": focus === r.symbol ? "true" : "false", text: PN.label(r.symbol) });
            b.addEventListener("click", function () { setFocus(r.symbol); });
            return [{ cell: b }, { cell: num(r.last, 2), cls: "num pk-mono" }, maybe(r.total), maybe(r.cagr), { cell: r.vol === null ? "—" : pct(r.vol, 1), cls: "num pk-mono" }, maybe(r.max_drawdown)];
        })));
        return box;
    }
    function setFocus(sym) {
        $("exp-ov-focus").value = $("exp-ov-focus").value === sym ? "" : sym;
        redraw($("exp-ov-out"));
        remember();
    }

    // Nuage de points : `points` = [{ x, y, tip, label, on, r, open }], `line` = { slope, intercept }. Le point le plus proche se lit au survol.
    function scatterPlot(o) {
        var k = SCALE[prefs.size] || 1, W = Math.round(640 * Math.max(1, Math.min(k, 1.5))), H = Math.round(320 * k), ml = 58, mr = 16, mt = 12, mb = 40;
        function range(get) {
            var v = o.points.map(get), lo = Math.min.apply(null, v), hi = Math.max.apply(null, v);
            if (o.zero) { lo = Math.min(lo, 0); hi = Math.max(hi, 0); }
            var gap = (hi - lo || Math.abs(hi) || 1) * 0.06;
            return [lo - gap, hi + gap];
        }
        var rx = range(function (p) { return p.x; }), ry = range(function (p) { return p.y; });
        function X(v) { return ml + (v - rx[0]) / (rx[1] - rx[0]) * (W - ml - mr); }
        function Y(v) { return H - mb - (v - ry[0]) / (ry[1] - ry[0]) * (H - mt - mb); }
        var svg = s("svg", { viewBox: "0 0 " + W + " " + H, class: "exp-scatter", role: "img", "aria-label": fmtStr(tr("exp_chart_aria"), { t: o.title }) });
        C.niceTicks(rx[0], rx[1], 7).forEach(function (v) {
            svg.appendChild(s("line", { x1: X(v), x2: X(v), y1: mt, y2: H - mb, class: v === 0 ? "exp-zero" : "exp-gridline" }));
            svg.appendChild(s("text", { x: X(v), y: H - mb + 14, "text-anchor": "middle", class: "exp-axis", text: o.xFmt(v) }));
        });
        C.niceTicks(ry[0], ry[1], 6).forEach(function (v) {
            svg.appendChild(s("line", { x1: ml, x2: W - mr, y1: Y(v), y2: Y(v), class: v === 0 ? "exp-zero" : "exp-gridline" }));
            svg.appendChild(s("text", { x: ml - 6, y: Y(v) + 4, "text-anchor": "end", class: "exp-axis", text: o.yFmt(v) }));
        });
        svg.appendChild(s("text", { x: (ml + W - mr) / 2, y: H - 6, "text-anchor": "middle", class: "exp-axis", text: o.xLabel }));
        svg.appendChild(s("text", { x: 0, y: 0, "text-anchor": "middle", class: "exp-axis", text: o.yLabel, transform: "translate(12," + (mt + (H - mt - mb) / 2) + ") rotate(-90)" }));
        var taken = [];
        // le point mis en avant est écrit en premier : son nom passe avant ceux de ses voisins
        o.points.slice().sort(function (p, q) { return p.label && q.label ? (q.on ? 1 : 0) - (p.on ? 1 : 0) : 0; }).forEach(function (p) {
            var dot = { cx: X(p.x), cy: Y(p.y), r: (p.r || 2.5) * (p.on ? 1.5 : 1), class: "exp-dot" + (p.on ? " on" : "") + (p.r ? " big" : "") };
            if (p.color) dot.fill = p.color;
            svg.appendChild(s("circle", dot));
            if (p.label) {
                // un nom qui en recouvrirait un autre n'est pas écrit : le survol le donne
                var name = p.label.length > 20 ? p.label.slice(0, 19) + "…" : p.label, wide = name.length * 7, left = X(p.x) + 9 + wide > W - mr;
                var x0 = left ? X(p.x) - 9 - wide : X(p.x) + 9, y0 = Y(p.y);
                if (taken.some(function (t) { return Math.abs(t[2] - y0) < 13 && x0 < t[1] && x0 + wide > t[0]; })) return;
                taken.push([x0, x0 + wide, y0]);
                svg.appendChild(s("text", { x: X(p.x) + (left ? -9 : 9), y: Y(p.y) + 4, "text-anchor": left ? "end" : "start", class: "exp-axis" + (p.on ? " on" : ""), text: name }));
            }
        });
        if (o.line) {
            // la droite est coupée au cadre : une pente forte ne sort pas du graphique
            var ends = [rx[0], rx[1]].map(function (x) {
                var y = o.line.intercept + o.line.slope * x, yy = Math.max(ry[0], Math.min(ry[1], y));
                return [y === yy ? x : (yy - o.line.intercept) / o.line.slope, yy];
            });
            svg.appendChild(s("line", { x1: X(ends[0][0]), y1: Y(ends[0][1]), x2: X(ends[1][0]), y2: Y(ends[1][1]), class: "exp-fit" }));
        }
        var halo = svg.appendChild(s("circle", { r: 7, class: "exp-ring", visibility: "hidden" })), idle = o.idle || tr("exp_dot_help"), near = null;
        var read = h("p", { class: "exp-meta exp-read", "data-keep": "", text: idle });
        svg.addEventListener("mousemove", function (ev) {
            var box = svg.getBoundingClientRect(), mx = (ev.clientX - box.left) * W / box.width, my = (ev.clientY - box.top) * H / box.height, best = 900;
            near = null;
            o.points.forEach(function (p) { var d = Math.pow(X(p.x) - mx, 2) + Math.pow(Y(p.y) - my, 2); if (d < best) { best = d; near = p; } });
            halo.setAttribute("visibility", near ? "visible" : "hidden");
            if (near) { halo.setAttribute("cx", X(near.x)); halo.setAttribute("cy", Y(near.y)); }
            read.textContent = near ? near.tip : idle;
            svg.classList.toggle("can-open", Boolean(near && near.open));
        });
        svg.addEventListener("mouseleave", function () { near = null; halo.setAttribute("visibility", "hidden"); read.textContent = idle; });
        svg.addEventListener("click", function () { if (near && near.open) near.open(); });
        return h("div", { class: "exp-scatter-wrap" }, [svg, read]);
    }

    function renderScatter(res) {
        function axis(name, percent) { return percent ? function (v) { return pct(v, name); } : function (v) { return num(v, 2); }; }
        var fa = axis(1, res.pct_a), fb = axis(1, res.pct_b), ta = axis(2, res.pct_a), tb = axis(2, res.pct_b), last = res.x.length - 1;
        var a = PN.name(res.a), b = PN.name(res.b);
        var box = h("div", {}, [scatterPlot({ title: tr("exp_scatter_title"), xLabel: a + (res.lag ? " " + fmtStr(tr("exp_scatter_before"), { k: res.lag }) : ""), yLabel: b, xFmt: fa, yFmt: fb,
            line: res.slope === null ? null : { slope: res.slope, intercept: res.intercept },
            points: res.x.map(function (x, i) { return { x: x, y: res.y[i], on: i === last, tip: res.dates[i] + " · " + a + " " + ta(x) + " · " + b + " " + tb(res.y[i]) }; }) })]);
        var meta = ["ρ = " + num(res.corr, 2), "R² = " + pct(res.r2, 0), tr("exp_scatter_slope") + " " + num(res.slope, 2), fmtStr(tr("exp_obs"), { n: res.n_obs })];
        if (res.n_shown < res.n_obs) meta.push(fmtStr(tr("exp_scatter_shown"), { n: res.n_shown }));
        box.appendChild(h("p", { class: "exp-meta", text: meta.join(" · ") }));
        return box;
    }

    function renderRolling(res) {
        var box = h("div", {});
        box.appendChild(lineChart({
            dates: res.dates, series: [{ values: res.values }], yMin: -1, yMax: 1, title: PN.label(res.a) + " × " + PN.label(res.b),
            band: [res.full_sample - res.noise_band, res.full_sample + res.noise_band],
            hlines: [{ y: res.full_sample, dash: "2 3" }, { y: 0, color: "var(--line-strong)", dash: "0" }],
        }));
        box.appendChild(h("p", { class: "exp-meta", text: [
            tr("exp_roll_full") + " " + num(res.full_sample, 2), tr("exp_roll_last") + " " + num(res.last, 2),
            tr("exp_roll_min") + " " + num(res.min, 2), tr("exp_roll_max") + " " + num(res.max, 2),
            tr("exp_roll_halves") + " " + num(res.first_half_mean, 2) + " → " + num(res.second_half_mean, 2),
            fmtStr(tr("exp_obs"), { n: res.n_obs })].join(" · ") }));
        return box;
    }

    function renderDescribe(res) {
        var headers = [tr("exp_col_asset"), tr("exp_col_mean"), tr("exp_col_vol"), tr("exp_col_skew"), tr("exp_col_kurt"), tr("exp_col_normal"),
            { text: tr("exp_col_var"), term: "exp_var_es" }, { text: tr("exp_col_es"), term: "exp_var_es" }, tr("exp_col_worst"), tr("exp_col_best"), tr("exp_col_dd"), tr("exp_col_pos"), tr("exp_col_ac1")];
        var rows = res.rows.map(function (r) {
            return [{ cell: PN.label(r.symbol) }, numCell(pct(r.mean_ann), r.mean_ann), { cell: pct(r.vol_ann), cls: "num pk-mono" },
                numCell(num(r.skew, 2), r.skew), { cell: num(r.excess_kurtosis, 2), cls: "num pk-mono" },
                { cell: chip(r.normal_rejected ? tr("exp_normal_rejected") : tr("exp_normal_kept"), r.normal_rejected ? "warn" : "ok") },
                numCell(pct(r.var95, 2), r.var95), numCell(pct(r.es95, 2), r.es95),
                numCell(pct(r.worst, 1), r.worst), numCell(pct(r.best, 1), r.best),
                r.max_drawdown === null ? { cell: "—", cls: "num" } : numCell(pct(r.max_drawdown, 1), r.max_drawdown),
                { cell: pct(r.pct_positive, 0), cls: "num pk-mono" }, numCell(num(r.autocorr_1, 2), r.autocorr_1)];
        });
        var box = h("div", {}, [table(headers, rows)]);
        box.appendChild(h("p", { class: "exp-meta", text: fmtStr(tr("exp_obs"), { n: res.n_obs }) }));
        return box;
    }

    function renderStationarity(res) {
        var headers = [tr("exp_col_asset"), { text: tr("exp_col_adf"), term: "exp_adf" }, { text: tr("exp_col_kpss"), term: "exp_kpss" }, tr("exp_col_level"), tr("exp_col_ret_stat"), { text: tr("exp_col_hurst"), term: "exp_hurst" }];
        var rows = res.rows.map(function (r) {
            if (r.error) return [{ cell: PN.label(r.symbol) }, { cell: r.error }, "", "", "", ""];
            var level = r.level_stationary ? chip(tr("exp_v_stationary"), "ok") : (r.level_unit_root ? chip(tr("exp_v_unit_root"), "warn") : chip(tr("exp_v_ambiguous"), "neutral"));
            var hurstKind = r.hurst_label === "random_walk" ? "neutral" : (r.hurst_label === "trending" ? "pos" : "neg");
            return [{ cell: PN.label(r.symbol) }, { cell: pval(r.adf_level_p), cls: "num pk-mono" }, { cell: pval(r.kpss_level_p), cls: "num pk-mono" },
                { cell: level }, { cell: chip(r.return_stationary ? tr("exp_v_stationary") : tr("exp_v_ambiguous"), r.return_stationary ? "ok" : "neutral") },
                { cell: h("span", {}, [num(r.hurst, 2) + " ", r.hurst === null ? "" : chip(tr("exp_h_" + r.hurst_label), hurstKind)]) }];
        });
        return h("div", {}, [table(headers, rows), h("p", { class: "exp-meta", text: fmtStr(tr("exp_obs"), { n: res.n_obs }) }), note(res.note || "")]);
    }

    function renderMemory(res) {
        var box = h("div", {});
        var labels = res.lags.map(String);
        [["exp_acf_returns", res.acf], ["exp_pacf_returns", res.pacf], ["exp_acf_squared", res.acf_squared]].forEach(function (pair) {
            box.appendChild(h("h4", { text: tr(pair[0]) }));
            box.appendChild(barChart({ values: pair[1], labels: labels, band: res.band, yMin: -0.3, yMax: 0.3, title: tr(pair[0]),
                strong: pair[1].map(function (v) { return Math.abs(v) > res.band; }) }));
        });
        var lb = function (obj) { return Object.keys(obj).map(function (k) { return tr("exp_lag") + " " + k + " : " + pval(obj[k]); }).join(" · "); };
        box.appendChild(table(["", ""], [
            [tr("exp_lb_returns"), { cell: h("span", {}, [lb(res.ljung_box_returns_p) + " ", chip(res.returns_autocorrelated ? tr("exp_v_autocorr") : tr("exp_v_no_autocorr"), res.returns_autocorrelated ? "warn" : "ok")]) }],
            [tr("exp_lb_squared"), { cell: lb(res.ljung_box_squared_p) }],
            [tr("exp_arch_lm"), { cell: h("span", {}, [pval(res.arch_lm_p) + " ", chip(res.volatility_clustering ? tr("exp_v_clustering") : tr("exp_v_no_clustering"), res.volatility_clustering ? "warn" : "ok")]) }],
        ]));
        box.appendChild(h("p", { class: "exp-meta", text: fmtStr(tr("exp_obs"), { n: res.n_obs }) }));
        return box;
    }

    function renderVarianceRatio(res) {
        var box = h("div", {});
        // la barre part de 1 (marche aléatoire) : au-dessus, les mouvements se prolongent ; en dessous, ils se corrigent
        box.appendChild(barChart({ values: res.rows.map(function (r) { return r.vr - 1; }), labels: res.rows.map(function (r) { return String(r.q); }),
            yMin: -0.5, yMax: 0.5, yFmt: function (v) { return num(1 + v, 2); }, title: tr("exp_vr_title"),
            strong: res.rows.map(function (r) { return r.significant === true; }) }));
        box.appendChild(table([tr("exp_vr_horizon"), tr("exp_vr_ratio"), tr("exp_vr_z"), tr("exp_col_p"), tr("exp_col_padj"), ""],
            res.rows.map(function (r) {
                return [{ cell: r.q, cls: "num" }, { cell: num(r.vr, 2), cls: "num pk-mono" }, numCell(num(r.z_robust, 2), r.z_robust),
                    { cell: pval(r.p_robust), cls: "num pk-mono" }, { cell: pval(r.p_adj), cls: "num pk-mono" },
                    { cell: r.significant ? chip(tr("exp_sig"), "pos") : "" }];
            })));
        var kind = res.verdict === "momentum" ? "pos" : (res.verdict === "mean_reversion" ? "neg" : "neutral");
        box.appendChild(h("p", { class: "exp-meta" }, [tr("exp_vr_joint") + " " + pval(res.joint_p) + " ", chip(tr("exp_vr_v_" + res.verdict), kind),
            " · " + fmtStr(tr("exp_obs"), { n: res.n_obs })]));
        return box;
    }

    function renderXcorr(res) {
        var box = h("div", {});
        box.appendChild(barChart({ values: res.values, labels: res.lags.map(String), band: res.band, yMin: -0.3, yMax: 0.3,
            strong: res.significant, title: tr("exp_xcorr_title") }));
        var meta = [tr("exp_xcorr_best") + " " + res.best_lag + " (ρ = " + num(res.best_value, 2) + ")",
            tr("exp_xcorr_zero") + " ρ = " + num(res.contemporaneous, 2)];
        if (res.portmanteau_valid && res.b_leads_p !== null && res.a_leads_p !== null) {
            meta.push(fmtStr(tr("exp_ccf_b_leads"), { a: PN.name(res.a), b: PN.name(res.b), p: pval(res.b_leads_p) }));
            meta.push(fmtStr(tr("exp_ccf_a_leads"), { a: PN.name(res.a), b: PN.name(res.b), p: pval(res.a_leads_p) }));
        }
        meta.push(fmtStr(tr("exp_obs"), { n: res.n_obs }));
        box.appendChild(h("p", { class: "exp-meta", text: meta.join(" · ") }));
        if (res.prewhitened) {
            var ar = res.ar_orders || {};
            box.appendChild(h("p", { class: "exp-meta", text: fmtStr(tr("exp_ccf_ar"), { a: PN.name(res.a), pa: ar[res.a], b: PN.name(res.b), pb: ar[res.b] }) }));
        } else {
            box.appendChild(h("p", { class: "exp-meta" }, [chip(tr("exp_ccf_raw_warn"), "warn")]));
        }
        return box;
    }

    function renderGranger(res) {
        function row(d) {
            return [{ cell: fmtStr(tr("exp_granger_dir"), { a: PN.name(d.cause), b: PN.name(d.effect) }), cls: "pk-mono" },
                { cell: d.order, cls: "num" }, { cell: pval(d.p_order), cls: "num pk-mono" }, { cell: pct(d.gain_order, 2), cls: "num pk-mono" },
                { cell: pval(d.p_bonferroni), cls: "num pk-mono" },
                { cell: chip(d.predictive ? tr("exp_v_predictive") : tr("exp_v_not_predictive"), d.predictive ? "pos" : "neutral") }];
        }
        var box = h("div", {}, [table(["", tr("exp_gr_order"), tr("exp_gr_p"), tr("exp_gr_gain"), tr("exp_gr_bonf"), ""], [row(res.a_to_b), row(res.b_to_a)])]);
        var meta = [fmtStr(tr("exp_obs"), { n: res.n_obs })];
        if (res.on === "abs") meta.push(tr("exp_gr_on_abs"));
        box.appendChild(h("p", { class: "exp-meta", text: meta.join(" · ") }));
        if (res.nonstationary && res.nonstationary.length) {
            box.appendChild(h("p", { class: "exp-meta" }, [chip(fmtStr(tr("exp_gr_nonstat"), { s: res.nonstationary.map(PN.label).join(", ") }), "warn")]));
        }
        return box;
    }

    // Dépendance non linéaire d'un couple, décalage par décalage (corrélation de distance ou information mutuelle).
    function renderDepPair(res) {
        var box = h("div", {});
        var title = tr(res.measure === "mi" ? "exp_mi_title" : "exp_dcor_title");
        box.appendChild(barChart({ values: res.values, labels: res.lags.map(String), yMin: 0, yMax: 0.3, strong: res.significant, title: title,
            hlines: [{ y: res.band, dash: "4 4" }], color: function () { return "var(--brand)"; } }));
        var maxPearson = Math.max.apply(null, res.pearson_abs.filter(function (v) { return v !== null; }));
        var meta = [tr("exp_xcorr_best") + " " + res.best_lag + " (" + num(res.best_value, 2) + ")", tr("exp_xcorr_zero") + " " + num(res.contemporaneous, 2),
            tr("exp_depp_threshold") + " " + num(res.band, 2), tr("exp_depp_pearson") + " " + num(maxPearson, 2)];
        box.appendChild(h("p", { class: "exp-meta", text: meta.join(" · ") }));
        var verdict = res.nonlinear_only ? chip(tr("exp_v_nonlinear_only"), "warn")
            : (res.contemporaneous_significant ? chip(tr("exp_v_linear_too"), "pos") : chip(tr("exp_v_no_link"), "neutral"));
        var line = [verdict, " " + fmtStr(tr("exp_obs"), { n: res.n_used })];
        if (res.windowed) line.push(" · " + fmtStr(tr("exp_depp_window"), { n: res.n_used, total: res.n_obs }));
        box.appendChild(h("p", { class: "exp-meta" }, line));
        return box;
    }

    function pairLabel(a, b) { return PN.name(a) + " × " + PN.name(b); }

    // Matrice de dépendance non linéaire de toute la sélection + les couples que Pearson ne voit pas.
    function renderDependence(res) {
        var box = h("div", {});
        var symbol = res.measure === "mi" ? "IC" : "dCor";
        var view = readView("exp-dep");
        box.appendChild(matrixOr(res, { view: view, symbol: symbol, title: tr(res.measure === "mi" ? "exp_m_mi" : "exp_m_dcor") }));
        box.appendChild(h("div", { class: "exp-legend" }, [res.significant ? chip(tr("exp_legend_faded"), "faded") : null]));
        var meta = [fmtStr(tr("exp_corr_tests"), { n: res.n_tests }),
            tr("exp_dep_mean") + " " + num(res.mean_dependence, 2) + " " + tr("exp_dep_mean_pearson") + " " + num(res.mean_abs_pearson, 2),
            fmtStr(tr("exp_obs"), { n: res.n_used })];
        if (res.windowed) meta.push(fmtStr(tr("exp_dep_window"), { n: res.n_used, total: res.n_obs }));
        box.appendChild(h("p", { class: "exp-meta", text: meta.join(" · ") }));
        function listing(title, rows, gap) {
            var headers = [tr("exp_dep_col_pair"), tr("exp_dep_col_value"), tr("exp_dep_col_pearson")];
            if (gap) headers.push(tr("exp_dep_col_gap"));
            headers.push(tr("exp_col_padj"));
            return h("div", { class: "exp-pairs" }, [h("h4", { text: title }), table(headers, rows.map(function (r) {
                var cells = [{ cell: pairButton(r.a, r.b) }, { cell: num(r.value, 2), cls: "num pk-mono" }, { cell: num(Math.abs(r.pearson), 2), cls: "num pk-mono" }];
                if (gap) cells.push(numCell(num(r.gap, 2), r.gap));
                cells.push({ cell: pval(r.p_adj), cls: "num pk-mono" });
                return cells;
            }))]);
        }
        var hidden = res.hidden.length ? listing(tr("exp_dep_hidden"), res.hidden, true)
            : h("div", { class: "exp-pairs" }, [h("h4", { text: tr("exp_dep_hidden") }), h("p", { class: "hint", "data-keep": "", text: tr("exp_dep_no_hidden") })]);
        box.appendChild(h("div", { class: "exp-two exp-two-wide" }, [listing(tr("exp_dep_strongest"), res.strongest, false), hidden]));
        return box;
    }

    // « Qui mène qui » : matrice de causalité de Granger, meneurs et liens significatifs.
    function renderGrangerMatrix(res) {
        var box = h("div", {});
        box.appendChild(grangerHeat(res));
        box.appendChild(h("div", { class: "exp-legend" }, [chip(tr("exp_gm_legend"), "pos")]));
        var meta = [fmtStr(tr("exp_gm_summary"), { e: res.n_edges, t: res.n_tests }), fmtStr(tr("exp_obs"), { n: res.n_obs })];
        if (res.on === "abs") meta.push(tr("exp_gr_on_abs"));
        box.appendChild(h("p", { class: "exp-meta", text: meta.join(" · ") }));
        if (!res.n_edges) { box.appendChild(h("p", { class: "hint", "data-keep": "", text: tr("exp_gm_none") })); return box; }
        var leaders = h("div", { class: "exp-pairs" }, [h("h4", { text: tr("exp_gm_leaders") }),
            table(["", tr("exp_gm_out"), tr("exp_gm_in"), tr("exp_gm_net")], res.leaders.filter(function (r) { return r.out || r.in; }).slice(0, 8).map(function (r) {
                return [{ cell: PN.name(r.symbol), cls: "pk-mono" }, { cell: r.out, cls: "num" }, { cell: r.in, cls: "num" }, numCell(String(r.net), r.net)];
            }))]);
        var edges = h("div", { class: "exp-pairs" }, [h("h4", { text: tr("exp_gm_edges") }),
            table([tr("exp_gm_col_link"), tr("exp_gm_col_order"), tr("exp_gm_col_q"), tr("exp_gm_col_gain")], res.edges.slice(0, 12).map(function (e) {
                return [{ cell: pairButton(e.cause, e.effect, fmtStr(tr("exp_granger_dir"), { a: PN.name(e.cause), b: PN.name(e.effect) })) }, { cell: e.order, cls: "num" },
                    { cell: pval(e.p_adj), cls: "num pk-mono" }, { cell: e.gain === null ? "—" : pct(e.gain, 2), cls: "num pk-mono" }];
            }))]);
        box.appendChild(h("div", { class: "exp-two exp-two-wide" }, [leaders, edges]));
        return box;
    }

    function renderCoint(res) {
        var box = h("div", {});
        box.appendChild(table(["", "", "", "", ""], [[
            { cell: chip(res.cointegrated ? tr("exp_v_cointegrated") : tr("exp_v_not_cointegrated"), res.cointegrated ? "pos" : "neutral") },
            tr("exp_coint_p") + " " + pval(res.p_value), tr("exp_coint_hedge") + " " + num(res.hedge_ratio, 2),
            tr("exp_coint_half") + " " + (res.half_life_periods === null ? "—" : num(res.half_life_periods, 1)),
            tr("exp_coint_z") + " " + num(res.last_zscore, 2)]]));
        box.appendChild(lineChart({ dates: res.dates, series: [{ values: res.zscore }], hlines: [{ y: 0, dash: "0", color: "var(--line-strong)" }, { y: 2 }, { y: -2 }],
            title: tr("exp_zscore"), yFmt: function (v) { return num(v, 1); } }));
        return box;
    }

    function renderTail(res) {
        function line(label, p, ratio, hits, n) {
            return [label, { cell: pct(p, 1), cls: "num pk-mono" }, { cell: num(ratio, 1) + " " + tr("exp_tail_ratio"), cls: "num pk-mono" }, { cell: hits + " / " + n, cls: "num pk-mono" }];
        }
        return h("div", {}, [table(["", "P(B | A)", "", ""], [
            line(tr("exp_tail_lower"), res.lower, res.lower_ratio, res.lower_hits, res.lower_n),
            line(tr("exp_tail_upper"), res.upper, res.upper_ratio, res.upper_hits, res.upper_n)]),
            h("p", { class: "exp-meta", text: [tr("exp_tail_q") + " " + pct(res.q, 0), tr("exp_tail_corr") + " " + num(res.pearson, 2), fmtStr(tr("exp_obs"), { n: res.n_obs })].join(" · ") }),
            note(res.note || "")]);
    }

    // `caption` : nom du tableau pour les lecteurs d'écran
    function named(node, caption) { node.querySelector("table").setAttribute("aria-label", caption); return node; }

    function renderCopulas(res) {
        var box = h("div", {});
        var best = res.chosen, lam = best ? pct(best.lower_tail, 0) : null;
        box.appendChild(h("p", { class: "exp-meta" }, [chip(fmtStr(tr("exp_cop_v_" + res.verdict), { l: lam }), res.verdict === "student" || res.verdict === "clayton" ? "warn" : "neutral")]));
        box.appendChild(named(table([tr("exp_cop_family"), tr("exp_cop_params"), "BIC", tr("exp_cop_low"), tr("exp_cop_high"), fmtStr(tr("exp_cop_joint"), { q: pct(res.q, 0) })], res.rows.map(function (r) {
            var name = tr("exp_cop_f_" + r.family);
            if (r.bic === null) return [name, { cell: tr("exp_cop_na") }, "—", "—", "—", "—"];
            var par = r.family === "clayton" ? "θ = " + num(r.params.theta, 2) : "ρ = " + num(r.params.rho, 2);
            if (r.family === "student") par += r.nu_at_bound ? ", ν > " + num(100, 0) : ", ν = " + num(r.params.nu, 1);
            return [name, { cell: par, cls: "num pk-mono" }, { cell: num(r.bic, 1), cls: "num pk-mono" }, { cell: pct(r.lower_tail, 0), cls: "num pk-mono" },
                { cell: pct(r.upper_tail, 0), cls: "num pk-mono" }, { cell: pct(r.joint_tail, 0), cls: "num pk-mono" }];
        })), tr("exp_cop_title")));
        box.appendChild(h("p", { class: "exp-meta", text: [fmtStr(tr("exp_cop_seen"), { l: pct(res.observed_lower, 0), u: pct(res.observed_upper, 0), n: res.observed_lower_n, q: pct(res.q, 0) }),
            "τ = " + num(res.kendall_tau, 2), fmtStr(tr("exp_obs"), { n: res.n_obs })].join(" · ") }));
        return box;
    }

    function renderHill(res) {
        return h("div", {}, [named(table([tr("exp_col_asset"), tr("exp_hill_side"), tr("exp_hill_alpha"), tr("exp_hill_ci"), tr("exp_hill_raw"), tr("exp_hill_k"), tr("exp_hill_read")], res.rows.map(function (r) {
            var side = tr("exp_hill_" + r.side);
            if (r.error) return [PN.label(r.symbol), side, { cell: r.error }, "", "", "", ""];
            var top = r.unbounded ? "∞" : num(r.high, 1);
            return [PN.label(r.symbol), side, { cell: r.alpha === null ? "∞" : num(r.alpha, 1), cls: "num pk-mono" }, { cell: r.low === null ? "—" : num(r.low, 1) + " – " + top, cls: "num pk-mono" },
                { cell: num(r.hill, 1), cls: "num pk-mono" }, { cell: r.k, cls: "num pk-mono" }, { cell: chip(tr("exp_hill_v_" + r.verdict), r.verdict === "heavy" ? "warn" : "neutral") }];
        })), tr("exp_hill_title")), h("p", { class: "exp-meta", text: fmtStr(tr("exp_obs"), { n: res.n_obs }) })]);
    }

    function renderPca(res) {
        var box = h("div", {});
        var labels = res.explained.map(function (_, i) { return "PC" + (i + 1); });
        box.appendChild(barChart({ values: res.explained, labels: labels, yMin: 0, yMax: 1, title: tr("exp_pca_explained"), yFmt: function (v) { return pct(v, 0); },
            color: function () { return "var(--brand)"; } }));
        box.appendChild(h("p", { class: "exp-meta", text: [tr("exp_pca_first") + " " + pct(res.first_factor_share, 0), tr("exp_pca_n80") + " " + res.n_for_80pct,
            fmtStr(tr("exp_obs"), { n: res.n_obs })].join(" · ") }));
        var parts = res.components.slice(0, 3).map(function (c) {
            return h("div", { class: "exp-comp" }, [h("h4", { text: fmtStr(tr("exp_pca_comp"), { k: c.component }) + " · " + pct(c.explained, 0) }),
                table(["", tr("exp_pca_loadings")], c.loadings.slice(0, 8).map(function (l) { return [{ cell: PN.label(l.symbol) }, numCell(num(l.loading, 2), l.loading)]; }))]);
        });
        box.appendChild(h("div", { class: "exp-three" }, parts));
        return box;
    }

    function renderBeta(res) {
        var box = h("div", {});
        box.appendChild(table(["", "", "", ""], [[
            tr("exp_beta") + " " + num(res.beta, 2) + " (p " + pval(res.beta_p) + ")",
            tr("exp_alpha_ann") + " " + pct(res.alpha_annualized, 1) + " (p " + pval(res.alpha_p) + ")", tr("exp_r2") + " " + num(res.r2, 2),
            fmtStr(tr("exp_obs"), { n: res.n_obs })]]));
        box.appendChild(h("h4", { text: tr("exp_rolling_beta") }));
        box.appendChild(lineChart({ dates: res.dates, series: [{ values: res.rolling_beta }], hlines: [{ y: res.beta }, { y: 1, dash: "1 3" }], title: tr("exp_rolling_beta") }));
        return box;
    }

    function renderSeason(res) {
        var box = h("div", {});
        [["wd", "exp_season_weekday"], ["mo", "exp_season_month"]].forEach(function (k) {
            var rows = res.rows.filter(function (r) { return r.kind === k[0]; });
            if (!rows.length) return;
            box.appendChild(h("h4", { text: tr(k[1]) + (res.omnibus_p && res.omnibus_p[k[0] === "wd" ? "weekday" : "month"] !== undefined
                ? " · " + tr("exp_season_omnibus") + " " + pval(res.omnibus_p[k[0] === "wd" ? "weekday" : "month"]) : "") }));
            box.appendChild(barChart({ values: rows.map(function (r) { return r.excess; }), labels: rows.map(function (r) { return r.group; }),
                strong: rows.map(function (r) { return r.significant === true; }), yFmt: function (v) { return pct(v, 2); }, title: tr(k[1]) }));
            box.appendChild(table([tr("exp_col_group"), tr("exp_col_n"), tr("exp_season_excess"), tr("exp_col_hit"), tr("exp_col_t"), tr("exp_col_p"), tr("exp_col_padj"), ""],
                rows.map(function (r) {
                    return [{ cell: r.group, cls: "pk-mono" }, { cell: r.n, cls: "num" }, numCell(pct(r.excess, 3), r.excess), { cell: pct(r.hit_rate, 0), cls: "num pk-mono" },
                        { cell: num(r.t, 2), cls: "num pk-mono" }, { cell: pval(r.p), cls: "num pk-mono" }, { cell: pval(r.p_adj), cls: "num pk-mono" },
                        { cell: r.significant ? chip(tr("exp_sig"), "pos") : "" }];
                })));
        });
        if (res.turn_of_month) {
            box.appendChild(h("p", { class: "exp-meta", text: tr("exp_season_tom") + " : " + fmtStr(tr("exp_season_tom_cmp"), {
                a: pct(res.turn_of_month.mean_turn, 3), b: pct(res.turn_of_month.mean_rest, 3) }) + " (" + res.turn_of_month.n_turn + ")" }));
        }
        box.appendChild(h("p", { class: "exp-meta", text: fmtStr(tr("exp_obs"), { n: res.n_obs }) }));
        return box;
    }

    // ------------------------------------------------------------------ multivarié : VAR et Johansen / VECM
    function renderVar(res) {
        var box = h("div", {});
        var names = res.names.map(function (sym) { return PN.label(sym); });
        box.appendChild(h("p", { class: "exp-meta", text: fmtStr(tr("exp_var_summary"), { p: res.order, n: res.n_obs, stable: tr(res.stable ? "exp_var_stable" : "exp_var_unstable") }) }));
        var j = res.names.indexOf($("exp-var-shock").value);
        if (j < 0) j = 0;
        var labels = res.irf.map(function (_, hh) { return "h" + hh; });      // « h0 », « h1 »… : jamais lus comme des dates par le graphique
        res.names.forEach(function (_, i) {
            function col(arr) { return arr.map(function (row) { return row[i][j]; }); }
            box.appendChild(lineChart({ dates: labels, title: fmtStr(tr("exp_var_irf"), { a: names[i], b: names[j] }), height: 170,
                series: [{ values: col(res.irf), color: "--brand" }, { values: col(res.irf_lower), color: "--text-3", width: 1, dash: "3 3" },
                    { values: col(res.irf_upper), color: "--text-3", width: 1, dash: "3 3" }],
                hlines: [{ y: 0, dash: "0", color: "var(--line-strong)" }], yFmt: function (v) { return num(v * 100, 2) + " %"; } }));
        });
        var last = res.fevd.length - 1;
        box.appendChild(h("h4", { text: fmtStr(tr("exp_var_fevd"), { h: res.fevd_horizons[last] }) }));
        box.appendChild(table([tr("exp_var_fevd_row")].concat(names.map(function (n) { return tr("exp_var_shock") + " " + n; })), res.fevd[last].map(function (row, i) {
            return [{ cell: names[i], cls: "pk-mono" }].concat(row.map(function (v) { return { cell: pct(v, 0), cls: "num pk-mono" }; }));
        })));
        box.appendChild(h("p", { class: "exp-meta", text: fmtStr(tr("exp_obs"), { n: res.n_obs }) }));
        return box;
    }

    function renderJohansen(res) {
        var box = h("div", {});
        var n = res.names.length, names = res.names.map(function (sym) { return PN.label(sym); });
        var key = res.rank === 0 ? "exp_joh_v_none" : (res.rank >= n ? "exp_joh_v_full" : "exp_joh_v_rank");
        box.appendChild(h("p", { class: "exp-meta" }, [chip(fmtStr(tr(key), { r: res.rank, n: n }), res.rank > 0 && res.rank < n ? "pos" : "neutral")]));
        box.appendChild(table([tr("exp_joh_rank_tested"), tr("exp_joh_trace"), tr("exp_joh_crit"), tr("exp_joh_reject")], res.rows.map(function (r) {
            return [{ cell: r.null_rank, cls: "num" }, { cell: num(r.trace, 2), cls: "num pk-mono" }, { cell: num(r.trace_crit_95, 2), cls: "num pk-mono" },
                { cell: r.trace > r.trace_crit_95 ? chip(tr("exp_sig"), "pos") : "" }];
        })));
        if (res.rank >= 1 && res.rank < n) {
            box.appendChild(h("h4", { text: tr("exp_joh_vector") }));
            box.appendChild(table(names, [res.vectors[0].map(function (v) { return numCell(num(v, 3), v); })]));
        }
        if (res.vecm) {
            var v = res.vecm;
            var speed = v.speed === null ? null : num(v.speed, 3);
            if (speed !== null) {
                box.appendChild(h("p", { class: "exp-meta", text: v.half_life === null ? fmtStr(tr("exp_vecm_nohalf"), { s: speed }) : fmtStr(tr("exp_vecm_speed"), { s: speed, h: num(v.half_life, 1) }) }));
            }
            box.appendChild(h("h4", { text: tr("exp_vecm_alpha") }));
            box.appendChild(table(["", "α", tr("exp_col_p")], v.alpha.map(function (row, i) {
                return [{ cell: names[i], cls: "pk-mono" }, numCell(num(row[0], 3), row[0]), { cell: pval(v.alpha_p[i][0]), cls: "num pk-mono" }];
            })));
            box.appendChild(lineChart({ dates: v.ect.dates, series: [{ values: v.ect.values, color: "--brand" }], hlines: [{ y: 0, dash: "0", color: "var(--line-strong)" }],
                title: tr("exp_vecm_ect"), yFmt: function (x) { return num(x, 3); } }));
        }
        box.appendChild(h("p", { class: "exp-meta", text: fmtStr(tr("exp_obs"), { n: res.n_obs }) }));
        return box;
    }

    // ------------------------------------------------------------------ multivarié : DCC-GARCH (au clic seulement : quelques secondes de calcul)
    var DCC_MAX_CHARTS = 6;
    function renderDcc(res) {
        var box = h("div", {}), label = {};
        res.names.forEach(function (sym) { label[sym] = PN.label(sym); });
        var dyn = res.verdict === "dynamic";
        box.appendChild(h("p", { class: "exp-meta" }, [chip(fmtStr(tr(dyn ? "exp_dcc_v_dynamic" : "exp_dcc_v_constant"), { d: num(res.delta_bic, 1) }), dyn ? "pos" : "neutral")]));
        var a = res.params.a, b = res.params.b;
        var facts = [fmtStr(tr("exp_dcc_ab"), { a: num(a.value, 3), b: num(b.value, 3), p: num(res.persistence, 3) })];
        if (res.half_life !== null) facts.push(fmtStr(tr("exp_dcc_halflife"), { h: num(res.half_life, 1) }));
        facts.push(fmtStr(tr("exp_obs"), { n: res.n_obs }));
        box.appendChild(h("p", { class: "exp-meta", text: facts.join(" · ") }));
        if (!res.converged) box.appendChild(note(fmtStr(tr("exp_dcc_not_converged"), { m: res.message || "" })));
        if (res.on_bound) box.appendChild(note(tr("exp_dcc_on_bound")));
        if (res.b_unidentified) box.appendChild(note(tr("exp_dcc_b_unidentified")));
        box.appendChild(table([tr("exp_dcc_col_param"), tr("exp_dcc_col_value"), tr("exp_dcc_col_se"), tr("exp_col_p")], [["a", a], ["b", b]].map(function (r) {
            return [{ cell: r[0], cls: "pk-mono" }, { cell: num(r[1].value, 4), cls: "num pk-mono" }, { cell: num(r[1].se, 4), cls: "num pk-mono" }, { cell: pval(r[1].p), cls: "num pk-mono" }];
        })));
        box.appendChild(note(tr("exp_dcc_se_note")));
        box.appendChild(h("h4", { text: tr("exp_dcc_pairs") }));
        function rho(v) { return numCell(num(v, 2), v); }
        box.appendChild(table([tr("exp_dcc_col_pair"), tr("exp_dcc_col_mean"), tr("exp_dcc_col_min"), tr("exp_dcc_col_max"), tr("exp_dcc_col_last"), tr("exp_dcc_col_next"), tr("exp_dcc_col_uncond")],
            res.pairs.map(function (p) {
                return [label[p.a] + " × " + label[p.b], rho(p.mean), rho(p.min), rho(p.max), rho(p.last), rho(p.next), rho(p.unconditional)];
            })));
        res.pairs.slice(0, DCC_MAX_CHARTS).forEach(function (p) {
            box.appendChild(lineChart({ dates: res.dates, title: fmtStr(tr("exp_dcc_pair_chart"), { a: label[p.a], b: label[p.b] }), height: 190,
                series: [{ name: tr("exp_dcc_s_dcc"), values: p.values, color: "--brand" }, { name: fmtStr(tr("exp_dcc_s_rolling"), { w: res.rolling }), values: p.rolling, color: "--text-3", width: 1 }],
                hlines: [{ y: p.unconditional, dash: "4 3", color: "var(--line-strong)" }], yFmt: function (v) { return num(v, 2); } }));
        });
        if (res.pairs.length > DCC_MAX_CHARTS) box.appendChild(note(fmtStr(tr("exp_dcc_max_pairs"), { k: DCC_MAX_CHARTS })));
        box.appendChild(h("h4", { text: tr("exp_dcc_matrix_last") }));
        box.appendChild(heatmap(res.matrix_last, { title: tr("exp_dcc_matrix_last") }));
        box.appendChild(h("h4", { text: tr("exp_dcc_matrix_next") }));
        box.appendChild(heatmap(res.matrix_next, { title: tr("exp_dcc_matrix_next") }));
        box.appendChild(h("h4", { text: tr("exp_dcc_univ") }));
        box.appendChild(table([tr("exp_dcc_col_series"), tr("exp_dcc_col_pers"), tr("exp_dcc_col_conv")], res.univariate.map(function (u) {
            return [{ cell: label[u.name] || u.name, cls: "pk-mono" }, { cell: num(u.persistence, 3), cls: "num pk-mono" },
                { cell: u.converged ? chip(tr("exp_dcc_conv_yes"), "pos") : chip(tr("exp_dcc_conv_no"), "neg") }];
        })));
        return box;
    }
    function loadDcc() {
        job("exp-dcc-out", "dcc", { model: $("exp-dcc-model").value, dist: $("exp-dcc-dist").value, window: $("exp-dcc-window").value }, renderDcc);
    }

    var ASK_FMT = { n1: function (v) { return num(v, 1); }, n2: function (v) { return num(v, 2); }, int: function (v) { return num(v, 0); },
        pct: function (v) { return pct(v, 1); }, p: pval };
    function renderAsk(res) {
        var box = h("div", {}), verdict = tr("exp_ask_v_" + res.verdict);
        box.appendChild(h("p", { class: "exp-meta" }, [chip(verdict, /_(yes|after)$/.test(res.verdict) ? "warn" : "neutral")]));
        var facts = res.p === null ? [] : [[tr("exp_col_p"), pval(res.p)], [fmtStr(tr("exp_ask_p_adj"), { n: res.n_tests }), pval(res.p_adj)]];
        res.facts.forEach(function (f) { facts.push([tr("exp_ask_f_" + f[0]), f[1] === null ? "—" : ASK_FMT[f[2]](f[1])]); });
        box.appendChild(named(table([tr("exp_dcc_col_param"), tr("exp_dcc_col_value")], facts.map(function (f) { return [f[0], { cell: f[1], cls: "num pk-mono" }]; })), verdict));
        if (res.chart) {
            var percent = res.kind === "response" || res.kind === "contagion";
            box.appendChild(lineChart({ dates: res.chart.x, title: tr("exp_ask_k_" + res.kind), height: 220,
                series: res.chart.series.map(function (s, i) { return { name: tr("exp_ask_s_" + s[0]), values: s[1], color: i ? "--text-3" : "--brand", width: i ? 1 : 1.6, dash: i ? "3 3" : null }; }),
                hlines: (res.chart.hlines || []).map(function (y) { return { y: y, dash: y ? "4 3" : "0", color: "var(--line-strong)" }; }),
                yFmt: function (v) { return percent ? pct(v, 1) : num(v, 2); } }));
        }
        if (res.episodes && res.episodes.length) {
            var rise = res.kind === "bubble";
            box.appendChild(table([tr("exp_ask_start"), tr("exp_ask_end")].concat(rise ? [tr("exp_ask_change")] : []), res.episodes.map(function (e) {
                return [{ cell: e.start, cls: "pk-mono" }, { cell: e.end || tr("exp_ask_open"), cls: "pk-mono" }].concat(rise ? [numCell(pct(e.change, 0), e.change)] : []);
            })));
        }
        if (res.net) {
            box.appendChild(table(["", tr("exp_ask_to"), tr("exp_ask_from"), tr("exp_gm_net")], res.net.map(function (r) {
                return [{ cell: PN.name(r.symbol), cls: "pk-mono" }, { cell: pct(r.to, 0), cls: "num pk-mono" }, { cell: pct(r.from, 0), cls: "num pk-mono" }, { cell: (r.net > 0 ? "+" : "") + pct(r.net, 0), cls: "num pk-mono" }];
            })));
        }
        if (res.weekly) box.appendChild(note(tr("exp_ask_weekly")));
        box.appendChild(note(tr("exp_ask_n_" + res.kind)));
        return box;
    }
    function askNeeds() {
        var kind = $("exp-ask-kind").value;
        [["exp-ask-a", kind === "contagion"], ["exp-ask-b", kind === "contagion" || kind === "bubble"]].forEach(function (f) { $(f[0]).closest("label").hidden = f[1]; });
        $("exp-ask-b").closest("label").nextElementSibling.hidden = kind === "contagion" || kind === "bubble";
    }
    function loadAsk() {
        var kind = $("exp-ask-kind").value, p = pair("exp-ask");
        if (kind === "bubble" || kind === "contagion" || needPair("exp-ask-out", p)) job("exp-ask-out", "ask", { kind: kind, a: p.a, b: p.b }, renderAsk);
    }

    // ------------------------------------------------------------------ onglets
    function loadPanel(key) {
        if (loaded[key] === runId) return;
        if (NEED_TWO[key] && selected().length < 2) {
            document.querySelectorAll("#exp-panel-" + key + " .exp-out").forEach(function (out) {
                out._last = null;
                out.replaceChildren(h("p", { class: "hint", "data-keep": "", text: tr("exp_need_two") }));
            });
            return;
        }
        loaded[key] = runId;
        if (key === "overview") {
            loadOverview();
        } else if (key === "corr") {
            loadCorrelation();
            loadRolling();
        } else if (key === "dep") {
            loadDependence();
            loadGrangerMatrix();
        } else if (key === "dist") {
            job("exp-dist-out", "describe", {}, renderDescribe);
            job("exp-hill-out", "tail_index", {}, renderHill);
        } else if (key === "memory") {
            job("exp-stat-out", "stationarity", {}, renderStationarity);
            loadMemory();
        } else if (key === "link") {
            loadLink();
        } else if (key === "struct") {
            job("exp-pca-out", "pca", {}, renderPca);
            loadBeta();
        } else if (key === "season") {
            loadSeason();
        } else if (key === "multi") {
            loadVar();
            loadJohansen();
        }
    }
    function loadOverview() { job("exp-ov-out", "overview", { view: $("exp-ov-view").value, window: $("exp-ov-window").value }, renderOverview); }
    function loadScatter() {
        var p = pair("exp-link");
        if (needPair("exp-scatter-out", p)) job("exp-scatter-out", "scatter", { a: p.a, b: p.b, lag: $("exp-scatter-lag").value }, renderScatter);
    }
    function loadVar() { job("exp-var-out", "var", { maxlag: $("exp-var-lags").value, periods: $("exp-var-periods").value }, renderVar); }
    function loadJohansen() { job("exp-joh-out", "johansen", { det_order: $("exp-joh-det").value, k_ar_diff: $("exp-joh-lags").value }, renderJohansen); }
    function loadCorrelation() {
        var method = $("exp-corr-method").value;
        if (method === "partial") job("exp-corr-out", "partial", {}, renderCorrelation);
        else job("exp-corr-out", "correlation", { method: method }, renderCorrelation);
    }
    function loadDependence() { job("exp-dep-out", "dependence", { measure: $("exp-dep-measure").value }, renderDependence); }
    function loadGrangerMatrix() {
        job("exp-gm-out", "granger_matrix", { maxlag: $("exp-gm-lags").value, on: $("exp-gm-on").value, scope: $("exp-gm-scope").value }, renderGrangerMatrix);
    }
    function loadRolling() {
        var p = pair("exp-roll");
        if (needPair("exp-roll-out", p)) job("exp-roll-out", "rolling", { a: p.a, b: p.b, window: $("exp-roll-window").value }, renderRolling);
    }
    function loadMemory() {
        var p = pair("exp-mem");
        if (p.a) {
            job("exp-mem-out", "memory", { a: p.a, nlags: $("exp-mem-lags").value }, renderMemory);
            job("exp-vr-out", "variance_ratio", { a: p.a }, renderVarianceRatio);
        }
    }
    function loadLink() {
        var p = pair("exp-link");
        if (!p.a || !p.b || p.a === p.b) {
            ["exp-scatter-out", "exp-xcorr-out", "exp-granger-out", "exp-dcor-out", "exp-mi-out", "exp-coint-out", "exp-tail-out", "exp-cop-out"].forEach(function (id) { needPair(id, p); });
            return;
        }
        loadScatter();
        var lags = $("exp-link-lags").value, basis = $("exp-link-basis").value;
        job("exp-xcorr-out", "leadlag", { a: p.a, b: p.b, maxlag: lags, basis: basis, prewhiten: $("exp-link-prewhiten").checked ? 1 : 0,
            method: $("exp-link-rank").checked ? "spearman" : "pearson" }, renderXcorr);
        job("exp-granger-out", "granger", { a: p.a, b: p.b, maxlag: Math.min(10, lags), on: basis === "abs" ? "abs" : "returns" }, renderGranger);
        ["dcor", "mi"].forEach(function (measure) {
            job("exp-" + measure + "-out", "dependence_pair", { a: p.a, b: p.b, measure: measure, maxlag: Math.min(20, lags) }, renderDepPair);
        });
        job("exp-coint-out", "cointegration", { a: p.a, b: p.b }, renderCoint);
        job("exp-tail-out", "tail", { a: p.a, b: p.b, q: $("exp-link-q").value }, renderTail);
        job("exp-cop-out", "copulas", { a: p.a, b: p.b }, renderCopulas);
    }
    function loadBeta() {
        var p = pair("exp-beta");
        if (needPair("exp-beta-out", p)) job("exp-beta-out", "beta", { a: p.a, b: p.b, window: $("exp-beta-window").value }, renderBeta);
    }
    function loadSeason() {
        var p = pair("exp-season");
        if (p.a) job("exp-season-out", "seasonality", { a: p.a }, renderSeason);
    }

    function showPanel(key, idle) {
        activePanel = key;
        document.querySelectorAll(".exp-tabs [role=tab]").forEach(function (tab) {
            var on = tab.dataset.panel === key;
            tab.setAttribute("aria-selected", on ? "true" : "false");
            tab.tabIndex = on ? 0 : -1;
        });
        document.querySelectorAll(".exp-panel").forEach(function (panel) { panel.hidden = panel.id !== "exp-panel-" + key; });
        if (idle) return;
        if (selected().length && selected().length <= MAX) loadPanel(key);
        remember();
    }

    function runAll() {
        var syms = selected();
        clearTimeout(timer);
        if (!syms.length) { $("exp-status").textContent = tr("exp_pick_one"); return; }
        if (syms.length > MAX) { $("exp-status").textContent = fmtStr(tr("exp_too_many"), { n: syms.length, max: MAX }); return; }
        cancelAll();
        runId += 1; loaded = {}; lastMeta = null;
        $("exp-status").textContent = tr("exp_running");
        $("exp-warnings").replaceChildren();
        ["exp-dcc-out", "exp-ask-out"].forEach(function (id) { $(id)._last = null; $(id).replaceChildren(); });      // calculés au clic seulement : le résultat d'une autre sélection ne reste pas affiché
        loadPanel(activePanel);
    }

    // ------------------------------------------------------------------ câblage
    // En phase de capture : l'annulation passe avant le relancement que certains réglages déclenchent eux-mêmes.
    document.addEventListener("change", function (ev) {
        if (["exp-filter", "exp-auto"].indexOf(ev.target.id) >= 0) return;
        if (ev.target.closest(".exp-select")) { cancelAll(); return; }
        var params = ev.target.closest(".exp-panel .exp-params");
        if (params && !params.matches(".exp-view") && ev.target.id !== "exp-var-shock") cancel(outputsOf(params));
    }, true);
    // Mise à jour automatique : un réglage d'onglet changé vaut un clic sur son « Appliquer » (la DCC et les études à la demande, longues, restent au clic).
    var blockTimer = 0;
    document.addEventListener("change", function (ev) {
        var el = ev.target, block = el.closest(".exp-panel .exp-params");
        if (!block) return;
        if (el.matches(".exp-asset-select[id$='-a']")) setPair(el.value, el.value === pairState.b ? pairState.a : pairState.b);
        else if (el.matches(".exp-asset-select[id$='-b']")) setPair(el.value === pairState.a ? pairState.b : pairState.a, el.value);
        syncControls();
        if (block.matches(".exp-view")) { redraw($(block.dataset.out)); remember(); return; }
        if (el.id === "exp-var-shock") { redraw($("exp-var-out")); remember(); return; }
        var run = block.querySelector("button[id$='-run']:not(#exp-dcc-run, #exp-ask-run)");
        if (el.type === "number" && !el.checkValidity()) return;
        clearTimeout(blockTimer);
        if (prefs.auto && run && selected().length) blockTimer = setTimeout(function () { run.click(); }, 250);
        remember();
    });
    document.querySelectorAll(".exp-view input[type=range]").forEach(function (el) {
        el.addEventListener("input", function () { el.title = num(parseFloat(el.value), 2); redraw($(el.closest(".exp-view").dataset.out)); });
    });
    document.querySelectorAll(".exp-swap").forEach(function (b) {
        b.addEventListener("click", function () {
            setPair(pairState.b, pairState.a);
            var run = b.closest(".exp-params").querySelector("button[id$='-run']");
            if (selected().length) run.click();
            remember();
        });
    });

    assets.addEventListener("change", onSelectionChange);
    $("exp-filter").addEventListener("input", filterPicker);
    // Entrée dans la recherche : coche le premier actif trouvé et vide le champ, prêt pour le suivant.
    $("exp-filter").addEventListener("keydown", function (ev) {
        if (ev.key !== "Enter" || !this.value.trim()) return;
        ev.preventDefault();
        var first = null;
        picks.forEach(function (g) { g.items.forEach(function (it) { if (!first && !it.row.hidden && !it.option.selected) first = it; }); });
        if (!first) return;
        first.option.selected = true;
        this.value = "";
        filterPicker();
        onSelectionChange();
    });
    $("exp-clear").addEventListener("click", function () { select([]); onSelectionChange(); });
    document.querySelectorAll("#exp-presets button[data-symbols]").forEach(function (b) {
        b.addEventListener("click", function () { select(b.dataset.symbols.split(",")); onSelectionChange(); });
    });
    function framed() { syncFav(); later(function () { if (prefs.auto && selected().length) runAll(); }, 400); }
    document.querySelectorAll(".exp-period-btns .range-btn").forEach(function (b) {
        b.addEventListener("click", function () { cancelAll(); $("exp-end").value = ""; setYears(parseInt(b.dataset.years, 10)); framed(); });
    });
    $("exp-start").addEventListener("change", function () { setYears(this.value ? null : 0); framed(); });
    ["exp-end", "exp-freq", "exp-transform"].forEach(function (id) { $(id).addEventListener("change", framed); });
    $("exp-run").addEventListener("click", runAll);

    function savePrefs() { write("prefs", prefs); }
    function syncAuto() { document.body.classList.toggle("exp-auto-on", prefs.auto); }
    $("exp-auto").addEventListener("change", function () { prefs.auto = this.checked; savePrefs(); syncAuto(); });
    function syncSize() { document.body.dataset.expSize = prefs.size; }
    $("exp-size").addEventListener("change", function () {
        prefs.size = this.value;
        savePrefs(); syncSize();
        document.querySelectorAll(".exp-panel .exp-out").forEach(redraw);
        pins.forEach(function (p) { p.node = null; });
        renderPins();
    });
    $("exp-question").addEventListener("change", function () {
        if (!this.value) return;
        var to = this.value.split(":"), el = $(to[1]);
        showPanel(to[0]);
        while (el.previousElementSibling && el.tagName !== "H3") el = el.previousElementSibling;
        goTo(el);
        this.value = "";
    });

    $("exp-fav").addEventListener("click", function () {
        var e = currentEntry();
        if (e) { history = ST.patch(history, e.id, { fav: !e.fav }); saveHistory(); }
    });
    $("exp-link-copy").addEventListener("click", function () {
        var b = this, q = ST.toQuery(state()), url = window.location.origin + window.location.pathname + (q ? "?" + q : "");
        function say(key) { b.textContent = tr(key); setTimeout(function () { b.textContent = tr("exp_copy_link"); }, 2000); }
        (navigator.clipboard ? navigator.clipboard.writeText(url) : Promise.reject()).then(function () { say("exp_copied"); }, function () { say("exp_copy_failed"); });
    });
    $("exp-history-filter").addEventListener("input", renderHistory);
    $("exp-history-clear").addEventListener("click", function () { undoable(ST.clearRecent(history), tr("exp_history_cleared")); });
    $("exp-pins-clear").addEventListener("click", function () { pins = []; renderPins(); });

    $("exp-ov-run").addEventListener("click", loadOverview);
    $("exp-scatter-run").addEventListener("click", loadScatter);
    $("exp-corr-method").addEventListener("change", function () { if (selected().length > 1) loadCorrelation(); });
    $("exp-dep-measure").addEventListener("change", function () { if (selected().length > 1) loadDependence(); });
    $("exp-gm-run").addEventListener("click", loadGrangerMatrix);
    $("exp-roll-run").addEventListener("click", loadRolling);
    $("exp-mem-run").addEventListener("click", loadMemory);
    $("exp-link-run").addEventListener("click", loadLink);
    $("exp-beta-run").addEventListener("click", loadBeta);
    $("exp-season-run").addEventListener("click", loadSeason);
    $("exp-var-run").addEventListener("click", loadVar);
    $("exp-joh-run").addEventListener("click", loadJohansen);
    $("exp-dcc-run").addEventListener("click", loadDcc);
    $("exp-ask-run").addEventListener("click", loadAsk);
    $("exp-ask-kind").addEventListener("change", askNeeds);
    document.querySelectorAll(".exp-tabs [role=tab]").forEach(function (tab, i, all) {
        tab.addEventListener("click", function () { showPanel(tab.dataset.panel); });
        tab.addEventListener("keydown", function (ev) {
            var next = ev.key === "ArrowRight" ? 1 : (ev.key === "ArrowLeft" ? -1 : 0);
            if (!next) return;
            ev.preventDefault();
            var target = all[(i + next + all.length) % all.length];
            target.focus(); showPanel(target.dataset.panel);
        });
    });

    // Départ : l'adresse d'abord (lien copié, volet), sinon la dernière exploration, sinon une page vide sur 5 ans.
    var kept = read("prefs") || {};
    prefs = { auto: kept.auto !== false, size: SCALE[kept.size] ? kept.size : "normal" };
    $("exp-auto").checked = prefs.auto;
    $("exp-size").value = prefs.size;
    syncAuto(); syncSize();
    buildPicker();
    var asked = ST.fromQuery(window.location.search), last = ST.normal(read("last"));
    $("exp-status").textContent = tr("exp_not_run");
    apply(asked.symbols.length || window.location.search.length > 1 ? asked : last);
    renderHistory();
})();
