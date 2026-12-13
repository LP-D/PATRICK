(function () {
    const I18N = window.I18N || {};
    function tr(key, fallback) { return I18N[key] || fallback || key; }
    function fmtStr(str, params) {
        return window.PatrickPlural(str, params).replace(/\{(\w+)\}/g, (m, k) => (params[k] !== undefined ? params[k] : m));
    }

    const PHASE_LABELS = {
        ingestion: tr("phase_ingestion", "Downloading data"),
        features: tr("phase_features", "Building explanatory variables"),
        scan: tr("phase_scan", "Testing combinations (variables × rebalancing × algorithm)"),
        tuning: tr("phase_tuning", "Fine-tuning the best configurations"),
        export: tr("phase_export", "Saving the final model"),
        done: tr("phase_done", "Done."),
    };

    const form = document.getElementById("run-form");
    const settingsModeToggle = document.getElementById("settings-mode-toggle");
    const settingsModeHint = document.getElementById("settings-mode-hint");
    const settingsModeStorageKey = "patrick-launch-settings-mode";
    const profileStorageKey = "patrick-launch-profiles";
    const profileNameInput = document.getElementById("launch-profile-name");
    const profileList = document.getElementById("launch-profile-list");
    const profileStatus = document.getElementById("launch-profile-status");
    const saveProfileButton = document.getElementById("save-launch-profile");
    const loadProfileButton = document.getElementById("load-launch-profile");
    const deleteProfileButton = document.getElementById("delete-launch-profile");

    function setSettingsMode(mode, persist) {
        if (!form || !settingsModeToggle) return;
        const expert = mode === "expert";
        form.dataset.mode = expert ? "expert" : "simple";
        settingsModeToggle.setAttribute("aria-pressed", String(expert));
        settingsModeToggle.textContent = tr(
            expert ? "settings_mode_hide_expert" : "settings_mode_show_expert",
            expert ? "Hide advanced settings" : "Show advanced settings",
        );
        if (settingsModeHint) {
            settingsModeHint.textContent = tr(
                expert ? "settings_mode_expert_hint" : "settings_mode_simple_hint",
                expert
                    ? "All exploratory options are available below."
                    : "Advanced controls are hidden; their current values are preserved.",
            );
        }
        if (persist) {
            try {
                localStorage.setItem(settingsModeStorageKey, expert ? "expert" : "simple");
            } catch (e) {
                // The toggle still works for this page when storage is unavailable.
            }
        }
    }

    if (form && settingsModeToggle) {
        let savedMode = "simple";
        try {
            savedMode = localStorage.getItem(settingsModeStorageKey) === "expert" ? "expert" : "simple";
        } catch (e) {
            // The default mode remains usable when storage is unavailable.
        }
        setSettingsMode(savedMode, false);
        settingsModeToggle.addEventListener("click", function () {
            setSettingsMode(form.dataset.mode === "expert" ? "simple" : "expert", true);
        });
    }

    function showProfileStatus(message, isError) {
        if (!profileStatus) return;
        profileStatus.textContent = message;
        profileStatus.dataset.error = isError ? "true" : "false";
    }

    /* Réglages dont la valeur diffère entre deux états du formulaire (`{nom: [valeurs]}`) : sert à dire ce qu'un profil change avant de l'appliquer. */
    function diffFields(before, after) {
        const names = new Set([...Object.keys(before || {}), ...Object.keys(after || {})]);
        return Array.from(names).filter((name) => JSON.stringify((before || {})[name] || []) !== JSON.stringify((after || {})[name] || [])).sort();
    }
    function describeDiff(names) {
        const shown = names.slice(0, 8).join(", ") + (names.length > 8 ? tr("profile_diff_more", " …") : "");
        return fmtStr(tr("profile_diff_count", "{n} setting(s) differ:"), { n: names.length }) + " " + shown;
    }

    function readProfiles() {
        try {
            const parsed = JSON.parse(localStorage.getItem(profileStorageKey) || "[]");
            if (!Array.isArray(parsed)) throw new Error("Stored profiles are not a list.");
            return parsed.filter((profile) =>
                profile && typeof profile.name === "string" && profile.fields && typeof profile.fields === "object");
        } catch (error) {
            showProfileStatus(tr("profile_read_error", "Saved profiles could not be read."), true);
            return [];
        }
    }

    function updateProfileOptions() {
        if (!profileList) return;
        const previous = profileList.value;
        const profiles = readProfiles();
        profileList.replaceChildren(new Option(tr("profile_choose", "Choose a saved profile"), ""));
        profiles.forEach((profile) => profileList.add(new Option(profile.name, profile.name)));
        if (profiles.some((profile) => profile.name === previous)) profileList.value = previous;
        const available = Boolean(profileList.value);
        if (loadProfileButton) loadProfileButton.disabled = !available;
        if (deleteProfileButton) deleteProfileButton.disabled = !available;
    }

    function serializeLaunchForm() {
        const fields = {};
        Array.from(form.elements).forEach((element) => {
            if (!element.name || element.disabled || ["button", "submit", "reset", "file"].includes(element.type)) return;
            const controls = Array.from(form.elements).filter((candidate) => candidate.name === element.name);
            if (Object.prototype.hasOwnProperty.call(fields, element.name)) return;
            if (element.type === "checkbox" || element.type === "radio") {
                fields[element.name] = controls.filter((candidate) => candidate.checked).map((candidate) => candidate.value);
            } else if (element instanceof HTMLSelectElement && element.multiple) {
                fields[element.name] = Array.from(element.selectedOptions).map((option) => option.value);
            } else {
                fields[element.name] = [element.value];
            }
        });
        return fields;
    }

    function applyLaunchProfile(fields) {
        Object.entries(fields).forEach(([name, values]) => {
            if (!Array.isArray(values)) return;
            const controls = Array.from(form.elements).filter((element) => element.name === name);
            controls.forEach((element) => {
                if (element.type === "checkbox" || element.type === "radio") {
                    element.checked = values.includes(element.value);
                } else if (element instanceof HTMLSelectElement && element.multiple) {
                    Array.from(element.options).forEach((option) => { option.selected = values.includes(option.value); });
                } else if (values.length) {
                    element.value = values[0];
                }
                element.dispatchEvent(new Event("input", { bubbles: true }));
                element.dispatchEvent(new Event("change", { bubbles: true }));
            });
        });
        if (typeof refreshAdvStates === "function") refreshAdvStates();
    }

    if (form && profileList && saveProfileButton && loadProfileButton && deleteProfileButton) {
        updateProfileOptions();
        if (profileNameInput) {
            profileNameInput.addEventListener("keydown", function (event) {
                if (event.key === "Enter") event.preventDefault();
            });
        }
        profileList.addEventListener("change", updateProfileOptions);
        saveProfileButton.addEventListener("click", function () {
            const name = (profileNameInput ? profileNameInput.value : "").trim();
            if (!name) {
                showProfileStatus(tr("profile_name_required", "Enter a name for this profile."), true);
                if (profileNameInput) profileNameInput.focus();
                return;
            }
            try {
                const all = readProfiles();
                const previous = all.find((profile) => profile.name === name);
                const fields = serializeLaunchForm();
                const version = previous ? (previous.version || 1) + 1 : 1;
                const versions = previous ? [{ version: previous.version || 1, saved_at: previous.saved_at || null, fields: previous.fields }, ...(previous.versions || [])].slice(0, 8) : [];
                const profiles = all.filter((profile) => profile.name !== name);
                profiles.push({ name: name, fields: fields, version: version, saved_at: new Date().toISOString(), versions: versions });
                localStorage.setItem(profileStorageKey, JSON.stringify(profiles));
                updateProfileOptions();
                profileList.value = name;
                updateProfileOptions();
                const changed = previous ? diffFields(previous.fields, fields) : [];
                const detail = previous ? " " + (changed.length ? describeDiff(changed) : tr("profile_diff_none", "No setting changed.")) : "";
                showProfileStatus(tr("profile_saved_notice", "Profile saved.") + " v" + version + "." + detail, false);
            } catch (error) {
                showProfileStatus(tr("profile_save_error", "The profile could not be saved in this browser."), true);
            }
        });
        loadProfileButton.addEventListener("click", function () {
            const profile = readProfiles().find((entry) => entry.name === profileList.value);
            if (!profile) {
                showProfileStatus(tr("profile_missing", "Select a profile that still exists."), true);
                updateProfileOptions();
                return;
            }
            const changed = diffFields(serializeLaunchForm(), profile.fields);
            applyLaunchProfile(profile.fields);
            if (profileNameInput) profileNameInput.value = profile.name;
            showProfileStatus(tr("profile_loaded", "Profile loaded. Review it before launching.") + " " + (changed.length ? describeDiff(changed) : tr("profile_diff_none", "No setting changed.")), false);
        });
        deleteProfileButton.addEventListener("click", function () {
            const name = profileList.value;
            if (!name) return;
            try {
                const profiles = readProfiles().filter((profile) => profile.name !== name);
                localStorage.setItem(profileStorageKey, JSON.stringify(profiles));
                updateProfileOptions();
                showProfileStatus(tr("profile_deleted", "Profile deleted."), false);
            } catch (error) {
                showProfileStatus(tr("profile_delete_error", "The profile could not be deleted."), true);
            }
        });
    }

    const errorsBanner = document.getElementById("run-errors");
    const errorsList = document.getElementById("run-errors-list");
    const launchBtn = document.getElementById("launch-btn");
    const noRunMessage = document.getElementById("no-run-message");
    // Liste des derniers runs : occupe la colonne « avancement » AU REPOS,
    // s'efface des qu'un run reel prend sa place (le suivi en direct prime).
    const recentRuns = document.getElementById("recent-runs");
    const statusPanel = document.getElementById("status-panel");
    const progressTitle = document.getElementById("progress-title");

    /* Le titre du panneau suit son contenu : « Avancement » quand un run est
       suivi, « Derniers runs » au repos. Un titre qui décrit autre chose que ce
       qu'il surmonte est une erreur de copie, pas un détail. */
    function setProgressTitle(active) {
        if (!progressTitle) return;
        const next = active ? progressTitle.dataset.titleActive : progressTitle.dataset.titleIdle;
        if (next) progressTitle.textContent = next;
    }
    const runNameLine = document.getElementById("run-name-line");
    const fill = document.getElementById("progress-fill");
    const statusLine = document.getElementById("status-line");
    const logTail = document.getElementById("log-tail");
    const stepsList = document.getElementById("steps-list");
    const resultsPanel = document.getElementById("results-panel");

    let trackedRunId = null;
    let activeJobId = null;
    let resultsLoaded = false;
    let detailPollTimer = null;
    let detailStream = null;
    let runFinished = false;

    // scaleX plutôt que width : évite le reflow (transform anime en GPU).
    //
    // `measuring` = la phase en cours ne produit AUCUNE mesure de progression
    // (`worker.py` n'incrémente `progress_done` que sur les lignes de fold :
    // pendant l'ingestion et les features, il vaut 0). Afficher 0% y serait un
    // chiffre qui ne mesure rien présenté comme une mesure. La barre balaie
    // alors au lieu d'afficher une valeur, et se pose sur sa vraie valeur au
    // premier fold -- c'est le seul moment de mouvement autorisé de l'app.
    const progressBar = fill ? fill.parentElement : null;
    let queuedCount = 0;
    let wasMeasuring = false;

    function setProgress(pct, measuring) {
        if (!fill) return;
        if (measuring) {
            wasMeasuring = true;
            if (progressBar) progressBar.dataset.progressMode = "measuring";
            return;
        }
        if (progressBar) delete progressBar.dataset.progressMode;
        const target = `scaleX(${Math.max(0, Math.min(100, pct)) / 100})`;
        if (wasMeasuring) {
            // On sort du balayage : repartir de zéro sans transition, puis
            // laisser la jauge se poser. Sans ça elle se rétracterait depuis la
            // pleine largeur du masque, ce qui se lirait comme une régression.
            wasMeasuring = false;
            fill.style.transition = "none";
            fill.style.transform = "scaleX(0)";
            void fill.offsetWidth;              // force le reflow avant de ré-armer
            fill.style.transition = "";
        }
        fill.style.transform = target;
    }

    // Jauge tirée du temps (01/12/2026) : le serveur donne `progress_pct` = écoulé / (écoulé + reste estimé) ; entre deux interrogations la
    // jauge continue d'avancer à l'horloge locale (le reste fond d'autant), et elle ne recule jamais pour un même run : une estimation revue à
    // la hausse la fige le temps que le temps la rattrape, au lieu de la faire reculer. Plafond 99 % tant que le run n'est pas fini.
    let gauge = { runId: null, pct: 0, elapsed: null, remaining: null, at: 0 };
    let gaugeTimer = null;
    function gaugeShow(pct) {
        if (pct > gauge.pct) gauge.pct = Math.min(99, pct);
        setProgress(gauge.pct, false);
        return gauge.pct;
    }
    function gaugeTick() {
        if (document.hidden || gauge.elapsed === null || gauge.remaining === null) return;
        const dt = (performance.now() - gauge.at) / 1000;
        const elapsed = gauge.elapsed + dt;
        const remaining = Math.max(0, gauge.remaining - dt);
        if (elapsed + remaining > 0) gaugeShow(100 * elapsed / (elapsed + remaining));
    }
    function gaugeFollow(data) {
        if (gauge.runId !== data.id) gauge = { runId: data.id, pct: 0, elapsed: null, remaining: null, at: 0 };
        const timed = data.status === "running" && data.progress_basis === "time"
            && Number.isFinite(data.elapsed_s) && Number.isFinite(data.estimated_remaining_s);
        gauge.elapsed = timed ? data.elapsed_s : null;
        gauge.remaining = timed ? data.estimated_remaining_s : null;
        gauge.at = performance.now();
        if (timed && !gaugeTimer) gaugeTimer = setInterval(gaugeTick, 1000);
        if (!timed && gaugeTimer) { clearInterval(gaugeTimer); gaugeTimer = null; }
    }

    // --- bandeau d'erreurs de validation (soumission AJAX) ---

    // AM25 (25/11) : une erreur qui nomme un champ (« Libellé » : …, forme des messages de webapp/forms.py) s'affiche aussi SOUS ce champ,
    // qui reçoit aria-invalid et le focus ; le bandeau garde la liste complète.
    function fieldForLabel(label) {
        const norm = (s) => (s || "").replace(/\s+/g, " ").trim().toLowerCase();
        const wanted = norm(label);
        const labels = form ? form.querySelectorAll("label") : [];
        for (const l of labels) {
            const own = norm(Array.from(l.childNodes).filter((n) => n.nodeType === 3).map((n) => n.textContent).join(" "));
            if (own && (own === wanted || own.startsWith(wanted))) {
                return l.control || l.querySelector("input, select, textarea") || (l.htmlFor && document.getElementById(l.htmlFor));
            }
        }
        return null;
    }
    function markFieldErrors(errors) {
        let first = null;
        (errors || []).forEach((e) => {
            const m = /^«\s*(.+?)\s*»\s*:\s*(.+)$/.exec(e);
            if (!m) return;
            const field = fieldForLabel(m[1]);
            if (!field) return;
            field.setAttribute("aria-invalid", "true");
            const note = document.createElement("span");
            note.className = "field-error";
            note.setAttribute("role", "alert");
            note.textContent = m[2];
            field.insertAdjacentElement("afterend", note);
            if (!first) first = field;
        });
        return first;
    }
    function showErrors(errors) {
        clearFieldErrors();
        errorsList.innerHTML = "";
        (errors || []).forEach((e) => {
            const li = document.createElement("li");
            li.textContent = e;
            errorsList.appendChild(li);
        });
        errorsBanner.classList.remove("hidden");
        const first = markFieldErrors(errors);
        if (first) { first.focus({ preventScroll: true }); first.scrollIntoView({ behavior: "smooth", block: "center" }); }
        else errorsBanner.scrollIntoView({ behavior: "smooth", block: "start" });
    }

    function clearFieldErrors() {
        document.querySelectorAll(".field-error").forEach((n) => n.remove());
        document.querySelectorAll('[aria-invalid="true"]').forEach((n) => n.removeAttribute("aria-invalid"));
    }

    function clearErrors() {
        errorsBanner.classList.add("hidden");
        errorsList.innerHTML = "";
        clearFieldErrors();
    }

    // --- suivi détaillé d'un run (progression/logs/résultats) ---

    function startTracking(runId) {
        if (runId === trackedRunId && (detailPollTimer || detailStream)) return;
        trackedRunId = runId;
        resultsLoaded = false;
        runFinished = false;
        noRunMessage.classList.add("hidden");
        if (recentRuns) recentRuns.classList.add("hidden");
        statusPanel.classList.remove("hidden");
        setProgressTitle(true);
        resultsPanel.classList.add("hidden");
        resultsPanel.innerHTML = "";
        setProgress(0, false);
        logTail.textContent = "";
        renderSteps([], false);
        statusLine.textContent = "…";
        stopTracking();
        detailPoll();
        if (!openDetailStream(runId)) detailPollTimer = setInterval(detailPoll, 1500);
    }

    // A18 (200 idées) : l'état du run poussé par le serveur (Server-Sent Events), seulement quand il change. Sans `EventSource`,
    // ou si le flux tombe avant la fin du run, on revient à l'interrogation toutes les 1,5 s.
    function openDetailStream(runId) {
        if (typeof window.EventSource !== "function") return false;
        let stream;
        try {
            stream = new EventSource(`/api/runs/${encodeURIComponent(runId)}/status/stream`);
        } catch (e) {
            return false;
        }
        detailStream = stream;
        stream.onmessage = function (event) {
            if (runId !== trackedRunId) return;
            let data;
            try { data = JSON.parse(event.data); } catch (e) { return; }
            renderStatus(data);
        };
        stream.onerror = function () {
            stream.close();
            if (detailStream !== stream) return;
            detailStream = null;
            if (runId === trackedRunId && !runFinished && !detailPollTimer) {
                detailPoll();
                detailPollTimer = setInterval(detailPoll, 1500);
            }
        };
        return true;
    }

    function stopTracking() {
        if (detailPollTimer) clearInterval(detailPollTimer);
        detailPollTimer = null;
        if (detailStream) detailStream.close();
        detailStream = null;
    }

    // 95 -> « 1 min 35 s » : des secondes brutes ne se lisent pas au-delà d'une minute.
    function fmtDuration(totalSeconds) {
        const sec = Math.max(0, Math.round(totalSeconds));
        if (sec < 60) return fmtStr(tr("duration_s", "{s}s"), { s: sec });
        if (sec < 3600) {
            return fmtStr(tr("duration_min", "{m} min {s}s"), { m: Math.floor(sec / 60), s: sec % 60 });
        }
        return fmtStr(tr("duration_h", "{h} h {m} min"), { h: Math.floor(sec / 3600), m: Math.floor((sec % 3600) / 60) });
    }

    // Étapes lisibles envoyées par le serveur (`steps`: [{text, level}]). La
    // dernière est « en cours » tant que le run tourne ; les précédentes sont
    // faites. Le texte passe par `textContent` : jamais interprété comme HTML.
    function renderSteps(steps, running) {
        if (!stepsList) return;
        stepsList.innerHTML = "";
        (steps || []).forEach(function (step, i) {
            const li = document.createElement("li");
            const isLast = i === steps.length - 1;
            li.className = "step step-" + (step.level || "info") + (isLast && running ? " step-current" : "");
            li.textContent = step.text;
            stepsList.appendChild(li);
        });
        stepsList.scrollTop = stepsList.scrollHeight;
    }

    const progressStallThresholdMs = 10 * 60 * 1000;
    let progressWatch = { runId: null, done: null, phase: null, status: null, since: 0, warned: false };

    // Un onglet caché n'interroge pas le serveur (chaque appel ouvre une connexion à la base) ; il se remet à jour dès
    // qu'on y revient.
    document.addEventListener("visibilitychange", () => {
        if (!document.hidden && trackedRunId && detailPollTimer && !detailStream) detailPoll();
    });

    async function detailPoll() {
        if (!trackedRunId || document.hidden) return;
        let data;
        try {
            const res = await fetch(`/runs/${trackedRunId}/status`);
            data = await res.json();
        } catch (e) {
            statusLine.textContent = tr("status_connection_lost", "Connection to server lost — retrying…");
            return;
        }
        renderStatus(data);
    }

    function renderStatus(data) {
        if (runNameLine) runNameLine.textContent = data.name || "";

        if (data.status === "queued") {
            gaugeFollow(data);
            setProgress(0, false);
            logTail.textContent = "";
            renderSteps([], false);
            statusLine.textContent = fmtStr(tr("run_queued_confirm", "Run “{name}” queued (position {position})."),
                { name: data.name || trackedRunId, position: data.queue_position ?? "?" });
            return;
        }

        // `done === 0` pendant tout ce qui précède le premier fold (ingestion,
        // features) : rien n'est mesurable, la barre balaie au lieu de mentir.
        const done = data.progress.done || 0;
        const total = data.progress.total || 0;
        if (progressWatch.runId !== data.id || progressWatch.done !== done ||
            progressWatch.phase !== data.phase || progressWatch.status !== data.status) {
            progressWatch = {
                runId: data.id, done: done, phase: data.phase, status: data.status,
                since: Date.now(), warned: false,
            };
        }
        gaugeFollow(data);
        let pct = 0;
        if (Number.isFinite(data.progress_pct)) {
            pct = Math.floor(gaugeShow(data.progress_pct));
        } else if (data.status === "running") {
            setProgress(0, true);           // rien de mesurable encore (ingestion, variables) : la jauge balaie
        } else {
            pct = total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0;
            setProgress(pct, false);
        }
        logTail.textContent = data.log_tail.join("\n");
        logTail.scrollTop = logTail.scrollHeight;
        renderSteps(data.steps, data.status === "running");

        if (data.status === "running") {
            const progressText = total > 0
                ? fmtStr(tr("status_progress_units", "{done} of {total} evaluations"), { done: done, total: total })
                : "";
            const elapsed = fmtDuration(data.elapsed_s);
            // D26 (200 idées) : l'intervalle à 80 % du reste quand l'historique des runs comparables le donne
            const ranged = Number.isFinite(data.estimated_remaining_lo_s) && Number.isFinite(data.estimated_remaining_hi_s)
                && data.estimated_remaining_hi_s > data.estimated_remaining_lo_s;
            const remaining = Number.isFinite(data.estimated_remaining_s)
                ? fmtDuration(data.estimated_remaining_s) + (ranged
                    ? " " + fmtStr(tr("status_eta_range", "(between {lo} and {hi})"),
                                   { lo: fmtDuration(data.estimated_remaining_lo_s), hi: fmtDuration(data.estimated_remaining_hi_s) })
                    : "")
                : null;
            const confidence = data.eta_confidence === "moderate" ? "moderate" : "low";
            const statusText = remaining !== null
                ? tr("status_running_eta", "{phase} — {pct}% ({progress}) · elapsed: {elapsed} · about {remaining} left ({confidence} estimate)")
                : total > 0
                    ? tr("status_running_progress", "{phase} — {pct}% ({progress}) · elapsed: {elapsed}")
                    : tr("status_running", "{phase} — {pct}% · elapsed: {elapsed}");
            const params = {
                phase: PHASE_LABELS[data.phase] || tr("phase_other", "Computing"),
                pct: pct,
                progress: progressText,
                elapsed: elapsed,
                remaining: remaining,
                confidence: tr("eta_confidence_" + confidence,
                    confidence === "moderate" ? "rough" : "preliminary"),
            };
            let renderedStatus = fmtStr(statusText, params);
            // Estimation tirée des runs passés (moyenne par étape à réglages identiques, hors veille et pauses : `tracking/eta.py`).
            if (data.eta_basis && data.eta_basis !== "progress" && data.eta_n) {
                const histParams = Object.assign({}, params, { n: data.eta_n, basis: tr("eta_basis_" + data.eta_basis, data.eta_basis) });
                renderedStatus = data.eta_overdue
                    ? fmtStr(tr("status_running_overdue", "{phase} — {pct}% · elapsed: {elapsed} · longer than the average of {n} run(s) ({basis})"), histParams)
                    : remaining !== null
                        ? fmtStr(tr("status_running_hist", "{phase} — {pct}% · elapsed: {elapsed} · about {remaining} left (average of {n} run(s), {basis})"), histParams)
                        : renderedStatus;
            }
            if (data.phase === "scan" && done > 0 && !progressWatch.warned &&
                Date.now() - progressWatch.since >= progressStallThresholdMs) {
                renderedStatus += " " + tr(
                    "status_progress_stalled",
                    "No new evaluation for 10 minutes; check the technical log. A long computation may be normal.",
                );
                progressWatch.warned = true;
            }
            statusLine.textContent = renderedStatus;
        } else if (data.status === "paused") {
            statusLine.textContent = tr("run_paused", "Paused — resume any time.");
        } else if (data.status === "error") {
            statusLine.innerHTML = `<span class="error-text">${escapeHtml(fmtStr(tr("status_error", "Error: {error}"), { error: data.error }))}</span>`;
            runFinished = true;
            stopTracking();
        } else if (data.status === "done") {
            statusLine.textContent = fmtStr(tr("status_done", "Done in {elapsed}."), { elapsed: fmtDuration(data.elapsed_s) });
            gauge.pct = 100;
            setProgress(100, false);
            runFinished = true;
            stopTracking();
            if (!resultsLoaded) {
                resultsLoaded = true;
                loadResults(trackedRunId);
            }
        }
    }

    async function loadResults(runId) {
        const res = await fetch(`/runs/${runId}/results`);
        if (!res.ok) return;
        const data = await res.json();
        resultsPanel.classList.remove("hidden");
        resultsPanel.innerHTML = renderResults(data, runId);
        // Fin de la même séquence que la pose de la jauge (le run se termine),
        // pas un second effet indépendant.
        resultsPanel.classList.add("results-arriving");
        resultsPanel.addEventListener("animationend",
            () => resultsPanel.classList.remove("results-arriving"), { once: true });
        attachSort(data.top_rows);
    }

    // Un modèle se lit sur son AUC de direction et son Brier (ADR 0023) ; un ancien run sans P(hausse) n'a que son MCC ou son F1.
    function panelText(m) {
        const has = (key) => m[key] !== null && m[key] !== undefined && m[key] !== "" && Number.isFinite(Number(m[key]));
        const keys = ["AUC_dir", "Brier_up"].filter(has);
        const shown = keys.length ? keys : ["MCC_4cls", "F1_dir"].filter(has).slice(0, 1);
        return shown.map((key) => `${tr("pm_" + key, key)} ${fmt(m[key])}`).join(" · ") || "—";
    }

    function renderResults(data, runId) {
        const best = data.final_best;
        const bestHtml = best
            ? `<div class="best-box">
                 <strong>${tr("results_best_config", "Best config")}</strong> — h=${best.horizon ?? "?"}d
                 ${best.regime ?? ""} N=${best.N ?? "?"} ${best.sampler ?? ""} ${best.algo ?? ""}
                 &rarr; ${panelText(best)}
               </div>`
            : "";

        const downloads = Object.entries(data.artifacts || {})
            .map(([key, _]) => `<a href="/runs/${runId}/download/${key}" download>${labelFor(key)}</a>`)
            .join("");

        const cols = data.leaderboard_columns || [];
        const head = cols.map((c) => `<th data-col="${c}">${c}</th>`).join("");
        // `data-k` = index d'origine, identité stable d'une ligne à travers
        // n'importe quel tri (cf. le FLIP dans `attachSort`).
        const rows = (data.top_rows || [])
            .map((r, i) => `<tr data-k="${i}">${cols.map((c) => `<td>${fmt(r[c])}</td>`).join("")}</tr>`)
            .join("");

        const tunedPart = data.n_tuned_evaluations
            ? fmtStr(tr("results_summary_tuned", " + {n} after tuning"), { n: data.n_tuned_evaluations })
            : "";
        const summary = fmtStr(tr("results_summary", "{n} evaluations{tuned}."), { n: data.n_evaluations, tuned: tunedPart });
        const leaderboardTitle = fmtStr(tr("results_leaderboard", "Leaderboard (top {n}, sortable by column)"),
            { n: (data.top_rows || []).length });

        return `
            <h3>${tr("results_title", "Results")}</h3>
            <p>${summary}</p>
            ${bestHtml}
            ${renderStatsBox(data)}
            <div class="downloads">${downloads}</div>
            <h4>${leaderboardTitle}</h4>
            <div style="overflow-x:auto">
                <table class="leaderboard" id="leaderboard-table">
                    <thead><tr>${head}</tr></thead>
                    <tbody>${rows}</tbody>
                </table>
            </div>
        `;
    }

    // Phase 2 (validité statistique) — holdout / Diebold-Mariano / essais
    // cumulés / PBO, calculés une fois pour la config gagnante (cf.
    // run_manager._summarize_result). Absents (null) si pas de config gagnante
    // ou d'historique insuffisant (holdout désactivé, moins de 10 obs. pour DM...).
    function renderStatsBox(data) {
        const lines = [];

        if (data.holdout && data.holdout.metrics) {
            const h = data.holdout.metrics;
            lines.push(fmtStr(tr("stat_holdout", "Terminal holdout ({n} unseen obs.): {score}"),
                { n: data.holdout.n_test ?? "?", score: panelText(h) }));
        }

        // Phase X5 : deux comparaisons DM (class_specific + common), plutôt
        // qu'une seule baseline "meilleure sur ce fold" toutes classes
        // confondues -- cf. `validation.baseline_by_asset_class`.
        const dm = data.diebold_mariano;
        const renderDmEntry = (entry) => {
            if (!entry || entry.p_value === null || entry.p_value === undefined) return null;
            const significant = entry.p_value < 0.05;
            const key = significant ? "stat_dm_significant" : "stat_dm_not_significant";
            const fallback = significant
                ? "Diebold-Mariano vs {baseline}: p={p} — significant"
                : "Diebold-Mariano vs {baseline}: p={p} — not significant";
            const cls = significant ? "" : ' class="hint"';
            return `<span${cls}>${fmtStr(tr(key, fallback),
                { baseline: entry.baseline || "?", p: fmt(entry.p_value) })}</span>`;
        };
        if (dm) {
            const classLine = renderDmEntry(dm.class_specific);
            if (classLine) lines.push(classLine);
            const commonLine = renderDmEntry(dm.common);
            if (commonLine) lines.push(commonLine);
        }

        if (data.cumulative_trials) {
            lines.push(fmtStr(tr("stat_cumulative_trials", "{n} cumulative trials on this target/horizon (full history)"),
                { n: data.cumulative_trials }));
        }

        const pbo = data.pbo;
        if (pbo && pbo.pbo !== null && pbo.pbo !== undefined) {
            lines.push(fmtStr(tr("stat_pbo", "PBO (backtest overfitting): {pbo} ({n} combinations)"),
                { pbo: fmt(pbo.pbo), n: pbo.n_combinations ?? 0 }));
        }
        // Rapport de correction, C5 : un PBO ponctuel isolé n'est pas
        // interprétable seul (audit : écart-type ~0.16 sur un tirage unique) --
        // toujours afficher l'intervalle de confiance ou le refus explicite à
        // côté, jamais le chiffre nu seul.
        const rel = pbo && pbo.reliability;
        if (rel && rel.ok) {
            lines.push(`<span class="hint">${fmtStr(
                tr("stat_pbo_reliability", "PBO 90% CI (bootstrap, {n} combinations): [{lo}, {hi}] — a single-run PBO is not interpretable in isolation"),
                { n: rel.n_combinations, lo: fmt(rel.ci_low), hi: fmt(rel.ci_high) })}</span>`);
        } else if (rel && !rel.ok) {
            lines.push(`<span class="flag">${rel.message}</span>`);
        }

        if (!lines.length) return "";
        return `<div class="stats-box">${lines.map((l) => `<p>${l}</p>`).join("")}</div>`;
    }

    function attachSort(rows) {
        const table = document.getElementById("leaderboard-table");
        if (!table) return;
        const tbody = table.querySelector("tbody");
        const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");

        table.querySelectorAll("th").forEach((th) => {
            th.addEventListener("click", () => {
                const col = th.dataset.col;
                const asc = th.dataset.sortAsc !== "true";
                th.dataset.sortAsc = asc;
                const sorted = [...rows].sort((a, b) => {
                    const va = a[col], vb = b[col];
                    if (va === vb) return 0;
                    if (va === null || va === undefined) return 1;
                    if (vb === null || vb === undefined) return -1;
                    return asc ? (va > vb ? 1 : -1) : (va < vb ? 1 : -1);
                });
                const cols = Array.from(table.querySelectorAll("thead th")).map((h) => h.dataset.col);

                // FLIP : on relève la position de chaque ligne AVANT de
                // re-rendre, puis on la replace à son ancienne place et on la
                // laisse rejoindre la nouvelle. Sans ça les lignes se
                // téléportent et on perd de vue où la sienne est partie.
                // `data-k` est l'index d'origine : identité stable d'une ligne
                // à travers n'importe quel tri.
                const before = new Map();
                tbody.querySelectorAll("tr[data-k]").forEach((tr) => {
                    before.set(tr.dataset.k, tr.getBoundingClientRect().top);
                });

                tbody.innerHTML = sorted
                    .map((r) => `<tr data-k="${rows.indexOf(r)}">${
                        cols.map((c) => `<td>${fmt(r[c])}</td>`).join("")}</tr>`)
                    .join("");

                if (reduced.matches || !before.size) return;
                tbody.querySelectorAll("tr[data-k]").forEach((tr) => {
                    const prev = before.get(tr.dataset.k);
                    if (prev === undefined) return;
                    const delta = prev - tr.getBoundingClientRect().top;
                    if (!delta) return;
                    tr.style.transform = `translateY(${delta}px)`;
                    requestAnimationFrame(() => {
                        tr.classList.add("flip-move");
                        tr.style.transform = "";
                        tr.addEventListener("transitionend", () => tr.classList.remove("flip-move"),
                                             { once: true });
                    });
                });
            });
        });
    }

    function fmt(v) {
        if (v === null || v === undefined) return "";
        if (typeof v === "number") return Number.isInteger(v) ? v : v.toFixed(4);
        return escapeHtml(String(v));
    }

    function labelFor(key) {
        const labels = {
            leaderboard_csv: tr("artifact_leaderboard_csv", "Leaderboard (CSV)"),
            leaderboard_xlsx: tr("artifact_leaderboard_xlsx", "Leaderboard (Excel)"),
            tuned_csv: tr("artifact_tuned_csv", "Refined configs (CSV)"),
            best_model: tr("artifact_best_model", "Best model (joblib)"),
            best_model_meta: tr("artifact_best_model_meta", "Metadata (JSON)"),
        };
        if (labels[key]) return labels[key];
        // Per-horizon export keys (`best_model_h5`, `best_model_meta_h5`,
        // see worker.py::_summarize_result) -- not in the fixed map above
        // since the horizon varies per run.
        const meta = key.match(/^best_model_meta_h(\d+)$/);
        if (meta) return fmtStr(tr("artifact_best_model_meta_h", "Metadata h={h}d (JSON)"), { h: meta[1] });
        const model = key.match(/^best_model_h(\d+)$/);
        if (model) return fmtStr(tr("artifact_best_model_h", "Model h={h}d (joblib)"), { h: model[1] });
        return key;
    }

    function escapeHtml(s) {
        const div = document.createElement("div");
        div.textContent = s;
        return div.innerHTML;
    }

    // --- file d'attente et run en cours : la carte `machine.js` (commune à ML, DL et RL) les affiche et les pilote ; ici on ne garde que
    // le suivi détaillé du run actif et le nombre de runs déjà en file (récapitulatif de lancement). ---

    function runStatePoll() {
        return window.PatrickMachine ? window.PatrickMachine.refresh() : Promise.resolve();
    }

    if (window.PatrickMachine) {
        window.PatrickMachine.subscribe(function (state) {
            queuedCount = state.queue.length;
            activeJobId = state.active ? state.active.id : null;
            // Le run actif côté serveur a changé (ex : la file a avancé toute seule) : le suivi bascule dessus sans recharger la page.
            if (state.active && state.active.id !== trackedRunId) startTracking(state.active.id);
        });
        window.PatrickMachine.onAction(function () { if (trackedRunId) detailPoll(); });
    }

    // --- soumission du formulaire settings, sans rechargement de page ---

    if (form) {
        form.addEventListener("submit", async (ev) => {
            ev.preventDefault();
            /* Un run engage plusieurs heures de calcul — le contexte produit
               parle de ~380s rien que pour le pool de features, et de runs
               lancés la nuit. Il était déclenché comme un lien : pas de
               confirmation, pas de récapitulatif, pas de rang en file.
               Deux temps désormais, dans la barre elle-même : le premier clic
               déplie ce qui va tourner, le second lance. Pas de fenêtre
               modale — l'action n'a pas besoin d'interrompre, juste d'être
               relue. */
            if (!confirmArmed) { armConfirm(); return; }
            disarmConfirm();
            clearErrors();
            launchBtn.disabled = true;
            try {
                const res = await fetch("/runs", { method: "POST", body: new FormData(form) });
                const data = await res.json();
                if (!res.ok) {
                    showErrors(data.errors || [tr("run_launch_error", "Error launching the run.")]);
                    return;
                }
                // Chaque job posé (un par cible sélectionnée) est 'queued' à cet
                // instant (cf. run_manager.start_run) : le passage à 'running' est
                // décidé par le worker séparé, repéré par le polling périodique de
                // l'état de la file (runStatePoll), jamais ici.
                runStatePoll();
            } catch (e) {
                showErrors([tr("run_launch_error", "Error launching the run.")]);
            } finally {
                launchBtn.disabled = false;
            }
        });
    }

    /* -----------------------------------------------------------------------
       Validation en langue de l'interface.
       Le navigateur affiche ses bulles natives dans la langue du NAVIGATEUR,
       pas dans celle de la page : « Please fill out this field. » apparaissait
       sur une interface en français. On remplace le message, sans toucher à la
       validation elle-même.
       ----------------------------------------------------------------------- */
    if (form) {
        form.addEventListener("invalid", function (ev) {
            const el = ev.target;
            if (!el.setCustomValidity) return;
            if (el.validity.valueMissing) el.setCustomValidity(tr("validation_required", "Ce champ est obligatoire."));
            else if (el.validity.rangeUnderflow || el.validity.rangeOverflow)
                el.setCustomValidity(tr("validation_range", "Valeur hors des bornes autorisées."));
            else if (el.validity.badInput || el.validity.typeMismatch)
                el.setCustomValidity(tr("validation_type", "Format attendu non respecté."));
        }, true);
        // Le message personnalisé colle au champ tant qu'on ne le vide pas :
        // sans ce nettoyage, un champ corrigé resterait invalide.
        form.addEventListener("input", function (ev) {
            if (ev.target.setCustomValidity) ev.target.setCustomValidity("");
        });
    }

    /* -----------------------------------------------------------------------
       Confirmation de lancement, en deux temps et sans fenêtre modale.
       ----------------------------------------------------------------------- */
    var confirmArmed = false;
    var launchBar = launchBtn ? launchBtn.closest(".launch-bar") : null;

    /* Publie la hauteur réelle de la barre collante dans `--launch-bar-h`, que
       `html { scroll-padding-bottom }` consomme. Elle varie de 68 à 165px selon
       l'état armé, la largeur et l'enroulement du récapitulatif : une valeur
       figée dans le CSS aurait été fausse la moitié du temps. */
    if (launchBar && window.ResizeObserver) {
        new ResizeObserver(function (entries) {
            // `contentRect` EXCLUT le remplissage : mesuré, il rendait 35px pour
            // une barre qui en fait 68 — la réserve de défilement valait la
            // moitié de ce qu'il fallait. C'est la boîte de bordure qui compte.
            var box = entries[0].borderBoxSize && entries[0].borderBoxSize[0];
            var h = Math.round(box ? box.blockSize : entries[0].target.getBoundingClientRect().height);
            document.documentElement.style.setProperty("--launch-bar-h", h + "px");
        }).observe(launchBar);
    }
    var launchLabel = launchBtn ? launchBtn.textContent.trim() : "";
    var cancelBtn = null;

    function countList(value) {
        if (!value) return 0;
        return value.split(",").map(function (x) { return x.trim(); }).filter(Boolean).length;
    }

    /* `horizons` est passé de <input type=text> à <select multiple> : sur un
       <select multiple>, `.value` ne renvoie QUE la valeur de la première
       option sélectionnée (comportement DOM standard), jamais la liste
       entière -- exactement le même piège qu'un `<select multiple
       id="target_symbols">` non traité aurait posé. Les trois lectures
       ci-dessous (comptage pour la projection de combinaisons, résumé de
       confirmation, récap de la barre de lancement) passent par
       `selectedOptions` au lieu de `.value`. */
    function selectedValues(el) {
        if (!el) return [];
        if (el.multiple) return Array.prototype.map.call(el.selectedOptions, function (o) { return o.value; });
        return el.value ? [el.value] : [];
    }

    /* Nombre de combinaisons que le scan va évaluer. Calculé, pas estimé :
       c'est le produit des cardinalités que le formulaire porte déjà. Une
       durée en minutes serait une invention — la machine et la cible la
       déterminent, pas le formulaire. */
    function projectedCombinations() {
        if (!form) return null;
        var grid = countList((form.querySelector("[name=n_features_grid]") || {}).value);
        var horizons = selectedValues(form.querySelector("[name=horizons]")).length;
        var regimes = countList((form.querySelector("[name=regimes]") || {}).value);
        var algos = form.querySelectorAll("[name=algos]:checked").length;
        var samplers = form.querySelectorAll("[name=sampler_candidates]:checked").length;
        if (!grid || !horizons || !algos) return null;
        return grid * horizons * Math.max(1, regimes) * algos * Math.max(1, samplers);
    }

    function armConfirm() {
        if (!launchBar || !launchBtn) return;
        confirmArmed = true;
        launchBar.dataset.confirm = "";
        // `#target_symbol` (singulier) a été remplacé par un `<select multiple
        // id="target_symbols">` -- la confirmation doit lister TOUTES les
        // cibles sélectionnées, pas une seule, sans quoi un lancement en batch
        // se confirmerait sur un résumé qui n'en montre qu'une (ou aucune).
        var targetSelect = form.querySelector("#target_symbols");
        var target = targetSelect
            ? Array.prototype.map.call(targetSelect.selectedOptions, function (o) { return window.PatrickNames ? window.PatrickNames.label(o.value) : o.value; }).join(", ") || "?"
            : "?";
        var horizons = selectedValues(form.querySelector("[name=horizons]")).join(", ") || "?";
        var regimes = (form.querySelector("[name=regimes]") || {}).value || "?";
        var algos = Array.prototype.map.call(form.querySelectorAll("[name=algos]:checked"),
            function (el) { return el.value; });
        var targetCount = targetSelect ? targetSelect.selectedOptions.length : 0;
        var schemeSel = form.querySelector("[name=scheme]");
        var scheme = schemeSel && schemeSel.selectedIndex >= 0
            ? schemeSel.options[schemeSel.selectedIndex].textContent.trim() : "?";
        var combos = projectedCombinations();
        var stagedBox = form.querySelector("[name=staged_screening]");
        var finalists = parseInt((form.querySelector("[name=screening_finalists_per_group]") || {}).value, 10) || 1;
        var topK = parseInt((form.querySelector("[name=top_k]") || {}).value, 10) || 1;
        var perHorizon = combos !== null ? combos / Math.max(1, selectedValues(form.querySelector("[name=horizons]")).length) : null;
        var stagedLine = stagedBox && stagedBox.checked && perHorizon !== null
            ? fmtStr(tr("confirm_line_staged", "Dépistage par étapes : les {n} candidats sont testés sur le 1er fold, seuls les {f} meilleur(s) de chaque horizon continuent sur les folds suivants."), { n: perHorizon, f: finalists })
            : tr("confirm_line_exhaustive", "Exploration exhaustive : chaque candidat est évalué sur tous les folds.");
        // L'état des briques de rigueur, à l'instant où le refus coûte encore
        // zéro seconde de calcul. Les nommer seulement dans les blocs repliés
        // ne suffit pas : on confirme sans les avoir rouverts.
        var gates = RIGOR_GATES.map(function (name) {
            var el = form.querySelector('input[type=checkbox][name="' + name + '"]');
            if (!el) return null;
            return tr("gate_" + name, name) + " " + (el.checked ? "ON" : "OFF");
        }).filter(Boolean);
        var bits = [
            fmtStr(tr("confirm_line_target", "Cible {t}, horizons {h}, régimes {r}."),
                { t: target, h: horizons, r: regimes }),
            fmtStr(tr("confirm_line_scheme", "Schéma {s}."), { s: scheme }),
            combos !== null
                ? fmtStr(tr("confirm_line_combos", "{n} combinaisons à évaluer par cible."), { n: combos })
                : tr("confirm_line_combos_unknown", "Nombre de combinaisons non calculable depuis ce formulaire."),
            stagedLine,
            fmtStr(tr("confirm_line_models", "Modèles : {models}. Runs cibles en file : {targets}."),
                { models: algos.join(", ") || "?", targets: targetCount }),
            form.querySelector("[name=tuning_enabled]") && form.querySelector("[name=tuning_enabled]").checked
                ? tr("confirm_line_tuning", "Le tuning Optuna est activé et ajoutera des calculs après le scan.")
                  + " " + fmtStr(tr("confirm_line_topk", "Optuna affinera les {k} meilleure(s) configuration(s) de chaque horizon."), { k: topK })
                : tr("confirm_line_tuning_off", "Le tuning Optuna est désactivé."),
            combos !== null && combos >= 1000
                ? tr("confirm_line_large", "Espace de recherche important : vérifie si toutes les grilles et tous les modèles sont utiles.")
                : "",
            queuedCount > 0
                ? fmtStr(tr("confirm_line_queue", "{n} run(s) déjà en file : celui-ci démarrera après."), { n: queuedCount })
                : tr("confirm_line_queue_free", "Aucun run en file : celui-ci démarre immédiatement."),
        ];
        if (gates.length) {
            bits.push(fmtStr(tr("confirm_line_gates", "Rigueur : {g}."), { g: gates.join(", ") }));
        }
        if (launchRecap) launchRecap.textContent = bits.filter(Boolean).join(" ");
        launchBtn.textContent = tr("btn_confirm_launch", "Confirmer le lancement");
        if (!cancelBtn) {
            cancelBtn = document.createElement("button");
            cancelBtn.type = "button";
            cancelBtn.className = "launch-cancel";
            cancelBtn.addEventListener("click", function () { disarmConfirm(); launchBtn.focus(); });
            launchBar.appendChild(cancelBtn);
        }
        cancelBtn.textContent = tr("btn_cancel", "Annuler");
        cancelBtn.hidden = false;
        launchBtn.focus();
    }

    function disarmConfirm() {
        confirmArmed = false;
        if (launchBar) delete launchBar.dataset.confirm;
        if (launchBtn) launchBtn.textContent = launchLabel;
        if (cancelBtn) cancelBtn.hidden = true;
        refreshRecap();
    }

    /* Toute modification du formulaire désarme la confirmation : sinon on
       confirme un récapitulatif qui ne décrit plus ce qu'on va lancer. */
    if (form) {
        form.addEventListener("input", function () { if (confirmArmed) disarmConfirm(); });
        form.addEventListener("change", function () { if (confirmArmed) disarmConfirm(); });
        document.addEventListener("keydown", function (ev) {
            if (ev.key === "Escape" && confirmArmed) disarmConfirm();
        });
    }

    /* -----------------------------------------------------------------------
       Divulgation progressive : résumé d'état des blocs repliés.

       Un bloc replié qui ne dit rien de son contenu ne réduit pas la charge,
       il la déplace — il faut l'ouvrir pour savoir. Chaque `<details.adv>`
       affiche donc ce que ses contrôles valent réellement : cases cochées,
       valeurs de listes. Sans ça, replier neuf blocs revenait à cacher les
       réglages plutôt qu'à les hiérarchiser.

       Le marqueur « modifié » compare à l'état AU CHARGEMENT de la page, pas
       aux défauts du produit : c'est la seule référence dont le navigateur
       dispose honnêtement. Charger un exemple recharge la page, donc la
       référence se réaligne — ce qui est le comportement voulu.
       ----------------------------------------------------------------------- */
    const advBlocks = Array.from(document.querySelectorAll("details.adv"));
    const advBaseline = new Map();

    function advSignature(block) {
        return Array.from(block.querySelectorAll("input, select, textarea"))
            .map((el) => (el.type === "checkbox" || el.type === "radio" ? String(el.checked) : el.value))
            .join("");
    }

    /* Le libellé d'une case, sans son appel de glossaire. Sans ce nettoyage le
       « i » du bouton `.info-icon` se collait au résumé (« Activéi »,
       « Portes de qualité activési ») : `textContent` d'un label inclut le
       texte de TOUS ses descendants, bouton compris. */
    function labelTextOf(el) {
        const label = el.closest("label");
        if (!label) return el.name;
        const clone = label.cloneNode(true);
        clone.querySelectorAll(".info-icon, input, select, textarea").forEach((n) => n.remove());
        return clone.textContent.replace(/\s+/g, " ").trim();
    }

    /* LES BRIQUES DE RIGUEUR SONT TOUJOURS RENDUES, ON COMME OFF.

       Défaut introduit par le repli du formulaire et rattrapé ici : le résumé
       n'itérait que sur les cases COCHÉES. Or `purge`, `calibration` et
       `stacking` valent `false` par défaut — le mot « purge » n'apparaissait
       donc nulle part, et on pouvait lancer un run sans purge sans l'avoir su,
       sur un produit dont l'argument est que la fuite est structurellement
       empêchée. PRODUCT.md l'interdit en toutes lettres : « aucune ne doit
       devenir un défaut silencieux. »

       Une case ordinaire ne se résume que si elle est cochée — c'est un
       réglage. Une brique de rigueur se résume TOUJOURS — c'est une garantie,
       et son absence est précisément l'information qui compte. */
    const RIGOR_GATES = [
        "data_quality_enabled", "purge", "embargo_enabled",
        "uniqueness_weights", "calibration", "stacking",
    ];

    /* Deux éléments au plus après les briques, puis un compte. Le résumé tient
       sur UNE ligne à côté de son titre : mesuré à trois éléments, « Embargo
       (retire les premières lignes de test après la coupure) » repoussait le
       titre sur une deuxième ligne et le résumé cessait d'être un résumé. */
    const ADV_STATE_MAX = 2;

    /* Coupe sur une frontière de mot plutôt qu'au caractère près : les résumés
       tronquaient en plein mot (« Poids d'unicité / bootstr… »). */
    function ellipsize(text, max) {
        if (text.length <= max) return text;
        const cut = text.slice(0, max);
        const boundary = Math.max(cut.lastIndexOf(" "), cut.lastIndexOf("("), cut.lastIndexOf("/"));
        return (boundary > max * 0.5 ? cut.slice(0, boundary) : cut).trimEnd() + "…";
    }

    function advGates(block) {
        const out = [];
        RIGOR_GATES.forEach((name) => {
            const el = block.querySelector(`input[type=checkbox][name="${name}"]`);
            if (el) out.push({ name: name, on: el.checked });
        });
        return out;
    }

    function advSummaryParts(block) {
        const gateNames = advGates(block).map((g) => g.name);
        const parts = [];
        // Une case sans `value` porte son sens dans son libellé (« Purge »,
        // « Embargo ») ; une case avec `value` porte un nom de famille ou
        // d'algo. Les deux se résument, mais pas par la même chaîne.
        Array.from(block.querySelectorAll("input[type=checkbox]:checked")).forEach((el) => {
            if (gateNames.indexOf(el.name) !== -1) return;   // déjà rendue comme brique
            const v = el.getAttribute("value");
            parts.push(v || labelTextOf(el));
        });
        Array.from(block.querySelectorAll("select")).forEach((sel) => {
            if (sel.selectedIndex >= 0) parts.push(sel.options[sel.selectedIndex].textContent.trim());
        });
        return parts;
    }

    /* Écrit le résumé en NŒUDS, pas en chaîne : l'état d'une brique doit être
       lisible sans lire, donc « OFF » se colore. Construit par le DOM et jamais
       par `innerHTML` — les libellés viennent de la traduction, ils n'ont rien
       à faire dans un analyseur HTML. */
    function writeAdvState(out, block) {
        out.textContent = "";
        const gates = advGates(block);
        gates.forEach((g) => {
            const chip = document.createElement("span");
            chip.className = "adv-gate";
            if (!g.on) chip.dataset.off = "";
            chip.textContent = tr("gate_" + g.name, g.name) + " " + (g.on ? "ON" : "OFF");
            out.appendChild(chip);
        });
        const parts = advSummaryParts(block);
        let text;
        if (!parts.length) {
            if (gates.length) return;   // les briques disent déjà tout
            const n = block.querySelectorAll("input, select, textarea").length;
            text = fmtStr(tr("adv_state_fields", "{n} réglage(s)"), { n: n });
        } else {
            const shown = parts.slice(0, ADV_STATE_MAX).map((x) => ellipsize(x, 26)).join(" · ");
            text = parts.length > ADV_STATE_MAX
                ? shown + " " + fmtStr(tr("adv_state_more", "+{n}"), { n: parts.length - ADV_STATE_MAX })
                : shown;
        }
        const tail = document.createElement("span");
        tail.className = "adv-tail";
        tail.textContent = text;
        out.appendChild(tail);
    }

    function refreshAdvStates() {
        advBlocks.forEach((block) => {
            const out = block.querySelector(".adv-state");
            if (!out) return;
            writeAdvState(out, block);
            const base = advBaseline.get(block);
            if (base !== undefined && advSignature(block) !== base) {
                out.dataset.modified = "";
                out.title = tr("adv_state_modified", "Modifié depuis le chargement de la page");
            } else {
                delete out.dataset.modified;
                out.removeAttribute("title");
            }
        });
    }

    /* Récapitulatif de la barre de lancement : au moment du clic, la cible et
       les horizons sont neuf blocs plus haut et hors du champ de vision. */
    const launchRecap = document.getElementById("launch-recap");
    function refreshRecap() {
        if (!launchRecap || !form) return;
        const target = form.querySelector("#target_symbols");
        const horizons = form.querySelector("[name=horizons]");
        const scheme = form.querySelector("[name=scheme]");
        const bits = [];
        if (target) {
            const selected = Array.from(target.selectedOptions).map((o) => o.value);
            if (selected.length === 1) {
                const label = window.PatrickNames ? window.PatrickNames.label(selected[0]) : selected[0];
                const holder = document.createElement("b");
                holder.textContent = label;
                holder.title = selected[0];
                bits.push(holder.outerHTML);
            }
            else if (selected.length > 1) bits.push(fmtStr(tr("recap_targets_count", "{n} targets"), { n: selected.length }));
        }
        const horizonsVals = selectedValues(horizons);
        if (horizonsVals.length) {
            bits.push(fmtStr(tr("recap_horizons", "horizons {h}"), { h: horizonsVals.join(", ") }));
        }
        if (scheme && scheme.selectedIndex >= 0) bits.push(scheme.options[scheme.selectedIndex].textContent.trim());
        launchRecap.innerHTML = bits.join(" · ");
    }

    // --- aperçu (lecture seule) du nom que le serveur attribuera à chaque
    // cible sélectionnée -- appelle /api/next-run-names, ne réserve rien. ---
    const runNamePreview = document.getElementById("run-name-preview");
    async function refreshRunNamePreview() {
        if (!runNamePreview || !form) return;
        const select = form.querySelector("#target_symbols");
        if (!select) return;
        const selected = Array.from(select.selectedOptions).map((o) => o.value);
        if (!selected.length) {
            runNamePreview.value = "";
            return;
        }
        const params = new URLSearchParams();
        selected.forEach((s) => params.append("target", s));
        try {
            const res = await fetch(`/api/next-run-names?${params}`);
            const names = await res.json();
            runNamePreview.value = selected.map((s) => names[s]).filter(Boolean).join(", ");
        } catch (e) {
            // aperçu best-effort : une panne réseau ne doit pas bloquer le formulaire.
        }
    }

    // --- feature/expanded-horizons : désactive les <option> d'horizon
    // infaisables (historique insuffisant, cf. validation/feasibility.py)
    // pour la/les cible(s) actuellement sélectionnée(s) -- même mécanisme
    // que refreshRunNamePreview ci-dessus (petit endpoint dédié, appelé au
    // chargement et à chaque changement de cible). `disabled`, jamais
    // seulement masqué : une combinaison infaisable reste visible mais non
    // sélectionnable, avec le motif exact en tooltip (`title`). La
    // validation faisant foi reste côté serveur (`forms.build_config_dict`)
    // -- ceci n'est qu'un confort, contournable (JS désactivé, appel direct
    // à l'API) sans jamais laisser passer un run infaisable pour autant. ---
    const horizonsSelect = document.getElementById("horizons");
    async function refreshHorizonFeasibility() {
        if (!horizonsSelect || !form) return;
        const targetSelect = form.querySelector("#target_symbols");
        if (!targetSelect) return;
        const selected = Array.from(targetSelect.selectedOptions).map((o) => o.value);
        if (!selected.length) return;
        const params = new URLSearchParams();
        selected.forEach((s) => params.append("target", s));
        let data;
        try {
            const res = await fetch(`/api/horizon-feasibility?${params}`);
            data = await res.json();
        } catch (e) {
            return; // best-effort : une panne réseau laisse les options telles quelles.
        }
        let deselected = false;
        Array.from(horizonsSelect.options).forEach((opt) => {
            const info = data[opt.value];
            if (info && info.feasible === false) {
                opt.disabled = true;
                opt.title = info.reason || "";
                if (opt.selected) {
                    opt.selected = false;
                    deselected = true;
                }
            } else {
                opt.disabled = false;
                opt.removeAttribute("title");
            }
        });
        if (deselected) refreshRecap();
    }

    if (advBlocks.length || launchRecap) {
        advBlocks.forEach((block) => advBaseline.set(block, advSignature(block)));
        refreshAdvStates();
        refreshRecap();
        if (form) {
            form.addEventListener("change", function () { refreshAdvStates(); refreshRecap(); });
            form.addEventListener("input", refreshRecap);
        }
    }

    const targetSymbolsSelect = document.getElementById("target_symbols");
    if (targetSymbolsSelect) {
        targetSymbolsSelect.addEventListener("change", refreshRunNamePreview);
        targetSymbolsSelect.addEventListener("change", refreshHorizonFeasibility);
        refreshRunNamePreview();
        refreshHorizonFeasibility();
    }

    /* Les lignes de « plus fortes variations » posent leur symbole dans le
       champ Cible. Un symbole absent de la liste des cibles ne peut pas être
       choisi : on le dit au lieu d'échouer en silence. */
    /* L'appel de note suit la méthode choisie : une définition n'a d'intérêt
       que pour la méthode active. */
    const selectionInfo = document.getElementById("selection-method-info");
    const selectionSelect = form ? form.querySelector("[name=selection_method]") : null;
    if (selectionInfo && selectionSelect) {
        selectionSelect.addEventListener("change", function () {
            const m = selectionSelect.value;
            const btn = selectionInfo.querySelector(".info-icon");
            if (!btn) return;
            btn.dataset.term = m;
            btn.dataset.termLabel = m.toUpperCase();
            btn.setAttribute("aria-label", fmtStr(tr("glossary_open_aria", "Définition : {term}"),
                { term: m.toUpperCase() }));
        });
    }

    if (window.INITIAL_RUN_ID) {
        startTracking(window.INITIAL_RUN_ID);
    }

})();

/* Page « Lancer » : le benchmark n'a de sens que pour une cible alpha. */
(function () {
    "use strict";
    var kind = document.getElementById("target_kind"), field = document.getElementById("benchmark-field");
    if (!kind || !field) return;
    function sync() { field.hidden = kind.value !== "alpha"; }
    kind.addEventListener("change", sync);
    sync();
})();

/* Page « Lancer » : le critère de la valeur exacte n'apparaît que pour cet objectif ; l'empilement et les sur-échantillonneurs
   n'existent pas pour un régresseur (le serveur refuse l'empilement et ne garde que « none »). */
(function () {
    "use strict";
    var task = document.getElementById("task"), field = document.getElementById("value-criterion-field");
    if (!task || !field) return;
    function sync() {
        var value = task.value === "value";
        field.hidden = !value;
        var dist = document.getElementById("value-distribution-field");     // I27
        if (dist) dist.hidden = !value;
        var stack = document.querySelector('input[name="stacking"]');
        if (stack) { if (value) stack.checked = false; stack.disabled = value; }
    }
    task.addEventListener("change", sync);
    sync();
})();

/* Page « Lancer » : grise les cibles dont l'historique est plus court que « Historique minimum (années) ». La première
   date connue de chaque cible est posée par le serveur (`data-first`) : aucun appel réseau, et le grisé suit la valeur
   saisie en direct. La validation qui fait foi reste côté serveur (`forms.build_config_dict`). */
(function () {
    "use strict";
    var select = document.getElementById("target_symbols");
    var input = document.querySelector("input[name=min_history_years]");
    var note = document.getElementById("target-greyed-note");
    if (!select || !input) return;
    function fmt(text, vars) {
        return window.PatrickPlural(String(text), vars).replace(/\{(\w+)\}/g, function (_, k) { return vars[k] !== undefined ? vars[k] : "{" + k + "}"; });
    }
    function refresh() {
        var years = parseFloat(input.value);
        if (!isFinite(years) || years <= 0) return;
        var threshold = Date.now() - years * 365.25 * 86400000;
        var greyed = 0, deselected = false;
        Array.prototype.forEach.call(select.options, function (opt) {
            var first = opt.dataset.first;
            if (!first) return;
            var tooShort = Date.parse(first) > threshold;
            opt.classList.toggle("target-short", tooShort);
            opt.disabled = tooShort;
            if (tooShort) {
                greyed += 1;
                opt.title = fmt((window.I18N || {}).target_short_history || "insufficient history: since {first}, {years} years required",
                                { first: first, years: years });
                if (opt.selected) { opt.selected = false; deselected = true; }
            } else {
                opt.removeAttribute("title");
            }
        });
        if (note) {
            note.textContent = greyed ? fmt((window.I18N || {}).target_greyed_count || "{n} target(s) greyed out: history under {years} years",
                                            { n: greyed, years: years }) : "";
        }
        if (deselected) select.dispatchEvent(new Event("change", { bubbles: true }));
    }
    input.addEventListener("input", refresh);
    refresh();
})();
