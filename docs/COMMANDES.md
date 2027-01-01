# Commandes

Référence de la commande `patrick`. `patrick <commande> --help` donne toutes les options. Au quotidien, l'application de bureau suffit : ces
commandes servent à scripter, à dépanner ou à mesurer.

## Installer

```bash
cd patrick
pip install -e ".[web]"
```

| Extra | Ce qu'il ajoute |
|---|---|
| `web` | l'interface (`patrick serve`) |
| `mcp` | le serveur MCP en lecture seule pour un assistant (`patrick mcp`, [mémo](ops/serveur-mcp.md)) |
| `dev` | les tests et ruff |
| `deep` | PyTorch, pour `/dl` |
| `rl` | PyTorch, Gymnasium et Stable-Baselines3, pour `/rl` |
| `imports` | anciens classeurs `.xls`, `.ods` |
| `backup` | copie hors site chiffrée, patrimoine chiffré sur le partage |
| `llm` | questions en langage naturel sur un run (clé d'API payante, masqué sans clé) |

Un extra absent n'empêche rien d'autre : la page concernée le dit.

## Entraîner

| Commande | Effet |
|---|---|
| `patrick run --config <yaml>` | pipeline complet pour une cible ; `--force-ingest` retélécharge, `--name` nomme le run |
| `patrick ingest --config <yaml>` | télécharge et range les données d'une configuration ; `--force` pour recommencer |
| `patrick resume --run-id <id>` | reprend un run interrompu ; le balayage est rejoué, les essais Optuna faits sont gardés |
| `patrick worker` | traite la file des runs ; lancé tout seul par `serve` |
| `patrick budget` | essais déjà comptés, essais ajoutés, seuil de Sharpe sous l'hypothèse nulle |
| `patrick launch-advice` | profil le plus approfondi qui tient dans un temps donné |
| `patrick retrain auto` | met en file les premiers runs conseillés, dans le budget de la semaine |

Une configuration est un fichier YAML par cible (`patrick/configs/examples/`). Sections : `objective` (cible, horizons, régimes), `universe`
(séries des variables), `features`, `validation` (plis, `holdout_months`), `selection`, `sampler`, `models`, `tuning`.

## Prédire et suivre

| Commande | Effet |
|---|---|
| `patrick predict --run-id <id> [--live]` | prédit sans ré-entraîner ; `--live` enregistre la prédiction avant l'issue et juge les anciennes |
| `patrick champions list`, `history`, `init` | modèle en titre de chaque (cible, horizon), et ceux qu'il a remplacés |
| `patrick why <cible> <horizon>` | pourquoi ce modèle tient le titre : depuis quand, contre qui, selon quelle règle |
| `patrick champions restore-models`, `repair-sync` | rapporte les fichiers de modèle manquants ; rend leur titre aux champions écrasés |
| `patrick champions without-model` | liste les champions dont le fichier de modèle n'est nulle part, et le lancement qui les remplacerait ; ne lance rien |
| `patrick champions retire-macro` | retire leur titre aux champions à cible macro (FRED), sans rien supprimer d'autre ; simulation par défaut, `--expect N` pour appliquer, `--undo <fichier>` pour revenir en arrière |
| `patrick alerts add`, `list`, `check`, `remove` | alertes sur un cours ou un signal |
| `patrick morning` | résumé du matin lisible sur téléphone, sans montant ni compte |
| `patrick notify-night` | notification Windows de fin de nuit |

## Interface

| Commande | Effet |
|---|---|
| `patrick serve [--host] [--port] [--reload]` | interface sur `http://127.0.0.1:8000` |
| `patrick demo` | interface sur une base synthétique dans des dossiers à part, port 8765 ou un port libre ; refuse un dossier de vraies données |
| `patrick amplitude-test` | vérifie la mesure d'usage facultative (voir plus bas) |

## Comprendre un run

| Commande | Effet |
|---|---|
| `patrick report --run-id <id>` | rapport HTML autonome |
| `patrick diff-runs` | ce qui diffère entre deux runs : configuration, variables, mesures, prédictions |
| `patrick reproduce` | rejoue un run dans une base neuve et compare |
| `patrick manifest` | version du code, empreintes des données et de la configuration, bibliothèques |
| `patrick dossier`, `dossier-verify` | dossier de validation d'un champion, signé par son empreinte |
| `patrick simulate`, `simulate-portfolio` | simulation d'un essai, ou d'un portefeuille de cibles |

## Fonds, patrimoine, événements

| Commande | Effet |
|---|---|
| `patrick fund pilot [--off]` | dit ou choisit si ce PC pilote les fonds (un seul doit le faire, [ADR 0048](adr/0048-un-seul-pc-pilote-les-fonds.md)) |
| `patrick fund autopilot-select`, `-enable`, `-run`, `-off` | aperçu, activation, cycle et arrêt du pilote d'un fonds |
| `patrick fund autopilot-classes`, `autopilot-tiers`, `real-setup`, `combo-setup` | créent les gammes de fonds |
| `patrick fund rule-create`, `rule-list`, `rule-apply`, `rule-roll` | règles « modèle avec seuils » d'une stratégie |
| `patrick fund rl-live`, `repair`, `spreads` | rejeu des agents RL, réparation des doublons, écarts achat-vente |
| `patrick fund spread-record`, `spread-report` | relève les écarts achat-vente en séance et en fait le bilan ; tâche quotidienne : `scripts/schtasks_spreads.ps1 -Install` |
| `patrick wealth import-folder` | importe les relevés CSV d'un dossier |
| `patrick earnings parse`, `run`, `study`, `studies`, `ledger`, `manual`, `snapshot` | événements de résultats ([mode d'emploi](ops/evenements-resultats.md)) |
| `patrick news refresh`, `summary`, `readiness`, `lexicon` | collecte des nouvelles ([exploitation](ops/collecte-news.md)) |

## Données et stockage

| Commande | Effet |
|---|---|
| `python scripts/copies_inactives.py --jours 0 --nettoyage` | copies de travail et branches fusionnées, avec les commandes de rangement à lancer soi-même ; ne supprime rien |
| `python scripts/bench_processus.py` | combien de processus par défaut : 1, 2 et 4 mesurés machine au repos ; `--nuits` donne la cadence des dernières nuits |
| `patrick doctor` | état de l'installation : `main` local en retard, Python, dépendances, clés (présentes ou non, jamais leur valeur), disques, tâches Windows, base |
| `patrick data status` | où sont les données et combien il reste de place |
| `patrick data options-snapshot` | archiver la chaîne d'options du jour de 15 titres (étape de nuit ; page `/volatilite`) |
| `patrick data canary` | demander cinq titres témoins à Yahoo et contrôler le format de la réponse (étape de nuit ; page `/sante`) |
| `patrick data init`, `move`, `rollback`, `use` | changer de disque ([mémo](ops/racine-de-donnees-sur-un-autre-disque.md)) |
| `patrick storage report` | ce qui pèse dans la base et les caches, taux de réussite du cache de variables sur 30 jours |
| `patrick storage evict`, `prune-prices`, `prune-share`, `archive-predictions`, `compress-caches` | font de la place |
| `patrick storage analyze`, `reindex`, `vacuum`, `repair-store-index` | entretien de la base et de l'index des cours |
| `patrick storage verify-backup`, `offsite`, `offsite-restore` | contrôle de la sauvegarde, copie hors site chiffrée |
| `patrick storage irreplaceable` | ce qui ne se rachète pas a-t-il une copie ? archive d'options, essais de stratégies, écarts achat-vente ; `--copy` pour recopier |
| `patrick storage share-feature-cache` | réserve partagée du cache de variables |
| `patrick sync auto`, `status`, `setup`, `merge`, `push`, `pull` | échange entre PC ([partage](ops/partage-entre-pc.md)) |

L'entretien de la base (`archive-predictions`, `compress-caches`, `reindex`, `vacuum`) se fait sans aucun entraînement en cours.

## Mesurer la méthode

`patrick audit …` lit la base ou un cache local et n'y change pas les résultats, sauf mention contraire.

| Commande | Question |
|---|---|
| `degradation` | que valaient les fuites corrigées ? (réseau et `FRED_API_KEY`) |
| `placebo-panel`, `placebo-report` | le signal tient-il quand les variables sont retardées ? (`placebo-panel` met des runs en file) |
| `panel-backfill` | complète le panneau de mesures d'anciens runs (écrit dans la base) |
| `signal`, `forward`, `alerts` | signal regroupé par paire, champions jugés depuis leur promotion, réussite des alertes |
| `one-se`, `mcs-ensemble`, `target-sensitivity`, `global-model`, `vol-forecast` | coût de la règle d'une erreur-type, moyenne de modèles, définition de la cible, modèle par groupe, volatilité |
| `speed` | les composants coûteux servent-ils ? |
| `tickers`, `futures-rolls`, `fx-gap`, `cb-decisions` | qualité des données |

`patrick research event-study`, `pairs`, `alpha-campaign-run` et `alpha-campaign-report` lancent les [études de recherche](research/README.md).

## Mesure d'usage facultative

`patrick serve` peut envoyer un événement anonyme `app_started` à Amplitude : version, système, version de Python et un identifiant aléatoire
gardé dans `~/.patrick/amplitude_device_id`. Jamais un symbole, un montant, un chemin ni un nom de run. Rien ne part sans la variable
d'environnement `AMPLITUDE_API_KEY`. `AMPLITUDE_REGION=eu` choisit le serveur européen ; un projet de l'autre région répond
`HTTP 400 : Invalid API key`.
