"""Textes du suivi des calculs dans le navigateur (`static/watch.js`, docs/design/suivi-et-vitesse-ressentie.md), les mêmes pour toutes les pages."""
from __future__ import annotations

BROWSER_STRINGS: dict[str, dict[str, str]] = {
    "watch_retry": {"fr": "Le serveur ne répond pas, nouvel essai ({n} sur {max})…", "en": "The server is not responding, trying again ({n} of {max})…"},
    "watch_lost": {"fr": "Suivi interrompu : le serveur ne répond plus. Le calcul continue peut-être : recharge la page pour revoir où il en est.",
                   "en": "Tracking stopped: the server no longer responds. The computation may still be running: reload the page to see where it stands."},
    "watch_start_failed": {"fr": "Le calcul n'a pas démarré ({e}).", "en": "The computation did not start ({e})."},
    "results_code_failed": {"fr": "L'affichage des résultats n'a pas pu être chargé. Vérifie que le serveur tourne, puis recharge la page.",
                            "en": "The results display could not be loaded. Check that the server is running, then reload the page."},
}
BROWSER_JS_KEYS = tuple(BROWSER_STRINGS)

# Vitesse ressentie (`static/vitals.js`), affichée par /diagnostics.
VITALS_STRINGS: dict[str, dict[str, str]] = {
    "vt_title": {"fr": "Vitesse ressentie", "en": "Perceived speed"},
    "vt_hint": {"fr": "Mesurée dans ce navigateur à chaque ouverture de page, gardée ici et jamais envoyée. Affichage : temps jusqu'au plus gros élément visible. "
                      "Réaction : le plus long délai après un clic ou une touche. « 3 sur 4 » : trois ouvertures sur quatre font au moins aussi bien.",
                "en": "Measured in this browser each time a page opens, kept here and never sent. Display: time until the largest visible element. "
                      "Response: the longest delay after a click or a key press. “3 in 4”: three openings out of four do at least as well."},
    "vt_version": {"fr": "Version", "en": "Version"},
    "vt_page": {"fr": "Page", "en": "Page"},
    "vt_n": {"fr": "Ouvertures", "en": "Openings"},
    "vt_lcp50": {"fr": "Affichage, médiane", "en": "Display, median"},
    "vt_lcp75": {"fr": "Affichage, 3 sur 4", "en": "Display, 3 in 4"},
    "vt_react": {"fr": "Réaction, 3 sur 4", "en": "Response, 3 in 4"},
    "vt_server": {"fr": "Dont serveur, médiane", "en": "Server share, median"},
    "vt_empty": {"fr": "Aucune mesure pour l'instant : elles s'ajoutent quand tu quittes une page.", "en": "No measurement yet: they are added when you leave a page."},
    "vt_clear": {"fr": "Effacer les mesures", "en": "Clear measurements"},
}
VITALS_JS_KEYS = tuple(k for k in VITALS_STRINGS if k not in ("vt_title", "vt_hint"))
