/* Page /volatilite : courbe des futures VIX, volatilité annoncée contre réalisée, options archivées (volatilité par échéance, sourire), prix et
   sensibilités d'une option. Lecture seule. Données : /api/volatilite/{curve,premium,archive,history,term,smile,option}. */
(function () {
    "use strict";
    var PK = window.PK, root = document.getElementById("vlt-root");
    if (!PK || !root) return;
    var T = PK.T, h = PK.h, num = PK.num, pct = PK.pct, spct = PK.spct, int = PK.int, isNum = PK.isNum, API = "/api/volatilite/";
    var BLUE = "var(--ra-c1)", ORANGE = "var(--ra-c2)";

    function box(id) { return PK.clear(document.getElementById(id)); }
    function fail(id, e) { box(id).appendChild(h("p", { class: "banner banner-error", role: "alert", text: T("ra_error") + " " + e.message })); }
    function done() { root.dispatchEvent(new CustomEvent("patrick:content", { bubbles: true })); }
    function grid(items) { return h("div", { class: "metric-grid ra-kpis" }, items); }
    function nearest(xs, v) { var best = 0; for (var i = 1; i < xs.length; i++) if (Math.abs(xs[i] - v) < Math.abs(xs[best] - v)) best = i; return best; }
    function timePlot(host, dates, series, fmt, title) {
        var xs = dates.map(PK.dateMs), P = PK.plot({ h: 240, x: { type: "time", domain: [xs[0], xs[xs.length - 1]] }, y: { domain: PK.extent(series.map(function (s) { return s.y; }), 0.06), fmt: fmt }, title: title });
        series.forEach(function (s) { PK.line(P, xs, s.y, { color: s.color, label: s.label }); });
        PK.hover(P, function (x) { var i = nearest(xs, x); return [dates[i]].concat(series.filter(function (s) { return isNum(s.y[i]); }).map(function (s) { return (s.label ? s.label + " : " : "") + fmt(s.y[i]); })); }, function (x) { return xs[nearest(xs, x)]; });
        host.appendChild(P.node);
    }

    function curve(d) {
        var host = box("vlt-curve"), kpis = box("vlt-kpis");
        if (!d.available) { host.appendChild(PK.empty(T("vlt_unavailable"))); return; }
        var front = d.curve.filter(function (p) { return p.days >= 5; })[0];
        kpis.appendChild(PK.kpi(T("vlt_k_vix"), num(d.spot, 1), T("vlt_k_vix_sub", { d: d.date }), "neutral"));
        kpis.appendChild(PK.kpi(T("vlt_k_state"), T("vlt_state_" + d.state), T("vlt_k_state_sub", { p: pct(d.contango_share, 0), d: d.first_day }), d.state === "contango" ? "neutral" : "warning"));
        kpis.appendChild(PK.kpi(T("vlt_k_basis"), spct(d.basis, 0), T("vlt_k_basis_sub", { n: int(front.days) }), "neutral"));
        kpis.appendChild(PK.kpi(T("vlt_k_roll"), spct(d.roll_month, 1), T("vlt_k_roll_sub"), "neutral"));
        kpis.appendChild(PK.kpi(T("vlt_k_long"), spct(d.long_total, 0), T("vlt_k_long_sub", { d: d.first_day, m: spct(d.long_best_month, 0) }), "neutral"));
        var both = [d.curve, d.month_ago], pts = [].concat.apply([], both), days = pts.map(function (p) { return p.days; });
        var P = PK.plot({ h: 260, x: { type: "linear", domain: [0, Math.max.apply(null, days) + 5], fmt: int, label: T("vlt_x_days") }, y: { domain: PK.extent([pts.map(function (p) { return p.settle; }).concat([d.spot])], 0.1), fmt: function (v) { return num(v, 0); }, label: T("vlt_y_level") }, title: T("vlt_chart_curve") });
        [[d.month_ago, "var(--text-3)", "4 4", T("vlt_month")], [d.curve, BLUE, null, T("vlt_now")]].forEach(function (s) {
            var x = s[0].map(function (p) { return p.days; }), y = s[0].map(function (p) { return p.settle; });
            if (!x.length) return;
            PK.line(P, x, y, { color: s[1], dash: s[2], label: s[3], width: 2 });
            PK.points(P, x, y, { color: s[1], r: 3, opacity: 1 });
        });
        PK.hline(P, d.spot, { label: "VIX" });
        var xs = d.curve.map(function (p) { return p.days; });
        PK.hover(P, function (x) { var p = d.curve[nearest(xs, x)]; return [p.expiry, T("vlt_tip_days", { n: int(p.days), v: num(p.settle, 2) })]; }, function (x) { return xs[nearest(xs, x)]; });
        host.appendChild(P.node);
        host.appendChild(PK.legend([{ label: T("vlt_now"), color: BLUE, line: true }, { label: T("vlt_month"), color: "var(--text-3)", line: true }]));
        host.appendChild(h("h3", { text: T("vlt_chart_slope") }));
        timePlot(host, d.slope.dates, [{ y: d.slope.values, color: BLUE }], function (v) { return pct(v, 0); }, T("vlt_chart_slope"));
    }

    var asked = 0;
    function premium(symbol) {
        var mine = ++asked;
        PK.fetchJSON(API + "premium?" + PK.qs({ symbol: symbol })).then(function (d) {
            if (mine !== asked) return;
            var host = box("vlt-premium");
            if (!d.available) { host.appendChild(PK.empty(T("vlt_unavailable"))); return; }
            var s = d.seller;
            host.appendChild(grid([
                PK.kpi(T("vlt_k_now", { i: PK.instName(d.index) }), num(d.implied_now, 1), T("vlt_k_now_sub", { p: pct(d.implied_rank, 0) }), "neutral"),
                PK.kpi(T("vlt_k_above"), pct(d.above, 0), T("vlt_k_above_sub", { n: int(d.n_independent) }), "neutral"),
                PK.kpi(T("vlt_k_gap"), PK.signed(d.mean_gap, 1), T("vlt_k_gap_sub", { w: PK.signed(d.worst_gap, 0), d: d.worst_day }), "neutral"),
                s ? PK.kpi(T("vlt_k_seller"), spct(s.mean, 0), T("vlt_k_seller_sub", { lo: spct(s.ci95[0], 0), hi: spct(s.ci95[1], 0), w: spct(s.worst, 0) }), "neutral") : null].filter(Boolean)));
            timePlot(host, d.chart.dates, [{ y: d.chart.implied, color: BLUE, label: T("vlt_implied") }, { y: d.chart.realized, color: ORANGE, label: T("vlt_realized") }], function (v) { return num(v, 0); }, T("vlt_chart_premium"));
            host.appendChild(PK.legend([{ label: T("vlt_implied"), color: BLUE, line: true }, { label: T("vlt_realized"), color: ORANGE, line: true }]));
            if (s) host.appendChild(PK.note(T("vlt_seller_note")));
            done();
        }).catch(function (e) { fail("vlt-premium", e); });
    }

    var pick = { symbol: null, session: null }, archive = {}, smileAsked = 0;
    function smileControls() {
        var host = box("vlt-smile-controls");
        host.appendChild(PK.select(Object.keys(archive).map(function (s) { return { value: s, label: PK.inst(s) }; }), pick.symbol, function (v) { pick = { symbol: v, session: archive[v][archive[v].length - 1] }; smileControls(); past(); term(); }, T("vlt_f_symbol")));
        host.appendChild(PK.select(archive[pick.symbol].slice().reverse().map(function (s) { return { value: s, label: s }; }), pick.session, function (v) { pick.session = v; term(); }, T("vlt_f_session")));
    }
    function past() {
        var symbol = pick.symbol;
        PK.fetchJSON(API + "history?" + PK.qs({ symbol: symbol })).then(function (d) {
            if (symbol !== pick.symbol) return;
            var host = box("vlt-history"), rows = d.sessions.filter(function (s) { return isNum(s.vol); });
            if (rows.length < 2) { host.appendChild(PK.note(T("vlt_history_short", { n: int(rows.length) }))); return; }
            [["vol", "vlt_chart_vol30", BLUE, 1], ["skew", "vlt_chart_skew30", ORANGE, 2]].forEach(function (c) {
                var seen = rows.filter(function (s) { return isNum(s[c[0]]); });
                if (seen.length < 2) return;
                host.appendChild(h("h3", { text: T(c[1]) }));
                timePlot(host, seen.map(function (s) { return s.session; }), [{ y: seen.map(function (s) { return s[c[0]]; }), color: c[2] }], function (v) { return pct(v, c[3]); }, T(c[1]));
            });
            host.appendChild(PK.info(T("vlt_history_note")));
            done();
        }).catch(function (e) { if (symbol === pick.symbol) fail("vlt-history", e); });
    }
    function term() {
        var mine = ++smileAsked, q = { symbol: pick.symbol, session: pick.session };
        box("vlt-smile");
        PK.fetchJSON(API + "term?" + PK.qs(q)).then(function (d) {
            if (mine !== smileAsked) return;
            var host = box("vlt-term"), good = d.expiries.filter(function (e) { return !e.error; });
            host.appendChild(PK.table([T("vlt_f_expiry"), T("vlt_c_days"), T("vlt_c_atm"), T("vlt_c_move"), T("vlt_c_skew"), T("vlt_c_strikes")], d.expiries.map(function (e) {
                var day = { cell: e.expiry, cls: "nowrap" };
                return e.error ? [day, "—", "—", "—", "—", e.error] : [day, int(e.days), pct(e.atm, 1), "± " + pct(e.move, 1), isNum(e.skew) ? spct(e.skew, 1) : "—", int(e.n)];
            }), { num: [1, 2, 3, 4, 5] }));
            if (good.length) {
                var first = (good.filter(function (e) { return e.days >= 25; })[0] || good[good.length - 1]).expiry;
                host.appendChild(h("div", { class: "ra-controls" }, [PK.select(good.map(function (e) { return { value: e.expiry, label: e.expiry }; }), first, smile, T("vlt_f_expiry"))]));
                smile(first);
            }
            done();
        }).catch(function (e) { fail("vlt-term", e); });
    }
    function smile(expiry) {
        var mine = ++smileAsked;
        PK.fetchJSON(API + "smile?" + PK.qs({ symbol: pick.symbol, session: pick.session, expiry: expiry })).then(function (d) {
            if (mine !== smileAsked) return;
            var host = box("vlt-smile"), xs = d.strikes;
            if (!d.arbitrage_free) host.appendChild(h("p", { class: "banner banner-warning", role: "note", text: T("vlt_arbitrage") }));
            var P = PK.plot({ h: 260, x: { type: "linear", domain: [xs[0], xs[xs.length - 1]], fmt: int }, y: { domain: PK.extent([d.iv, d.fit_iv], 0.06), fmt: function (v) { return pct(v, 0); } }, title: T("vlt_chart_smile") });
            PK.points(P, xs, d.iv, { color: BLUE, r: 2.4, opacity: 0.8, label: T("vlt_quoted") });
            PK.line(P, d.fit_strikes, d.fit_iv, { color: ORANGE, width: 2, label: T("vlt_fit") });
            PK.vline(P, d.forward);
            PK.hover(P, function (x) { var i = nearest(xs, x); return [num(xs[i], 1), pct(d.iv[i], 1)]; }, function (x) { return xs[nearest(xs, x)]; });
            host.appendChild(h("h3", { text: T("vlt_chart_smile") }));
            host.appendChild(P.node);
            host.appendChild(PK.legend([{ label: T("vlt_quoted"), color: BLUE }, { label: T("vlt_fit"), color: ORANGE, line: true }]));
            host.appendChild(h("h3", { text: T("vlt_quantiles") }));
            host.appendChild(PK.table(d.quantiles.map(function (q) { return pct(q.q, 0); }), [d.quantiles.map(function (q) { return num(q.strike, 1); })], { num: d.quantiles.map(function (_, i) { return i; }) }));
            host.appendChild(PK.info(T("vlt_quantiles_note", { p: pct(d.quoted_mass, 0) })));
            done();
        }).catch(function (e) { fail("vlt-smile", e); });
    }

    function calculator() {
        var form = document.getElementById("vlt-calc"), timer = null, turn = 0;
        var fields = { spot: [100, 0.01], strike: [100, 0.01], days: [30, 1], sigma: [20, 0.1], rate: [2, 0.1], dividend: [0, 0.1], premium: ["", 0.01] }, inputs = {}, kind = "C";
        form.appendChild(PK.segmented(["C", "P"].map(function (k) { return { value: k, label: T("vlt_kind_" + k) }; }), kind, function (v) { kind = v; run(); }));
        Object.keys(fields).forEach(function (k) {
            inputs[k] = h("input", { type: "number", class: "ra-num", step: "any", value: fields[k][0], min: k === "rate" ? -10 : 0 });
            form.appendChild(h("label", { class: "ra-control" }, [h("span", { text: T("vlt_f_" + k) }), inputs[k]]));
        });
        function run() {
            var mine = ++turn, v = function (k) { return inputs[k].value === "" ? "" : +inputs[k].value; };
            var share = function (k) { return v(k) === "" ? "" : v(k) / 100; };
            if (!v("spot") || !v("strike") || !v("days") || !v("sigma")) return;
            PK.fetchJSON(API + "option?" + PK.qs({ kind: kind, spot: v("spot"), strike: v("strike"), days: v("days"), sigma: share("sigma"), rate: share("rate"), dividend: share("dividend"), premium: v("premium") || "" })).then(function (g) {
                if (mine !== turn) return;
                var out = box("vlt-greeks");
                out.appendChild(PK.kpi(T("vlt_g_price"), num(g.price, 2), T("vlt_g_price_sub", { b: num(g.breakeven, 2) }), "neutral"));
                if (g.implied) out.appendChild(PK.kpi(T("vlt_g_implied"), pct(g.implied, 1), T("vlt_g_implied_sub"), "neutral"));
                [["delta", 3], ["gamma", 4], ["vega", 3], ["theta", 3], ["rho", 3]].forEach(function (p) { out.appendChild(PK.kpi(T("vlt_g_" + p[0]), PK.signed(g[p[0]], p[1]), T("vlt_g_" + p[0] + "_sub"), "neutral")); });
            }).catch(function (e) { if (mine === turn) fail("vlt-greeks", e); });
        }
        form.addEventListener("submit", function (ev) { ev.preventDefault(); run(); });
        form.addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(run, 250); });
        run();
    }

    var symbols = JSON.parse(root.dataset.symbols);
    document.getElementById("vlt-premium-controls").appendChild(PK.select(symbols.map(function (s) { return { value: s, label: PK.inst(s) }; }), symbols[0], premium, T("vlt_f_symbol")));
    PK.fetchJSON(API + "curve").then(function (d) { curve(d); done(); }).catch(function (e) { fail("vlt-curve", e); });
    premium(symbols[0]);
    PK.fetchJSON(API + "archive").then(function (d) {
        archive = d.symbols;
        var names = Object.keys(archive);
        if (!names.length) { box("vlt-term").appendChild(PK.empty(T("vlt_no_archive"))); return; }
        pick = { symbol: names.indexOf("SPY") >= 0 ? "SPY" : names[0] };
        pick.session = archive[pick.symbol][archive[pick.symbol].length - 1];
        smileControls();
        past();
        term();
    }).catch(function (e) { fail("vlt-term", e); });
    calculator();
})();
