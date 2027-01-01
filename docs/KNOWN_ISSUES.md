# Limites connues et points ouverts

Ce que PATRICK ne fait pas, fait en partie, ou fait avec une réserve mesurée. Un défaut corrigé n'a plus sa place ici : son histoire est dans
git et dans les [ADR](adr/README.md). Les titres de section sont cités par des commentaires du code : ne pas les renommer sans les chercher.

---

## Tests : ce qui dépend de la machine

- **Golden master du pipeline** (`tests/pipeline/test_run_pipeline_golden.py`) : le résultat n'est identique au bit près que dans l'environnement
  qui l'a produit. Les versions de numpy, xgboost et shap changent les variables retenues ; le processeur change le dernier bit des filtres de
  Kalman, que LightGBM amplifie. Chaque golden enregistre donc son environnement : ailleurs, le test est sauté en local et échoue en CI.
  Un golden pour sa propre machine : `PATRICK_GOLDEN_DIR`. Régénérer celui de la CI : pousser une branche `golden-regen/<nom>`.
- **Tests de bout en bout de l'interface** (`test_webapp_smoke.py`, marqués `slow`) : ils lancent un vrai pipeline avec un délai. Le délai suit la
  vitesse mesurée de la machine (jusqu'à 4 fois plus long). Sur une machine saturée par autre chose, ils peuvent quand même le dépasser : ce
  n'est pas un défaut du code.
- **Dates figées dans un test** : `data/ingest.py` exige 20 ans d'historique, et une sauvegarde est purgée après 30 jours. Un test avec une date
  absolue finit par échouer tout seul ; utiliser `tests/conftest.py::OLD_ENOUGH_START` ou une date relative.
  `tests/repo/test_literal_start_dates.py` les cherche.

---

## Plomberie future volontaire (non retirée)

Code sans appelant dans l'application, gardé par décision. D'autres restes, dans des fichiers que des PR ouvertes modifiaient le 23/12/2026,
sont listés dans la PR 222. Le même ménage a retiré le moteur de stratégie, le journal en mémoire et l'exécution simulée de
`research/phase9.py` : `simulate/`, `strategylab/` et `fund/` font ce travail. Il n'y reste que la classification de régime, lue par `fund/regime.py`.

- `wealth/signal_replay.py` : rejeu des signaux sur un patrimoine.
- `text/topics.py` : thèmes des nouvelles, pas encore affichés.
- Relevé du 26/12/2026, gardées en attendant une décision de Léon, appelées par des tests seulement : `of_entry` (séries demandées), `market_is_open`,
  `is_extrapolation`, `grouped_features_for_symbol`, `fit_embedder`, `list_legacy_ticker_runs`, `get_dm_logloss`, `validate_patches`.
- `tracking/db.py` : `exclude_symbol`, `list_drift_psi_history` et `list_phase9_snapshots`, liées à des tables qui existent.
- `webapp/routes/phase9.py` : lire et écrire le journal de décisions et les instantanés par l'API (`/api/phase9/…`), sans page. Le journal, lui, sert :
  une promotion de modèle depuis `/modeles` s'y inscrit.
- La colonne `trial.category` et la source `category` du registre d'essais : plus écrites, mais une colonne ne se retire pas d'une base existante.

---

## Pages d'analyse : limites assumées

- Un run sans instantané de données n'a pas les sections « rendements » de son analyse.
- Les courbes d'apprentissage des réseaux de neurones ne sont pas conservées : seules les métriques finales le sont.
- `/risque` suppose des poids constants (rééquilibrage quotidien) pour le risque historique ; les cours ne sont pas ajustés des dividendes.
- Le calendrier des publications macro est estimé par la règle de décalage du pipeline ; ce n'est pas un calendrier officiel.
- Un fichier importé par `/donnees` n'est lu par aucun entraînement.

---

## Pages ML / DL / RL / Exploration — limites assumées (2026-10-10)

- **Deep learning, modèles à fenêtre** (GRU, LSTM, CNN1D, Transformer) : les lignes sont supposées triées par date. En walk-forward, les
  `lookback − 1` premières lignes de chaque appel de prédiction utilisent comme contexte les dernières lignes d'ENTRAÎNEMENT (écart de
  quelques barres si purge/embargo), approximation documentée dans `models/deep.py`. La prédiction du jour fournit la vraie fenêtre ;
  les barres de rattrapage (reconstitution « à la date t ») sont sautées pour ces modèles, jamais approximées (`predict.py`).
  SMOTE et CPCV sont refusés avec ces modèles (`RunConfig._check_deep_models`). L'explication d'un réseau
  (`explain._deep_contributions`) est en unités de probabilité (valeurs de Shapley estimées), pas dans l'espace brut des arbres.
- **Deep learning, coût** : un réseau coûte nettement plus qu'un arbre sur processeur seul ; les profils de `/dl` le tiennent compte,
  pas la recherche exhaustive (grille de variables × réseaux × Optuna).
- **Reinforcement learning** : une cible cotée à la fois (pas de portefeuille), positions au rendement de clôture à clôture (pas
  d'exécution intra-journalière), coûts proportionnels (frais + glissement en points de base) ; depuis le 2026-12-11 (I11), sur option
  `rl.liquidity_spread`, le glissement de chaque jour est le demi-spread de Corwin-Schultz (jamais sous le glissement saisi).
  Les variables sont causales (fenêtres glissantes) : EGARCH, HMM et interactions sont exclus faute de réajustement pli par pli. Le Sharpe
  déflaté compte les runs RL déjà lancés sur la cible comme autant d'essais, pas ceux qui ont été supprimés de la file. Un indice non
  investissable (`^VIX`) donne un rendement théorique.
- **Exploration** : les séries sont rechargées via le cache local de 7 jours de `yfinance_source.download_one` (et l'API FRED pour les séries
  FRED) ; sans cache et sans réseau, un actif est exclu et signalé plutôt que remplacé. Une série FRED hebdomadaire, mensuelle ou trimestrielle
  fait passer tout le panneau à sa fréquence (avertissement affiché ; les séries rapides sont ramenées à leur dernier niveau de la
  période, jamais de valeur recopiée). Les p-values corrigées (Benjamini-Hochberg) couvrent un tableau de tests à la fois, pas l'ensemble des
  analyses lancées pendant une session.
- **Extras optionnels** : sans `pip install -e ".[deep]"` / `".[rl]"`, les pages `/dl` et `/rl` s'affichent mais le lancement est
  désactivé avec le motif ; la CI n'installe pas PyTorch (les tests qui l'exigent sont ignorés, ceux de configuration et de mécanique
  NumPy tournent partout).

---

## Analyse textuelle des news et Black-Litterman — limites assumées (2026-10-18)

- **News** (`patrick/text/`, page `/news`) : aucune variable textuelle n'entre dans un entraînement ; l'historique commence à la
  première collecte. Les flux relus après coup (publiés plus de 72 h avant d'être vus) sont stockés mais écartés des agrégats,
  et depuis le 2026-12-07 (C47) ils ne servent plus de référence au score de nouveauté des autres news (`text/novelty.py`, version 2). Le
  lexique intégré est réduit (anglais, français) ; la polarité d'un mot ne dépend pas de l'actif. Le rattachement privilégie la
  précision (un lien manqué vaut mieux qu'un faux lien). GDELT n'a pas pu être vérifié en réel (HTTP 429 depuis ce poste) ; la BCE
  (certificat refusé par Python ici), l'USDA et l'OPEP (403) ne sont pas dans les flux par défaut (réglage `news_extra_feeds`).
- **P(hausse) du jour** : avant le 2026-10-18, le modèle exporté n'était pas calibré, la `p_up` des prédictions live était un score
  brut. Seuls les exports faits depuis (calibrateur dans le bundle, `prediction.p_up_calibrated = 1`) donnent une probabilité calibrée ;
  les 11 runs avec calibration déjà en base doivent être relancés pour l'obtenir. La classe prédite et sa confiance restent celles
  du modèle refit sur tout l'historique ; seuls `p_up` et, depuis le 2026-12-08, les 4 probabilités gardées (`p_cls0..3`, I3) passent
  par le calibrateur : son modèle sous-jacent est ajusté sur les ~85 % les plus anciens
  de l'historique et sa carte isotonique/Platt sur les ~7,5 % suivants (même découpage que dans le walk-forward, un trou d'une longueur
  d'horizon entre les deux) ; les lignes les plus récentes ne servent donc pas à cette probabilité.
- **Black-Litterman** : conversion P(hausse) -> rendement attendu par les tailles moyennes de hausse et de baisse à l'horizon mesurées
  sur 5 ans d'historique de l'actif (C45, 2026-12-07 ; repli gaussien à tailles égales sans historique) ; prior = rendements implicites
  du portefeuille HRP faute de capitalisations, donc pas un équilibre de marché (C46 : l'interface dit « vues contre la référence
  HRP »). Comparaison hors échantillon du 26/12/2026, frais compris : ne bat pas la pondération de référence
  ([mesures](research/mesures-lot-a-2026-12-26.md), QT4).

---

## Validité statistique mesurée sur des marches aléatoires — 2026-10-20

`patrick/tests/pipeline/test_null_world_validity.py` (marqueur `validity`, hebdomadaire : `.github/workflows/validity.yml`) fait tourner le
pipeline complet sur 12 marches aléatoires indépendantes (walk-forward 6 plis, holdout de 12 mois, horizon 5) et sur 3 mondes à
signal (contrôle positif). Résultats du 2026-10-19 :

- **Tient** : aucune p-value « le modèle fait mieux que sa baseline » < 5 % (min. 0,14) ; correction BH : 0 rejet sur 12 ; PBO moyen
  0,59 (attendu ~0,5) ; aucun Sharpe déflaté >= 0,95 ; les 3 mondes à signal ont un Sharpe holdout de 1,9 à 9,2 (DSR >= 0,95 pour 2).
  Le passage en p-value **unilatérale** du 2026-10-07 est confirmé empiriquement : avec l'ancien calcul bilatéral, BH aurait rejeté
  3 marches aléatoires sur 12 comme « découvertes ».
- **À surveiller : la p-value Diebold-Mariano BILATÉRALE sort < 5 % dans 3 mondes nuls sur 12** (~0,6 attendu), toujours du côté « le
  modèle fait PIRE que sa baseline » (aucune du côté « meilleur ») ; statistique moyenne +0,75, erreur-type 0,39 (t = 1,9, p ≈ 0,08),
  écart-type 1,35 au lieu de ~1, Sharpe holdout moyen -0,36. Deux lectures que 12 mondes ne départagent pas : (a) le modèle
  sélectionné sur du bruit fait réellement moins bien qu'une baseline naïve (coût de variance), et DM détecte alors une vraie
  différence, pas une erreur de taille ; (b) la variance du test (fenêtre sur h-1 retards) ne couvre pas la dérive propre au chemin
  du holdout et la taille est gonflée. La famille BH est protégée dans les deux cas : elle ne lit que le sens « meilleur ». Pour
  trancher : un monde où modèle et baseline ont la même perte espérée par construction (deux prédicteurs indépendants du même
  bruit), ou beaucoup plus de mondes.
  **Tranché le 2026-11-02** (`tests/validation/test_dm_equal_loss_world.py`, ADR 0014) : dans un monde à pertes égales par construction, le DM bilatéral rejette 4,3 à 5,8 % du temps à h <= 5
  (~8 % à 15 blocs, h = 30, ce que dit déjà le seuil de 15 blocs). La taille du test n'est donc pas en cause à h = 5 (lecture (b) écartée) ; reste la lecture (a) : le modèle
  choisi sur du bruit coûte de la variance face à sa baseline. Probabilité de >= 3 rejets sur 12 mondes à 5,5 % : ~2,7 %.
  **Complété le 2026-12-15 (ADR 0042)** : la mesure de novembre ne regardait que le seuil de 5 %, avec des prédicteurs indépendants du
  chemin. Dans les QUEUES, où BH décide, et avec des prédictions persistantes (« toujours hausse », momentum) face à la persistance, la
  variance estimée autour de la moyenne était trop petite : sous H0 à h = 5 (257 lignes, 100 000 tirages), P(p unilatérale <= 0,00015)
  = 0,0007 à 0,0023 (5 à 15 fois le nominal), et BH rejetait au moins un monde nul sur 50 dans 21 à 39 % des familles au lieu de 10 %
  (42 à 83 % à 25 et 16 blocs). C'est l'échec du workflow `validity` du 2026-12-14 (`NULL_32`, p 0,00015 sur un holdout qui monte
  63,8 % des semaines, modèle sans aucune capacité de discrimination : AUC 0,50 à 0,54, moins bon que « toujours hausse »). Variance
  désormais estimée sous H0 (autour de 0) : 0,0000 à 0,0001, BH 6 à 16 % (0 à 5 % aux horizons longs). Reste : « toujours hausse contre
  persistance » à h = 5 garde P(p1 <= 0,001) = 0,0015 et BH 16 %. Les p-values déjà enregistrées ne sont pas recalculées. Prix : moins
  de puissance là où BH décide (signal faible simulé à h = 5, trouvé par BH dans une famille de 50 : 72 -> 40 % pour le 0/1, 21 -> 5 %
  pour le Brier) ; dans le vrai pipeline, mêmes mondes à signal reconnus à 5 % qu'avant (0/1 : 1 sur 6 ; Brier : 3 sur 6).
- **Faible puissance du DM** : sur les 3 mondes à signal, aucune p-value « meilleur » < 5 % malgré un Sharpe holdout de 2 à 9 (240
  lignes, perte 0/1 à 4 classes, baseline de persistance). Le DM seul ne reconnaîtrait pas un vrai signal modeste.
  **Mesuré le 2026-12-04 pour le DM sur score continu** (`dm_brier`, `dm_logloss`, diagnostics hors famille BH depuis l'ADR 0010),
  même protocole, 20 mondes nuls et 6 à signal, p unilatérale « meilleur » à 5 % : 0/1 = 0/20 nuls, 1/6 signal ; Brier = 0/20 nuls,
  3/6 signal ; log-loss = 0/20 nuls, 2/6 signal. Monte Carlo isolé du pipeline (1 500 tirages par cas, 240 lignes, h = 5) : taille
  du Brier 4,6 % (0/1 : 2,7 %), puissance 81 % contre 62 % au signal de ce monde, égale aux signaux faibles. Dans 14 mondes nuls
  sur 20, le Brier dit le modèle significativement PIRE que le taux de hausse : P(hausse) trop confiante sur du bruit, ce que la
  perte 0/1 ne voit pas. Réserve : la baseline du Brier (taux de hausse constant) est plus faible que celle du 0/1 (meilleure
  baseline de la classe d'actif) ; « bat le taux de base » est une affirmation plus faible que « bat la persistance ».
  **Décidé le 2026-12-05 (ADR 0036)** : le DM Brier entre dans la famille BH, le 0/1 en repli pour les runs sans P(hausse).
- **Un signal par le rendement de la veille d'une autre série est écarté, à raison** : le garde anti-fuite d'alignement
  (`data/alignment.py`, corrélation de rang > 0,30) retarde une telle série. Le monde à signal passe donc par un niveau lent.
- **Effectif** : 12 mondes, un tirage chacun ; le PBO à 6 blocs a un écart-type élevé (~0,3 sur un tirage). Les bornes des tests
  laissent la place au hasard (binomiale à 1 %, PBO moyen >= 0,40).
  **Mis à jour le 2026-12-08 (A47)** : le test hebdomadaire tire 50 mondes nuls (écart-type du PBO moyen ~0,04), plus 16 mondes nuls
  réalistes (GARCH-t, bootstrap par blocs) et 8 mondes à signal faible, en tranches parallèles.
  **Mis à jour le 2026-12-15 (ADR 0042)** : la garde BH exigeait zéro rejet. Sous l'hypothèse nulle globale, avec des p-values exactes,
  BH à 10 % rejette au moins une cible dans 10 % des familles quel que soit le nombre de mondes : les graines étant fixes, une version du
  code sur dix aurait échoué chaque semaine sans défaut. La borne est maintenant calculée dans le test à 1 % (2 rejets pour m de 12 à 80 ;
  P(>= 3) = 0,35 %), et elle porte sur la famille que l'application utilise (DM Brier, repli 0/1) comme sur le DM 0/1.

---

## Points ouverts après l'audit externe du 2026-10-19 (mis à jour le 2026-10-20)

Traités : horizons longs du DM (non testable sous 15 blocs), fuite CPCV des interactions, registre d'accès au holdout, garde-fous git,
fixture du CSV de courtier, test de validité sur marches aléatoires, mise à jour sur une version validée par la CI, manifeste de run,
Python 3.10 retiré, tests de propriétés (Hypothesis) des découpeurs, règle de parcimonie « une erreur-type » (activée par défaut), tests de mutation (exécutés sur GitHub). Restent :

- **Duel champion / challenger = sélection sur le holdout** (`pipeline/champion_duel.py`) : la performance holdout affichée d'un
  champion est celle d'un gagnant. Le registre `holdout_access` le rend visible (page d'un run), il ne le supprime pas. Depuis le
  2026-12-04 (migration 0064) il compte aussi chaque simulation du segment holdout (`simulation`) et le réemploi par le duel de la
  lecture `final_eval` (`champion_duel_reuse`, compté dans « pour choisir »). Restent hors registre : les règles du fonds sur le
  segment holdout (`fund/systematic.py`, `fund/combo.py`), qui relisent ces prédictions par `_load_predictions` sans passer par
  `simulate`. Bruit de la règle mesuré le 2026-12-08 (A24, `validation/duel_noise.py`) : à talent égal, le challenger gagne environ un
  duel sur deux ; la tolérance du Brier n'y change presque rien ; un DeLong décisif à 5 % ramènerait les faux remplacements à 4-5 %
  (décision C27 en attente). Chaque duel rejoue aussi la référence logistique (A35, lecture « diagnostic », informative).
- **Nombre effectif d'essais (I40, A7)** : mesuré sur les prédictions de test des essais du scan, il n'existe pas pour un run à
  présélection (seuls les finalistes ont des prédictions) ni pour un run élagué ; le compteur brut reste alors. Les runs antérieurs d'une
  cible, élagués, se voient prêter la redondance du run mesuré. Le DSR effectif est affiché à côté du DSR habituel, il ne le remplace pas.
- **Calibration sur peu de lignes (A38, I16, I17)** : la calibration est ajustée sur ~7,5 % de l'entraînement. Sur données synthétiques, la
  carte isotone (méthode par défaut) y dégrade le Brier de P(hausse) par rapport à un modèle non calibré (+0,005 à +0,020 selon la
  taille) et produit des probabilités nulles (log-loss multiclasse 1,7 à 3,2 contre 1,1 à 1,2) ; Platt aussi. La température est la
  seule méthode qui ne le dégrade pas, mais elle ne corrige pas des proportions de classes faussées. Le défaut n'a pas changé (mesure
  sur données réelles à faire, décision à Léon) ; détail : [suivi des 200 idées](historique/suivi-200-idees.md), paquet 7. Les 4 probabilités (`p_cls0..3`) n'existent que
  pour le holdout, l'essai réglé et le réel ; les ensembles Mondrian s'affichent sur la page d'un run (test et holdout).
- **CPCV, variables paramétriques** (EGARCH, Kalman, HMM) ajustées une fois sur tout l'historique. Le réajustement par combinaison
  (A13) n'est pas fait : l'entraînement d'une combinaison est troué par ses groupes de test et contient des données postérieures, or ces
  filtres sont récursifs et demandent une série continue (les faire courir à travers les trous lit le test, les relancer après chaque
  trou change la variable d'un groupe à l'autre). Seuls les paramètres voient le futur, pas les états filtrés. Les seuils de classes et
  les régimes sont, eux, ajustés sur l'entraînement de chaque combinaison pour un run neuf depuis le 24/11 (A14,
  `validation.cpcv_thresholds_per_combo`) ; un run plus ancien garde le seul groupe 0.
- **Contrats à terme continus Yahoo** (`GC=F`, `CL=F`...) : sauts de roll non corrigés. Un avis est consigné avec le run
  (`contrat_continu_non_ajuste`, page « Santé des données »), la série est conservée. Correction : règle de roll explicite, source de
  contrats individuels absente (`docs/modelisation/chantiers-lointains.md` §3). Depuis le 2026-12-11 (I12), `analysis/futures_rolls.py::
  back_adjusted` construit la série ajustée (ratio ou écart) à partir des rolls REPÉRÉS (`patrick audit futures-rolls --export`) ;
  l'entraînement garde la série de Yahoo (dates de roll estimées, décision du 25/11 inchangée).
- **DM** : bilatéral à surveiller et peu puissant (section « Validité statistique mesurée », plus haut) ; un test sur score continu
  (Brier, log-loss) serait plus puissant.
- **Règle « une erreur-type »** (`selection.one_se_rule`) : **activée par défaut depuis le 2026-10-20** (ADR 0006), sur toute la chaîne
  (scan, candidat réglé, choix parmi les réglés, stabilité). Les runs déjà faits ne sont pas réécrits (ils ont tourné sans elle) ;
  `patrick resume` les relit sous l'ancienne règle, une relance depuis la page d'un run suit la règle d'aujourd'hui. Golden walk-forward
  de la CI régénéré (à l'horizon 3 : 6 variables -> 4) ; en local, les deux golden restent identiques (le scan y choisit déjà le plus petit N).
- **Branche `stable`** : existe depuis le 2026-10-20 (créée par le job `promote`, premier passage : a3d0103). Elle n'avance que si toute
  la CI de `main` est verte ; le push 675f321, dont le golden était rouge, ne l'a pas déplacée (la protection a joué). L'application
  suit `stable` : une CI rouge sur `main` retarde donc les mises à jour au lieu de les casser.
- **Python 3.10 retiré** (`requires-python >= 3.11`) : depuis le 2026-12-11 (A45 des 200 idées), la mise à jour lit le
  `requires-python` de la nouvelle version AVANT tout changement et se reporte, avec le message, si le Python du PC ne convient pas
  (plus de retour en arrière après l'échec de l'installation). Chaque PC se contrôle lui-même au moment de sa mise à jour.
- **Tests de mutation** (`.github/workflows/mutation.yml`) : exécutés sur GitHub (Linux) le 2026-10-20, car mutmut ne tourne pas sous
  Windows. Sur les 7 modules statistiques : **711 mutants tués sur 978 (73 %)**, 267 survivants — cpcv 220/256, diebold_mariano
  164/233, dsr 113/211, embargo 12/14, fdr 84/100, pbo 79/112, purge 39/52. Un survivant n'est pas toujours un défaut (message,
  valeur par défaut, mutant équivalent), mais **dsr (54 %)** et **diebold_mariano (70 %)** sont les moins protégés. Rien n'a été
  fait des survivants. Lancer : pousser une branche `mutation-check/<nom>` (quelques minutes), ou « Run workflow » dans l'onglet
  Actions ; le résultat est dans les annotations et le résumé de l'exécution. Depuis le 2026-11-24, il tourne aussi seul le 1er de
  chaque mois.
  **Mis à jour le 2026-12-04** : `tests/validation/test_dsr_dm_reference.py` n'était pas dans `pytest_add_cli_args_test_selection`, mutmut ne le
  lançait donc pas ; ajouté, plus des tests ciblés. **dsr 203/211, diebold_mariano 250/255** (mesuré en local, Linux, mutmut 3.8.0).
  Les 13 survivants restants sont des mutants équivalents : `sr_std <= 0` -> `< 0` dans `expected_max_sharpe` (0 x fini = 0),
  `fisher=False` -> `None` (même valeur fausse), les six gardes `np.nan if is_nan(x) else round(x, k)` (`round(nan, k)` vaut déjà nan),
  `d[0]` -> `d[1]` dans le test de différentiel constant, et `dtype=float` retiré d'un seul côté de la différence des pertes (l'autre
  côté force déjà le flottant).
  **Mis à jour le 2026-12-08 (A16 des 200 idées)** : le diff de chaque survivant sort désormais dans le journal et l'artefact
  `survivors-diff.txt` ; `tests/validation/test_mutation_survivors.py`, écrit d'après eux, porte l'ensemble à **1 103 / 1 151 (96 %)** :
  fdr 130/131, pbo 146/147, purge 60/64, cpcv 257/265, embargo 13/14 (dsr et diebold_mariano inchangés). Les 15 survivants de ces cinq
  modules sont équivalents : valeurs initiales toutes réécrites (`adjusted`), borne de tranche au-delà de la fin, `None` écrit dans un
  masque booléen (devient False), `float("NAN")`, `side="left"` (la valeur par défaut), `popitem(last=None)`, une position retrouvée
  par `searchsorted` au lieu du dictionnaire (même valeur), et `or` changé en `and` sur une matrice vide (même résultat).
- **Licence** : tous droits réservés, dite explicitement dans `LICENSE` (décision du 2026-10-20) ; aucune licence libre. À rouvrir si le projet doit être partagé ou réutilisé.
- **Dépendances** : le seul verrou est `.github/constraints-py311.txt` (suite lente de la CI, Linux, Python 3.11) ; pas de verrou pour
  Windows / Python 3.12+. Dependabot propose des mises à jour d'actions et de dépendances, jamais fusionnées sans lecture.
  **Mis à jour le 2026-11-24** : deux PR Dependabot (71 le 10/11, 94 le 24/11) ont relevé le plancher de pydantic au-dessus de la version
  figée ; vertes en PR (la suite lente ne tournait qu'au push sur main), elles ont cassé main et bloqué `stable`. Depuis la PR 96 :
  `tests/repo/test_dependency_floors.py` dans la suite rapide (plancher accepté par la version figée, toute dépendance base/dev/web figée),
  `versioning-strategy: increase-if-necessary` pour pip, et le job `pr-pinned-golden` de `tests.yml` refait l'installation épinglée, le
  golden master et le test de fumée du pipeline sur chaque PR. `constraints-regen.yml` régénère le fichier figé sur une branche depuis
  l'onglet Actions.
- **CI rouge d'octobre (8 au 16/10) : causes toutes identifiées** (C36 des 200 idées, journaux relus le 2026-12-08 : 38 exécutions
  rouges sur `main`, 16 journaux dépouillés). Hors golden et diagnostic du holdout (élucidés avant) : (1) les 3 tests de bout en bout
  de `test_webapp_smoke.py` (12 exécutions, « délai dépassé, statut encore running ») : la donnée synthétique était mise en cache sous
  un autre mode point-in-time, le run la retéléchargeait et dépassait le délai (26a242f, 16/10) ; (2) `test_desktop_share` et
  `test_settings_routes` sous Linux (3) : la suppression de la tâche de synchro suivait `os.name` (d220bee) ; (3) le test d'import
  paresseux de `phase9` (3) et `test_refonte_pages` (1) dépendaient du dossier courant de pytest (09d1eef). Point clos.

## Validation statistique avancée — limites assumées (2026-12-08, paquet 9 des 200 idées)

- **Giacomini-White (I6)** : informatif. L'instrument est la moyenne des 20 derniers écarts de perte déjà jugés (une ligne sur `h` à
  l'horizon `h`) : sur un holdout de 250 lignes à h = 5, il reste ~50 lignes, et le test est alors prudent (2 % de rejets à h = 20
  sous H0). Seuls les nouveaux runs l'ont ; il ne compte ni dans la famille BH ni dans le duel.
- **Intervalles (I13) et placebo (I38) du holdout** : recalculés à chaque affichage de la page d'un run (1 000 tirages, 500
  permutations : ~45 ms chacun sur un holdout de 250 lignes), sur le chemin principal du holdout seulement ; rien
  pour un run CPCV. Des blocs de `max(h, 5)` séances gardent la dépendance courte, pas les régimes de plusieurs mois.
- **MinBTL (I39)** : suppose des essais indépendants et des Sharpe normaux ; le compteur effectif (Li et Ji) n'existe que pour les runs
  qui l'ont mesuré, sinon le compteur brut (plus sévère) s'applique.
- **Mondes réalistes (I37)** : faute de vrais rendements dans le dépôt, le monde « bootstrap » tire ses blocs d'une série GARCH-t
  simulée, pas du S&P 500 ; il ajoute des blocs de régime au monde GARCH, pas les faits stylisés absents du modèle (asymétrie,
  effet de levier).
- **Puissance sur signal faible (A46)** : mesurée chaque semaine, jamais exigée ; avec 8 mondes, la part détectée a un écart-type
  d'environ 0,15.

## Dérive et live — limites assumées (2026-12-08, paquet 8 des 200 idées)

- **Seuil propre du PSI (A29)** : calculé sur le passé de la variable dans le pool du jour, donc sur des fenêtres qui ont en partie
  servi à l'entraînement ; il mesure ce qu'une fenêtre de 30 lignes peut faire varier le PSI, pas une loi « sans dérive » certifiée.
  Moins de 20 fenêtres passées : pas de seuil propre, 0,25 s'applique.
- **Extrapolation (I24)** et **ensemble conforme du jour (I48)** : informatifs. La distance de Mahalanobis suppose une forme
  elliptique ; l'ensemble conforme est calibré sur des P(hausse) de plis et du holdout produites par des modèles ajustés sur moins
  d'historique que le modèle exporté, et une série financière n'est pas échangeable : sa couverture réelle se suit, elle n'est pas
  garantie. Calculés pour les signaux réels à partir du 2026-12-08 seulement.
- **Challenger en ombre (I35)** : une ombre par cellule, remplacée au duel suivant perdu de peu. Son bilan contre le champion est
  affiché, il ne promeut rien : un McNemar sur 30 appels indépendants demande des mois de réel. Ses prédictions `shadow` partagent la
  clé (essai, jour) de la table : une ombre ne doit jamais être aussi le champion de sa cellule (`promote` lui retire le statut,
  `run_shadow_predictions` la saute).
- **Rupture de régime (I22)** : cherchée sur la seule volatilité de la cible (pas sur sa tendance ni sur les variables), à chaque mesure
  du PSI ; elle signale, elle ne ré-entraîne rien.

## Horaires de cotation — limites assumées (2026-12-07, ADR 0037)

- **Approximations** : pauses de midi des places asiatiques, demi-séances et jours fériés à l'avance non modélisés ; fenêtres par
  classe quand le symbole ne désigne pas sa place ; B3 (São Paulo) avec une fin conservatrice à 18 h.
- **Séance de nuit américaine (23/5, depuis le 06/12/2026)** : absente des données Yahoo le 07/12 (barre quotidienne = séance
  principale, rien entre 21 h et 4 h en horaire `prepost`). Si cela change, revoir les études d'écart nocturne des résultats
  d'entreprises.
- **Alignement des variables** : `CLOSE_UTC_HOUR` reste un ordre fixe des clôtures (heure d'été ignorée), volontairement : il fait
  partie de la définition des runs. Les vraies clôtures datées servent à la barre finale et à l'état du marché.

## Affichage d'un run — limites assumées (2026-12-08, paquet 10)

- **Coût de calcul (D48)** : le temps CPU compte le processus du pipeline et ses enfants TERMINÉS. Sous Windows, psutil ne remonte pas le
  CPU des processus de joblib/loky (`children_*` à zéro) : le chiffre y est un minimum. La mémoire de pointe est celle du processus depuis
  son lancement : un serveur qui enchaîne les runs affiche la pointe du plus gourmand. Les horizons lancés ensemble partagent les deux
  chiffres (un seul processus).
- **Carte de régimes des champions (D19)** : 5 à 10 s par champion (frame et HMM par run), d'où le chargement à l'ouverture du bloc. Les
  régimes sont ceux du HMM filtré de la section « régimes » de l'analyse, pas les terciles de la cible (méthode 1).
- **AUC corrigée du biais du gagnant (D2)** : le nombre de lecteurs est celui du registre `holdout_access`, tenu depuis l'ADR 0005 ; les
  lectures plus anciennes manquent, la correction est donc un minimum.
- **SHAP par pli (D10)** : non fait, faute de valeurs SHAP gardées par pli (voir [suivi des 200 idées](historique/suivi-200-idees.md), paquet 10).

## Affichage du simulateur et des fonds — limites assumées (2026-12-08, paquet 11)

- **Part du risque (D36)** : calculée sur les cours de clôture dans la devise de chaque ligne, sans le change ; les dérivés comptent pour
  leur valeur de marché, pas pour leur delta. Il faut au moins deux lignes ouvertes et 120 séances communes, sinon le bloc ne l'affiche pas.
- **Cours et signaux (D31)** : la sortie d'un signal est placée `horizon` séances plus loin sur le cours affiché (jours de cotation de la
  cible), et son issue est celle de la prédiction enregistrée (`up`), pas une relecture du cours. Seules les 260 dernières séances.
- **Écart compte / fonds (D49)** : le compte est lu en TWR (versements et retraits neutralisés), le fonds en valeur nette simulée sans
  fiscalité ; le premier mois part du premier jour commun et peut donc être partiel.
- **Distribution des opérations (D16)** : le diagramme quantile-quantile garde au plus 200 points (quantiles réguliers) ; sous 8
  opérations, rien n'est tracé.

## Affichage global — limites assumées (2026-12-08, paquet 12)

- **Format des nombres (D23)** : écarts volontaires au filtre `num` -- `pmfmt` (panneau des mesures de modèle) garde le point décimal
  pour AUC, Brier et MCC, qui se comparent aux articles et aux journaux ; ses pourcentages prennent la virgule (v5, ADR 0039) ; le JavaScript formate avec `toLocaleString(LANG)` (mêmes séparateurs en français) ;
  81 `'%.Nf' | format(...)` subsistent dans les gabarits, plafonnés par `test_numfmt` : valeurs de style et de dessin (le navigateur exige le point), AUC, Brier, MCC, F1, IC et R² (point décimal des articles), et pages d'autres chantiers pas encore reprises. Les « pb » (points de base) ne sont
  pas unifiés.
- **Santé statistique (D18)** : pi0 de Storey à lambda = 0,5, pas de lissage sur lambda ; non estimé sous 20 p-values. L'attendu des fausses
  découvertes BH (alpha · pi0 · découvertes) est une espérance, pas un compte.
- **Audit de fuite (D34)** : seul le dernier instantané de chaque cible compte ; les motifs sont lus dans le texte écrit par
  `data/alignment.py` (un changement de formulation y casserait le classement par mécanisme, test à l'appui).
- **Courbes macro (D33)** : la courbe des taux vient de l'univers joint, reporté jour après jour : un jour férié américain répète la veille.
- **Corrélations dynamiques (D35)** : rendements simples en devise locale, jours ouvrés, trous de 3 jours au plus comblés ; ~5 s au premier
  affichage d'un jeu de cibles.
- **ETA (D26)** : l'intervalle suppose que le run en cours ressemble aux runs comparables terminés ; il disparaît quand le run dépasse son
  estimation.
- **Accessibilité (D46)** : l'audit axe-core ne couvre que les pages des captures, sur la base de démonstration, et n'empêche jamais une
  fusion.

## Performance — limites assumées (2026-12-09, paquet 13)

- Études Optuna en parallèle (`PATRICK_TUNING_JOBS` > 1) : la pause d'un run ne prend effet qu'à la fin du lot d'études (les processus de
  calcul n'ont pas le crochet de pause) ; les durées de l'étape « tuning » de chaque config valent celle du lot entier.
- Les deux caches d'un run (plis préparés, pools par coupure) prennent chacun la moitié du budget lu à leur création : la mémoire libre
  peut avoir bougé entre les deux, le total peut dépasser le budget de quelques pour cent.
- Flux de progression (A18) : une connexion ouverte par onglet suivant un run ; le serveur relit `PRAGMA data_version` chaque seconde
  (lecture presque gratuite) et le job au plus toutes les 5 s sans écriture.
- Rétention des prédictions (A49) : rien n'est lancé automatiquement ; les commandes sont à lancer à la main, puis `patrick storage vacuum`
  pour rendre la place au disque.
- A2 et A5 (durées avec plusieurs processus) restent à chronométrer sur une machine au repos.

## Données et robustesse — limites assumées (2026-12-11, paquet 14)

- Version d'ingestion 1 (A39, A32), runs neufs seulement : un run d'avant garde ses lignes de jours fériés et ses cours négatifs (il les
  rejoue à l'identique, prédiction du jour comprise). Une cible FRED garde le report jour par jour (seules les cibles Yahoo sont
  ramenées à leurs séances).
- Patrimoine chiffré sur le dossier partagé (A41) : seulement si `PATRICK_SYNC_PASSPHRASE` est définie, la même sur chaque PC
  (12 caractères au moins, `pip install -e ".[backup]"`). Un PC sans la phrase signale le fichier chiffré de l'autre sans le fusionner.
  La base de recherche du partage reste en clair (aucune donnée personnelle : tables `wealth_*`, `fund_*` et `simulation` retirées).
- Copies en conflit du dossier partagé (A43) : seules celles des fichiers communs (manifeste, base, index) sont retirées ; leur contenu
  revient par la republication du PC qui les a écrites. Celles des fichiers propres à un PC sont lues comme les autres par leur contenu.
- Cache disque FRED (A31) : relu tel quel un jour, secours hors ligne jusqu'à 7 jours ; au-delà, une série sans réseau reste exclue.

## Nouvelles cibles et modèles — limites assumées (2026-12-11, paquet 15)

- Toutes les nouveautés sont sur option, hors du hachage tant qu'elles valent leur défaut : logit ordinal (I2, proposé, jamais coché),
  triple barrière (I8, `validation.label_method`), régimes par HMM filtré (I21, `validation.regime_method`), quantiles conditionnels
  (I27, `models.value_distribution`), spread de Corwin-Schultz (I11, `SimParams.liquidity_spread`, `rl.liquidity_spread`).
- Triple barrière (I8) : ramenée aux 4 classes (haute = 3, basse = 0, échéance = 2 ou 1 selon le signe). Le suivi live juge au signe du
  rendement à l'horizon : une ligne « baisse forte » (barrière basse touchée) dont le cours finit au-dessus compte comme une erreur de
  direction en live. La purge reste celle de l'horizon (la sortie réelle `t1` n'est jamais après). Cible alpha : étiquette d'horizon.
- HMM (I21) : estimé sur l'entraînement du pli puis filtré (causal) ; en CPCV (entraînement non préfixe) et quand l'ajustement échoue,
  les terciles de volatilité restent. Sur données synthétiques, il sépare bien le stress, moins bien le calme du normal.
- Quantiles conditionnels (I27) : LightGBM seulement (19 forêts par ajustement : environ 19 fois le temps d'un modèle de valeur) ;
  `Cov80` reste calculée sur les erreurs du modèle ponctuel (loi commune), l'intervalle affiché est celui des quantiles.
- Spread de Corwin-Schultz (I11) : estimateur biaisé vers le bas sur les titres très liquides, d'où le plancher au spread saisi ; une
  cible alpha garde le spread fixe ; il faut les plus hauts / plus bas de Yahoo (téléchargés à la simulation).
- Prévision de volatilité (I26) : module de mesure (`patrick audit vol-forecast`), pas de cible dans le pipeline. Sur 10 actifs, HAR-RV
  bat la persistance ; LightGBM perd contre HAR sur chaque actif (QLIKE −46 % à 5 séances, −64 % à 20). Brancher HAR sur le
  dimensionnement à volatilité inverse du fonds reste une décision.
- Modèle global par groupe (I28) : mesuré (`patrick audit global-model`), non branché : AUC moyenne 0,496 contre 0,494 (CAC 40), 0,498
  contre 0,512 (méga-capitalisations US), 0,476 contre 0,486 (indices mondiaux), à 20 séances, variables simples.
- Alpha sectoriel (I42) : « secteur » dans le champ benchmark donne l'ETF SPDR du secteur d'une action américaine (secteur lu chez
  Yahoo, enregistré comme choix manuel) ; hors États-Unis, saisir l'indice sectoriel à la main.

## Outils et reproductibilité — limites assumées (2026-12-11, paquet 17)

- **Portefeuille multi-cibles (I33)** : chaque poche garde sa propre fenêtre (segment du simulateur) ; un jour où une place est
  fermée, sa poche rapporte 0. Le risque d'une poche est celui de son actif (covariance des actifs sur 252 jours avant chaque révision),
  pas celui de la stratégie. CLI seulement, pas de page.
- **Bilan des alertes (I34)** : la référence « sans alerte » mêle relances manuelles et runs neufs ; l'écart de victoires mesure
  l'utilité pratique des alertes, pas un effet causal.
- **Verrou Windows (A15)** : les versions sont celles du PC de référence au 11/12/2026 (suite complète verte). L'extra `llm` n'y est pas
  (il imposait pydantic 2.14, jamais testé). Un autre interpréteur que 3.12 installe sans verrou.
- **Sensibilité de la cible (A34)** : mesurée avec un modèle simple sans pouvoir prédictif sur ces cibles ; elle montre que l'étiquette
  ne déplace pas l'apprentissage, pas qu'un vrai signal y serait insensible.
- **Règle 1-SE (A40)** : jugée sur le dernier pli du balayage, pas sur le holdout (seul le modèle exporté y a des prédictions).
- **Méta-étiquetage (I41) et moyenne MCS (I25)** : disponibles dans le simulateur et en audit, pas dans le fonds (décision de Léon).

## Variables et sélection — limites assumées (2026-12-11, paquet 16)

- **Surprises macro (I30)** : écart de chaque publication américaine (IPC, PCE, emploi, chômage, production, ventes, commandes) à la
  moyenne de ses 12 variations précédentes, en écarts-types. Pas de consensus d'économistes gratuit et daté : c'est un écart à la
  tendance, pas au marché. Les dates sont celles du cadre brut (délais de `publication_lag`, ALFRED si actif). Sur option.
- **Positionnement CFTC (I31)** : rapport « Commitments of Traders » (non-commerciaux, contrats à terme seuls) pour 15 marchés
  (métaux, énergie, grains, S&P 500, 6 devises). Rapport du mardi utilisé le mardi suivant ; mardis pris dans les fermetures de
  l'administration (2013, 2018-2019, 2025) repoussés à une fin de rattrapage prise large. Signal réputé faible ; sur option.
- **Variables transversales (I29)** : rangs de momentum et de volatilité de la cible parmi les actifs de même classe de l'univers ;
  il faut au moins 3 pairs. Sur option.
- **Bagging temporel (I46)** : sur 16 mondes nuls (LightGBM, 5 plis), 4 fenêtres réduisent l'écart de Brier à la baseline de +0,081 à
  +0,070 (−14 %) ; le modèle reste pire que la baseline dans tous les mondes. La variance n'explique donc qu'une partie du DM « pire
  que la baseline ». Coût multiplié par le nombre de fenêtres, Optuna compris. Réseaux, « Stacking » et RandomForest à bootstrap
  séquentiel non enveloppés. Sur option.
- **MDA par grappes (I19) et knockoffs (I20)** : deux méthodes de sélection de plus, jamais cochées par défaut. Les knockoffs gaussiens
  supposent des variables à peu près gaussiennes ; sur des rendements à queues épaisses, le contrôle du taux de fausses découvertes
  est approché.
- **Réseaux de neurones** : ajustement en mode déterministe de torch (A21), probabilités identiques au bit près sur une même machine
  et une même version de torch ; pas de golden entre plateformes (noyaux différents d'une version à l'autre). Pour un run neuf, les
  `lookback − 1` premières lignes de chaque pli des réseaux à fenêtre sortent des mesures du pli (A22) ; leurs prédictions restent
  enregistrées et le simulateur les lit encore. La pondération par unicité atteignait déjà les réseaux (A23, vérifié).
- **Graine** : même graine sur tous les plis d'un run (A25), voulu : deux plis ne diffèrent que par leurs données.


## Décisions des 200 idées — limites assumées (2026-12-11, ADR 0038)

- **DeLong décisif, seulement là où il se calcule.** Sous 15 blocs indépendants (`forecast_tests.MIN_BLOCKS`), sans P(hausse) ou sans
  dates de holdout, le duel garde sa règle d'avant. Les horizons longs (au-delà de 21 jours environ, sur 15 mois de holdout) changent donc encore de
  champion sur un écart non testé. C'est voulu : les bloquer figerait leurs champions, car une ombre y attendrait des années ses
  30 appels indépendants.
- **Moins de changements de champion.** Un écart d'AUC réel mais petit ne passe plus au holdout. Il passe par l'ombre, donc avec des
  mois de retard. Prix accepté : à talent égal, 4 à 5 % de remplacements dans le bruit au lieu de 48 à 51 % (A24).
- **Promotion d'une ombre jugée sur la bonne direction.** Le McNemar porte sur la direction prédite, pas sur le gain d'une stratégie.
  Le Brier protège les probabilités, pas les tailles de position des fonds. Une ombre d'avant la migration 0071 promue laisse sa
  cellule sans référence de dérive jusqu'au run suivant.
- **Promotion des ombres faite par la tâche de nuit seulement** (`scripts/daily_predict.py`). La passe live de l'appli ouverte ne
  prédit pas les ombres et ne les promeut pas (inchangé depuis I35).
- **Calibration : l'isotone reste le défaut du schéma.** Seuls le formulaire et la relance « calibrer » préremplissent la
  température. Un fichier YAML qui coche `calibration` sans méthode reste en isotone. Changer le défaut du schéma changerait
  l'identité de toute configuration non calibrée.
- **I29, I30, I31, I41 non mesurés.** Ils se cochent ou se demandent en ligne de commande. Aucun n'est activé d'office ni branché
  dans les fonds.
- **PBO walk-forward toujours « non fiable » à 5 plis** (4 blocs). Le PBO à lire est celui du CPCV.
- **Appli locale seulement** : pas d'accès depuis le téléphone par le réseau local, faute d'authentification.
- **Fondamentaux de la SEC (27/12/2026)** : sociétés déposant aux normes américaines seulement ; une société qui change de numéro après une
  réorganisation (Exxon en 2026) perd son passé. Après une scission, la croissance sur douze mois mélange deux périmètres. L'univers rejoué est
  celui d'aujourd'hui (biais du survivant). Rien n'entre dans les variables des modèles.
- **Opérations des dirigeants (formulaire 4) absentes** : `www.sec.gov` refuse les programmes sans adresse de contact déclarée. En déclarer une
  est une décision de Léon.
- **Archive d'options (27/12/2026)** : sans passé avant la première nuit, 15 titres, fourchettes de clôture de Yahoo. Une nuit manquée est perdue.
- **Essais du laboratoire de stratégies** comptés par PC : le registre n'est pas synchronisé.
