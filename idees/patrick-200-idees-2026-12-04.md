# PATRICK — 200 idées (implémentation, amélioration, correction, affichage)

Rédigé le 04/12/2026 à partir de `main` (3413bdf, PR #123). Lecture seule : rien n'a été modifié dans le dépôt.

**Légende**
- **[V]** : constaté en lisant le code ou la doc (chemin et ligne donnés). Ça reste à confirmer par un test avant de corriger (règle du projet).
- **[S]** : spéculatif. Le gain n'est pas démontré, ou dépend d'une hypothèse non vérifiée ici.
- Sans marque : proposition raisonnable et ancrée dans le code, sans mesure à l'appui.
- Exclus parce qu'un autre fil s'en occupe déjà : la garde des prix figés des cibles (ADR 0035), les mutants survivants de `dsr`/`diebold_mariano`, le comptage des lectures du simulateur dans `holdout_access`, et le DM sur score continu.

---

## 1. Implémentation (nouvelles fonctionnalités)

1. Ajouter une **régression logistique multinomiale régularisée** (L1/L2) comme 6e algo de `models/registry.py::ML_ALGOS`. La grille n'a aucune référence linéaire : la logistique n'apparaît que dans `stacking`, `meta_labeling` et `lasso_select`.
2. Ajouter un **modèle ordinal** (logit ordonné ou CORAL) : les 4 classes de `features/target.py` sont ordonnées (DOWN_FORT < … < UP_FORT), mais tous les algos les traitent comme nominales. [S]
3. Stocker le **vecteur de probabilités complet** (4 colonnes) dans `prediction` (migration 0063). Aujourd'hui seuls `y_proba` (top-1) et `p_up` sont gardés (`migrations/0007_cpcv_path_id.sql`), donc aucune log-loss multiclasse n'est recalculable après coup.
4. Ajouter le **Ranked Probability Score** (score propre pour classes ordonnées) dans `validation/metrics.py`. Dépend de l'idée 3.
5. Ajouter un **test de DeLong** sur l'écart d'AUC dans `pipeline/champion_duel.py`. Aujourd'hui il suffit d'un `AUC_dir` « strictement supérieur », sans test de significativité, d'où du remplacement de champion sur du bruit.
6. Ajouter le **test de Giacomini-White** (aptitude prédictive conditionnelle) en complément du DM : il dit si l'avantage du modèle dépend du régime (`trial.regime`).
7. Ajouter le **test de Pesaran-Timmermann** (capacité directionnelle, non paramétrique) dans `validation/direction.py`, à côté de l'AUC.
8. Brancher la **triple barrière** (`features/triple_barrier.py`, conservée non branchée) comme `TargetSpec` optionnelle derrière un drapeau. Le coût est connu : environ 20 consommateurs de l'étiquette (KNOWN_ISSUES, nettoyage 2026-10-12).
9. Ajouter un mode **« vol_target »** dans `simulate/engine.py::_position_from_score` (position = signal × σ_cible / σ̂_t). Le commentaire de `heuristic_leverage` reconnaît lui-même que ce mode ignore la volatilité.
10. Ajouter un **Kelly continu** f* = μ/σ², avec μ tiré de P(hausse) et des bornes de classes (`target.attrs["bounds"]`, déjà calculées pour `models/value.py`).
11. Modéliser des **coûts dépendant de la liquidité** (spread estimé par Corwin-Schultz à partir de high/low) dans le simulateur et le RL, une limite actée dans KNOWN_ISSUES (« coûts proportionnels »).
12. Construire une **série continue ajustée (back-adjusted)** dans `analysis/futures_rolls.py` : il faut passer de la détection des rolls à leur correction (KNOWN_ISSUES, « Contrats à terme continus Yahoo »). [S] : sans source de contrats individuels, les dates de roll restent estimées.
13. Ajouter des **IC par bootstrap stationnaire** (Politis-Romano) pour l'AUC, le Brier et le F1 du holdout dans `validation/metric_panel.py`, en réutilisant `strategylab/robustness.stationary_bootstrap`.
14. Ajouter un **IC du Sharpe corrigé de l'autocorrélation** (Lo 2002) dans `simulate/metrics.py` : les positions en tranches sur h jours rendent les rendements quotidiens autocorrélés.
15. Ajouter le **Probabilistic Sharpe Ratio** au résultat de `/simulate` (il existe dans `strategylab/robustness.psr`, à mutualiser plutôt que dupliquer).
16. Ajouter la **calibration de Venn-Abers** comme 3e méthode dans `models/calibration.py`, avec de meilleures garanties sur le petit échantillon de calibration (~7,5 % de l'historique). [S]
17. Calibrer **les 4 classes** (temperature scaling ou Dirichlet), pas seulement `p_up` (KNOWN_ISSUES : « seul p_up passe par le calibrateur »).
18. Ajouter un **conformal Mondrian par classe** sur les 4 classes dans `validation/conformal.py`, qui ne couvre aujourd'hui que {down, up}.
19. Ajouter le **MDA par clusters** (permutation de groupes de variables corrélées, AFML ch. 6) dans `selection/` : SHAP répartit l'importance entre variables corrélées, ce qui la dilue.
20. Ajouter une sélection par **knockoffs** (contrôle du FDR sur les variables) comme 5e sélecteur de `selection/registry.py`. [S] : les hypothèses d'échangeabilité sont mal tenues en séries temporelles.
21. Définir les **régimes par HMM filtré** (déjà dans `features/vol_models.hmm_filtered_stress_prob`) au lieu des terciles de `features/target.py::regime_series`. [S]
22. Brancher la **détection de ruptures** (`econometrics/breaks.py`) dans `validation/drift_policy.py` comme 3e motif d'action (« rupture » à côté de « retrain » et « watch »).
23. Ajouter **ADWIN** comme détecteur alternatif à Page-Hinkley dans `validation/drift.py` (fenêtre adaptative, sans paramètre de magnitude). [S]
24. Ajouter un **score d'extrapolation** (distance de Mahalanobis des variables du jour au nuage d'entraînement) dans `live/predict.py` : « le modèle sort de son domaine ».
25. Faire la **moyenne des probabilités du MCS** dans `fund/signal_score.py` : `validation/model_set.py` calcule l'ensemble de confiance et sa docstring propose ce moyennage, mais rien ne le consomme.
26. Ajouter une **cible de volatilité** (régression du RV futur, évaluée en QLIKE), dont la faisabilité est déjà cadrée (`docs/modelisation/cible-volatilite-faisabilite-2026-11-02.md`).
27. Ajouter une **régression quantile** (LightGBM quantile) du rendement à l'horizon, d'où on déduit les 4 classes : une alternative à `models/value.py`, qui suppose une forme de distribution. [S]
28. Entraîner un **modèle global par classe d'actifs** (un modèle sur toutes les cibles, avec l'identifiant de l'actif en variable), dans le prolongement de l'ADR 0012. [S] : plus d'échantillon, mais un risque de fuite entre actifs corrélés.
29. Ajouter des **variables transversales** (rang du momentum ou de la vol de la cible dans son univers) dans `features/cross_market.py`.
30. Ajouter les **surprises macro** (réalisé − consensus) à partir de `data/econ_calendar.py` (migration 0058), avec un délai de publication géré par `data/publication_lag.py`.
31. Ajouter le **positionnement CFTC COT** (hebdo, publié le vendredi pour le mardi) comme variable de contexte pour les matières premières et le FX. [S] : signal faible dans la littérature récente.
32. Créer une commande **`patrick reproduce <run_id>`** qui rejoue un run depuis `tracking/manifest.py` et compare les digests comme `benchmark compare`.
33. Étendre le simulateur au **portefeuille multi-cibles** (aujourd'hui « v1 single-asset », en-tête de `simulate/engine.py`), avec une allocation HRP/ERC (`tracking/hrp.py`, `fund/risk_parity.py`) sur les signaux.
34. Backtester les **alertes actionnables** (ADR 0034) : quel hit rate auraient eu les alertes émises depuis leur création ?
35. Ajouter un **mode « ombre » du challenger** : il prédit en live sans décider, et il est jugé sur des données réellement postérieures. C'est la seule réponse propre à la limite « duel = sélection sur le holdout » (KNOWN_ISSUES).
36. Ajouter un **holdout gelé glissant** : les mois postérieurs à la date du duel servent de vrai test forward (`tracking/live_record.py`), jamais relus pour choisir.
37. Générer des **mondes nuls réalistes** (GARCH à queues épaisses, bootstrap par blocs des vrais rendements) dans `tests/pipeline/test_null_world_validity.py`. Les marches aléatoires gaussiennes sous-estiment le risque de faux positifs.
38. Ajouter un **placebo par permutation de labels en blocs** (distribution nulle du F1/AUC pour chaque run) dans `validation/placebo.py`, qui ne fait que le décalage.
39. Calculer et afficher la **Minimum Backtest Length** (Bailey et al. 2014) : la longueur d'historique minimale pour N essais, à côté de `validation/history_length.py`.
40. Estimer le **nombre effectif d'essais** (clustering ONC des essais par corrélation de leurs prédictions) pour le DSR et la correction de Sidak : le `n_trials` brut de `trial_registry` compte chaque essai Optuna comme indépendant.
41. Brancher le **meta-labeling** sur la taille de position du simulateur (proba méta → taille) : `validation/meta_labeling.py` produit la probabilité, ni `simulate/` ni `fund/` ne l'utilisent.
42. Ajouter une **cible alpha sectorielle** (contre l'ETF du secteur, pas seulement l'indice) dans `features/alpha_target.py`.
43. Écrire un **client Python léger** de l'API JSON (`/api/…`) pour les `notebooks/`, afin de relire runs et prédictions sans SQL direct.
44. Enregistrer un **journal d'expériences avec hypothèse a priori** : un champ « hypothèse, critère de succès » saisi AVANT le lancement, figé dans le manifeste (pré-enregistrement à la manière des essais cliniques).
45. Ajouter un **test de stabilité temporelle des coefficients SHAP** (dérive des importances entre plis) dans `selection/stability.py`, en complément du Jaccard des ensembles.
46. Ajouter une **prévision d'ensemble par « bagging » temporel** (plusieurs fenêtres de départ) pour réduire la variance du modèle choisi, qui est la cause identifiée du DM « pire que la baseline » dans les mondes nuls (KNOWN_ISSUES, lecture (a)). [S]
47. Calculer un **seuil de décision optimisé par les coûts** : seuil de P(hausse) qui maximise le rendement net attendu à partir de `break_even_cost_bps`, au lieu du 0,55 fixe de `SimParams.threshold`.
48. Proposer le **refus de prédire** (abstention) en live quand l'ensemble conforme vaut {down, up} : l'état « pas d'avis » existe dans `validation/conformal.py`, mais `live/predict.py` affiche quand même une classe.
49. Ajouter un **rapport de diff entre deux runs** (config, variables retenues, métriques, prédictions divergentes), en CLI et en JSON, sur la base de `analysis/compare.py`.
50. Ajouter un **export « dossier de validation »** par champion (manifeste, métriques holdout, DSR, PBO, MCS, accès au holdout) en un seul fichier signé par digest, pour l'archivage.

---

## 2. Amélioration (performance, robustesse, méthodologie)

1. **Paralléliser Optuna** (études indépendantes, rejeu de `TrialRecorder` dans le parent), le reste à faire nommé dans `docs/NEXT_STEPS.md` Sprint 2.
2. **Chronométrer proprement** l'étape 2 du Sprint 2 (`PATRICK_SCAN_JOBS`) sur une machine au repos. La seule mesure (1538 s) est inutilisable, et c'est dit dans NEXT_STEPS.
3. Mettre en place le **PreparedFoldCache** (`holdout_diagnostic`, `final_holdout`, tuning), le point 3 de NEXT_STEPS, jamais fait.
4. Passer `PATRICK_PARAMETRIC_JOBS` à **2 par défaut** quand la RAM le permet (−14 % de durée mesuré, pic RSS 525 → 1002 Mo), avec une garde mémoire de `system/resource_budget.py`.
5. Tester **jobs = 3 ou 4 pour les pools paramétriques** avec les threads BLAS fixés (non fait, NEXT_STEPS).
6. **Ajuster les covariances de Kalman par EM** sur le train dans `features/vol_models.kalman_filtered_level`. Aujourd'hui elles valent 10 % de la variance du niveau et des différences, un choix arbitraire (voir aussi correction 10).
7. **Remplacer la correction de Sidak par une version à k effectif** dans `tracking/stats.py::fdr_across_targets`. 1 − (1 − p_min)^k suppose k runs indépendants, alors que les runs d'une même cible sont très corrélés : c'est très conservateur, et le DM a déjà peu de puissance.
8. Proposer **Benjamini-Yekutieli** en option de `validation/fdr.py` (valide sous dépendance quelconque) et afficher l'écart avec BH. Cibles corrélées (^GSPC, SPY) : BH n'est justifié que sous dépendance positive (PRDS).
9. **Passer `n_wf_folds` à 6 par défaut** (`config/defaults.py:69`, = 5) : avec 5 plis, `compute_pbo` jette le plus ancien et garde 4 blocs, sous `pbo_reliability.MIN_BLOCKS = 6`. Le PBO walk-forward par défaut n'est donc jamais fiable (voir correction 4).
10. **Calculer le PBO sur la métrique de sélection** (AUC_dir, ADR 0023) au lieu de F1_dir (`tracking/stats.py::pbo_for_target`, `metric="F1_dir"`).
11. **Stocker les métriques sans arrondi** (`validation/metrics.py` arrondit à 4 décimales) : on évite les ex-aequo artificiels dans le classement, la règle 1-SE et le PBO.
12. **Purger côté train par le lookback maximal des variables**, pas par `horizon` (CPCV et embargo walk-forward), voir corrections 6 et 12. Il faut un attribut `max_lookback` sur chaque constructeur de variables.
13. **Réajuster les variables paramétriques pli par pli en CPCV** (EGARCH, Kalman, HMM ajustés une fois sur tout l'historique, approximation documentée dans KNOWN_ISSUES).
14. **Ajuster les seuils de classes sur l'ensemble du train en CPCV**, pas sur le seul groupe 0 (même section de KNOWN_ISSUES).
15. **Verrouiller les dépendances pour Windows et Python 3.12+** (`uv lock` ou pip-tools multi-plateforme). Le seul verrou est `.github/constraints-py311.txt`, alors que l'appli tourne sous Windows.
16. Lancer les **tests de mutation sur `fdr`, `pbo` et `purge`** et pas seulement le mensuel global (fdr 84/100, pbo 79/112, purge 39/52 au 20/10), hors dsr/DM traités ailleurs.
17. **Remplacer le délai fixe de 240 s des tests web lents** par un budget relatif au temps CPU du process ou à un étalon mesuré au démarrage (`test_webapp_smoke.py`, KNOWN_ISSUES « Instable »).
18. **Remplacer le polling par des Server-Sent Events** pour la progression des runs : `app.js` interroge toutes les 1,5 s, `refresh_bar.js` toutes les 2 s, `machine.js`, `news.js`, `earnings.js`… Moins de requêtes SQLite pendant un run.
19. **Grouper les écritures SQLite** par pli (point 4 de NEXT_STEPS : négligeable sur le benchmark, à re-mesurer sur un run réel de 20 cibles).
20. **Découper `pipeline/engine.py`** (2691 lignes) et `webapp/app.py` (3091 lignes, 77 routes alors que `routes/` existe) : le coût de revue et le risque de régression montent avec la taille.
21. **Contrôler la reproductibilité des modèles DL** (`torch.use_deterministic_algorithms`, graines par pli) dans `models/deep.py`, et la vérifier par un golden dédié.
22. Corriger le **contexte de fenêtre des modèles DL** : les `lookback − 1` premières lignes de chaque pli de prédiction utilisent la fin du TRAIN comme contexte, à travers la purge (KNOWN_ISSUES). Exclure ces lignes de l'évaluation plutôt que les approximer.
23. **Pondérer par unicité aussi en DL** (`models/uniqueness.py` est utilisé par le moteur ML via `sample_weight`, vérifier qu'il l'est dans `deep.py`). [S]
24. **Valider empiriquement BRIER_TOLERANCE = 0,005** (`validation/metric_panel.py:80`) par simulation : quel taux de faux remplacements à talent égal ?
25. **Décorréler les graines** du stacking : `models/stacking.py` tire des hyperparamètres au hasard. Il faut vérifier que la graine dépend du pli ET du run, sinon les bases sont identiques d'un pli à l'autre. [S]
26. **Mesurer la dérive de calibration** (`validation/calibration_drift.py`) avec un test formel (Spiegelhalter, ou Hosmer-Lemeshow par blocs) plutôt qu'un seuil sur l'ECE, qui dépend du nombre de classes de l'histogramme.
27. **ECE adaptative** (bacs à effectif égal) dans `models/calibration.py::expected_calibration_error` (10 bacs de largeur égale : bacs vides aux extrêmes).
28. **Réestimer le seuil de Page-Hinkley** quand l'horizon change : la calibration (~5 % de fausses alertes sur 250 appels) a été faite à un horizon. Vérifier qu'elle tient à h = 20 et h = 60 (`validation/drift_policy.py`).
29. **PSI à bacs fixés sur le train** et lissage des bacs vides dans `validation/drift.py`. Le PSI est sensible au découpage (vérifier l'implémentation actuelle).
30. **Contrôler la consommation mémoire** des pools de variables (`features/pool_cache.py`) avec une éviction LRU bornée en Mo, et pas seulement en nombre d'entrées.
31. **Mettre en cache les téléchargements FRED** comme `yfinance_source` (cache de 7 jours) pour l'Exploration hors ligne (KNOWN_ISSUES « Exploration »).
32. **Valider les données à l'ingestion** avec un schéma explicite (pandera) dans `data/quality.py` : bornes, monotonie des dates, unités.
33. **Relever le seuil de corrélation de rang du garde d'alignement** (0,30, `data/alignment.py`) en l'adaptant à la longueur de série. À n petit, 0,30 laisse passer du bruit. [S]
34. **Tester la sensibilité aux paramètres de cible** (`flat_vol_mult = 0,25`, quantiles 25/75) : les résultats tiennent-ils à 0,20/0,30 et 20/80 ? Le choix a été figé par l'ADR 0008 sans étude de sensibilité publiée.
35. **Comparer systématiquement à une baseline linéaire** dans le duel : un champion qui ne bat pas une logistique sur 5 variables n'apporte rien (dépend de l'implémentation 1).
36. **Réduire le coût CPCV** (60 sélections distinctes, NEXT_STEPS « méthodologique ») par l'ordre SHAP partagé, déjà fait en walk-forward (`engine._SHAP_ORDERS`).
37. **Élaguer Optuna plus tôt** (Hyperband plutôt que médiane) : 39/80 essais déjà élagués, à comparer en champion et en durée (NEXT_STEPS). [S]
38. **Tester l'effet de SMOTE sur la calibration** : `validation/direction.py` note que SMOTE décale les probabilités. Le désactiver par défaut quand la calibration est active ?
39. **Robustesse aux jours fériés croisés** : vérifier `data/session_calendar.py` sur les paires EU/US (variables américaines alignées sur une cible européenne un jour férié US).
40. **Mesurer le coût de la règle 1-SE** sur la performance holdout (avant/après sur les runs rejoués), décision de l'ADR 0006 non chiffrée sur données réelles. [S]
41. **Sauvegarde hors site chiffrée** (`storage/offsite.py`) : vérifier le chiffrement au repos, la base contient le patrimoine.
42. **Tester la restauration** de sauvegarde en CI (`tracking/backup_verify.py`) : sauvegarder, restaurer, puis migrer jusqu'à la dernière version.
43. **Gérer les conflits OneDrive** sur les fichiers partagés (`sync/merge.py`) : un fichier « -PC2 » créé par OneDrive doit être détecté et fusionné, pas ignoré.
44. **Réduire les `except Exception`** (143 occurrences dans le paquet) : les remplacer par des exceptions ciblées là où une erreur silencieuse fausse un résultat (calcul statistique, ingestion).
45. **Vérifier la version de Python des deux PC** avant chaque mise à jour (`desktop/update.py`), pour transformer la mise en garde de KNOWN_ISSUES (« retour en arrière automatique ») en contrôle préalable.
46. **Mesurer la puissance du pipeline** sur des mondes à signal FAIBLE (Sharpe 0,3 à 0,5, réaliste) et pas seulement 1,9 à 9,2 (`test_null_world_validity.py`) : quelle taille d'effet le pipeline détecte-t-il ?
47. **Augmenter le nombre de mondes nuls** du test hebdomadaire (12 → 50) en le passant en matrice GitHub Actions : 12 tirages laissent un PBO à écart-type ~0,3.
48. **Profiler le démarrage de la webapp** (imports lourds catboost/lightgbm/torch au chargement de `app.py`) et charger les modules à la demande.
49. **Ajouter une politique de rétention** des prédictions des runs archivés (la table `prediction` grossit à chaque essai), avec export Parquet puis purge.
50. **Ajouter des tests de propriétés Hypothesis** sur `features/target.build_target` (aucune étiquette ne dépend d'un prix postérieur au cut, ordre des classes respecté), sur le modèle des tests déjà faits pour les découpeurs.

---

## 3. Correction (bugs et faiblesses trouvés dans le code ou la doc)

1. **[V] Le DSR utilise la mauvaise dispersion.** `validation/dsr.py::deflated_sharpe_ratio` calcule SR0 = E[max] avec `_sharpe_std_error` du Sharpe de la stratégie retenue, alors que Bailey-López de Prado (2014, éq. 6) utilisent l'écart-type TRANSVERSAL des Sharpe des N essais. `strategylab/robustness.deflated` fait la bonne version : le dépôt a deux DSR qui divergent.
2. **[V] Les deux DSR n'estiment pas les moments de la même façon.** `dsr.py` prend `scipy.stats.skew` et `kurtosis` biaisés (`bias=True` par défaut), `strategylab.psr` prend pandas (non biaisés). Même série, deux DSR différents : à unifier dans un seul module.
3. **[V] Le PBO mélange des périodes différentes.** `tracking/stats.py::pbo_for_target` pivote par `fold_index` des essais de runs DIFFÉRENTS : le bloc k d'un run de mars et celui d'un run de novembre ne couvrent pas la même période (fin de données, holdout). Les « blocs » CSCV ne sont donc pas des tranches temporelles communes.
4. **[V] Un seul run à 6 plis efface les autres du PBO.** Dans le même pivot, un seul run avec `n_wf_folds = 6` crée une colonne 5 vide pour tous les autres essais, et `dropna()` les supprime en silence : le PBO ne porte plus que sur les runs à 6 plis.
5. **[V] Le PBO mélange des définitions de cible.** `pbo_for_target` n'isole ni `method_version` (cibles méthode 1 et méthode 2, `features/target.py::spec_for`) ni la règle 1-SE : des F1 non comparables entrent dans la même matrice.
6. **[V] La purge CPCV après un groupe de test est trop courte.** `validation/cpcv.py::_purge_around_test_groups` retire `horizon` barres, avec la justification « feature window up to horizon bars ». C'est faux pour les variables à 60 j (`target.VOL_WINDOW`), 252 j ou EGARCH : à h = 1, une seule barre protège le train qui suit un groupe de test.
7. **[V] Une hausse peut être étiquetée « baisse forte ».** Dans `features/target.py::classify`, si q25 > 0 (tendance forte, horizons longs : taux de hausse de 0,81 à 252 j sur le S&P selon `horizons-longs.md`), un rendement POSITIF sous q25 devient DOWN_FORT, et `validation/metrics._DIR_MAP` le compte comme BAISSE dans F1_dir et Acc_dir. Le cas est reproduit volontairement dans `models/value.py:116`, mais il fausse les métriques de direction.
8. **[V] Deux replis incohérents pour un régime inconnu.** `classify` et `classify_return` retombent sur `(0, 0)`, alors que `attrs["bounds"]` (même fonction) et `live_class_thresholds` retombent sur `thr["GLOBAL"]`.
9. **[V] Un `bfill()` regarde vers l'avant.** `features/target.py:113/179` (`series.ffill().bfill()`) et `features/vol_models.py:175` (Kalman) remplissent les premières valeurs manquantes avec un prix FUTUR : look-ahead minime, limité aux premières lignes, mais contraire à la règle du projet.
10. **[V] Le filtre de Kalman dépend de la longueur du train.** `kalman_filtered_level` fixe `observation_covariance = 0,1 × var(niveau du train)` : sur un prix en tendance, cette variance croît avec la longueur du train, donc la même variable change d'échelle de lissage d'un pli à l'autre.
11. **[V] Une date inconnue n'est jamais purgée.** Dans `validation/purge.py::compute_would_purge`, une date absente de `all_dates` renvoie `fwd_date = d`, donc n'est jamais purgée et sans avertissement. Il faudrait lever une erreur ou purger par défaut.
12. **[V] L'embargo est trop court à petit horizon.** Le défaut `embargo_bars = horizon` (`validation/embargo.py`) donne 1 barre à h = 1, alors que la docstring justifie l'embargo par les fenêtres glissantes (60 à 252 j). Même faiblesse que le point 6, côté walk-forward.
13. **[V] L'égalité compte contre le meilleur dans le PBO.** `validation/pbo.py::compute_pbo` calcule le rang OOS avec `<` strict : les ex-aequo (fréquents avec des métriques arrondies à 4 décimales) gonflent le PBO. Il faut le rang moyen.
14. **[V] Une variable calculée n'est jamais lue.** `simulate/engine.py:449` calcule `n_configs = count_simulations_for_target(...)` puis ne s'en sert jamais (le DSR prend `count_registered_trials`).
15. **[V] La docstring de `validation/dsr.py` est périmée.** Elle dit « not yet called from pipeline… nothing to apply it to », alors que `simulate/engine.py`, `fund/kpis.py` et `earnings/studies/*` l'appellent.
16. **[V] La docstring de `features/fracdiff.py` est périmée.** Elle dit « relié à aucun entraînement », alors que `pipeline/engine.py:82` l'importe pour la méthode 3 (ADR 0011).
17. **[V] La docstring de `validation/pbo.py` contredit le garde de fiabilité.** Elle présente 4 blocs et 6 combinaisons comme le cas par défaut, alors que `pbo_reliability.MIN_BLOCKS = 6` refuse ce cas. Il faut changer le défaut ou la doc (voir amélioration 9).
18. **[V] `config_hash` dépend de `output.dir`** (NEXT_STEPS, « Anomalies notées ») : le nom de l'étude Optuna change avec le dossier, donc on ne peut reprendre un run que dans son dossier. Signalé, jamais corrigé.
19. **[V] KNOWN_ISSUES dit Black-Litterman supprimé** (nettoyage du 2026-10-12, « le module `tracking/black_litterman.py` »), alors que le fichier existe et qu'une section du 18/10 le décrit. Il faut une ligne « réintroduit le … ».
20. **[V] KNOWN_ISSUES dit l'univers « limité à `^VIX` »** (section « Plomberie future volontaire »), ce qui est faux depuis le multi-actifs. La justification du code de `research/phase9.py` est donc à revoir.
21. **[V] KNOWN_ISSUES parle de « ces trois échecs »** (section « Contexte de découverte ») alors que six sont listés comme résolus : section périmée.
22. **[V] Les essais élagués disparaissent du PBO.** `pbo_for_target` les retire via `dropna()` (plis incomplets). L'élagage est lui-même une sélection : les exclure biaise le PBO vers le bas. Au minimum, il faut compter et afficher ces exclusions. [S] sur l'ampleur.
23. **[V] Les tests de `pbo_reliability` ne couvrent qu'un seul cas.** Ils vérifient que le PBO recalculé égale `compute_pbo`, mais ni les ex-aequo ni les NaN : `np.argmax` sur une ligne NaN choisirait l'essai NaN. Appelé directement par `earnings/studies/strategies.py:129` sans `nan_to_num`, à vérifier.
24. **[V] Les prix yfinance sont réajustés en arrière.** `data/sources/yfinance_source.py` appelle `auto_adjust=True` : chaque nouveau dividende ou split réajuste TOUT l'historique passé. Les variables de NIVEAU (régimes de la méthode 1, Kalman, fracdiff) et les caches (`features/pool_cache.py`) d'un même actif changent donc d'un téléchargement à l'autre. Il faut vérifier comment `data/store.py` traite cette réécriture dans les snapshots « immuables ».
25. **[V] Le portage des positions courtes n'est pas modélisé.** `carry_bps_per_year` est symétrique (`exposure.abs()`) : un short sur action paie le coût d'emprunt et le dividende, un long finance sa position. Un seul taux pour les deux sens est faux dans au moins un cas.
26. **[V] Le DSR de `fund/kpis.py::deflated` est calculé sur la VL du fonds en jours ouvrés** mais avec `periods_per_year = 252` par défaut, même pour un fonds qui détient de la crypto (365 j). C'est cohérent si la VL est ramenée aux jours ouvrés, à vérifier.
27. **[V] Le duel sur AUC ignore la taille de l'échantillon.** Sans test (implémentation 5), un holdout de 15 mois à h = 20 donne environ 16 blocs indépendants : un écart d'AUC de 0,01 y est du bruit, et le champion change quand même.
28. **[V] Le fallback de `_directional_score`** reste branché sur les seuils (0,55) alors que sa docstring dit qu'il « n'est pas une probabilité » et que « les seuils n'y trient plus les signaux par conviction ». Il faudrait interdire le mode `threshold` quand `score_source = confidence`.
29. **[V] `heuristic_leverage` est mal nommé.** `kelly_fraction` y est un multiplicateur de levier (« not Kelly formula », commentaire de `SimParams`) : le nom trompe l'utilisateur sur `/simulate`. Il faut le renommer (`leverage_scale`) avec un alias de compatibilité.
30. **[V] La règle de déclenchement de la dérive compte les appels non indépendants.** `drift_policy` demande au moins 30 appels « indépendants, un tous les `horizon` séances ». À h = 60, cela fait 7 ans de live : le motif `retrain` est pratiquement inatteignable aux longs horizons. Il faut le dire dans l'interface plutôt que d'afficher « pas de dérive ».
31. **[V] Le DM bilatéral est « pire que la baseline » dans 3 mondes nuls sur 12** (KNOWN_ISSUES, lecture (a) retenue) : le pipeline sélectionne des modèles qui font PIRE qu'une persistance sur du bruit. Rien dans le duel ne l'empêche, alors qu'une garde « ne pas exporter un champion significativement pire que sa baseline » serait simple.
32. **[V] La p-value de `dm_result` est stockée bilatérale** et convertie à la lecture (`one_sided_better_p`) : tout futur lecteur qui oublie la conversion réintroduit le bug du 2026-10-07. Il faut stocker aussi la p-value unilatérale. Distinct du fil « DM sur score continu ».
33. **[V] 11 runs avec calibration n'ont pas été relancés** (KNOWN_ISSUES, « P(hausse) du jour ») : leur `p_up` live n'est pas calibrée. À relancer, ou à marquer visiblement comme non calibrés.
34. **[V] Une ancienne règle reste active à la reprise.** `patrick resume` relit les runs sous l'ancienne règle 1-SE (KNOWN_ISSUES) : un run repris et un run relancé ne sont donc pas comparables, et rien dans l'interface ne le signale.
35. **[V] Le `^VIX` est « non investissable »** mais le simulateur et le RL calculent un rendement dessus (KNOWN_ISSUES, RL). Un Sharpe sur `^VIX` ne devrait pas entrer dans le DSR ni dans les tableaux de performance.
36. **[V] Les causes de la CI rouge d'octobre (8 au 16/10) ne sont pas toutes élucidées** (KNOWN_ISSUES, dernier point) : à clore ou à documenter comme « non reproductible ».
37. **[V] `trial.category` est une colonne morte** depuis le retrait des catégories de modèles (KNOWN_ISSUES, 2026-11-02). Elle peut se retirer par une reconstruction de table, comme la migration 0007 l'a fait pour `prediction`.
38. **[V] Des fonctions à moitié branchées** (`exclude_symbol`, `list_drift_psi_history`, `list_phase9_snapshots` dans `tracking/db.py`) : soit on les branche, soit on les retire avec leurs tables. « Conservées » sans échéance, elles deviennent de la dette.
39. **[V] `research/phase9.py` (`StrategyEngine`…) est de la plomberie sans échéance** : à retirer, ou à rattacher à une ADR avec un critère d'entrée.
40. **[V] `validation/metrics.py::metrics` renvoie `AUC_ovr_4cls = NaN` en silence** quand `align_proba` reçoit une forme inattendue (il la renvoie telle quelle, puis `roc_auc_score` lève une erreur qui est avalée). Il faut au minimum journaliser.
41. **[V] Le docstring de `features/target.py::build_target` décrit encore les terciles de NIVEAU** comme règle, alors que la méthode 2 utilise la volatilité : à mettre à jour.
42. **[V] La règle des 20 ans d'historique minimum** (`data/ingest.py`) rend fragiles les tests à date absolue (KNOWN_ISSUES points 1, 2, 4 et 6, même famille 4 fois). Un test de dépôt qui interdit les dates littérales dans les fixtures éviterait la 5e.
43. **[V] `fdr_across_targets` donne p = 1 aux cibles sans DM.** Elles entrent ainsi dans m (choix F05 prudent) : avec beaucoup de cibles CPCV seules, le seuil BH devient très strict pour les autres. Il faut afficher m et sa composition à côté du verdict.
44. **[V] Aucune protection contre une calibration ajustée sur trop peu de lignes de classe minoritaire.** `models/calibration.calibration_split` exige 20 lignes au total, pas par classe : une isotonique sur 3 « hausse forte » est instable.
45. **[V] La conversion P(hausse) → rendement attendu dans Black-Litterman** suppose des tailles de hausse et de baisse égales (KNOWN_ISSUES). Les bornes de classes de `target.attrs["bounds"]` donnent l'asymétrie réelle gratuitement.
46. **[V] Le prior Black-Litterman est HRP faute de capitalisations** : ce n'est plus un prior d'équilibre, donc l'interprétation « vues vs marché » ne tient plus. À renommer dans l'interface ou à documenter.
47. **[V] Les flux d'actualités relus plus de 72 h après publication** sont stockés puis écartés des agrégats (KNOWN_ISSUES) : à vérifier qu'ils sont aussi exclus de `text/novelty.py`, sinon la nouveauté est biaisée.
48. **[V] `test_dependency_floors.py` ne couvre que les extras base, dev et web** : les extras `deep` et `rl` (torch, gymnasium) peuvent casser l'installation Windows sans aucune alerte.
49. **[V] Les 33 termes du glossaire sans icône d'aide** (KNOWN_ISSUES) : soit on les rattache, soit on les retire. Un glossaire que rien ne pointe vieillit sans relecture.
50. **[V] Deux registres d'essais, deux définitions de la famille.** `simulate/engine.py:453` compte dans `dsr_n_trials` tous les essais de la cible, horizons descriptifs (504/756 j) compris (`count_registered_trials` sans horizon), alors que `fdr_across_targets` exclut ces horizons. Il faut choisir une seule règle et l'écrire dans METHODOLOGY.md.

---

## 4. Affichage (webapp, interface, reporting)

1. Afficher sur la page d'un run (`run_detail.html`) un **bandeau « niveau de preuve »** qui synthétise en une ligne DSR, PBO (avec sa fiabilité), DM unilatéral, MCS et nombre de lectures du holdout.
2. Afficher l'**AUC corrigée du biais du gagnant** (`validation/winner_bias.py`) À CÔTÉ de l'AUC brute, partout où un champion est affiché, et pas seulement sur la page du run.
3. Ajouter un **diagramme de fiabilité** (calibration) interactif de `p_up`, par pli et sur le holdout, avec l'histogramme des probabilités dessous (`chart_kit.js`).
4. Afficher une **matrice de confusion 4 × 4** normalisée par ligne, avec la direction surlignée, sur la page d'un run : elle rend visible le problème « hausse étiquetée baisse forte » (correction 7).
5. Afficher la **courbe de PBO** : la distribution des logits CSCV (histogramme) au lieu d'un nombre seul, avec l'IC bootstrap de `pbo_reliability`.
6. Afficher **l'ensemble de confiance MCS** (`validation/model_set.py`) sous forme de tableau trié, avec une barre « distinguable / indistinguable du meilleur ».
7. Ajouter un **entonnoir des essais** (`_run_funnel.html`) avec le nombre effectif d'essais à côté du brut (dépend de l'implémentation 40).
8. Ajouter une **frise des accès au holdout** par cible (qui l'a lu, quand, pour quel duel), à partir de `holdout_access`.
9. Afficher la **heatmap Jaccard de stabilité des variables** pli × pli (`selection/stability.py`) au lieu de la seule moyenne.
10. Afficher un **graphique SHAP par pli** (beeswarm) pour voir si l'importance d'une variable change de signe entre plis.
11. Ajouter un **mode « comparer deux runs » côte à côte** avec diff de configuration surlignée (`compare_runs.html` existe : ajouter le diff YAML).
12. Afficher sur `/predictions` un **indicateur d'extrapolation** (implémentation 24) en icône à côté de chaque signal.
13. Afficher en live **l'ensemble conforme** ({hausse}, {baisse}, « pas d'avis ») à la place d'une classe forcée quand le modèle n'a pas d'avis (implémentation 48).
14. Afficher sur `/simulate` la **courbe de sensibilité aux coûts** (Sharpe net en fonction des bps), avec le point mort `break_even_cost_bps` marqué.
15. Afficher les **drawdowns** (underwater plot) et la durée du plus long drawdown sur `/simulate` et la page fonds.
16. Afficher la **distribution des rendements par trade** (histogramme et QQ-plot) dans le simulateur, pour voir les queues épaisses qui pèsent sur le DSR.
17. Ajouter un **« pourquoi pas de signal ? »** sur `/predictions` : la raison quand une cible n'a pas de prédiction du jour (données périmées, champion suspect, prix figé…), en un clic.
18. Ajouter une **page « santé statistique globale »** : le nombre de cibles testées, m de BH, les découvertes BH, le taux de découvertes attendu sous H0. C'est le tableau de bord de l'ensemble du projet.
19. Afficher pour chaque champion une **carte de régimes** : la performance par CALM, NORMAL et STRESS, avec effectifs et IC.
20. Afficher le **taux de base** (hausse inconditionnelle) à côté de chaque métrique de direction : un F1_dir de 0,54 sur une cible à 81 % de hausse ne se lit pas comme sur une cible à 50 %.
21. Ajouter un **export PDF propre d'un run** (graphiques compris) : `core/text_pdf.py` ne fait que du texte. Une impression via `@media print` de `run_analysis_export.html` peut suffire.
22. Ajouter un **rapport hebdomadaire automatique** (PDF ou HTML) : nouveaux champions, dérives, hit rate live de la semaine, alertes, sur la base de `live/morning.py`.
23. Unifier le **format des nombres** (virgule décimale, espaces fines, % vs pb) dans un seul filtre Jinja. Il faut vérifier les divergences entre `stats_help.py`, `fund_visuals.py` et les fichiers JS.
24. Ajouter un **thème « daltonien »** (vert/rouge remplacés par bleu/orange) : `chart_kit.js` colore en vert et rouge selon la variation (`trend`).
25. Ajouter une **palette de commandes** (Ctrl+K) pour naviguer entre cibles, runs et pages (77 routes dans `app.py` et 17 modules de routes).
26. Afficher le **temps restant estimé** d'un run (`tracking/eta.py`) avec son intervalle d'incertitude, pas seulement un point.
27. Ajouter une **vue « file de la nuit »** sur une frise : jobs prévus, durées estimées, budget de `auto_retrain_per_week` consommé.
28. Afficher la **courbe de hit rate live glissant** avec bande binomiale à 95 % et la ligne du taux de base, par cible (`tracking/live_record.py`).
29. Afficher la **statistique de Page-Hinkley** dans le temps avec son seuil, pour qu'une alerte de dérive soit lisible et pas seulement un badge.
30. Afficher le **PSI par variable** en barres triées, avec les seuils 0,10 et 0,25, sur la page dérive (`drift_monitor.js`).
31. Afficher un **graphique prix + signaux** (flèches d'entrée et de sortie, couleur selon la réussite) sur la page d'une cible, au-dessus de la courbe.
32. Afficher un **graphique « P(hausse) vs rendement réalisé »** (nuage, régression isotone superposée) : la lecture la plus directe de la qualité du score.
33. Afficher la **term structure du VIX et la courbe des taux** du jour sur la page macro (les données sont déjà dans l'univers).
34. Ajouter une **page « audit de fuite »** qui liste les séries retardées par `data/alignment.py` avec leur corrélation de rang, pour comprendre pourquoi une variable a été décalée.
35. Ajouter une **carte des corrélations dynamiques (DCC)** entre cibles (`tracking/dcc.py` existe) avec un curseur de date.
36. Montrer la **contribution au risque** (ERC) de chaque ligne du fonds en barres empilées, à côté des poids (`fund/risk_parity.py`).
37. Ajouter une **vue mobile** des prédictions du jour (lecture seule) pour consultation sur téléphone en réseau local. [S] : à faire seulement si l'utilisateur en a besoin, et `security.py` limite l'accès à localhost (il faudrait `PATRICK_EXTRA_HOSTS`).
38. Ajouter des **info-bulles de méthode** sur chaque statistique (DSR, PBO, MCS, SPA), qui renvoient au glossaire existant (`webapp/glossary`), et rattacher les 33 termes orphelins (correction 49).
39. Faire un **graphique « avant/après coûts »** du P&L cumulé, deux courbes superposées, sur `/simulate`.
40. Ajouter un **indicateur de fraîcheur des données** par cible dans l'en-tête (date de la dernière barre, `data/freshness.py`), en couleur selon le retard.
41. Afficher l'**historique des champions** (`_champion_history.html`) en frise, avec la raison de chaque remplacement (AUC, Brier) et l'écart, pour repérer les remplacements dus au bruit (correction 27).
42. Ajouter une **page « hypothèses »** qui liste les hypothèses pré-enregistrées (implémentation 44) et leur verdict.
43. Ajouter l'**export CSV/Parquet en un clic** des prédictions d'un essai (le classeur `excel_export.py` existe, ajouter un format machine).
44. Ajouter un **squelette de chargement** sur les pages lourdes (`_view_preparing.html` existe : l'étendre aux pages Analyse et Exploration) plutôt qu'un écran vide.
45. Ajouter des **raccourcis clavier documentés** (aide « ? ») : 24 fichiers JS gèrent déjà `keydown`, sans page qui les récapitule.
46. Ajouter un **audit d'accessibilité automatisé** (axe-core via Playwright en CI) sur les pages principales : 275 attributs `aria-` existent, mais rien ne vérifie leur cohérence.
47. Afficher une **alerte visuelle sur les métriques non comparables** (méthode de cible, règle 1-SE, version de la méthode) dans les tableaux qui mélangent des runs (corrections 5 et 34).
48. Ajouter un **onglet « coûts de calcul »** par run (temps par phase, CPU, RAM de pointe), à partir de `tracking/phase_timing_log.py`, pour guider les optimisations de NEXT_STEPS.
49. Afficher l'**écart réel vs simulé** du fonds (exécution réelle PEA/CTO contre simulateur) en graphique de tracking error mensuelle (`wealth/vs_fund.py`).
50. Ajouter une **page d'accueil « 3 choses à faire aujourd'hui »** (`/a-faire` existe : la remonter en tête de `index.html` avec les actions de `todo_actions.py` triées par urgence).
