/* Page Macro : bouton « Calculer / Actualiser » du tableau FRED contre ALFRED. Lance le calcul (arrière-plan), suit sa progression,
   puis recharge le fragment. Délégation d'événements : le fragment arrive après l'affichage (lazy.js). */
(function () {
    "use strict";
    var I = window.I18N || {};
    var watching = null;

    function block() { return document.querySelector("#alfred-vs-fred") && document.querySelector("#alfred-vs-fred").closest(".lazy-block"); }

    // Ligne d'avancement du fragment ; avant le premier calcul il n'y en a pas encore : elle est créée sous le bouton.
    function say(text) {
        var line = document.querySelector("#alfred-progress"), btn = document.querySelector("#alfred-refresh");
        if (!line && btn) {
            line = document.createElement("p");
            line.id = "alfred-progress";
            line.className = "hint";
            line.setAttribute("role", "status");
            btn.insertAdjacentElement("afterend", line);
        }
        if (line) line.textContent = text || "";
    }

    function reload() {
        var host = block();
        if (!host) return;
        var lang = new URLSearchParams(window.location.search).get("lang");
        fetch("/fragments/macro-alfred" + (lang ? "?lang=" + encodeURIComponent(lang) : ""), { credentials: "same-origin" })
            .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.text(); })
            .then(function (html) { host.innerHTML = html; poll(); })
            .catch(function () { say(I.watch_lost); });
    }

    function poll() {
        var section = document.querySelector("#alfred-vs-fred");
        if (!section || section.dataset.running !== "1" || watching) return;
        var first = document.querySelector("#alfred-progress"), counting = first ? first.textContent : "";
        watching = window.PatrickWatch.start({
            url: "/api/macro/alfred-status", every: 3000,
            read: function (s) {
                if (s.total) say(counting.replace(/\d+ \/ \d+|\d+\/\d+/, s.done + " / " + s.total));
                if (s.running) return true;
                watching = null;
                reload();
                return false;
            },
            miss: function (n, max) { say(window.PatrickKit.fill(I.watch_retry, { n: n, max: max })); },
            back: function () { say(counting); },
            lost: function () { watching = null; say(I.watch_lost); }
        });
    }

    document.addEventListener("click", function (event) {
        var btn = event.target.closest && event.target.closest("#alfred-refresh");
        if (!btn || btn.disabled) return;
        var label = btn.textContent;
        btn.disabled = true;
        btn.textContent = btn.dataset.labelRunning || btn.textContent;
        fetch(btn.dataset.url, { method: "POST", credentials: "same-origin" }).then(function (r) {
            if (!r.ok) throw new Error("HTTP " + r.status);
            reload();
        }).catch(function (e) {
            btn.disabled = false;
            btn.textContent = label;
            say(window.PatrickKit.fill(I.watch_start_failed, { e: e.message }));
        });
    });
    document.addEventListener("patrick:content", poll);
})();
