# Architecture PATRICK

Organisation du code, flux de données, base et conventions. Ce document décrit l'état du code ; il ne raconte pas comment on y est arrivé.
Le produit est dans [PRODUCT.md](PRODUCT.md), la méthode dans [METHODOLOGY.md](METHODOLOGY.md), l'interface dans
[design/MASTER.md](design/MASTER.md), les raisons des choix dans les [ADR](adr/README.md).

## Table des matières

1. [Layout du dépôt](#1-layout-du-dépôt)
2. [Flux de données de bout en bout](#2-flux-de-données-de-bout-en-bout)
3. [Organisation du code](#3-organisation-du-code)
4. [Le pipeline walk-forward en détail](#4-le-pipeline-walk-forward-en-détail)
5. [Persistance (SQLite `patrick.db`)](#5-persistance-sqlite-patrickdb)
6. [Application web](#6-application-web)
7. [Conventions clés](#7-conventions-clés)
8. [Points d'entrée](#8-points-dentrée)

## 1. Layout du dépôt

Dépôt **imbriqué** — ne pas confondre les deux racines :

```
C:\Users\leonp\PATRICK\              <- racine git (outer)
├── app\                             <- installeur Windows (Installer.bat/.ps1, icône)
├── docs\                            <- toute la documentation (partir de index.md)
├── idees\                           <- liste d'idées en cours de traitement
├── notebooks\                       <- notebook maître de la recherche VIX et ses références
└── patrick\                         <- racine du package Python (inner)
    ├── patrick\                     <- code source (import patrick...), voir §3
    ├── tests\                       <- suite pytest, un dossier par domaine (golden\ et js\ à part)
    ├── scripts\                     <- scripts des tâches planifiées et utilitaires (chemins figés : les tâches Windows les appellent)
    ├── benchmarks\                  <- références de performance
    ├── configs\                     <- YAML d'exemple
    ├── pyproject.toml
    └── .venv\                       <- venv LOCAL à ce checkout
```

Chemins figés (appelés de l'extérieur du code : raccourcis, tâches planifiées, mise à jour de l'autre PC, modèles
sauvegardés) : `patrick/pyproject.toml`, `patrick/scripts/`, `app/`, les modules `patrick.cli` et `patrick.desktop`, et
`patrick.models`/`features`/`validation`/`pipeline`/`rl` (classes enregistrées dans les `.joblib`). Les dix fichiers de
`features/` listés dans `features/pool_cache.py` (`_FEATURE_SOURCES`) forment l'empreinte du cache de variables : les
modifier, même un commentaire, invalide tout le cache.

**Piège d'environnement critique** : un `python`/`pip` global installé en
mode éditable peut pointer vers un checkout différent (un autre worktree/
branche). Toujours utiliser `patrick/.venv/Scripts/python.exe` (Windows) du
checkout courant, avec le répertoire de travail sur `patrick/` (là où se
trouve `pyproject.toml`) — sinon `import patrick` résout silencieusement le
mauvais code.

`pyproject.toml` fixe `addopts = "-m 'not slow and not validity'"` : un `pytest -q` nu exclut
les tests lents (CPCV/holdout/Diebold-Mariano/PBO). Utiliser `-m ""` pour la
suite complète (y compris `validity`, ~15 min), `-m "slow"` pour les tests lents seuls, `-m "validity"` pour le pipeline sur des marches aléatoires seul.

La base de tracking SQLite est **partagée entre tous les worktrees**,
`~/.patrick/patrick.db` (pas un fichier par checkout) — attention en testant
plusieurs branches en parallèle : toujours utiliser
`monkeypatch.setenv("PATRICK_DB_PATH", ...)` dans les tests pour ne jamais
toucher la vraie base.

Deux dossiers, deux rôles : le **dossier maison** (`~/.patrick`) garde la base
active, les journaux et l'état de la machine ; la **racine de données** (réglage
`data_root` ou `PATRICK_DATA_ROOT`, par défaut le dossier maison) porte le
magasin, les modèles, les caches, les sauvegardes, les archives et les rapports.
Tous les emplacements se résolvent par `patrick/core/paths.py` (un test interdit d'écrire
`.patrick` en dur ailleurs) ; `patrick data status` les affiche et
`patrick data move` déplace la racine sur un autre disque.

## 2. Flux de données de bout en bout

```mermaid
flowchart LR
    A[Sources externes\nyfinance / FRED] -->|ingest| B[Data lake local\nParquet, ~/.patrick/store]
    B --> C[Feature engineering\npatrick/features/*]
    C --> D[Pool de features\nbase + paramétrique par fold]
    D --> E[Sélection SHAP\npatrick/selection/*]
    E --> F[Grid search\nsampler × n_features × algo]
    F --> G[Tuning Optuna\npatrick/tuning/*]
    G --> H[Validation\nwalk-forward / CPCV\npurge, embargo, DM, PBO, FDR]
    H --> I[Export du meilleur modèle\npar (cible, horizon)]
    I --> J[Tracking SQLite\npatrick.db]
    J --> K[Webapp FastAPI\ninterface]
    I --> L[patrick predict --live\nprédiction quotidienne]
    L --> J
```

Chaque run traite **une cible, potentiellement plusieurs horizons** en un
seul appel (`patrick run --config ...`). L'univers de features est
« tout sauf la cible » (`webapp/forms.py::universe_excluding`) — pas de
sélection manuelle de tickers en entrée.

## 3. Organisation du code

Sous `patrick/patrick/`. Les docstrings de module donnent le détail ; ce tableau dit où chercher.

### Recherche

| Paquet | Rôle |
|---|---|
| `config/` | `schema.py` (`RunConfig`, pydantic ; les bornes du formulaire sont dans `webapp/forms.py`), `defaults.py` (valeurs par défaut : première source de vérité), `universe_extension.py` (toutes les cibles, par groupe), `instrument_names.py`, `training_profiles.py` |
| `data/` | sources Yahoo et FRED, `store.py` (magasin Parquet par date d'ingestion, jamais réécrit), `quality.py` (portes de qualité), `alignment.py` (garde contre les fuites d'alignement), `ingest.py`, `session_calendar.py`, `option_chains.py` (archive quotidienne), `sources/sec_source.py` (comptes à leur date de dépôt), `sources/vix_futures.py` |
| `features/` | une fonction par famille de variables ; `target.py` construit la cible en 4 classes ; `pool_cache.py` garde les pools calculés. Les modules `*_fast.py` donnent le même résultat que la version de référence, au bit près |
| `selection/` | SHAP (défaut), RFE, LASSO, MDA, knockoffs ; `registry.py` choisit par nom |
| `models/` | `registry.py` (algorithmes), `deep.py` (réseaux), `stacking.py`, `value.py` (valeur exacte), `calibration.py`, `samplers.py` |
| `tuning/` | Optuna, budget par horizon |
| `validation/` | walk-forward, CPCV, embargo, purge, Diebold-Mariano, PBO, DSR, FDR, références, placebo, dérive |
| `pipeline/` | `engine.py::run_pipeline()` (§4), `cpcv_scan.py`, `champion_duel.py`, `parallel.py`, `pause.py` |
| `rl/` | moteur d'apprentissage par renforcement, à part du pipeline |
| `research/` | études d'événements, campagne alpha, modèle global ; `phase9.py` ne contient plus que la classification de régime lue par les fonds |
| `audit/`, `benchmark/` | mesures de la méthode (`patrick audit`) et non-régression des performances (`python -m patrick.benchmark`) |

### Suivi et prédictions

| Paquet | Rôle |
|---|---|
| `tracking/` | `db.py` (schéma, écritures, migrations `migrations/*.sql`), `history.py` et `run_queries.py` (lectures), `champions.py`, `jobs.py` (file), `live_rows.py` (signaux réels), `trial_history.py` (historique figé), `export.py`, `report.py`, `live_edge.py`, `black_litterman.py`, `journal.py` et `decisions.py` (prédictions et décisions figées par empreintes) |
| `live/` | `predict.py` (prédire sans ré-entraîner), `refresh.py` (passe du jour), `explain.py` (SHAP du dernier signal), `morning.py` |
| `system/` | `worker.py` (exécute la file), veille, priorités, plafond de mémoire, état de la nuit |
| `analysis/` | sections de l'analyse d'un run, registre des modèles, garde-fous, dérive, risque, données |

### Simulation, études et patrimoine

| Paquet | Rôle |
|---|---|
| `simulate/` | simulation d'un essai à partir de ses prédictions enregistrées |
| `fund/` | stratégies et ordres fictifs : `engine.py` (rejeu), `service.py`, `prices.py`, `fees.py`, `rules.py`, `autopilot.py`, `combo.py`, `real_funds.py`, `share.py` |
| `strategylab/` | laboratoire de stratégies : indicateurs, règles, backtest, épreuves de robustesse ([ADR 0027](adr/0027-laboratoires-generaux-strategies-placements.md)), `trials.py` (essais des études passées) |
| `placements/` | placements de long terme : enveloppes, fiscalité, optimisation, projection |
| `wealth/` | comptes, mouvements, import CSV, risque, `behaviour.py` (habitudes d'investissement) |
| `exploration/`, `econometrics/` | études entre actifs ; économétrie d'une série (calculs purs) |
| `earnings/` | événements de résultats : lecture d'une newsletter, étude d'événement, cartes `studies/` ([ADR 0016](adr/0016-evenements-de-resultats.md)) |
| `text/` | nouvelles : collecte, lexique, entités, nouveauté, agrégation. Rien n'entre dans l'entraînement |
| `knowledge/` | cours (`docs/cours/`) et dictionnaire |
| `tabular/` | lecture souple de tableaux de valeurs (CSV, Excel, ODS) |

### Socle

| Paquet | Rôle |
|---|---|
| `core/` | `paths.py` (seul module qui connaît `~/.patrick`), `clock.py` (seule source de « maintenant »), `settings.py`, `numeric.py`, `sequences.py`, `background.py` (calculs courts en tâche de fond des deux laboratoires) |
| `storage/` | caches, éviction, déplacement des données, historique des cours, copie hors site, `attached_db.py` (copie de tables entre deux bases, socle du partage des fonds et du patrimoine) |
| `sync/` | échange entre PC : `core.py`, `merge.py`, `tree.py`, `packets.py` et `reception.py` (envoi run par run), `model_restore.py` ([partage](ops/partage-entre-pc.md)) |
| `desktop/` | application de bureau : lanceur, mise à jour, assistant, raccourcis ([application](ops/application-bureau.md)) |
| `webapp/` | interface (§6) |
| `cli.py` | commande `patrick` ([COMMANDES.md](COMMANDES.md)) |
| `client.py`, `mcp_server.py` | lecture de l'API locale en Python, et par un assistant ([MCP](ops/serveur-mcp.md)) : aucun outil ne lit le patrimoine |

## 4. Le pipeline walk-forward en détail

`pipeline/engine.py::run_pipeline()` — sous-phases instrumentées
(`trackdb.record_phase_timing`, migration 0017), dans l'ordre :

1. **`ingestion`** — récupération/cache des données brutes (une fois par run, avant tout `run_id`).
2. **`scan`** — grid search (sampler × n_features × algo) sur repli walk-forward ou CPCV ; `build_base_feature_pool()` (calculé une fois, partagé) puis `build_parametric_pool()` (refait par fold — modèles de vol paramétriques, spike paramétrique).
3. **`pool_construction`** — construction du pool de features par fold (CPCV uniquement, sous-phase séparée du scan).
4. **`stability`** — suivi de la stabilité de sélection de features, **par horizon**.
5. **`holdout_diagnostic`** — diagnostic sur le holdout terminal, séparé du holdout final lui-même.
6. **`tuning`** — Optuna sur le top-k configs issues du scan, budget par horizon.
7. **`export`** — export du/des meilleur(s) modèle(s), un par horizon.

Puis, hors boucle horizon :
- **Holdout terminal** — 15 mois réservés par défaut (`DEFAULT_HOLDOUT_MONTHS`), jamais vus par la sélection/tuning/leaderboard.
- **Diebold-Mariano** vs. meilleure baseline par classe d'actif (`DEFAULT_BASELINE_BY_ASSET_CLASS`), deux variantes persistées (`class_specific` et `common`) — le produit affiche partout `class_specific`.

## 5. Persistance (SQLite `patrick.db`)

Tables principales : `run` (une ligne par cible×horizon), `trial`, `fold_metric`,
`prediction` (58 millions de lignes au 22/12/2026, dont 157 000 signaux réels — table la plus volumineuse),
`dm_result` (clé `(run_id, kind)`), `run_phase_timing`, `job` (file d'attente
web), `snapshot`.

**Discipline de performance non négociable** pour toute requête webapp sur
`prediction` : sous-requête corrélée **par clé de partition** (cible, ou
(cible, horizon)) — PAS de fenêtre analytique `ROW_NUMBER() OVER (PARTITION
BY ...)`, mesurée 50s+ contre 3,3s sur la vraie base pour ce pattern.
Référence canonique : `tracking/history.py::latest_predictions_by_target()`
et sa variante `latest_predictions_by_target_and_horizon()` (docstrings
détaillés). Toute nouvelle fonction de lecture doit suivre ce pattern et
mesurer sur la vraie base avant de considérer la tâche terminée. Pour les seuls signaux
réels, passer par `tracking/live_rows.py` ; pour des comptages sur l'historique figé, par
`tracking/trial_history.py`.

## 6. Application web

FastAPI + Jinja2, système de design **v5 « Tuiles »** ([design/MASTER.md](design/MASTER.md)) :
- Templates étendent `webapp/templates/base_v2.html` (coque commune : menu, barre du haut, palette Ctrl K, thèmes),
  CSS = `webapp/static/patrick.css`, comportements du shell =
  `webapp/static/shell.js`, icônes Lucide inline = `webapp/icons.py`
  (globals Jinja `icon()` / `nav_icon()`).
- Les graphiques passent tous par `static/chart_kit.js` (`PatrickPlot`, canvas HiDPI, zoom / déplacement / échelle recalculée /
  infobulle / légende ; `charts.js` en est l'enveloppe pour Exploration et RL). Ils lisent leurs couleurs dans les jetons CSS au moment
  du tracé et se redessinent sur l'événement `patrick:themechange`. Détail et contrat : `docs/design/MASTER.md`, section Graphiques.
- Suivi d'un calcul : `static/watch.js` (`PatrickWatch.start` : arrêt onglet caché, trois essais puis message) ; échappement et formats communs :
  `static/page_kit.js` (`PatrickKit`). `page_assets.py` les sert d'eux-mêmes aux pages dont un script les utilise ([détail](design/suivi-et-vitesse-ressentie.md)).
- Traductions : `webapp/i18n/` (clés FR/EN), `i18n/server.py` (messages du domaine traduits à l'affichage, filtre `tx`), `ui_t()` pour les
  macros, `LangMiddleware` pour la langue de la requête.
- Fil de localisation : barre du haut seulement (`crumb_trail` pour les pages enfants) ; pas de fil d'Ariane dans le corps des pages.
- Macros partagées `webapp/templates/_components.html` :
  `status_badge(label, state)` (états `ok`/`warning`/`neutral`/`disabled`),
  `data_table(...)`, `empty_state(...)`, `metric(...)`.
- i18n dans `webapp/i18n/core.py` (`t()` dans les templates), français par défaut,
  anglais en second.
- `app.py` crée l'application et porte les pages historiques ; `routes/` a un module par famille de pages ; `nav_registry.py` est la seule liste du
  menu. Les pages sont décrites dans [PRODUCT.md](PRODUCT.md).
- `view_cache.py` et `cached_views.py` : les vues lourdes (accueil, fonds, prédictions, classes d'actifs, résultat réel…) sont lues dans un fichier
  à côté de la base et recalculées ensuite, la nuit, après une actualisation ou au démarrage, une seule à la fois. Un état modifié par
  l'utilisateur, un fonds par exemple, attend le nouveau calcul au lieu d'afficher l'ancien.
- `security.py` : hôte local obligatoire, écritures venues d'un autre site refusées.
- La file de jobs web (`tracking/jobs.py` + `worker.py`, lancé
  automatiquement par `run_manager.ensure_worker_running`) exécute les runs
  soumis depuis `/ml`, `/dl` et `/rl` de façon asynchrone.
- **Arrêt brutal (PC éteint, plantage) = reprise, pas abandon** (2026-10-23). Un job « running » dont le worker n'existe plus
  (`jobs.worker_process_alive` : processus absent, créé après la prise du job, ou machine redémarrée depuis) est remis en file
  (`jobs.recover_interrupted_jobs`, au plus `MAX_AUTO_RESUMES` fois, `job.resume_count`) ; ses runs « running » passent « failed » ; la
  reprise rejoue le même instantané de données (`worker._resume_snapshot`) et les essais Optuna déjà faits (`optuna.db`). Déclenchée
  au démarrage du serveur, par `/api/run-state` (au plus toutes les 5 s) et au démarrage d'un worker. Pause : `pipeline/pause.py`
  (`checkpoint()` avant chaque ajustement, sélection et pli d'Optuna) la rend effective même sans ligne affichée ; « Arrêter » ne
  tue jamais un processus qui ne fait que réutiliser le numéro du worker.
- **Texte minimal** : `static/help.js` replie derrière un « ? » tout texte
  d'aide statique (`.hint`, sous-titres, notes, explications entre
  parenthèses d'un libellé). Un message d'état dynamique reste visible s'il a
  un `id`, un `aria-live`, un `role` ou `data-keep` (opt-in inverse :
  `data-help="fold"`).

### 6 bis. Pages Modèles et Exploration (spec : `docs/superpowers/specs/2026-10-10-pages-ml-dl-rl-exploration-design.md`)

- `/ml` et `/dl` partagent `templates/launch_base.html` (blocs
  `sec_sampler`, `sec_models`, `sec_tuning`, `sec_optuna_bounds`) et
  `static/app.js` : le deep learning n'est PAS un second pipeline mais des
  algos de plus (`models/deep.py`, `get_classifier`) : MLP, GRU, LSTM, CNN1D,
  Transformer, avec walk-forward, purge, embargo, sélection, Optuna, duel de
  champions du ML. Réglages communs dans `ModelsConfig.deep` (`None` pour un
  run ML : hors du hachage de configuration, `pipeline/engine.py::
  _config_hash`) ; modèles à fenêtre incompatibles avec SMOTE et CPCV
  (`RunConfig._check_deep_models`). PyTorch est optionnel (`pip install -e
  ".[deep]"`), importé à l'usage ; la page et le lancement le signalent.
- `/rl` : moteur à part, `patrick/rl/` (`config.py` `RLRunConfig`,
  `core.py` mécanique NumPy de l'environnement, `env.py` Gymnasium, `agents.py`
  PPO/A2C/DQN/SAC via Stable-Baselines3, `data.py` états causaux, `walkforward.py`,
  `metrics.py`, `run.py`). Même file de jobs (`config_json` avec `"kind": "rl"`,
  `worker._run_one_rl_job`), résultat dans `job.result_json` et
  `<sortie>/rl_result.json`. Extras optionnels : `pip install -e ".[rl]"`.
- `/exploration` : `patrick/exploration/` (`panel.py` alignement des niveaux AVANT
  les rendements, `studies.py` fonctions pures ; une série plus lente que la fréquence demandée fait passer tout le panneau à sa
  fréquence, jamais de recopie) servi par
  `webapp/routes/exploration.py` (`/api/exploration/<étude>`) ; graphiques SVG
  communs dans `static/charts.js`.
  `overview.py` : courbes comparées (base 100, niveau, baisse, volatilité) et nuage de points. `on_demand.py` : études longues, lancées au clic
  et gardées sur disque, p-value corrigée du nombre de tests que la sélection permet. L'état de la page (sélection, période,
  onglet, réglages) est dans son adresse ; l'historique et les favoris sont dans le navigateur (`static/exploration_state.js`, sans DOM,
  testé sous Node). Un réglage d'affichage (`.exp-view`) redessine le résultat reçu, sans nouvelle requête.
- **Une seule machine, une seule file** : `/ml`, `/dl` et `/rl` incluent la même carte « en cours et file d'attente »
  (`templates/_machine_card.html` + `static/machine.js`, alimentée par `/api/run-state` ; `_job_view` y ajoute `kind` ml/dl/rl et
  `target`). `app.js` (ML, DL) et `rl.js` s'y abonnent (`PatrickMachine.subscribe` / `onAction`) pour suivre le détail du run actif.
  Un « Arrêter » efface le pouls du worker tué (`jobs.clear_heartbeat`) avant de relancer un worker : sans cela la file restait à
  l'arrêt jusqu'à 30 s après l'arrêt (le pouls du mort passait pour vivant).
- **Bandeau des plus fortes variations** : `templates/base_v2.html` (au-dessus de la barre du haut : Synthèse, classes d'actifs, pages de
  lancement) + `static/ticker.js`, données de `alerts.get_cached()` / `/api/movers`. Il défile en boucle de droite à gauche (`SPEED_PX_S`) ;
  arrêt sous la souris et au clavier, immobile sous `prefers-reduced-motion`.
- **Derniers résultats** (`templates/_recent_results.html`, pages `/ml` et `/dl`) : un lancement = un `job`, lu par
  `tracking/recent_launches.py`, jamais par ses lignes `run` (le modèle battu par celui en service est élagué, run et prédictions
  compris : un lancement perdant n'a plus un seul run). Le moteur note donc avant chaque duel ce que vaut chaque horizon
  (`champion_duel._tested`, dans `job.result_json` sous `champions[h]["tested"]`), ce qui vaut aussi pour les lancements de l'autre PC.
  Le dernier lancement est conclu en une phrase (bat la règle simple au contrôle final ou non, en service ou non) puis chiffré horizon par
  horizon ; les cinq précédents tiennent sur une ligne, à l'horizon retenu. Colonnes : AUC de direction, Brier, et la réussite des annonces
  de hausse et de baisse à part, chacune avec l'écart à sa base (`tracking/side_hits.py`). Seuls les lancements d'avant cette note
  relisent `prediction`, par `/fragments/recent-results` après la page. `app.js` recharge le cadre à chaque fin de run, et quand la file
  passe au suivant sans que la fin ait été vue. Ce cadre n'est jamais masqué : il remplace le rapport de fin de run, qui s'effaçait au
  démarrage du suivant. Les classements Excel et CSV sont dans le cadre, ces fichiers et le modèle sur la page du run (`_run_files`) ;
  `/runs/<job>` d'un lancement terminé renvoie vers elle.

## 7. Conventions clés

- **Walk-forward strict** : purge désactivée par défaut (effet négligeable
  mesuré), embargo activé par défaut (précaution, coût faible).
- **TDD strict** sur toute nouvelle logique de calcul/validation/route : test
  rouge d'abord, implémentation, test vert.
- **SHAP > RFE/LASSO** pour la sélection de features (mesuré, pas un choix
  arbitraire).
- **Aucune famille de modèles n'est exclue d'avance** : voir [CONTRIBUTING.md](CONTRIBUTING.md). L'empilement (`models/stacking.py`) est un algorithme de
  la grille, désactivé par défaut car perdant dans 93 % des cas mesurés.
- **`MODEL_N_JOBS = 1`** (`models/registry.py`) — ne jamais repasser à `-1`
  sans revalider : cause avérée d'oversubscription CPU massive (variance de
  temps de tuning ×20+ mesurée avant fix).
- **Un chantier = une branche = une pull request**, fusionnée quand la CI est verte ([CONTRIBUTING.md](CONTRIBUTING.md)).
- **Une logique, un endroit** : avant d'écrire une aide, regarder `core/`. Une boucle `iterrows` sur des séances se remplace par un calcul par
  colonne ; une recherche répétée dans une série triée, par `searchsorted`.

## 8. Points d'entrée

`patrick serve` (interface), `python -m patrick.desktop` (application), `patrick worker` (file des runs), `scripts/nightly_run.ps1` (nuit). Toutes les
commandes : [COMMANDES.md](COMMANDES.md).
