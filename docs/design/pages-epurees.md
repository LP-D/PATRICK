# Pages épurées : une ligne d'abord, le détail et les actions à la demande

Date : 2026-12-26. Statut : proposée. Code : `templates/runs.html`, `static/runs_panel.js`, `_pred_cell.html`, `_predictions_body.html`, `reel.html`,
`_health_rows.html`, `_launch_batches.html`, `universe.html`, `run_detail.html`, `webapp/app.py`. S'appuie sur l'ADR 0052.
Tests : `test_history_*.py`, `test_predictions_page.py`, `test_live_board.py`, `test_health_*.py`, `test_value_launch.py`, `test_data_freshness_page.py`.

## Contexte

- L'Historique répétait quatre icônes et un formulaire par run (128 Ko pour 36 runs) ; ses filtres poussaient le tableau sous la ligne de flottaison.
- `/universe` envoyait 474 lignes de 21 classes d'un coup (324 Ko, 8 231 éléments), `/ml` 229 Ko dont un tiers d'espaces d'indentation.
- Une case de prédiction ne disait pas sa probabilité, et rien ne distinguait un score brut d'une probabilité calibrée.

## Décision

1. **Filtres** : recherche et ordre sur une ligne, le reste dans un panneau fermé. Chaque filtre actif est une puce à retirer.
2. **Ligne de run** : le titre est la cible et l'horizon ; la date et le nom dessous. L'identifiant apparaît au survol et au focus, et reste lu par un
   lecteur d'écran.
3. **Un seul menu d'actions par page**, ouvert par le bouton de la ligne, au lieu d'une copie par ligne.
4. **P(hausse)** : une barre et un pourcentage si le modèle est calibré ; sinon une barre hachurée et le mot « score », jamais un pourcentage. Une
   prédiction d'avant ce champ ne montre rien.
5. **Horizons vides masqués par section**, et nommés sous le tableau.
6. **Santé** : une phrase et un bouton par contrôle ; la marche à suivre, les listes et l'historique sont dans « Détail ».
7. **À l'ouverture seulement** : le tableau d'une classe de `/universe`, les lots de la valeur exacte.
8. **`{% filter squeeze %}`** retire l'indentation des gabarits sur `/ml`, `/dl`, `/rl` et l'Historique, sans changer le rendu.

## Écarté

- Charger à la demande les réglages avancés de `/ml` : le formulaire doit partir complet, et `app.js` lit et restaure ces champs (profils, duplication
  d'un run). Un lancement fait avant leur arrivée partirait avec d'autres réglages que ceux affichés. Leur poids utile est de 45 Ko.

## Conséquences

- La recherche du navigateur (Ctrl+F) ne trouve une série de `/universe` qu'une fois sa classe ouverte ; la recherche Ctrl+K la trouve toujours.
- Sans JavaScript, les blocs demandés à l'ouverture restent vides.
