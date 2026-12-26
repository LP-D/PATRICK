/* Page /runs : panneau latéral (3 runs max, empilés sur toute la hauteur) et
   renommage par boîte de dialogue. No-op hors de /runs (garde sur #run-panel). */
(function () {
    "use strict";
    var panel = document.getElementById("run-panel");
    if (!panel) return;
    var MAX = 3;
    var body = document.getElementById("run-panel-body");
    var rows = {};
    document.querySelectorAll(".history-row").forEach(function (tr) { rows[tr.dataset.runId] = tr; });
    var selected = [];   // ids, du plus ancien au plus récent
    var cache = {};      // id -> HTML du fragment (rendu serveur, échappé)

    function render() {
        body.textContent = "";
        selected.forEach(function (id) {
            var section = document.createElement("section");
            section.className = "run-panel-section";
            section.dataset.runId = id;
            section.innerHTML = cache[id] || '<p class="hint">Chargement…</p>';
            body.appendChild(section);
        });
        panel.hidden = selected.length === 0;
        // le bandeau d'aide statistique explique le dernier run ouvert
        if (selected.length) {
            document.dispatchEvent(new CustomEvent("patrick:run-context", { detail: { runId: selected[selected.length - 1] } }));
        }
        document.body.classList.toggle("has-run-panel", selected.length > 0);
        Object.keys(rows).forEach(function (id) {
            rows[id].classList.toggle("is-selected", selected.indexOf(id) !== -1);
        });
    }

    function load(id) {
        if (cache[id]) return;
        fetch("/runs/" + encodeURIComponent(id) + "/panel")
            .then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); })
            .then(function (html) { cache[id] = html; render(); })
            .catch(function () { cache[id] = '<p class="hint">' + ((window.I18N || {}).js_summary_unavailable || "Summary unavailable.") + '</p>'; render(); });
    }

    function toggle(id) {
        var i = selected.indexOf(id);
        if (i !== -1) {
            selected.splice(i, 1);
        } else {
            selected.push(id);
            if (selected.length > MAX) selected.shift();
            load(id);
        }
        render();
    }

    function close() { selected = []; render(); }

    document.getElementById("run-panel-close").addEventListener("click", close);
    body.addEventListener("click", function (e) {
        var btn = e.target.closest("[data-rp-remove]");
        if (btn) toggle(btn.dataset.rpRemove);
    });
    document.addEventListener("keydown", function (e) {
        if (e.key === "Escape" && selected.length && !document.querySelector("dialog[open]")) close();
    });

    // une section (donc un tableau) par famille : ML, DL, RL
    document.querySelectorAll(".history-table tbody").forEach(function (tbody) {
        tbody.addEventListener("click", function (e) {
            var more = e.target.closest("[data-run-menu]");
            if (more) { openMenu(more); return; }
            if (e.target.closest("a, button, input, form, label")) return;
            var tr = e.target.closest(".history-row");
            if (tr) toggle(tr.dataset.runId);
        });
        tbody.addEventListener("keydown", function (e) {
            if ((e.key === "Enter" || e.key === " ") && e.target.classList.contains("history-row")) {
                e.preventDefault();
                toggle(e.target.dataset.runId);
            }
        });
    });

    /* PE6 : un seul menu d'actions pour toute la page (`#run-menu`), rempli pour la ligne d'où il s'ouvre ; `data-run-menu` dit ce que ce run
       permet. Flèches, Début, Fin et Échap au clavier ; il se ferme au clic ailleurs et au défilement. */
    var menu = document.getElementById("run-menu"), delForm = document.getElementById("run-delete-form"), opener = null;
    function items() { return Array.prototype.filter.call(menu.children, function (el) { return !el.hidden; }); }
    function closeMenu(focus) {
        if (!opener) return;
        var from = opener;
        opener = null;
        menu.hidden = true;
        from.setAttribute("aria-expanded", "false");
        if (focus) from.focus();
    }
    function openMenu(btn) {
        if (opener === btn) { closeMenu(true); return; }
        closeMenu(false);
        var row = btn.closest(".history-row"), id = row.dataset.runId, can = btn.dataset.runMenu.split(" "), rl = !!row.closest(".history-table-rl");
        Array.prototype.forEach.call(menu.children, function (el) { el.hidden = can.indexOf(el.dataset.act) === -1; });
        menu.setAttribute("aria-label", menu.dataset.label.replace("{r}", id));
        menu.querySelector("[data-act=open]").href = "/runs/" + encodeURIComponent(id) + "/analyse";
        delForm.action = "/runs/" + encodeURIComponent(id) + "/delete";
        delForm.setAttribute("data-confirm", rl ? (can.indexOf("open") === -1 ? delForm.dataset.textRlError : delForm.dataset.textRl) : delForm.dataset.textCls);
        opener = btn;
        btn.setAttribute("aria-expanded", "true");
        menu.hidden = false;
        var at = btn.getBoundingClientRect(), under = at.bottom + 4 + menu.offsetHeight <= window.innerHeight;
        menu.style.left = Math.max(8, Math.min(at.right - menu.offsetWidth, window.innerWidth - menu.offsetWidth - 8)) + "px";
        menu.style.top = Math.max(8, under ? at.bottom + 4 : at.top - 4 - menu.offsetHeight) + "px";
        items()[0].focus({ preventScroll: true });
    }
    menu.addEventListener("click", function (e) {
        var item = e.target.closest("[data-act]");
        if (!item || !opener) return;
        var row = opener.closest(".history-row"), act = item.dataset.act;
        closeMenu(act !== "open");
        if (act === "rename") openRename(row);
        if (act === "tags") openTags(row);
    });
    menu.addEventListener("keydown", function (e) {
        var list = items(), at = list.indexOf(document.activeElement), next = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: list.length - 1 }[e.key];
        if (next !== undefined) { e.preventDefault(); list[(next + list.length) % list.length].focus(); }
        if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeMenu(true); }
        if (e.key === "Tab") closeMenu(true);
    });
    document.addEventListener("click", function (e) { if (opener && !menu.contains(e.target) && !opener.contains(e.target)) closeMenu(false); });
    window.addEventListener("scroll", function () { closeMenu(false); }, true);

    // Renommer
    var dialog = document.getElementById("rename-dialog");
    var form = document.getElementById("rename-form");
    var input = document.getElementById("rename-input");
    function openRename(row) {
        form.action = "/runs/" + encodeURIComponent(row.dataset.runId) + "/rename";
        input.value = row.dataset.name || "";
        dialog.showModal();
        input.select();
    }
    document.getElementById("rename-cancel").addEventListener("click", function () { dialog.close(); });

    // IM27 : étiquettes d'un run
    var tagsDialog = document.getElementById("tags-dialog");
    function openTags(row) {
        document.getElementById("tags-form").action = "/runs/" + encodeURIComponent(row.dataset.runId) + "/tags";
        document.getElementById("tags-input").value = row.dataset.tags || "";
        tagsDialog.showModal();
    }

    // AF28 : replier et déplier un groupe
    document.querySelectorAll(".history-group-toggle").forEach(function (btn) {
        btn.addEventListener("click", function () {
            var open = btn.getAttribute("aria-expanded") !== "true";
            btn.setAttribute("aria-expanded", String(open));
            document.getElementById(btn.getAttribute("aria-controls")).hidden = !open;
        });
    });
})();

/* IM28 : recherches enregistrées ; AF29 : colonnes au choix. Tout est gardé dans ce navigateur (localStorage) ; sans stockage, rien ne casse.
   Présent même quand aucun run ne correspond aux filtres (le tableau, lui, est alors absent). */
(function () {
    "use strict";
    var tools = document.getElementById("history-tools");
    if (!tools) return;
    function read(key, fallback) { try { return JSON.parse(localStorage.getItem(key)) || fallback; } catch (e) { return fallback; } }
    function write(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* stockage plein ou refusé */ } }

    document.querySelectorAll("[data-close-dialog]").forEach(function (btn) {
        btn.addEventListener("click", function () { btn.closest("dialog").close(); });
    });

    // VI1 : le panneau des filtres se ferme par Échap ou un clic ailleurs, sans perdre ce qui est saisi
    var filters = document.getElementById("history-filter-panel");
    if (filters) {
        document.addEventListener("click", function (e) { if (filters.open && !filters.contains(e.target)) filters.open = false; });
        filters.addEventListener("keydown", function (e) {
            if (e.key === "Escape") { e.stopPropagation(); filters.open = false; filters.querySelector("summary").focus(); }
        });
    }

    // --- recherches : {nom, requête} ; la page (`page=`) n'en fait pas partie
    var KEY = "patrick.runs.searches", box = document.getElementById("history-saved"), dialog = document.getElementById("search-dialog");
    function current() {
        var q = new URLSearchParams(window.location.search);
        ["page", "compare"].forEach(function (k) { q.delete(k); });
        Array.from(q.keys()).forEach(function (k) { if (!q.get(k) || (k === "groupes" && q.get(k) === "0")) q.delete(k); });
        q.sort();
        return q.toString();
    }
    function draw() {
        var list = read(KEY, []), here = current();
        box.textContent = "";
        list.forEach(function (item, i) {
            var chip = document.createElement("span"), link = document.createElement("a"), drop = document.createElement("button");
            chip.className = "history-saved-item";
            link.href = "/runs" + (item.query ? "?" + item.query : "");
            link.textContent = item.name;
            if (item.query === here) link.setAttribute("aria-current", "page");
            drop.type = "button";
            drop.textContent = "×";
            drop.setAttribute("aria-label", tools.dataset.remove + " " + item.name);
            drop.addEventListener("click", function () { var l = read(KEY, []); l.splice(i, 1); write(KEY, l); draw(); save.focus(); });
            chip.append(link, drop);
            box.appendChild(chip);
        });
        box.hidden = !list.length;
    }
    var save = document.getElementById("save-search"), name = document.getElementById("search-name");
    save.hidden = !current();
    save.addEventListener("click", function () { name.value = ""; dialog.showModal(); });
    document.getElementById("search-form").addEventListener("submit", function () {
        var label = name.value.trim();
        if (!label) return;
        write(KEY, read(KEY, []).filter(function (s) { return s.name !== label; }).concat({ name: label, query: current() }));
        draw();
    });
    draw();

    // --- colonnes : une liste de colonnes masquées par type de tableau (ML et DL ensemble, RL à part)
    var details = document.getElementById("history-columns"), host = details.querySelector(".history-columns-list"), kinds = {};
    document.querySelectorAll(".history-table").forEach(function (table) {
        var kind = table.classList.contains("history-table-rl") ? "rl" : "cls";
        (kinds[kind] = kinds[kind] || []).push(table);
    });
    function columnKey(th) { return (th.className.match(/\bhc-(?!check|actions|name)[\w-]+/) || [])[0]; }
    function apply(kind) {
        var hidden = read("patrick.runs.columns." + kind, []);
        kinds[kind].forEach(function (table) {
            Array.prototype.forEach.call(table.tHead.rows[0].cells, function (th, i) {
                var off = hidden.indexOf(columnKey(th)) !== -1;
                th.hidden = off;
                table.querySelectorAll(".history-row").forEach(function (tr) { if (tr.cells[i]) tr.cells[i].hidden = off; });
            });
        });
    }
    Object.keys(kinds).forEach(function (kind) {
        var seen = {}, group = document.createElement("fieldset"), legend = document.createElement("legend");
        legend.textContent = kinds[kind].map(function (t) { return t.getAttribute("aria-label"); }).join(" · ");
        group.appendChild(legend);
        Array.prototype.forEach.call(kinds[kind][0].tHead.rows[0].cells, function (th) {
            var key = columnKey(th);
            if (!key) return;
            if (seen[key]) { seen[key].append(" / " + th.textContent.trim()); return; }        // deux colonnes liées (haut et bas) : une case
            var label = document.createElement("label"), input = document.createElement("input"), store = "patrick.runs.columns." + kind;
            input.type = "checkbox";
            input.checked = read(store, []).indexOf(key) === -1;
            input.addEventListener("change", function () {
                var hidden = read(store, []).filter(function (k) { return k !== key; });
                write(store, input.checked ? hidden : hidden.concat(key));
                apply(kind);
            });
            label.append(input, " " + th.textContent.trim());
            group.appendChild(label);
            seen[key] = label;
        });
        host.appendChild(group);
        apply(kind);
    });
    details.hidden = !Object.keys(kinds).length;
    tools.hidden = false;
})();

/* Comparaison de runs : un formulaire par famille (ML et DL ensemble, RL à part) ; son bouton s'active quand 2 à 4 cases qui lui sont
   rattachées (`form=`) sont cochées, et une 5e case est bloquée. (Ce code vivait dans app.js, que la page /runs ne charge pas : le
   bouton restait désactivé.) */
(function () {
    "use strict";
    var I18N = window.I18N || {};
    document.querySelectorAll("form.compare-run-actions").forEach(function (form) {
        var button = form.querySelector("button[type=submit]"), hint = form.querySelector(".hint");
        var boxes = Array.prototype.filter.call(document.querySelectorAll(".compare-run-checkbox"), function (box) { return box.form === form; });
        var idle = hint ? hint.textContent : "";
        function update() {
            var checked = boxes.filter(function (box) { return box.checked; }).length;
            if (button) button.disabled = checked < 2 || checked > 4;
            if (hint) hint.textContent = checked ? window.PatrickPlural(I18N.compare_runs_selection || "Selected: {count}.", { count: checked }).replace("{count}", checked) : idle;
            boxes.forEach(function (box) { box.disabled = !box.checked && checked >= 4; });
        }
        boxes.forEach(function (box) { box.addEventListener("change", update); });
        update();
    });
    /* `/runs?compare=<run_id>` (onglet « Comparer » de la page d'un run) : le run est déjà coché, il reste à choisir les autres. */
    var wanted = new URLSearchParams(window.location.search).get("compare");
    if (wanted) {
        var first = Array.prototype.find.call(document.querySelectorAll(".compare-run-checkbox"), function (box) { return box.value === wanted && !box.disabled; });
        if (first) {
            first.checked = true;
            first.dispatchEvent(new Event("change", {bubbles: true}));
            var row = first.closest("tr");
            if (row) { row.classList.add("is-picked"); row.scrollIntoView({block: "center"}); }
        }
    }
})();
