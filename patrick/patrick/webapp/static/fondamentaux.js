/* Page /fondamentaux : comptes connus à une date, filtre par règles, filtre rejoué chaque année. Données : /api/fondamentaux/{table,replay,refresh}. */
(function () {
    "use strict";
    var PK = window.PK, root = document.getElementById("fdm-root");
    if (!PK || !root) return;
    var T = PK.T, h = PK.h, pct = PK.pct, spct = PK.spct, int = PK.int, isNum = PK.isNum, API = "/api/fondamentaux/";
    var RATIOS = JSON.parse(root.dataset.ratios), day = root.dataset.today, data = null, tries = 0, asked = 0;
    var rules = [{ name: "roe", side: "min", bound: 15 }, { name: "liabilities_share", side: "max", bound: 70 }];

    function box(id) { return PK.clear(document.getElementById(id)); }
    function fail(id, e) { box(id).appendChild(h("p", { class: "banner banner-error", role: "alert", text: T("ra_error") + " " + e.message })); }
    function done() { root.dispatchEvent(new CustomEvent("patrick:content", { bubbles: true })); }
    function passes(row) {
        return rules.every(function (r) { return isNum(row[r.name]) && (r.side === "min" ? row[r.name] >= r.bound / 100 : row[r.name] <= r.bound / 100); });
    }

    function drawRules() {
        var host = box("fdm-rules");
        rules.forEach(function (r, i) {
            var bound = h("input", { type: "number", class: "ra-num", step: "any", value: r.bound });
            bound.addEventListener("input", function () { r.bound = +bound.value; drawTable(); });
            var remove = h("button", { type: "button", class: "btn-secondary", text: T("fdm_remove") });
            remove.addEventListener("click", function () { rules.splice(i, 1); drawRules(); drawTable(); });
            host.appendChild(h("div", { class: "ra-controls" }, [
                PK.select(RATIOS.map(function (n) { return { value: n, label: T("fdm_r_" + n) }; }), r.name, function (v) { r.name = v; drawTable(); }),
                PK.select(["min", "max"].map(function (s) { return { value: s, label: T("fdm_" + s) }; }), r.side, function (v) { r.side = v; drawTable(); }),
                h("label", { class: "ra-control" }, [h("span", { text: T("fdm_f_bound") }), bound]), remove]));
        });
        document.getElementById("fdm-replay-button").disabled = !rules.length;
    }

    function drawTable() {
        var host = box("fdm-table");
        if (!data) return;
        if (data.unread.length) host.appendChild(PK.info(T("fdm_unread", { s: data.unread.map(function (u) { return PK.inst(u.symbol) + " (" + u.currencies.join(", ") + ")"; }).join(", ") })));
        if (!data.n_loaded) { host.appendChild(PK.empty(T("fdm_none"))); return; }
        var kept = data.rows.filter(passes);
        host.appendChild(PK.info(T("fdm_loaded", { n: int(data.n_loaded), u: int(data.n_universe), k: int(data.rows.length) }) + " " + T("fdm_kept", { k: int(kept.length), n: int(data.rows.length) })));
        if (kept.length) {
            host.appendChild(PK.table([T("fdm_c_symbol"), T("fdm_c_end"), T("fdm_c_revenue")].concat(RATIOS.map(function (n) { return T("fdm_r_" + n); })), kept.map(function (r) {
                return [h("a", { href: "/targets/" + encodeURIComponent(r.symbol), text: PK.instName(r.symbol) }), { cell: r.end, cls: "nowrap" }, isNum(r.revenue) ? PK.num(r.revenue / 1e9, 1) : "—"]
                    .concat(RATIOS.map(function (n) { return isNum(r[n]) ? pct(r[n], 1) : "—"; }));
            }), { num: [2, 3, 4, 5, 6, 7, 8, 9] }));
        }
        done();
    }

    function load() {
        var mine = ++asked;
        PK.fetchJSON(API + "table?" + PK.qs({ day: day })).then(function (d) { if (mine === asked) { data = d; drawTable(); } }).catch(function (e) { fail("fdm-table", e); });
    }

    function refresh(button) {
        button.disabled = true;
        function state(job) {
            var host = box("fdm-status");
            if (job.status === "running") {
                host.appendChild(PK.info(T("fdm_refreshing", { m: job.message || "…" })));
                setTimeout(function () { PK.fetchJSON(API + "refresh/" + job.id).then(state).catch(stop); }, 1500);
                return;
            }
            button.disabled = false;
            if (job.status === "error") fail("fdm-status", new Error(job.error)); else load();
        }
        function stop(e) { button.disabled = false; fail("fdm-status", e); }
        fetch(API + "refresh", { method: "POST" }).then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); }).then(state).catch(stop);
    }

    function replay(button) {
        button.disabled = true;
        tries += 1;
        box("fdm-replay").appendChild(PK.info(T("fdm_replaying")));
        var query = rules.map(function (r) { return "rule=" + encodeURIComponent(r.name + ":" + r.side + ":" + r.bound / 100); }).join("&");
        PK.fetchJSON(API + "replay?" + query).then(function (d) {
            var host = box("fdm-replay"), n = d.years.length;
            button.disabled = false;
            if (!n) { host.appendChild(PK.empty(T("fdm_replay_none"))); return; }
            var ci = d.ci95, p = { n: int(n), g: spct(d.mean_gap, 1) };
            if (ci) { p.lo = spct(ci[0], 1); p.hi = spct(ci[1], 1); }
            host.appendChild(PK.info(T(ci ? "fdm_gap" : "fdm_gap_few", p) + (ci && ci[0] < 0 && ci[1] > 0 ? " " + T("fdm_gap_zero") : "")));
            host.appendChild(PK.table([T("fdm_c_day"), T("fdm_c_kept"), T("fdm_c_rest"), T("fdm_c_gap")], d.years.map(function (y) {
                return [{ cell: y.day, cls: "nowrap" }, T("fdm_count", { v: spct(y.kept, 1), n: int(y.n_kept) }), T("fdm_count", { v: spct(y.rest, 1), n: int(y.n_rest) }), spct(y.kept - y.rest, 1)];
            }), { num: [1, 2, 3] }));
            host.appendChild(h("h3", { text: T("fdm_starts") }));
            host.appendChild(PK.table([T("fdm_c_start"), T("fdm_c_years"), T("fdm_c_gap"), T("fdm_c_ci")], d.starts.map(function (s) {
                return [T("fdm_start_" + s.start.replace("-", "")), int(s.n), isNum(s.mean_gap) ? spct(s.mean_gap, 1) : "—", s.ci95 ? spct(s.ci95[0], 1) + " – " + spct(s.ci95[1], 1) : "—"];
            }), { num: [1, 2, 3] }));
            host.appendChild(PK.info(T("fdm_starts_note") + " " + (d.basis === "total" ? T("fdm_basis_total", { n: int(d.n_without_dividends) }) : T("fdm_basis_price"))));
            host.appendChild(PK.info(T("fdm_gap_trials", { k: int(tries) })));
            done();
        }).catch(function (e) { button.disabled = false; fail("fdm-replay", e); });
    }

    var controls = document.getElementById("fdm-controls"), when = h("input", { type: "date", class: "ra-num", value: day, max: day, min: "2010-01-01" });
    when.addEventListener("change", function () { if (when.value) { day = when.value; load(); } });
    var add = h("button", { type: "button", class: "btn-secondary", text: T("fdm_add") }), get = h("button", { type: "button", class: "btn-secondary", text: T("fdm_refresh") });
    add.addEventListener("click", function () { rules.push({ name: "growth", side: "min", bound: 0 }); drawRules(); drawTable(); });
    get.addEventListener("click", function () { refresh(get); });
    [h("label", { class: "ra-control" }, [h("span", { text: T("fdm_f_day") }), when]), add, get].forEach(function (x) { controls.appendChild(x); });
    var again = h("button", { type: "button", class: "primary", id: "fdm-replay-button", text: T("fdm_replay") });
    again.addEventListener("click", function () { replay(again); });
    document.getElementById("fdm-replay-controls").appendChild(again);
    drawRules();
    load();
})();
