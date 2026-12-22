# ADR 0009 — Stockage : archivage des prédictions du scan, caches comprimés et évincés

Date : 2026-10-29 · Statut : acceptée · Code : `tracking/prediction_archive.py`, `storage/cache_eviction.py`, `storage/cli.py` (commande `patrick storage`), `tracking/db.py` (`encode_cached_json`, `decode_cached_json`), `features/pool_cache.py`, `worker.py` (`_tidy_storage`), `tracking/journal.py` (`live_index_hint`) · Tests : `tests/system/test_storage.py`

## Contexte

Mesures du 29/10/2026 sur la vraie base (31,4 Go, aucun worker vivant) :

- `vol_model_cache` : 219 199 lignes de ~117 Ko de JSON (une série de ~6 600 flottants par ticker, modèle et pli), soit **~26 Go : 82 % de la base**.
  Avec `zlib` : ~58 Ko (÷2,3), sans perte.
- `prediction` : 27,8 M de lignes au 28/10 (34,6 M de lignes de scan au 29/10 après de nouveaux runs). 2 883 runs terminés, de ~13 à plusieurs centaines d'essais
  chacun. Si l'on ne garde que le meilleur essai et le top-5 de chaque run, **45 % des lignes de scan partent** (15,7 M sur 34,6 M) ; avec le seul meilleur essai, 54 %.
  Le reste est porté par les meilleurs essais eux-mêmes (CPCV : une ligne par chemin). L'échantillon des 60 runs les plus récents (profil Rapide, peu d'essais)
  ne gagne presque rien : le gain vient des anciens runs.
- `feature_cache` : 126 Go de Parquet (snappy, float64), sans plafond ni éviction. Sur trois fichiers réels de 277 Mo (7 009 lignes x 4 720 colonnes),
  `zstd` + `byte_stream_split` sans perte ne gagne que 6 % : des flottants continus ne se compressent pas, seul float32 (÷2) change l'ordre de grandeur.
- Aucune statistique SQLite (`sqlite_stat1` absent) ; 3 index sur `prediction`, dont `idx_pred_path` (path_id vaut -1 hors CPCV).
- Un seul worker, mais déjà parallèle : `scan_jobs = 4` et `parametric_jobs = 4` sur 6 coeurs.

## Décision

1. **Prédictions du scan** : `archive_run` garde en SQLite le meilleur essai (`is_best`) et les 5 essais de plus haut F1_dir moyen de chaque run ; les prédictions
   `test` / `test_path` / `valid` des autres vont dans `<archive>/predictions/<run_id>.parquet` (zstd), relues et comptées avant toute suppression, puis supprimées
   par paquets (verrou court). `holdout`, `live` et `fold_metric` ne sont jamais touchés (le PBO s'appuie sur `fold_metric`). `restore_run` remet tout en base.
   Automatique en fin de job dans le worker (runs de ce job seulement, jamais d'échec du job ; `PATRICK_KEEP_SCAN_PREDICTIONS=1` le désactive) ; l'existant par
   `patrick storage archive-predictions`.
   Aucun lecteur n'est cassé : tous (synthèse, page d'un run, équilibre des classes, simulateur, duel, analyse) ne lisent que le meilleur essai, le champion ou un
   essai de tête.
2. **Cache des modèles de volatilité** : les nouvelles entrées sont stockées en JSON compressé (zlib, octets) ; les anciennes, en clair, restent lisibles
   (`decode_cached_json` accepte les deux) et `patrick storage compress-caches` les compresse (reprenable). `patrick storage evict --db-days N` supprime les entrées
   plus vieilles que N jours (par paquets).
3. **Cache de variables** : écriture `zstd` + `byte_stream_split` (sans perte) ; la lecture marque le fichier comme utilisé ; plafond (réglage
   `feature_cache_max_gb`, 150 Go par défaut ; le dossier pesait 167 Go le 29/10) appliqué en fin de job, les moins récemment lus partent d'abord, jamais un fichier de moins d'une heure.
   **Mode float32 optionnel** (`feature_cache_float32` ou `PATRICK_FEATURE_CACHE_FLOAT32=1`, désactivé par défaut) : pools deux fois plus petits ; la valeur arrondie est
   aussi celle que reçoit l'appelant au premier calcul, donc aucun résultat ne dépend de l'état du cache, mais les résultats diffèrent de ceux du mode normal à la
   septième décimale (clé de cache propre).
4. **Index et statistiques** (`patrick storage reindex`, `analyze`) : `idx_pred_path` supprimé, `idx_pred_split` remplacé par `idx_pred_live` (partiel, lignes `live`) ;
   `ANALYZE` borné (`analysis_limit`) puis `PRAGMA optimize`. Jamais en migration automatique : créer un index sur 30 M de lignes tiendrait le verrou plusieurs minutes
   au démarrage de l'application. Les requêtes qui imposaient `idx_pred_split` demandent le nom à `live_index_hint`.
5. **Toute commande de masse de `patrick storage` refuse de tourner avec un worker vivant ou un job en cours** (suppressions en masse : incident du 27/09) ;
   arrêter aussi `patrick serve`. `patrick storage vacuum --yes` rend l'espace libéré au disque (il faut autant d'espace libre que la base).

## Ordre conseillé (worker et serveur arrêtés)

`patrick storage report`, `archive-predictions --dry-run`, `archive-predictions`, `compress-caches`, `evict --db-days 120` (facultatif), `reindex`, `analyze`, `vacuum --yes`,
`evict` (cache de variables, sans option de base).

## Non fait, et pourquoi

- **Plusieurs workers** : le protocole de file (battement de coeur unique `worker_heartbeat.id = 1`, reprise des jobs « en cours » d'un worker mort, entretien de masse
  « aucun worker vivant ») suppose un seul worker, et la machine est déjà saturée par `scan_jobs`/`parametric_jobs` (4 processus chacun sur 6 coeurs) : un second worker
  doublerait la charge sans gain démontré. À reprendre seulement après une mesure du débit sur une machine avec plus de coeurs.
- **Reprise au niveau du scan** : `patrick resume` crée de nouveaux runs ; sauter les couples (config, pli) déjà calculés demande un cache de résultats de fit par
  (données d'entraînement, réglages, graine) qui conserve les prédictions des essais de tête. Les sélections SHAP sont déjà en cache (`shap_selection_cache`) : seuls
  les ajustements sont rejoués. Conception à faire avant de coder.
- **Ablation de Kalman** (22 % du coût de construction pour 1 variable retenue sur 20) : elle demande des runs complets appariés (même snapshot, même graine, seul
  `features.vol_models` change, sans `kalman`) sur au moins une dizaine de cibles, avec comparaison des F1_dir / AUC de holdout et des durées. À lancer depuis un
  PowerShell de Léon, pas depuis l'application.

## Résultat mesuré le 29/10/2026 (exécution sur la vraie base, worker et serveur arrêtés)

- `archive-predictions` : 2 883 runs, **15 713 698 lignes** archivées en Parquet (**161 Mo** sur D:), toutes supprimées de la base (18,9 M de lignes `test` restent : le meilleur essai et le top-5 de chaque run).
- `compress-caches` : 219 199 entrées, **15,65 Go** gagnés (estimation avant : ~26 Go -> ~11 Go).
- `reindex` : `idx_pred_live` créé, `idx_pred_path` et `idx_pred_split` supprimés ; `analyze` : `sqlite_stat1` créé (55 lignes).
- `vacuum` : base **31,37 Go -> 12,95 Go** (-59 %), 0 page libre. La commande affichait « 44,42 Go » parce qu'elle lisait la taille avant la troncature du journal WAL
  (VACUUM écrit la nouvelle base dans le journal) ; corrigé (`PRAGMA wal_checkpoint(TRUNCATE)` avant la mesure).
- Contrôle après coup, en lecture seule : 219 199 entrées relues à l'identique après compression, empreinte de cache des prédictions live en 17 ms.

## Mise à jour du 04/11/2026 : éviction automatique du cache de volatilité

Mesure sur la base de ce PC (aucune éviction du cache de volatilité n'était automatique) : `vol_model_cache` est passé de 68 254 à 751 678 entrées en onze jours après une purge manuelle,
la base de 10 à 69 Go, et les trois sauvegardes conservées de 57 à 65 Go chacune (189 Go). Le cache de variables avait son plafond ; celui-ci n'en avait pas.

- `cache_eviction.evict_vol_cache` : à la fin de chaque job (`worker._tidy_storage`), les entrées des snapshots datés de plus de `vol_cache_keep_days` jours (réglage, **3 par défaut**, 0 désactive)
  sont supprimées par paquets de 2 000. Sélection sur la date lue dans `snapshot_id` (dans l'index de la clé primaire) et non sur `created_at`, stocké derrière le JSON : le lire parcourt
  toute la table. Un identifiant qui ne commence pas par une date n'est jamais évincé.
- Les pages libérées sont réutilisées : la base cesse de grossir mais ne rétrécit que par `patrick storage vacuum --yes` (worker et serveur arrêtés, autant d'espace libre que la base).
- `patrick storage evict --vol-cache-days N` fait la même chose à la main (`--dry-run` compte seulement ; refuse avec un worker vivant).
- Conséquence : rejouer un snapshot de plus de trois jours (reprise d'un run interrompu) recalcule la volatilité paramétrique de ce snapshot.

## Mise à jour du 15/11/2026 : le cache de variables ne dépend plus de la fin d'un entraînement

`evict_feature_cache` n'était appelée que par `worker._tidy_storage` : le dossier a atteint 315 Go pour un plafond de 150 Go, `D:` s'est remplie et la tâche de nuit a enregistré
2 985 échecs « No space left on device » sans s'arrêter. Elle est maintenant aussi appelée par `daily_predict.py` (fin de chaque exécution, et dès que l'espace libre de la racine de données passe
sous `predict_min_free_gb`, 5 Go par défaut), toujours seule : `evict_vol_cache` et les suppressions de la base restent réservées à la fin d'un job et aux commandes manuelles. Détails, code de sortie et
limites : `docs/ops/passage-de-nuit.md`. Code : `live/refresh.py` (`trim_feature_cache`, `_stop_for_low_space`), `data/store.py` (écriture atomique du Parquet) · Tests : `tests/system/test_nightly_disk_guard.py`.

## Mise à jour du 13/12/2026 : un seul programme à la fois réécrit l'index du magasin de cours

Mesure : 3 092 fichiers parquet sur 105 928 n'avaient pas de ligne dans `store/_index.json`, presque tous les jours depuis le 10/10. `DataStore.save` relisait l'index, écrivait le parquet,
puis réécrivait l'index entier sans verrou : la ligne ajoutée entre-temps par un autre programme disparaissait. Un fichier sans ligne est suivi d'un autre enregistrement au bout de 2 s en médiane,
contre 37 s pour une ligne gardée. Conséquence : un run qui cite cette version est affiché avec les cours les plus récents (note `snapshot_fallback`) et `patrick resume` échoue (158 runs, 30 versions).

- `data/store.py` (`update_json`) : lecture, modification et écriture de `_index.json` et de `_series_observations.json` sous un verrou entre programmes (`<fichier>.lock`, vide, à ne pas supprimer
  pendant que PATRICK tourne). L'écriture du parquet reste hors du verrou. Même règle pour l'import du partage (`sync/core.py`, `_merge_store_indexes`), qui réécrivait aussi les deux fichiers.
- Durée du verrou sur l'index réel (44 Mo) : 1,0 s, dont 0,4 s de lecture (l'ancienne écriture, `json.dump`, prenait 4,4 s à elle seule). À trois programmes qui enregistrent chacun toutes les 2 s, PC chargé à 90 % :
  attente de 0,6 s en médiane, 1,2 s au 90e centile, 8,5 s au pire (mesuré sur `C:` ; sur le disque mécanique `D:`, 2,3 s pour la réparation, copie de l'index d'avant comprise). Au-delà de
  300 s l'enregistrement échoue au lieu de perdre une ligne.
- `patrick storage repair-store-index` (`storage/store_index.py`) relit les fichiers sans ligne et les réinscrit, sans jamais changer la dernière ligne d'une clé. À lancer une fois sur **chaque** PC :
  les fichiers sans ligne d'un PC arrivent aussi sur l'autre par le partage.
- Fait sur ce PC le 13/12 à 12:22 : 3 085 lignes rendues, les 102 836 d'avant inchangées et dans le même ordre, dernière ligne identique pour les 520 clés. Restent sans ligne 7 fichiers coupés avant
  l'écriture atomique du 14/11 (MCO, ADBE, SHEL.L, ^BVSP, ^FTSE, ^GDAXI, FCX), qu'aucun run ne cite. `pit_version` reste absente des lignes rendues : elle n'est pas dans le fichier.
- Le verrou ne protège que les programmes qui le prennent : après la mise à jour, relancer `patrick serve` et le worker.

Tests : `tests/data/test_store_concurrent_writes.py`, `tests/system/test_store_index_repair.py`.

## Conséquences

- Gain attendu sur la base : `vol_model_cache` ~26 Go -> ~11 Go (compression), 15,7 M de lignes de prédiction en moins (~45 % des lignes de scan) ; l'espace
  n'est rendu au disque que par `vacuum`. Les gains sont mesurés après exécution dans `docs/modelisation/triage-critique-2026-10-28.md`.
- Une prédiction de scan archivée n'est plus relue par l'application (page d'un essai hors tête) : `restore_run` la remet.
- Aucun résultat de modèle ne change.

## Mise à jour du 22/12/2026 : une barre rattrapée n'écrit plus son pool

Une barre rattrapée reconstruit son pool « à la date t » (`live/predict.py::_pool_as_of`), en lit une ligne et n'y revient plus une fois cette ligne écrite. Mesure sur la passe du 20/12
(1 387 prédictions) : 6 872 des 9 403 pools écrits étaient de ceux-là, 30,8 Go sur 42,3, aucun relu, environ 19 min d'écriture (1 121 s en plafonnant chaque écriture à 1 s ; 1 615 s en comptant
trois blocages isolés de 56 à 276 s). Ils sont maintenant calculés sans être écrits (`pool_cache.read_only`).

Les pools du jour restent écrits : la passe suivante sur des données inchangées les relit, comme une explication ou une mesure de dérive. Le week-end du 19/12, 336 pools ont été relus par la nuit
suivante : environ 255 pools du jour (24 min de calcul évitées, toujours évitées) et environ 80 pools de barres qui n'obtiennent jamais de ligne. Ces derniers seront recalculés, environ 7 min par
passe refaite sur des données inchangées.

Rien n'indique que l'éviction retire aux entraînements des pools encore utiles : leurs relectures observées arrivent au plus 1 h 15 après la création, et le plus ancien fichier en cache a
3,7 jours. Limite : un fichier déjà évincé ne se voit pas.
Tests : `tests/live/test_predict_pass_memo.py`, `tests/features/test_feature_pool_cache.py`.

## Mise à jour du 22/12/2026 (2) : l'éviction du cache de variables ne lit plus tous les fichiers de coût

Entre la fin d'un entraînement et le début du suivant, le worker restait occupé 290 s (médiane de 377 intervalles, du 02/12 au 22/12). Sur les 30 jobs où rien n'a été archivé ni retiré, la médiane
est de 326 s : ce temps est celui du parcours du cache, pas des suppressions. Les autres étapes de `worker._tidy_storage`, mesurées à part en lecture seule : archivage 0,02 s, cache de volatilité
0,00 s quand il n'y a rien à retirer (sur les 23 jobs qui en retirent, l'intervalle médian est plus long d'environ 165 s, par différence et non chronométré), statistiques SQLite environ 0,1 s (lectures seules, sans l'écriture), recherche d'une mise à jour 0,7 s au plus tous les quarts d'heure.

Le parcours ouvrait chaque pool (`stat`) puis lisait son fichier `.cost`, soit 34 500 fois sur un disque dur. Maintenant :

- dates et tailles viennent du dossier (`os.scandir`) : sous Windows, aucun fichier n'est ouvert, et les valeurs sont les mêmes (0 écart sur 4 254 pools du vrai cache) ;
- sous le plafond, aucun `.cost` n'est lu ;
- au-dessus, un `.cost` n'est lu que lorsque la file d'éviction arrive à la date de son pool. Le coût ne fait que rajeunir un pool : un pool lu plus récemment ne peut pas passer devant.

Mêmes fichiers retirés, dans le même ordre : les tests comparent avec l'ancien code, recopié comme référence. La date est toujours relue juste avant chaque suppression.

Mesure sur le vrai cache sans rien supprimer, à la priorité du worker, sur des groupes disjoints de pools pas encore lus ce soir-là : 14,6 ms par pool avant, 1,4 ms après, soit environ dix fois
moins, listage des dossiers non compris. Ces durées ne se multiplient pas par le nombre de pools : la machine était chargée, alors que l'intervalle complet en service était de 290 s. Pour ramener 168 Go à 150 Go, 4 111 `.cost` lus au lieu de 34 527. Ce qui reste : le listage des dossiers (0,2 s en mémoire, 263 s dans le pire cas mesuré, machine saturée) et les
suppressions elles-mêmes (au moins 4 ms par pool). Le gain en service se lira dans l'intervalle entre deux jobs.
Tests : `tests/system/test_feature_eviction_order.py`.
