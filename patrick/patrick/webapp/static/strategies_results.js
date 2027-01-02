/* Résultats d'une étude de stratégie (/strategies) : verdict, performance, opérations, risque, robustesse, comparaison. Chargé à la demande par
   `strategies.js` (PE5, docs/design/suivi-et-vitesse-ressentie.md) avec `chart_kit.js` ; fonctions pures (grille, CSV, nuage de points) testées sous Node. */
(function (root) {
    "use strict";
    var KIT = typeof module === "object" && module.exports ? require("./page_kit.js") : root.PatrickKit;
    var esc = KIT.esc;

    // Grille de sensibilité : lignes = valeurs du 2e paramètre (ou une seule ligne), colonnes = valeurs du 1er.
    function gridMatrix(grid, metric) {
        if (!grid || !grid.axes || !grid.axes.length) return null;
        var ax = grid.axes[0], ay = grid.axes[1] || null;
        var rows = (ay ? ay.values : [null]).map(function (yv) {
            return ax.values.map(function (xv) {
                var cell = grid.cells.filter(function (c) { return c.params[ax.param] === xv && (!ay || c.params[ay.param] === yv); })[0];
                return cell && cell[metric] !== undefined ? cell[metric] : null;
            });
        });
        var flat = [];
        rows.forEach(function (r) { r.forEach(function (v) { if (v !== null && isFinite(v)) flat.push(v); }); });
        return { x: ax, y: ay, rows: rows, min: flat.length ? Math.min.apply(null, flat) : 0, max: flat.length ? Math.max.apply(null, flat) : 0 };
    }

    // Intensité signée (−1..1) d'une valeur pour colorer une case : rapportée au plus grand écart à zéro.
    function signedIntensity(v, lo, hi) {
        if (v === null || v === undefined || !isFinite(v)) return 0;
        var m = Math.max(Math.abs(lo || 0), Math.abs(hi || 0));
        return m ? Math.max(-1, Math.min(1, v / m)) : 0;
    }

    function csvCell(v) {
        if (v === null || v === undefined) return "";
        var s = String(v);
        return /[";\n]/.test(s) ? "\"" + s.replace(/"/g, "\"\"") + "\"" : s;
    }
    function toCsv(rows) { return rows.map(function (r) { return r.map(csvCell).join(";"); }).join("\r\n"); }

    function tradesCsv(trades) {
        return toCsv([["symbol", "side", "entry", "entry_price", "exit", "exit_price", "days", "return", "mfe", "mae", "pnl", "costs", "reason"]].concat(trades.map(function (x) {
            return [x.symbol, x.side, x.entry, x.entry_price, x.exit || "", x.exit_price, x.days, x.return, x.mfe, x.mae, x.pnl, x.costs, x.reason];
        })));
    }

    function verdictTone(state) { return state === "robust" ? "ok" : (state === "fragile" ? "warning" : "error"); }
    function checkTone(ok) { return ok === true ? "ok" : (ok === false ? "error" : "disabled"); }

    // Valeur d'un résultat enregistré : « non calculé » si le champ n'existait pas encore quand l'étude a été enregistrée, sinon `format(valeur)`.
    function shown(obj, key, format, missing) { return !obj || obj[key] === undefined ? missing : format(obj[key]); }

    // Probabilité estimée par `n` tirages : aucun cas observé ne veut pas dire impossible, seulement plus rare que 1 sur n.
    function drawnShare(p, n) { return p === 0 && n ? { below: true, value: 1 / n } : { below: false, value: p }; }

    // Même valeur à l'arrondi machine près : une grille de 0 à 1 par pas de 0,1 contient 0,30000000000000004.
    function sameValue(a, b) { return a === b || (typeof a === "number" && typeof b === "number" && Math.abs(a - b) <= 1e-9 * Math.max(1, Math.abs(a))); }

    // Le réglage de l'étude fait-il partie des valeurs de la grille ? Sinon aucune case n'est marquée et la page le dit.
    function isOnGrid(grid, params) {
        return !!(grid && grid.axes && grid.axes.length) && grid.axes.every(function (a) { return a.values.some(function (v) { return sameValue(v, params[a.param]); }); });
    }

    // Courbe ramenée à 100 au premier point connu (comparaison de plusieurs études).
    function rebase(values) {
        var first = null;
        return values.map(function (v) {
            if (v === null || v === undefined || !isFinite(v)) return null;
            if (first === null) first = v;
            return first ? 100 * v / first : null;
        });
    }

    // Référence plus courte que l'étude : « since », « until » ou « between » (dates communes), « old » (étude enregistrée avant la correction), sinon null.
    // Dans une ancienne étude, une fin sans cours se reconnaît à une courbe restée plate plus de quatorze jours.
    function partialBenchmark(r) {
        var b = r.benchmark || {}, se = r.series || {}, c = se.benchmark, v = r.version || 0;
        if (c && c.length && v < 5) {
            var i = c.length - 1;
            while (i > 0 && c[i] !== null && c[i - 1] === c[i]) i--;
            if ((v < 4 && c[0] === null) || Date.parse(se.dates[c.length - 1]) - Date.parse(se.dates[i]) > 14 * 864e5) return "old";
        }
        return b.since && b.until ? "between" : (b.since ? "since" : (b.until ? "until" : null));
    }

    // AF13 : nuage de points en SVG. `points` : {x, y, label, tone} en fractions ; les deux axes contiennent zéro.
    function scatterSvg(points, o) {
        var W = o.width || 640, H = o.height || 320, L = 52, R = 12, T = 12, B = 44;
        var xs = points.map(function (p) { return p.x; }).concat([0]), ys = points.map(function (p) { return p.y; }).concat([0]);
        var x0 = Math.min.apply(null, xs), x1 = Math.max.apply(null, xs), y0 = Math.min.apply(null, ys), y1 = Math.max.apply(null, ys);
        var px = (x1 - x0 || 0.01) * 0.04, py = (y1 - y0 || 0.01) * 0.06;
        x0 -= px; x1 += px; y0 -= py; y1 += py;
        function X(v) { return (L + (v - x0) / (x1 - x0) * (W - L - R)).toFixed(1); }
        function Y(v) { return (T + (y1 - v) / (y1 - y0) * (H - T - B)).toFixed(1); }
        var out = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ' + W + " " + H + '" class="pl-scatter" role="img" aria-label="' + esc(o.title) + '">'];
        for (var i = 0; i <= 4; i++) {
            var xv = x0 + (x1 - x0) * i / 4, yv = y0 + (y1 - y0) * i / 4;
            out.push('<line class="pl-sc-grid" x1="' + L + '" x2="' + (W - R) + '" y1="' + Y(yv) + '" y2="' + Y(yv) + '"/>');
            out.push('<text class="pl-sc-tick" x="' + (L - 6) + '" y="' + Y(yv) + '" text-anchor="end" dominant-baseline="middle">' + esc(o.fmt(yv)) + "</text>");
            out.push('<text class="pl-sc-tick" x="' + X(xv) + '" y="' + (H - B + 16) + '" text-anchor="' + (i === 4 ? "end" : "middle") + '">' + esc(o.fmt(xv)) + "</text>");
        }
        out.push('<line x1="' + L + '" x2="' + (W - R) + '" y1="' + Y(0) + '" y2="' + Y(0) + '" stroke="var(--text-3)"/>');
        out.push('<text class="pl-sc-tick" x="' + (L + (W - L - R) / 2) + '" y="' + (H - 8) + '" text-anchor="middle">' + esc(o.xLabel) + "</text>");
        points.forEach(function (p) {
            // forme et couleur : rond = gagnante, croix = perdante
            var c = 'stroke="var(' + (p.y > 0 ? "--pos" : "--neg") + ')" ', x = parseFloat(X(p.x)), y = parseFloat(Y(p.y));
            out.push(p.y > 0 ? '<circle ' + c + 'fill="none" stroke-width="1.5" cx="' + x + '" cy="' + y + '" r="3.5"><title>' + esc(p.label) + "</title></circle>"
                : "<path " + c + 'stroke-width="1.5" d="M' + (x - 3) + " " + (y - 3) + "l6 6m0-6l-6 6\"><title>" + esc(p.label) + "</title></path>");
        });
        return out.join("") + "</svg>";
    }
    var api = { scatterSvg: scatterSvg, gridMatrix: gridMatrix, signedIntensity: signedIntensity, toCsv: toCsv, tradesCsv: tradesCsv, checkTone: checkTone,
                rebase: rebase, shown: shown, drawnShare: drawnShare, isOnGrid: isOnGrid, sameValue: sameValue, partialBenchmark: partialBenchmark, verdictTone: verdictTone };
    if (typeof module === "object" && module.exports) { module.exports = api; return; }

    // ------------------------------------------------------------------ affichage
    // `c` : ce que la page prête (état, éléments, textes, actions). Une seule vue par page ; `render()` dessine `c.state.result`.
    root.PatrickStrategiesResults = function (c) {
        var doc = root.document, state = c.state, els = c.els, t = c.t, h = c.h, hint = c.hint, table = c.table, cells = c.cells, clear = c.clear, badge = c.badge;
        var call = c.call, saveToLibrary = c.saveToLibrary, overlay = c.overlay, loadSpec = c.loadSpec, download = c.download, loadRun = c.loadRun, loadRuns = c.loadRuns;
        var operandText = c.operandText, groupText = c.groupText, RULE_KEYS = c.RULE_KEYS, fmt = KIT.num, pct = KIT.pct, num = KIT.num;
        var lang = doc.documentElement.lang || "fr";
        var PALETTE = ["--brand", "--pos", "--warn", "--neg", "--info", "--text-2", "--ra-c1", "--ra-c5"];
        function money(x) { return x === null || x === undefined || !isFinite(x) ? "—" : Math.round(x).toLocaleString(lang) + " €"; }
        // Explication longue : repliée derrière un « ? » par le système d'aide commun (help.js), après le titre qui la précède.
        function explain(text) { return h("p", { class: "hint", "data-st-explain": "", text: text }); }
        function foldExplanations(pane) {
            if (root.PatrickHelp) Array.prototype.forEach.call(pane.querySelectorAll("[data-st-explain]"), function (el) { root.PatrickHelp.scan(el); });
        }

        function paint(host, opts) {
            root.setTimeout(function () { if (root.PatrickPlot && host.isConnected) root.PatrickPlot.create(host, opts); }, 0);
            return host;
        }
        function chartBox(label, cls) { return h("div", { class: "st-chart " + (cls || ""), role: "img", "aria-label": label }); }

        function kpi(label, value, sub, tone) {
            return h("div", { class: "st-kpi" + (tone ? " st-kpi-" + tone : "") }, [h("span", { class: "st-kpi-l", text: label }), h("strong", { class: "st-kpi-v", text: value }), sub ? h("span", { class: "hint", text: sub }) : null]);
        }

        function verdictBlock(r) {
            var v = r.verdict;
            if (r.partial) return h("p", { class: "st-row", role: "status" }, [badge(t("st_partial_badge"), "warning"), h("span", { text: t(r.partial === "stopped" ? "st_partial_stopped" : "st_partial_line") })]);
            return h("div", { class: "st-verdict st-verdict-" + verdictTone(v.state) }, [
                h("div", { class: "st-verdict-h" }, [badge(t("st_v_" + v.state), verdictTone(v.state)), h("span", { text: t("st_v_" + v.state + "_d") })]),
                h("ul", { class: "st-checks" }, v.checks.map(function (c) {
                    return h("li", {}, [badge(c.ok === true ? "✓" : (c.ok === false ? "✗" : "–"), checkTone(c.ok)), " ", t("st_chk_" + c.key)]);
                }))]);
        }

        function fewTrades(r) {
            var ts = r.trade_stats || {};
            if (ts.independent === undefined || ts.independent >= ts.independent_min) return null;
            return h("p", { class: "st-row" }, [badge(t("st_few_badge"), "warning"), h("span", { text: t("st_few_line", { n: ts.independent, c: ts.count, m: ts.independent_min }) })]);
        }

        function benchNotice(r) {
            var kind = partialBenchmark(r);
            return kind ? hint(kind === "old" ? t("st_old_bench") : t("st_" + kind, { d: r.benchmark.since, e: r.benchmark.until })) : null;
        }

        function kpis(r) {
            var s = r.summary, b = r.benchmark && r.benchmark.metrics, ts = r.trade_stats || {};
            var same = b && r.benchmark.strategy;                              // référence plus courte que l'étude : la stratégie sur les mêmes dates
            function vs(key, f) { return !b ? "" : (same ? t("st_vs_bench_since", { s: f(same[key]), v: f(b[key]) }) : t("st_vs_bench", { v: f(b[key]) })); }
            return h("div", { class: "st-kpis" }, [
                kpi(t("st_k_pnl"), money(s.pnl), t("st_k_final", { v: money(s.final_equity) }), s.pnl >= 0 ? "pos" : "neg"),
                kpi(t("st_k_cagr"), pct(s.cagr), vs("cagr", pct)),
                kpi(t("st_k_sharpe"), num(s.sharpe), vs("sharpe", num)),
                kpi(t("st_k_mdd"), pct(s.max_dd), vs("max_dd", pct), "neg"),
                kpi(t("st_k_vol"), pct(s.vol), vs("vol", pct)),
                kpi(t("st_k_trades"), fmt(ts.count || 0, 0), ts.count ? t("st_k_winrate", { v: pct(ts.win_rate, 0) }) : ""),
                kpi(t("st_k_exposure"), pct(s.exposure, 0), t("st_k_invested", { v: pct(s.time_invested, 0) })),
                kpi(t("st_k_costs"), money(s.costs_total), t("st_k_costs_year", { v: pct(s.costs_annual_share, 2) }))]);
        }

        function tabs(r) {
            var names = ["perf", "trades", "risk", "robust", "compare"];
            return h("div", { class: "st-tabs", role: "tablist" }, names.map(function (n) {
                return h("button", { type: "button", role: "tab", class: "st-tab" + (state.tab === n ? " is-on" : ""), "aria-selected": state.tab === n ? "true" : "false",
                    text: t("st_tab_" + n), onclick: function () { state.tab = n; renderResult(); } });
            }));
        }

        function perfTab(r) {
            var se = r.series, xs = se.dates.map(function (d) { return Date.parse(d); });
            var cap = r.spec.capital;
            var useLog = state.logScale;
            function tr(v) { return v === null ? null : (useLog ? Math.log10(v) : v); }
            var series = [{ name: r.spec.name, color: "--brand", width: 2.2, values: se.equity.map(tr) }];
            if (se.benchmark) series.push({ name: t("st_bench") + " · " + r.benchmark.label, color: "--text-3", width: 1.4, dash: "5 4", values: se.benchmark.map(tr) });
            // D39 (2026-12-08) : la même stratégie sans aucun frais, en pointillés -- l'écart entre les deux courbes est ce que coûtent les ordres
            if (se.equity_gross) series.push({ name: t("st_before_costs"), color: "--pos", width: 1.3, dash: "2 3", values: se.equity_gross.map(tr) });
            var vlines = r.spec.oos_start ? [{ x: Date.parse(r.spec.oos_start), label: t("st_oos_line"), color: "--warn" }] : [];
            var eqHost = paint(chartBox(t("st_equity_h"), "st-chart-tall"), { type: "line", xKind: "time", xs: xs, series: series, height: 320, legend: true, markers: false, finance: false, vlines: vlines,
                yFmt: function (v, d) { return useLog ? money(Math.pow(10, v)) : money(v); }, tipFmt: function (v) { return useLog ? money(Math.pow(10, v)) : money(v); } });
            var ddSeries = [{ name: r.spec.name, color: "--neg", width: 1.6, values: se.drawdown.map(function (v) { return v * 100; }) }];
            if (se.bench_drawdown) ddSeries.push({ name: t("st_bench"), color: "--text-3", width: 1.2, dash: "5 4", values: se.bench_drawdown.map(function (v) { return v === null ? null : v * 100; }) });
            var ddHost = paint(chartBox(t("st_dd_h")), { type: "line", xKind: "time", xs: xs, series: ddSeries, height: 180, legend: true, markers: false, finance: false, vlines: vlines,
                yFmt: function (v, d) { return fmt(v, d) + " %"; }, tipFmt: function (v) { return fmt(v, 1) + " %"; } });
            var expHost = paint(chartBox(t("st_exposure_h")), { type: "line", xKind: "time", xs: xs, height: 160, legend: true, markers: false, finance: false,
                series: [{ name: t("st_gross"), color: "--brand", width: 1.4, values: se.gross.map(function (v) { return v * 100; }) }, { name: t("st_net"), color: "--pos", width: 1.4, values: se.net.map(function (v) { return v * 100; }) }],
                yFmt: function (v, d) { return fmt(v, d) + " %"; }, tipFmt: function (v) { return fmt(v, 0) + " %"; } });
            var annual = r.periodic.annual, years = Object.keys(annual);
            var annHost = paint(chartBox(t("st_annual_h")), { type: "bar", values: years.map(function (y) { return annual[y] === null ? null : annual[y] * 100; }), labels: years, height: 180,
                yFmt: function (v, d) { return fmt(v, d) + " %"; }, tipFmt: function (v) { return fmt(v, 1) + " %"; } });
            var ro = r.rolling;
            var rollHost = ro.dates.length ? paint(chartBox(t("st_rolling_h")), { type: "line", xKind: "time", xs: ro.dates.map(function (d) { return Date.parse(d); }), height: 180, legend: true, markers: false, finance: false,
                series: [{ name: t("st_roll_ret"), color: "--brand", width: 1.5, values: ro.ret.map(function (v) { return v === null ? null : v * 100; }) }],
                hlines: [{ y: 0 }], yFmt: function (v, d) { return fmt(v, d) + " %"; }, tipFmt: function (v) { return fmt(v, 1) + " %"; } }) : null;
            var al = r.allocation;
            var allocHost = al.symbols.length ? paint(chartBox(t("st_alloc_h")), { type: "line", xKind: "time", xs: al.dates.map(function (d) { return Date.parse(d); }), height: 200, legend: true, markers: false, finance: false,
                series: al.symbols.map(function (s, i) { return { name: s, color: PALETTE[i % PALETTE.length], width: 1.4, values: al.weights.map(function (row) { return row[i] * 100; }) }; }),
                yFmt: function (v, d) { return fmt(v, d) + " %"; }, tipFmt: function (v) { return fmt(v, 1) + " %"; } }) : null;
            var logToggle = h("label", { class: "st-check" }, [h("input", { type: "checkbox", checked: useLog, onchange: function (e) { state.logScale = e.target.checked; renderResult(); } }), t("st_log")]);
            return h("div", { class: "st-pane" }, [
                h("div", { class: "st-pane-h" }, [h("h3", { text: t("st_equity_h") }), logToggle]), eqHost, hint(t("st_equity_hint", { c: money(cap) })),
                se.equity_gross ? hint(t("st_before_costs_line", { g: money(se.equity_gross[se.equity_gross.length - 1]), n: money(se.equity[se.equity.length - 1]),
                    c: money(se.equity_gross[se.equity_gross.length - 1] - se.equity[se.equity.length - 1]) })) : null,
                h("h3", { text: t("st_dd_h") }), ddHost].concat(decompositionParts(r), [
                h("div", { class: "st-two" }, [h("div", {}, [h("h3", { text: t("st_annual_h") }), annHost]), h("div", {}, [h("h3", { text: t("st_exposure_h") }), expHost])]),
                h("h3", { text: t("st_monthly_h") }), monthlyTable(r.periodic),
                rollHost ? h("h3", { text: t("st_rolling_h") }) : null, rollHost,
                allocHost ? h("h3", { text: t("st_alloc_h") }) : null, allocHost, allocHost && al.other.some(function (v) { return v > 0.001; }) ? hint(t("st_alloc_other")) : null]));
        }

        // QT14 : quatre termes dont la somme est le rendement moyen
        function decompositionParts(r) {
            var d = r.decomposition, out = [h("h3", { text: t("st_dec_h") }), explain(t("st_dec_hint"))];
            if (!d) return out.concat([hint(t("st_not_computed"))]);
            return out.concat([table(t("st_dec_h"), cells("th", [t("st_dec_col"), t("st_dec_col_v")], 1), ["market", "timing", "cash", "costs", "total"].map(function (k) {
                return h("tr", {}, [h("th", { scope: "row", text: t("st_dec_" + k, { x: pct(d.exposure, 0) }) }), h("td", { class: "n" + (k === "total" ? " st-year-total" : ""), text: pct(d[k], 2) })]);
            })), d.compounded === null ? null : hint(t("st_dec_line", { t: pct(d.total, 2), c: pct(d.compounded, 2), v: t("st_points", { v: fmt(d.compounding * 100, 2) }) }))]);
        }

        // AM12 : résultats par régime
        function regimeParts(r) {
            var g = r.regimes, out = [h("h3", { text: t("st_reg_h") }), explain(t("st_reg_hint"))];
            if (!g) return out.concat([hint(t("st_not_computed"))]);
            var few = t("st_reg_few", { n: g.min_days });
            return out.concat([table(t("st_reg_h"), cells("th", [t("st_reg_col"), t("st_col_days"), t("st_reg_annual"), t("st_bench"), t("st_r_vol"), t("st_reg_sharpe"), t("st_reg_share")], 1), g.rows.map(function (x) {
                var v = x.enough ? [pct(x.annual), pct(x.bench_annual), pct(x.vol), num(x.sharpe) + (x.se === null ? "" : " ± " + num(2 * x.se)), pct(x.share_of_return, 0)] : [few, "—", "—", "—", "—"];
                return h("tr", {}, [h("th", { scope: "row", text: t("st_reg_" + x.key) }), h("td", { class: "n", text: fmt(x.days, 0) })].concat(v.map(function (c) { return h("td", { class: "n", text: c }); })));
            })), hint(t("st_reg_line", { r: g.reference === "__EQUAL__" ? t("st_bench_equal") : g.reference, u: fmt(g.unknown, 0) }))]);
        }

        // QT12 : alpha et bêtas
        function factorParts(r) {
            var f = r.factors, out = [h("h3", { text: t("st_fac_h") }), explain(t("st_fac_hint"))];
            if (!f) return out.concat([hint(t(f === undefined ? "st_not_computed" : "st_fac_off"))]);
            if (!f.available) return out.concat([hint(t("st_fac_no_" + f.reason, { s: (f.missing || []).join(", "), n: f.n, m: f.needed }))]);
            return out.concat([table(t("st_fac_h"), cells("th", ["", t("st_fac_value"), t("st_fac_ci"), t("st_fac_t")], 1), [f.alpha].concat(f.betas).map(function (x) {
                var show = x.key === "alpha" ? pct : num;
                return h("tr", {}, [h("th", { scope: "row", text: t("st_fac_" + (x.key === "value" ? "value_beta" : x.key)) }), h("td", { class: "n", text: show(x.value) }), h("td", { class: "n", text: show(x.low) + " ; " + show(x.high) }), h("td", { class: "n", text: num(x.t) })]);
            })), hint(t(f.alpha.low > 0 || f.alpha.high < 0 ? "st_fac_yes" : "st_fac_no")), hint(t("st_fac_line", { r: pct(f.r2, 0), n: f.n, a: f.start, b: f.end }))]);
        }

        // IM12 et AF13 : pire moment et meilleur moment de chaque opération
        function excursionParts(r) {
            var done = r.trades.filter(function (x) { return x.exit && x.mae !== null && x.mae !== undefined && x.return !== null; }), e = r.excursions;
            var out = [h("h3", { text: t("st_exc_h") }), explain(t("st_exc_hint"))];
            if ((r.version || 0) < 6) return out.concat([hint(t("st_not_computed"))]);
            if (!done.length) return out.concat([hint(t("st_exc_none"))]);
            var host = h("div", { class: "pl-scatter-box" });
            host.innerHTML = scatterSvg(done.map(function (x) { return { x: x.mae, y: x.return, label: x.symbol + " · " + x.entry + " → " + x.exit + " · " + pct(x.mae) + " / " + pct(x.return) }; }),
                { width: Math.max(260, Math.min(720, els.resultBody.clientWidth - 8)), height: 300, title: t("st_exc_h"), xLabel: t("st_exc_x"), fmt: function (v) { return pct(v, 0); } });
            return out.concat([hint(t("st_exc_axes")), host, e ? hint(t("st_exc_line", { w: pct(e.mae_winners), l: pct(e.mae_losers), g: pct(e.mfe_losers), k: pct(e.kept, 0) })) : null]);
        }

        function monthlyTable(p) {
            var years = Object.keys(p.monthly).sort();
            var all = [];
            years.forEach(function (y) { p.monthly[y].forEach(function (v) { if (v !== null) all.push(v); }); });
            var lo = all.length ? Math.min.apply(null, all) : 0, hi = all.length ? Math.max.apply(null, all) : 0;
            var head = h("tr", {}, [h("th", { text: t("st_year") })].concat([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12].map(function (m) { return h("th", { class: "n", text: t("st_m" + m) }); })).concat([h("th", { class: "n", text: t("st_year_total") })]));
            var rows = years.map(function (y) {
                return h("tr", {}, [h("th", { scope: "row", text: y })].concat(p.monthly[y].map(function (v) {
                    var k = signedIntensity(v, lo, hi);
                    return h("td", { class: "n st-heat", style: "--heat:" + Math.round(Math.abs(k) * 70) + "%;--heat-col:var(" + (k >= 0 ? "--pos" : "--neg") + ")", text: v === null ? "" : fmt(v * 100, 1) });
                })).concat([h("td", { class: "n st-year-total", text: pct(p.annual[y]) })]));
            });
            return h("div", { class: "table-scroll" }, [h("table", { class: "data-table st-monthly", "aria-label": t("st_monthly_h") }, [h("thead", {}, [head]), h("tbody", {}, rows)])]);
        }

        function tradesTab(r) {
            var ts = r.trade_stats || {};
            var stats = h("dl", { class: "st-metrics" }, [["st_t_count", fmt(ts.count || 0, 0)], ["st_t_win", pct(ts.win_rate)], ["st_t_avg", pct(ts.avg_return, 2)], ["st_t_median", pct(ts.median_return, 2)],
                ["st_t_avg_win", money(ts.avg_win)], ["st_t_avg_loss", money(ts.avg_loss)], ["st_t_pf", num(ts.profit_factor)], ["st_t_expect", money(ts.expectancy)],
                ["st_t_days", fmt(ts.avg_days, 1)], ["st_t_best", pct(ts.best)], ["st_t_worst", pct(ts.worst)], ["st_t_streak", fmt(ts.max_losing_streak, 0)],
                ["st_t_indep", shown(ts, "independent", function (v) { return fmt(v, 0); }, ts.count ? t("st_not_computed") : "—")]].reduce(function (acc, row) {
                return acc.concat([h("dt", { text: t(row[0]) }), h("dd", { text: row[1] })]);
            }, []));
            var top = ts.top, topLine = null;
            if (ts.count) {
                topLine = [h("h3", { text: t("st_top_h") }), explain(t("st_top_hint")), hint(!top ? t("st_not_computed") : t("st_top_" + top.state,
                    { n: top.n, a: money(top.pnl), b: money(top.total), c: money(top.rest), p: pct(top.share, 0) }))];
            }
            var contrib = r.contributions.slice(0, 30);
            var cHost = contrib.length > 1 ? paint(chartBox(t("st_contrib_h")), { type: "bar", values: contrib.map(function (c) { return c.pnl; }), labels: contrib.map(function (c) { return c.symbol; }), height: 200,
                yFmt: function (v) { return money(v); }, tipFmt: function (v) { return money(v); } }) : null;
            // D16 (2026-12-08) : histogramme des rendements par opération et diagramme quantile-quantile contre la loi normale
            var td = r.trade_distribution, distHost = null, qqHost = null;
            if (td) {
                var mids = td.edges.slice(0, -1).map(function (e, i) { return (e + td.edges[i + 1]) / 2; });
                distHost = paint(chartBox(t("st_tdist_h")), { type: "bar", values: td.counts, labels: mids.map(function (m) { return pct(m, 1); }), height: 180,
                    color: function (i) { return mids[i] >= 0 ? "--pos" : "--neg"; }, yFmt: function (v) { return fmt(v, 0); }, tipFmt: function (v) { return fmt(v, 0); } });
                var lo = Math.min(td.qq_theoretical[0], td.qq_sample[0]), hi = Math.max(td.qq_theoretical[td.qq_theoretical.length - 1], td.qq_sample[td.qq_sample.length - 1]);
                qqHost = paint(chartBox(t("st_qq_h")), { type: "line", xKind: "index", height: 220, legend: true, markers: true, finance: false,
                    series: [{ name: t("st_qq_trades"), color: "--brand", width: 1.2, xs: td.qq_theoretical.map(function (v) { return v * 100; }), values: td.qq_sample.map(function (v) { return v * 100; }) },
                             { name: t("st_qq_normal"), color: "--text-3", width: 1, dash: "4 4", xs: [lo * 100, hi * 100], values: [lo * 100, hi * 100] }],
                    xLabel: function (x) { return fmt(x, 1) + " %"; }, yFmt: function (v, d) { return fmt(v, d) + " %"; }, tipFmt: function (v) { return fmt(v, 2) + " %"; } });
            }
            var symbols = [""].concat(Array.from(new Set(r.trades.map(function (x) { return x.symbol; }))).sort());
            var filter = h("select", { class: "st-input st-narrow", "aria-label": t("st_filter"), onchange: function (e) { state.tradeFilter = e.target.value; renderResult(); } },
                symbols.map(function (s) { return h("option", { value: s, selected: s === state.tradeFilter, text: s || t("st_all") }); }));
            var list = r.trades.filter(function (x) { return !state.tradeFilter || x.symbol === state.tradeFilter; });
            var key = state.tradeSort;
            list = list.slice().sort(function (a, b) {
                var va = a[key], vb = b[key];
                if (key === "entry") return va < vb ? 1 : -1;
                return (vb === null ? -Infinity : vb) - (va === null ? -Infinity : va);
            });
            function th(k, label, cls) { return h("th", { class: (cls || "") + " st-sort" + (key === k ? " is-on" : ""), tabindex: "0", "aria-sort": key === k ? (k === "entry" || typeof (list[0] || {})[k] === "number" ? "descending" : "other") : null, text: label,
                onclick: function () { state.tradeSort = k; renderResult(); }, onkeydown: function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); state.tradeSort = k; renderResult(); } } }); }
            var head = h("tr", {}, [th("symbol", t("st_col_symbol")), th("side", t("st_col_side")), th("entry", t("st_col_entry")), h("th", { text: t("st_col_exit") }),
                th("days", t("st_col_days"), "n"), th("return", t("st_col_return"), "n"), th("mfe", t("st_col_mfe"), "n"), th("mae", t("st_col_mae"), "n"), th("pnl", t("st_col_pnl"), "n"), th("costs", t("st_col_costs"), "n"), h("th", { text: t("st_col_reason") })]);
            var rows = list.slice(0, 500).map(function (x) {
                return h("tr", {}, [h("td", { text: x.symbol }), h("td", { text: x.side > 0 ? t("st_long") : t("st_short") }), h("td", { text: x.entry + " · " + fmt(x.entry_price, 2) }),
                    h("td", { text: (x.exit || t("st_open")) + " · " + fmt(x.exit_price, 2) }), h("td", { class: "n", text: fmt(x.days, 0) }),
                    h("td", { class: "n " + (x.return >= 0 ? "pos" : "neg"), text: pct(x.return, 2) }), h("td", { class: "n", text: pct(x.mfe) }), h("td", { class: "n", text: pct(x.mae) }), h("td", { class: "n " + (x.pnl >= 0 ? "pos" : "neg"), text: money(x.pnl) }),
                    h("td", { class: "n", text: money(x.costs) }), h("td", { text: x.reason })]);
            });
            var csv = h("button", { type: "button", class: "btn-secondary st-small", text: t("st_export_trades"), onclick: function () { download("operations.csv", tradesCsv(r.trades)); } });
            var byYear = r.costs.by_year;
            return h("div", { class: "st-pane" }, [h("h3", { text: t("st_trade_stats_h") }), explain(t("st_indep_hint")),
                (r.version || 0) < 3 ? hint(t("st_old_pnl")) : null, stats].concat(topLine || [], [
                cHost ? h("h3", { text: t("st_contrib_h") }) : null, cHost,
                td ? h("div", { class: "st-two" }, [h("div", {}, [h("h3", { text: t("st_tdist_h") }), distHost]), h("div", {}, [h("h3", { text: t("st_qq_h") }), qqHost])]) : null,
                td ? hint(t("st_tdist_line", { n: fmt(td.n, 0), s: num(td.skew), k: num(td.excess_kurtosis), p: td.jarque_bera_p === null ? "—" : num(td.jarque_bera_p, 3),
                    q: pct(td.share_beyond_3sd, 1) })) : null].concat(excursionParts(r), [
                h("div", { class: "st-pane-h" }, [h("h3", { text: t("st_trades_h", { n: r.trades_total }) }), filter, csv]),
                r.trades_total > r.trades.length ? hint(t("st_trades_cut", { n: r.trades.length })) : null,
                h("div", { class: "table-scroll st-trades" }, [h("table", { class: "data-table", "aria-label": t("st_trades_h", { n: r.trades_total }) }, [h("thead", {}, [head]), h("tbody", {}, rows)])]),
                list.length > 500 ? hint(t("st_trades_more", { n: list.length - 500 })) : null,
                h("h3", { text: t("st_costs_year_h") }),
                h("p", { class: "hint", text: Object.keys(byYear).map(function (y) { return y + " : " + money(byYear[y]); }).join(" · ") || "—" })])));
        }

        function riskTab(r) {
            var s = r.summary, b = r.benchmark && r.benchmark.metrics;
            var rows = [["st_r_total", "total_return", pct], ["st_r_cagr", "cagr", pct], ["st_r_vol", "vol", pct], ["st_r_sharpe", "sharpe", num], ["st_r_sortino", "sortino", num],
                ["st_r_calmar", "calmar", num], ["st_r_mdd", "max_dd", pct], ["st_r_ulcer", "ulcer", pct], ["st_r_martin", "martin", num], ["st_r_longest", "longest_dd_days", function (v) { return fmt(v, 0); }], ["st_r_best_day", "best_day", pct],
                ["st_r_worst_day", "worst_day", pct], ["st_r_var", "var95", function (v) { return pct(v, 2); }], ["st_r_cvar", "cvar95", function (v) { return pct(v, 2); }],
                ["st_r_skew", "skew", num], ["st_r_kurt", "kurtosis", num], ["st_r_hit", "hit_days", pct]];
            var same = b && r.benchmark.strategy;
            var head = h("tr", {}, [h("th", { text: "" }), h("th", { class: "n", text: r.spec.name }),
                same ? h("th", { class: "n", text: t("st_" + (r.benchmark.since ? (r.benchmark.until ? "between" : "since") : "until") + "_col", { n: r.spec.name, d: r.benchmark.since, e: r.benchmark.until }) }) : null, b ? h("th", { class: "n", text: t("st_bench") + " · " + r.benchmark.label }) : null]);
            var body = rows.map(function (row) {
                return h("tr", {}, [h("td", { text: t(row[0]) }), h("td", { class: "n", text: shown(s, row[1], row[2], t("st_not_computed")) }),
                    same ? h("td", { class: "n", text: shown(same, row[1], row[2], t("st_not_computed")) }) : null,
                    b ? h("td", { class: "n", text: shown(b, row[1], row[2], t("st_not_computed")) }) : null]);
            });
            var vs = (r.benchmark && r.benchmark.versus) || {};
            var vsList = Object.keys(vs).length ? h("dl", { class: "st-metrics" }, [["st_vs_beta", num(vs.beta)], ["st_vs_alpha", pct(vs.alpha)], ["st_vs_corr", num(vs.correlation)],
                ["st_vs_te", pct(vs.tracking_error)], ["st_vs_ir", num(vs.information_ratio)], ["st_vs_up", pct(vs.up_capture, 0)], ["st_vs_down", pct(vs.down_capture, 0)]].reduce(function (acc, x) {
                return acc.concat([h("dt", { text: t(x[0]) }), h("dd", { text: x[1] })]);
            }, [])) : null;
            var dd = h("table", { class: "data-table", "aria-label": t("st_dd_table_h") }, [h("thead", {}, [h("tr", {}, [t("st_dd_start"), t("st_dd_trough"), t("st_dd_end"), t("st_dd_depth"), t("st_dd_days")].map(function (c, i) { return h("th", { class: i > 2 ? "n" : "", text: c }); }))]),
                h("tbody", {}, r.drawdowns.map(function (d) {
                    return h("tr", {}, [h("td", { text: d.start }), h("td", { text: d.trough }), h("td", { text: d.end || t("st_not_recovered") }), h("td", { class: "n neg", text: pct(d.depth) }), h("td", { class: "n", text: fmt(d.days_total, 0) })]);
                }))]);
            var uni = h("table", { class: "data-table", "aria-label": t("st_universe_used") }, [h("thead", {}, [h("tr", {}, [t("st_col_symbol"), t("st_col_first"), t("st_col_last"), t("st_col_source")].map(function (c) { return h("th", { text: c }); }))]),
                h("tbody", {}, r.universe.map(function (u) { return h("tr", {}, [h("td", { text: u.symbol }), h("td", { text: u.first }), h("td", { text: u.last }), h("td", { text: u.source })]); }))]);
            return h("div", { class: "st-pane" }, [h("h3", { text: t("st_risk_h") }), explain(t("st_ulcer_hint")), h("div", { class: "table-scroll" }, [h("table", { class: "data-table", "aria-label": t("st_risk_h") }, [h("thead", {}, [head]), h("tbody", {}, body)])]),
                vsList ? h("h3", { text: t("st_vs_h") }) : null, vsList, vsList ? hint(t("st_vs_hint")) : null].concat(regimeParts(r), factorParts(r), [
                h("h3", { text: t("st_dd_table_h") }), h("div", { class: "table-scroll" }, [dd]),
                h("h3", { text: t("st_universe_used") }), h("div", { class: "table-scroll" }, [uni]), compositionLine(r),
                r.missing.length ? h("p", { class: "st-error", text: t("st_missing", { s: r.missing.join(", ") }) }) : null]));
        }

        function compositionLine(r) {
            var c = r.composition;
            if (!c) return null;
            return h("div", {}, [hint(t("st_comp_line", { m: c.members, a: fmt(c.average, 0), u: pct(c.uncovered, 0) })),
                compositionList("st_comp_unasked", c.not_requested), compositionList("st_comp_absent", c.without_prices)]);
        }
        function compositionList(key, list) {
            return list.length ? hint(t(key, { n: list.length, s: list.slice(0, 20).join(", ") + (list.length > 20 ? "…" : "") })) : null;
        }

        // QT13 : mêmes poids, instruments tirés au hasard
        function picksParts(r) {
            var p = r.robustness.picks, out = [h("h3", { text: t("st_pick_h") }), explain(t("st_pick_hint"))];
            if (!p) return out.concat([hint(t(p === undefined ? "st_not_computed" : (r.composition ? "st_pick_dated" : "st_pick_off")))]);
            if (!p.available) return out.concat([hint(t("st_pick_no_" + p.reason, { n: p.n_instruments, m: p.needed }))]);
            var centers = p.hist.edges.slice(0, -1).map(function (e, i) { return (e + p.hist.edges[i + 1]) / 2; });
            return out.concat([paint(chartBox(t("st_pick_h")), { type: "bar", values: p.hist.counts, labels: centers.map(function (c) { return num(c); }), strong: centers.map(function (c) { return c >= p.actual; }), height: 180,
                color: function () { return "--text-3"; }, yFmt: function (v) { return fmt(v, 0); }, tipFmt: function (v) { return fmt(v, 0); } }),
                hint(t("st_pick_line", { a: num(p.actual), p: num(p.p_value, 3), m: num(p.percentiles["50"]), q: num(p.percentiles["95"]), n: p.n }))]);
        }

        // Carte de chaleur du Sharpe : la valeur est écrite dans chaque case (la couleur ne fait que la rappeler), le réglage de l'étude porte un ◆.
        function heatmap(grid, params) {
            var mx = gridMatrix(grid, "sharpe");
            if (!mx) return null;
            function value(v) { return Number(v).toLocaleString(lang, { maximumFractionDigits: 4 }); }
            var head = h("tr", {}, [h("th", { text: mx.y ? "" : t("st_p_" + mx.x.param) })].concat(mx.x.values.map(function (v) { return h("th", { class: "n", scope: "col", text: value(v) }); })));
            var rows = mx.rows.map(function (row, i) {
                var yv = mx.y ? mx.y.values[i] : null;
                return h("tr", {}, [h("th", { scope: "row", text: mx.y ? value(yv) : t("st_r_sharpe") })].concat(row.map(function (v, j) {
                    var k = signedIntensity(v, mx.min, mx.max);
                    var mine = sameValue(params[mx.x.param], mx.x.values[j]) && (!mx.y || sameValue(params[mx.y.param], yv));
                    var text = v === null ? "—" : num(v);
                    return h("td", { class: "n st-heat" + (mine ? " st-mine" : ""), "aria-label": mine ? t("st_heat_mine", { v: text }) : null,
                        style: "--heat:" + Math.round(Math.abs(k) * 70) + "%;--heat-col:var(" + (k >= 0 ? "--pos" : "--neg") + ")", text: (mine ? "◆ " : "") + text });
                })));
            });
            // Les noms des axes sont au-dessus : dans le coin du tableau, ils repoussaient les valeurs hors d'un petit écran.
            return h("div", {}, [mx.y ? hint(t("st_heat_axes", { y: t("st_p_" + mx.y.param), x: t("st_p_" + mx.x.param) })) : null,
                h("div", { class: "table-scroll" }, [h("table", { class: "data-table st-grid", "aria-label": t("st_grid_h") }, [h("thead", {}, [head]), h("tbody", {}, rows)])])]);
        }

        function sharpeGapParts(r) {
            var g = r.robustness.sharpe_gap;
            var out = [h("h3", { text: t("st_gap_h") }), explain(t("st_gap_hint"))];
            if (!g) return out.concat([hint(t("st_not_computed"))]);
            if (!g.available) return out.concat([hint(t("st_gap_no_" + g.reason))]);
            return out.concat([hint(t("st_gap_line", { g: num(g.gap), lo: num(g.low), hi: num(g.high), p: num(g.p_value, 3) }) + " " + t(g.p_value <= 0.05 ? "st_gap_yes" : "st_gap_no")),
                hint(t("st_gap_basis", { d: fmt(g.days, 0), s: g.start, n: fmt(g.n, 0), b: g.block }))]);
        }

        function delayParts(r) {
            var d = r.robustness.delay;
            var out = [h("h3", { text: t("st_delay_h") }), explain(t("st_delay_hint"))];
            if (!d) return out.concat([hint(t("st_not_computed"))]);
            var base = d.rows[0];
            function cell(x, key, f) {
                if (x[key] === null) return t("st_not_computed");
                if (!x.extra || base[key] === null) return f(x[key]);
                var gap = x[key] - base[key];
                return f(x[key]) + " (" + (gap > 0 ? "+" : "") + (f === pct ? t("st_points", { v: fmt(gap * 100, 1) }) : f(gap)) + ")";
            }
            return out.concat([h("div", { class: "table-scroll" }, [h("table", { class: "data-table", "aria-label": t("st_delay_h") }, [
                h("thead", {}, [h("tr", {}, [h("th", { text: t("st_delay_col") }), h("th", { class: "n", text: t("st_r_cagr") }), h("th", { class: "n", text: t("st_r_sharpe") }), h("th", { class: "n", text: t("st_r_mdd") })])]),
                h("tbody", {}, d.rows.map(function (x) {
                    return h("tr", {}, [h("td", { text: t("st_delay_" + x.extra, { n: x.lag }) }), h("td", { class: "n", text: cell(x, "cagr", pct) }), h("td", { class: "n", text: cell(x, "sharpe", num) }), h("td", { class: "n", text: cell(x, "max_dd", pct) })]);
                }))])])]);
        }

        function ruinParts(r) {
            var u = r.robustness.ruin;
            var out = [h("h3", { text: t("st_ruin_h") }), explain(t("st_ruin_hint"))];
            if (u === undefined) return out.concat([hint(t("st_not_computed"))]);
            if (u === null) return out.concat([hint(t("st_ruin_off"))]);
            if (!u.available) return out.concat([hint(t("st_ruin_short"))]);
            return out.concat([h("dl", { class: "st-metrics" }, u.rows.reduce(function (acc, x) {
                var s = drawnShare(x.p, u.n);
                return acc.concat([h("dt", { text: t("st_ruin_row", { x: pct(x.loss, 0) }) }), h("dd", { text: (s.below ? "< " : "") + pct(s.value, s.value < 0.01 ? 2 : 1) })]);
            }, [])), hint(t("st_ruin_line", { n: fmt(u.n, 0), d: u.days }))]);
        }

        function neighbourhoodParts(r) {
            var nb = r.robustness.neighbourhood;
            var out = [h("h3", { text: t("st_nb_h") }), explain(t("st_nb_hint"))];
            if (!nb) return out.concat([hint(t(nb === undefined ? "st_not_computed" : "st_nb_off"))]);
            if (!nb.available) return out.concat([hint(t("st_nb_none"))]);
            var alone = r.summary.sharpe !== null && r.summary.sharpe <= 0;
            return out.concat([heatmap(nb, r.spec.params), hint(t("st_nb_line", { p: pct(nb.share, 0), k: nb.positive, v: nb.valid, n: nb.tried, i: nb.invalid }) + (alone ? " " + t("st_nb_centre") : "")),
                hint(t("st_nb_count"))]);
        }

        function robustTab(r) {
            if (r.partial) return h("div", { class: "st-pane" }, [hint(t(r.partial === "stopped" ? "st_partial_stopped" : "st_partial_line"))]);
            var rb = r.robustness, parts = [];
            var sp = rb.split;
            if (sp && sp.in_sample) {
                var rows = [["st_r_cagr", "cagr", pct], ["st_r_sharpe", "sharpe", num], ["st_r_mdd", "max_dd", pct], ["st_r_vol", "vol", pct]];
                parts.push(h("h3", { text: t("st_split_h", { d: sp.oos_start }) }));
                parts.push(h("div", { class: "table-scroll" }, [h("table", { class: "data-table", "aria-label": t("st_split_h", { d: sp.oos_start }) }, [h("thead", {}, [h("tr", {}, [h("th", {}), h("th", { class: "n", text: t("st_in_sample") }), h("th", { class: "n", text: t("st_out_sample") })])]),
                    h("tbody", {}, rows.map(function (x) { return h("tr", {}, [h("td", { text: t(x[0]) }), h("td", { class: "n", text: x[2](sp.in_sample[x[1]]) }), h("td", { class: "n", text: x[2](sp.out_of_sample[x[1]]) })]); }))])]));
                parts.push(hint(t("st_split_hint")));
            } else if (sp && sp.error) parts.push(hint(sp.error));
            else parts.push(hint(t("st_split_none")));
            parts = parts.concat(sharpeGapParts(r));
            var rd = rb.random;
            if (rd && rd.available) {
                var centers = rd.hist.edges.slice(0, -1).map(function (e, i) { return (e + rd.hist.edges[i + 1]) / 2; });
                var strong = centers.map(function (c) { return c >= rd.actual; });
                parts.push(h("h3", { text: t("st_random_h") }));
                parts.push(paint(chartBox(t("st_random_h")), { type: "bar", values: rd.hist.counts, labels: centers.map(function (c) { return num(c); }), strong: strong, height: 180,
                    color: function () { return "--text-3"; }, yFmt: function (v) { return fmt(v, 0); }, tipFmt: function (v) { return fmt(v, 0); } }));
                parts.push(hint(t("st_random_line", { a: num(rd.actual), p: num(rd.p_value, 3), m: num(rd.percentiles["50"]), q: num(rd.percentiles["95"]), n: rd.n })));
            } else parts.push(hint(t("st_random_none")));
            parts = parts.concat(picksParts(r));
            var cs = rb.costs;
            if (cs) {
                parts.push(h("h3", { text: t("st_costsens_h") }));
                parts.push(paint(chartBox(t("st_costsens_h")), { type: "line", xKind: "index", xs: cs.rows.map(function (x) { return x.mult; }), height: 180, legend: true, markers: true, finance: false,
                    xLabel: function (x) { return "×" + fmt(x, x % 1 ? 1 : 0); }, hlines: [{ y: 0 }],
                    // D14 (2026-12-08) : le point mort (Sharpe nul) et les frais actuels (×1) marqués sur la courbe
                    vlines: [{ x: 1, label: t("st_costs_now"), color: "--text-3" }].concat(cs.breakeven_sharpe !== null ? [{ x: cs.breakeven_sharpe, label: t("st_breakeven"), color: "--neg" }] : []),
                    series: [{ name: t("st_r_sharpe"), color: "--brand", width: 2, values: cs.rows.map(function (x) { return x.sharpe; }) }],
                    yFmt: function (v, d) { return fmt(v, d); }, tipFmt: function (v) { return num(v); } }));
                parts.push(hint(t("st_costsens_line", { b: cs.breakeven_sharpe === null ? t("st_never") : "×" + num(cs.breakeven_sharpe, 1), c: cs.breakeven_benchmark === null ? t("st_never") : "×" + num(cs.breakeven_benchmark, 1), y: pct(cs.annual_cost, 2) })));
            }
            parts = parts.concat(delayParts(r));
            var bs = rb.bootstrap;
            if (bs && bs.available) {
                parts.push(h("h3", { text: t("st_boot_h") }));
                parts.push(h("div", { class: "table-scroll" }, [h("table", { class: "data-table", "aria-label": t("st_boot_h") }, [h("thead", {}, [h("tr", {}, ["", "P5", "P50", "P95"].map(function (c, i) { return h("th", { class: i ? "n" : "", text: c }); }))]),
                    h("tbody", {}, [["st_r_cagr", bs.cagr, pct], ["st_r_sharpe", bs.sharpe, num], ["st_r_mdd", bs.max_dd, pct]].map(function (x) {
                        return h("tr", {}, [h("td", { text: t(x[0]) }), h("td", { class: "n", text: x[2](x[1].p05) }), h("td", { class: "n", text: x[2](x[1].p50) }), h("td", { class: "n", text: x[2](x[1].p95) })]);
                    }))])]));
                parts.push(hint(t("st_boot_line", { p: pct(bs.prob_loss, 0), n: bs.n })));
            }
            parts = parts.concat(ruinParts(r));
            parts.push(h("h3", { text: t("st_psr_h") }));
            parts.push(hint(t("st_psr_line", { p: rb.psr === null ? "—" : pct(rb.psr, 0) }) + (rb.dsr ? " · " + t("st_dsr_line", { p: rb.dsr.dsr === null ? "—" : pct(rb.dsr.dsr, 0), n: rb.dsr.trials, s: num(rb.dsr.sr0_annual) }) : "")));
            if (rb.dsr && rb.dsr.haircut) parts.push(hint(t("st_haircut_line", { a: num(rb.dsr.haircut.sharpe_annual), b: num(rb.dsr.haircut.adjusted_annual), n: rb.dsr.trials })));
            if (rb.dsr && rb.dsr.earlier) parts.push(hint(t("st_dsr_earlier", { n: rb.dsr.earlier })));
            parts = parts.concat(neighbourhoodParts(r));
            var g = rb.grid;
            if (g) {
                var map = heatmap(g, r.spec.params);
                if (map) {
                    parts.push(h("h3", { text: t("st_grid_h") }));
                    parts.push(map);
                    if (!isOnGrid(g, r.spec.params)) parts.push(hint(t("st_grid_off")));
                    parts.push(hint(t("st_grid_line", { p: g.plateau === null ? "—" : pct(g.plateau, 0) })));
                    if (g.pbo && g.pbo.pbo !== null) parts.push(hint(t("st_pbo_line", { p: pct(g.pbo.pbo, 0), n: g.pbo.n_trials, b: g.pbo.n_blocks })));
                }
                if (g.walk_forward) {
                    var wf = g.walk_forward;
                    parts.push(h("h3", { text: t("st_wf_h") }));
                    parts.push(paint(chartBox(t("st_wf_h")), { type: "line", xKind: "time", xs: wf.dates.map(function (d) { return Date.parse(d); }), height: 180, legend: false, markers: false, finance: false,
                        series: [{ name: t("st_wf_h"), color: "--brand", width: 1.8, values: wf.equity.map(function (v) { return v * 100; }) }], yFmt: function (v, d) { return fmt(v, d); }, tipFmt: function (v) { return fmt(v, 1); } }));
                    parts.push(hint(t("st_wf_line", { c: pct(wf.metrics.cagr), s: num(wf.metrics.sharpe), d: pct(wf.metrics.max_dd), since: wf.start })));
                    parts.push(hint(wf.chosen.map(function (x) { return x.year + " : " + x.label; }).join(" · ")));
                }
            }
            return h("div", { class: "st-pane" }, [hint(t("st_robust_intro"))].concat(parts));
        }

        function compareTab() {
            var runs = state.runs;
            if (!runs.length) return h("div", { class: "st-pane" }, [hint(t("st_no_runs"))]);
            if (!state.compare.length && state.runId) state.compare = [state.runId];
            var chosen = runs.filter(function (x) { return state.compare.indexOf(x.id) >= 0; });
            var all = {};
            chosen.forEach(function (x) { x.curve.dates.forEach(function (d) { all[d] = 1; }); });
            var dates = Object.keys(all).sort();
            var ov = overlayParts();
            var series = chosen.map(function (x, i) {
                var map = {};
                x.curve.dates.forEach(function (d, j) { map[d] = x.curve.equity[j]; });
                var last = null;
                var vals = dates.map(function (d) { if (map[d] !== undefined) last = map[d]; return d >= x.curve.dates[0] ? last : null; });
                return { name: x.name, color: PALETTE[i % PALETTE.length], width: 1.8, values: rebase(vals) };
            });
            var chart = chosen.length ? paint(chartBox(t("st_compare_h"), "st-chart-tall"), { type: "line", xKind: "time", xs: dates.map(function (d) { return Date.parse(d); }), series: series, height: 300, legend: true, markers: false, finance: false,
                yFmt: function (v, d) { return fmt(v, d); }, tipFmt: function (v) { return fmt(v, 1); } }) : hint(t("st_compare_pick"));
            var head = h("tr", {}, ["", t("st_col_name"), t("st_col_tpl"), t("st_col_period"), t("st_r_cagr"), t("st_r_sharpe"), t("st_r_mdd"), t("st_k_trades"), t("st_col_verdict"), ""].map(function (c, i) { return h("th", { class: i > 3 && i < 8 ? "n" : "", text: c }); }));
            var rows = runs.map(function (x) {
                var on = state.compare.indexOf(x.id) >= 0;
                return h("tr", { class: x.id === state.runId ? "is-on" : "" }, [
                    h("td", {}, [h("input", { type: "checkbox", checked: on, "aria-label": t("st_compare_this") + " " + x.name, onchange: function (e) {
                        if (e.target.checked) state.compare.push(x.id); else state.compare = state.compare.filter(function (id) { return id !== x.id; }); renderResult();
                    } })]),
                    h("td", {}, [h("button", { type: "button", class: "st-link", text: (x.pinned ? "★ " : "") + x.name, onclick: function () { loadRun(x.id); } })]),
                    h("td", { text: t("st_tpl_" + x.template) }), h("td", { text: x.start.slice(0, 4) + "–" + x.end.slice(0, 4) + " · " + x.n_symbols }),
                    h("td", { class: "n", text: pct(x.cagr) }), h("td", { class: "n", text: num(x.sharpe) }), h("td", { class: "n", text: pct(x.max_dd) }), h("td", { class: "n", text: fmt(x.trades, 0) }),
                    h("td", {}, [badge(t("st_v_" + x.verdict), verdictTone(x.verdict))]),
                    h("td", { class: "st-actions" }, [
                        h("button", { type: "button", class: "btn-secondary st-small", title: t("st_pin"), "aria-label": t("st_pin"), text: x.pinned ? "★" : "☆", onclick: function () { call("POST", "/api/strategies/runs/" + x.id, { pinned: !x.pinned }).then(loadRuns).then(renderResult); } }),
                        h("button", { type: "button", class: "btn-secondary st-small", title: t("st_rename"), "aria-label": t("st_rename"), text: "✎", onclick: function () {
                            var n = root.prompt(t("st_rename"), x.name); if (n) call("POST", "/api/strategies/runs/" + x.id, { name: n }).then(loadRuns).then(renderResult);
                        } }),
                        h("button", { type: "button", class: "btn-secondary st-small", title: t("st_delete"), "aria-label": t("st_delete"), text: "✕", onclick: function () {
                            if (!root.confirm(t("st_delete_confirm"))) return;
                            call("DELETE", "/api/strategies/runs/" + x.id).then(function () { state.compare = state.compare.filter(function (id) { return id !== x.id; }); return loadRuns(); }).then(renderResult);
                        } })])]);
            });
            return h("div", { class: "st-pane" }, [
                h("div", { class: "st-row" }, [h("button", { type: "button", class: "btn-secondary st-small", disabled: chosen.length < 2 || chosen.length > 3, text: t("st_ov_button"), onclick: function () { overlay(chosen.map(function (x) { return x.id; })); } }),
                    hint(t("st_ov_pick"))])].concat(ov, [chart, h("div", { class: "table-scroll" }, [h("table", { class: "data-table st-compare", "aria-label": t("st_tab_compare") }, [h("thead", {}, [head]), h("tbody", {}, rows)])]), hint(t("st_compare_hint"))]));
        }

        function overlayParts() {
            var o = state.overlay;
            if (!o) return [];
            if (o.error) return [h("p", { class: "st-error", text: o.error })];
            var names = o.rows.map(function (x, i) { return (i + 1) + ". " + x.name; });
            var dashes = [null, "6 4", "2 3"];
            return [h("h3", { text: t("st_ov_h", { a: o.start, b: o.end }) }), explain(t("st_ov_hint")),
                paint(chartBox(t("st_compare_h"), "st-chart-tall"), { type: "line", xKind: "time", xs: o.dates.map(function (d) { return Date.parse(d); }), height: 300, legend: true, markers: false, finance: false,
                    series: o.rows.map(function (x, i) { return { name: names[i], color: PALETTE[i], width: 1.8, dash: dashes[i] || undefined, values: x.values }; }), yFmt: function (v, d) { return fmt(v, d); }, tipFmt: function (v) { return fmt(v, 1); } }),
                table(t("st_ov_h", { a: o.start, b: o.end }), cells("th", [""].concat(names), 1), [["st_r_total", "total_return"], ["st_r_cagr", "cagr"], ["st_ov_mdd", "max_dd"]].map(function (m) {
                    return h("tr", {}, [h("th", { scope: "row", text: t(m[0]) })].concat(o.rows.map(function (x) { return h("td", { class: "n", text: pct(x[m[1]]) }); })));
                })),
                h("h3", { text: t("st_ov_diff_h") }), o.differences.length ? table(t("st_ov_diff_h"), cells("th", [t("st_ov_setting")].concat(names), 9), o.differences.map(function (d) {
                    return h("tr", {}, [h("th", { scope: "row", text: d.key })].concat(d.values.map(function (v) { return h("td", { text: v === null ? "—" : (v.length > 120 ? v.slice(0, 120) + "…" : v) }); })));
                })) : hint(t("st_ov_same"))];
        }

        function rulesSummary(r) {
            var s = r.strategy, lines = [];
            RULE_KEYS.forEach(function (k) { if (s[k]) lines.push(h("li", {}, [h("strong", { text: t("st_rule_" + k) + " : " }), groupText(s[k], t)])); });
            if (s.selection) lines.push(h("li", {}, [h("strong", { text: t("st_selection_on") + " : " }), t("st_sel_line", { top: s.selection.top, bottom: s.selection.bottom || 0, by: operandText(s.selection.rank_by, t) })]));
            if (!lines.length) lines.push(h("li", { text: t("st_rules_always") }));
            lines.push(h("li", { class: "hint", text: t("st_run_line", { d: t("st_opt_" + s.decision), r: t("st_opt_" + s.rebalance), m: t("st_opt_" + (s.sizing.method || "equal")) }) }));
            return h("ul", { class: "st-rule-list" }, lines);
        }

        function renderResult() {
            var r = state.result;
            if (!r) { els.result.hidden = true; return; }
            els.result.hidden = false;
            var box = clear(els.resultBody);
            var libStatus = h("span", { class: "hint", role: "status", "aria-live": "polite" });
            box.appendChild(h("div", { class: "st-result-h" }, [h("div", {}, [h("h2", { text: r.spec.name }),
                h("p", { class: "hint", text: t("st_result_line", { a: r.period.start, b: r.period.end, n: r.universe.length, tpl: t("st_tpl_" + r.spec.template) }) })]),
                h("button", { type: "button", class: "btn-secondary st-small", text: t("st_reload_form"), onclick: function () { loadSpec(r.spec); } }),
                r.partial ? null : h("button", { type: "button", class: "btn-secondary st-small", text: t("st_lib_save"), onclick: function () { saveToLibrary(r.spec, state.runId, function (m) { libStatus.textContent = m; }); } }), libStatus]));
            box.appendChild(rulesSummary(r));
            if (r.notes && r.notes.length) box.appendChild(h("ul", { class: "st-notes" }, r.notes.map(function (n) { return h("li", { text: n }); })));
            box.appendChild(verdictBlock(r));
            var few = fewTrades(r);
            if (few) box.appendChild(few);
            box.appendChild(kpis(r));
            var partial = benchNotice(r);
            if (partial) box.appendChild(partial);
            box.appendChild(tabs(r));
            var pane = { perf: perfTab, trades: tradesTab, risk: riskTab, robust: robustTab, compare: compareTab }[state.tab](r);
            box.appendChild(pane);
            foldExplanations(pane);
        }

        return { render: renderResult };
    };
})(typeof window !== "undefined" ? window : globalThis);
