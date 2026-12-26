/* Suivi périodique d'un calcul du serveur, le même pour toutes les pages (PE2, docs/design/suivi-et-vitesse-ressentie.md). Exposé : `window.PatrickWatch.start(options)`.
   - une question à la fois : la suivante part `every` millisecondes après la réponse, jamais avant ;
   - onglet caché : plus aucun appel ; au retour sur l'onglet, une question part tout de suite ;
   - panne (réseau, réponse HTTP en erreur, 20 s sans réponse) : nouvel essai, chaque fois deux fois plus tard ; après `retries` essais
     ratés de suite, le suivi s'arrête et `lost` le dit.
   Options : url (texte ou fonction), every (ms ou fonction), read(données) (renvoie `false` pour finir), now (demander tout de suite),
   retries (3 ; Infinity = sans fin), miss(essai, maximum), back() (première réponse après une panne), lost(erreur). */
(function (root) {
    "use strict";
    var TIMEOUT_MS = 20000, SLOWEST_MS = 30000;

    function valueOf(x) { return typeof x === "function" ? x() : x; }

    function start(o) {
        var doc = root.document, retries = o.retries === undefined ? 3 : o.retries;
        var timer = null, busy = false, stopped = false, misses = 0;

        function later(ms) {
            root.clearTimeout(timer);
            timer = stopped || doc.hidden ? null : root.setTimeout(ask, ms);
        }
        function stop() {
            stopped = true;
            root.clearTimeout(timer);
            doc.removeEventListener("visibilitychange", seen);
        }
        function seen() {
            if (doc.hidden) root.clearTimeout(timer);
            else ask();
        }
        function ask() {
            if (busy || stopped) return;
            busy = true;
            root.clearTimeout(timer);
            var ctrl = root.AbortController ? new root.AbortController() : null;
            var guard = ctrl ? root.setTimeout(function () { ctrl.abort(); }, TIMEOUT_MS) : null;
            root.fetch(valueOf(o.url), { credentials: "same-origin", cache: "no-store", headers: { Accept: "application/json" }, signal: ctrl ? ctrl.signal : undefined })
                .then(function (r) {
                    if (!r.ok) throw new Error("HTTP " + r.status);
                    return r.json();
                })
                .then(function (data) { root.clearTimeout(guard); answered(data); }, function (e) { root.clearTimeout(guard); missed(e); });
        }
        function answered(data) {
            busy = false;
            if (stopped) return;
            var again = true;
            try {
                if (misses && o.back) o.back();
                misses = 0;
                again = o.read(data) !== false;
            } finally {
                if (again) later(valueOf(o.every)); else stop();
            }
        }
        function missed(error) {
            busy = false;
            if (stopped) return;
            misses += 1;
            if (misses > retries) {
                stop();
                if (o.lost) o.lost(error);
                return;
            }
            if (o.miss) o.miss(misses, retries);
            later(Math.min(SLOWEST_MS, valueOf(o.every) * Math.pow(2, Math.min(misses, 10))));
        }

        doc.addEventListener("visibilitychange", seen);
        if (o.now && !doc.hidden) ask(); else later(valueOf(o.every));
        return { stop: stop };
    }

    root.PatrickWatch = { start: start };
})(typeof window !== "undefined" ? window : globalThis);
