/* Page /risque : VaR et ES, test hors échantillon et jours de dépassement, valeur et baisses, contributions au risque, corrélations, scénarios de crise, chocs uniformes,
   simulation marche avant par règle d'allocation, attribution par ligne, écarts à une cible. Lecture seule.
   Données : /api/risque/sources, /api/risque/report, /api/risque/structure, /api/risque/backtest, /api/risque/rebalance. */
(function () {
    "use strict";
    if (typeof module === "object" && module.exports) { module.exports = { nearest: nearest, rough: rough, cascade: cascade }; return; }      // fonctions pures, testées par tests/js/risque.test.js
    var PK = window.PK, root = document.getElementById("rk-root");
    if (!PK || !root) return;
    var T = PK.T, h = PK.h, num = PK.num, pct = PK.pct, spct = PK.spct, int = PK.int, isNum = PK.isNum;
    var COLORS = ["var(--ra-c1)", "var(--ra-c2)", "var(--ra-c3)", "var(--ra-c4)", "var(--ra-c5)", "var(--ra-c6)", "var(--ra-c7)", "var(--ra-c8)"];
    var METHODS = ["equal", "inv_vol", "hrp", "current"];
    var st = { source: "real", lookback: 504, dividends: 0, bt: { lookback: 252, rebalance: 21, cost: 10 }, gap: { method: "hrp", tol: 0.05, cost: 10 }, rule: "hrp", sources: [], funds: [], cmp: { a: "real", b: "fictive" }, report: null, bt_data: null };
    var seq = { report: 0, bt: 0, gap: 0 };

    function eur(v) { return isNum(v) ? int(v) + " €" : "—"; }
    function nearest(arr, v) {
        var lo = 0, hi = arr.length - 1;
        if (hi < 0) return -1;
        while (hi - lo > 1) { var mid = (lo + hi) >> 1; if (arr[mid] < v) lo = mid; else hi = mid; }
        return Math.abs(arr[lo] - v) <= Math.abs(arr[hi] - v) ? lo : hi;
    }
    function box(id) { return PK.clear(document.getElementById(id)); }
    function loading(id) { box(id).appendChild(h("div", { class: "ra-skeleton", role: "status", "aria-label": T("rk_load") }, [h("div", { class: "skeleton-line", style: { width: "70%" } })])); }
    function fail(id, e) { box(id).appendChild(h("p", { class: "banner banner-error", role: "alert", text: T("rk_error") + " " + e.message })); }
    function done() { root.dispatchEvent(new CustomEvent("patrick:content", { bubbles: true })); }
    // Tableaux nommés pour les lecteurs d'écran : `title` dit ce que le tableau contient.
    function table(title, headers, rows, o) { var n = PK.table(headers, rows, o); n.firstChild.setAttribute("aria-label", title); return n; }
    function heat(title, rows, cols, cell) {
        var n = PK.heat(rows, cols, cell, { corner: T("rk_c_symbol") });
        n.firstChild.setAttribute("aria-label", title);
        n.querySelector(".ra-heat-corner").setAttribute("scope", "col");
        return n;
    }
    function methodLabel(m) { return T("rk_m_" + m); }

    function overlay(title, series, fmt, opts) {
        opts = opts || {};
        var xs = [].concat.apply([], series.map(function (s) { return s.x; })), lo = Math.min.apply(null, xs), hi = Math.max.apply(null, xs), pad = (hi - lo) * 0.01;
        var P = PK.plot({ w: 780, h: opts.h || 250, x: { type: "time", domain: [lo - pad, hi + pad] }, y: { domain: PK.extent(series.map(function (s) { return s.y; }), 0.06), fmt: fmt, zero: opts.zero !== false }, title: title });
        if (opts.base !== undefined) PK.hline(P, opts.base, { color: "var(--text-3)" });
        series.forEach(function (s) { PK.line(P, s.x, s.y, { color: s.color, width: s.width || 1.6, area: s.area, areaBase: s.areaBase }); });
        PK.hover(P, function (xv) {
            return [PK.dateStr(xv)].concat(series.map(function (s) { var k = nearest(s.x, xv); return k < 0 ? null : (s.label ? s.label + " " : "") + fmt(s.y[k]); }).filter(Boolean));
        });
        return P.node;
    }

    // ------------------------------------------------------------------------------------------ contrôles
    function accountOptions() {
        return [{ value: "real", label: T("rk_src_real") }, { value: "fictive", label: T("rk_src_fictive") }].concat(st.sources.map(function (a) { return { value: a.account_id, label: a.name + " (" + a.kind + (a.mode === "fictive" ? ", " + T("rk_fictive") : "") + ")" }; }));
    }
    function controls() {
        var c = box("rk-controls");
        c.appendChild(PK.select(accountOptions(), st.source, function (v) { st.source = v; reload(); }, T("rk_f_source")));
        c.appendChild(PK.select([252, 504, 756, 1008, 0].map(function (n) { return { value: n, label: n ? T("rk_lb_n", { n: n }) : T("rk_lb_all") }; }), st.lookback, function (v) { st.lookback = +v; loadReport(); loadStructure(); }, T("rk_f_lookback")));
        c.appendChild(PK.select([0, 1].map(function (k) { return { value: k, label: T("rk_div_" + k) }; }), st.dividends, function (v) { st.dividends = +v; reload(); }, T("rk_f_div")));
    }
    function numInput(label, value, min, max, step, onChange) {
        var inp = h("input", { type: "number", class: "ra-num", value: value, min: min, max: max, step: step, style: { width: "90px" } });
        inp.addEventListener("change", function () { var v = parseFloat(inp.value); if (isFinite(v)) onChange(Math.max(min, Math.min(max, v))); });
        return h("label", { class: "ra-control" }, [h("span", { text: label }), inp]);
    }
    function btControls() {
        var c = box("rk-bt-controls");
        c.appendChild(numInput(T("rk_f_est"), st.bt.lookback, 60, 1000, 10, function (v) { st.bt.lookback = v; }));
        c.appendChild(numInput(T("rk_f_reb"), st.bt.rebalance, 1, 252, 1, function (v) { st.bt.rebalance = v; }));
        c.appendChild(numInput(T("rk_f_cost"), st.bt.cost, 0, 500, 1, function (v) { st.bt.cost = v; }));
        var b = h("button", { type: "button", class: "btn-secondary", text: T("rk_run") });
        b.addEventListener("click", loadBacktest);
        c.appendChild(b);
    }
    function gapControls() {
        var c = box("rk-gap-controls");
        c.appendChild(PK.select(METHODS.map(function (m) { return { value: m, label: methodLabel(m) }; }), st.gap.method, function (v) { st.gap.method = v; loadGaps(); }, T("rk_f_rule")));
        c.appendChild(numInput(T("rk_f_tol"), st.gap.tol * 100, 0, 50, 1, function (v) { st.gap.tol = v / 100; loadGaps(); }));
        c.appendChild(numInput(T("rk_f_cost"), st.gap.cost, 0, 500, 1, function (v) { st.gap.cost = v; loadGaps(); }));
    }

    // ----------------------------------------------------------------------------------------- rapport
    function excludedNote(list) {
        if (!list || !list.length) return null;
        return PK.info(T("rk_excluded") + " " + list.map(function (e) { return PK.inst(e.symbol) + " (" + T("rk_ex_" + e.reason, { n: e.n }) + ")"; }).join(", "), "warn");
    }
    // CO12 : la ou les lignes qui raccourcissent l'historique commun, et ce que leur retrait rendrait.
    function commonNote(c) {
        if (!c || !c.short || !c.steps.length) return null;
        return PK.info([T("rk_common_head", { n: int(c.n) })].concat(c.steps.map(function (s, i) {
            return T(i ? "rk_common_next" : "rk_common_step", { s: PK.inst(s.symbol), a: s.first, b: s.last, w: pct(s.weight, 1), n: int(s.n) });
        })).join(" "));
    }
    // AF11 : l'essentiel en deux phrases, des constats chiffrés seulement.
    function summary(r, v95) {
        var top = r.contributions[0], crisis = r.stress.filter(function (w) { return w.sufficient; }).sort(function (a, b) { return a.return_total - b.return_total; })[0];
        return [T("rk_sum_loss", { n: int(r.n_days), v: pct(v95.hist, 1), a: eur(v95.hist * r.total), e: pct(v95.es_hist, 1), d: pct(r.perf.max_dd, 0) }),
            r.contributions.length > 1 ? T("rk_sum_top", { s: PK.inst(top.symbol), p: pct(top.share, 0), w: pct(top.weight, 0) }) : null,
            crisis ? T("rk_sum_crisis", { c: T("rk_w_" + crisis.key), r: spct(crisis.return_total, 0) }) : null].filter(Boolean).join(" ");
    }
    function renderReport(r) {
        st.report = r;
        var status = box("rk-status");
        ["rk-summary", "rk-kpis", "rk-var", "rk-equity", "rk-contrib", "rk-corr", "rk-stress", "rk-shocks"].forEach(box);
        (r.warnings || []).forEach(function (w) { status.appendChild(PK.info(T("rk_warn_" + w), "warn")); });
        var ex = excludedNote(r.excluded);
        if (ex) status.appendChild(ex);
        var shorter = commonNote(r.common);
        if (shorter) status.appendChild(shorter);
        if (r.dividends) status.appendChild(PK.info(T("rk_div_on") + (r.unadjusted.length ? " " + T("rk_div_plain", { l: r.unadjusted.map(PK.inst).join(", ") }) : "")));
        if (!r.available) {
            status.appendChild(PK.empty(r.risky_share > 0 ? T("rk_unavailable") : T("rk_empty")));
            done();
            return;
        }
        var v95 = r.var.filter(function (x) { return x.level === 0.95 && x.horizon === 1; })[0] || {};
        document.getElementById("rk-summary").appendChild(PK.info(summary(r, v95)));
        var k = document.getElementById("rk-kpis");
        k.appendChild(PK.kpi(T("rk_k_total"), eur(r.total), null, "neutral"));
        k.appendChild(PK.kpi(T("rk_k_risky"), pct(r.risky_share, 0), T("rk_k_risky_sub"), "neutral"));
        k.appendChild(PK.kpi(T("rk_k_vol"), pct(r.volatility, 1), T("rk_k_vol_sub", { s: isNum(r.shrinkage) ? num(r.shrinkage, 2) : "—" }), "neutral"));
        k.appendChild(PK.kpi(T("rk_k_var"), pct(v95.hist, 2), T("rk_k_var_sub", { e: pct(v95.es_hist, 2) }), "neutral"));
        k.appendChild(PK.kpi(T("rk_k_dd"), pct(r.perf.max_dd, 1), T("rk_k_dd_sub", { n: r.n_days, a: r.start, b: r.end }), r.perf.max_dd < -0.3 ? "warning" : "neutral"));
        k.appendChild(PK.kpi(T("rk_k_cov"), pct(r.covered_weight, 0), T("rk_k_cov_sub"), r.covered_weight < r.risky_share - 1e-9 ? "warning" : "ok"));
        renderVar(r, v95);
        renderEquity(r);
        renderContrib(r);
        renderCorr(r);
        renderStress(r);
        renderShocks(r);
        done();
    }
    function withCi(v, ci) { return pct(v, 2) + (ci ? " [" + num(ci.lo * 100, 2) + " ; " + num(ci.hi * 100, 2) + "]" : ""); }
    function renderVar(r, v95) {
        var rows = r.var.map(function (x) {
            var o = x.overlap;
            return [pct(x.level, 0), T("rk_days", { n: x.horizon }), { cell: withCi(x.hist, x.ci && x.ci.var), cls: "neg" }, pct(x.gauss, 2), x.cf_status === "out_of_domain" ? { cell: T("rk_cf_out"), cls: "hint" } : pct(x.cf, 2),
                withCi(x.es_hist, x.ci && x.ci.es), pct(x.es_gauss, 2), !o ? "—" : isNum(o.value) ? pct(o.value, 2) : { cell: T("rk_not_measurable"), cls: "hint" }, !o ? "—" : int(o.independent) + (o.thin_tail ? " · " + T("rk_thin_tail") : "")];
        });
        var host = box("rk-var");
        host.appendChild(table(T("rk_s_var"), [T("rk_c_level"), T("rk_c_horizon"), T("rk_c_hist"), T("rk_c_gauss"), T("rk_c_cf"), T("rk_c_es_hist"), T("rk_c_es_gauss"), T("rk_c_overlap"), T("rk_c_indep")], rows, { num: [2, 3, 4, 5, 6, 7, 8] }));
        host.appendChild(PK.info(T("rk_var_note", { n: int(v95.n), s: num(v95.skew, 2), k: num(v95.kurt, 2) })));
        r.var.filter(function (x) { return x.ci && !x.ci.var; }).forEach(function (x) { host.appendChild(PK.info(T("rk_ci_thin", { l: pct(x.level, 0), t: num(x.ci.tail, 1), m: x.ci.min_tail }))); });
        host.appendChild(PK.note(T("rk_ci_hint")));
        host.appendChild(PK.note(T("rk_horizon_hint")));
        renderVarTest(r, host);
    }
    function renderVarTest(r, host) {
        host.appendChild(h("h3", { text: T("rk_oos_title") }));
        host.appendChild(PK.info(T("rk_oos_weights")));
        host.appendChild(table(T("rk_oos_title"), [T("rk_c_level"), T("rk_c_tested"), T("rk_c_breaches"), T("rk_c_kp"), T("rk_c_ind"), T("rk_c_joint")], r.var_backtest.map(function (b) {
            if (!b.measurable) return [pct(b.level, 0), T("rk_oos_short", { n: int(b.n), m: int(b.min_days) }), { cell: T("rk_not_measurable"), cls: "hint" }, "—", "—", "—"];
            return [pct(b.level, 0), int(b.n), int(b.breaches) + " / " + num(b.expected, 1), PK.pval(b.p_kupiec), PK.pval(b.p_independence), PK.pval(b.p_joint)];
        }), { num: [1, 2, 3, 4, 5] }));
        host.appendChild(PK.note(T("rk_oos_hint", { w: int(r.var_backtest[0].window) })));
        renderBreaches(r, host);
    }
    // Repère d'un dépassement : la forme dit le niveau (triangle creux à 95 %, losange plein à 99 %), la couleur ne porte rien seule.
    function breachMark(x, y, k, is99) {
        var d = is99 ? "M" + x + " " + (y - k) + "L" + (x + k) + " " + y + "L" + x + " " + (y + k) + "L" + (x - k) + " " + y + "Z"
            : "M" + (x - k) + " " + (y - k * 0.7) + "L" + (x + k) + " " + (y - k * 0.7) + "L" + x + " " + (y + k * 0.9) + "Z";
        return PK.s("path", { d: d, fill: is99 ? "var(--neg)" : "none", stroke: "var(--neg)", "stroke-width": 1.6, "data-breach": is99 ? "99" : "95" });
    }
    function legendMark(is99, text) {
        return h("span", { class: "ra-legend-item" }, [PK.s("svg", { viewBox: "0 0 16 16", width: 16, height: 16, "aria-hidden": "true" }, [breachMark(8, 8, 6, is99)]), text]);
    }
    function legendDash(dash, text) {
        return h("span", { class: "ra-legend-item" }, [PK.s("svg", { viewBox: "0 0 24 8", width: 24, height: 8, "aria-hidden": "true" }, [PK.s("line", { x1: 0, x2: 24, y1: 4, y2: 4, stroke: "var(--text-2)", "stroke-width": 1.6, "stroke-dasharray": dash })]), text]);
    }
    function renderBreaches(r, host) {
        var c = r.returns_curve, xs = c.dates.map(PK.dateMs), byDate = {};
        r.var_backtest.forEach(function (b) { b.days.forEach(function (d) { (byDate[d.date] = byDate[d.date] || { ret: d.return, v: {} }).v[b.level] = d.var; }); });
        var days = Object.keys(byDate).sort(), measured = r.var_backtest.filter(function (b) { return b.measurable; });
        host.appendChild(h("h3", { text: T("rk_ret_title") }));
        if (!measured.length) { host.appendChild(PK.info(T("rk_ret_none_measurable"))); return; }
        var W = Math.max(320, Math.min(780, host.clientWidth || 780)), lo = xs[0], hi = xs[xs.length - 1], pad = (hi - lo) * 0.01;
        var lines = measured.map(function (b) { return { level: b.level, dash: b.level === 0.99 ? "2 3" : "7 4", y: c.var[b.level].map(function (v) { return isNum(v) ? -v : null; }) }; });
        var title = T("rk_ret_aria", { a: r.start, b: r.end }) + " " + measured.map(function (b) { return T("rk_ret_count", { n: int(b.breaches), l: pct(b.level, 0) }); }).join(" ");
        var P = PK.plot({ w: W, h: 260, x: { type: "time", domain: [lo - pad, hi + pad] }, y: { domain: PK.extent([c.returns].concat(lines.map(function (l) { return l.y; })), 0.08), fmt: function (v) { return pct(v, 1); } }, title: title });
        PK.line(P, xs, c.returns, { color: "var(--ra-c1)", width: 1, opacity: 0.7 });
        lines.forEach(function (l) { PK.line(P, xs, l.y, { color: "var(--text-2)", width: 1.4, dash: l.dash, step: true }); });
        days.forEach(function (d) { P.add(breachMark(P.X(PK.dateMs(d)), P.Y(byDate[d].ret), 5, byDate[d].v[0.99] !== undefined)); });
        PK.hover(P, function (xv) {
            var k = nearest(xs, xv), hit = byDate[c.dates[k]];
            return [c.dates[k], T("rk_c_return") + " " + spct(c.returns[k], 2)].concat(lines.filter(function (l) { return isNum(l.y[k]); }).map(function (l) { return T("rk_ret_var", { l: pct(l.level, 0) }) + " " + spct(l.y[k], 2); }),
                hit ? [T("rk_ret_breach", { l: pct(hit.v[0.99] !== undefined ? 0.99 : 0.95, 0) })] : []);
        });
        host.appendChild(h("div", { class: "ra-legend" }, lines.map(function (l) { return legendDash(l.dash, T("rk_ret_var", { l: pct(l.level, 0) })); }).concat(
            measured.map(function (b) { return legendMark(b.level === 0.99, T("rk_ret_breach", { l: pct(b.level, 0) })); }))));
        host.appendChild(P.node);
        if (!days.length) { host.appendChild(PK.info(T("rk_ret_no_breach"))); return; }
        host.appendChild(h("h3", { text: T("rk_ret_last", { n: Math.min(8, days.length), t: int(days.length) }) }));
        host.appendChild(table(T("rk_ret_title"), [T("rk_c_date"), T("rk_c_return")].concat(measured.map(function (b) { return T("rk_ret_var", { l: pct(b.level, 0) }); }), [T("rk_c_crossed")]), days.slice(-8).reverse().map(function (d) {
            var k = c.dates.indexOf(d);
            return [d, { cell: spct(byDate[d].ret, 2), cls: "neg" }].concat(lines.map(function (l) { return spct(l.y[k], 2); }), [measured.filter(function (b) { return byDate[d].v[b.level] !== undefined; }).map(function (b) { return pct(b.level, 0); }).join(", ")]);
        }), { num: measured.map(function (_, i) { return i + 2; }).concat([1]) }));
    }
    function renderEquity(r) {
        var xs = r.dates.map(PK.dateMs), host = box("rk-equity");
        var p = r.perf;
        host.appendChild(PK.info([T("rk_perf_total") + " " + spct(p.total, 1), T("rk_perf_cagr") + " " + spct(p.cagr, 1), T("rk_perf_vol") + " " + pct(p.vol, 1), T("rk_perf_sharpe") + " " + num(p.sharpe, 2), T("rk_perf_dd") + " " + pct(p.max_dd, 1)].join(" · ")));
        host.appendChild(h("div", { class: "ra-block" }, [h("h3", { text: T("rk_equity") }), overlay(T("rk_equity"), [{ x: xs, y: r.equity, color: "var(--ra-c1)", area: true, areaBase: 1 }], function (v) { return num(v, 2); }, { zero: false })]));
        host.appendChild(h("div", { class: "ra-block" }, [h("h3", { text: T("rk_drawdown") }), overlay(T("rk_drawdown"), [{ x: xs, y: r.drawdown, color: "var(--neg)", area: true }], function (v) { return pct(v, 0); }, { h: 190 })]));
        host.appendChild(h("h3", { text: T("rk_worst_days") }));
        host.appendChild(table(T("rk_worst_days"), [T("rk_c_date"), T("rk_c_return")], r.worst_days.map(function (d) { return [d.date, { cell: spct(d.return, 2), cls: "neg" }]; }), { num: [1] }));
    }
    function renderContrib(r) {
        var host = box("rk-contrib"), mx = Math.max.apply(null, r.contributions.map(function (c) { return Math.max(c.share, c.weight / (r.covered_weight || 1)); }).concat([0.01]));
        host.appendChild(h("div", { class: "ra-hbars" }, r.contributions.map(function (c) {
            return h("div", { class: "ra-hbar" }, [h("span", { class: "ra-hbar-label", title: c.symbol, text: PK.inst(c.symbol) }),
                h("span", { class: "ra-hbar-track", title: T("rk_c_share") + " " + pct(c.share, 1) }, [h("i", { style: { width: (c.share / mx * 100).toFixed(1) + "%", background: "var(--ra-c1)" } })]),
                h("span", { class: "ra-hbar-val pk-mono", text: pct(c.share, 0) })]);
        })));
        host.appendChild(table(T("rk_s_contrib"), [T("rk_c_symbol"), T("rk_c_weight"), T("rk_c_vol"), T("rk_c_share"), T("rk_c_contrib"), T("rk_c_es_share"), T("rk_c_es_part")],
            r.contributions.map(function (c) { return [PK.inst(c.symbol), pct(c.weight, 1), pct(c.vol, 1), pct(c.share, 1), pct(c.contribution, 2), pct(c.es_share, 1), pct(c.es, 2)]; }), { num: [1, 2, 3, 4, 5, 6] }));
        host.appendChild(PK.note(T("rk_es_hint")));
        if (r.bets) {
            host.appendChild(PK.info(T("rk_bets", { d: num(r.bets.diversification, 1), n: int(r.bets.n), e: num(r.bets.entropy, 1), f: pct(r.bets.first_share, 0) })));
            host.appendChild(PK.note(T("rk_bets_hint")));
        }
    }
    function renderCorr(r) {
        var c = r.correlation, host = box("rk-corr");
        host.appendChild(corrHeat(T("rk_s_corr"), c));
        renderPairs(c, host);
        renderRegimes(r.regimes, host);
    }
    function span(ci, i, j) { return "[" + num(ci.lo[i][j], 2) + " ; " + num(ci.hi[i][j], 2) + "]"; }
    // RP12 : les paires les plus liées, chacune avec son intervalle (la carte le donne aussi au survol).
    function renderPairs(c, host) {
        var pairs = [];
        if (!c.ci) return;
        c.symbols.forEach(function (a, i) { for (var j = i + 1; j < c.symbols.length; j++) pairs.push({ i: i, j: j, v: c.values[i][j] }); });
        if (!pairs.length) return;
        pairs.sort(function (a, b) { return Math.abs(b.v) - Math.abs(a.v); });
        host.appendChild(h("h3", { text: T("rk_pairs_title") }));
        host.appendChild(table(T("rk_pairs_title"), [T("rk_c_pair"), T("rk_c_corr"), T("rk_c_effect_ci")], pairs.slice(0, 6).map(function (p) {
            return [PK.inst(c.symbols[p.i]) + " / " + PK.inst(c.symbols[p.j]), num(p.v, 2), span(c.ci, p.i, p.j)];
        }), { num: [1, 2] }));
        host.appendChild(PK.note(T("rk_pairs_hint")));
    }
    function corrHeat(title, c) {
        return heat(title, c.symbols.map(PK.instName), c.symbols.map(PK.instName), function (i, j) {
            var v = c.values[i][j];
            return { text: num(v, 2), intensity: Math.abs(v), base: v < 0 ? "var(--ra-c2)" : "var(--ra-c1)", title: PK.inst(c.symbols[i]) + " / " + PK.inst(c.symbols[j]) + (c.ci && i !== j ? " " + span(c.ci, i, j) : "") };
        });
    }
    // AF8 : les mêmes corrélations les jours calmes et les jours agités, côte à côte.
    function renderRegimes(g, host) {
        host.appendChild(h("h3", { text: T("rk_reg_title") }));
        if (!g.available) { host.appendChild(PK.info(T("rk_reg_short", { n: int(g.n), m: int(g.needed) }))); return; }
        host.appendChild(PK.info(T("rk_reg_head", { c: num(g.calm.mean, 2), s: num(g.stressed.mean, 2), lo: num(g.gap_ci.lo, 2), hi: num(g.gap_ci.hi, 2), a: g.start, b: g.end })));
        host.appendChild(h("div", { style: { display: "grid", gap: "16px", "grid-template-columns": "repeat(auto-fit, minmax(min(100%, 300px), 1fr))" } }, ["calm", "stressed"].map(function (k) {
            var title = T("rk_reg_" + k, { n: int(g[k].n), v: pct(g[k].vol, 0) });
            return h("div", { style: { "min-width": 0 } }, [h("h4", { text: title }), corrHeat(title, { symbols: g.symbols, values: g[k].values })]);
        })));
        host.appendChild(PK.note(T("rk_reg_hint")));
    }
    // AM7 : quelles lignes n'existaient pas pendant l'épisode, et depuis quand elles cotent.
    function missingText(list) {
        if (!list.length) return T("rk_miss_none");
        var shown = list.slice(0, 4).map(function (m) { return PK.inst(m.symbol) + " (" + pct(m.weight, 1) + ", " + T("rk_miss_" + m.reason, { d: m.date }) + ")"; });
        return shown.join(" ; ") + (list.length > 4 ? " ; " + T("rk_miss_more", { n: list.length - 4, w: pct(list.slice(4).reduce(function (a, m) { return a + m.weight; }, 0), 1) }) : "");
    }
    function renderStress(r) {
        var rows = r.stress.map(function (w) {
            var worst = w.legs.length ? w.legs[0] : null;
            return [T("rk_w_" + w.key), w.start + " → " + w.end, pct(w.coverage, 0), w.sufficient ? { cell: spct(w.return_risky, 1), cls: "neg" } : { cell: T("rk_insufficient"), cls: "hint" },
                w.sufficient ? { cell: spct(w.return_total, 1), cls: "neg" } : "—", worst && w.sufficient ? PK.inst(worst.symbol) + " " + spct(worst.return, 0) : "—", missingText(w.missing)];
        });
        box("rk-stress").appendChild(table(T("rk_s_stress"), [T("rk_c_window"), T("rk_c_period"), T("rk_c_cover"), T("rk_c_ret_risky"), T("rk_c_ret_total"), T("rk_c_worst"), T("rk_c_missing")], rows, { num: [2, 3, 4] }));
        var usable = r.stress.filter(function (w) { return w.sufficient; });
        if (usable.length) document.getElementById("rk-stress").appendChild(waterfall(usable, usable[usable.length - 1].key));
    }
    // AF10 : la perte d'un épisode, ligne par ligne, en cascade. Chaque barre part de là où la précédente s'arrête ; la dernière est le total.
    function waterfall(list, key) {
        var w = list.filter(function (x) { return x.key === key; })[0], legs = w.legs.slice().sort(function (a, b) { return a.contribution - b.contribution; });
        var steps = legs.slice(0, 11).map(function (l) { return { label: PK.inst(l.symbol), v: l.contribution, tip: spct(l.return, 1) + " × " + pct(l.weight, 1) }; });
        var sum = function (a) { return a.reduce(function (t, l) { return t + l.contribution; }, 0); };
        if (legs.length > 11) steps.push({ label: T("rk_wf_others", { n: legs.length - 11 }), v: sum(legs.slice(11)) });
        var rest = w.return_total - sum(legs);
        if (w.missing.length && Math.abs(rest) > 1e-9) steps.push({ label: T("rk_wf_rest"), v: rest, muted: true });
        var ends = cascade(steps), lo = ends.lo, hi = ends.hi;
        steps.push({ label: T("rk_wf_total"), from: 0, v: w.return_total, total: true });
        var span = (hi - lo) || 1, box = h("div", { class: "ra-block" }, [h("h3", { text: T("rk_wf_title") }),
            h("div", { class: "ra-controls" }, [PK.select(list.map(function (x) { return { value: x.key, label: T("rk_w_" + x.key) }; }), key, function (v) { box.replaceWith(waterfall(list, v)); }, T("rk_c_window"))]),
            h("div", { class: "ra-hbars", role: "list" }, steps.map(function (s) {
                var left = (Math.min(s.from, s.from + s.v) - lo) / span * 100, color = s.total ? "var(--text-2)" : s.muted ? "var(--text-3)" : s.v < 0 ? "var(--neg)" : "var(--pos)";
                return h("div", { class: "ra-hbar", role: "listitem" }, [h("span", { class: "ra-hbar-label", title: s.label, text: s.label }),
                    h("span", { class: "ra-hbar-track", title: s.tip || "" }, [h("i", { style: { "margin-left": left.toFixed(2) + "%", width: Math.max(0.5, Math.abs(s.v) / span * 100).toFixed(2) + "%", background: color } })]),
                    h("span", { class: "ra-hbar-val pk-mono", text: spct(s.v, 1) })]);
            })), PK.note(T(w.missing.length ? "rk_wf_note_rest" : "rk_wf_note"))]);
        return box;
    }
    // Départ de chaque barre (`from`) et étendue de la cascade, zéro compris.
    function cascade(steps) {
        var at = 0, lo = 0, hi = 0;
        steps.forEach(function (s) { s.from = at; at += s.v; lo = Math.min(lo, at); hi = Math.max(hi, at); });
        return { lo: lo, hi: hi };
    }
    function renderShocks(r) {
        box("rk-shocks").appendChild(table(T("rk_s_shocks"), [T("rk_c_shock"), T("rk_c_loss"), T("rk_c_amount")], r.shocks.map(function (s) { return [spct(s.shock, 0), { cell: spct(s.loss_total, 1), cls: "neg" }, eur(s.loss_total * r.total)]; }), { num: [0, 1, 2] }));
    }
    var REPORT = ["rk-var", "rk-equity", "rk-contrib", "rk-corr", "rk-stress", "rk-shocks"];
    // RA6 : l'ancien résultat s'affiche tout de suite avec son heure, le nouveau le remplace dès qu'il est prêt.
    function loadReport() {
        var n = ++seq.report, q = PK.qs({ source: st.source, lookback: st.lookback, dividends: st.dividends }), shown = false;
        ["rk-status", "rk-summary", "rk-kpis"].forEach(box);
        REPORT.forEach(loading);
        var last = PK.fetchJSON("/api/risque/report/last?" + q).then(function (d) {
            if (n !== seq.report || shown || !d.result || d.fresh) return;
            shown = true;
            renderReport(d.result);
            document.getElementById("rk-status").appendChild(PK.info(T("rk_stale", { d: new Date(d.computed_at).toLocaleString(document.documentElement.lang) })));
        }).catch(function () { /* facultatif : le calcul en cours fera foi */ });
        return PK.fetchJSON("/api/risque/report?" + q).then(function (r) { if (n === seq.report) { shown = true; renderReport(r); } })
            .catch(function (e) {
                return last.then(function () {
                    if (n !== seq.report) return;
                    if (shown) document.getElementById("rk-status").appendChild(h("p", { class: "banner banner-error", role: "alert", text: T("rk_stale_error") + " " + e.message }));
                    else REPORT.forEach(function (id) { fail(id, e); });
                });
            });
    }

    // ------------------------------------------------------------------------------- blocs lents, après le rapport
    // `path` lu puis affiché dans `ids[0]` ; une réponse dépassée par un autre choix de portefeuille est ignorée.
    function loadBlock(key, path, params, ids, render) {
        var n = seq[key] = (seq[key] || 0) + 1;
        ids.forEach(box); loading(ids[0]);
        return PK.fetchJSON(path + "?" + PK.qs(params)).then(function (d) { if (n === seq[key]) { ids.forEach(box); render(d); done(); } })
            .catch(function (e) { if (n === seq[key]) { ids.forEach(box); fail(ids[0], e); } });
    }
    // IM9, QT3, QT4 : la même VaR à un jour, avec et sans la volatilité du moment, jugée sur les mêmes jours.
    function renderModels(d) {
        var v = d.var, host = document.getElementById("rk-models");
        host.appendChild(h("h3", { text: T("rk_mod_title") }));
        if (!v.available) host.appendChild(PK.info(T("rk_mod_short", { n: int(v.n), m: int(v.needed) })));
        else {
            host.appendChild(PK.info(T(v.garch ? "rk_mod_head" : "rk_mod_head_nogarch", { n: int(v.n), a: v.start, b: v.end })));
            var rows = [];
            v.levels.forEach(function (l) {
                l.rows.forEach(function (r) {
                    rows.push([pct(l.level, 0), T("rk_mod_row", { m: T("rk_mod_" + r.model), n: int(r.window) }), pct(r.var_next, 2), pct(r.es_next, 2), int(r.breaches) + " / " + num(l.expected, 0), PK.pval(r.p_kupiec), PK.pval(r.p_joint),
                        r.gain === null ? T("rk_mod_ref") : spct(r.gain, 1), PK.pval(r.dm_p), r.es_test ? PK.pval(r.es_test.pvalue) : "—",
                        PK.pval(r.p_dq), r.model === "hist" ? T("rk_mod_ref") : r.fz ? T("rk_mod_fz", { g: spct(r.fz.gap, 1), p: PK.pval(r.fz.p) }) : "—"]);
                });
            });
            host.appendChild(table(T("rk_mod_title"), [T("rk_c_level"), T("rk_c_model"), T("rk_c_var_next"), T("rk_c_es_next"), T("rk_c_breaches"), T("rk_c_kp"), T("rk_c_joint"), T("rk_c_gain"), T("rk_c_dm"), T("rk_c_es_p"), T("rk_c_dq"), T("rk_c_fz")], rows, { num: [2, 3, 4, 5, 6, 7, 8, 9, 10, 11] }));
            v.levels.forEach(function (l) { host.appendChild(modelRange(l)); });
            host.appendChild(PK.info(T("rk_range_hint")));
            host.appendChild(PK.note(T("rk_mod_hint")));
            host.appendChild(PK.note(T("rk_mod_es_hint")));
            host.appendChild(PK.note(T("rk_mod_fz_hint")));
        }
        renderCov(d.cov);
    }
    // RP4 : l'écart entre les calculs qu'aucun test ne rejette ; il mesure ce que l'historique ne tranche pas.
    function modelRange(l) {
        var g = l.range, v = { l: pct(l.level, 0), n: int(l.rows.length), k: int(g.kept) };
        if (!g.available) return PK.info(T("rk_range_" + g.reason, v));
        if (g.kept === 1) return PK.info(T("rk_range_one", { l: v.l, n: v.n, a: pct(g.low, 2) }));
        return PK.info(T("rk_range", { l: v.l, n: v.n, k: v.k, a: pct(g.low, 2), b: pct(g.high, 2), m: pct(g.median, 2), s: pct(g.spread, 0) }));
    }

    // RP5, RP6, RP8 : ce que les lignes ont en commun, la part des devises et la durée d'un repli. Après le rapport.
    function renderStructure(d) {
        if (!d.available) return;
        renderRecovery(d.recovery); renderGroups(d.groups); renderCurrency(d.currency);
    }
    function renderRecovery(r) {
        var host = document.getElementById("rk-recovery");
        host.appendChild(h("h3", { text: T("rk_rec_title") }));
        if (!r.available) { host.appendChild(PK.info(T("rk_rec_" + r.reason, { n: int(r.n), m: int(r.needed), d: pct(r.depth, 1), f: pct(r.min_depth, 0) }))); return; }
        host.appendChild(PK.info(T("rk_rec_head", { d: pct(r.depth, 1), p: r.peak, e: r.end })));
        host.appendChild(table(T("rk_rec_title"), [T("rk_c_after"), T("rk_c_still"), T("rk_c_margin")], r.rows.map(function (x) {
            return [T("rk_rec_" + x.days), pct(x.probability, 0), T("rk_rec_span", { a: pct(x.lo, 0), b: pct(x.hi, 0) })];
        }), { num: [1, 2] }));
        host.appendChild(PK.info(T("rk_rec_hint")));
    }
    function renderGroups(g) {
        var host = document.getElementById("rk-groups");
        if (!g.available) return;
        host.appendChild(h("h3", { text: T("rk_grp_title") }));
        var merged = g.groups.filter(function (x) { return x.symbols.length > 1; });
        host.appendChild(PK.info(merged.length ? T("rk_grp_head", { n: int(g.n_lines), k: int(g.n_groups), e: num(g.effective, 1), t: num(g.threshold, 1) }) : T("rk_grp_none", { n: int(g.n_lines), t: num(g.threshold, 1) })));
        if (merged.length) host.appendChild(table(T("rk_grp_title"), [T("rk_c_bet"), T("rk_cmp_lines"), T("rk_c_weight"), T("rk_c_share")], g.groups.map(function (x) {
            return [x.symbols.map(PK.inst).join(", "), int(x.symbols.length), pct(x.weight, 1), pct(x.risk_share, 0)];
        }), { num: [1, 2, 3] }));
        host.appendChild(PK.info(T("rk_grp_hint")));
    }
    function renderCurrency(c) {
        var host = document.getElementById("rk-currency");
        host.appendChild(h("h3", { text: T("rk_cur_title") }));
        if (c.unknown.length) host.appendChild(PK.info(T("rk_cur_unknown", { l: c.unknown.map(function (u) { return PK.inst(u.symbol) + " (" + pct(u.weight, 1) + ")"; }).join(", ") }), "warn"));
        if (!c.foreign) { if (!c.unknown.length) host.appendChild(PK.info(T("rk_cur_none"))); return; }
        if (!c.available) { host.appendChild(PK.info(T(c.reason === "no_rate" ? "rk_cur_no_rate" : "rk_cur_short"))); return; }
        host.appendChild(PK.info(T("rk_cur_head", { s: pct(c.share, 0), v: pct(c.vol, 1), h: pct(c.vol_hedged, 1), a: c.start, b: c.end })));
        host.appendChild(table(T("rk_cur_title"), [T("rk_c_currency"), T("rk_c_weight"), T("rk_c_share")], c.rows.map(function (r) { return [r.currency, pct(r.exposure, 1), pct(r.share, 1)]; }), { num: [1, 2] }));
        host.appendChild(PK.info(T("rk_cur_hint")));
    }
    function loadStructure() { return loadBlock("structure", "/api/risque/structure", { source: st.source, lookback: st.lookback, dividends: st.dividends }, ["rk-groups", "rk-currency", "rk-recovery"], renderStructure); }

    function renderCov(c) {
        var host = document.getElementById("rk-cov");
        if (c.n_assets < 2) return;
        host.appendChild(h("h3", { text: T("rk_cov_title") }));
        if (!c.available) { host.appendChild(PK.info(T("rk_cov_short", { n: int(c.n), m: int(c.needed) }))); return; }
        host.appendChild(PK.info(T("rk_cov_head", { n: int(c.n), a: c.start, b: c.end })));
        host.appendChild(table(T("rk_cov_title"), [T("rk_c_model"), T("rk_c_qlike"), T("rk_c_dm"), T("rk_c_score"), T("rk_c_dm"), T("rk_c_ratio")], c.rows.map(function (r) {
            return [T("rk_cov_" + r.model.replace(".", "")), num(r.qlike, 3), PK.pval(r.dm_qlike), num(r.score, 3), PK.pval(r.dm_score), num(r.vol_ratio, 2)];
        }), { num: [1, 2, 3, 4, 5] }));
        host.appendChild(PK.note(T("rk_cov_hint")));
    }

    // IM8 : choc sur un facteur de marché à la fois, à partir des sensibilités estimées.
    function renderFactors(d) {
        var host = document.getElementById("rk-factors");
        host.appendChild(h("h3", { text: T("rk_fac_title") }));
        if (d.missing.length) host.appendChild(PK.info(T("rk_fac_missing", { l: d.missing.map(function (k) { return T("rk_fac_" + k); }).join(", ") }), "warn"));
        if (!d.available) { host.appendChild(PK.info(T("rk_fac_short", { n: int(d.n), m: int(d.needed) }))); return; }
        host.appendChild(PK.info(T("rk_fac_head", { n: int(d.n), a: d.start, b: d.end, r: pct(d.r2, 0) })));
        host.appendChild(table(T("rk_fac_title"), [T("rk_c_factor"), T("rk_c_shock"), T("rk_c_effect"), T("rk_c_effect_ci"), T("rk_c_beta"), T("rk_c_p"), T("rk_c_most")], d.factors.map(function (f) {
            var top = f.lines.slice().sort(function (a, b) { return Math.abs(b.effect) - Math.abs(a.effect); })[0], sure = f.effect_lo * f.effect_hi > 0;
            return [T("rk_fac_" + f.key), f.kind === "diff" ? T("rk_fac_points", { n: "+" + num(f.shock, 0) }) : spct(f.shock, 0), { cell: spct(f.effect, 1), cls: sure ? (f.effect < 0 ? "neg" : "pos") : "hint" },
                "[" + num(f.effect_lo * 100, 1) + " ; " + num(f.effect_hi * 100, 1) + "]", num(f.beta, 2), PK.pval(f.p), PK.inst(top.symbol) + " " + spct(top.effect, 1)];
        }), { num: [1, 2, 3, 4, 5] }));
        host.appendChild(PK.note(T("rk_fac_hint")));
        renderScenarios(host, d);
        renderReverse(host, d.reverse);
    }
    function move(kind, v) { return kind === "diff" ? T(Math.abs(v) < 2 ? "rk_fac_points" : "rk_fac_points_n", { n: PK.signed(v, Number.isInteger(v) ? 0 : 1) }) : spct(v, 0); }
    // Plusieurs facteurs à la fois, et le VIX, qui recoupe le choc sur les actions au lieu de s'y ajouter.
    function renderScenarios(host, d) {
        var kinds = {}, rows = d.scenarios.map(function (s) { return { name: T("rk_sc_" + s.key), what: s }; });
        d.factors.forEach(function (f) { kinds[f.key] = f.kind; });
        if (d.vix) rows.push({ name: T("rk_sc_vix"), what: d.vix });
        if (!rows.length) return;
        host.appendChild(h("h3", { text: T("rk_sc_title") }));
        host.appendChild(table(T("rk_sc_title"), [T("rk_c_scenario"), T("rk_c_moves"), T("rk_c_effect"), T("rk_c_effect_ci")], rows.map(function (r) {
            var s = r.what, sure = s.effect_lo * s.effect_hi > 0;
            var moves = s.moves ? Object.keys(s.moves).map(function (k) { return T("rk_sf_" + k) + " " + move(kinds[k], s.moves[k]); }).join(", ") : "VIX " + move("diff", s.shock);
            return [r.name, moves, { cell: spct(s.effect, 1), cls: sure ? (s.effect < 0 ? "neg" : "pos") : "hint" }, "[" + num(s.effect_lo * 100, 1) + " ; " + num(s.effect_hi * 100, 1) + "]"];
        }), { num: [2, 3] }));
        host.appendChild(PK.note(T("rk_sc_hint")));
    }
    function rough(x) { var k = Math.pow(10, Math.floor(Math.log10(x))); return Math.round(x / k) * k; }          // un seul chiffre significatif
    // Le raisonnement inverse : la perte est fixée, le tableau dit quel mouvement la produirait le plus vraisemblablement.
    function renderReverse(host, r) {
        if (!r) return;
        host.appendChild(h("h3", { text: T("rk_rev_title", { l: pct(r.loss, 0) }) }));
        host.appendChild(PK.info(T(r.impossible ? "rk_rev_impossible" : "rk_rev_head", { l: pct(r.loss, 0), d: num(r.distance, 1) })));
        if (r.impossible) return;
        if (r.probability > 0) host.appendChild(PK.info(T("rk_rev_odds", { n: int(rough(1 / r.probability)) })));
        host.appendChild(table(T("rk_rev_title", { l: pct(r.loss, 0) }), [T("rk_c_symbol"), T("rk_c_shock"), T("rk_c_effect")], r.rows.slice(0, 8).map(function (x) {
            return [PK.inst(x.symbol), spct(x.move, 1), spct(x.contribution, 1)];
        }), { num: [1, 2] }));
        host.appendChild(PK.note(T("rk_rev_hint")));
    }

    // IM10 : séances nécessaires pour vendre chaque ligne sans dépasser 10 % du volume moyen.
    function renderLiquidity(d) {
        var host = document.getElementById("rk-liq");
        if (!d.available) { host.appendChild(PK.empty(T("rk_empty"))); return; }
        host.appendChild(PK.info(T("rk_liq_head", { a: pct(d.sold["1"], 0), b: pct(d.sold["5"], 0), c: pct(d.sold["20"], 0), m: pct(d.measured_share, 0) })));
        host.appendChild(table(T("rk_s_liq"), [T("rk_c_symbol"), T("rk_c_value"), T("rk_c_turnover_day"), T("rk_c_days")], d.rows.map(function (r) {
            return [PK.inst(r.symbol), eur(r.value), isNum(r.volume_value) ? eur(r.volume_value) : "—", isNum(r.days) ? (r.days < 1 ? T("rk_liq_less") : num(r.days, 1)) : { cell: T("rk_liq_none"), cls: "hint" }];
        }), { num: [1, 2, 3] }));
        host.appendChild(PK.note(T("rk_liq_hint")));
    }

    // IM11 : deux comptes ou deux fonds, mesurés sur les mêmes jours. Calculé sur demande : lire un fonds prend quelques secondes.
    function cmpOptions() { return accountOptions().concat(st.funds.map(function (f) { return { value: f.value, label: T("rk_cmp_fund", { n: f.name }) }; })); }
    function cmpControls() {
        var c = box("rk-cmp-controls"), opts = cmpOptions();
        ["a", "b"].forEach(function (k) { c.appendChild(PK.select(opts, st.cmp[k], function (v) { st.cmp[k] = v; }, T("rk_cmp_" + k))); });
        var b = h("button", { type: "button", class: "btn-secondary", text: T("rk_cmp_run") });
        b.addEventListener("click", function () { loadBlock("cmp", "/api/risque/compare", { a: st.cmp.a, b: st.cmp.b, lookback: st.lookback || 5000 }, ["rk-cmp"], renderCompare); });
        c.appendChild(b);
    }
    function renderCompare(d) {
        var host = document.getElementById("rk-cmp"), ex = excludedNote(d.excluded);
        if (ex) host.appendChild(ex);
        if (!d.available) {
            host.appendChild(PK.empty(T("rk_cmp_" + d.reason, { n: int(d.n) })));
            var cut = commonNote(d.common);
            if (cut) host.appendChild(cut);
            return;
        }
        var names = d.sides.map(function (s) { return (cmpOptions().filter(function (o) { return o.value === s.label; })[0] || { label: s.label }).label; });
        host.appendChild(PK.info(T("rk_cmp_head", { n: int(d.n), a: d.start, b: d.end, c: num(d.correlation, 2), g: pct(d.gap_vol, 1) })));
        function row(label, f) { return [label].concat(d.sides.map(f)); }
        var rows = [row(T("rk_cmp_gross"), function (s) { return pct(s.gross, 0) + (s.net < s.gross - 1e-9 ? " (" + T("rk_cmp_net", { n: spct(s.net, 0) }) + ")" : ""); }), row(T("rk_cmp_lines"), function (s) { return int(s.n_lines); }),
            row(T("rk_c_cover"), function (s) { return pct(s.coverage, 0); }), row(T("rk_k_vol"), function (s) { return pct(s.vol, 1); }), row(T("rk_k_var"), function (s) { return pct(s.var, 2); }),
            row(T("rk_cmp_es"), function (s) { return pct(s.es, 2); }), row(T("rk_k_dd"), function (s) { return pct(s.max_dd, 1); }), row(T("rk_cmp_worst"), function (s) { return spct(s.worst_day, 1); }),
            row(T("rk_cmp_bets"), function (s) { return s.bets ? num(s.bets.diversification, 1) : "—"; })]
            .concat(Object.keys(d.sides[0].stress).map(function (k) { return row(T("rk_w_" + k), function (s) { return isNum(s.stress[k]) ? spct(s.stress[k], 1) : T("rk_insufficient"); }); }));
        host.appendChild(table(T("rk_s_cmp"), [T("rk_cmp_measure")].concat(names), rows, { num: [1, 2] }));
        host.appendChild(h("h3", { text: T("rk_cmp_gaps") }));
        host.appendChild(table(T("rk_cmp_gaps"), [T("rk_c_symbol")].concat(names, [T("rk_c_gap")]), d.lines.slice(0, 12).map(function (l) { return [PK.inst(l.symbol), pct(l.a, 1), pct(l.b, 1), (l.a > l.b ? "+" : "") + num((l.a - l.b) * 100, 1)]; }), { num: [1, 2, 3] }));
        if (d.lines.length > 12) host.appendChild(PK.info(T("rk_cmp_more", { n: d.lines.length - 12 })));
        host.appendChild(PK.note(T("rk_cmp_hint")));
    }

    // ------------------------------------------------------------------------------------ simulation
    function renderBacktest(d) {
        st.bt_data = d;
        var host = box("rk-bt");
        var ex = excludedNote(d.excluded);
        if (ex) host.appendChild(ex);
        if (!d.available) {
            host.appendChild(PK.empty(T("rk_bt_reason_" + (d.reason || "need_two_assets"), { n: d.n_common || 0 })));
            var cut = commonNote(d.common);
            if (cut) host.appendChild(cut);
            box("rk-attr");
            done();
            return;
        }
        var xs = d.dates.map(PK.dateMs);
        host.appendChild(PK.info(T("rk_bt_head", { a: d.start, b: d.end, n: int(d.n_days), s: d.limiting_asset, c: d.common_start })));
        var series = d.methods.map(function (m, i) { return { x: xs, y: m.equity, color: COLORS[i], label: methodLabel(m.method) }; });
        var dd = d.methods.map(function (m, i) { return { x: xs, y: m.drawdown, color: COLORS[i], label: methodLabel(m.method) }; });
        host.appendChild(PK.legend(d.methods.map(function (m, i) { return { color: COLORS[i], label: methodLabel(m.method), line: true }; })));
        host.appendChild(h("div", { class: "ra-block" }, [h("h3", { text: T("rk_bt_curves") }), overlay(T("rk_bt_curves"), series, function (v) { return num(v, 2); }, { zero: false })]));
        host.appendChild(h("div", { class: "ra-block" }, [h("h3", { text: T("rk_bt_dd") }), overlay(T("rk_bt_dd"), dd, function (v) { return pct(v, 0); }, { h: 190 })]));
        var best = Math.max.apply(null, d.methods.map(function (m) { return isNum(m.perf.sharpe) ? m.perf.sharpe : -Infinity; }));
        var rows = d.methods.map(function (m) {
            var ci = m.sharpe_ci;
            return [methodLabel(m.method), spct(m.perf.total, 1), spct(m.perf.cagr, 1), pct(m.perf.vol, 1), { cell: num(m.perf.sharpe, 2), cls: m.perf.sharpe === best ? "pos" : "" },
                isNum(ci.lo) ? "[" + num(ci.lo, 2) + " ; " + num(ci.hi, 2) + "]" : "—", { cell: pct(m.perf.max_dd, 1), cls: "neg" }, num(m.turnover_annual, 2) + " ×", pct(m.cost_annual, 2)];
        });
        host.appendChild(table(T("rk_s_bt"), [T("rk_c_rule"), T("rk_c_total"), T("rk_c_cagr"), T("rk_perf_vol"), T("rk_c_sharpe"), T("rk_c_sharpe_ci"), T("rk_c_maxdd"), T("rk_c_turn"), T("rk_c_cost")], rows, { num: [1, 2, 3, 4, 5, 6, 7, 8] }));
        host.appendChild(PK.note(T("rk_bt_note")));
        renderAttribution(d);
        done();
    }
    function renderAttribution(d) {
        var host = box("rk-attr");
        var ruleSel = PK.select(d.methods.map(function (m) { return { value: m.method, label: methodLabel(m.method) }; }), st.rule, function (v) { st.rule = v; renderAttribution(d); }, T("rk_f_rule"));
        host.appendChild(h("div", { class: "ra-controls" }, [ruleSel]));
        var m = d.methods.filter(function (x) { return x.method === st.rule; })[0] || d.methods[0];
        var mx = Math.max.apply(null, m.attribution.map(function (a) { return Math.abs(a.contribution); }).concat([1e-9]));
        host.appendChild(h("div", { class: "ra-hbars" }, m.attribution.map(function (a) {
            return h("div", { class: "ra-hbar" }, [h("span", { class: "ra-hbar-label", title: a.symbol, text: PK.inst(a.symbol) }),
                h("span", { class: "ra-hbar-track" }, [h("i", { style: { width: (Math.abs(a.contribution) / mx * 100).toFixed(1) + "%", background: a.contribution >= 0 ? "var(--pos)" : "var(--neg)" } })]),
                h("span", { class: "ra-hbar-val pk-mono", text: spct(a.contribution, 1) })]);
        })));
        var w = m.weights, wx = w.dates.map(PK.dateMs), lo = Math.min.apply(null, wx), hi = Math.max.apply(null, wx), pad = Math.max((hi - lo) * 0.01, 86400000);
        var P = PK.plot({ w: 780, h: 230, x: { type: "time", domain: [lo - pad, hi + pad] }, y: { domain: [0, Math.max(0.1, PK.extent(w.values, 0.05)[1])], fmt: function (v) { return pct(v, 0); } }, title: T("rk_weights_over_time") });
        w.symbols.forEach(function (s, j) { PK.line(P, wx, w.values.map(function (row) { return row[j]; }), { color: COLORS[j % COLORS.length], width: 1.5, step: true }); });
        PK.hover(P, function (xv) { var k = nearest(wx, xv); return k < 0 ? null : [w.dates[k]].concat(w.symbols.map(function (s, j) { return PK.inst(s) + " " + pct(w.values[k][j], 1); })); });
        host.appendChild(h("div", { class: "ra-block" }, [h("h3", { text: T("rk_weights_over_time") }), PK.legend(w.symbols.map(function (s, j) { return { color: COLORS[j % COLORS.length], label: PK.inst(s), line: true }; })), P.node]));
        done();
    }
    function loadBacktest() {
        var n = ++seq.bt;
        loading("rk-bt"); box("rk-attr");
        PK.fetchJSON("/api/risque/backtest?" + PK.qs({ source: st.source, lookback: st.bt.lookback, rebalance: st.bt.rebalance, cost: st.bt.cost })).then(function (d) { if (n === seq.bt) renderBacktest(d); })
            .catch(function (e) { if (n === seq.bt) fail("rk-bt", e); });
    }

    // ------------------------------------------------------------------------------------------ écarts
    function renderGaps(d) {
        var host = box("rk-gaps");
        var ex = excludedNote(d.excluded);
        if (ex) host.appendChild(ex);
        if (!d.available) { host.appendChild(PK.empty(T("rk_bt_reason_" + (d.reason || "need_two_assets"), { n: 0 }))); done(); return; }
        var rows = d.rows.map(function (r) {
            return [PK.inst(r.symbol), pct(r.current, 1), pct(r.target, 1), { cell: (r.gap > 0 ? "+" : "") + num(r.gap * 100, 1) + " pts", cls: r.outside_band ? (r.gap > 0 ? "pos" : "neg") : "" }, { cell: eur(r.amount), cls: r.outside_band ? "" : "hint" }, r.outside_band ? PK.chip(T("rk_yes"), "warn") : T("rk_no")];
        });
        host.appendChild(table(T("rk_s_gaps"), [T("rk_c_symbol"), T("rk_c_current"), T("rk_c_target"), T("rk_c_gap"), T("rk_c_gap_amount"), T("rk_c_band")], rows, { num: [1, 2, 3, 4] }));
        host.appendChild(PK.info(T("rk_gaps_note", { t: eur(d.turnover_amount), b: num(d.cost_bps, 0), c: eur(d.cost_estimate), n: d.n_outside, d: d.as_of })));
        done();
    }
    function loadGaps() {
        var n = ++seq.gap;
        loading("rk-gaps");
        PK.fetchJSON("/api/risque/rebalance?" + PK.qs({ source: st.source, method: st.gap.method, tolerance: st.gap.tol, cost: st.gap.cost })).then(function (d) { if (n === seq.gap) renderGaps(d); })
            .catch(function (e) { if (n === seq.gap) fail("rk-gaps", e); });
    }

    // RA5 : le rapport d'abord. Le reste ne part qu'une fois le rapport affiché (ou en échec), pour ne pas lui disputer le serveur.
    var LATE = ["rk-models", "rk-groups", "rk-factors", "rk-liq", "rk-bt", "rk-gaps"];
    function loadLate() {
        if (st.report && st.report.available === false) ["rk-models", "rk-cov", "rk-groups", "rk-currency", "rk-recovery", "rk-factors", "rk-liq"].forEach(box);      // rien à analyser : dit une seule fois, en haut
        else {
            loadBlock("models", "/api/risque/models", { source: st.source, dividends: st.dividends }, ["rk-models", "rk-cov"], renderModels);
            loadStructure();
            loadBlock("factors", "/api/risque/factors", { source: st.source }, ["rk-factors"], renderFactors);
            loadBlock("liq", "/api/risque/liquidity", { source: st.source }, ["rk-liq"], renderLiquidity);
        }
        loadBacktest(); loadGaps();
    }
    function reload() {
        var n = seq.all = (seq.all || 0) + 1;
        controls();
        LATE.forEach(loading);
        loadReport().then(function () { if (n === seq.all) loadLate(); });
    }
    btControls(); gapControls(); cmpControls();
    PK.fetchJSON("/api/risque/sources").then(function (s) { st.sources = s; controls(); cmpControls(); }).catch(function () { /* la liste des comptes est facultative */ });
    PK.fetchJSON("/api/risque/funds").then(function (f) { st.funds = f; cmpControls(); }).catch(function () { /* sans fonds, la comparaison garde les comptes */ });
    reload();
})();
