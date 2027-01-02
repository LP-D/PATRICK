/* IV7 : niveau de réglage du lancement (/ml, /dl), Rapide, Réglé ou Expert, retenu dans ce navigateur. Un niveau ne fait que montrer ou masquer
   (feuille de style, `data-mode` du formulaire) : aucune valeur ne change et un champ masqué est envoyé quand même. Un réglage masqué qui
   n'est plus à sa valeur par défaut (run dupliqué, profil) reste affiché : on ne lance pas un modèle relatif sans le voir. */
(function () {
    "use strict";
    var KEY = "patrick-launch-settings-mode", LEVELS = ["quick", "tuned", "expert"];
    var form = document.getElementById("run-form"), group = document.getElementById("settings-level"), hint = document.getElementById("settings-mode-hint");
    if (!form || !group) return;
    function buttons() { return Array.prototype.slice.call(group.querySelectorAll("button")); }
    function show(level) {
        form.dataset.mode = level;
        buttons().forEach(function (b) {
            var on = b.dataset.level === level;
            b.classList.toggle("active", on);
            b.setAttribute("aria-pressed", String(on));
            if (on && hint) hint.textContent = b.dataset.hint;
        });
    }
    function markChanged() {
        form.querySelectorAll("label[data-default]").forEach(function (label) {
            var field = label.querySelector("select, input"), value = field.value, usual = label.dataset.default;
            label.classList.toggle("is-changed", value !== usual && !(value.trim() !== "" && Number(value) === Number(usual)));
        });
    }
    var saved = null;
    try { saved = localStorage.getItem(KEY); } catch (e) { /* stockage indisponible : niveau Rapide */ }
    if (saved === "simple") saved = "tuned";                     // ancien choix « réglages essentiels » : Réglé montre tout ce qu'il montrait
    show(LEVELS.indexOf(saved) >= 0 ? saved : "quick");
    markChanged();
    form.addEventListener("change", markChanged);
    buttons().forEach(function (b) {
        b.addEventListener("click", function () {
            show(b.dataset.level);
            try { localStorage.setItem(KEY, b.dataset.level); } catch (e) { /* le choix vaut pour cette page */ }
        });
    });
})();
