/* IV6 : « Depuis ma dernière visite » (Synthèse). Ce navigateur retient quand la Synthèse a été ouverte ; après une demi-heure sans y revenir,
   la prochaine ouverture est une nouvelle visite et l'encadré raconte ce qui a changé depuis la précédente. Recharger la page ne change pas la
   date. À la toute première visite, il n'y a rien à comparer : l'encadré reste caché. Chargé avant lazy.js, qui remplit le bloc. */
(function () {
    "use strict";
    var KEY = "patrick-last-visit", GAP_MS = 30 * 60000;
    var box = document.getElementById("since-visit");
    if (!box) return;
    var now = Date.now(), past = {};
    try { past = JSON.parse(window.localStorage.getItem(KEY) || "null") || {}; } catch (e) { past = {}; }
    var seen = Number(past.seen) || 0;
    var since = seen && now - seen > GAP_MS ? seen : (Number(past.since) || 0);
    try { window.localStorage.setItem(KEY, JSON.stringify({ seen: now, since: since })); } catch (e) { /* stockage bloqué : pas d'encadré la prochaine fois */ }
    if (!since || since > now) return;
    var block = box.querySelector("[data-since-url]");
    block.setAttribute("data-lazy-url", block.getAttribute("data-since-url") + "?depuis=" + encodeURIComponent(new Date(since).toISOString()));
    box.hidden = false;
})();
