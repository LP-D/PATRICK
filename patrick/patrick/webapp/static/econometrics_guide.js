/* Page Économétrie, partie sans DOM (testée sous Node, tests/js/econometrics_guide.test.js) :
   - l'état de la page <-> le fragment d'adresse (`#s=^GSPC&tr=logret&from=2016-01-04&study=garch_m&dist=t`), pour partager un résultat ;
   - la phrase de conclusion affichée avant les coefficients (`conclude`), quand le serveur ne donne pas déjà un verdict ;
   - les questions en clair de l'assistant et les études qui y répondent (`QUESTIONS`). */
(function (root) {
    "use strict";

    // Étude -> onglet, bouton « Calculer » et réglages (paramètre de l'adresse -> contrôle ; un sélecteur `.classe` ou `#id input` = cases à cocher).
    var STUDIES = {
        unitroot: { panel: "unitroot", run: "eco-ur-run", controls: { trend: "eco-ur-trend" } },
        online_breaks: { panel: "unitroot", run: "eco-ob-run", controls: { mean_run: "eco-ob-run-len", scale: "eco-ob-scale" } },
        dependence: { panel: "dependence", run: "eco-dep-run", controls: { nlags: "eco-dep-lags" } },
        mean: { panel: "mean", run: "eco-mean-run", controls: { max_p: "eco-mean-p", max_q: "eco-mean-q", d: "eco-mean-d", seasonal: "eco-mean-seasonal", regressor: "eco-mean-reg" } },
        arfima: { panel: "mean", run: "eco-arf-run", controls: { p: "eco-arf-p", q: "eco-arf-q" } },
        variance: { panel: "variance", run: "eco-var-run", controls: { model: "eco-var-model", dist: "eco-var-dist", mean: "eco-var-mean", proxy: "eco-var-proxy" } },
        variance_grid: { panel: "variance", run: "eco-grid-run", controls: { models: ".eco-grid-model", dists: ".eco-grid-dist", mean: "eco-var-mean" } },
        har: { panel: "variance", run: "eco-har-run", controls: { proxy: "eco-har-proxy", log: "eco-har-log" } },
        vol_mix: { panel: "variance", run: "eco-mix-run", controls: {} },
        garch_m: { panel: "variance", run: "eco-gm-run", controls: { risk: "eco-gm-risk", dist: "eco-gm-dist", asym: "eco-gm-asym" } },
        regimes: { panel: "regimes", run: "eco-reg-run", controls: { method: "eco-reg-method", k: "eco-reg-k", max_states: "eco-reg-states", switching_mean: "eco-reg-sw-mean", switching_variance: "eco-reg-sw-var" } },
        forecast: { panel: "forecast", run: "eco-fc-run", controls: { specs: "#eco-fc-specs input", proxy: "eco-fc-proxy", min_train: "eco-fc-min", refit_every: "eco-fc-refit", window: "eco-fc-window" } }
    };
    function isList(target) { return /^[.#]/.test(target); }

    // ------------------------------------------------------------------ état <-> adresse
    // `params` : réglages de l'étude, sous un préfixe `p.` pour qu'aucun nom ne se confonde avec ceux de la série.
    function encodeState(state) {
        var q = new URLSearchParams();
        q.set("s", state.symbol);
        q.set("tr", state.transform);
        if (state.transform === "fracdiff") q.set("d", state.frac);
        q.set("from", state.start || "max");
        if (state.study && STUDIES[state.study]) {
            q.set("study", state.study);
            Object.keys(STUDIES[state.study].controls).forEach(function (k) {
                if (state.params && state.params[k] !== undefined) q.set("p." + k, state.params[k]);
            });
        }
        return q.toString();
    }
    function decodeState(hash) {
        var q = new URLSearchParams(String(hash || "").replace(/^#/, "")), symbol = q.get("s");
        if (!symbol) return null;
        var from = q.get("from") || "", study = q.get("study");
        var day = /^\d{4}-\d{2}-\d{2}$/.test(from) && !isNaN(new Date(from + "T00:00:00Z").getTime()) ? from : null;
        var out = { symbol: symbol, transform: q.get("tr"), frac: q.get("d"), start: from === "max" ? "" : day, study: Object.prototype.hasOwnProperty.call(STUDIES, study) ? study : null, params: {} };
        if (out.study) {
            Object.keys(STUDIES[out.study].controls).forEach(function (k) { if (q.has("p." + k)) out.params[k] = q.get("p." + k); });
        }
        return out;
    }
    // Une valeur venue de l'adresse n'est reprise que si le contrôle l'accepte. `spec` : { options: [...] } ou { min, max }.
    function accepts(spec, value) {
        if (value === null || value === undefined) return false;
        if (spec.options) return spec.options.indexOf(value) >= 0;
        if (String(value).trim() === "" || !isFinite(value)) return false;
        return Number(value) >= spec.min && Number(value) <= spec.max;
    }

    // ------------------------------------------------------------------ conclusions
    // `u` : { tr, fmt, num, pval, model, spec } fournis par la page. Rend { kind, text } ou null.
    function conclude(study, res, u) {
        function say(kind, key, params) { return { kind: kind, text: u.fmt(u.tr(key), params || {}) }; }
        if (study === "variance") {
            if (!res.converged) return say("warn", "eco_c_not_converged");
            var shock = res.persistence === null ? u.tr("eco_c_shock_na")
                : (res.half_life === null ? u.tr("eco_c_shock_never") : u.fmt(u.tr("eco_c_shock_half"), { h: u.num(res.half_life, 1) }));
            var p = res.diagnostics.arch_lm_p;
            if (p === null || p === undefined) return say("neutral", "eco_c_var_unknown", { s: shock });
            return say("neutral", p < 0.05 ? "eco_c_var_left" : "eco_c_var_ok", { p: u.pval(p), s: shock });
        }
        if (study === "variance_grid") {
            var ok = res.rows.filter(function (r) { return !r.error && r.converged && r.bic !== null; }).sort(function (a, b) { return a.bic - b.bic; });
            if (!ok.length) return say("warn", "eco_c_grid_none");
            if (ok.length === 1) return say("neutral", "eco_c_grid_single", { a: u.model(ok[0]) });
            var gap = ok[1].bic - ok[0].bic;
            return say("neutral", gap < 2 ? "eco_c_grid_tie" : "eco_c_grid_gap", { a: u.model(ok[0]), b: u.model(ok[1]), d: u.num(gap, 1) });
        }
        if (study === "har") {
            var sig = ["daily", "weekly", "monthly"].filter(function (k) { return res.params[k] && res.params[k].p !== null && res.params[k].p < 0.05; });
            var r2 = u.num(res.r2 * 100, 0);
            return sig.length ? say("neutral", "eco_c_har", { r: r2, c: sig.map(function (k) { return u.tr("eco_c_har_" + k); }).join(", ") }) : say("neutral", "eco_c_har_none", { r: r2 });
        }
        if (study === "hmm") {
            var s = res.states.filter(function (x) { return x.state === res.stress_state; })[0];
            return s ? say("neutral", "eco_c_hmm", { k: res.n_states, s: u.num(s.share * 100, 0) }) : null;
        }
        if (study === "forecast") {
            var rows = res.comparison.rows, n = rows.length;
            if (n < 2) return say("neutral", "eco_c_fc_single");
            if (rows.some(function (r) { return r.in_mcs === null; })) return say("warn", "eco_c_fc_unknown");
            var kept = rows.filter(function (r) { return r.in_mcs; });
            var level = u.num((1 - res.comparison.mcs_size) * 100, 0);
            return kept.length === n ? say("neutral", "eco_c_fc_all", { n: n, l: level })
                : say("neutral", "eco_c_fc_some", { k: kept.length, n: n, l: level, names: kept.map(function (r) { return u.spec(r.name); }).join(", ") });
        }
        return null;
    }

    // ------------------------------------------------------------------ assistant
    // `min` : clé de `econometrics/sample_size.MINIMUM` ; `daily` : modèle pensé pour des cotations quotidiennes ; `href` : étude d'une autre page.
    var QUESTIONS = [
        { id: "stationary", tests: [{ study: "unitroot", min: "unit_root" }] },
        { id: "breaks", tests: [{ study: "unitroot", min: "zivot_andrews" }, { study: "online_breaks", min: "online_breaks" }] },
        { id: "predictable", tests: [{ study: "dependence", min: "autocorrelation" }, { study: "mean", min: "arma" }] },
        { id: "longmemory", tests: [{ study: "arfima", min: "arfima" }] },
        { id: "clustering", tests: [{ study: "dependence", min: "autocorrelation" }, { study: "variance", min: "variance", daily: true }] },
        { id: "asymmetry", tests: [{ study: "variance", min: "variance", daily: true }] },
        { id: "whichmodel", tests: [{ study: "variance_grid", min: "variance", daily: true }] },
        { id: "forecast", tests: [{ study: "forecast", min: "forecast", daily: true }, { study: "har", min: "har", daily: true }] },
        { id: "regimes", tests: [{ study: "regimes", min: "regimes" }] },
        { id: "premium", tests: [{ study: "garch_m", min: "garch_m", daily: true }] },
        { id: "tails", tests: [{ href: "/exploration", key: "tail_index", min: "tail_index" }] },
        { id: "pair", tests: [{ href: "/exploration", key: "copulas", min: "copulas" }] }
    ];
    // Conditions vérifiables d'un test sur la série chargée. `meta` null : rien n'est encore chargé.
    function checks(test, meta, minimum) {
        var need = minimum[test.min], out = [];
        if (meta) out.push({ ok: meta.n_obs >= need, key: "eco_q_length", params: { n: meta.n_obs, m: need } });
        else out.push({ ok: null, key: "eco_q_length_needed", params: { m: need } });
        if (meta && test.daily && meta.periodicity !== "daily") out.push({ ok: false, key: "eco_q_daily", params: {} });
        return out;
    }

    var api = { STUDIES: STUDIES, QUESTIONS: QUESTIONS, isList: isList, encodeState: encodeState, decodeState: decodeState, accepts: accepts, conclude: conclude, checks: checks };
    root.PatrickEconometricsGuide = api;
    if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
