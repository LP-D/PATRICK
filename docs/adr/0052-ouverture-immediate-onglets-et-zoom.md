# ADR 0052 — Ouverture immédiate des pages, onglets entre pages sœurs, zoom de tous les graphiques

Date : 2026-12-25. Statut : proposée. Code : `webapp/instant.py`, `templates/_instant_page.html`, `templates/_bare.html`,
`nav_registry.PAGE_TABS`, `static/svg_zoom.js`, `static/analysis_kit.js` (`plot`), `static/lazy.js`, `rl/history.py` appelé avec une limite.
Tests : `tests/webapp/test_instant_pages.py`, `test_nav_registry.py`, `test_svg_zoom.py`, `tests/js/svg_zoom.test.js`.

## Contexte

- Quelques pages faisaient attendre un écran blanc de 0,5 à 4,4 s sur la vraie base (`/rl`, `/analysis`, `/reel`, `/audit-fuite`, `/runs`).
- Neuf pages parlaient de quatre sujets, avec chacune son entrée de menu ; le Vocabulaire répétait le Dictionnaire.
- Les graphiques `chart_kit.js` se zoomaient, sauf huit où le zoom était coupé. Ceux d'`analysis_kit.js` et les SVG du serveur étaient figés.

## Décision

1. **Cadre d'abord.** Sur les pages lourdes, la navigation reçoit tout de suite le menu, le titre et une zone d'attente ; le corps vient de la même
   adresse avec `?corps=1`. Le cadre n'est servi qu'à une vraie navigation (`Sec-Fetch-Dest: document` ou `iframe`) : un script, un test ou un
   lecteur sans cet en-tête reçoit la page entière.
2. **Un bloc lent ne retient pas sa page.** Derniers lancements, liste complète des modèles et preuves statistiques se chargent après. Les preuves
   statistiques deviennent une vue gardée (`stat-evidence`).
3. **Préchargement au survol** des liens de navigation et des fiches de cible (Speculation Rules, `prefetch` seulement : aucun script exécuté).
4. **Onglets entre pages sœurs.** Une entrée de menu par sujet, les autres pages en onglets. Toutes les adresses restent ; `/vocabulary`
   redirige vers le Dictionnaire.
5. **Même zoom partout** : glisser pour agrandir, Ctrl + molette, Maj + glisser pour déplacer, double-clic ou bouton pour revenir. Boutons
   utilisables au clavier. Dans `analysis_kit.js` les axes sont redessinés, et un axe du temps grossit seul. Un SVG du serveur grossit en entier.
   Un nouveau SVG `role="img"` doit entrer dans `CHARTS` (`svg_zoom.js`) : un test le vérifie.

## Conséquences

- Le temps total de calcul d'une page à cadre ne baisse pas ; c'est l'attente devant un écran blanc qui disparaît.
- Une page à cadre fait deux requêtes. Sans JavaScript, son corps ne s'affiche pas.
- Sur l'analyse d'un run, glisser choisit toujours une période : le zoom y passe par la molette et les boutons.
- Restent orphelins, à supprimer sur accord : `templates/vocabulary.html`, `static/vocabulary.js` et leurs textes.
