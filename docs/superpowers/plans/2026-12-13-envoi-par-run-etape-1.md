# Envoi des runs au fil de l'eau, étape 1 (envoi) : plan d'implémentation

> **Pour l'exécutant :** SOUS-COMPÉTENCE REQUISE : superpowers:executing-plans (exécution dans la session, tâches couplées). Les étapes se cochent (`- [ ]`).

**But :** chaque heure, les runs terminés de ce PC partent sur le Drive dans un petit fichier, même pendant un entraînement.

**Architecture :** un module `patrick/sync/packets.py` choisit ce qui n'a jamais été publié, en fait une petite base SQLite (même schéma, mêmes outils de copie et de contrôle que la publication complète), puis l'écrit sous `runs/<pc>/NNNNNN.db.gz`, avec `NNNNNN.json` en dernier. `sync auto` l'appelle avant la publication complète. Coupé par défaut.

**Outils :** Python, sqlite3, gzip, typer, pytest. Aucune dépendance ajoutée.

**Conception :** `docs/superpowers/specs/2026-12-12-envoi-par-run-design.md` (§4, §5 « Envoi », §9 étape 1).

## Contraintes générales

- Lecture seule sur la base locale (`?mode=ro`), une seule transaction de lecture par lot. Aucun ajout dans le worker.
- 50 runs au plus par lot ; le reste part dans les lots suivants du même passage.
- Jamais dans un paquet : caches, fonds, patrimoine, état d'exécution.
- Le contrôle « nom d'utilisateur du PC » s'applique comme à la publication complète.
- Rien n'est supprimé ni réécrit dans le dossier partagé ; un numéro de lot n'est jamais réutilisé.
- Réglage `sync_packets`, coupé par défaut, activé par `patrick sync setup --packets`.
- Un échec de l'envoi ne bloque ni les fonds, ni le patrimoine, ni la publication complète.

## Précisions apportées à la conception

Trouvées en lisant le code, reportées dans la conception :

1. **Un run « done » peut encore disparaître.** Le statut est posé avant le duel (`engine._finish_runs` puis `duel_and_promote`), et le perdant est supprimé. Un run part donc quand son `job` est fini ; sans `job`, une heure après sa fin.
2. **Les travaux d'apprentissage par renforcement n'ont pas de ligne `run`** : leur résultat est dans `job.result_json`. Les `job` finis partent aussi, avec leurs runs ou seuls.
3. **Les champions voyagent dans le `.json`**, pas dans la table `champion` du paquet : un champion promu après l'envoi de son run y pointerait vers un run absent, et le contrôle des liens internes échouerait. « Déjà annoncé » se lit sur le contenu (cible, horizon, run, date), sans repère de date.
4. **Trois tables de résultats ne voyagent pas aujourd'hui** (`dm_brier_result`, `dm_logloss_result`, `run_placebo`) : oubliées par `sync/merge.py`. Corrigé ici, avec un test qui refuse toute table non classée.
5. **Un run ne relit qu'un fichier de cours** : celui que nomme `run.snapshot_id` (`analysis/frames.load_levels`, `data/ingest.load_snapshot`).

## À surveiller à la relecture

1. Run terminé dont le duel n'a pas encore eu lieu : pas envoyé (tâche 2).
2. Coupure entre le `.db.gz` et le `.json` : le lot repart sous le numéro suivant, rien n'est perdu ni écrasé (tâche 3).
3. `.json` illisible d'un autre PC (pas encore recopié) : ignoré ; illisible chez nous : envoi reporté (tâche 3).
4. Base locale restaurée ou remplacée, donc numéros de registres repartis en arrière : les registres repartent en entier (tâche 2).
5. Disque du Drive presque plein : arrêt propre, les fonds et le patrimoine passent quand même (tâche 3).

---

### Tâche 1 : classer toutes les tables, une seule liste

**Fichiers :** modifier `patrick/patrick/sync/merge.py` ; test `patrick/tests/sync/test_sync_merge.py`.

**Produit :** dans `sync/merge.py`
- `RUN_KEYED: tuple[str, ...]` (avec les trois tables oubliées), `RUN_SERIAL: dict[str, str]` = `{"run_phase_timing": "phase_timing_id", "model_archive": "archive_id"}`, `TRIAL_KEYED: tuple[str, ...]`
- `REGISTERS: dict[str, tuple[str, str]]` = table → (clé, colonne témoin) : `trial_registry` (`registry_id`, `recorded_at`), `holdout_access` (`access_id`, `accessed_at`), `prediction_journal` (`journal_id`, `entry_hash`)
- `table_class(name: str) -> str | None` : `"core"` (`snapshot`, `data_quality_issue`, `job`, `run`, `trial`), `"run"`, `"trial"`, `"register"`, `"champion"`, `"full_only"` (`watchlist`, `research_note`, `excluded_symbol`, `drift_feature_reference`), `"cache"`, `"local"`, `"personal"` (préfixes `wealth_`, `fund_`, et `simulation`) ; `None` si non classée.

- [ ] Test `test_every_table_of_the_schema_is_classified` : sur une base neuve, `[t for t in tables if table_class(t) is None] == []`, et toute table avec une clé étrangère vers `run` ou `trial` est de classe `run`, `trial`, `core`, `champion`, `cache` ou `personal` (jamais `local`).
- [ ] Test `test_brier_logloss_and_placebo_results_follow_their_run` : deux bases, un run distant avec une ligne dans chacune des trois tables ; après `merge_databases`, les trois lignes sont là.
- [ ] Les voir échouer, écrire le code, les voir passer, puis `tests/sync` en entier.
- [ ] Commit `fix(partage): trois tables de résultats suivent leur run, toute table est classée`.

### Tâche 2 : choisir et construire un paquet

**Fichiers :** créer `patrick/patrick/sync/packets.py`, `patrick/tests/sync/test_sync_packets.py` ; modifier `patrick/patrick/sync/core.py` (extraire, sans changer le comportement).

**Utilise :** les listes de la tâche 1.

**Produit :**
- dans `core.py`, extraits de `_export_research_copy` et de `push` : `_export_connection(src, work)` (gestionnaire de contexte : base neuve, source attachée en lecture seule sous `src`, transaction ouverte, validée à la sortie), `_copy_table(conn, name, where="") -> int`, `_collect_models_by_content(copy, roots) -> (fichiers, index, manquants)`, `_check_username(copy) -> None` (retouche les messages d'erreur, puis lève `SyncError`).
- dans `packets.py` :
  - `@dataclass Shared: runs: set[str]; jobs: set[str]; champions: set[tuple]; marks: dict[str, list]; last_at: str | None; last_number: int`
  - `select(conn, schema: str, shared: Shared, limit: int = MAX_RUNS) -> Selection` avec `Selection(runs: list[str], jobs: list[str], champions: list[dict], registers: dict[str, int])` (`registers` : table → plus grande clé déjà partie, 0 = tout) et `Selection.empty`
  - `build(db_path: str, work: Path, shared: Shared, *, models_roots, skip=frozenset()) -> Packet | None`, `Packet(selection, meta: dict, files: list[tuple[Path, str]])`
- constantes : `MAX_RUNS = 50`, `REGISTERS_ALONE_HOURS = 24`, `NO_JOB_MARGIN_HOURS = 1`.

Règles de `select` :
- run : `done` ou `failed`, `job` ni `queued` ni `running` (sans `job` : fini depuis une heure), absent de `shared.runs`, du plus ancien au plus récent ;
- `job` : celui des runs choisis, plus les `job` finis absents de `shared.jobs` dont aucun run ne reste à envoyer (50 au plus) ;
- champion : (cible, horizon, run, date) absent de `shared.champions`, et run déjà publié ou dans ce lot ;
- registre : clé au-delà du repère ; si la ligne du repère n'existe plus ou a un autre témoin, tout repart ; pour le journal, seulement `imported_from IS NULL` ;
- registres seuls : un lot par 24 h au plus.

- [ ] Tests, une base locale remplie par `_seed` :
  - `test_a_packet_holds_the_run_and_everything_attached_to_it` : mêmes lignes que la source pour chaque table des classes `run` et `trial`, aucune ligne dans les classes `personal`, `cache`, `local`, `PRAGMA foreign_key_check` vide ;
  - `test_a_run_waits_for_the_end_of_its_job` : `job` `running` → pas choisi ; `done` → choisi ;
  - `test_a_run_without_a_job_waits_one_hour` ;
  - `test_a_finished_job_without_a_run_travels_alone` ;
  - `test_published_runs_are_left_out_and_a_batch_holds_at_most_fifty` : 120 runs → 50, 50, 20 ;
  - `test_a_champion_promoted_after_its_run_left_is_announced_once` ;
  - `test_registers_resume_after_the_mark_and_restart_when_the_base_was_replaced` ;
  - `test_the_journal_of_the_other_pc_is_not_sent_back` ;
  - `test_a_model_is_renamed_by_content_and_no_local_path_leaves` ;
  - `test_a_username_in_a_config_is_refused`.
- [ ] Les voir échouer, écrire le code, les voir passer, puis `tests/sync` en entier (la publication complète ne change pas).
- [ ] Commit `feat(partage): paquet de runs terminés`.

### Tâche 3 : publier, et lire ce qui l'est déjà

**Fichiers :** modifier `packets.py`, `patrick/patrick/sync/tree.py` (extraire `copy_missing` de `publish`), `core.py` (`auto`, `forget_exchange`) ; tests `test_sync_packets.py`.

**Produit :**
- `tree.copy_missing(folder, immutable, *, free_bytes, floor, low_space) -> tuple[dict, int, int]` (arborescence, fichiers écrits, octets écrits), utilisée aussi par `publish`.
- `packets.read_shared(folder: str) -> Shared` : photo complète (runs, `job`, champions de `db/patrick.db`, lue une fois par empreinte du manifeste) et `.json` de tous les PC. Copie locale dans `sync_packets_cache.json`, à côté des réglages, oubliée quand le dossier change.
- `packets.send(folder, db_path, out, *, store_root=None, models_roots=None) -> None` : ne lève jamais ; verrou `interprocess_lock.file_lock` ; une ligne dans `out["actions"]` ou `out["skipped"]`.
- `packets.enabled() -> bool`, `core.KEY_SYNC_PACKETS = "sync_packets"`.

Format du `.json` : `format` (1), `pc`, `number`, `created_at`, `schema_version`, `sha256`, `size`, `runs`, `jobs`, `champions` (`target`, `horizon`, `run_id`, `promoted_at`, `reason`, `holdout_f1_dir`), `marks`, `rows`, `models` (`included`, `missing`), `store` (`files`, `missing`), `store_index` (chemins relatifs, comme `store/_index.json`), `tree` (fichier → taille, comme le manifeste).

Un lot refusé pour un nom d'utilisateur est coupé en deux jusqu'à isoler le run fautif : les autres partent, le fautif est nommé dans `skipped`. Le 31/10, deux lignes avaient bloqué toute publication.

- [ ] Tests :
  - `test_auto_sends_finished_runs_while_a_training_is_running` ;
  - `test_nothing_is_sent_when_the_setting_is_off` ;
  - `test_a_second_pass_sends_nothing` ;
  - `test_runs_of_the_full_publication_and_of_the_other_pc_are_not_sent_again` ;
  - `test_a_send_cut_before_the_json_starts_again_under_the_next_number` ;
  - `test_an_unreadable_packet_of_another_pc_is_ignored_but_ours_postpones_the_send` ;
  - `test_only_the_price_file_cited_by_the_run_is_copied` ;
  - `test_a_nearly_full_share_stops_the_send_but_not_the_funds` ;
  - `test_two_passes_at_once_do_not_write_the_same_packet` ;
  - `test_one_faulty_run_does_not_block_the_others` ;
  - `test_a_packet_merges_into_the_other_pc` : `merge_databases` sur le paquet décompressé donne les mêmes prédictions et métriques, avec des numéros d'essai qui se chevauchent.
- [ ] Les voir échouer, écrire le code, les voir passer, puis `tests/sync`.
- [ ] Commit `feat(partage): les runs terminés partent chaque heure sur le Drive`.

### Tâche 4 : réglage, état, mode d'emploi

**Fichiers :** modifier `patrick/patrick/cli.py` (`setup`, `status`), `packets.py` (`status`), `docs/ops/partage-entre-pc.md`, la conception ; test `patrick/tests/sync/test_sync_cli.py`.

**Produit :** `packets.status(folder, db_path) -> dict` : `enabled`, `pending_runs`, `last_number`, `last_at`. `sync setup --packets/--no-packets` (défaut : inchangé).

- [ ] Test `test_setup_turns_the_packets_on_and_status_counts_the_waiting_runs`.
- [ ] Code, documentation, commit `feat(partage): réglage et état de l'envoi au fil de l'eau`.

### Tâche 5 : essai sur les vraies données

- [ ] Construire tous les paquets en attente depuis la vraie base (lecture seule) vers un dossier temporaire de `C:`, sans modèles ni cours. Relever nombre de lots, taille, durée, refus.
- [ ] Contrôler : union des runs = runs en attente, mêmes totaux de prédictions par run que la source, aucune fuite de nom.
- [ ] Un lot complet avec ses modèles et ses cours. Supprimer le dossier temporaire.
- [ ] Reporter les chiffres dans la conception, lancer la suite de tests, ouvrir la PR.
