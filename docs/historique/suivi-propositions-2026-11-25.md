# Suivi des 120 propositions du 2026-11-25

Deuxième liste demandée par Léon le 25/11 (30 améliorations « AM », 30 corrections « CO », 30 fonctionnalités « FO », 30 idées visuelles
« VI »), sans doublon avec celle du 24/11 (`docs/suivi-propositions-2026-11-24.md`), puis « fais tout d'un coup ». Mise en œuvre par lots,
une branche et une PR par lot, CI verte avant fusion. Ce fichier est la source de vérité de l'avancement.

Statuts : **fait** (avec le lot) · **déjà fait** · **rien à changer** (vérifié : le constat ne tenait pas) · **à faire** · **à toi** (geste sur
le PC de Léon ou calcul long du worker) · **décision** (change des résultats historiques ou irréversible : à trancher par Léon).

Règles tenues dans tous les lots : aucun fichier de `features/pool_cache._FEATURE_SOURCES` n'est modifié (empreinte du cache de variables,
plus de 100 Go) ; aucune empreinte de run ni golden ne change sans le dire ; aucune maintenance de la vraie base pendant qu'un worker tourne.

## Améliorations (AM)

| # | Proposition | Statut |
|---|---|---|
| AM1 | Journaux au lieu de `print()` | rien à changer : les `print()` du pipeline, du worker et de l'ingestion sont le protocole de progression que le worker capture et lit (étiquettes `[SCAN]`, `[CACHE]`…, `system/worker.py`) ; les passer par `logging` casserait le suivi des jobs |
| AM2 | Un seul module de métriques de performance | fait (lot 1 : `core/perf.py` : 252/365 jours, écart à la baisse ; simulateur, laboratoire, placements, risque et `stats_core` s'y rattachent) |
| AM3 | Préchauffage au démarrage de serve | déjà fait : `cached_views.warm_async()` calcule les vues lourdes (dont /fonds et l'import de scipy) 20 s après le démarrage du serveur |
| AM4 | Cache des blocs lourds par version de base | déjà fait : `webapp/cached_views.py` garde chaque vue lourde et la recalcule en tâche de fond quand la base bouge (`memo.fingerprint`) |
| AM5 | Table `prediction` dans une base séparée | décision : une seconde base attachée exige un ATTACH sur chaque connexion, et en mode WAL une transaction qui touche les deux fichiers n'est plus atomique entre eux ; sauvegarde, partage et fusion devraient suivre deux fichiers. À trancher (l'archivage Parquet des prédictions du scan, ADR 0009, a déjà retiré l'essentiel du volume) |
| AM6 | Compression zstd | fait en partie (lots 4-5 : copies hors site compressées en zstd sous Python 3.14, gzip sinon) ; décision pour `vol_model_cache` : un format zstd serait illisible par l'autre PC tant qu'il n'est pas à jour |
| AM7 | Éviction du cache de variables selon le coût | fait (lots 4-5 : durée du calcul écrite à côté de chaque pool (`.cost`), l'éviction rajeunit un pool cher : 1 min de calcul = 4 h, plafond 40 h ; jamais un fichier lu depuis moins d'une heure) |
| AM8 | Worker en tâche planifiée Windows | fait, installation à toi (lots 4-5 : `patrick worker --if-no-worker` et `scripts/schtasks_worker.ps1 -Install`, toutes les 15 min : relance un worker mort s'il y a des jobs, jamais un second) |
| AM9 | File triée par le conseiller de ré-entraînement | fait (lots 4-5 : bouton « Trier par urgence » de la file : paires sans champion, puis champions les plus anciens ; ordre modifiable ensuite) |
| AM10 | Bande de non-transaction sur les fonds | déjà fait : le pilote ne change une taille que si le budget a bougé de plus de 10 % (`autopilot.SIZING_TOLERANCE`) |
| AM11 | Spreads calibrés sur les vrais bid/ask | fait en partie (lot 7 : `patrick fund spreads` mesure l'écart achat-vente affiché par Yahoo par classe et le compare aux médianes du modèle) ; remplacer les médianes = décision (change les frais et le P&L passé des fonds) |
| AM12 | Intervalles de confiance sur AUC et F1 | déjà fait : AUC avec intervalle de bootstrap par blocs dans l'analyse d'un run (sections « prédiction » et « robustesse », `analysis/sec_predict.py`, `sec_robust.py`) |
| AM13 | Recherche Ctrl K élargie | fait (lot 9 : la palette Ctrl K cherche aussi les 749 notions du dictionnaire, les cours et les 300 derniers runs, index chargé à la première saisie) |
| AM14 | Cliquet pyright sur les modules d'argent | fait (lots 2-3 : `fund/selection.py`, `core/perf.py`, `tracking/run_queries.py` ajoutés au cliquet pyright ; le reste des modules d'argent compte 316 erreurs, surtout des annotations de pandas) |
| AM15 | Liste blanche testée des requêtes SQL assemblées | fait (lots 2-3 : les constructeurs relus filtrent déjà leurs noms ; liste fermée ajoutée aux ordres limite ; `tests/repo/test_sql_builders.py` refuse tout nouveau constructeur non relu) |
| AM16 | Tests de propriété sur la fiscalité et les frais | fait (lots 2-3 : `tests/placements/test_tax_fee_properties.py`, hypothesis : impôt jamais négatif, jamais au-delà du gain hors PER, couple et durée jamais pénalisants, frais positifs et croissants, forfait exclusif) |
| AM17 | Non-régression visuelle en CI | fait (lots 2-3 : tâche de CI `pages-screenshots`, 12 pages à 1280 et 375 px sur la base de démonstration, artefact + rapport console / défilement horizontal ; informative) |
| AM18 | Audit d'accessibilité automatique | fait (lots 2-3 : `tests/repo/test_pages_quality.py` sur toutes les pages de la navigation ; 5 manques corrigés : recherche Ctrl K, bouton de confirmation vide, bouton de la file, recherche du vocabulaire) |
| AM19 | Budget de temps par page en CI | fait (lots 2-3 : même test, 12 s par page cadre + blocs ; /sante = 3,4 s en local) |
| AM20 | CI plus rapide avec uv | fait (lots 2-3 : suite rapide et vérification des types installées par uv ; les tâches à environnement figé gardent pip) |
| AM21 | Dependabot sur les versions figées | déjà fait : `.github/dependabot.yml` (pip et actions, chaque semaine) ; le fichier figé se régénère par `constraints-regen.yml` (B2) |
| AM22 | Fusionner `feat/sync-en-clair` (ADR 0020) | déjà fait : ADR 0020 fusionnée le 13/11 (PR 72) ; la branche distante restante est un reste |
| AM23 | Rotation des journaux | fait (lots 4-5 : la nuit compresse `nightly.log` au-delà de 300 Mo et garde 4 archives ; testé sur un faux journal) |
| AM24 | Couverture anglaise mesurée | fait (lot 9 : mesurée à 100 % (6 042 libellés, aucun sans anglais ni recopié) ; `tests/webapp/test_i18n_coverage.py` garde cette couverture) |
| AM25 | Erreurs de formulaire sur le champ concerné | fait (lot 9 : formulaire de lancement : une erreur « « Libellé » : … » s'affiche sous le champ, qui reçoit `aria-invalid` et le focus) |
| AM26 | Phases de nuit indépendantes en parallèle | rien à changer : mesuré sur le journal réel, la nuit est dominée par les prédictions (étapes de 59 000 à 63 000 s) ; les autres étapes durent quelques minutes, les paralléliser ne gagnerait rien et chargerait les processeurs pendant les prédictions |
| AM27 | Route `/healthz` | fait (lots 4-5 : `/healthz` : version du schéma de la base et du code, `server_too_old`, `migrations_pending`, worker vivant) |
| AM28 | graphify à jour automatiquement | fait (lots 2-3 : crochet `.githooks/post-merge`, `graphify update .` en arrière-plan après un `git pull`) |
| AM29 | Index des ADR généré et vérifié en CI | fait (lots 2-3 : `tests/repo/test_adr_index.py` : numéros uniques et continus, chaque ADR une fois dans l'index ; 8 statuts « à fusionner » périmés corrigés) |
| AM30 | Durée de chaque étape d'un run | déjà fait : section « Durées » de la page Détail d'un run (`run_phase_timing`, migration 0016) |

## Corrections (CO)

| # | Proposition | Statut |
|---|---|---|
| CO1 | Nom de run inséré sans échappement | rien à changer : `tracking/history._run_name` échappe déjà le nom à la source (constat du 25/11 erroné) |
| CO2 | « Significatif » en vert pour un modèle pire que la référence (page d'un run) | fait (lot 1 : `run_queries.dm_reading`, p unilatérale « le modèle fait mieux » partout où une page lit `dm_result` ; mention « moins bon que la référence ») |
| CO3 | Même lecture sur /predictions et la fiche d'un actif | fait (lot 1 : même lecture ; pastille « moins bon ») |
| CO4 | Sortino faux dans le simulateur | fait (lot 1 : écart à la baisse sur toutes les séances) |
| CO5 | Annualisation sur 252 jours des séries 7 j/7 | fait (lot 1 : 365 jours quand plus de 20 % des dates tombent un week-end ; les fonds passaient déjà par les jours ouvrés) |
| CO6 | Comparaison journal / table faite sur une ligne au hasard | fait (lot 1 : première prédiction du jour, intervalle de dates indexable) |
| CO7 | Total des divergences plafonné à 30 | fait (lot 1) |
| CO8 | Fuseau horaire figé au démarrage | fait (lot 1 : heure d'été appliquée date par date) |
| CO9 | Configuration YAML lue dans l'encodage Windows | fait (lot 1 : UTF-8, repli cp1252 ; 4 autres `open()` en UTF-8) |
| CO10 | Bloc en 404 : « Réessayer » inutile | fait (lot 1 : « serveur à relancer » ; le message d'erreur était en fait le libellé de chargement) |
| CO11 | Chargement différé sans délai maximal | fait (lot 1 : 90 s puis message et Réessayer) |
| CO12 | Interrogation toutes les 10 s sans fin, même onglet caché | fait (lot 1 : en pause onglet caché, abandon après 10 min) |
| CO13 | Accès disque bloquant dans une route asynchrone | fait (lot 1) |
| CO14 | « Tout relancer » sans confirmation | fait (lot 1 : confirmation, bouton secondaire) |
| CO15 | Nombre de runs ayant lu le holdout ignoré | fait (lot 1 : colonne « Lectures » des garde-fous) |
| CO16 | 56 `zip()` sans `strict=` | fait (lot 1 : `strict=True` pour l'alignement de données, `strict=False` explicite pour les lignes de base et l'affichage) |
| CO17 | Causes d'erreur perdues | fait (lot 1 : `from None` sur les sorties de la CLI ; `logger.exception` pour l'échec de sauvegarde ; l'autre message est sans trace voulue) |
| CO18 | 25 variables de boucle réaffectées | rien à changer : les 25 réaffectations relues sont des normalisations voulues (`token = token.strip()`…) |
| CO19 | Nettoyage (variables inutilisées, `noqa` obsolètes) | fait (lots 2-3 : 4 variables de boucle inutilisées renommées ; les `noqa` signalés en mode isolé documentent des règles volontairement non activées) |
| CO20 | Option fantôme `enable_fundamentals_features` | rien à changer : `features/equity_fundamentals.py` fait partie de l'empreinte du cache de variables et retirer le champ changerait l'empreinte des runs |
| CO21 | Copies de travail orphelines | fait (25/11 : `PATRICK-wt-lot9` et `PATRICK-wt-topbar` supprimées, branches fusionnées effacées) |
| CO22 | 9 tests sautés ou en échec attendu | rien à changer : tous les sauts dépendent de l'environnement (Windows, Node, gymnasium, git) ; le test au tirage fixe du simulateur tourne bien |
| CO23 | Synchronisation en échec la nuit du 23/11 | fait (lots 4-5 : cause = lecteur F:\ du Google Drive absent ; `sync auto` le note « Reporté » au lieu d'échouer) |
| CO24 | Protection automatique de l'aperçu | déjà fait : depuis l'incident du 10/10, le cache local écrit par fichier temporaire puis remplacement (`storage/cache_manager.save_dataframe`) : deux écritures simultanées ne laissent plus de fichier tronqué |
| CO25 | Décisions des banques centrales lues dans les titres | fait (lot 8 : `patrick audit cb-decisions` signale les trous plus longs que la cadence des réunions (Fed 63 j, BCE 56 j…) : une décision probablement manquée par la lecture des titres) |
| CO26 | Jours de changement d'échéance des contrats à terme | fait en partie (lot 6 : `patrick audit futures-rolls` repère les sauts au-delà de 5 écarts robustes près d'une échéance) ; retirer ces jours des étiquettes = décision (change tous les runs de contrats à terme) |
| CO27 | Erreurs pyright « valeur peut-être absente » | fait en partie (lots 2-3 : accès à None gardés dans les ordres limite, le transfert de mouvements et la sélection des fonds ; reste du bruit d'annotations pandas) |
| CO28 | Lecture DM de la sélection des fonds | déjà fait (`fund/selection._dm_evidence` lit la p unilatérale ; `test_a_model_significantly_worse_than_its_baseline_is_not_dm_evidence`) |
| CO29 | Verdict RL sans correction du nombre d'essais | fait (lot 1 : seuil de Šidák sur `stats.n_trials`) |
| CO30 | Dates brutes sur la fiche d'un actif | fait (lot 1 : dates relatives, date exacte au survol) |

## Fonctionnalités (FO)

| # | Proposition | Statut |
|---|---|---|
| FO1 | Ensemble de confiance de modèles (MCS) | fait (lot 6 : `validation/model_set.py`, MCS de Hansen-Lunde-Nason sur le Brier au holdout de tous les runs de la paire ; section de la fiche d'un actif, champion dans l'ensemble ou non) |
| FO2 | Test SPA / Reality Check | fait (lot 6 : SPA de Hansen contre le pile ou face, même section, p consistante) |
| FO3 | Prévision conforme | déjà fait : section « Prévision conforme » de la page d'un run (couverture par découpage et adaptative, taux d'abstention) |
| FO4 | Combinaison des modèles (stacking) | déjà fait : empilement disponible en option (`DEFAULT_STACKING_ENABLED`, ADR 0001), désactivé par défaut après mesure |
| FO5 | Méta-étiquetage | déjà fait : `validation/meta_labeling.py`, sur la page d'un run |
| FO6 | Cible à barrières triples | décision : le module `features/triple_barrier.py` existe ; en faire une cible change l'étiquette lue par une vingtaine de consommateurs (même blocage que la cible de volatilité, ADR 0011) |
| FO7 | Régime HMM comme variable | déjà fait : variable `hmm_filtered_stress_prob` (régime filtré par HMM, sans regard vers le futur) dans `features/vol_models.py` |
| FO8 | Score de robustesse d'un champion | fait (lot 6 : `validation/robustness.py`, note sur 100 en tête de la page d'un run, avec ce qui manque) |
| FO9 | Ré-entraînement automatique en cas de dérive | fait, réglage à toi (lots 4-5 : `patrick retrain auto`, dernière étape de la nuit, met en file les premiers runs conseillés dans le budget `auto_retrain_per_week` ; 0 par défaut) |
| FO10 | Rejouer la règle de sélection des fonds | déjà fait en partie : écart holdout / réel par champion sur /reel (D29) ; rejouer la sélection dans le passé contredit la règle à sens unique du pilote (une règle ne rejoue jamais le passé avec une sélection d'aujourd'hui) |
| FO11 | Mode « et si » d'un fonds | déjà fait en partie : « Aperçu » du pilote (réglages essayés sans être appliqués) ; une courbe rejouée irait contre la même règle à sens unique |
| FO12 | Historique daté des réglages d'un fonds | fait (lot 7 : migration 0060 `fund_settings_log`, chaque activation, changement et désactivation daté avec les réglages changés ; « Historique des réglages » dans le panneau) |
| FO13 | Attribution de performance | déjà fait : `fund/insight.attribution` (P&L par modèle, par classe d'actifs, par sens), panneau d'un fonds |
| FO14 | Rapport mensuel en PDF par fonds | fait (lot 7 : `fund/monthly_report.py`, « Rapport du mois (PDF) » dans le panneau : performance, attribution, ordres, positions, stress tests) |
| FO15 | Stress tests historiques | fait (lot 7 : positions ouvertes rejouées sur six crises (2000, 2008, 2011, 2018, 2020, 2022), sens et notionnel des dérivés compris ; dans le rapport et `/api/fund/strategies/{id}/stress`) |
| FO16 | Alertes de prix et de signal | fait (lot 8 : `patrick alerts add|list|remove|check`, seuils de prix et changement de direction d'un champion, une notification par séance, étape de nuit) |
| FO17 | Explication en clair de chaque prédiction | fait (lot 8 : phrase « Surtout à cause de… / Freinée par… » au-dessus de l'explication SHAP de la fiche d'un actif, sans modèle de langage) |
| FO18 | Comparaison de deux ré-entraînements | fait (lot 8 : `tracking/retrain_diff.py`, champion en titre contre celui qu'il a remplacé : variables entrées et sorties, hyperparamètres, métriques ; dans la frise des champions) |
| FO19 | Comparaison fonds / vraies opérations | fait (lot 8 : page d'un compte réel, « Comparer à un fonds » : rendement pondéré dans le temps du compte contre la valeur nette du fonds, même période) |
| FO20 | Import automatique des relevés | fait, réglage à toi (lot 8 : `patrick wealth import-folder`, réglages `import_folder` et `import_account`, doublons sautés, fichiers rangés dans importés/ ou refusés/, étape de nuit) |
| FO21 | Objectifs patrimoniaux | fait (lot 8 : versement mensuel qui atteint l'objectif à 50 % et à 80 %, même tirage que la projection, sur /placements) |
| FO22 | Exposition aux devises du patrimoine | fait (lot 8 : part du patrimoine réel cotée hors euro et répartition par devise, déduites du symbole, sur /patrimoine) |
| FO23 | Dividendes et détachements | déjà fait en partie : les dividendes versés entrent dans le P&L des positions des fonds (colonne `dividend` des cours) ; l'agenda des détachements reste à faire |
| FO24 | Volatilité implicite | fait (lot 8 : volatilité implicite (VIX, VXN, RVX, VXD, GVZ, OVX, EVZ) à côté de la prévision HAR, rapport implicite / prévue, sur la fiche d'un actif) |
| FO25 | Détecteur de paires cointégrées | fait (lot 8 : `patrick research pairs`, Engle-Granger, couverture, demi-vie, correction de Benjamini-Hochberg du nombre de paires) |
| FO26 | Planification des lots par créneau | fait (lot 9 : « Démarrer à » dans la file : le worker attend l'heure choisie sans prendre de job ni compter d'inactivité ; `/api/queue/hold`) |
| FO27 | Assistant de lancement par objectif | fait (lot 9 : `patrick launch-advice --minutes 30 [--target X]` : profil le plus approfondi dont la durée médiane réelle tient dans le temps donné) |
| FO28 | Résumé du matin lisible sur téléphone | fait, réglage à toi (lot 9 : `patrick morning`, `patrick-matin.html` sans montant ni compte dans le dossier `morning_folder`, étape de nuit) |
| FO29 | Mode démo sur base synthétique | fait (lot 9 : `patrick demo` : base synthétique dans son propre dossier et interface, sans toucher aux vraies données) |
| FO30 | Sauvegarde hors site chiffrée | fait, mise en place à toi (lots 4-5 : `patrick storage offsite --to <dossier>` et `offsite-restore` : instantané, zstd ou gzip, AES-256-GCM, phrase dans `PATRICK_BACKUP_PASSPHRASE`, 3 copies gardées ; dépendance facultative `[backup]`) |

## Visuel (VI)

| # | Proposition | Statut |
|---|---|---|
| VI1 | Cône de prévision | fait (lot 11 : cône à 68 % et 95 % sur 20 séances au bout de la courbe d'un actif, sigma HAR sinon écart-type des 60 dernières séances ; `/api/asset-stats`, `asset_stats.js`) |
| VI2 | Treemap d'un fonds | fait (lot 11 : positions ouvertes du panneau d'un fonds, surface = exposition notionnelle, couleur = sens du P&L, intensité = son ampleur ; `webapp/fund_visuals.py`) |
| VI3 | Cascade du rendement | fait (lot 10 : cascade gain avant frais → frais → financement → gain net dans le panneau d'un fonds) |
| VI4 | Carte de corrélation des positions | fait (lot 11 : bloc repliable du panneau d'un fonds, rendements d'un an lus dans les cours du fonds, ordre par regroupement hiérarchique) |
| VI5 | Calendrier en carte de chaleur | fait (lot 10 : calendrier des rendements quotidiens des 12 derniers mois sous la perte depuis le plus haut d'un fonds) |
| VI6 | Nuage risque / rendement des fonds | fait (lot 11 : une bulle par stratégie dans chaque catégorie de /fonds, volatilité en x, rendement depuis l'ouverture en y, taille = valeur) |
| VI7 | Courbe ROC avec curseur de seuil | fait (20/12 : sous les courbes ROC et précision-rappel de l'analyse d'un run, un curseur de seuil de P(hausse) donne la matrice haut / bas, la précision, le rappel, le taux de faux positifs et la part annoncée en hausse, avec un point orange sur les deux courbes ; seuils et comptes bruts portés par `stats_core.roc_curve`) |
| VI8 | Entonnoir de sélection des variables | fait (lot 11 : section « Entonnoir » de la page d'un run : séries, séries gardées, variables construites, variables retenues, et familles ; lu dans les métadonnées du modèle exporté) |
| VI9 | Importance des familles de variables au fil des plis | fait (20/12 : à côté de la carte des Jaccard de la page d'un run, poids de chaque famille pli par pli, pondéré par le rang du sélecteur ; la liste ordonnée des variables de chaque pli est enregistrée dans `pairwise_json` sans migration : nouveaux runs seulement, les anciens le disent) |
| VI10 | Frise de la nuit | fait (lot 11 : « Les dernières nuits » sur /sante, une ligne par nuit et une barre par étape ; lecture incrémentale du journal : ~30 s la première fois sur un journal de 2,8 Go, instantané ensuite) |
| VI11 | Jauge du disque et des caches | déjà fait : disque et tailles des dossiers de données sur /diagnostics (`analysis/diagnostics.py`) |
| VI12 | Étapes d'un run en frise | fait (lot 10 : frise des étapes en tête de la section « Durées » de la page d'un run) |
| VI13 | Mur de signaux | déjà fait : grand tableau cibles × horizons de /predictions, couleur par direction et fiabilité |
| VI14 | Carte du monde des marchés | fait (lot 11 : carte par région en tête de la page Indices, variation de la dernière séance de chaque place, rafraîchie avec le bandeau) |
| VI15 | Mini-courbes dans les tableaux | fait (20/12 : /runs, mesure de chaque pli de test de l'essai retenu contre le hasard en ML et DL, capital hors échantillon contre acheter et garder en RL ; /predictions, cours des dernières séances vus par les signaux live, dans l'instantané de la page ; SVG écrit côté serveur, `webapp/sparks.py`, une requête groupée pour les lignes affichées) |
| VI16 | Pastille de fraîcheur sur chaque chiffre | déjà fait en partie : page /data-freshness ; pastille sur chaque chiffre à faire |
| VI17 | Distribution des rendements d'un actif | déjà fait : distributions des rendements dans /exploration |
| VI18 | Week-ends et fériés grisés | fait (lot 10 : trous de plus de 4 jours grisés sur tous les graphiques du moteur commun, week-ends ordinaires exclus) |
| VI19 | Échelle logarithmique | fait (lot 10 : bouton « Échelle logarithmique » sur tous les graphiques en ligne du moteur commun) |
| VI20 | Zoom par sélection et mini-carte | déjà fait : zoom par sélection, déplacement et molette dans le moteur commun (D23) ; mini-carte à faire |
| VI21 | Couleur fixe par famille de modèle | fait (lot 11 : pastille de couleur par famille, la même sur la page d'un run, l'historique des champions, /reel ; `webapp/visual_tags.py`) |
| VI22 | Icône de classe d'actifs | fait (lot 11 : badge FX, CRY, FUT, VOL, MAC, IND, ACT devant les noms de /predictions et /runs) |
| VI23 | Comparateur de runs en « diff » | fait (lot 10 : lignes différentes surlignées et case « Seulement les différences » dans le comparateur de runs) |
| VI24 | Notes libres datées sur les courbes | fait (lot 11 : « Notes sur la courbe » sous le graphique d'un actif, trait vertical ✎ à la date ; table `chart_note`, migration 0061 ; propres à chaque PC, non partagées) |
| VI25 | Plein écran d'un graphique | fait (lot 10 : bouton « Plein écran » sur les graphiques du moteur commun) |
| VI26 | Synthèse personnalisable | fait (lot 11 : bouton « Personnaliser » de la Synthèse : monter, descendre, masquer chaque bloc ; gardé par ce navigateur) |
| VI27 | Mode dense des tableaux | fait (lot 10 : « Tableaux denses » dans /reglages, gardé par ce navigateur) |
| VI28 | Thème haute lisibilité | fait (lot 10 : « Haute lisibilité » dans /reglages : corps 112 %, texte secondaire au contraste plein, focus épais) |
| VI29 | Onglet du navigateur vivant | fait (lot 10 : titre de l'onglet « 45 % · cible » pendant un run, ⏸ en pause) |
| VI30 | Écran de démarrage du lanceur | déjà fait : fenêtre de démarrage du lanceur (`desktop/ui.py`, `_show_splash`) |

## Demande ajoutée en cours de chantier (25/11)

| # | Demande | Statut |
|---|---|---|
| X1 | Mettre à jour la copie stable même si un entraînement est en cours | fait (lot 10 : Réglages > Mise à jour, ou `python -m patrick.desktop update --after-run / --now`. « À la fin du run en cours » : le worker lit la demande entre deux jobs, s'arrête, l'assistant attend sa fin, met à jour, relance le serveur, qui relance la file ; le run en cours finit sur l'ancienne version. « Maintenant » : le worker est arrêté, la mise à jour passe, le run reprend où il en était (reprise du scan, A14), sa fin sur la nouvelle version. Jamais deux versions dans le même processus) |

