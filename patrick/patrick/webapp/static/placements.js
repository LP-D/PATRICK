/* Page Placements (/placements) : import de VL, simulation en tâche de fond, résultats.
   Ici le formulaire ; l'affichage des résultats est dans `placements_results.js`, chargé avec le moteur de graphiques au premier résultat (PE5,
   docs/design/suivi-et-vitesse-ressentie.md). Seule fonction pure ici : `countRateLines` (tests/js/placements.test.js). Tout texte vient du bloc JSON `#pl-i18n` (clés `pl_*`). Le serveur ne fait aucun
   calcul à l'affichage : les jeux de données, le dernier résultat et l'avancement arrivent par /api/placements/*. */
(function (root) {
    "use strict";

    // « 2014 1,8\n2015 2,1 » : nombre de lignes « année taux » lisibles (aide à la saisie d'un fonds en euros).
    function countRateLines(text) {
        return String(text || "").split(/\r?\n/).filter(function (line) { return /^\s*\d{4}\s*[;:,=\t ]\s*[-+]?\d+(?:[.,]\d+)?\s*%?\s*$/.test(line); }).length;
    }

    var api = { countRateLines: countRateLines };
    if (typeof module === "object" && module.exports) module.exports = api;
    root.PatrickPlacements = api;

    // ------------------------------------------------------------------ interface
    var doc = root.document;
    if (!doc || !doc.getElementById("pl-app")) return;

    var T = {};
    try { T = JSON.parse(doc.getElementById("pl-i18n").textContent || "{}"); } catch (e) { T = {}; }
    var lang = doc.documentElement.lang || "fr";
    function t(key, params) {
        var s = window.PatrickPlural(T[key] || key, params);
        if (params) Object.keys(params).forEach(function (k) { s = s.split("{" + k + "}").join(params[k]); });
        return s;
    }
    var KIT = root.PatrickKit, h = KIT.h, fmt = KIT.num, num = KIT.num;
    function hint(text) { return h("p", { class: "hint", "data-keep": "", text: text }); }
    function clear(el) { el.textContent = ""; return el; }

    function call(method, url, body, isForm) {
        var opt = { method: method, credentials: "same-origin", headers: {} };
        if (body && !isForm) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
        else if (body) opt.body = body;
        return root.fetch(url, opt).then(function (r) {
            return r.json().catch(function () { return {}; }).then(function (j) {
                if (!r.ok) throw new Error(j.detail || j.error || ("HTTP " + r.status));
                return j;
            });
        });
    }

    var STORE_KEY = "patrick.placements.v1";
    var els = { data: doc.getElementById("pl-data-body"), run: doc.getElementById("pl-run"), runBody: doc.getElementById("pl-run-body"),
                result: doc.getElementById("pl-result"), resultBody: doc.getElementById("pl-result-body"),
                profile: doc.getElementById("pl-profile"), profileBody: doc.getElementById("pl-profile-body") };
    var state = { datasets: [], id: null, ds: null, result: null, creating: false, timer: null, busy: false, notice: null, report: null, catalog: null,
                  sel: { window: null, crit: "wf_sharpe", maxVol: null, pid: null, centering: "prudent", unit: "ann", statWindow: null, real: false, infl: 2 } };
    try {
        var kept = JSON.parse(root.localStorage.getItem(STORE_KEY) || "{}") || {};
        state.id = kept.id || null;
        state.sel.real = kept.real === true;
        if (isFinite(kept.infl) && kept.infl !== null) state.sel.infl = kept.infl;
    } catch (e) { state.id = null; }
    function remember() { try { root.localStorage.setItem(STORE_KEY, JSON.stringify({ id: state.id, real: state.sel.real, infl: state.sel.infl })); } catch (e) { /* stockage indisponible */ } }

    var OBJ_KEYS = ["mv_prudent", "mv_balanced", "mv_dynamic", "max_sharpe", "min_vol", "max_diversification", "risk_parity", "max_sortino", "max_return", "robust_sharpe", "min_cdar", "equal"];
    var OBJ_OFF = ["equal", "robust_sharpe", "min_cdar"];                       // proposés, non cochés
    var ENV_FIELDS = [["entry_fee", "%"], ["mgmt_fee", "%"], ["abond_rate", "%"], ["abond_cap", "€"], ["abond_csg", "%"], ["euro_ps", "%"], ["ps_exit", "%"],
                      ["ir_before", "%"], ["ir_after", "%"], ["years_threshold", "ans"], ["allowance", "€"],
                      ["premium_cap", "€"], ["ir_above", "%"], ["other_premiums", "€"], ["tmi_in", "%"], ["tmi_out", "%"], ["lock_years", "ans"]];
    var METHOD_KEYS = ["bootstrap blocs 6 mois", "bootstrap i.i.d.", "bootstrap stationnaire", "GARCH résidus", "Monte Carlo μ incertain"];
    var CAPS = [1, 0.5, 0.4, 0.3];

    function objectiveName(o) { return t("pl_obj_" + o); }
    function capName(cap) { return cap === null || cap === undefined || cap >= 1 ? t("pl_cap_none") : Math.round(cap * 100) + " %"; }

    // ---- 1. données
    function loadAll() {
        return call("GET", "/api/placements/datasets").then(function (list) {
            state.datasets = list;
            if (!state.id || !list.some(function (d) { return d.id === state.id; })) state.id = list.length ? list[0].id : null;
            return state.id ? selectDataset(state.id) : (render(), null);
        }).catch(function (e) { clear(els.data).appendChild(hint(e.message)); });
    }

    function selectDataset(id) {
        state.id = id; state.creating = false; remember();
        return Promise.all([call("GET", "/api/placements/datasets/" + id), call("GET", "/api/placements/datasets/" + id + "/result")]).then(function (r) {
            state.ds = r[0]; state.result = r[1].result;
            state.sel.window = null; state.sel.pid = null;
            render();
        }).catch(function (e) { state.notice = e.message; render(); });
    }

    function importForm(dataset) {
        var name = h("input", { type: "text", class: "pl-input", maxlength: "80", placeholder: t("pl_name_ph"), "aria-label": t("pl_dataset") });
        var files = h("input", { type: "file", multiple: true, accept: ".csv,.txt,.tsv,.xlsx,.xlsm,.xls,.ods", class: "pl-file", "aria-label": t("pl_import_h") });
        var status = h("p", { class: "hint", "data-keep": "", role: "status" });
        var button = h("button", { type: "submit", class: "btn", text: dataset ? t("pl_add_files") : t("pl_import_btn") });
        var form = h("form", { class: "pl-import", onsubmit: function (e) {
            e.preventDefault();
            if (!files.files.length) return;
            var body = new FormData();
            if (!dataset) body.append("name", name.value);
            Array.prototype.forEach.call(files.files, function (f) { body.append("files", f, f.name); });
            button.disabled = true; status.textContent = t("pl_importing");
            call("POST", dataset ? "/api/placements/datasets/" + dataset.id + "/files" : "/api/placements/datasets", body, true).then(function (res) {
                var ok = res.report.filter(function (r) { return r.ok; }), bad = res.report.filter(function (r) { return !r.ok; });
                var nSeries = ok.reduce(function (a, r) { return a + r.series.length; }, 0);
                state.notice = t("pl_import_done2", { n: nSeries, f: ok.length }) + (bad.length ? " · " + t("pl_import_failed", { n: bad.length }) : "");
                state.report = res.report;
                state.id = res.dataset.id; remember(); return loadAll();
            }).catch(function (err) { status.textContent = err.message; button.disabled = false; });
        } }, [dataset ? null : name, files, button, status]);
        return form;
    }

    function saveSettings(patch) {
        return call("POST", "/api/placements/datasets/" + state.id + "/settings", patch).then(function (ds) { state.ds = ds; render(); })
            .catch(function (e) { state.notice = e.message; render(); });
    }

    function updateFund(key, patch) {
        return call("POST", "/api/placements/datasets/" + state.id + "/funds/" + encodeURIComponent(key), patch).then(function (d) { state.ds = d; render(); })
            .catch(function (e) { state.notice = e.message; render(); });
    }

    function selectOf(options, value, label, onchange, prefix) {
        return h("select", { class: "pl-input pl-compact", "aria-label": label, onchange: onchange },
            options.map(function (o) { return h("option", { value: o, selected: o === value, text: t(prefix + o) }); }));
    }

    function fundsTable(ds) {
        var cat = state.catalog || { kinds: [], categories: [], roles: [] };
        var keys = Object.keys(ds.funds);
        var head = h("tr", {}, [t("pl_col_use"), t("pl_col_fund"), t("pl_col_kind"), t("pl_col_category"), t("pl_col_role"), t("pl_col_min"), t("pl_col_max"),
            t("pl_col_period"), t("pl_col_reading"), ""].map(function (c) { return h("th", { text: c }); }));
        var rows = keys.map(function (k) {
            var f = ds.funds[k], isCash = ds.cash === k;
            var check = f.checks && f.checks.length ? f.checks[f.checks.length - 1] : null;
            var checkText = check ? (check.points_communs ? t("pl_check_value", { n: check.points_communs, gap: num(check.ecart_max, 4) }) : t("pl_check_new", { n: check.nouveaux_points })) : "";
            var useBox = h("input", { type: "checkbox", "aria-label": t("pl_col_use") + " " + f.label, checked: !f.excluded || isCash, disabled: isCash, onchange: function (e) {
                updateFund(k, { excluded: !e.target.checked });
            } });
            var label = h("input", { type: "text", class: "pl-input pl-label-input", value: f.label, "aria-label": t("pl_col_fund"), onchange: function (e) { updateFund(k, { label: e.target.value }); } });
            var kind = selectOf(cat.kinds, f.kind || "price", t("pl_col_kind"), function (e) { updateFund(k, { kind: e.target.value }); }, "pl_kind_");
            var category = selectOf(cat.categories, f.category || "other", t("pl_col_category"), function (e) { updateFund(k, { category: e.target.value }); }, "pl_cat_");
            var role = selectOf(cat.roles, f.role || "uc", t("pl_col_role"), function (e) { updateFund(k, { role: e.target.value }); }, "pl_role_");
            function bound(name) {
                return h("input", { type: "number", class: "pl-input pl-tiny", min: "0", max: "100", step: "1", value: f[name] === null || f[name] === undefined ? "" : String(Math.round(f[name] * 100)),
                    placeholder: name === "min" ? "0" : "100", "aria-label": t("pl_col_" + name) + " " + f.label, onchange: function () {
                        var lo = row.querySelector("input[data-b=min]").value, hi = row.querySelector("input[data-b=max]").value;
                        updateFund(k, { set_bounds: true, min: lo === "" ? null : parseFloat(lo) / 100, max: hi === "" ? null : parseFloat(hi) / 100 });
                    }, "data-b": name });
            }
            var conf = f.confidence === undefined ? null : f.confidence;
            var reading = h("span", { class: "pl-reading" }, [
                conf !== null ? h("span", { class: "status-badge status-" + (conf >= 0.85 ? "ok" : conf >= 0.6 ? "warning" : "error"), text: Math.round(conf * 100) + " %" }) : null,
                h("span", { class: "hint", "data-keep": "", text: [t("pl_freq_" + (f.frequency || "daily")), (f.notes || []).join(" · "), checkText].filter(Boolean).join(" · ") })]);
            var del = h("button", { type: "button", class: "btn-secondary pl-small", title: t("pl_remove_fund"), "aria-label": t("pl_remove_fund") + " " + f.label, text: "✕", onclick: function () {
                if (!root.confirm(t("pl_remove_confirm", { name: f.label }))) return;
                call("DELETE", "/api/placements/datasets/" + ds.id + "/funds/" + encodeURIComponent(k)).then(function (d) { state.ds = d; render(); }).catch(function (e) { state.notice = e.message; render(); });
            } });
            var row = h("tr", { class: f.excluded && !isCash ? "pl-off" : "" }, [
                h("td", {}, [useBox]),
                h("td", {}, [label, isCash ? h("span", { class: "status-badge status-neutral pl-badge", text: t("pl_cash_badge") }) : null, f.isin ? h("span", { class: "hint pl-isin", text: f.isin }) : null]),
                h("td", {}, [kind]), h("td", {}, [category]), h("td", {}, [role]), h("td", {}, [bound("min")]), h("td", {}, [bound("max")]),
                h("td", { class: "pl-nowrap", text: f.start + " → " + f.end + " (" + f.points.toLocaleString(lang) + ")" }), h("td", {}, [reading]), h("td", {}, [del])]);
            return row;
        });
        return h("div", { class: "table-scroll" }, [h("table", { class: "data-table pl-table pl-funds" }, [h("thead", {}, [head]), h("tbody", {}, rows)])]);
    }

    function reportBox() {
        var rep = state.report;
        if (!rep) return null;
        state.report = null;
        return h("details", { class: "pl-report", open: true }, [h("summary", { text: t("pl_report_h") })].concat(rep.map(function (r) {
            if (!r.ok) return h("p", { class: "pl-report-bad", text: r.file + " : " + r.error });
            return h("div", { class: "pl-report-file" }, [h("strong", { text: r.file }), " · " + t("pl_report_series", { n: r.series.length }),
                h("ul", {}, r.series.map(function (x) {
                    return h("li", { text: x.label + " — " + t("pl_kind_" + x.kind) + ", " + t("pl_freq_" + x.frequency) + ", " + x.start + " → " + x.end + " (" + x.points + ")" + (x.notes.length ? " · " + x.notes.join(" · ") : "") });
                })), r.remarks && r.remarks.length ? hint(r.remarks.join(" · ")) : null]);
        })));
    }

    function ratesForm(ds) {
        var name = h("input", { type: "text", class: "pl-input", value: t("pl_rates_default"), "aria-label": t("pl_rates_name") });
        var cat = h("select", { class: "pl-input", "aria-label": t("pl_col_category") }, ["euro", "money", "bond"].map(function (c) { return h("option", { value: c, text: t("pl_cat_" + c) }); }));
        var area = h("textarea", { class: "pl-input pl-area", rows: "4", placeholder: "2022 2,0\n2023 2,6\n2024 2,7", "aria-label": t("pl_rates_lines") });
        var count = h("span", { class: "hint", "data-keep": "" });
        area.addEventListener("input", function () { count.textContent = t("pl_rates_count", { n: countRateLines(area.value) }); });
        var button = h("button", { type: "button", class: "btn-secondary", text: t("pl_rates_add"), onclick: function () {
            call("POST", "/api/placements/datasets/" + ds.id + "/rates", { name: name.value, text: area.value, category: cat.value }).then(function (d) { state.ds = d; state.notice = t("pl_rates_done"); render(); })
                .catch(function (e) { count.textContent = e.message; });
        } });
        return h("details", { class: "pl-rates" }, [h("summary", { text: t("pl_rates_h") }), hint(t("pl_rates_hint")),
            h("div", { class: "pl-row" }, [h("label", { class: "pl-label" }, [t("pl_rates_name"), name]), h("label", { class: "pl-label" }, [t("pl_col_category"), cat])]),
            h("label", { class: "pl-label" }, [t("pl_rates_lines"), area]), h("div", { class: "pl-row" }, [button, count])]);
    }

    // AM35 : d'où vient chaque valeur fiscale de l'enveloppe ; une valeur modifiée ne garde pas l'étiquette de la règle.
    function rulesTable(kind, overrides) {
        var rules = (state.catalog.rules || {})[kind] || [];
        if (!rules.length) return null;
        var units = ENV_FIELDS.reduce(function (acc, f) { acc[f[0]] = f[1]; return acc; }, { deposit_cap: "€" });
        function show(field, v) {
            if (field === "deductible") return v ? t("pl_yes") : t("pl_no");
            return units[field] === "€" ? fmt(v, v % 1 ? 2 : 0) + " €" : units[field] === "ans" ? t("pl_fan_year", { n: v }) : fmt(v, 1) + " %";
        }
        return h("div", {}, [h("h4", { text: t("pl_rules_h") }), h("div", { class: "table-scroll" }, [h("table", { class: "data-table pl-table" }, [
            h("thead", {}, [h("tr", {}, ["pl_rules_rule", "pl_rules_value", "pl_rules_since", "pl_rules_source"].map(function (k) { return h("th", { scope: "col", text: t(k) }); }))]),
            h("tbody", {}, rules.map(function (r) {
                var mine = overrides[r.field], changed = mine !== undefined && mine !== null && mine !== r.value;
                return h("tr", {}, [
                    h("td", {}, [r.field === "deposit_cap" ? t("pl_rule_deposit_cap") : t("pl_envf_" + r.field), r.note ? h("div", { class: "hint", "data-keep": "", text: t(r.note) }) : null,
                        r.before !== null && r.before !== undefined ? h("div", { class: "hint", "data-keep": "", text: t("pl_rules_before", { v: show(r.field, r.before) }) }) : null]),
                    h("td", {}, [show(r.field, changed ? mine : r.value), changed ? h("div", { class: "hint", "data-keep": "", text: t("pl_rules_changed", { v: show(r.field, r.value) }) }) : null]),
                    h("td", { text: r.since || "—" }),
                    h("td", {}, [h("a", { href: r.url, target: "_blank", rel: "noopener noreferrer", text: r.url.split("/")[2].replace("www.", "") }),
                        h("div", { class: "hint" + (r.checked ? "" : " pl-weak"), "data-keep": "", text: r.checked ? t("pl_rules_checked", { d: r.checked }) : t("pl_rules_unchecked") }),
                        r.confirmed ? null : h("div", { class: "hint pl-weak", "data-keep": "", text: r.page ? t("pl_rules_old_page", { d: r.page }) : t("pl_rules_not_2027") })])]);
            }))])]), hint(t("pl_rules_note"))]);
    }

    // ---- 1 bis. votre épargne : enveloppe, versements, avoirs, contraintes
    function profilePanel() {
        var ds = state.creating ? null : state.ds;
        if (!els.profile) return;
        els.profile.hidden = !ds;
        if (!ds || !state.catalog) return;
        var box = clear(els.profileBody);
        var env = ds.envelope || { kind: "none", overrides: {} };
        var base = state.catalog.envelopes[env.kind] || state.catalog.envelopes.none;
        var draft = { kind: env.kind, overrides: Object.assign({}, env.overrides) };
        var contrib = Object.assign({}, ds.contributions || {});
        var holdings = Object.assign({}, ds.holdings || {});
        var groups = (ds.groups || []).map(function (g) { return Object.assign({}, g); });
        var kindSel = h("select", { class: "pl-input", "aria-label": t("pl_env_kind"), onchange: function (e) {
            save({ envelope: { kind: e.target.value, overrides: {} } });
        } }, Object.keys(state.catalog.envelopes).map(function (k) { return h("option", { value: k, selected: k === env.kind, text: t("pl_env_" + k) }); }));
        var couple = h("label", { class: "checkbox" }, [h("input", { type: "checkbox", checked: !!ds.couple, onchange: function (e) { save({ couple: e.target.checked }); } }), " " + t("pl_couple")]);
        var envFields = ENV_FIELDS.filter(function (fd) { return base[fd[0]] !== undefined; }).map(function (fd) {
            var key = fd[0], v = draft.overrides[key] !== undefined ? draft.overrides[key] : base[key];
            return h("label", { class: "pl-label" }, [t("pl_envf_" + key) + " (" + fd[1] + ")", h("input", { type: "number", class: "pl-input pl-narrow", step: "any", value: String(v),
                onchange: function (e) { draft.overrides[key] = e.target.value === "" ? null : parseFloat(e.target.value); } })]);
        });
        var deductible = h("label", { class: "checkbox" }, [h("input", { type: "checkbox", checked: draft.overrides.deductible !== undefined ? !!draft.overrides.deductible : !!base.deductible,
            onchange: function (e) { draft.overrides.deductible = e.target.checked; } }), " " + t("pl_envf_deductible")]);
        function cField(key, unit, step) {
            return h("label", { class: "pl-label" }, [t("pl_contrib_" + key) + " (" + unit + ")", h("input", { type: "number", class: "pl-input pl-narrow", min: key === "growth" ? "-20" : "0", step: step,
                value: String(contrib[key] === undefined ? "" : contrib[key]), onchange: function (e) { contrib[key] = parseFloat(e.target.value) || 0; } })]);
        }
        var holdRows = Object.keys(ds.funds).filter(function (k) { return !ds.funds[k].excluded || k === ds.cash; }).map(function (k) {
            return h("label", { class: "pl-label pl-hold" }, [ds.funds[k].label, h("input", { type: "number", class: "pl-input pl-narrow", min: "0", step: "100", value: holdings[k] ? String(holdings[k]) : "",
                placeholder: "0", onchange: function (e) { holdings[k] = parseFloat(e.target.value) || 0; } })]);
        });
        var groupBox = h("div", { class: "pl-groups" });
        function drawGroups() {
            clear(groupBox);
            groups.forEach(function (g, i) {
                groupBox.appendChild(h("div", { class: "pl-row pl-group" }, [
                    h("select", { class: "pl-input", "aria-label": t("pl_col_category"), onchange: function (e) { g.category = e.target.value; g.keys = []; } },
                        state.catalog.categories.map(function (c) { return h("option", { value: c, selected: g.category === c, text: t("pl_cat_" + c) }); })),
                    h("label", { class: "pl-label" }, [t("pl_col_min") + " (%)", h("input", { type: "number", class: "pl-input pl-tiny", min: "0", max: "100", value: String(Math.round((g.min || 0) * 100)), onchange: function (e) { g.min = (parseFloat(e.target.value) || 0) / 100; } })]),
                    h("label", { class: "pl-label" }, [t("pl_col_max") + " (%)", h("input", { type: "number", class: "pl-input pl-tiny", min: "0", max: "100", value: String(Math.round((g.max === undefined || g.max === null ? 1 : g.max) * 100)), onchange: function (e) { g.max = (parseFloat(e.target.value) || 0) / 100; } })]),
                    h("button", { type: "button", class: "btn-secondary pl-small", text: "✕", "aria-label": t("pl_group_remove"), onclick: function () { groups.splice(i, 1); drawGroups(); } })]));
            });
            groupBox.appendChild(h("button", { type: "button", class: "btn-secondary pl-small", text: t("pl_group_add"), onclick: function () { groups.push({ category: "euro", min: 0.2, max: 1 }); drawGroups(); } }));
        }
        drawGroups();
        var status = h("span", { class: "hint", "data-keep": "", role: "status" });
        function save(patch) {
            return call("POST", "/api/placements/datasets/" + ds.id + "/profile", patch).then(function (d) { state.ds = d; render(); })
                .catch(function (e) { status.textContent = e.message; });
        }
        var saveBtn = h("button", { type: "button", class: "btn", text: t("pl_profile_save"), onclick: function () {
            save({ envelope: draft, contributions: contrib, holdings: holdings, groups: groups }).then(function () { state.notice = t("pl_profile_saved"); });
        } });
        box.appendChild(h("div", { class: "pl-grid pl-grid-2" }, [
            h("div", {}, [h("h3", { text: t("pl_env_h") }), h("div", { class: "pl-row" }, [h("label", { class: "pl-label" }, [t("pl_env_kind"), kindSel]), couple]),
                hint(t("pl_env_desc_" + env.kind)),
                h("details", { class: "adv" }, [h("summary", { class: "adv-summary", text: t("pl_env_details") }), hint(t("pl_env_fields_hint")), h("div", { class: "pl-row" }, envFields.concat([deductible])), rulesTable(env.kind, env.overrides || {})])]),
            h("div", {}, [h("h3", { text: t("pl_contrib_h") }), h("div", { class: "pl-row" }, [cField("initial", "€", "100"), cField("monthly", "€", "10"), cField("yearly", "€", "100"),
                cField("growth", "%/an", "0.5"), cField("goal", "€", "1000")]), hint(t("pl_contrib_hint"))])]));
        box.appendChild(h("div", { class: "pl-grid pl-grid-2" }, [
            h("div", {}, [h("h3", { text: t("pl_hold_h") }), hint(t("pl_hold_hint")), h("div", { class: "pl-holds" }, holdRows)]),
            h("div", {}, [h("h3", { text: t("pl_groups_h") }), hint(t("pl_groups_hint")), groupBox])]));
        box.appendChild(h("div", { class: "pl-row" }, [saveBtn, status]));
    }

    function dataPanel() {
        var box = clear(els.data);
        if (state.notice) { box.appendChild(h("p", { class: "banner banner-info", role: "status", text: state.notice })); state.notice = null; }
        var ds = state.creating ? null : state.ds;
        if (state.datasets.length) {
            var select = h("select", { class: "pl-input", "aria-label": t("pl_dataset"), onchange: function (e) { if (e.target.value === "__new__") { state.creating = true; state.ds = null; render(); } else selectDataset(e.target.value); } },
                state.datasets.map(function (d) { return h("option", { value: d.id, selected: !state.creating && d.id === state.id, text: d.name + " (" + d.n_funds + ")" }); })
                    .concat([h("option", { value: "__new__", selected: state.creating, text: "+ " + t("pl_import_h") })]));
            box.appendChild(h("div", { class: "pl-row" }, [h("label", { class: "pl-label" }, [t("pl_dataset"), select])]));
        } else {
            box.appendChild(hint(t("pl_no_dataset")));
        }
        if (!ds) {
            box.appendChild(h("h3", { text: t("pl_import_h") }));
            box.appendChild(hint(t("pl_import_hint")));
            box.appendChild(importForm(null));
            return;
        }
        var cashSel = h("select", { class: "pl-input", "aria-label": t("pl_cash_label"), onchange: function (e) { saveSettings({ set_cash: true, cash: e.target.value === "" ? null : e.target.value }); } },
            [h("option", { value: "", selected: !ds.cash, text: t("pl_cash_none") })].concat(Object.keys(ds.funds).map(function (k) { return h("option", { value: k, selected: ds.cash === k, text: ds.funds[k].label }); })));
        var rf = h("input", { type: "number", class: "pl-input", step: "0.1", min: "-5", max: "30", value: String(Math.round((ds.rf_annual || 0) * 1000) / 10), disabled: !!ds.cash, "aria-label": t("pl_rf_label"),
                              onchange: function (e) { saveSettings({ rf_annual: parseFloat(e.target.value) / 100 }); } });
        box.appendChild(h("div", { class: "pl-row" }, [
            h("label", { class: "pl-label" }, [t("pl_cash_label"), cashSel]),
            h("label", { class: "pl-label" }, [t("pl_rf_label") + " (%)", rf])]));
        var report = reportBox();
        if (report) box.appendChild(report);
        box.appendChild(fundsTable(ds));
        box.appendChild(ratesForm(ds));
        box.appendChild(h("div", { class: "pl-row pl-row-end" }, [importForm(ds), h("button", { type: "button", class: "btn-secondary", text: t("pl_delete_dataset"), onclick: function () {
            if (!root.confirm(t("pl_delete_confirm", { name: ds.name }))) return;
            call("DELETE", "/api/placements/datasets/" + ds.id).then(function () { state.id = null; state.ds = null; state.result = null; return loadAll(); }).catch(function (e) { state.notice = e.message; render(); });
        } })]));
    }

    // ---- 2. simulation
    function checkboxes(name, items, label, isChecked) {
        return h("fieldset", { class: "pl-fieldset" }, [h("legend", { text: name })].concat(items.map(function (it) {
            return h("label", { class: "checkbox" }, [h("input", { type: "checkbox", name: label, value: String(it.value), checked: isChecked(it.value) }), " " + it.label]);
        })));
    }

    function runPanel() {
        var ds = state.creating ? null : state.ds;
        var risky = ds ? Object.keys(ds.funds).filter(function (k) { return !ds.funds[k].excluded && k !== ds.cash; }).length : 0;
        els.run.hidden = !ds;
        if (!ds) return;
        var box = clear(els.runBody);
        if (risky < 2) { box.appendChild(hint(t("pl_need_funds"))); return; }
        var horizon = h("input", { type: "number", class: "pl-input pl-narrow", name: "horizon", min: "1", max: String((state.catalog && state.catalog.max_horizon) || 40), value: "10", "aria-label": t("pl_horizon") });
        var sims = h("select", { class: "pl-input", name: "sims", "aria-label": t("pl_sims") }, [5000, 20000, 50000].map(function (n) { return h("option", { value: String(n), selected: n === 20000, text: n.toLocaleString(lang) }); }));
        var windows = h("fieldset", { class: "pl-fieldset" }, [h("legend", { text: t("pl_windows") }), hint(t("pl_windows_auto"))].concat((ds.windows || []).map(function (w) {
            return h("label", { class: "checkbox" }, [h("input", { type: "checkbox", name: "window", value: w.start }), " " + t("pl_window_row", { d: w.start, m: w.months, n: w.funds })]);
        })));
        var advanced = h("details", { class: "adv" }, [h("summary", { class: "adv-summary", text: t("pl_advanced") }),
            h("div", { class: "pl-grid" }, [
                checkboxes(t("pl_methods"), METHOD_KEYS.map(function (m) { return { value: m, label: m }; }), "method", function () { return true; }),
                h("label", { class: "pl-label" }, [t("pl_sims"), sims]), windows])]);
        var status = h("p", { class: "hint pl-status", "data-keep": "", role: "status" });
        var bar = h("progress", { class: "pl-progress", max: "100", value: "0", hidden: true });
        var button = h("button", { type: "button", class: "btn", id: "pl-go", text: t("pl_run") });
        function values(name) { return Array.prototype.map.call(box.querySelectorAll("input[name=" + name + "]:checked"), function (i) { return i.value; }); }
        button.addEventListener("click", function () {
            var body = { horizon_years: parseInt(horizon.value, 10) || 5, objectives: values("objective"), caps: values("cap").map(parseFloat),
                         methods: values("method"), n_sims: parseInt(sims.value, 10), windows: values("window") };
            button.disabled = true; bar.hidden = false; bar.value = 0; status.textContent = t("pl_running");
            call("POST", "/api/placements/datasets/" + ds.id + "/analyse", body).then(function (job) { poll(job.id, bar, status, button); })
                .catch(function (e) { button.disabled = false; bar.hidden = true; status.textContent = t("pl_failed", { e: e.message }); });
        });
        box.appendChild(h("div", { class: "pl-grid" }, [
            h("label", { class: "pl-label" }, [t("pl_horizon"), horizon]),
            checkboxes(t("pl_objectives"), OBJ_KEYS.map(function (o) { return { value: o, label: objectiveName(o) }; }), "objective", function (v) { return OBJ_OFF.indexOf(v) < 0; }),
            checkboxes(t("pl_caps"), CAPS.map(function (c) { return { value: c, label: capName(c) }; }), "cap", function (v) { return v === 1 || v === 0.4; })]));
        box.appendChild(advanced);
        box.appendChild(h("div", { class: "pl-row" }, [button, bar, status]));
    }

    function poll(jobId, bar, status, button) {
        root.clearTimeout(state.timer);
        call("GET", "/api/placements/jobs/" + jobId).then(function (job) {
            bar.value = Math.round(job.fraction * 100);
            status.textContent = job.status === "running" ? t("pl_running") + " " + Math.round(job.fraction * 100) + " % · " + job.message : "";
            if (job.status === "running") { state.timer = root.setTimeout(function () { poll(jobId, bar, status, button); }, 1000); return; }
            button.disabled = false; bar.hidden = true;
            if (job.status === "error") { status.textContent = t("pl_failed", { e: job.error }); return; }
            return call("GET", "/api/placements/datasets/" + state.id + "/result").then(function (r) { state.result = r.result; state.sel.window = null; state.sel.pid = null; renderResult(); });
        }).catch(function (e) { button.disabled = false; bar.hidden = true; status.textContent = t("pl_failed", { e: e.message }); });
    }

    // Code des résultats et moteur de graphiques : demandés une fois, au premier résultat affiché.
    var view = null;
    function resultsCode() {
        if (!view) {
            view = KIT.load(doc.getElementById("pl-app").getAttribute("data-results").split(" ")).then(function () {
                return root.PatrickPlacementsResults({ T: T, t: t, lang: lang, h: h, hint: hint, clear: clear, call: call, els: els, state: state, remember: remember,
                    objectiveName: objectiveName, capName: capName });
            });
            view.catch(function () { view = null; });                 // un échec de chargement se retente au prochain affichage
        }
        return view;
    }
    function renderResult() {
        els.result.hidden = !state.result || state.creating;
        if (els.result.hidden) return;
        resultsCode().then(function (v) { v.render(); }, function () {
            clear(els.resultBody).appendChild(h("p", { class: "banner banner-error", role: "alert", text: (root.I18N || {}).results_code_failed || "" }));
        });
    }

    function render() { dataPanel(); profilePanel(); runPanel(); renderResult(); }
    call("GET", "/api/placements/catalog").then(function (c) { state.catalog = c; }).catch(function () { state.catalog = null; }).then(loadAll);
})(typeof window !== "undefined" ? window : globalThis);
