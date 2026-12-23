# PATRICK : 300 idées (23/12/2026)

Rédigé à partir de `origin/main` (084c9dce, PR 207). Suite des listes du 24/11 (120), du 25/11 (120) et du 04/12 (200) : ce qui y est déjà fait ou
refusé n'est pas reproposé.

**Preuve**

- **[V]** : constaté dans le code ou inscrit comme ouvert dans `docs/suivi-vitesse-2026-12-22.md`. À reproduire par un test avant de corriger.
- **[S]** : spéculatif, gain non démontré. Mesurer d'abord, garder seulement si la mesure est bonne.
- **–** : proposition raisonnable, sans mesure. L'existence partielle dans le code n'a pas été exclue : la session qui la prend vérifie d'abord.

**Effort** : P (petit), M (moyen), G (grand). **Lot** : lettre du tableau « Lots » en fin de document.

**Exclus d'office** : API Claude payante, ouverture au réseau local, conseils d'achat ou de vente, et les refus des ADR 0015 et 0038 (carry de change,
bandit, 6 plis par défaut, SHAP par pli, cible de volatilité dans le pipeline, moyenne MCS dans les fonds).

## 1. Implémentation : nouvelles fonctions (45)

| # | Idée | Où | Preuve | Effort | Lot |
|---|---|---|---|---|---|
| IM1 | Ordres brouillons : garder un ticket non envoyé et le reprendre plus tard | `webapp/static/simulate.js` | – | P | A |
| IM2 | Dupliquer un ordre passé dans le ticket, avec la date du jour | `webapp/static/fonds.js` | – | P | A |
| IM3 | Taille d'un ordre calculée depuis une perte maximale acceptée et un stop | `fund/service.py` | – | M | A |
| IM4 | Import CSV d'une série d'ordres dans un fonds de laboratoire, avec aperçu et refus ligne par ligne | `fund/service.py` | – | M | A |
| IM5 | Contrôle de santé par fournisseur : dernier téléchargement réussi de Yahoo, FRED et ALFRED | `tracking/health.py` | – | M | B |
| IM6 | Contrôle de la croissance anormale de la base et des caches d'un jour à l'autre | `tracking/health.py` | – | M | B |
| IM7 | Export JSON de l'état de santé, lisible par une tâche planifiée | `webapp/routes/settings.py` | – | P | B |
| IM8 | Chocs par facteur (actions, taux, dollar, pétrole) à partir des bêtas estimés, en plus du choc uniforme | `analysis/portfolio_risk.py` | [V] | M | C |
| IM9 | VaR historique filtrée : rendements remis à l'échelle de la volatilité du jour | `analysis/portfolio_risk.py` | – | M | C |
| IM10 | Risque de liquidité : jours nécessaires pour solder chaque ligne à 10 % du volume moyen | `analysis/portfolio_risk.py` | – | M | C |
| IM11 | Comparer deux comptes ou deux fonds sur la page Risque | `webapp/static/risque.js` | – | M | C |
| IM12 | Excursions maximales favorables et défavorables de chaque opération (MFE, MAE) | `strategylab/metrics.py` | – | M | D |
| IM13 | Bibliothèque de stratégies personnelles nommées, avec versions | `strategylab/service.py` | – | M | D |
| IM14 | Univers de stratégie à composition datée (entrées et sorties d'indice) pour limiter le biais du survivant | `strategylab/data.py` | [S] | G | D |
| IM15 | Exporter une stratégie validée du laboratoire vers un fonds suivi au quotidien | `strategylab/service.py`, `fund/systematic.py` | – | G | A |
| IM16 | Catalogue local des séries FRED utiles, avec recherche hors ligne | `data/sources/fred_source.py` | – | M | E |
| IM17 | Source de secours pour les cours quotidiens quand Yahoo tronque une série | `data/sources/` | [S] | G | E |
| IM18 | Brancher un fichier importé (`user_<nom>`) comme variable d'un entraînement, avec délai de publication obligatoire | `data/ingest.py` | [V] | G | E |
| IM19 | Journal des révisions fournisseur : quelles barres ont changé, quand, de combien | `data/store.py` | – | M | E |
| IM20 | Quarantaine des barres aberrantes, avec validation manuelle | `data/quality.py` | – | M | E |
| IM21 | Commande `patrick doctor` : Python, dépendances, clés, disques, tâches Windows, base, en une sortie | `cli.py` | – | M | Q |
| IM22 | Commande `patrick why <cible> <horizon>` : pourquoi ce champion, quand, contre qui | `cli.py`, `tracking/champion_history.py` | – | P | Q |
| IM23 | Commande `patrick explain-night` : ce que la dernière nuit a fait, sauté et reporté | `system/night_history.py` | – | P | I |
| IM24 | Simulation à blanc de la nuit : liste et durée prévue des modèles sans rien calculer | `live/refresh.py` | – | M | I |
| IM25 | Budget de calcul hebdomadaire par classe d'actifs | `tracking/jobs.py` | – | M | I |
| IM26 | Dépendances entre jobs : B démarre seulement si A a réussi | `tracking/jobs.py` | – | M | I |
| IM27 | Étiquettes libres sur les runs, filtrables dans l'historique | `tracking/history.py` | – | M | H |
| IM28 | Recherches enregistrées dans l'historique des runs | `webapp/static/runs_panel.js` | – | P | H |
| IM29 | Rapprochement d'un relevé de courtier avec les mouvements saisis : manquants, doublons, écarts | `wealth/importer.py` | – | M | L |
| IM30 | Opérations sur titres : fusion, scission, changement de symbole | `wealth/ledger.py` | – | G | L |
| IM31 | Plus-values latentes et réalisées par année et par enveloppe | `wealth/performance.py` | – | M | L |
| IM32 | Échéancier des coupons, dividendes connus et dépôts à terme sur 12 mois | `wealth/bonds.py` | – | M | L |
| IM33 | Épargne de précaution : nombre de mois de dépenses couverts, à partir d'un montant saisi | `placements/projection.py` | – | P | M |
| IM34 | Comparaison versement unique contre versements étalés sur l'historique réel | `placements/scenarios.py` | – | M | M |
| IM35 | Phase de retrait : rente mensuelle, durée de vie du capital et risque de séquence | `placements/projection.py` | – | M | M |
| IM36 | Journal des épisodes RL : actions, positions et récompenses rejouables | `rl/history.py` | – | M | N |
| IM37 | Agents de référence imposés à chaque run RL : hasard, momentum, volatilité cible | `rl/walkforward.py` | – | M | N |
| IM38 | Carte des thèmes d'actualité par semaine et par actif | `text/topics.py` | – | M | O |
| IM39 | Comparaison de deux communiqués de banque centrale : phrases ajoutées, retirées, modifiées | `text/central_bank.py` | – | M | O |
| IM40 | Calendrier personnel des résultats, limité aux titres détenus | `earnings/schedule.py` | – | P | O |
| IM41 | Exercices corrigés dans les cours, avec réponse masquée | `knowledge/` | – | M | P |
| IM42 | Cours « lire la page d'un run », appuyé sur un vrai run de démonstration | `docs/cours/` | – | M | P |
| IM43 | Vérification croisée des deux PC : même champion, même dernier signal, même empreinte de modèle | `sync/reception.py` | – | M | R |
| IM44 | Restauration guidée d'une sauvegarde dans un dossier à part, sans toucher à la base | `tracking/backup_verify.py` | – | M | R |
| IM45 | Assistant de choix du test économétrique : question en clair, tests adaptés, conditions à vérifier | `webapp/static/econometrics.js` | – | M | S |

## 2. Amélioration : robustesse, méthode, ergonomie (45)

| # | Idée | Où | Preuve | Effort | Lot |
|---|---|---|---|---|---|
| AM1 | Dire dans l'aperçu d'un ordre quelle règle précise le bloque et quelle quantité passerait | `fund/rules.py` | – | M | A |
| AM2 | Rappeler dans l'aperçu la date et l'âge du cours utilisé | `fund/service.py` | – | P | A |
| AM3 | Confirmer l'effet d'une suppression d'ordre sur la valeur du fonds avant de l'exécuter | `webapp/static/fonds.js` | – | P | A |
| AM4 | Seuils d'alerte disque réglables et exprimés aussi en jours restants au rythme actuel | `tracking/health.py` | – | M | B |
| AM5 | Remède en une phrase et lien direct sous chaque contrôle de santé en défaut | `webapp/templates/_health_checks.html` | – | P | B |
| AM6 | Historique sur 30 jours de l'état de chaque contrôle de santé | `tracking/health.py` | – | M | B |
| AM7 | Couverture des crises : dire quelles lignes manquent, pas seulement la part couverte | `webapp/static/risque.js` | – | P | C |
| AM8 | Domaine de validité de Cornish-Fisher vérifié, avec repli affiché quand la formule n'est plus monotone | `analysis/portfolio_risk.py` | [V] | P | C |
| AM9 | Intervalle de confiance bootstrap sur VaR et perte moyenne au-delà | `analysis/portfolio_risk.py` | – | P | C |
| AM10 | VaR à 10 jours par sommes glissantes, à côté de la racine du temps | `analysis/portfolio_risk.py` | [V] | P | C |
| AM11 | Stratégie exécutée un et deux jours plus tard : mesurer ce que coûte le retard | `strategylab/robustness.py` | – | P | D |
| AM12 | Résultats d'une stratégie par régime de marché | `strategylab/metrics.py` | – | M | D |
| AM13 | Avertir quand une stratégie repose sur moins de 30 opérations indépendantes | `strategylab/robustness.py` | – | P | D |
| AM14 | Part du gain due aux cinq meilleures opérations | `strategylab/metrics.py` | – | P | D |
| AM15 | Inscrire les séries demandées dans les métadonnées de chaque instantané | `data/ingest.py` | [V] | M | E |
| AM16 | Messages d'erreur réseau sans adresse complète, pour ne jamais dépendre d'une troncature à 100 caractères | `data/sources/fred_source.py` | [V] | P | E |
| AM17 | Reprises espacées et plafonnées, communes à tous les fournisseurs | `data/sources/` | – | M | E |
| AM18 | Demi-séances et jours fériés à venir dans les horaires de cotation | `data/trading_hours.py` | [V] | M | E |
| AM19 | Pauses de midi des places asiatiques | `data/trading_hours.py` | [V] | P | E |
| AM20 | Raison lisible de chaque série écartée d'un entraînement, avec sa fréquence sur 30 jours | `tracking/data_health.py` | – | M | B |
| AM21 | Passe de nuit triée par utilité attendue : fonds, champions suivis, puis reste | `live/refresh.py` | [S] | M | I |
| AM22 | Résumé d'une nuit incomplète : quoi, pourquoi, et quand ce sera repris | `system/night_status.py` | – | P | I |
| AM23 | Remplacer la vingtaine de `except Exception` de la passe live par des erreurs ciblées là où l'échec est silencieux | `live/refresh.py` | [V] | M | I |
| AM24 | Compteur d'échecs consécutifs par modèle, puis mise en pause au cinquième | `live/refresh.py` | – | M | I |
| AM25 | Intervalle de confiance simultané quand plusieurs modèles sont comparés | `validation/metric_panel.py` | – | M | J |
| AM26 | Comparer les champions à horizon égal seulement, partout où un classement est affiché | `tracking/class_overview.py` | – | P | J |
| AM27 | Rapport de stabilité d'un run : même configuration, cinq graines | `tracking/reproduce.py` | [S] | M | J |
| AM28 | Âge effectif des données d'entraînement affiché sur chaque champion | `tracking/champions.py` | – | P | J |
| AM29 | Pondération récente des observations comme option, jugée en marche avant | `models/uniqueness.py` | [S] | M | K |
| AM30 | Contraintes de monotonie pour les arbres quand le signe économique est connu | `models/registry.py` | [S] | M | K |
| AM31 | Arrêt anticipé sur un bloc temporel purgé, jamais sur des lignes tirées au hasard | `models/registry.py` | – | M | K |
| AM32 | Saisie d'un mouvement avec valeurs proposées depuis le dernier mouvement du même titre | `webapp/static/wealth.js` | – | P | L |
| AM33 | Détection des doublons à la saisie manuelle | `wealth/ledger.py` | – | P | L |
| AM34 | Rendement annualisé masqué sous un an, remplacé par le rendement brut | `wealth/performance.py` | [V] | P | L |
| AM35 | Date de validité et source de chaque règle fiscale | `placements/envelopes.py` | – | P | M |
| AM36 | Résultats en euros d'aujourd'hui, inflation réglable, à côté des euros courants | `placements/projection.py` | – | P | M |
| AM37 | Coûts RL alignés par test sur ceux des fonds | `rl/env.py`, `fund/fees.py` | – | M | N |
| AM38 | Regrouper les dépêches presque identiques avant le calcul du sentiment | `text/novelty.py` | – | M | O |
| AM39 | Fiabilité par source d'actualités : retard médian et part de doublons | `text/sources.py` | – | M | O |
| AM40 | Liens entre notions du dictionnaire vérifiés par un test | `knowledge/dictionary.py` | – | P | P |
| AM41 | Suite de tests découpée selon les fichiers modifiés, en local | `tests/` | – | M | Q |
| AM42 | Modèle de PR en français : mesure, risque, retour en arrière | `.github/` | – | P | Q |
| AM43 | Copies de travail Git inactives signalées avec leur âge et leur état fusionné | `scripts/` | [V] | P | Q |
| AM44 | Taille et contenu de chaque lot partagé visibles avant l'envoi | `sync/core.py` | – | M | R |
| AM45 | Paramètres de chaque étude conservés dans l'adresse de la page, pour partager un résultat | `webapp/static/econometrics.js` | – | P | S |

## 3. Correction de problèmes (40)

| # | Idée | Où | Preuve | Effort | Lot |
|---|---|---|---|---|---|
| CO1 | Une ancienne réponse d'aperçu peut s'afficher et réactiver l'envoi pendant les 300 ms d'attente qui suivent une frappe | `webapp/static/simulate.js` (`schedule`) | [V] | P | A |
| CO2 | Suggestions de titres sans garde d'ordre : une réponse lente écrase la plus récente | `webapp/static/simulate.js` | [V] | P | A |
| CO3 | Suggestions de titres : une réponse HTTP en erreur est lue comme un résultat vide | `webapp/static/simulate.js` | [V] | P | A |
| CO4 | Un ordre envoyé deux fois (double clic, nouvel essai réseau) ne doit créer qu'une ligne | `fund/service.py` | – | M | A |
| CO5 | La santé des signaux prend le plus récent de tous : un seul modèle à jour masque tous les retards | `tracking/health.py` (`_signals`) | [V] | P | B |
| CO6 | La santé ne mesure que le disque de la base, pas celui des données | `tracking/health.py` (`_disk`) | [V] | P | B |
| CO7 | Disque de données débranché : afficher l'absence, pas l'espace d'un autre disque | `tracking/health.py` | [V] | P | B |
| CO8 | Le test de Kupiec juge la VaR sur l'échantillon qui l'a produite : le remplacer par un test hors échantillon | `analysis/portfolio_risk.py` | [V] | M | C |
| CO9 | La VaR gaussienne multiplie aussi la moyenne par la racine du temps, au lieu du nombre de jours | `analysis/portfolio_risk.py` (`var_es`) | [V] | P | C |
| CO10 | Le cache de la page Risque se vide en entier dès 65 entrées | `webapp/routes/risk.py` | [V] | P | C |
| CO11 | Deux appels identiques simultanés sur la page Risque font deux fois le calcul | `webapp/routes/risk.py` | [V] | P | C |
| CO12 | Fenêtre commune réduite par la ligne la plus récente : dire laquelle, et ce que son retrait rendrait | `analysis/portfolio_risk.py` | – | M | C |
| CO13 | Vérifier que la limite de temps d'un calcul de stratégie arrête vraiment le travail | `strategylab/jobs.py` | – | M | D |
| CO14 | Refuser une stratégie dont un indicateur demande plus d'historique que la période choisie | `strategylab/rules.py` | – | P | D |
| CO15 | Un univers modifié peut resservir l'ancien instantané : la clé ne contient que la cible | `config/schema.py`, `data/ingest.py` | [V] | M | E |
| CO16 | Le cache local de 30 jours a le même défaut que l'instantané : même contrôle à y ajouter | `data/ingest.py` | [V] | M | E |
| CO17 | Distinguer « série absente » et « panne réseau » dans les séries FRED perdues | `data/sources/fred_source.py` | [V] | P | E |
| CO18 | Deux passes simultanées qui téléchargent la même série : une seule doit sortir sur le réseau | `data/sources/yfinance_source.py` | – | M | E |
| CO19 | Tableaux sans portée d'en-tête (`scope`) : 31 gabarits sur 41 | `webapp/templates/` | [V] | M | F |
| CO20 | Tableaux sans titre lisible par un lecteur d'écran : 38 gabarits sur 41 | `webapp/templates/` | [V] | M | F |
| CO21 | Retour du focus sur l'élément d'origine à la fermeture d'un panneau | `webapp/static/shell.js` | – | P | F |
| CO22 | Ordre de tabulation des lignes de tableau cliquables | `webapp/static/rows.js` | – | P | F |
| CO23 | Couleurs système respectées en mode contraste élevé de Windows (aucune règle `forced-colors`) | `webapp/static/patrick.css` | [V] | P | F |
| CO24 | Avertir avant de quitter une page de lancement modifiée (aucun `beforeunload`) | `webapp/static/ml_rule.js` | [V] | P | G |
| CO25 | Graphiques redimensionnés quand la barre latérale se replie | `webapp/static/chart_kit.js` | – | P | G |
| CO26 | Un modèle en ombre en échec répété doit remonter dans la santé | `live/refresh.py` | – | P | I |
| CO27 | Passage à l'heure d'été ou d'hiver pendant la nuit : heure limite vérifiée par un test | `system/night_status.py` | – | P | I |
| CO28 | Ombres promues seulement par la nuit : aligner la passe de l'appli ouverte | `live/refresh.py` | [V] | M | I |
| CO29 | Holdout trop court : afficher « non mesurable » plutôt qu'un chiffre isolé | `validation/feasibility.py` | – | P | J |
| CO30 | Tests DM manquants comptés à part dans la correction des tests multiples, avec les deux lectures | `tracking/stats.py` | – | P | J |
| CO31 | Variables constantes sur un pli : les retirer dans ce pli et le dire | `features/sanitize.py` | – | P | K |
| CO32 | Bornes de recherche atteintes par le réglage : signaler que l'optimum est au bord | `tuning/` | – | P | K |
| CO33 | Cours étranger sans taux de change du jour : dire l'âge du taux repris | `wealth/prices.py` | – | P | L |
| CO34 | Taux de rendement interne introuvable : expliquer pourquoi au lieu d'un tiret | `wealth/performance.py` (`xirr`) | [V] | P | L |
| CO35 | Projection : contrôler les frais totaux supérieurs au rendement attendu | `placements/projection.py` | – | P | M |
| CO36 | Run RL interrompu : marquer les métriques comme partielles partout | `rl/run.py` | – | P | N |
| CO37 | Dépêche datée du futur ou sans fuseau : la mettre à part avant l'agrégation | `text/aggregate.py` | – | P | O |
| CO38 | Lignes obsolètes du suivi de vitesse (PR 192 et 202 dites ouvertes, scikit-learn) à remettre à jour | `docs/suivi-vitesse-2026-12-22.md` | [V] | P | Q |
| CO39 | Horloges des deux PC décalées : le signaler avant de fusionner par date | `sync/merge.py` | – | M | R |
| CO40 | Série trop courte pour un test : dire la longueur minimale au lieu d'une erreur générale | `econometrics/` | – | P | S |

## 4. Optimisation du calcul et du stockage (40)

| # | Idée | Où | Preuve | Effort | Lot |
|---|---|---|---|---|---|
| OP1 | Aperçu d'un ordre : réutiliser la simulation de référence du fonds au lieu de la refaire (paramètre déjà prévu, jamais passé) | `fund/service.py` (`_evaluate`) | [V] | M | A |
| OP2 | Simuler un fonds seulement à partir du premier jour modifié | `fund/engine.py` | [S] | G | A |
| OP3 | Charger les cours d'un fonds en une lecture par période, pas par ligne | `fund/prices.py` | – | M | A |
| OP4 | Instantané quotidien de la valeur des fonds inactifs | `fund/service.py` | [S] | M | A |
| OP5 | Compter les champions en retard par une requête sur les signaux réels seulement | `tracking/live_rows.py` | – | P | B |
| OP6 | Ledoit-Wolf calculé une seule fois par fenêtre et partagé entre les méthodes comparées | `analysis/portfolio_risk.py` | – | P | C |
| OP7 | Poids initiaux repris de la date précédente pour la parité de risque | `fund/risk_parity.py` | [S] | P | C |
| OP8 | Indicateurs communs à plusieurs stratégies calculés une fois | `strategylab/indicators.py` | – | M | D |
| OP9 | Tirages bootstrap vectorisés par blocs de taille bornée | `strategylab/robustness.py` | [S] | M | D |
| OP10 | Téléchargement limité aux barres manquantes, avec recouvrement pour détecter les réajustements | `data/sources/yfinance_source.py` | [S] | G | E |
| OP11 | Instantanés stockés par différence quand seule la dernière barre change | `data/store.py` | [S] | G | E |
| OP12 | Lecture Parquet limitée aux colonnes demandées | `data/store.py` | – | P | E |
| OP13 | Types numériques réduits dans les caches jetables, jamais dans les résultats | `features/pool_cache.py` | [S] | M | K |
| OP14 | Regrouper les modèles d'une même cible pour ne charger l'historique qu'une fois | `live/refresh.py` | [S] | M | I |
| OP15 | Parallélisme de la nuit choisi selon la mémoire réellement libre | `system/resource_budget.py` | [S] | M | I |
| OP16 | Calculs lourds suspendus quand l'utilisateur travaille sur le PC | `system/priority.py` | [S] | M | I |
| OP17 | Threads BLAS fixés par processus enfant et inscrits dans le manifeste | `pipeline/parallel.py` | – | P | I |
| OP18 | Un modèle exporté chargé une fois par passe quand plusieurs horizons le partagent | `live/predict.py` | [S] | M | I |
| OP19 | Avis de lancement (135 s) calculé par différence depuis le dernier run terminé | `tracking/launch_advice.py` | [V] | M | H |
| OP20 | Vue d'ensemble des fonds : isoler le fonds qui coûte 54 s à lui seul | `fund/service.py` | [V] | M | A |
| OP21 | Usage des variables : premier calcul (196 s) par agrégat tenu à jour en fin de run | `tracking/usage.py` | [V] | M | H |
| OP22 | Index partiel mesuré pour chaque lecture au-dessus d'une seconde, sur une copie de la base | `tracking/db.py` | [S] | M | H |
| OP23 | Compactage de la base (43 % de pages libres) préparé en une commande avec contrôles avant et après | `storage/cli.py` | [V] | M | R |
| OP24 | Prédictions anciennes en Parquet trié et compressé, lecture transparente | `tracking/prediction_archive.py` | [S] | G | R |
| OP25 | Modèles exportés identiques stockés une seule fois par empreinte | `storage/cache_manager.py` | [S] | M | R |
| OP26 | Instantanés jamais relus depuis 90 jours listés avec leur poids, sans suppression automatique | `storage/store_index.py` | – | P | R |
| OP27 | Permutations de placebo arrêtées dès que le verdict ne peut plus changer | `validation/placebo.py` | [S] | M | J |
| OP28 | Bootstrap du holdout gardé en base tant que les prédictions ne changent pas | `validation/metric_panel.py` | [V] | P | J |
| OP29 | Matrice des essais effectifs tenue à jour par ajout de lignes | `validation/effective_trials.py` | [S] | M | J |
| OP30 | Réglage arrêté après une série d'essais sans gain, mesuré sur les runs passés | `tuning/` | [S] | M | K |
| OP31 | Démarrage du réglage depuis les paramètres du champion en place | `tuning/` | [S] | M | K |
| OP32 | Histogrammes des arbres partagés entre candidats sur les mêmes données | `models/registry.py` | [S] | G | K |
| OP33 | Presélection de variables par corrélation avant SHAP, comparée sur 20 cibles | `selection/universe_reduction.py` | [S] | M | K |
| OP34 | Précision mixte et taille de lot adaptées au processeur pour les réseaux | `models/deep.py` | [S] | M | K |
| OP35 | Valorisation du patrimoine reprise au dernier mouvement modifié | `wealth/performance.py` | [S] | M | L |
| OP36 | Scénarios de placement générés une fois et partagés entre enveloppes | `placements/scenarios.py` | – | M | M |
| OP37 | Environnements RL exécutés par lots de vecteurs | `rl/env.py` | [S] | G | N |
| OP38 | Index de recherche plein texte des dépêches limité à la fenêtre utile | `text/store.py` | [S] | M | O |
| OP39 | Cache des dépendances de CI partagé entre les travaux | `.github/workflows/tests.yml` | – | P | Q |
| OP40 | Grilles ARFIMA et GARCH estimées en parallèle borné | `econometrics/variance_models.py` | [S] | M | S |

## 5. Affichage (45)

| # | Idée | Où | Preuve | Effort | Lot |
|---|---|---|---|---|---|
| AF1 | Ticket : répartition avant et après l'ordre, en deux barres | `webapp/static/simulate.js` | – | M | A |
| AF2 | Ticket : aperçu précédent estompé pendant le nouveau calcul, avec mention « mise à jour » | `webapp/static/simulate.js` | [V] | P | A |
| AF3 | Fonds : repères d'achat et de vente sur la courbe de valeur | `webapp/static/fonds.js` | – | M | A |
| AF4 | Fonds : liste des ordres filtrable par titre, sens et résultat | `webapp/templates/_fund_panel.html` | – | P | A |
| AF5 | Santé : jauge par disque avec le nom de ce qu'il contient | `webapp/templates/_health_checks.html` | – | P | B |
| AF6 | Santé : histogramme de l'ancienneté des signaux par marché | `webapp/templates/_health_checks.html` | – | M | B |
| AF7 | Santé : problèmes en tête, contrôles corrects repliés en une ligne | `webapp/templates/_health_checks.html` | – | P | B |
| AF8 | Risque : corrélations en période calme et en période de crise côte à côte | `webapp/static/risque.js` | – | M | C |
| AF9 | Risque : jours de dépassement de la VaR marqués sur la courbe des rendements | `webapp/static/risque.js` | – | M | C |
| AF10 | Risque : pertes de crise décomposées par ligne en cascade | `webapp/static/risque.js` | – | M | C |
| AF11 | Risque : phrase de synthèse en tête, chiffrée et sans conseil | `webapp/templates/risque.html` | – | P | C |
| AF12 | Stratégies : carte de sensibilité à deux paramètres, avec le point choisi | `webapp/static/strategies.js` | – | M | D |
| AF13 | Stratégies : nuage MAE contre résultat final | `webapp/static/strategies.js` | – | M | D |
| AF14 | Stratégies : comparaison superposée de trois versions enregistrées | `webapp/static/strategies.js` | – | M | D |
| AF15 | Données : frise des trous et des reprises de chaque série | `webapp/static/donnees.js` | – | M | E |
| AF16 | Données : différence entre deux instantanés, barre par barre | `webapp/static/donnees.js` | – | M | E |
| AF17 | Lien « aller au contenu » et repères de page sur toutes les pages | `webapp/templates/base_v2.html` | – | P | F |
| AF18 | Tableau de données équivalent accessible sous chaque graphique | `webapp/static/chart_kit.js` | – | M | F |
| AF19 | Annonce vocale des changements d'état d'un run, sans répétition | `webapp/static/app.js` | – | P | F |
| AF20 | Taille de police réglable indépendamment du zoom du navigateur | `webapp/static/patrick.css` | – | M | F |
| AF21 | Motifs en plus des couleurs dans les graphiques à plusieurs séries | `webapp/static/chart_kit.js` | – | M | G |
| AF22 | Valeurs finales écrites au bout des courbes, sans chevauchement | `webapp/static/chart_kit.js` | – | M | G |
| AF23 | Bulle de graphique épinglable pour comparer deux dates | `webapp/static/chart_kit.js` | – | M | G |
| AF24 | Mesure entre deux points d'une courbe : variation, durée, rendement annualisé | `webapp/static/chart_kit.js` | – | M | G |
| AF25 | Pages récentes et épinglées en tête de la palette Ctrl K | `webapp/static/shell.js` | – | P | G |
| AF26 | Fil d'Ariane sur les pages à trois niveaux | `webapp/templates/base_v2.html` | – | P | G |
| AF27 | États vides : ce qui manque, pourquoi, et le geste qui remplit la page | `webapp/templates/_components.html` | – | M | G |
| AF28 | Historique : groupes repliables par cible, avec le meilleur run en tête | `webapp/templates/runs.html` | – | M | H |
| AF29 | Historique : colonnes au choix, mémorisées | `webapp/static/runs_panel.js` | – | M | H |
| AF30 | Prédictions : changement depuis hier signalé sur chaque case | `webapp/templates/_pred_cell.html` | – | M | H |
| AF31 | Nuit : durée de chaque phase comparée à sa médiane des 30 dernières nuits | `webapp/templates/_night_history.html` | – | M | I |
| AF32 | Nuit : compte à rebours vers l'heure limite et part du travail restante | `webapp/templates/_night_queue.html` | – | P | I |
| AF33 | Page d'un run : verdict de chaque test en clair, chiffres au survol | `webapp/templates/_run_evidence.html` | – | M | J |
| AF34 | Page d'un run : gain de chaque pli en petits multiples | `webapp/static/run_analysis.js` | – | M | J |
| AF35 | Variables : fiche d'une variable avec formule, source, délai et exemples de valeurs | `webapp/static/variables.js` | – | M | K |
| AF36 | Patrimoine : évolution empilée par enveloppe | `webapp/static/wealth.js` | – | M | L |
| AF37 | Patrimoine : versements et gains séparés sur la même courbe | `webapp/static/wealth.js` | – | M | L |
| AF38 | Placements : trajectoires pessimiste, médiane et favorable nommées sur l'éventail | `webapp/static/placements.js` | – | P | M |
| AF39 | Placements : effet cumulé des frais en euros sur toute la durée | `webapp/static/placements.js` | – | P | M |
| AF40 | RL : position de l'agent en bande colorée sous le cours | `webapp/static/rl_analysis.js` | – | M | N |
| AF41 | Actualités : fil regroupé par événement avec nombre de sources | `webapp/templates/_news_feed.html` | – | M | O |
| AF42 | Résultats : surprise et réaction du cours sur le même graphique | `webapp/static/earnings.js` | – | M | O |
| AF43 | Cours : progression par chapitre et reprise au dernier paragraphe lu | `webapp/static/course.js` | – | P | P |
| AF44 | Partage : schéma des deux PC avec la date du dernier échange réussi dans chaque sens | `webapp/templates/_share_exchange.html` | – | M | R |
| AF45 | Économétrie : conclusion en une phrase avant le tableau des coefficients | `webapp/static/econometrics.js` | – | M | S |

## 6. Rapidité ressentie et temps de réponse (35)

| # | Idée | Où | Preuve | Effort | Lot |
|---|---|---|---|---|---|
| RA1 | Annuler la requête d'aperçu devenue inutile au lieu de la laisser finir | `webapp/static/simulate.js` | [V] | P | A |
| RA2 | Panneau d'un fonds préchargé au survol prolongé de sa ligne | `webapp/static/fonds.js` | [S] | P | A |
| RA3 | Page Qualité des données (645 à 878 ms) mise en cache comme les autres vues | `webapp/app.py`, `webapp/cached_views.py` | [V] | P | B |
| RA4 | Contrôles de santé rendus un par un, dès qu'ils sont prêts | `webapp/templates/sante.html` | – | M | B |
| RA5 | Page Risque : rapport affiché avant la simulation marche avant | `webapp/static/risque.js` | – | P | C |
| RA6 | Page Risque : ancien résultat affiché tout de suite, avec sa date, pendant le nouveau calcul | `webapp/routes/risk.py` | – | M | C |
| RA7 | Laboratoire de stratégies : premiers résultats avant les tests de robustesse | `strategylab/jobs.py` | – | M | D |
| RA8 | Calcul d'une stratégie identique servi depuis son empreinte | `strategylab/service.py` | – | M | D |
| RA9 | Copie FRED ou Yahoo de moins de 7 jours servie tout de suite, mise à jour en arrière-plan | `data/sources/` | [V] | M | E |
| RA10 | Scripts lourds chargés seulement sur les pages qui s'en servent (une vingtaine partent sur chaque page) | `webapp/templates/base_v2.html` | [V] | M | G |
| RA11 | `chart_kit.js` (69 Ko) chargé sans bloquer l'affichage | `webapp/templates/base_v2.html` | [V] | M | G |
| RA12 | Feuille de style des pages (177 Ko) découpée par page | `webapp/static/patrick-pages.css` | [V] | G | G |
| RA13 | Scripts et styles compressés à l'avance au lieu de l'être à chaque réponse | `webapp/app.py` | [V] | P | G |
| RA14 | Données de la palette et noms d'instruments servis à part, gardés par le navigateur | `webapp/templates/base_v2.html` | [V] | M | G |
| RA15 | Traductions JavaScript servies dans un fichier versionné, plus dans chaque page | `webapp/i18n/core.py` | [V] | M | G |
| RA16 | Préchargement d'une page au survol de la navigation | `webapp/static/shell.js` | [S] | P | G |
| RA17 | Retour arrière instantané : pages compatibles avec le cache du navigateur | `webapp/static/shell.js` | [S] | M | G |
| RA18 | Longs tableaux rendus par morceaux à mesure du défilement | `webapp/static/table_tools.js` | [S] | M | H |
| RA19 | Tri et filtre des grands tableaux hors du fil principal | `webapp/static/table_tools.js` | [S] | M | H |
| RA20 | P50 et P95 des neuf routes à données sur une copie de la base | `benchmarks/` | [V] | M | H |
| RA21 | Durée de chaque requête SQL lente inscrite au journal, avec la route qui l'a lancée | `tracking/db.py` | – | M | H |
| RA22 | En-tête `Server-Timing` pour séparer base, calcul et rendu dans le navigateur | `webapp/app.py` | – | P | H |
| RA23 | Vues gardées sur disque pour un premier affichage rapide après redémarrage | `webapp/cached_views.py` | [S] | M | H |
| RA24 | Réponse « inchangé » (304) sur les fragments relus périodiquement | `webapp/app.py` | [S] | M | H |
| RA25 | Interrogations périodiques remplacées par un seul flux partagé entre onglets | `webapp/static/shell.js` | [S] | G | H |
| RA26 | Détail d'un run : interrogation de 1,5 s espacée quand rien ne bouge | `webapp/static/app.js` | [V] | P | H |
| RA27 | Arrêt d'un run confirmé à l'écran tout de suite, puis vérifié | `webapp/static/app.js` | – | P | H |
| RA28 | Temps d'attente de la file affiché dès l'ajout, avant le calcul détaillé | `tracking/eta.py` | – | P | I |
| RA29 | Analyse d'un run : chaque section garde sa dernière version calculée | `webapp/routes/analysis.py` | – | M | J |
| RA30 | Patrimoine : totaux depuis les derniers cours connus, puis actualisation | `webapp/routes/wealth.py` | – | M | L |
| RA31 | Projections : résultat approché en direct pendant le réglage, exact au relâchement | `webapp/static/placements.js` | [S] | M | M |
| RA32 | Fil d'actualités chargé par pages de 30 | `webapp/routes/news.py` | – | P | O |
| RA33 | Dictionnaire cherché dans le navigateur, sans aller-retour | `webapp/static/dictionary.js` | [S] | M | P |
| RA34 | Démarrage de l'appli mesuré étape par étape et comparé d'une version à l'autre | `desktop/launcher.py` | – | M | Q |
| RA35 | Études d'exploration annulables quand un paramètre change | `webapp/static/exploration.js` | [V] | M | S |

## 7. Développement quantitatif (50)

| # | Idée | Où | Preuve | Effort | Lot |
|---|---|---|---|---|---|
| QT1 | Impact de marché en racine carrée de la part du volume, en option des fonds de laboratoire | `fund/fees.py` | [S] | M | A |
| QT2 | Capacité d'un fonds : taille à partir de laquelle les frais annulent le gain brut | `fund/kpis.py` | – | M | A |
| QT3 | VaR conditionnelle à la volatilité GARCH du portefeuille, jugée contre la VaR historique sur les mêmes dates | `analysis/portfolio_risk.py` | [S] | M | C |
| QT4 | Test de la perte moyenne au-delà de la VaR (Acerbi et Szekely) | `econometrics/forecast_eval.py` | – | M | C |
| QT5 | Contributions à la perte extrême, pas seulement à la volatilité | `analysis/portfolio_risk.py` | – | M | C |
| QT6 | Covariance à pondération exponentielle comparée à Ledoit-Wolf hors échantillon | `tracking/covariance.py` | [S] | M | C |
| QT7 | Nombre effectif de paris d'un portefeuille (entropie des composantes) | `analysis/portfolio_risk.py` | – | P | C |
| QT8 | Test de l'écart de Sharpe entre stratégie et référence (Ledoit et Wolf 2008, bootstrap par blocs) | `strategylab/robustness.py` | [V] | M | D |
| QT9 | Plateau de paramètres : part du voisinage qui garde un Sharpe positif | `strategylab/robustness.py` | – | M | D |
| QT10 | Probabilité de perdre 20 %, 30 % ou 50 % sur un an, par bootstrap par blocs | `strategylab/robustness.py` | – | M | D |
| QT11 | Indice d'ulcère et ratio de Martin | `strategylab/metrics.py` | [V] | P | D |
| QT12 | Alpha et bêtas de facteurs avec erreurs de Newey-West | `strategylab/metrics.py` | – | M | D |
| QT13 | Stratégie de référence à exposition égale tirée au hasard, avec la même rotation | `strategylab/robustness.py` | – | M | D |
| QT14 | Décomposition du rendement : dérive du marché, choix du moment, coûts | `strategylab/metrics.py` | – | M | D |
| QT15 | CRPS des prévisions de valeur exacte | `validation/metrics.py`, `models/value.py` | [V] | M | J |
| QT16 | Décomposition de Murphy du Brier : fiabilité, résolution, incertitude | `validation/metrics.py` | – | P | J |
| QT17 | Diagramme de Murphy : quel modèle gagne pour toute fonction de perte cohérente | `validation/forecast_tests.py` | [S] | M | J |
| QT18 | Test d'englobement : le champion contient-il déjà l'information du challenger ? | `validation/forecast_tests.py` | – | M | J |
| QT19 | Tests séquentiels par e-valeurs pour juger le réel sans fixer la date d'arrêt | `tracking/live_record.py` | [S] | G | J |
| QT20 | Rétrécissement bayésien des AUC par classe et horizon | `tracking/class_overview.py` | [S] | M | J |
| QT21 | Estimation du décalage holdout vers réel par horizon, avec intervalle | `tracking/live_edge.py` | – | M | J |
| QT22 | Puissance attendue avant lancement : plus petit écart d'AUC détectable avec cet historique | `validation/feasibility.py` | – | M | J |
| QT23 | Contrôle du taux de fausses découvertes en ligne pour les duels successifs | `validation/fdr.py` | [S] | G | J |
| QT24 | Test de prévisibilité conditionnelle par quantiles de volatilité | `validation/giacomini_white.py` | [S] | M | J |
| QT25 | Placebo par décalage temporel aléatoire des variables | `validation/placebo.py` | [S] | M | J |
| QT26 | Asymétrie et aplatissement réalisés glissants comme variables | nouveau module dans `features/` | [S] | M | K |
| QT27 | Sauts et variation continue séparés dans la volatilité quotidienne | nouveau module dans `features/` | [S] | M | K |
| QT28 | Écart overnight contre séance : deux rendements, deux mémoires | nouveau module dans `features/` | [S] | M | K |
| QT29 | Illiquidité d'Amihud normalisée par actif | nouveau module dans `features/` | [S] | P | K |
| QT30 | Entropie de permutation des rendements | nouveau module dans `features/` | [S] | P | K |
| QT31 | Dispersion et corrélation moyenne entre actifs comme mesure de régime | nouveau module dans `features/` | [S] | M | K |
| QT32 | Prime de variance : implicite moins réalisée, là où l'implicite existe | nouveau module dans `features/` | [S] | M | K |
| QT33 | Ondelettes causales : tendance et bruit sans regarder vers l'avant | nouveau module dans `features/` | [S] | M | K |
| QT34 | Modèle additif interprétable comme référence entre logistique et arbres | `models/registry.py` | [S] | M | K |
| QT35 | Processus gaussien sur peu de variables pour les horizons longs | `models/registry.py` | [S] | M | K |
| QT36 | Modèle hiérarchique par classe d'actifs avec rétrécissement vers le groupe | `pipeline/` | [S] | G | K |
| QT37 | Perte asymétrique alignée sur les coûts, comparée à la perte actuelle | `models/xgb_labels.py` | [S] | M | K |
| QT38 | Validation adverse : un modèle distingue-t-il l'entraînement du présent ? | `validation/drift.py` | [S] | M | K |
| QT39 | Rendement pondéré par les flux comparé au rendement pondéré par le temps, écart expliqué | `wealth/performance.py` | – | P | L |
| QT40 | Exposition du patrimoine aux taux : duration et convexité agrégées | `wealth/bonds.py` | – | M | L |
| QT41 | Optimisation robuste : poids stables sous erreur d'estimation des rendements | `placements/optimize.py` | [S] | M | M |
| QT42 | Frontière efficiente rééchantillonnée avec nuage des poids | `placements/optimize.py` | – | M | M |
| QT43 | Perte maximale bornée en espérance (CDaR) comme objectif | `placements/optimize.py` | [S] | M | M |
| QT44 | Récompense RL par Sharpe différentiel, comparée à la récompense actuelle | `rl/env.py` | [S] | M | N |
| QT45 | Agent RL entraîné sur scénarios par blocs, jugé sur l'historique réel | `rl/data.py` | [S] | G | N |
| QT46 | Dérive après annonce selon la surprise et la liquidité, avec coûts | `earnings/studies/` | [S] | M | O |
| QT47 | Vitesse d'absorption d'une nouvelle : demi-vie de la réaction | `text/events.py` | [S] | M | O |
| QT48 | Copules à queue de Student et de Clayton pour la dépendance extrême | `econometrics/multivariate.py` | [V] | M | S |
| QT49 | Détection bayésienne de rupture en ligne (Adams et MacKay) | `econometrics/breaks.py` | [V] | M | S |
| QT50 | Indice de queue de Hill avec choix du seuil et intervalle | `exploration/studies.py` | – | P | S |

## Lots

Un lot = une conversation = une branche = une PR. Deux lots de la même vague ne touchent pas les mêmes fichiers. Les idées [S] demandent une mesure avant
d'être gardées.

| Lot | Contenu | Vague |
|---|---|---|
| A | Ticket d'ordre et fonds | 1 |
| B | Santé et qualité des données | 1 |
| C | Page Risque | 1 |
| D | Laboratoire de stratégies | 1 |
| E | Ingestion et fournisseurs de données | 2 |
| F | Accessibilité | 3 |
| G | Coquille, graphiques, poids des pages | 2 |
| H | Historique, prédictions, temps de réponse | 3 |
| I | Nuit, file d'attente, passe live | 2 |
| J | Validation statistique | 2 |
| K | Variables et modèles (mesures longues) | 4 |
| L | Patrimoine | 3 |
| M | Placements | 3 |
| N | Apprentissage par renforcement | 4 |
| O | Actualités et résultats | 4 |
| P | Connaissances | 4 |
| Q | Outils, CI, documentation | 4 |
| R | Partage, sauvegarde, stockage | 3 |
| S | Économétrie et exploration | 4 |

Première vague, premier passage (le reste de chaque lot suit dans une PR suivante) :

- **A** : CO1, CO2, CO3, RA1, AF2, OP1, AM2.
- **B** : CO5, CO6, CO7, OP5, RA3, AF7.
- **C** : CO8, CO9, CO10, CO11, AM8, AM10, AF9.
- **D** : QT8, QT9, QT10, QT11, AM11, AM13, AM14, AF12.

## Vague 2, lancée le 23/12 (lots d'au moins 20 idées, à la demande de Léon)

| Lot | Idées | Nombre |
|---|---|---|
| E | tout le lot E (ingestion et fournisseurs) | 20 |
| G + F | tout le lot G (coquille, graphiques, poids des pages) et tout le lot F (accessibilité) | 26 |
| I | lot I sans AM21 (ordre de passage, traité par la session « Passe de nuit : les modèles en retard d'abord »), avec OP19 et OP21 | 20 |
| J | tout le lot J (validation statistique) | 23 |

Vague 1 : PR 210 (B), 211 (C), 212 (A), 213 (D).

## Vague 3, premiers lots lancés le 23/12

| Lot | Idées | Nombre |
|---|---|---|
| L + M | patrimoine et placements | 28 |
| N + O + P | apprentissage par renforcement, actualités et résultats, connaissances | 25 |
