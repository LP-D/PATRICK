/* Laboratoire de stratégies (/strategies) : formulaire d'étude (instruments, période, modèle ou règles libres, pondération, risque, frais,
   robustesse), étude en tâche de fond, résultats (performance, opérations, risque, robustesse) et comparaison des études passées.
   L'affichage d'une étude est dans `strategies_results.js`, chargé avec le moteur de graphiques à la première étude ouverte (PE5, docs/design/suivi-et-vitesse-ressentie.md).
   Les textes viennent du bloc JSON `#st-i18n` (clés `st_*`) ; aucun calcul financier dans le navigateur : tout arrive de /api/strategies/*.
   Fonctions pures (description des règles, description de l'étude) testées sous Node. */
(function (root) {
    "use strict";

    // ------------------------------------------------------------------ fonctions pures
    var OP_SYMBOL = { ">": ">", "<": "<", ">=": "≥", "<=": "≤" };
    var PARAM_ORDER = ["n", "skip", "k"];

    function operandText(op, label) {
        if (op === null || op === undefined) return "?";
        if (typeof op === "number") return String(op);
        if (op.value !== undefined) return String(op.value);
        var name = label ? label("st_ind_" + op.ind) : op.ind;
        var args = PARAM_ORDER.filter(function (k) { return op[k] !== undefined; }).map(function (k) { return op[k]; });
        var out = name + (args.length ? "(" + args.join(", ") + ")" : "");
        if (op.symbol) out += " [" + op.symbol + "]";
        if (op.mult !== undefined && op.mult !== 1) out = op.mult + " × " + out;
        if (op.shift) out += " (t−" + op.shift + ")";
        return out;
    }

    function conditionText(c, label) {
        if (!c) return "";
        if (c.all || c.any) return "(" + groupText(c, label) + ")";
        var left = operandText(c.left, label);
        if (c.op === "between" || c.op === "outside") {
            return left + " " + (label ? label("st_op_" + c.op) : c.op) + " [" + operandText(c.low, label) + " ; " + operandText(c.high, label) + "]";
        }
        var op = OP_SYMBOL[c.op] || (label ? label("st_op_" + c.op) : c.op);
        return left + " " + op + " " + operandText(c.right, label);
    }

    function groupText(g, label) {
        if (!g) return "";
        var all = (g.all || []).map(function (c) { return conditionText(c, label); });
        var any = (g.any || []).map(function (c) { return conditionText(c, label); });
        var andWord = label ? " " + label("st_and") + " " : " ET ", orWord = label ? " " + label("st_or") + " " : " OU ";
        var parts = [];
        if (all.length) parts.push(all.join(andWord));
        if (any.length) parts.push(any.length > 1 && all.length ? "(" + any.join(orWord) + ")" : any.join(orWord));
        return parts.join(andWord);
    }

    function parseSymbols(text) {
        var out = [];
        String(text || "").split(/[\s,;]+/).forEach(function (tok) {
            var s = tok.trim().toUpperCase();
            if (s && /^[A-Z0-9^][A-Z0-9.=^_\-\/]{0,40}$/.test(s) && out.indexOf(s) < 0) out.push(s);
        });
        return out;
    }

    // Description JSON envoyée au serveur à partir de l'état du formulaire (valeurs vides omises, pourcentages laissés en %).
    function specOf(f) {
        var spec = { name: f.name, symbols: f.symbols.slice(), benchmark: f.benchmark, start: f.start, end: f.end, oos_start: f.oos || null,
                     capital: f.capital, template: f.template, params: f.params, costs: f.costs, execution: f.execution, risk: f.risk,
                     robustness: { random: f.robustness.random, bootstrap: f.robustness.bootstrap, neighbourhood: !!f.robustness.neighbourhood, factors: !!f.robustness.factors, grid: null }, allow_yahoo: f.allow_yahoo };
        if (f.template === "fixed_mix") spec.weights = f.weights;
        if (f.events) spec.events = f.events;
        if (f.membership && f.membership.length) spec.membership = f.membership;
        if (f.rules) spec.rules = f.rules;
        var sz = {};
        Object.keys(f.sizing || {}).forEach(function (k) { if (f.sizing[k] !== "" && f.sizing[k] !== null && f.sizing[k] !== undefined) sz[k] = f.sizing[k]; });
        if (Object.keys(sz).length) spec.sizing = sz;
        if (f.decision) spec.decision = f.decision;
        if (f.rebalance) spec.rebalance = f.rebalance;
        var g = f.robustness.grid;
        if (g && g.x && g.x.param) {
            spec.robustness.grid = { x: g.x };
            if (g.y && g.y.param && g.y.param !== g.x.param) spec.robustness.grid.y = g.y;
        }
        return spec;
    }
    var api = { operandText: operandText, conditionText: conditionText, groupText: groupText, parseSymbols: parseSymbols, specOf: specOf };
    if (typeof module !== "undefined" && module.exports) { module.exports = api; return; }

    // ------------------------------------------------------------------ page
    var doc = root.document;
    var appEl = doc.getElementById("st-app");
    if (!appEl) return;
    var I18N = {};
    try { I18N = JSON.parse(doc.getElementById("st-i18n").textContent); } catch (e) { I18N = {}; }
    var STORE_KEY = "patrick.strategies.form.v2";
    var BASKETS = {
        indices: ["^GSPC", "^NDX", "^STOXX50E", "^FCHI", "^GDAXI", "^N225"],
        etf: ["SPY", "TLT", "GLD", "IEF", "VNQ", "DBC"],
        sectors: ["XLK", "XLF", "XLE", "XLV", "XLI", "XLY", "XLP", "XLU", "XLB"],
        crypto: ["BTC-USD", "ETH-USD"],
        fx: ["EURUSD=X", "GBPUSD=X", "USDJPY=X", "AUDUSD=X"],
        cac: ["MC.PA", "OR.PA", "TTE.PA", "SAN.PA", "AIR.PA", "BNP.PA", "SU.PA", "AI.PA"]
    };

    function t(key, params) {
        var s = window.PatrickPlural(I18N[key] || key, params);
        if (params) Object.keys(params).forEach(function (k) { s = s.split("{" + k + "}").join(params[k]); });
        return s;
    }
    var KIT = root.PatrickKit, fmt = KIT.num;
    // En-tête de tableau : colonne par défaut (`scope`), sauf indication contraire.
    function h(tag, attrs, children) { return KIT.h(tag, tag === "th" && !(attrs && attrs.scope) ? Object.assign({ scope: "col" }, attrs) : attrs, children); }
    function hint(text) { return h("p", { class: "hint", "data-keep": "", text: text }); }
    function table(title, head, rows, cls) {
        return h("div", { class: "table-scroll" }, [h("table", { class: "data-table" + (cls ? " " + cls : ""), "aria-label": title }, [h("thead", {}, [head]), h("tbody", {}, rows)])]);
    }
    function cells(tag, list, firstNumeric) { return h("tr", {}, list.map(function (c, i) { return h(tag, { class: i >= firstNumeric ? "n" : "", text: c }); })); }
    function clear(el) { el.textContent = ""; return el; }
    function badge(text, tone) { return h("span", { class: "status-badge status-" + tone, text: text }); }

    function call(method, url, body, isForm) {
        var opt = { method: method, headers: { Accept: "application/json" } };
        if (body !== undefined) {
            if (isForm) opt.body = body;
            else { opt.body = JSON.stringify(body); opt.headers["Content-Type"] = "application/json"; }
        }
        return root.fetch(url, opt).then(function (r) {
            return r.json().catch(function () { return {}; }).then(function (j) {
                if (!r.ok) throw new Error(j.detail ? (typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail)) : ("HTTP " + r.status));
                return j;
            });
        });
    }

    function today() { return new Date().toISOString().slice(0, 10); }
    function yearsAgo(n) { var d = new Date(); d.setFullYear(d.getFullYear() - n); return d.toISOString().slice(0, 10); }

    function defaultForm() {
        return { name: t("st_default_name"), symbols: ["SPY"], benchmark: "", start: yearsAgo(20), end: today(), oos: yearsAgo(5), capital: 10000,
                 template: "sma_cross", params: {}, weights: {}, events: { source: "earnings", dates: "" }, risk: {}, sizing: {}, decision: "", rebalance: "",
                 costs: { commission: 0.10, min_fee: 1, fixed: 0, slippage: 5, borrow: 1, cash_rate: 2, financing_spread: 1 },
                 execution: { lag: 1, at: "close" }, robustness: { random: true, bootstrap: true, neighbourhood: false, factors: false, grid: { x: { param: "", min: "", max: "", steps: 6 }, y: { param: "", min: "", max: "", steps: 5 } } },
                 allow_yahoo: true, membership: [], rules: null };
    }

    var state = { catalog: null, assets: [], form: defaultForm(), pricesFile: null, eventsFile: null, inspect: null, runs: [], library: [], membersNote: "", overlay: null, result: null, runId: null,
                  tab: "perf", compare: [], timer: null, logScale: false, tradeFilter: "", tradeSort: "entry", notice: "", rulesOpen: false };
    try {
        var saved = JSON.parse(root.localStorage.getItem(STORE_KEY) || "null");
        if (saved && saved.symbols) state.form = Object.assign(defaultForm(), saved);
    } catch (e) { /* stockage indisponible */ }
    function remember() { try { root.localStorage.setItem(STORE_KEY, JSON.stringify(state.form)); } catch (e) { /* stockage indisponible */ } }

    var els = { form: doc.getElementById("st-form-body"), result: doc.getElementById("st-result"), resultBody: doc.getElementById("st-result-body"),
                history: doc.getElementById("st-history-body") };

    function tplMeta(key) { return (state.catalog.templates.filter(function (x) { return x.key === key; })[0]) || null; }
    function paramValue(name) {
        var meta = tplMeta(state.form.template);
        var p = meta && meta.params[name];
        var v = state.form.params[name];
        return v === undefined ? (p ? p.default : "") : v;
    }

    // ------------------------------------------------------------------ formulaire : instruments et période
    function universeBlock() {
        var f = state.form;
        var chips = h("div", { class: "st-chips", role: "list" }, f.symbols.map(function (s) {
            var name = (state.assets.filter(function (a) { return a.s === s; })[0] || {}).n;
            return h("span", { class: "st-chip", role: "listitem", title: name || s }, [h("span", { text: s }), name && name !== s ? h("span", { class: "hint", text: " " + name }) : null,
                h("button", { type: "button", class: "st-chip-x", "aria-label": t("st_remove") + " " + s, text: "×", onclick: function () { f.symbols = f.symbols.filter(function (x) { return x !== s; }); remember(); renderForm(); } })]);
        }));
        var list = h("datalist", { id: "st-assets" }, state.assets.slice(0, 3000).map(function (a) { return h("option", { value: a.s, text: a.n + " · " + a.g }); }));
        var input = h("input", { type: "text", class: "st-input st-grow", list: "st-assets", placeholder: t("st_add_ph"), "aria-label": t("st_add_ph"),
            onkeydown: function (e) { if (e.key === "Enter") { e.preventDefault(); add(); } } });
        function add() {
            parseSymbols(input.value).forEach(function (s) { if (f.symbols.indexOf(s) < 0) f.symbols.push(s); });
            input.value = ""; remember(); renderForm();
        }
        var baskets = h("div", { class: "st-baskets" }, [h("span", { class: "hint", text: t("st_baskets") })].concat(Object.keys(BASKETS).map(function (k) {
            return h("button", { type: "button", class: "btn-secondary st-small", text: t("st_basket_" + k), onclick: function () {
                BASKETS[k].forEach(function (s) { if (f.symbols.indexOf(s) < 0) f.symbols.push(s); }); remember(); renderForm();
            } });
        })).concat([f.symbols.length ? h("button", { type: "button", class: "btn-secondary st-small", text: t("st_clear"), onclick: function () { f.symbols = []; remember(); renderForm(); } }) : null]));
        var file = h("input", { type: "file", accept: ".csv,.txt,.tsv,.xlsx,.xlsm,.xls,.ods", "aria-label": t("st_prices_file"), onchange: function (e) {
            var fl = e.target.files[0];
            state.pricesFile = fl || null; state.inspect = null;
            if (!fl) { renderForm(); return; }
            var body = new FormData(); body.append("prices_file", fl, fl.name);
            fileStatus.textContent = t("st_reading");
            call("POST", "/api/strategies/inspect", body, true).then(function (res) { state.inspect = res; renderForm(); })
                .catch(function (err) { state.inspect = { error: err.message }; renderForm(); });
        } });
        var fileStatus = h("span", { class: "hint" });
        var ins = state.inspect;
        var inspectBox = null;
        if (ins && ins.error) inspectBox = h("p", { class: "st-error", text: ins.error });
        else if (ins) {
            inspectBox = h("div", { class: "st-inspect" }, [
                h("p", { class: "hint", text: t("st_inspect_line", { n: ins.count }) + (ins.notes.length ? " · " + ins.notes.join(" · ") : "") }),
                h("div", { class: "st-chips" }, ins.symbols.slice(0, 40).map(function (x) { return h("span", { class: "st-chip st-chip-file", text: x.symbol + " (" + x.first.slice(0, 4) + "–" + x.last.slice(0, 4) + ")" }); })),
                h("button", { type: "button", class: "btn-secondary st-small", text: t("st_add_file_symbols", { n: Math.min(ins.count, 60) }), onclick: function () {
                    ins.symbols.slice(0, 60).forEach(function (x) { if (f.symbols.indexOf(x.symbol) < 0) f.symbols.push(x.symbol); }); remember(); renderForm();
                } })]);
        }
        var yahoo = h("label", { class: "st-check" }, [h("input", { type: "checkbox", checked: f.allow_yahoo, onchange: function (e) { f.allow_yahoo = e.target.checked; remember(); } }), t("st_allow_yahoo")]);
        function dateInput(key, label) {
            return h("label", { class: "st-field" }, [h("span", { text: label }), h("input", { type: "date", class: "st-input", value: f[key] || "", onchange: function (e) { f[key] = e.target.value; remember(); } })]);
        }
        var quick = h("div", { class: "st-quick" }, [5, 10, 20, 30].map(function (n) {
            return h("button", { type: "button", class: "btn-secondary st-small", text: t("st_years", { n: n }), onclick: function () {
                f.start = yearsAgo(n); f.end = today(); f.oos = yearsAgo(Math.max(1, Math.round(n * 0.3))); remember(); renderForm();
            } });
        }));
        var bench = h("select", { class: "st-input", "aria-label": t("st_benchmark"), onchange: function (e) { f.benchmark = e.target.value === "__custom__" ? (benchInput.value || "") : e.target.value; remember(); renderForm(); } },
            [["", t("st_bench_auto")], ["__EQUAL__", t("st_bench_equal")], ["__CASH__", t("st_bench_cash")], ["__custom__", t("st_bench_symbol")]].map(function (o) {
                var custom = f.benchmark && ["", "__EQUAL__", "__CASH__"].indexOf(f.benchmark) < 0;
                return h("option", { value: o[0], selected: custom ? o[0] === "__custom__" : f.benchmark === o[0], text: o[1] });
            }));
        var benchInput = h("input", { type: "text", class: "st-input st-narrow", list: "st-assets", placeholder: "^GSPC", value: ["", "__EQUAL__", "__CASH__"].indexOf(f.benchmark) < 0 ? f.benchmark : "",
            "aria-label": t("st_bench_symbol"), onchange: function (e) { f.benchmark = e.target.value.trim().toUpperCase(); remember(); } });
        return h("fieldset", { class: "st-block" }, [h("legend", { text: t("st_universe_h") }), chips, list,
            h("div", { class: "st-row" }, [input, h("button", { type: "button", class: "btn-secondary", text: t("st_add"), onclick: add })]), baskets,
            h("div", { class: "st-row st-file" }, [h("span", { class: "st-label", text: t("st_prices_file") }), file, fileStatus, yahoo]), hint(t("st_prices_hint")), inspectBox,
            h("div", { class: "st-row st-wrap" }, [dateInput("start", t("st_start")), dateInput("end", t("st_end")), dateInput("oos", t("st_oos")), quick]),
            hint(t("st_oos_hint")), membersRow(),
            h("div", { class: "st-row st-wrap" }, [
                h("label", { class: "st-field" }, [h("span", { text: t("st_capital") }), h("input", { type: "number", class: "st-input st-narrow", min: "100", step: "1000", value: String(f.capital), onchange: function (e) { f.capital = parseFloat(e.target.value) || 10000; remember(); } })]),
                h("label", { class: "st-field" }, [h("span", { text: t("st_benchmark") }), bench]),
                bench.value === "__custom__" ? h("label", { class: "st-field" }, [h("span", { text: t("st_bench_symbol") }), benchInput]) : null])]);
    }

    // IM14 : composition datée (fichier symbole / entrée / sortie). Rien n'est deviné : sans fichier, l'univers est le même à toutes les dates.
    function membersRow() {
        var f = state.form, rows = f.membership || [];
        var symbols = Array.from(new Set(rows.map(function (r) { return r.symbol; })));
        var absent = symbols.filter(function (s) { return f.symbols.indexOf(s) < 0; });
        var file = h("input", { type: "file", accept: ".csv,.txt,.tsv,.xlsx,.xls,.ods", "aria-label": t("st_members_file"), onchange: function (e) {
            var fl = e.target.files[0]; if (!fl) return;
            var body = new FormData(); body.append("members_file", fl, fl.name);
            call("POST", "/api/strategies/members", body, true).then(function (res) { f.membership = res.rows; state.membersNote = ""; remember(); renderForm(); })
                .catch(function (err) { state.membersNote = err.message; renderForm(); });
        } });
        return h("div", {}, [h("div", { class: "st-row st-file" }, [h("span", { class: "st-label", text: t("st_members_file") }), file,
            rows.length ? h("span", { text: t("st_members_line", { n: symbols.length, r: rows.length }) }) : null,
            absent.length ? h("button", { type: "button", class: "btn-secondary st-small", text: t("st_members_add", { n: Math.min(absent.length, 60) }), onclick: function () {
                f.symbols = f.symbols.concat(absent.slice(0, 60)); remember(); renderForm();
            } }) : null,
            rows.length ? h("button", { type: "button", class: "btn-secondary st-small", text: t("st_members_clear"), onclick: function () { f.membership = []; remember(); renderForm(); } }) : null]),
            state.membersNote ? h("p", { class: "st-error", text: state.membersNote }) : null, hint(t("st_members_hint"))]);
    }

    // ------------------------------------------------------------------ formulaire : modèle et paramètres
    function galleryBlock() {
        var f = state.form;
        var fams = state.catalog.families;
        var gallery = h("div", { class: "st-gallery", role: "radiogroup", "aria-label": t("st_template_h") }, fams.map(function (fam) {
            var items = state.catalog.templates.filter(function (x) { return x.family === fam; });
            return h("div", { class: "st-family" }, [h("h4", { class: "st-family-h", text: t("st_fam_" + fam) })].concat(items.map(function (x) {
                return h("button", { type: "button", role: "radio", class: "st-tpl" + (x.key === f.template ? " is-on" : ""), "aria-checked": x.key === f.template ? "true" : "false",
                    onclick: function () { f.template = x.key; f.params = {}; f.rules = null; f.robustness.grid = defaultForm().robustness.grid; state.rulesOpen = x.key === "custom"; remember(); renderForm(); } },
                    [h("strong", { text: t("st_tpl_" + x.key) }), h("span", { class: "hint", text: t("st_tpl_" + x.key + "_d") })]);
            })));
        }));
        var meta = tplMeta(f.template);
        var fields = Object.keys(meta.params).map(function (name) {
            var p = meta.params[name], v = paramValue(name);
            var label = t("st_p_" + name);
            var input;
            if (p.type === "select") {
                input = h("select", { class: "st-input", onchange: function (e) { f.params[name] = e.target.value; f.rules = null; remember(); renderForm(); } },
                    p.options.map(function (o) { return h("option", { value: o, selected: o === v, text: t("st_opt_" + o) }); }));
            } else if (p.type === "bool") {
                input = h("input", { type: "checkbox", checked: !!v, onchange: function (e) { f.params[name] = e.target.checked; f.rules = null; remember(); } });
            } else if (p.type === "symbol") {
                input = h("input", { type: "text", class: "st-input st-narrow", list: "st-assets", value: v, onchange: function (e) { f.params[name] = e.target.value.trim().toUpperCase(); f.rules = null; remember(); } });
            } else {
                input = h("input", { type: "number", class: "st-input st-narrow", min: p.min, max: p.max, step: p.step, value: String(v),
                    onchange: function (e) { var x = parseFloat(e.target.value); if (isFinite(x)) f.params[name] = x; f.rules = null; remember(); } });
            }
            return h("label", { class: "st-field" }, [h("span", { text: label }), input]);
        });
        var weights = null;
        if (meta.weights) {
            weights = h("div", { class: "st-row st-wrap" }, [h("span", { class: "st-label", text: t("st_weights") })].concat(f.symbols.map(function (s) {
                return h("label", { class: "st-field" }, [h("span", { text: s }), h("input", { type: "number", class: "st-input st-narrow", min: "0", step: "5", value: String(f.weights[s] !== undefined ? f.weights[s] : Math.round(100 / Math.max(f.symbols.length, 1))),
                    onchange: function (e) { f.weights[s] = parseFloat(e.target.value) || 0; remember(); } })]);
            })));
        }
        var eventsBox = null;
        if (meta.events) {
            var src = f.events.source;
            eventsBox = h("div", { class: "st-events" }, [
                h("div", { class: "st-row st-wrap" }, [h("span", { class: "st-label", text: t("st_events_src") })].concat(["earnings", "file", "dates"].map(function (k) {
                    return h("label", { class: "st-check" }, [h("input", { type: "radio", name: "st-ev", checked: src === k, onchange: function () { f.events.source = k; remember(); renderForm(); } }), t("st_ev_" + k)]);
                }))),
                src === "file" ? h("input", { type: "file", accept: ".csv,.txt,.xlsx,.xls,.ods", "aria-label": t("st_ev_file"), onchange: function (e) { state.eventsFile = e.target.files[0] || null; } }) : null,
                src === "dates" ? h("textarea", { class: "st-input st-area", rows: "3", placeholder: "2024-01-31\n2024-03-20", "aria-label": t("st_ev_dates"), onchange: function (e) { f.events.dates = e.target.value; remember(); } }, [f.events.dates || ""]) : null,
                hint(t("st_ev_hint_" + src))]);
        }
        var pairHint = meta.pair ? hint(t("st_pair_hint")) : null;
        return h("fieldset", { class: "st-block" }, [h("legend", { text: t("st_template_h") }), gallery,
            h("div", { class: "st-tpl-detail" }, [h("h4", { text: t("st_tpl_" + f.template) }), hint(t("st_tpl_" + f.template + "_long")),
                fields.length ? h("div", { class: "st-row st-wrap" }, fields) : null, weights, eventsBox, pairHint]),
            rulesBlock()]);
    }

    // ------------------------------------------------------------------ constructeur de règles
    var RULE_KEYS = ["long_entry", "long_exit", "short_entry", "short_exit"];

    function operandEditor(op, onChange, allowValue) {
        op = op || { value: 0 };
        var kinds = (allowValue ? ["value"] : []).concat(Object.keys(state.catalog.indicators));
        var current = op.value !== undefined ? "value" : op.ind;
        var sel = h("select", { class: "st-input st-op-kind", "aria-label": t("st_operand"), onchange: function (e) {
            var k = e.target.value;
            if (k === "value") onChange({ value: 0 });
            else onChange(Object.assign({ ind: k }, state.catalog.indicators[k].params));
        } }, kinds.map(function (k) { return h("option", { value: k, selected: k === current, text: k === "value" ? t("st_value") : t("st_ind_" + k) }); }));
        var parts = [sel];
        if (current === "value") {
            parts.push(h("input", { type: "number", class: "st-input st-tiny", step: "any", value: String(op.value), "aria-label": t("st_value"), onchange: function (e) { onChange({ value: parseFloat(e.target.value) || 0 }); } }));
        } else {
            Object.keys(state.catalog.indicators[current].params).forEach(function (pn) {
                parts.push(h("input", { type: "number", class: "st-input st-tiny", step: "any", title: t("st_p_" + pn), "aria-label": t("st_p_" + pn), value: String(op[pn] !== undefined ? op[pn] : state.catalog.indicators[current].params[pn]),
                    onchange: function (e) { var c = Object.assign({}, op); c[pn] = parseFloat(e.target.value); onChange(c); } }));
            });
            parts.push(h("input", { type: "text", class: "st-input st-tiny st-sym", list: "st-assets", placeholder: t("st_on_symbol"), title: t("st_on_symbol_hint"), value: op.symbol || "",
                "aria-label": t("st_on_symbol"), onchange: function (e) { var c = Object.assign({}, op); var v = e.target.value.trim().toUpperCase(); if (v) c.symbol = v; else delete c.symbol; onChange(c); } }));
        }
        return h("span", { class: "st-operand" }, parts);
    }

    function conditionEditor(c, onChange, onRemove) {
        var op = h("select", { class: "st-input st-op", "aria-label": t("st_operator"), onchange: function (e) {
            var n = Object.assign({}, c, { op: e.target.value });
            if (n.op === "between" || n.op === "outside") { delete n.right; n.low = n.low || { value: 0 }; n.high = n.high || { value: 1 }; }
            else { delete n.low; delete n.high; n.right = n.right || { value: 0 }; }
            onChange(n);
        } }, state.catalog.ops.map(function (o) { return h("option", { value: o, selected: o === c.op, text: OP_SYMBOL[o] || t("st_op_" + o) }); }));
        var row = [operandEditor(c.left, function (v) { onChange(Object.assign({}, c, { left: v })); }, false), op];
        if (c.op === "between" || c.op === "outside") {
            row.push(operandEditor(c.low, function (v) { onChange(Object.assign({}, c, { low: v })); }, true));
            row.push(h("span", { class: "hint", text: t("st_and") }));
            row.push(operandEditor(c.high, function (v) { onChange(Object.assign({}, c, { high: v })); }, true));
        } else {
            row.push(operandEditor(c.right, function (v) { onChange(Object.assign({}, c, { right: v })); }, true));
        }
        row.push(h("button", { type: "button", class: "btn-secondary st-small", "aria-label": t("st_remove_cond"), text: "×", onclick: onRemove }));
        return h("div", { class: "st-cond" }, row);
    }

    function groupEditor(key) {
        var rulesObj = state.form.rules;
        var g = rulesObj[key] || null;
        var mode = g && g.any && g.any.length && !(g.all && g.all.length) ? "any" : "all";
        var list = g ? (g[mode] || []) : [];
        function save(newList, newMode) {
            var m = newMode || mode;
            rulesObj[key] = newList.length ? (function () { var o = {}; o[m] = newList; return o; })() : null;
            remember(); renderForm();
        }
        var modeSel = h("select", { class: "st-input st-narrow", "aria-label": t("st_group_mode"), onchange: function (e) { save(list, e.target.value); } },
            [["all", t("st_mode_all")], ["any", t("st_mode_any")]].map(function (o) { return h("option", { value: o[0], selected: o[0] === mode, text: o[1] }); }));
        var nested = g && g.all && g.any && g.all.length && g.any.length;
        return h("div", { class: "st-group" }, [
            h("div", { class: "st-group-h" }, [h("strong", { text: t("st_rule_" + key) }), list.length > 1 ? modeSel : null,
                h("span", { class: "hint", text: g ? groupText(g, t) : t("st_rule_none_" + key) })]),
            nested ? hint(t("st_nested_hint")) : null,
            h("div", {}, nested ? [] : list.map(function (c, i) {
                return conditionEditor(c, function (nc) { var copy = list.slice(); copy[i] = nc; save(copy); }, function () { var copy = list.slice(); copy.splice(i, 1); save(copy); });
            })),
            nested ? null : h("button", { type: "button", class: "btn-secondary st-small", text: t("st_add_cond"), onclick: function () {
                save(list.concat([{ left: { ind: "price" }, op: ">", right: { ind: "sma", n: 200 } }]));
            } })]);
    }

    function selectionEditor() {
        var r = state.form.rules;
        var s = r.selection;
        var on = h("label", { class: "st-check" }, [h("input", { type: "checkbox", checked: !!s, onchange: function (e) {
            r.selection = e.target.checked ? { rank_by: { ind: "ret", n: 126 }, order: "desc", top: Math.min(3, state.form.symbols.length), bottom: 0 } : null; remember(); renderForm();
        } }), t("st_selection_on")]);
        if (!s) return h("div", { class: "st-group" }, [on, hint(t("st_selection_hint"))]);
        function upd(k, v) { r.selection = Object.assign({}, s); r.selection[k] = v; remember(); renderForm(); }
        return h("div", { class: "st-group" }, [on, h("div", { class: "st-row st-wrap" }, [
            h("span", { class: "st-label", text: t("st_rank_by") }), operandEditor(s.rank_by, function (v) { upd("rank_by", v); }, false),
            h("select", { class: "st-input st-narrow", "aria-label": t("st_order"), onchange: function (e) { upd("order", e.target.value); } },
                [["desc", t("st_order_desc")], ["asc", t("st_order_asc")]].map(function (o) { return h("option", { value: o[0], selected: s.order === o[0], text: o[1] }); })),
            h("label", { class: "st-field" }, [h("span", { text: t("st_top") }), h("input", { type: "number", class: "st-input st-tiny", min: "0", max: "60", value: String(s.top || 0), onchange: function (e) { upd("top", parseInt(e.target.value, 10) || 0); } })]),
            h("label", { class: "st-field" }, [h("span", { text: t("st_bottom") }), h("input", { type: "number", class: "st-input st-tiny", min: "0", max: "60", value: String(s.bottom || 0), onchange: function (e) { upd("bottom", parseInt(e.target.value, 10) || 0); } })])])]);
    }

    function rulesBlock() {
        var f = state.form;
        var summary = h("summary", {}, [h("strong", { text: t("st_rules_h") }), " ", f.rules ? badge(t("st_rules_custom"), "warning") : h("span", { class: "hint", text: t("st_rules_from_tpl") })]);
        var body = h("div", { class: "st-rules" });
        var box = h("details", { class: "st-rules-box", open: state.rulesOpen || !!f.rules, ontoggle: function (e) { state.rulesOpen = e.target.open; } }, [summary, body]);
        if (!f.rules) {
            body.appendChild(hint(t("st_rules_intro")));
            var preview = h("div", { class: "st-rules-preview" }, [hint(t("st_reading"))]);
            body.appendChild(preview);
            call("POST", "/api/strategies/compile", { template: f.template, params: f.params }).then(function (built) {
                clear(preview);
                RULE_KEYS.concat(["selection"]).forEach(function (k) {
                    if (k === "selection") { if (built.selection) preview.appendChild(h("p", {}, [h("strong", { text: t("st_selection_on") + " : " }), t("st_sel_line", { top: built.selection.top, bottom: built.selection.bottom || 0, by: operandText(built.selection.rank_by, t) })])); return; }
                    if (built[k]) preview.appendChild(h("p", {}, [h("strong", { text: t("st_rule_" + k) + " : " }), groupText(built[k], t)]));
                });
                if (!preview.childNodes.length) preview.appendChild(hint(t("st_rules_always")));
                preview.appendChild(h("button", { type: "button", class: "btn-secondary st-small", text: t("st_rules_edit"), onclick: function () {
                    f.rules = { long_entry: built.long_entry || null, long_exit: built.long_exit || null, short_entry: built.short_entry || null, short_exit: built.short_exit || null, selection: built.selection || null };
                    state.rulesOpen = true; remember(); renderForm();
                } }));
            }).catch(function (e) { clear(preview).appendChild(h("p", { class: "st-error", text: e.message })); });
            return box;
        }
        body.appendChild(hint(t("st_rules_custom_hint")));
        RULE_KEYS.forEach(function (k) { body.appendChild(groupEditor(k)); });
        body.appendChild(selectionEditor());
        body.appendChild(h("button", { type: "button", class: "btn-secondary st-small", text: t("st_rules_reset"), onclick: function () { f.rules = null; remember(); renderForm(); } }));
        return box;
    }

    // ------------------------------------------------------------------ formulaire : pondération, risque, frais, robustesse
    function numberField(obj, key, label, attrs, after) {
        var a = Object.assign({ type: "number", class: "st-input st-narrow", value: obj[key] === undefined || obj[key] === null ? "" : String(obj[key]),
            onchange: function (e) { var v = e.target.value === "" ? "" : parseFloat(e.target.value); obj[key] = v; remember(); if (after) after(); } }, attrs || {});
        return h("label", { class: "st-field" }, [h("span", { text: label }), h("input", a)]);
    }

    function sizingBlock() {
        var f = state.form, sz = f.sizing;
        function sel(key, options, label, value, target) {
            return h("label", { class: "st-field" }, [h("span", { text: label }), h("select", { class: "st-input", onchange: function (e) { (target || sz)[key] = e.target.value; remember(); } },
                options.map(function (o) { return h("option", { value: o, selected: o === value, text: o ? t("st_opt_" + o) : t("st_from_tpl") }); }))]);
        }
        return h("fieldset", { class: "st-block" }, [h("legend", { text: t("st_sizing_h") }),
            h("div", { class: "st-row st-wrap" }, [
                sel("method", [""].concat(state.catalog.sizing), t("st_sizing_method"), sz.method || ""),
                sel("allocation", ["", "sleeves", "active"], t("st_allocation"), sz.allocation || ""),
                numberField(sz, "n", t("st_vol_window"), { min: "5", max: "400", step: "5", placeholder: "60" }),
                numberField(sz, "target", t("st_line_target"), { min: "0.01", max: "1", step: "0.01", placeholder: "0.10" }),
                numberField(sz, "max_weight", t("st_max_weight"), { min: "0.01", max: "3", step: "0.05", placeholder: "1" }),
                numberField(sz, "leverage", t("st_leverage"), { min: "0.1", max: "5", step: "0.1", placeholder: "1" })]),
            hint(t("st_sizing_hint")),
            h("div", { class: "st-row st-wrap" }, [
                sel("decision", ["", "daily", "weekly", "monthly", "quarterly"], t("st_decision"), f.decision || "", f),
                sel("rebalance", ["", "never", "daily", "weekly", "monthly", "quarterly", "annual"], t("st_rebalance"), f.rebalance || "", f)]),
            h("div", { class: "st-row st-wrap" }, [
                numberField(f.risk, "stop_loss", t("st_stop_loss"), { min: "0", max: "95", step: "0.5", placeholder: "—" }),
                numberField(f.risk, "take_profit", t("st_take_profit"), { min: "0", max: "1000", step: "1", placeholder: "—" }),
                numberField(f.risk, "trailing", t("st_trailing"), { min: "0", max: "95", step: "0.5", placeholder: "—" }),
                numberField(f.risk, "max_days", t("st_max_days"), { min: "0", max: "2520", step: "1", placeholder: "—" })]),
            hint(t("st_risk_hint"))]);
    }

    function costsBlock() {
        var f = state.form, c = f.costs;
        var presets = h("div", { class: "st-baskets" }, [h("span", { class: "hint", text: t("st_cost_presets") })].concat(Object.keys(state.catalog.cost_presets).map(function (k) {
            return h("button", { type: "button", class: "btn-secondary st-small", text: t("st_preset_" + k), onclick: function () { Object.assign(c, state.catalog.cost_presets[k]); remember(); renderForm(); } });
        })));
        return h("fieldset", { class: "st-block" }, [h("legend", { text: t("st_costs_h") }), presets,
            h("div", { class: "st-row st-wrap" }, [
                numberField(c, "commission", t("st_commission"), { min: "0", max: "5", step: "0.01" }),
                numberField(c, "min_fee", t("st_min_fee"), { min: "0", max: "100", step: "0.5" }),
                numberField(c, "fixed", t("st_fixed_fee"), { min: "0", max: "100", step: "0.5" }),
                numberField(c, "slippage", t("st_slippage"), { min: "0", max: "500", step: "1" }),
                numberField(c, "borrow", t("st_borrow"), { min: "0", max: "50", step: "0.25" }),
                numberField(c, "cash_rate", t("st_cash_rate"), { min: "-5", max: "20", step: "0.25" }),
                numberField(c, "financing_spread", t("st_fin_spread"), { min: "0", max: "20", step: "0.25" })]),
            h("div", { class: "st-row st-wrap" }, [
                h("label", { class: "st-field" }, [h("span", { text: t("st_exec_at") }), h("select", { class: "st-input", onchange: function (e) { f.execution.at = e.target.value; if (f.execution.at === "open" && f.execution.lag < 1) f.execution.lag = 1; remember(); renderForm(); } },
                    [["close", t("st_exec_close")], ["open", t("st_exec_open")]].map(function (o) { return h("option", { value: o[0], selected: f.execution.at === o[0], text: o[1] }); }))]),
                numberField(f.execution, "lag", t("st_exec_lag"), { min: f.execution.at === "open" ? "1" : "0", max: "5", step: "1" })]),
            hint(t("st_costs_hint"))]);
    }

    function robustnessBlock() {
        var f = state.form, r = f.robustness;
        var meta = tplMeta(f.template);
        var numeric = Object.keys(meta.params).filter(function (k) { return meta.params[k].type === "int" || meta.params[k].type === "float"; });
        function axis(key) {
            var a = r.grid[key];
            var p = meta.params[a.param];
            var pick = h("select", { class: "st-input", "aria-label": t("st_grid_param"), onchange: function (e) {
                a.param = e.target.value; var pm = meta.params[a.param];
                if (pm) { a.min = pm.min; a.max = pm.max; } remember(); renderForm();
            } }, [h("option", { value: "", text: t("st_grid_none") })].concat(numeric.map(function (k) { return h("option", { value: k, selected: k === a.param, text: t("st_p_" + k) }); })));
            return h("div", { class: "st-row st-wrap" }, [h("span", { class: "st-label", text: t("st_grid_" + key) }), pick,
                p ? numberField(a, "min", t("st_min"), { step: p.step }) : null, p ? numberField(a, "max", t("st_max"), { step: p.step }) : null,
                p ? numberField(a, "steps", t("st_steps"), { min: "2", max: "12", step: "1" }) : null]);
        }
        return h("fieldset", { class: "st-block" }, [h("legend", { text: t("st_robust_h") }),
            h("div", { class: "st-row st-wrap" }, [
                h("label", { class: "st-check" }, [h("input", { type: "checkbox", checked: r.random, onchange: function (e) { r.random = e.target.checked; remember(); } }), t("st_rob_random")]),
                h("label", { class: "st-check" }, [h("input", { type: "checkbox", checked: r.bootstrap, onchange: function (e) { r.bootstrap = e.target.checked; remember(); } }), t("st_rob_bootstrap")]),
                h("label", { class: "st-check" }, [h("input", { type: "checkbox", checked: !!r.factors, onchange: function (e) { r.factors = e.target.checked; remember(); } }), t("st_rob_factors")]),
                numeric.length && !f.rules ? h("label", { class: "st-check" }, [h("input", { type: "checkbox", checked: r.neighbourhood, onchange: function (e) { r.neighbourhood = e.target.checked; remember(); } }), t("st_rob_neighbourhood")]) : null]),
            numeric.length && !f.rules ? axis("x") : hint(t("st_grid_unavailable")), numeric.length && !f.rules && r.grid.x.param ? axis("y") : null,
            hint(t("st_robust_hint"))]);
    }

    // Fichier de réglages et bibliothèque d'abord ; puis la barre qui reste à l'écran : nom, lancer, arrêter, avancement (une ligne, VI10).
    function runBlock() {
        var specStatus = h("span", { class: "hint", role: "status", "aria-live": "polite" });
        var bar = h("progress", { class: "st-progress", max: "1", value: "0", hidden: true });
        var status = h("span", { class: "hint", role: "status", "aria-live": "polite" });
        var button = h("button", { type: "button", class: "btn", text: t("st_run"), onclick: function () {
            var f = state.form;
            if (!f.symbols.length) { status.textContent = t("st_need_symbol"); return; }
            var body = new FormData();
            body.append("spec", JSON.stringify(specOf(f)));
            if (state.pricesFile) body.append("prices_file", state.pricesFile, state.pricesFile.name);
            if (state.eventsFile) body.append("events_file", state.eventsFile, state.eventsFile.name);
            button.disabled = true; bar.hidden = false; bar.value = 0; status.textContent = t("st_starting");
            call("POST", "/api/strategies/run", body, true).then(function (job) { poll(job.id, bar, status, button); })
                .catch(function (e) { button.disabled = false; bar.hidden = true; status.textContent = t("st_failed", { e: e.message }); });
        } });
        var stop = h("button", { type: "button", class: "btn-secondary st-small", text: t("st_stop"), hidden: true, onclick: function () {
            stop.disabled = true; state.stopping = true; status.textContent = t("st_stopping");
            call("DELETE", "/api/strategies/jobs/" + stop.getAttribute("data-job")).catch(function () { stop.disabled = false; state.stopping = false; });
        } });
        button.stButton = stop;
        var name = h("input", { type: "text", class: "st-input st-grow", value: state.form.name, "aria-label": t("st_name"), onchange: function (e) { state.form.name = e.target.value; remember(); } });
        var exportBtn = h("button", { type: "button", class: "btn-secondary st-small", text: t("st_export_spec"), onclick: function () { download("strategie.json", JSON.stringify(specOf(state.form), null, 1), "application/json"); } });
        var importBtn = h("label", { class: "btn-secondary st-small st-file-btn" }, [t("st_import_spec"), h("input", { type: "file", accept: ".json", hidden: true, onchange: function (e) {
            var fl = e.target.files[0]; if (!fl) return;
            fl.text().then(function (txt) { loadSpec(JSON.parse(txt)); }).catch(function () { specStatus.textContent = t("st_bad_spec"); });
        } })]);
        els.form.appendChild(h("div", { class: "st-spec" }, [h("div", { class: "st-row" }, [exportBtn, importBtn, specStatus]), libraryBlock()]));
        els.form.appendChild(h("div", { class: "st-run st-run-bar" }, [h("label", { class: "st-run-name" }, [h("span", { class: "st-label", text: t("st_name") }), name]), button, stop, bar, status]));
    }

    // IM13 : bibliothèque de stratégies nommées. Enregistrer sous un nom déjà pris ajoute une version.
    function saveToLibrary(spec, runId, say) {
        var name = root.prompt(t("st_lib_name"), spec.name || "");
        if (!name) return;
        call("POST", "/api/strategies/library", { name: name, spec: spec, run_id: runId || null })
            .then(function (res) { return loadLibrary().then(function () { say(t(res.added ? "st_lib_saved" : "st_lib_same", { n: name, v: res.v })); }); })
            .catch(function (e) { say(t("st_failed", { e: e.message })); });
    }
    function loadLibrary() {
        return call("GET", "/api/strategies/library").then(function (list) { state.library = list; drawLibrary(); }).catch(function (e) { state.library = []; drawLibrary(e.message); });
    }
    function libraryBlock() {
        var status = h("span", { class: "hint", role: "status", "aria-live": "polite" });
        els.library = h("div", {});
        root.setTimeout(drawLibrary, 0);
        return h("details", { class: "st-more", open: state.libraryOpen ? "" : null, ontoggle: function (e) { state.libraryOpen = e.target.open; } }, [h("summary", { text: t("st_lib_h") }),
            h("div", { class: "st-row" }, [h("button", { type: "button", class: "btn-secondary st-small", text: t("st_lib_save"), onclick: function () {
                state.libraryOpen = true; saveToLibrary(specOf(state.form), null, function (m) { status.textContent = m; });
            } }), status]), hint(t("st_lib_hint")), els.library]);
    }
    function drawLibrary(error) {
        if (!els.library) return;
        clear(els.library);
        if (error) { els.library.appendChild(h("p", { class: "st-error", text: error })); return; }
        if (!state.library.length) { els.library.appendChild(hint(t("st_lib_empty"))); return; }
        els.library.appendChild(table(t("st_lib_h"), cells("th", [t("st_lib_col_name"), t("st_lib_col_version"), ""], 9), state.library.map(function (s) {
            var pick = h("select", { class: "st-input", "aria-label": t("st_lib_col_version") + " " + s.name }, s.versions.slice().reverse().map(function (v) {
                return h("option", { value: v.v, text: "v" + v.v + " · " + v.at.slice(0, 10) + (v.run_id ? " · " + t("st_lib_with_run") : "") });
            }));
            var runs = s.versions.filter(function (v) { return v.run_id && state.runs.some(function (x) { return x.id === v.run_id; }); }).slice(-3).map(function (v) { return v.run_id; });
            return h("tr", {}, [h("th", { scope: "row", text: s.name }), h("td", {}, [pick]), h("td", { class: "st-actions" }, [
                h("button", { type: "button", class: "btn-secondary st-small", text: t("st_lib_load"), onclick: function () {
                    call("GET", "/api/strategies/library/" + s.id + "?v=" + pick.value).then(function (x) { loadSpec(Object.assign({}, x.spec, { name: s.name })); });
                } }),
                runs.length > 1 ? h("button", { type: "button", class: "btn-secondary st-small", text: t("st_lib_compare", { n: runs.length }), onclick: function () { overlay(runs); } }) : null,
                h("button", { type: "button", class: "btn-secondary st-small", title: t("st_delete"), "aria-label": t("st_delete") + " " + s.name, text: "✕", onclick: function () {
                    if (root.confirm(t("st_lib_delete_confirm", { n: s.name, v: s.versions.length }))) call("DELETE", "/api/strategies/library/" + s.id).then(loadLibrary);
                } })])]);
        })));
    }
    // AF14 : études superposées sur leurs dates communes, calculées par le serveur.
    function overlay(ids) {
        call("GET", "/api/strategies/compare?ids=" + ids.map(encodeURIComponent).join(",")).then(function (o) { state.overlay = o; }, function (e) { state.overlay = { error: e.message }; })
            .then(function () { state.compare = ids.slice(); state.tab = "compare"; if (!state.result) return loadRun(ids[0], true); return renderResult(); })
            .then(function () { root.scrollTo({ top: els.result.offsetTop - 10, behavior: "smooth" }); });
    }

    function loadSpec(spec) {
        var f = Object.assign(defaultForm(), {
            name: spec.name || t("st_default_name"), symbols: spec.symbols || [], benchmark: spec.benchmark && spec.benchmark !== (spec.symbols || [])[0] ? spec.benchmark : "",
            start: spec.start, end: spec.end, oos: spec.oos_start || "", capital: spec.capital || 10000, template: spec.template || "custom", params: spec.params || {},
            weights: spec.weights || {}, events: spec.events || { source: "earnings", dates: "" }, rules: spec.rules || null, decision: spec.decision || "", rebalance: spec.rebalance || "",
            allow_yahoo: spec.allow_yahoo !== false, membership: spec.membership || [] });
        if (spec.costs) f.costs = Object.assign(f.costs, spec.costs);
        if (spec.execution) f.execution = Object.assign(f.execution, spec.execution);
        if (spec.risk) Object.keys(spec.risk).forEach(function (k) { if (spec.risk[k] !== null) f.risk[k] = spec.risk[k]; });
        if (spec.sizing) f.sizing = Object.assign({}, spec.sizing);
        if (spec.robustness) { f.robustness.random = spec.robustness.random !== false; f.robustness.bootstrap = spec.robustness.bootstrap !== false; f.robustness.neighbourhood = !!spec.robustness.neighbourhood; f.robustness.factors = !!spec.robustness.factors; if (spec.robustness.grid) f.robustness.grid = Object.assign(f.robustness.grid, spec.robustness.grid); }
        if (!tplMeta(f.template)) f.template = "custom";
        state.form = f; remember(); renderForm();
        root.scrollTo({ top: appEl.offsetTop, behavior: "smooth" });
    }

    function download(name, text, type) {
        var blob = new Blob(["﻿" + text], { type: type || "text/csv;charset=utf-8" });
        var a = h("a", { href: URL.createObjectURL(blob), download: name });
        doc.body.appendChild(a); a.click(); a.remove();
    }

    function poll(jobId, bar, status, button) {
        root.clearTimeout(state.timer);
        var stop = button.stButton;
        if (stop.getAttribute("data-job") !== jobId) { stop.setAttribute("data-job", jobId); stop.hidden = false; stop.disabled = false; state.stopping = false; }
        call("GET", "/api/strategies/jobs/" + jobId).then(function (job) {
            bar.value = job.fraction || 0;
            status.textContent = (state.stopping ? t("st_stopping") : (job.message || t("st_running"))) + " · " + Math.round(job.elapsed) + " s";
            if (job.partial && job.status === "running" && state.partialOf !== jobId) { state.partialOf = jobId; loadPartial(jobId); }
            if (job.status === "running") { state.timer = root.setTimeout(function () { poll(jobId, bar, status, button); }, 800); return; }
            button.disabled = false; bar.hidden = true; stop.hidden = true;
            if (job.status === "error") { if (state.result && state.result.partial) { state.result.partial = "stopped"; renderResult(); } status.textContent = t("st_failed", { e: job.error }); return; }
            status.textContent = t(job.reused ? "st_reused" : "st_done", { s: Math.round(job.elapsed) });
            return loadRun(job.run_id, !!(state.result && state.result.partial)).then(loadRuns);
        }).catch(function (e) { button.disabled = false; bar.hidden = true; stop.hidden = true; status.textContent = t("st_failed", { e: e.message }); });
    }

    function renderForm() {
        if (!state.catalog) return;
        if (!tplMeta(state.form.template)) state.form.template = "sma_cross";
        clear(els.form);
        els.form.appendChild(universeBlock());
        els.form.appendChild(galleryBlock());
        var more = h("details", { class: "st-more" }, [h("summary", { text: t("st_more_h") }), sizingBlock(), costsBlock(), robustnessBlock()]);
        more.open = true;
        els.form.appendChild(more);
        runBlock();
    }

    // ------------------------------------------------------------------ résultats
    // Code des résultats et moteur de graphiques : demandés une fois, à la première étude affichée.
    var view = null;
    function resultsCode() {
        if (!view) {
            view = KIT.load(appEl.getAttribute("data-results").split(" ")).then(function () {
                return root.PatrickStrategiesResults({ operandText: operandText, groupText: groupText, t: t, h: h, hint: hint, table: table, cells: cells, clear: clear, badge: badge,
                    call: call, state: state, els: els, RULE_KEYS: RULE_KEYS, saveToLibrary: saveToLibrary, overlay: overlay, loadSpec: loadSpec, download: download,
                    loadRun: loadRun, loadRuns: loadRuns });
            });
            view.catch(function () { view = null; });                 // un échec de chargement se retente à la prochaine ouverture
        }
        return view;
    }
    function renderResult() {
        els.result.hidden = !state.result;
        if (!state.result) return Promise.resolve();
        return resultsCode().then(function (v) { v.render(); }, function () {
            clear(els.resultBody).appendChild(h("p", { class: "st-error", role: "alert", text: (root.I18N || {}).results_code_failed || "" }));
        });
    }
    function loadRun(id, quiet) {
        if (!id) return Promise.resolve();
        resultsCode();                                                 // en même temps que l'étude, sans l'attendre
        return call("GET", "/api/strategies/runs/" + id).then(function (r) {
            state.result = r; state.runId = id;
            return renderResult().then(function () { if (!quiet) root.scrollTo({ top: els.result.offsetTop - 10, behavior: "smooth" }); });
        });
    }
    // RA7 : premiers résultats, avant les épreuves de robustesse. Une étude déjà finie répond 404 : le résultat complet arrive de toute façon.
    function loadPartial(jobId) {
        call("GET", "/api/strategies/jobs/" + jobId + "/partial").then(function (r) {
            if (state.partialOf !== jobId || (state.result && state.result.fingerprint === r.fingerprint && !state.result.partial)) return;
            state.result = r; state.runId = null;
            if (state.tab === "compare") state.tab = "perf";
            return renderResult().then(function () { root.scrollTo({ top: els.result.offsetTop - 10, behavior: "smooth" }); });
        }).catch(function () { /* étude déjà finie */ });
    }
    function loadRuns() {
        return call("GET", "/api/strategies/runs").then(function (list) { state.runs = list; renderHistory(); drawLibrary(); }).catch(function () { /* historique indisponible */ });
    }

    function renderHistory() {
        if (!els.history) return;
        clear(els.history);
        if (!state.runs.length) { els.history.appendChild(hint(t("st_no_runs"))); return; }
        var sel = h("select", { class: "st-input", "aria-label": t("st_history"), onchange: function (e) { if (e.target.value) loadRun(e.target.value); } },
            [h("option", { value: "", text: t("st_history_pick", { n: state.runs.length }) })].concat(state.runs.map(function (x) {
                return h("option", { value: x.id, selected: x.id === state.runId, text: (x.pinned ? "★ " : "") + x.name + " · " + x.created.slice(0, 10) + " · " + t("st_v_" + x.verdict) });
            })));
        els.history.appendChild(sel);
    }

    Promise.all([call("GET", "/api/strategies/catalog"), root.fetch("/api/asset-index").then(function (r) { return r.ok ? r.json() : []; }).catch(function () { return []; })])
        .then(function (res) {
            state.catalog = res[0]; state.assets = res[1] || [];
            renderForm(); loadLibrary();
            return loadRuns().then(function () { if (state.runs.length) return loadRun(state.runs[0].id, true); });
        }).catch(function (e) { clear(els.form).appendChild(h("p", { class: "st-error", text: e.message })); });
})(typeof window !== "undefined" ? window : globalThis);
