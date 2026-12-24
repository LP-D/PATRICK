/* Carte « file d'attente » (`_machine_card.html`), identique sur /ml, /dl et /rl : une seule machine, une seule file.

   Elle lit `/api/run-state` (le run actif + la file) : la file (repliable, réordonnable au glisser-déposer, retrait d'un run ou de toute
   la file) s'affiche dans la carte ; le run actif, lui, est montré par le cadre « Avancement » de chaque page, dont les boutons pause /
   arrêt (`_run_controls.html`) sont pilotés ici. Les pages qui suivent le détail d'un run (app.js pour ML et DL, rl.js) s'abonnent avec
   `PatrickMachine.subscribe(function (state) {...})` ({ active, queue } ; rappelé tout de suite si un état est déjà connu) au lieu de
   relire l'état elles-mêmes ; `PatrickMachine.onAction(fn)` signale qu'un contrôle (pause, reprise, arrêt) vient d'être appliqué. */
(function () {
    "use strict";
    var card = document.getElementById("machine-card");
    if (!card) return;

    var I18N = window.I18N || {};
    function tr(key, fallback) { return I18N[key] || fallback || key; }
    function fmtStr(str, params) {
        return window.PatrickPlural(str, params).replace(/\{(\w+)\}/g, function (m, k) { return params[k] !== undefined ? params[k] : m; });
    }
    function $(id) { return document.getElementById(id); }

    var POLL_MS = 4000;
    var QUEUE_OPEN_KEY = "patrick.queueOpen";

    var idle = $("machine-idle");
    var runControls = $("run-controls");
    var pauseBtn = $("pause-run-btn");
    var stopBtn = $("stop-run-btn");
    var controlError = $("run-control-error");
    var queuePanel = $("queue-panel");
    var queueSummary = $("queue-summary");
    var queueList = $("queue-list");
    var queueToggle = $("queue-toggle");
    var clearQueueBtn = $("clear-queue-btn");
    var etaBadge = $("machine-eta");

    var state = { active: null, queue: [] };
    var activeJobId = null;
    var stopping = null;         // RA27 : { id, since } de l'arrêt demandé, jusqu'à ce que le serveur montre que le run ne tourne plus
    var STOP_SLOW_MS = 20000;
    var queueSignature = null;   // ne reconstruire la liste que si elle a changé : un poll toutes les 4 s qui la vide perdait défilement et focus
    var queueDragging = null;    // <li> en cours de glisser-déposer
    var queuePendingFocus = null;
    var pollTimer = null;

    var subscribers = [];
    var actionListeners = [];
    var received = false;
    // VI29 (25/11) : l'onglet du navigateur montre l'avancement du run en cours (« 45 % · EURUSD=X »), lisible depuis un autre onglet ;
    // le titre d'origine revient quand rien ne tourne.
    var baseTitle = document.title;
    function liveTitle(active) {
        var p = active && active.progress;
        // même pourcentage que la jauge « Avancement » (tiré du temps restant estimé, `run_manager.progress_percent`)
        var pct = active && Number.isFinite(active.progress_pct) ? active.progress_pct : (p && p.total > 0 ? 100 * p.done / p.total : null);
        if (active && active.status === "running" && pct !== null) {
            document.title = Math.floor(pct) + " % · " + (active.target || active.name || "run") + " — " + baseTitle;
        } else if (active && active.status === "paused") {
            document.title = "⏸ " + (active.target || active.name || "run") + " — " + baseTitle;
        } else {
            document.title = baseTitle;
        }
    }
    function publish() {
        liveTitle(state.active);
        subscribers.forEach(function (fn) { fn(state); });
    }

    // --- contrôles du run en cours (cadre « Avancement ») ---

    function renderControls(active) {
        activeJobId = active ? active.id : null;
        if (stopping && stopping.id !== activeJobId) stopping = null;                  // vérifié : ce run n'est plus actif
        else if (stopping && stopping.confirmed && Date.now() - stopping.since > STOP_SLOW_MS) {
            stopping = null;
            showControlError(tr("run_stop_slow", "The run is still active: the stop was not confirmed. Try again."));
        }
        if (!runControls || !pauseBtn) return;
        runControls.classList.toggle("hidden", !active);
        if (!active) {
            delete pauseBtn.dataset.jobId;
            delete pauseBtn.dataset.paused;
            pauseBtn.disabled = true;
            pauseBtn.textContent = tr("run_pause", "Pause");
            return;
        }
        var paused = active.status === "paused";
        pauseBtn.dataset.jobId = active.id;
        pauseBtn.dataset.paused = paused ? "true" : "false";
        pauseBtn.disabled = !!stopping;
        pauseBtn.textContent = paused ? tr("run_resume", "Resume") : tr("run_pause", "Pause");
        if (!stopBtn) return;
        stopBtn.setAttribute("aria-disabled", stopping ? "true" : "false");            // pas `disabled` : le bouton garderait mal le focus
        stopBtn.textContent = stopping ? tr("run_stopping", "Stop requested…") : tr("run_stop", "Stop run");
    }

    // --- durées : forme courte (« 6 h 20 », « 42 min ») pour la carte, où la place manque ---
    function shortDuration(seconds) {
        var sec = Math.max(0, Math.round(seconds || 0));
        if (sec < 60) return tr("dur_short_lt", "< 1 min");
        var min = Math.round(sec / 60);
        if (min < 60) return fmtStr(tr("dur_short_min", "{m} min"), { m: min });
        var h = Math.floor(min / 60), m = min % 60;
        if (h >= 48) return fmtStr(tr("dur_short_d", "{d} d {h} h"), { d: Math.floor(h / 24), h: h % 24 });
        return fmtStr(tr("dur_short_h", "{h} h {m}"), { h: h, m: (m < 10 ? "0" : "") + m });
    }
    function basisLabel(basis) {
        return tr("eta_basis_" + basis, basis);
    }

    // Temps pour vider toute la file, à côté du titre : reste du run en cours + durée attendue de chaque run en file (`queue_eta`).
    function renderEta(info) {
        if (!etaBadge) return;
        var total = info && info.total_s;
        if (total === null || total === undefined || !info.n) { etaBadge.hidden = true; etaBadge.textContent = ""; return; }
        var end = new Date(Date.now() + total * 1000);
        var sameDay = end.toDateString() === new Date().toDateString();
        var clock = end.toLocaleTimeString(document.documentElement.lang || undefined, { hour: "2-digit", minute: "2-digit" });
        if (!sameDay) clock = end.toLocaleDateString(document.documentElement.lang || undefined, { weekday: "short" }) + " " + clock;
        var text = fmtStr(tr("queue_eta", "≈ {d} to finish everything"), { d: shortDuration(total) })
            + " · " + fmtStr(tr("queue_eta_end", "done around {time}"), { time: clock });
        if (info.unknown) text += " · " + fmtStr(tr("queue_eta_unknown", "+ {n} without estimate"), { n: info.unknown });
        etaBadge.textContent = text;
        etaBadge.hidden = false;
    }

    // D27 : frise de la file. Un segment par run (le reste du run en cours, puis la file dans l'ordre), largeur proportionnelle à la durée
    // estimée ; un run sans estimation reçoit une largeur minimale hachurée. Infobulle : nom, durée, fin estimée.
    var frise = document.getElementById("queue-frise");
    function renderFrise(active, queue) {
        if (!frise) return;
        var items = [];
        if (active) items.push({ name: active.name || "", s: active.estimated_remaining_s, active: true });
        (queue || []).forEach(function (j) { items.push({ name: j.name || j.id || "", s: j.estimated_duration_s, active: false }); });
        if (!items.length) { frise.hidden = true; frise.textContent = ""; return; }
        var known = items.filter(function (it) { return it.s != null; }), sum = known.reduce(function (a, it) { return a + it.s; }, 0);
        var minW = 4, unknownN = items.length - known.length, room = Math.max(0, 100 - unknownN * minW);
        var lang = document.documentElement.lang || undefined, t = Date.now();
        frise.textContent = "";
        items.forEach(function (it) {
            var seg = document.createElement("span");
            seg.className = "queue-seg" + (it.active ? " is-active" : "") + (it.s == null ? " is-unknown" : "");
            seg.style.width = (it.s == null || !sum ? minW : Math.max(1, room * it.s / sum)) + "%";
            var end = it.s == null ? null : new Date(t += it.s * 1000);
            seg.title = it.name + " · " + (it.s == null ? tr("queue_frise_unknown", "no estimate")
                : shortDuration(it.s) + " · " + fmtStr(tr("queue_eta_end", "done around {time}"), { time: end.toLocaleString(lang, { weekday: "short", hour: "2-digit", minute: "2-digit" }) }));
            frise.appendChild(seg);
        });
        frise.hidden = false;
    }

    // --- file d'attente : liste déroulante, réordonnable ---

    function setQueueOpen(open) {
        queueToggle.setAttribute("aria-expanded", open ? "true" : "false");
        queueList.hidden = !open;
        try { localStorage.setItem(QUEUE_OPEN_KEY, open ? "1" : "0"); } catch (e) { /* stockage indisponible */ }
    }
    var storedOpen = false;
    try { storedOpen = localStorage.getItem(QUEUE_OPEN_KEY) === "1"; } catch (e) { /* idem */ }
    setQueueOpen(storedOpen);

    function buildQueueItem(job, index, total) {
        var label = job.name || job.id;
        var item = document.createElement("li");
        item.className = "queue-item";
        item.draggable = true;
        item.dataset.jobId = job.id;
        item.title = tr("queue_drag", "Drag to change the execution order");

        var rank = document.createElement("span");
        rank.className = "queue-rank";
        rank.textContent = (index + 1) + ".";
        var name = document.createElement("span");
        name.className = "queue-name";
        name.textContent = label;
        if (job.kind) {
            var kind = document.createElement("span");
            kind.className = "machine-kind";
            kind.dataset.kind = job.kind;
            kind.textContent = job.kind.toUpperCase();
            name.append(" ", kind);
        }

        if (job.estimated_duration_s !== null && job.estimated_duration_s !== undefined) {
            var dur = document.createElement("span");
            dur.className = "queue-eta";
            dur.textContent = "≈ " + shortDuration(job.estimated_duration_s);
            if (Number.isFinite(job.queue_wait_s)) {                  // RA28 : attente comprise, dès l'ajout
                var done = new Date(Date.now() + (job.queue_wait_s + job.estimated_duration_s) * 1000);
                var sameDay = done.toDateString() === new Date().toDateString();
                dur.textContent += " · " + fmtStr(tr("queue_eta_end", "done around {time}"), { time: done.toLocaleString(document.documentElement.lang || undefined,
                    sameDay ? { hour: "2-digit", minute: "2-digit" } : { weekday: "short", hour: "2-digit", minute: "2-digit" }) });
            }
            dur.title = fmtStr(tr("queue_item_eta_tip", "Average of {n} past run(s), {basis}"), { n: job.eta_n, basis: basisLabel(job.eta_basis) });
            name.append(" ", dur);
        }

        // IM25 et IM26 : ce qui retient ce run (un autre run, ou les heures de sa classe). Libellés posés par `_machine_card.html`.
        var after = job.after || [];
        var held = after.map(function (p) { return fmtStr(card.dataset[p.state], { name: p.name }); });
        if (job.over_budget) held.push(card.dataset.budget);
        if (held.length) {
            var note = document.createElement("span");
            note.className = "queue-eta";
            note.style.display = "block";
            note.style.whiteSpace = "normal";
            note.textContent = held.join(" · ");
            name.append(note);
        }

        var actions = document.createElement("span");
        actions.className = "queue-item-actions";
        var before = index > 0 ? state.queue[index - 1] : state.active;
        var tie = document.createElement("button");
        tie.type = "button";
        tie.className = "queue-action queue-icon";
        tie.dataset.jobAction = after.length ? "free" : "tie";
        tie.textContent = "⛓";
        tie.setAttribute("aria-pressed", after.length ? "true" : "false");
        tie.disabled = !after.length && !before;
        tie.title = after.length ? card.dataset.free : card.dataset.tie + (before ? " (" + (before.name || before.id) + ")" : "");
        tie.setAttribute("aria-label", tie.title + " · " + label);
        actions.appendChild(tie);
        [
            ["top", "⤒", "queue_move_top", "Move to top", index === 0],
            ["up", "↑", "queue_move_up", "Move up", index === 0],
            ["down", "↓", "queue_move_down", "Move down", index === total - 1],
            ["remove", "✕", "queue_remove", "Remove", false],
        ].forEach(function (spec) {
            var text = tr(spec[2], spec[3]);
            var button = document.createElement("button");
            button.type = "button";
            button.className = "queue-action queue-icon" + (spec[0] === "remove" ? " danger" : "");
            button.dataset.jobAction = spec[0];
            button.textContent = spec[1];
            button.disabled = spec[4];
            button.title = text;
            button.setAttribute("aria-label", text + " " + label);
            actions.appendChild(button);
        });
        item.append(rank, name, actions);
        return item;
    }

    function renderQueue(queue) {
        idle.classList.toggle("hidden", queue.length > 0);
        if (!queue.length) {
            queuePanel.classList.add("hidden");
            queueList.replaceChildren();
            queueSignature = null;
            return;
        }
        queuePanel.classList.remove("hidden");
        queueSummary.textContent = fmtStr(tr("queue_summary", "{n} run(s) queued · next: {next}"),
            { n: queue.length, next: queue[0].name || queue[0].id });

        var signature = queue.map(function (q) { return q.id + ":" + q.name + ":" + (q.estimated_duration_s || "") + ":" + Math.round((q.queue_wait_s || 0) / 300)
            + ":" + (q.over_budget || "") + ":" + (q.after || []).map(function (p) { return p.id + p.state; }).join(","); }).join("|") + "|" + (state.active ? state.active.id : "");
        if (signature === queueSignature || queueDragging) return;
        queueSignature = signature;
        var scrollTop = queueList.scrollTop;
        queueList.replaceChildren.apply(queueList, queue.map(function (job, index) { return buildQueueItem(job, index, queue.length); }));
        queueList.scrollTop = scrollTop;

        if (queuePendingFocus) {
            var row = queueList.querySelector('li[data-job-id="' + queuePendingFocus.jobId + '"]');
            if (row) {
                var preferred = row.querySelector('button[data-job-action="' + queuePendingFocus.action + '"]');
                var target = preferred && !preferred.disabled ? preferred : row.querySelector("button:not(:disabled)");
                if (target) target.focus();
            }
            queuePendingFocus = null;
        }
    }

    function render(data) {
        state = { active: data.active_run || null, queue: data.queue || [] };
        received = true;
        renderControls(state.active);
        renderQueue(state.queue);
        renderEta(data.queue_eta);
        var userNote = $("machine-user");
        if (userNote) {
            userNote.hidden = !(data.waits_for_user && data.active_run);
            userNote.textContent = userNote.hidden ? "" : fmtStr(userNote.dataset.text, { n: data.waits_for_user });
        }
        renderFrise(state.active, state.queue);
        publish();
    }

    // --- lecture périodique ---

    async function poll() {
        var data;
        try {
            var res = await fetch("/api/run-state");
            data = await res.json();
        } catch (e) {
            return;
        }
        render(data);
    }

    function schedule() {
        clearInterval(pollTimer);
        pollTimer = setInterval(function () { if (!document.hidden) poll(); }, POLL_MS);
    }
    document.addEventListener("visibilitychange", function () { if (!document.hidden) poll(); });

    // --- actions ---

    // Pas de fenêtre de confirmation : retirer ou réordonner un run en attente est immédiat et sans conséquence durable (le run se
    // relance depuis l'historique). La réponse du serveur est la vérité : si la requête échoue, on resynchronise sans alerte.
    async function queueRequest(url, options) {
        var queue = null;
        try {
            var response = await fetch(url, options);
            if (response.ok) queue = (await response.json().catch(function () { return {}; })).queue || null;
        } catch (e) { /* réseau : resynchronisation ci-dessous */ }
        if (queue) { state = { active: state.active, queue: queue }; renderQueue(queue); publish(); return; }
        queueSignature = null;   // le DOM a pu être réordonné à la main
        await poll();
    }

    function reorderQueue(ids) {
        return queueRequest("/api/queue/reorder", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ order: ids }),
        });
    }

    function moveQueueItem(jobId, action) {
        var ids = state.queue.map(function (q) { return q.id; });
        var from = ids.indexOf(jobId);
        var to = action === "top" ? 0 : action === "up" ? from - 1 : from + 1;
        if (from < 0 || to < 0 || to >= ids.length || to === from) return;
        ids.splice(to, 0, ids.splice(from, 1)[0]);
        queuePendingFocus = { jobId: jobId, action: action };
        reorderQueue(ids);
    }

    // « Seulement si le précédent réussit » : le run juste au-dessus dans la file, ou le run en cours pour le premier.
    function tieQueueItem(jobId, tie) {
        var from = state.queue.map(function (q) { return q.id; }).indexOf(jobId);
        var before = from > 0 ? state.queue[from - 1] : state.active;
        if (from < 0 || (tie && !before)) return;
        queuePendingFocus = { jobId: jobId, action: tie ? "free" : "tie" };
        queueRequest("/api/queue/" + jobId + "/after", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ parent: tie ? before.id : null }),
        });
    }

    // Erreur de contrôle (pause / reprise / arrêt) : bannière du cadre « Avancement », effacée à l'action suivante.
    function showControlError(message) {
        if (!controlError) return;
        controlError.textContent = message || "";
        controlError.classList.toggle("hidden", !message);
    }

    async function sendJobControl(url, options) {
        showControlError("");
        try {
            var response = await fetch(url, options);
            if (!response.ok) {
                var detail = await response.json().catch(function () { return {}; });
                showControlError(typeof detail.detail === "string" && detail.detail
                    ? detail.detail : tr("run_control_error", "Could not apply this action."));
                return false;
            }
            await poll();
            actionListeners.forEach(function (fn) { fn(); });
            return true;
        } catch (e) {
            showControlError(tr("run_control_error", "Could not apply this action."));
            return false;
        }
    }

    if (pauseBtn) pauseBtn.addEventListener("click", function () {
        var action = pauseBtn.dataset.paused === "true" ? "resume" : "pause";
        sendJobControl("/api/jobs/" + pauseBtn.dataset.jobId + "/" + action, { method: "POST" });
    });
    if (stopBtn) stopBtn.addEventListener("click", function () {
        if (!activeJobId || stopping) return;
        // RA27 : la demande se voit tout de suite (le serveur met jusqu'à plusieurs secondes à arrêter le calcul) ; un refus rend les boutons.
        var asked = stopping = { id: activeJobId, since: Date.now(), confirmed: false };
        renderControls(state.active);
        sendJobControl("/api/jobs/" + activeJobId + "/stop", { method: "POST" }).then(function (ok) {
            if (stopping !== asked) return;
            if (ok) asked.confirmed = true; else { stopping = null; }
            renderControls(state.active);
        });
    });
    queueToggle.addEventListener("click", function () {
        setQueueOpen(queueToggle.getAttribute("aria-expanded") !== "true");
    });
    clearQueueBtn.addEventListener("click", function () { queueRequest("/api/queue", { method: "DELETE" }); });
    var holdInput = $("queue-hold-at");                 // FO26 : la file part à l'heure choisie (vide : tout de suite)
    if (holdInput) holdInput.addEventListener("change", function () {
        fetch("/api/queue/hold", { method: "POST", headers: { "Content-Type": "application/json" }, credentials: "same-origin",
                                   body: JSON.stringify({ until: holdInput.value || null }) });
    });
    var sortQueueBtn = $("sort-queue-btn");            // AM9 : paires sans champion puis champions les plus anciens d'abord
    if (sortQueueBtn) sortQueueBtn.addEventListener("click", function () { queueRequest("/api/queue/sort-urgency", { method: "POST" }); });

    queueList.addEventListener("click", function (event) {
        var button = event.target.closest("button[data-job-action]");
        if (!button || button.disabled) return;
        var jobId = button.closest("li").dataset.jobId;
        if (button.dataset.jobAction === "remove") queueRequest("/api/queue/" + jobId, { method: "DELETE" });
        else if (button.dataset.jobAction === "tie" || button.dataset.jobAction === "free") tieQueueItem(jobId, button.dataset.jobAction === "tie");
        else moveQueueItem(jobId, button.dataset.jobAction);
    });

    // Glisser-déposer : le <li> est déplacé dans le DOM pendant le survol ; l'ordre résultant n'est envoyé qu'au dépôt. Déposer hors de
    // la liste (ou Échap) annule : dropEffect vaut alors « none ».
    queueList.addEventListener("dragstart", function (event) {
        var row = event.target.closest && event.target.closest("li.queue-item");
        if (!row) return;
        queueDragging = row;
        event.dataTransfer.effectAllowed = "move";
        event.dataTransfer.setData("text/plain", row.dataset.jobId);   // Firefox l'exige
        row.classList.add("dragging");
    });
    queueList.addEventListener("dragover", function (event) {
        if (!queueDragging) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = "move";
        var over = event.target.closest("li.queue-item");
        if (!over || over === queueDragging) return;
        var rect = over.getBoundingClientRect();
        var reference = event.clientY > rect.top + rect.height / 2 ? over.nextSibling : over;
        if (reference !== queueDragging.nextSibling) queueList.insertBefore(queueDragging, reference);
    });
    queueList.addEventListener("drop", function (event) { event.preventDefault(); });
    queueList.addEventListener("dragend", function (event) {
        if (!queueDragging) return;
        queueDragging.classList.remove("dragging");
        queueDragging = null;
        var ids = Array.prototype.map.call(queueList.children, function (li) { return li.dataset.jobId; });
        var moved = ids.some(function (id, i) { return !state.queue[i] || id !== state.queue[i].id; });
        if (moved && event.dataTransfer.dropEffect !== "none") {
            reorderQueue(ids);
        } else {
            queueSignature = null;
            renderQueue(state.queue);
        }
    });

    window.PatrickMachine = {
        refresh: poll,
        state: function () { return state; },
        subscribe: function (fn) { subscribers.push(fn); if (received) fn(state); },
        onAction: function (fn) { actionListeners.push(fn); },
    };
    poll();
    schedule();
})();
