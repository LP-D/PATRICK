/* Page /simulate : ticket d'ordre avec aperçu serveur en direct + création de stratégie.
   Aucun calcul métier dans le navigateur : chaque modification du ticket appelle
   POST /api/fund/quote ; « Ouvrir la position » appelle POST /api/fund/strategies/{id}/orders
   avec la graine des frais et l'identifiant de position de l'aperçu (le montant
   affiché est celui qui est enregistré). Tout le texte dynamique passe par
   textContent : noms et motifs viennent de la base ou de Yahoo. */
(function () {
    "use strict";

    var I18N = window.I18N || {};
    function tr(key, fallback, params) {
        var s = I18N[key] || fallback || key;
        return params ? window.PatrickPlural(s, params).replace(/\{(\w+)\}/g, function (m, k) { return params[k] !== undefined ? params[k] : m; }) : s;
    }
    var flash = document.getElementById("fund-flash");
    function say(text, kind) {
        if (!flash) return;
        flash.textContent = text;
        flash.className = "banner " + (kind === "error" ? "banner-error" : "banner-info");
        if (kind !== "error" && window.patrickMotion) window.patrickMotion.success(flash);    // pulsation de réussite
        flash.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
    async function call(url, method, body, signal) {
        var res = await fetch(url, {
            method: method || "POST",
            signal: signal,
            headers: { "Content-Type": "application/json" },
            body: body === undefined ? undefined : JSON.stringify(body),
        });
        var data = {};
        try { data = await res.json(); } catch (e) { data = {}; }
        if (!res.ok) {
            var err = new Error(typeof data.detail === "string" ? data.detail : "HTTP " + res.status);
            err.blocking = data.detail && data.detail.blocking ? data.detail.blocking : null;
            throw err;
        }
        return data;
    }
    function num(v, digits) {
        if (v === null || v === undefined) return "—";
        return Number(v).toLocaleString("fr-FR", { minimumFractionDigits: digits, maximumFractionDigits: digits });
    }
    function money(v) { return num(v, 2) + " €"; }

    /* ---- dialogs ---- */
    document.querySelectorAll("[data-open-dialog]").forEach(function (btn) {
        btn.addEventListener("click", function () {
            var d = document.getElementById(btn.getAttribute("data-open-dialog"));
            if (d && d.showModal) d.showModal();
        });
    });
    document.querySelectorAll("[data-close-dialog]").forEach(function (btn) {
        btn.addEventListener("click", function () { var d = btn.closest("dialog"); if (d) d.close(); });
    });

    /* ---- nouvelle stratégie ---- */
    var newForm = document.getElementById("new-strategy-form");
    if (newForm) {
        newForm.addEventListener("submit", async function (ev) {
            ev.preventDefault();
            var send = newForm.querySelector('button[type="submit"]');
            if (send.disabled) return;          // double clic : la première requête est déjà partie
            send.disabled = true;
            var fd = new FormData(newForm);
            try {
                var res = await call("/api/fund/strategies", "POST", {
                    name: fd.get("name"), wrapper: fd.get("wrapper"),
                    initial_capital: fd.get("initial_capital"), opened_on: fd.get("opened_on"),
                });
                window.location.href = "/simulate?strategy=" + encodeURIComponent(res.strategy_id);
            } catch (e) {
                var d = newForm.closest("dialog");
                if (d) d.close();
                send.disabled = false;
                say(e.message, "error");
            }
        });
    }

    /* ---- ticket ---- */
    var form = document.getElementById("ticket-form");
    if (!form) return;
    var futures = JSON.parse(document.getElementById("futures-data").textContent || "[]");
    var cfdClasses = JSON.parse(document.getElementById("cfd-classes").textContent || "{}");
    var tickerBank = JSON.parse(document.getElementById("ticker-bank").textContent || "{}");
    var symbolPick = document.getElementById("f-symbol-pick");
    var symbolManual = document.getElementById("f-symbol-manual");
    var box = document.getElementById("ticket-preview-body");
    var updating = document.getElementById("ticket-preview-status");
    var submit = document.getElementById("ticket-submit");
    var rootSel = document.getElementById("f-root");
    var contractSel = document.getElementById("f-contract");
    var levInput = document.getElementById("f-leverage");
    var levHint = document.getElementById("f-leverage-hint");
    var symbolList = document.getElementById("f-symbol-list");
    var lastQuote = null;           // aperçu de la saisie ACTUELLE (null dès qu'elle change) : seul lui autorise l'envoi
    var quotedKey = null;           // saisie dont l'aperçu est affiché, demandé ou en attente (null après une erreur : à redemander)
    var sendKey = window.patrickSendKey();                   // CO4 : un nouvel essai du même ordre porte la même clé
    var sending = false;            // un ordre est parti : pas de second envoi avant la réponse
    var timer = null, seq = 0, quoteAbort = null;
    var searchTimer = null, searchSeq = 0, searchAbort = null;
    var ticketPosition = null;      // identifiant de position de l'aperçu : garde les frais estimés stables entre deux rafraîchissements

    function kind() { return form.querySelector('input[name="instrument_kind"]:checked').value; }
    function option(sel, label, value) {
        var o = document.createElement("option");
        o.value = value;
        o.textContent = label;
        sel.appendChild(o);
    }
    function fillContracts() {
        contractSel.textContent = "";
        var f = futures.filter(function (x) { return x.root === rootSel.value; })[0];
        (f ? f.contracts : []).forEach(function (c) { option(contractSel, c.label + " (" + c.expiry + ")", c.year + "-" + c.month); });
    }
    function fillRoots() {
        rootSel.textContent = "";
        futures.forEach(function (f) { option(rootSel, tr("inst_kind_future", "Future") + " · " + f.name, f.root); });
        fillContracts();
    }
    /* Ticker : liste groupée (banque de tickers du type d'instrument) ou « Autre ticker Yahoo » = saisie libre. */
    function symbolValue() {
        return symbolPick.value === "__other__" ? form.symbol.value.trim() : symbolPick.value;
    }
    function syncTicker(focus) {
        var other = symbolPick.value === "__other__";
        symbolManual.hidden = !other;
        form.symbol.disabled = !other;
        if (other && focus) form.symbol.focus();
    }
    // Nom du ticker dans la liste : le nom seul pour une action ou un ETF, le genre d'abord pour un CFD (« CFD · Apple »).
    function instrumentLabel(symbol) {
        var PN = window.PatrickNames;
        if (!PN) return symbol;
        return kind() === "cfd" ? tr("inst_kind_cfd", "CFD") + " · " + PN.name(symbol) : PN.name(symbol);
    }
    function fillTickers() {
        var keep = symbolPick.value, otherOption = symbolPick.querySelector('option[value="__other__"]');
        symbolPick.querySelectorAll("optgroup").forEach(function (g) { g.remove(); });
        (tickerBank[kind()] || []).forEach(function (group) {
            var og = document.createElement("optgroup");
            og.label = group.group;
            group.items.forEach(function (it) { option(og, instrumentLabel(it[0]), it[0]); });
            symbolPick.insertBefore(og, otherOption);
        });
        symbolPick.value = keep;
        if (symbolPick.value !== keep) symbolPick.value = "";       // ce ticker n'est pas proposé pour ce type
        syncTicker(false);
    }
    function applyKind() {
        var k = kind();
        fillTickers();
        form.querySelectorAll("[data-kinds]").forEach(function (el) {
            el.hidden = el.getAttribute("data-kinds").split(" ").indexOf(k) === -1;
        });
        var cash = k === "equity" || k === "etf";
        var short = form.querySelector('input[name="side"][value="short"]');
        short.disabled = cash;
        short.parentElement.title = cash ? tr("fund_side_short_blocked") : "";
        if (cash) form.querySelector('input[name="side"][value="long"]').checked = true;
    }
    function applyStrategy() {
        var opt = form.strategy_id.options[form.strategy_id.selectedIndex];
        form.date.min = opt ? opt.getAttribute("data-opened") : "";
    }
    function present(v) { return v !== null && v !== undefined && String(v).trim() !== ""; }

    /* Requête du ticket, ou null tant qu'il manque l'identification de l'instrument. */
    function request() {
        var fd = new FormData(form), k = kind();
        var req = { strategy_id: fd.get("strategy_id"), action: "open", instrument_kind: k, side: fd.get("side"),
                    date: fd.get("date") || undefined, fees_mode: fd.get("fees_mode"), spec: {} };
        if (k === "future") {
            if (!present(fd.get("root")) || !present(fd.get("contract"))) return null;
            var ym = String(fd.get("contract")).split("-");
            req.spec.root = fd.get("root");
            req.spec.year = Number(ym[0]);
            req.spec.month = Number(ym[1]);
            req.quantity = fd.get("contracts");
        } else {
            if (!present(symbolValue())) return null;
            req.symbol = symbolValue();
        }
        if (k === "equity" || k === "etf") {
            req.quantity = fd.get("quantity");
            req.amount = fd.get("amount");
        }
        if (k === "cfd") {
            req.quantity = fd.get("units");
            req.spec.leverage = fd.get("leverage");
        }
        if (k === "future" || k === "cfd") {
            req.spec.stop = fd.get("stop");
            req.spec.target = fd.get("target");
        }
        // IM3 : la perte acceptée fixe la taille quand aucune quantité (ni montant) n'est saisie
        if (present(fd.get("max_loss"))) req.max_loss = fd.get("max_loss");
        if ((k === "equity" || k === "etf") && present(fd.get("loss_stop"))) req.loss_stop = fd.get("loss_stop");
        if (ticketPosition) req.position_id = ticketPosition;
        if (fd.get("manual_price") && present(fd.get("price"))) req.price = fd.get("price");
        if (req.fees_mode === "manual") req.fees = fd.get("fees");
        return req;
    }

    function row(list, label, value) {
        var dt = document.createElement("dt"), dd = document.createElement("dd");
        dt.textContent = label;
        dd.textContent = value;
        dd.className = "pk-mono";
        list.appendChild(dt);
        list.appendChild(dd);
    }
    function messages(cls, title, items) {
        if (!items || !items.length) return;
        var div = document.createElement("div"), strong = document.createElement("strong"), ul = document.createElement("ul");
        div.className = "banner " + cls;
        strong.textContent = title;
        items.forEach(function (m) { var li = document.createElement("li"); li.textContent = m; ul.appendChild(li); });
        div.appendChild(strong);
        div.appendChild(ul);
        box.appendChild(div);
    }
    function setUpdating(on) {
        var text = on ? tr("fund_pv_updating") : "";
        if (updating.textContent !== text) updating.textContent = text;     // écrit une seule fois : annoncé une seule fois
        box.classList.toggle("ra-busy", on);
        box.setAttribute("aria-busy", on ? "true" : "false");
    }
    function syncSubmit() { submit.disabled = sending || !lastQuote || !lastQuote.ok; }
    /* Date insécable : la colonne est étroite, « 2026-12- / 23 » ne se lit pas. */
    function solid(day) { return day.replace(/-/g, "\u2011"); }
    /* « 2026-01-16 · aujourd'hui · relevé à 14:05 » : l'heure (locale) n'est donnée que pour le cours du jour, qui bouge encore. */
    function quoteDate(p) {
        var parts = [solid(p.quote_day), p.quote_age_days > 0 ? tr("fund_pv_quote_age", "", { n: p.quote_age_days }) : tr("fund_pv_quote_today")];
        if (p.quote_read_at) {
            parts.push(tr("fund_pv_quote_read", "", { h: new Date(p.quote_read_at).toLocaleTimeString(document.documentElement.lang || "fr",
                { hour: "2-digit", minute: "2-digit" }) }));
        }
        return parts.join(" · ");
    }
    function renderEmpty() {
        lastQuote = null;
        setUpdating(false);
        box.textContent = "";
        var p = document.createElement("p");
        p.className = "hint";
        p.textContent = tr("fund_preview_empty");
        box.appendChild(p);
        syncSubmit();
    }
    var RULE_NAMES = {          // AM1 : codes de fund/rules.py et fund/engine.py
        date: "fund_rule_name_date", quantity: "fund_rule_name_quantity", price: "fund_rule_name_price", short_cash: "fund_rule_name_short_cash",
        pea: "fund_rule_name_pea", leverage: "fund_rule_name_leverage", funds: "fund_rule_name_funds", oversell: "fund_rule_name_oversell",
        position: "fund_rule_name_position", before_opening: "fund_rule_name_before_opening", after_end: "fund_rule_name_after_end",
    };
    function renderPreview(q) {
        lastQuote = q;
        setUpdating(false);
        box.textContent = "";
        var p = q.preview;
        if (p) {
            var dl = document.createElement("dl");
            dl.className = "fund-preview-list";
            row(dl, tr("fund_pv_day"), solid(p.exec_day) + (p.provisional ? " · " + tr("fund_pv_provisional") : ""));
            row(dl, tr("fund_pv_price"), p.price === null ? "—" :
                num(p.price, 4) + " " + p.currency + (p.price_source === "manual" ? " (" + tr("fund_pv_manual") + ")" : ""));
            if (p.quote_day) row(dl, tr("fund_pv_quote_day"), quoteDate(p));
            if (p.currency !== "EUR") row(dl, tr("fund_pv_fx"), num(p.fx_rate, 5));
            row(dl, tr("fund_pv_quantity"), num(p.quantity, 4));
            if (p.notional_local !== null) {
                row(dl, tr("fund_pv_notional"), num(p.notional_local, 2) + " " + p.currency +
                    (p.currency !== "EUR" ? " ≈ " + money(p.notional_base) : ""));
            }
            if (p.margin_required !== null) row(dl, tr("fund_pv_margin"), money(p.margin_required));
            row(dl, tr("fund_pv_fees"), money(p.fees.total));
            if (p.planned_loss !== null && p.planned_loss !== undefined) row(dl, tr("fund_pv_planned_loss"), money(p.planned_loss));
            row(dl, tr("fund_pv_cash_after"), money(p.cash_after));
            row(dl, tr("fund_pv_power_after"), money(p.buying_power_after));
            box.appendChild(dl);
            if (p.allocation) renderAllocation(p.allocation);
            ticketPosition = p.position_id;
            if (p.fees.source === "estimated") {
                var detail = document.createElement("p");
                detail.className = "hint";
                detail.textContent = tr("fund_pv_fees_detail", "", { c: money(p.fees.commission), s: money(p.fees.spread), x: money(p.fees.fx) });
                box.appendChild(detail);
                if (p.fees.impact) detail.textContent += " · " + tr("fund_pv_impact", "", { i: money(p.fees.impact) });
            }
            if (p.leverage_cap) {
                levInput.max = p.leverage_cap;
                levHint.textContent = tr("fund_leverage_cap", "", { cap: p.leverage_cap }) +
                    (cfdClasses[p.underlying_class] ? " · " + cfdClasses[p.underlying_class] : "");
            }
        }
        // AM1 : le nom de la règle devant chaque refus, puis la quantité qu'elle laisserait passer
        messages("banner-error", tr("fund_blocking_title"), q.details && q.details.length ?
            q.details.map(function (d) { return tr(RULE_NAMES[d.rule]) + " : " + d.message; }) : q.blocking);
        if (q.max_quantity !== null && q.max_quantity !== undefined) renderMaxQuantity(q.max_quantity);
        messages("banner-warning", tr("fund_warnings_title"), q.warnings);
        syncSubmit();
    }
    /* AF1 : deux barres, la répartition d'aujourd'hui sans l'ordre puis avec ; la légende donne les mêmes parts en chiffres. */
    var ALLOC_SHOWN = 5;
    function renderAllocation(a) {
        function shares(items) {
            var total = items.reduce(function (s, x) { return s + Math.max(0, x.value); }, 0), out = {};
            items.forEach(function (x) { out[x.symbol || ""] = total > 0 ? Math.max(0, x.value) / total : 0; });
            return out;
        }
        var before = shares(a.before), after = shares(a.after);
        var names = Object.keys(after).filter(function (s) { return s; }).sort(function (x, y) { return after[y] - after[x]; });
        var top = names.slice(0, ALLOC_SHOWN), rest = names.slice(ALLOC_SHOWN);
        function sum(list, from) { return list.reduce(function (s, n) { return s + (from[n] || 0); }, 0); }
        var parts = top.map(function (s, i) {
            return { label: window.PatrickNames ? window.PatrickNames.name(s) : s, tone: "alloc-" + i, b: before[s] || 0, a: after[s] };
        });
        if (rest.length) parts.push({ label: tr("fund_alloc_others", "", { n: rest.length }), tone: "alloc-other", b: sum(rest, before), a: sum(rest, after) });
        parts.push({ label: tr("fund_alloc_cash"), tone: "alloc-cash", b: before[""] || 0, a: after[""] || 0 });
        function pct(v) { return num(100 * v, 1) + " %"; }
        var wrap = document.createElement("div");
        wrap.className = "fund-alloc";
        [["fund_alloc_before", "b"], ["fund_alloc_after", "a"]].forEach(function (side) {
            var label = document.createElement("span"), bar = document.createElement("div");
            label.textContent = tr(side[0]);
            bar.className = "fund-alloc-bar";
            bar.setAttribute("aria-hidden", "true");
            parts.forEach(function (p) {
                if (p[side[1]] < 0.0005) return;
                var seg = document.createElement("span");
                seg.className = p.tone;
                seg.style.width = 100 * p[side[1]] + "%";
                bar.appendChild(seg);
            });
            wrap.appendChild(label);
            wrap.appendChild(bar);
        });
        var list = document.createElement("ul");
        list.className = "fund-alloc-legend";
        parts.forEach(function (p) {
            var li = document.createElement("li"), dot = document.createElement("i");
            dot.className = p.tone;
            li.appendChild(dot);
            var text = document.createElement("span");
            text.textContent = p.label + " : " + pct(p.b) + " → " + pct(p.a);
            li.appendChild(text);
            list.appendChild(li);
        });
        box.appendChild(wrap);
        box.appendChild(list);
    }
    function renderMaxQuantity(quantity) {
        var p = document.createElement("p");
        p.className = "hint";
        p.textContent = quantity > 0 ? tr("fund_max_quantity", "", { q: num(quantity, quantity % 1 ? 4 : 0) }) + " " : tr("fund_max_quantity_none");
        if (quantity > 0) {
            var btn = document.createElement("button");
            btn.type = "button";
            btn.className = "btn-secondary";
            btn.textContent = tr("fund_max_quantity_use");
            btn.addEventListener("click", function () { useQuantity(quantity); });
            p.appendChild(btn);
        }
        box.appendChild(p);
    }
    /* Remplit le champ de taille du type d'instrument choisi, comme si la personne l'avait tapé. */
    function useQuantity(quantity) {
        var k = kind(), field = k === "future" ? form.contracts : k === "cfd" ? form.units : form.quantity;
        field.value = String(quantity);
        if (field === form.quantity) form.amount.value = "";
        schedule();
        field.focus();
    }
    function renderError(message) {
        renderPreview({ ok: false, blocking: [message], warnings: [], preview: null });
    }

    /* Aperçu en vol ou en attente : périmé. Le compteur d'abord : une réponse déjà arrivée échappe à l'annulation, pas à lui. */
    function dropQuote() {
        seq++;
        window.clearTimeout(timer);
        if (quoteAbort) quoteAbort.abort();
        quoteAbort = null;
    }
    async function refresh(req) {
        var mine = seq;
        quoteAbort = new AbortController();
        try {
            var q = await call("/api/fund/quote", "POST", req, quoteAbort.signal);
            if (mine === seq) renderPreview(q);
        } catch (e) {
            if (mine !== seq) return;           // annulée par une frappe : pas une erreur
            quotedKey = null;
            renderError(e.message);
        }
    }
    /* L'identifiant de position vient de l'aperçu lui-même : il ne fait pas partie de la saisie. */
    function inputKey(req) { return req && JSON.stringify(Object.assign({}, req, { position_id: undefined })); }
    /* Toute modification du ticket passe ici. Saisie inchangée (« change » émis en quittant un champ, juste avant le clic sur le bouton) :
       l'aperçu reste bon, on n'y touche pas. */
    function schedule() {
        var req = request(), key = inputKey(req);
        if (key && key === quotedKey) return;
        dropQuote();
        quotedKey = key;
        lastQuote = null;
        syncSubmit();
        if (!req) { renderEmpty(); return; }
        saveDraft();
        setUpdating(true);
        timer = window.setTimeout(function () { refresh(req); }, 300);
    }

    /* ---- brouillon (IM1) : le dernier ticket non envoyé reste dans ce navigateur, et nulle part ailleurs ---- */
    var DRAFT_KEY = "patrick-ticket-draft", draftBox = document.getElementById("ticket-draft");
    var DRAFT_FIELDS = ["strategy_id", "instrument_kind", "side", "root", "contract", "quantity", "amount", "contracts", "units", "leverage", "stop", "target",
                        "max_loss", "loss_stop", "date", "manual_price", "price", "limit_price", "expires_on", "fees_mode", "fees"];
    function readDraft() {
        try { return JSON.parse(window.localStorage.getItem(DRAFT_KEY)); } catch (e) { return null; }
    }
    function saveDraft() {
        var fd = new FormData(form), values = { symbol: symbolValue(), saved_on: form.getAttribute("data-today") };
        DRAFT_FIELDS.forEach(function (name) { if (present(fd.get(name))) values[name] = fd.get(name); });
        try { window.localStorage.setItem(DRAFT_KEY, JSON.stringify(values)); } catch (e) { /* stockage refusé : pas de brouillon */ }
        if (draftBox) draftBox.hidden = true;
    }
    function dropDraft() {
        try { window.localStorage.removeItem(DRAFT_KEY); } catch (e) { /* rien à effacer */ }
        if (draftBox) draftBox.hidden = true;
    }
    function check(name, value) {
        form.querySelectorAll('input[name="' + name + '"]').forEach(function (el) { el.checked = el.value === value; });
    }
    /* Remplit le ticket (brouillon ou ordre recopié), puis demande l'aperçu : rien n'est envoyé. */
    function fillForm(v) {
        if (v.instrument_kind) check("instrument_kind", v.instrument_kind);
        applyKind();
        if (v.side) check("side", v.side);
        if (Array.prototype.some.call(form.strategy_id.options, function (o) { return o.value === v.strategy_id; })) form.strategy_id.value = v.strategy_id;
        applyStrategy();
        if (v.root) { rootSel.value = v.root; fillContracts(); }
        if (v.contract && Array.prototype.some.call(contractSel.options, function (o) { return o.value === v.contract; })) contractSel.value = v.contract;
        if (v.symbol) {
            symbolPick.value = v.symbol;
            if (symbolPick.value !== v.symbol) { symbolPick.value = "__other__"; form.symbol.value = v.symbol; }
            syncTicker(false);
        }
        ["quantity", "amount", "contracts", "units", "leverage", "stop", "target", "max_loss", "loss_stop", "limit_price", "expires_on"].forEach(function (name) {
            if (form[name]) form[name].value = present(v[name]) ? v[name] : "";
        });
        // un brouillon « du jour » reprend à la date du jour ; une date passée choisie exprès est gardée
        form.date.value = v.date && v.date !== v.saved_on ? v.date : form.getAttribute("data-today");
        document.getElementById("f-manual-price").checked = !!v.manual_price;
        form.price.disabled = !v.manual_price;
        form.price.value = present(v.price) ? v.price : "";
        if (v.fees_mode) check("fees_mode", v.fees_mode);
        form.fees.disabled = v.fees_mode !== "manual";
        form.fees.value = present(v.fees) ? v.fees : "";
        schedule();
    }
    function offerDraft() {
        var prefill = document.getElementById("ticket-prefill"), draft = readDraft();
        if (!draftBox) return;
        var text = document.getElementById("ticket-draft-text"), use = document.getElementById("ticket-draft-use"), drop = document.getElementById("ticket-draft-drop");
        if (prefill) {
            var copy = JSON.parse(prefill.textContent);
            fillForm(copy);
            text.textContent = tr("fund_copy_note", "", { d: copy.copied_from });
            use.hidden = drop.hidden = true;
            draftBox.hidden = false;
            return;
        }
        if (!draft || !(draft.symbol || draft.root)) return;
        text.textContent = tr("fund_draft_found", "", { d: draft.saved_on, what: draft.symbol ? instrumentLabel(draft.symbol) : draft.root });
        use.addEventListener("click", function () { fillForm(draft); draftBox.hidden = true; });
        drop.addEventListener("click", dropDraft);
        draftBox.hidden = false;
    }

    /* Suggestions de tickers (Yahoo) pendant la saisie : seule la réponse à la dernière frappe compte ; en erreur, la liste reste telle quelle. */
    function suggest() {
        var mine = ++searchSeq, q = form.symbol.value.trim();
        window.clearTimeout(searchTimer);
        if (searchAbort) searchAbort.abort();
        searchAbort = null;
        if (q.length < 2) { symbolList.textContent = ""; return; }
        searchTimer = window.setTimeout(async function () {
            searchAbort = new AbortController();
            try {
                var res = await fetch("/api/fund/instruments/search?q=" + encodeURIComponent(q) + "&kind=" + kind(), { signal: searchAbort.signal });
                if (!res.ok) return;
                var data = await res.json();
                if (mine !== searchSeq) return;
                symbolList.textContent = "";
                (data.results || []).forEach(function (r) {
                    var o = document.createElement("option");
                    o.value = r.symbol;
                    o.label = r.name + (r.exchange ? " · " + r.exchange : "");
                    symbolList.appendChild(o);
                });
            } catch (e) { /* suggestions facultatives (réseau coupé ou recherche annulée) */ }
        }, 250);
    }
    form.symbol.addEventListener("input", suggest);

    form.addEventListener("input", schedule);
    form.addEventListener("change", function (ev) {
        if (ev.target.id === "f-symbol-pick") syncTicker(true);
        if (ev.target.name === "instrument_kind") {
            applyKind();
            symbolList.textContent = "";        // suggestions de l'ancien type
            suggest();
        }
        if (ev.target.name === "root") fillContracts();
        if (ev.target.name === "strategy_id") applyStrategy();
        if (ev.target.id === "f-manual-price") form.price.disabled = !ev.target.checked;
        if (ev.target.name === "fees_mode") form.fees.disabled = form.fees_mode.value !== "manual";
        schedule();
    });
    form.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        if (sending || !lastQuote || !lastQuote.ok) return;
        var req = request(), p = lastQuote.preview;
        if (!req) return;
        req.position_id = p.position_id;
        if (p.fees.source === "estimated") req.fee_seed = p.fees.seed;
        if (req.max_loss && !present(req.quantity) && !present(req.amount)) req.quantity = p.quantity;      // la taille affichée est celle envoyée
        // A12 : prix limite renseigné -> ordre en attente, de la quantité de l'aperçu (un montant y est déjà converti)
        var limit = form.limit_price ? form.limit_price.value : "";
        if (present(limit)) {
            req.limit_price = limit;
            req.quantity = p.quantity;
            if (form.expires_on && present(form.expires_on.value)) req.expires_on = form.expires_on.value;
            delete req.price;
        }
        req.request_id = sendKey.of(req);
        sending = true;
        syncSubmit();
        try {
            await call("/api/fund/strategies/" + encodeURIComponent(req.strategy_id) + "/orders", "POST", req);
            dropDraft();
            window.location.href = "/simulate?strategy=" + encodeURIComponent(req.strategy_id) + "&placed=1";
        } catch (e) {
            say((e.blocking || [e.message]).join(" · "), "error");
            sending = false;
            syncSubmit();                       // la saisie a pu changer pendant l'envoi : seul son propre aperçu rouvre le bouton
        }
    });
    // Retour arrière du navigateur après un ordre : la page revient telle qu'à l'envoi, on repart d'un ticket sans aperçu.
    window.addEventListener("pageshow", function (ev) {
        if (!ev.persisted) return;
        dropQuote();
        sending = false;
        quotedKey = ticketPosition = null;
        sendKey.forget();
        renderEmpty();
    });

    fillRoots();
    applyKind();
    applyStrategy();
    renderEmpty();
    offerDraft();
})();
