/* Page /decisions : écrire une décision (figée, chaînée), bilan comparé au modèle et à « toujours hausse », liste. Tout texte saisi s'affiche
   par textContent. API : GET et POST /api/decisions, GET /api/decisions/signal,
   POST /api/decisions/{id}/review, POST /api/decisions/prices (cours renouvelés en tâche de fond). */
(function () {
    "use strict";
    var PK = window.PK, root = document.getElementById("dec-root");
    if (!PK || !root) return;
    var T = PK.T, h = PK.h, int = PK.int, pct = PK.pct, spct = PK.spct, num = PK.num, isNum = PK.isNum;
    var SIDES = ["up", "down", "none"], cells = [];

    function box(id) { return PK.clear(document.getElementById(id)); }
    function error(text) { return h("p", { class: "banner banner-error", role: "alert", text: text }); }
    async function refusal(r) {
        var key = "dec_err_" + (await r.json().catch(function () { return {}; })).detail;
        return new Error(T(key) === key ? T("dec_err_unknown") : T(key));
    }
    function range(r) { return isNum(r.lo) ? pct(r.lo, 0) + " – " + pct(r.hi, 0) : "—"; }

    function form() {
        var list = h("datalist", { id: "dec-targets" });
        var target = h("input", { type: "text", class: "ra-num cn-wide", list: "dec-targets", maxlength: 40, required: true, autocomplete: "off", spellcheck: "false" });
        var horizon = h("input", { type: "number", class: "ra-num", min: 1, max: 252, value: 5, required: true });
        var confidence = h("input", { type: "number", class: "ra-num", min: 50, max: 100, step: 1, value: 55, required: true });
        var reason = h("textarea", { class: "cn-textarea", rows: 3, maxlength: 1000, required: true, placeholder: T("dec_f_reason"), "aria-label": T("dec_f_reason") });
        var side = "up", signal = h("div", { "aria-live": "polite" }), msg = h("div", {}), asked = 0;
        var seg = PK.segmented(SIDES.map(function (s) { return { value: s, label: T("dec_side_" + s) }; }), side, function (v) { side = v; confidence.disabled = v === "none"; });
        seg.setAttribute("aria-label", T("dec_f_side"));
        var save = h("button", { type: "submit", class: "primary", text: T("dec_save") });
        function control(label, input) { return h("label", { class: "ra-control" }, [h("span", { text: label }), input]); }
        function refresh() {
            var mine = ++asked, symbol = target.value.trim();
            PK.clear(signal);
            if (!symbol || !+horizon.value) return;
            PK.fetchJSON("/api/decisions/signal?" + PK.qs({ target: symbol, horizon: horizon.value })).then(function (d) {
                if (mine !== asked) return;
                var s = d.signal;
                PK.clear(signal).appendChild(PK.info(s ? T("dec_signal", { d: s.date, s: T("dec_side_" + s.side).toLowerCase(), p: isNum(s.p_up) ? pct(s.p_up, 0) : "—" }) : T("dec_signal_none")));
            }).catch(function () { /* le signal est une aide : l'écriture reste possible sans lui */ });
        }
        target.addEventListener("change", refresh);
        horizon.addEventListener("change", refresh);
        var f = h("form", { class: "cn-form" }, [
            h("div", { class: "ra-controls" }, [control(T("dec_f_target"), target), list, control(T("dec_f_horizon"), horizon), seg, control(T("dec_f_confidence"), confidence)]),
            signal, reason, h("div", { class: "ra-controls" }, [save]), msg]);
        f.addEventListener("submit", async function (ev) {
            ev.preventDefault();
            var ok = window.patrickDialog ? await window.patrickDialog.confirm(T("dec_confirm"), T("dec_save"), false) : false;
            if (!ok) return;
            save.disabled = true;
            PK.clear(msg);
            try {
                var r = await fetch("/api/decisions", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({
                    target: target.value, horizon: +horizon.value, side: side, confidence: side === "none" ? null : +confidence.value / 100, reason: reason.value }) });
                if (!r.ok) throw await refusal(r);
                reason.value = "";
                load();
            } catch (e) { msg.appendChild(error(e.message)); }
            save.disabled = false;
        });
        document.getElementById("dec-form").appendChild(f);
        return function (d) {
            cells = d.cells;
            PK.clear(list);
            Array.from(new Set(cells.map(function (c) { return c.target; }))).forEach(function (t) { list.appendChild(h("option", { value: t, text: PK.inst(t) })); });
        };
    }

    function kpis(d) {
        var out = box("dec-kpis"), s = d.summary, u = s.user, c = d.chain;
        out.appendChild(PK.kpi(T("dec_k_judged"), int(s.judged), T("dec_k_judged_sub", { p: int(s.pending) }), "neutral"));
        out.appendChild(PK.kpi(T("dec_k_rate"), pct(u.rate, 0), T("dec_k_rate_sub", { h: int(u.hits), n: int(u.n), k: int(u.n_independent), lo: pct(u.lo, 0), hi: pct(u.hi, 0) }), "neutral"));
        out.appendChild(PK.kpi(T("dec_k_up"), pct(s.always_up.rate, 0), T("dec_k_up_sub"), "neutral"));
        out.appendChild(PK.kpi(T("dec_k_brier"), num(s.brier, 3), T("dec_k_brier_sub", { c: pct(s.mean_confidence, 0) }), "neutral"));
        out.appendChild(PK.kpi(T("dec_k_chain"), c.ok ? T("dec_chain_ok") : T("dec_chain_bad"), c.ok ? T("dec_chain_ok_sub", { n: int(c.n) }) : T("dec_chain_bad_sub", { id: c.first_bad }), c.ok ? "ok" : "error"));
    }
    function record(d) {
        var out = box("dec-record"), s = d.summary;
        if (d.stale.length && !renewed) out.appendChild(PK.info(T("dec_renewing")));
        else if (d.no_price.length) out.appendChild(PK.info(T("dec_noprice", { s: d.no_price.join(", ") })));
        if (!s.judged) { out.appendChild(PK.empty(T("dec_none_judged"))); return; }
        if (!s.enough) out.appendChild(h("p", { class: "banner banner-warning", role: "note", text: T("dec_few", { m: int(s.min_judged) }) }));
        var rows = [["user", s.user], ["paired", s.paired], ["model", s.model], ["up", s.always_up]].filter(function (r) { return r[1].n; }).map(function (r) {
            return [T("dec_who_" + r[0]), int(r[1].n), int(r[1].n_independent), pct(r[1].rate, 0), range(r[1]), spct(r[1].mean_ret, 2)];
        });
        if (rows.length) out.appendChild(PK.table([T("dec_who"), T("dec_c_n"), T("dec_c_independent"), T("dec_c_rate"), T("dec_c_ci"), T("dec_c_ret")], rows, { num: [1, 2, 3, 4, 5] }));
        out.appendChild(PK.table([T("dec_rel"), T("dec_c_n"), T("dec_c_user_ret"), T("dec_c_model_ret")], s.by_relation.map(function (g) {
            return [T("dec_rel_" + g.relation), int(g.n), spct(g.user_mean_ret, 2), spct(g.model_mean_ret, 2)];
        }), { num: [1, 2, 3] }));
        out.appendChild(PK.info(T("dec_power", { n: int(s.needed) })));
    }
    function review(d) {
        var due = d.rows.filter(function (r) { return r.ret !== null && !r.lessons.length; }), host = box("dec-review");
        document.getElementById("dec-review-section").hidden = !due.length;
        due.forEach(function (r) {
            var lesson = h("textarea", { class: "cn-textarea", rows: 2, maxlength: 1000, required: true, placeholder: T("dec_f_lesson"), "aria-label": T("dec_f_lesson") });
            var save = h("button", { type: "submit", class: "btn-secondary", text: T("dec_save_lesson") }), msg = h("div", { "aria-live": "polite" });
            var f = h("form", { class: "cn-form" }, [
                h("h3", { text: T("dec_review_head", { a: PK.instName(r.target), d: r.recorded_at.slice(0, 10), s: T("dec_side_" + r.side).toLowerCase(), v: spct(r.ret, 2) }) }),
                h("blockquote", { text: r.reason }), lesson, h("div", { class: "ra-controls" }, [save]), msg]);
            f.addEventListener("submit", async function (ev) {
                ev.preventDefault();
                save.disabled = true;
                PK.clear(msg);
                try {
                    var a = await fetch("/api/decisions/" + r.decision_id + "/review", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ lesson: lesson.value }) });
                    if (!a.ok) throw await refusal(a);
                    f.remove();
                    load();
                } catch (e) { msg.appendChild(error(e.message)); save.disabled = false; }
            });
            host.appendChild(f);
        });
    }
    function rows(d) {
        var out = box("dec-list");
        if (!d.rows.length) { out.appendChild(PK.empty(T("dec_none"))); return; }
        out.appendChild(PK.table([T("dec_c_date"), T("dec_f_target"), T("dec_f_horizon"), T("dec_f_side"), T("dec_f_confidence"), T("dec_rel"), T("dec_c_window"), T("dec_c_result"), T("dec_c_verdict"), T("dec_c_reason"), T("dec_c_lesson")], d.rows.map(function (r) {
            var verdict = r.hit === null ? (r.ret === null ? PK.chip(T(r.judgeable ? "dec_pending" : "dec_not_judgeable")) : "—") : PK.chip(T(r.hit ? "dec_right" : "dec_wrong"), r.hit ? "ok" : "neg");
            return [{ cell: r.recorded_at.slice(0, 16), cls: "nowrap" }, { cell: h("a", { class: "ra-cell-link", href: "/targets/" + encodeURIComponent(r.target), title: r.target, text: PK.inst(r.target) }) }, r.horizon, T("dec_side_" + r.side),
                isNum(r.confidence) ? pct(r.confidence, 0) : "—", T("dec_rel_" + r.relation), { cell: r.entry_day ? r.entry_day + " → " + (r.exit_day || "…") : "—", cls: "nowrap" }, spct(r.ret, 2), { cell: verdict }, r.reason, r.lessons.map(function (l) { return l.lesson; }).join(" · ") || "—"];
        }), { num: [2, 4, 7] }));
    }
    var fill = form(), renewed = false;
    function renew() {
        function stop() { renewed = true; load(); }
        function state(job) {
            if (job.status !== "running") { stop(); return; }
            setTimeout(function () { PK.fetchJSON("/api/decisions/prices/" + job.id).then(state).catch(stop); }, 1000);
        }
        fetch("/api/decisions/prices", { method: "POST" }).then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); }).then(state).catch(stop);
    }
    var renewing = false;
    function load() {
        PK.fetchJSON("/api/decisions").then(function (d) {
            fill(d); kpis(d); record(d); rows(d);
            if (!document.getElementById("dec-review").contains(document.activeElement)) review(d);      // une leçon en cours de frappe reste là
            if (d.stale.length && !renewing) { renewing = true; renew(); }
            root.dispatchEvent(new CustomEvent("patrick:content", { bubbles: true }));
        }).catch(function (e) { box("dec-record").appendChild(error(T("ra_error") + " " + e.message)); });
    }
    load();
})();
