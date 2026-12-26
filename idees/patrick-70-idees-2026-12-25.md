# PATRICK : 70 idées (25/12/2026)

Rédigé à partir de `origin/main` (e538d78f, PR 236). Suite des listes du 24/11, du 25/11, du 04/12 (200) et du 23/12 (300). Écarté aussi : ce que la branche
`feat/audit-ui-rl-vitesse` est en train de faire (pages instantanées, zoom des graphiques, onglets, page RL).

**Preuve**

- **[V]** : constaté dans le code ou à l'écran (base de démonstration, 1440 × 900 et 375 × 812). À reproduire par un test avant de corriger.
- **[A]** : vient de l'audit du 25/12 ou des documents du dépôt, non revérifié ce jour.
- **[S]** : gain non démontré. Mesurer d'abord, garder seulement si la mesure est bonne.
- **–** : proposition raisonnable, sans mesure.

**Effort** : P (petit), M (moyen), G (grand). Chemins relatifs à `patrick/patrick/`, sauf mention contraire.

**Trois catégories proches** : *optimisation* = calcul et stockage ; *efficacité* = temps de travail (CI, outils, dépôt) ; *performances* = attente devant l'écran.

## 1. Visuel

| # | Idée | Où | Preuve | Effort |
|---|---|---|---|---|
| VI1 | Historique : replier les filtres en une ligne avec des puces pour ceux qui sont actifs. Aujourd'hui le tableau commence aux deux tiers de l'écran | `webapp/templates/runs.html` | [V] | M |
| VI2 | Historique sur téléphone : filtres dans un panneau à ouvrir. Le premier écran ne montre aucun run | `webapp/templates/runs.html` | [V] | M |
| VI3 | Historique : titre de ligne = cible, horizon et date, identifiant au survol. Aujourd'hui on lit « d… » ou « demo_MC… » | `webapp/templates/runs.html` | [V] | P |
| VI4 | Prédictions : écrire P(hausse) avec une petite barre dans la case. Le texte « Hausse forte » se répète et le chiffre n'est visible qu'au survol | `webapp/templates/_pred_cell.html` | [V] | M |
| VI5 | Prédictions : masquer dans chaque section les horizons sans aucun modèle (colonnes 2j, 3j et 7j vides à l'écran) | `webapp/templates/` (Prédictions) | [V] | P |
| VI6 | Résultat réel : courbe hebdomadaire avec sa bande d'incertitude au-dessus du tableau, qui n'est fait que de chiffres | `webapp/templates/reel.html` | [V] | M |
| VI7 | Santé : une phrase et un bouton par contrôle, détail replié. La colonne « Constat » empile jusqu'à quatre lignes en gras | `webapp/templates/_health_checks.html` | [V] | P |
| VI8 | Page d'un run : dire la cible et l'horizon une seule fois (fil d'Ariane, bandeau, titre et sous-titre les répètent) et déplacer la liste « Termes » en bas | page d'un run | [V] | P |
| VI9 | Lots prêts à lancer : barre d'avancement à la place de « 148 cibles · 146 jamais lancées » | `webapp/launch_batches.py` et son gabarit | [V] | P |
| VI10 | Stratégies : barre de lancement fixe réduite à une ligne. Elle cache le début du bloc « Stratégie » en 1440 × 900 | `webapp/static/strategies.js` | [V] | P |

## 2. Quant

| # | Idée | Où | Preuve | Effort |
|---|---|---|---|---|
| QT1 | Sharpe déflaté corrigé de l'autocorrélation. L'intervalle du Sharpe l'est déjà (Lo, Newey-West), mais le DSR garde l'erreur-type indépendante alors que les tranches se recouvrent | `validation/dsr.py` (`_sharpe_std_error`) | [V] | M |
| QT2 | Résultat réel : intervalle par blocs de semaines. Celui de Wilson compte chaque prédiction comme indépendante ; `live_edge.py` corrige déjà ce point ailleurs | `tracking/live_board.py` (`wilson`) | [V] | M |
| QT3 | Comparer en réel deux décisions : la classe la plus probable (utilisée) et P(hausse) face à sa médiane récente (utilisée pour les mesures de sélection) | `validation/direction.py`, `tracking/live_board.py` | [V] écart, [S] gain | M |
| QT4 | Black-Litterman contre la référence HRP, hors échantillon et frais compris. La comparaison est notée « reste à faire » dans le module | `tracking/black_litterman.py` | [V] | G |
| QT5 | Température contre isotone sur de vraies données. Sur données synthétiques, l'isotone dégrade le Brier de 0,005 à 0,020 | `models/calibration.py` | [A] | M |
| QT6 | Régime propre à l'Europe pour les fonds PEA. Le régime actuel ne lit que le VIX et le S&P 500 | `fund/regime.py` | [V] | M |
| QT7 | Exposition réduite en régime de stress : Sharpe et repli maximal des fonds avec et sans, sur le même historique | `fund/regime.py`, `fund/systematic.py` | [S] | M |
| QT8 | Zone sans ordre : ne changer une position que si le score net dépasse le coût d'un aller-retour | `fund/systematic.py`, `fund/signal_score.py` | [S] | M |
| QT9 | Parité de risque qui tient compte du sens des positions. La covariance traite tout comme acheteur | `fund/risk_parity.py` | [V] | M |
| QT10 | Relever l'écart achat-vente chaque jour en séance pendant un mois, puis décider si les médianes posées à la main tiennent | `fund/spread_check.py` | [V] | P |

## 3. Correction

| # | Idée | Où | Preuve | Effort |
|---|---|---|---|---|
| CO1 | Le repli maximal ignore une perte dès le premier jour : la courbe commence après le premier rendement. Rendements −10 %, +2 %, +3 % : repli affiché 0 % au lieu de −10 %. Le rendement annualisé perd aussi ce premier jour | `simulate/engine.py`, `simulate/portfolio.py`, `rl/metrics.py` | [V] reproduit | P |
| CO2 | Le cache des variables ne voit pas un changement de code dans huit modules qui l'alimentent (contexte actions et crypto, entre marchés, calendrier, coupe transversale, COT, surprises macro, `fracdiff`) : après un correctif, l'ancien pool est resservi. Leur donner une empreinte à part, comme `optional_families` | `features/pool_cache.py`, `pipeline/identity.py` | [V] | M |
| CO3 | Restaurer les 1 577 champions sans fichier de modèle sur ce PC, avant la publication complète du 22/01/2027 | `patrick champions restore-models` | [A] | P |
| CO4 | Des chemins de modèles sont enregistrés en relatif : ils dépendent du dossier de lancement. Les résoudre depuis la racine de données | `live/refresh.py`, `live/predict.py` | [V] | M |
| CO5 | Le compactage annonce « OK » pendant une sauvegarde : ajouter ce contrôle | `storage/cli.py` (`_why_not_now`) | [V] | P |
| CO6 | Black-Litterman prend la dernière P(hausse) de n'importe quel run de la cible, pas celle du champion | `tracking/black_litterman.py` (`latest_calibrated_p_up`) | [V] | P |
| CO7 | Black-Litterman à une date passée utilise quand même les probabilités d'aujourd'hui : `as_of` ne filtre que les cours | `tracking/black_litterman.py` (`bl_overview`) | [V] | P |
| CO8 | Résumé du matin : écarter les signaux trop vieux. Un modèle arrêté y reste classé par conviction, seule sa date le trahit | `live/morning.py` | [V] | P |
| CO9 | Résumé du matin : le sens vient de la classe, le classement de P(hausse). Les deux peuvent se contredire sur une même ligne | `live/morning.py` | [V] | P |
| CO10 | Actualités, résultats et macro : une seule erreur réseau arrête le suivi du calcul. Réessayer trois fois, puis le dire | `webapp/static/news.js`, `earnings.js`, `macro_alfred.js` | [V] | P |

## 4. Optimisation

| # | Idée | Où | Preuve | Effort |
|---|---|---|---|---|
| OP1 | Compacter la base : 80 % de pages libres, environ 61 Go à récupérer. Après CO5 et une sauvegarde vérifiée | `patrick storage vacuum` | [A] | P |
| OP2 | Pools de variables prolongés de la dernière barre au lieu d'être refaits : la clé contient tout l'historique, donc une barre de plus rend le pool inutile | `features/pool_cache.py` | [V] cause, [S] gain | G |
| OP3 | Taux de réussite du cache par étape, cumulé sur 30 jours, puis plafond ajusté. Le chiffre n'est écrit que dans le journal du worker | `features/pool_cache.py` (`take_stats`), `system/worker.py` | [V] | P |
| OP4 | Mesurer l'option de cache en 32 bits (déjà codée, éteinte) : place gagnée et écart sur 20 modèles | `features/pool_cache.py` | [V] existe, [S] gain | P |
| OP5 | Essayer une nuit entière avec deux passes. Mesuré en petit : 74 s au lieu de 118 pour 6 modèles | `live/second_pass.py`, réglage `night_passes` | [V] éteint, [S] gain | P |
| OP6 | Paralléliser le diagnostic du holdout et l'export des modèles : 16 % du temps en walk-forward | `pipeline/engine.py`, `tracking/holdout_diagnostic.py` | [A] | M |
| OP7 | Chronométrer 1, 2 et 4 processus machine au repos, puis fixer les valeurs par défaut | `pipeline/parallel.py`, `features/parametric_parallel.py` | [A] | P |
| OP8 | Choix des modèles des fonds : garder en mémoire ceux qui n'ont pas de holdout, relus à chaque passe (étape d'environ 2 min) | `fund/selection.py` | [A] | P |
| OP9 | Borner le cache mémoire des vues : il garde une entrée et un verrou par run consulté, sans jamais en retirer | `tracking/memo.py` | [V] | P |
| OP10 | Connexion en lecture seule pour les pages qui n'écrivent rien : elle évite les contrôles de schéma refaits à chaque ouverture | `tracking/db.py` (`connect`) | [V] cause, [S] gain | M |

## 5. Propreté du code

| # | Idée | Où | Preuve | Effort |
|---|---|---|---|---|
| PR1 | Découper les deux plus longues fonctions : `register` des fonds (647 lignes) et des analyses (588 lignes) | `webapp/routes/fund.py`, `webapp/routes/analysis.py` | [V] | M |
| PR2 | Finir le découpage de `engine.py` (2 971 lignes), en commençant par faire viser aux tests les modules de destination | `pipeline/engine.py` | [V] | G |
| PR3 | Une seule définition de « hausse » : le couple (2, 3) est redéfini dans cinq modules, et la règle s'écrit tantôt `y_pred >= 2`, tantôt `round(y_pred) >= 2` | `models/calibration.py`, `simulate/engine.py`, `fund/signal_score.py`, `tracking/side_hits.py`, `validation/meta_labeling.py` | [V] | P |
| PR4 | Une seule constante de 252 séances : `core/perf.py` porte la référence, une dizaine de modules la réécrivent | `strategylab/`, `rl/`, `wealth/`, `tracking/` | [V] | P |
| PR5 | Un module JavaScript commun pour `fmt`, `pct`, `num`, `esc` et `h` : `fmt` est défini dans au moins huit fichiers | `webapp/static/` | [V] | M |
| PR6 | Remplacer les fonctions échangées à l'import (`hurst_fast`, `kalman_fast`…) par des appels directs, à faire avec CO2 pour ne vider le cache qu'une fois | `features/__init__.py` | [V] | M |
| PR7 | Couper les dépendances du calcul vers l'interface : `fund`, `live`, `tracking`, `text` et `analysis` importent `webapp`. Ajouter un test qui l'interdit | `fund/regime.py`, `tracking/launch_advice.py`, `live/refresh.py`… | [V] | M |
| PR8 | Remplacer les `print` par le journal : 49 dans `engine.py`, 23 dans `worker.py`, 19 dans `ingest.py` | `pipeline/`, `system/`, `data/` | [V] | P |
| PR9 | Renommer selon leur sujet les tests nommés d'après un paquet (`test_drift_packet8.py`, `test_packet12_global_display.py`) | `patrick/tests/` | [V] | P |
| PR10 | Trancher sur le code gardé sans usage : API `/api/phase9` sans page, fonctions de `tracking/db.py` sans appelant | `webapp/routes/phase9.py`, `tracking/db.py` | [V] | P |

## 6. Efficacité

| # | Idée | Où | Preuve | Effort |
|---|---|---|---|---|
| EF1 | Ne lancer la CI qu'une fois par PR : elle se déclenche sur `push` et sur `pull_request`, donc deux fois par envoi | `.github/workflows/tests.yml` | [V] | P |
| EF2 | Annuler la CI d'un ancien commit quand un nouveau arrive sur la même PR (aucun `concurrency`) | `.github/workflows/tests.yml` | [V] | P |
| EF3 | Couper la suite lente en deux ou trois tâches parallèles : 18 min au dernier passage, et la mise à jour de l'appli l'attend | `.github/workflows/tests.yml` | [V] | M |
| EF4 | CI courte pour une PR qui ne touche que des documents (aucun filtre de chemin) | `.github/workflows/tests.yml` | [V] | P |
| EF5 | Commande `patrick demo` : base de démonstration, dossiers isolés, port libre et serveur en une fois. Il a fallu poser neuf variables à la main aujourd'hui | `cli.py`, `patrick/scripts/make_demo_db.py` | [V] | P |
| EF6 | Ranger le dépôt local : 12 copies de travail et 35 branches, à trier avec `copies_inactives.py` | `patrick/scripts/copies_inactives.py` | [V] | P |
| EF7 | Prévenir quand le `main` local est en retard : ici de 350 commits, une session peut raisonner sur du vieux code | `system/doctor.py` ou crochet de session | [V] | P |
| EF8 | Protéger `main` et activer Dependabot et la détection de secrets : le dépôt est public | réglages GitHub | [A] | P |
| EF9 | Tests JavaScript pour les gros scripts sans aucun test : économétrie (45 Ko), historique (12 Ko), outils de tableau (7 Ko) | `patrick/tests/js/` | [V] | M |
| EF10 | Copie chiffrée de la sauvegarde hors de ce disque : les deux sauvegardes sont sur celui de la base | `patrick storage offsite` | [A] | P |

## 7. Performances

| # | Idée | Où | Preuve | Effort |
|---|---|---|---|---|
| PE1 | Barre d'actualisation : interroger toutes les 2 s pendant un calcul, puis 15 s, et s'arrêter quand l'onglet est caché. Aujourd'hui 2 s sans fin | `webapp/static/refresh_bar.js` | [V] | P |
| PE2 | Un seul outil de suivi pour les autres scripts qui interrogent (1,2 à 3 s, onglet caché compris) | `webapp/static/news.js`, `earnings.js`, `macro_alfred.js`, `launch_batches.js` | [V] | M |
| PE3 | Univers : charger chaque classe à l'ouverture. La page fait 8 126 éléments et 327 Ko, contre 800 à 2 000 éléments ailleurs | `webapp/templates/universe.html` | [V] | M |
| PE4 | Lancement ML : charger lots et réglages avancés à la demande. Page de 231 Ko, 1,2 s au premier affichage en démonstration | `webapp/app.py`, `webapp/forms.py` | [V] | M |
| PE5 | Stratégies et Placements : séparer le formulaire de l'affichage des résultats, chargé à la première étude (111 et 118 Ko de script) | `webapp/static/strategies.js`, `placements.js` | [V] | M |
| PE6 | Historique : icônes d'action partagées et menu unique par ligne. 131 Ko pour les 36 runs de démonstration | `webapp/templates/runs.html` | [V] poids, [S] gain | M |
| PE7 | Préparer au démarrage les trois pages les plus ouvertes sur ce PC, d'après l'usage réel | `webapp/cached_views.py` | [S] | M |
| PE8 | Précharger la police à chasse fixe seulement sur les pages qui l'affichent dès l'ouverture (40 Ko sur chaque page) | `webapp/templates/base_v2.html` | [V] | P |
| PE9 | Budget par page vérifié en CI : poids, nombre d'éléments, nombre de scripts. Une page qui grossit de plus de 20 % fait échouer le test | `patrick/tests/webapp/` | – | P |
| PE10 | Mesurer l'attente réelle dans le navigateur (affichage principal, réaction au clic) et la garder par version, à côté de `Server-Timing` | `webapp/static/shell.js` | – | M |

## Ordre conseillé

1. **Chiffres faux ou modèles muets** : CO1, CO2, CO3, CO4, QT1, QT2.
2. **Petits gains sûrs** : CO5 puis OP1, EF1, EF2, PE1, VI1, VI3.
3. **À mesurer avant de garder** : QT3, QT7, QT8, OP2, OP4, OP5.
