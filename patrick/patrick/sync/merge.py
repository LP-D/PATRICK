"""Fusion de deux bases `patrick.db` (celle de ce PC et celle d'un partage).

Deux PC qui lancent des runs chacun de leur côté produisent des bases
disjointes : un simple « remplacer par le partage » perdrait les runs locaux,
un « publier » perdrait ceux du partage. Ici on prend l'UNION de la recherche.

Identité d'un run : son `run_id` (texte, dérivé de la configuration), identique
sur les deux PC. Les identifiants entiers (`trial.trial_id`) sont des clés de
substitution propres à chaque base : les essais d'un run importé reçoivent
`trial_id + décalage` (décalage = plus grand `trial_id` déjà présent), et toutes
les tables qui y renvoient (`fold_metric`, `holdout_diagnostic`, `prediction`,
`champion`, `model_archive`) sont décalées de la même valeur.

Règles :
- un run déjà présent localement n'est jamais modifié ni complété (les
  prédictions « live » restent donc sur le PC qui les a produites);
- un run écarté ici (élagué, ou champion détrôné : `discarded_here`) n'est jamais réimporté, ni remis en titre;
- `champion` : le plus récent (`promoted_at`) gagne pour une même (cible, horizon);
- `trial_registry` (compteur d'essais du DSR) : union dédoublonnée;
- `holdout_access` (lectures du holdout terminal) : union dédoublonnée;
- `watchlist` (listes de suivi) : par nom ; une liste déjà présente localement n'est pas modifiée;
- `research_note` (carnet) : union dédoublonnée sur le contenu (date de création, type, titre, texte, étiquettes, cible, horizon, run); une note modifiée sur
  un PC après avoir été copiée garde sa version locale;
- `prediction_journal` : chaque PC garde sa chaîne d'empreintes; les lignes de l'autre sont recopiées telles quelles et marquées `imported_from` (migration 0050,
  `tracking/journal.py::verify` les vérifie une à une);
- caches (`shap_selection_cache`, `vol_model_cache`) : union par clé;
- patrimoine (`wealth_*`) : jamais fusionné ici. Il voyage dans un petit fichier par PC et se fusionne ligne par ligne,
  sans PC de référence (`patrick.wealth.share`, 2026-11-27). `adopt_personal_tables` ne sert plus qu'au passage : tant
  qu'un PC n'est pas passé à la fusion, il adopte le patrimoine que l'ancien PC de RÉFÉRENCE ajoute à la base de recherche.
  `simulation` et l'état d'exécution (`worker_heartbeat`; jobs importés mis en erreur) restent locaux.
- les fonds (`fund_*`) ne passent PAS par ici : chaque PC publie les siens dans un petit fichier à lui
  et fusionne ceux des autres, stratégie par stratégie (`patrick.fund.share`). Ils ne sont donc jamais
  remplacés par ceux d'un autre PC.
"""
from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager

# Ce que devient CHAQUE table du schéma quand deux PC échangent leur recherche. Une seule liste, lue par la fusion et par l'envoi au fil
# de l'eau (`sync.packets`) ; `tests/sync/test_sync_merge.py` refuse une table non classée. Trois tables ajoutées au schéma après la
# fusion (`dm_brier_result`, `dm_logloss_result`, `run_placebo`) n'y avaient pas été inscrites : leurs lignes ne voyageaient pas (12/12/2026).
CORE = ("snapshot", "data_quality_issue", "job", "run", "trial")
# Rattachées à un run par `run_id`, clé primaire naturelle : INSERT OR IGNORE.
RUN_KEYED = ("baseline_metric", "dm_result", "dm_brier_result", "dm_logloss_result", "feature_stability", "run_feature_stability",
             "run_placebo", "screening_decision", "run_tag")
# Rattachées à un run par `run_id`, clé auto-incrémentée propre à chaque base (laissée à la base d'arrivée).
RUN_SERIAL = {"run_phase_timing": "phase_timing_id", "model_archive": "archive_id"}
# Rattachées à un essai (`trial_id`), décalé comme `trial`.
TRIAL_KEYED = ("fold_metric", "holdout_diagnostic", "prediction")
# Registres qui ne font que s'allonger : table -> (clé auto-incrémentée, colonne qui témoigne que la ligne est bien la même).
REGISTERS = {"trial_registry": ("registry_id", "recorded_at"), "holdout_access": ("access_id", "accessed_at"),
             "prediction_journal": ("journal_id", "entry_hash")}
# Sans marque d'origine : une ligne reçue ne se reconnaît qu'à son contenu. Le journal, lui, a l'empreinte de chaque ligne.
DEDUPED_REGISTERS = ("trial_registry", "holdout_access")
CACHES = ("vol_model_cache", "shap_selection_cache", "shap_explanation_cache")
# Voyagent par la publication complète seulement (ni run, ni registre).
FULL_ONLY = ("watchlist", "research_note", "excluded_symbol", "drift_feature_reference")
# Restent sur le PC qui les a produites : état d'exécution, suivi en direct, données retéléchargeables, vues recalculées.
LOCAL = ("schema_version", "worker_heartbeat", "machine_idle", "job_phase_timing", "job_dependency", "relaunch_log", "duel_outcome", "shadow_challenger",
         "live_failure", "live_computed", "rl_live_position", "drift_psi_history", "drift_break", "pooled_signal", "asset_last_value", "chart_note",
         "econ_release", "earn_alias", "earn_batch", "earn_batch_item", "earn_calendar", "earn_instrument", "earn_result", "earn_snapshot",
         "earn_state", "earn_study_cache", "news_item", "news_body", "news_link", "news_score", "phase9_journal", "phase9_snapshot",
         "sync_received", "sync_champion_pending")
# Données personnelles : jamais dans la recherche partagée (fonds et patrimoine ont leur propre fichier par PC).
PERSONAL_PREFIXES = ("wealth_", "fund_")
PERSONAL_EXACT = ("simulation", "user_decision", "user_decision_review")
# Union par clé primaire naturelle, sans lien avec un run.
_BY_KEY = ("snapshot", "excluded_symbol", "drift_feature_reference", "shap_selection_cache", "vol_model_cache")


def table_class(name: str) -> str | None:
    """Classe d'une table : `core`, `run`, `trial`, `register`, `champion`, `full_only`, `cache`, `local`, `personal` ; None si personne
    n'a encore dit ce qu'elle devient entre deux PC."""
    if name.startswith(PERSONAL_PREFIXES) or name in PERSONAL_EXACT:
        return "personal"
    if name == "champion":
        return "champion"
    for label, tables in (("core", CORE), ("run", (*RUN_KEYED, *RUN_SERIAL)), ("trial", TRIAL_KEYED), ("register", REGISTERS),
                          ("full_only", FULL_ONLY), ("cache", CACHES), ("local", LOCAL)):
        if name in tables:
            return label
    return None


# Patrimoine de l'ancien partage (jusqu'au passage à la fusion, voir `patrick.wealth.share`) : un PC « référence » le
# publiait, les autres le REMPLAÇAIENT par celui du partage (`adopt_personal_tables`). Parents avant enfants. `simulation` en est exclue : elle renvoie à des
# `trial_id` propres à chaque base. Les fonds n'en font plus partie (14/10/2026 : l'adoption effaçait les
# portefeuilles créés sur un PC qui n'est pas la référence) : ils se fusionnent, voir `patrick.fund.share`.
ADOPTED_PERSONAL_TABLES = ("wealth_account", "wealth_movement")


class MergeError(RuntimeError):
    """Les deux bases ne sont pas fusionnables (schémas différents...)."""


def adopt_personal_tables(dst_path: str, src_path: str) -> dict[str, int]:
    """Remplace dans `dst_path` le patrimoine par celui de `src_path` (le PC de référence).
    Une transaction : en cas d'erreur, rien n'est écrit. Renvoie le nombre de lignes par table."""
    conn = sqlite3.connect(dst_path, isolation_level=None)
    try:
        conn.execute("PRAGMA foreign_keys = OFF")          # ordre de recopie libre, contrôlé à la fin
        conn.execute("ATTACH DATABASE ? AS src", (src_path,))
        for table in ADOPTED_PERSONAL_TABLES:
            _shared_columns(conn, table)
        counts: dict[str, int] = {}
        conn.execute("BEGIN")
        try:
            for table in reversed(ADOPTED_PERSONAL_TABLES):
                conn.execute(f'DELETE FROM main."{table}"')
            for table in ADOPTED_PERSONAL_TABLES:
                counts[table] = _insert(conn, table)
            orphans = conn.execute("PRAGMA foreign_key_check").fetchall()
            if orphans:
                raise MergeError(f"Patrimoine du partage incohérent ({len(orphans)} clé(s) orpheline(s)).")
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        return counts
    finally:
        conn.close()


def _columns(conn: sqlite3.Connection, schema: str, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f'PRAGMA {schema}.table_info("{table}")')]


def _shared_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    main, src = _columns(conn, "main", table), set(_columns(conn, "src", table))
    missing = [c for c in main if c not in src]
    if missing:
        raise MergeError(f"Schémas différents : {table} n'a pas {', '.join(missing)} dans le partage "
                         "(mets le code à jour sur les deux PC).")
    return main


def _insert(conn: sqlite3.Connection, table: str, *, where: str = "", off: int = 0,
            or_ignore: bool = False, skip: tuple[str, ...] = (), override: dict[str, str] | None = None) -> int:
    """`INSERT INTO main.<table> SELECT ... FROM src.<table> AS s WHERE <where>`; renvoie le nombre
    de lignes ajoutées. `trial_id` est décalé de `off`; `skip` : colonnes laissées à la base
    (clés auto-incrémentées); `override` : expression SQL de remplacement par colonne."""
    cols = [c for c in _shared_columns(conn, table) if c not in skip]
    override = override or {}
    exprs = []
    for c in cols:
        if c in override:
            exprs.append(override[c])
        elif c == "trial_id" and off:
            exprs.append(f"s.trial_id + {int(off)}")
        else:
            exprs.append(f's."{c}"')
    verb = "INSERT OR IGNORE" if or_ignore else "INSERT"
    before = conn.total_changes
    conn.execute(f'{verb} INTO main."{table}" ({", ".join(chr(34) + c + chr(34) for c in cols)}) '
                 f'SELECT {", ".join(exprs)} FROM src."{table}" AS s {where}')
    return conn.total_changes - before


# Runs écartés ici : élagués par `champions.prune_run` (champion détrôné, challenger battu, run supprimé de l'historique), qui efface la ligne
# `run` mais garde la fiche `model_archive` (`pruned = 1`), et champions détrônés ici (`replaced_champion`, élagués dans la foulée). Sans
# cette liste, l'union croyait nouveau un run élagué : il revenait avec ses lignes et son modèle et, encore en titre sur l'autre PC avec une
# date plus récente (`champions.promote` la rafraîchit quand un titulaire regagne un duel), il reprenait son titre. Quatre cellules le
# 18/12/2026 (HDFCBANK.NS h20 et h30, ^BSESN h1, TCS.NS h3), après le remplacement sans duel des champions d'avant l'alignement (ADR 0043).
_DISCARDED = "SELECT run_id FROM main.model_archive WHERE pruned = 1 OR role = 'replaced_champion'"


def discarded_here(conn: sqlite3.Connection) -> set[str]:
    """Runs écartés ici (`_DISCARDED`) : la fusion ne les reprend pas, et un lot qui les cite n'attend pas leur retour."""
    return {r for (r,) in conn.execute(_DISCARDED)}


def _trial_offset(conn: sqlite3.Connection) -> int:
    top = conn.execute("SELECT COALESCE(MAX(trial_id), 0) FROM main.trial").fetchone()[0]
    seq = conn.execute("SELECT COALESCE((SELECT seq FROM main.sqlite_sequence WHERE name = 'trial'), 0)").fetchone()[0]
    return max(top, seq)


def _temp_tables(conn: sqlite3.Connection) -> None:
    """Runs à importer, leurs essais (numéros de `src`) et instantanés absents d'ici : ce que lisent les `_insert_*` et `_merge_champions`."""
    conn.execute("CREATE TEMP TABLE _new_runs (run_id TEXT PRIMARY KEY)")
    conn.execute("CREATE TEMP TABLE _new_snapshots (snapshot_id TEXT PRIMARY KEY)")
    conn.execute("CREATE TEMP TABLE _new_trials (trial_id INTEGER PRIMARY KEY)")


def _insert_context(conn: sqlite3.Connection, added: dict) -> None:
    """Ce dont les runs dépendent : instantanés absents d'ici avec leurs défauts de données, et travaux."""
    conn.execute("INSERT INTO temp._new_snapshots SELECT snapshot_id FROM src.snapshot "
                 "WHERE snapshot_id NOT IN (SELECT snapshot_id FROM main.snapshot)")
    added["snapshot"] = _insert(conn, "snapshot", or_ignore=True)
    added["data_quality_issue"] = _insert(conn, "data_quality_issue", skip=("id",),
                                          where="WHERE s.snapshot_id IN (SELECT snapshot_id FROM temp._new_snapshots)")
    added["job"] = _insert(
        conn, "job", or_ignore=True,
        override={"status": "CASE WHEN s.status IN ('queued', 'running') THEN 'error' ELSE s.status END",
                  "error": "CASE WHEN s.status IN ('queued', 'running') "
                           "THEN COALESCE(s.error, 'Interrompu : importé par patrick sync') ELSE s.error END",
                  "worker_pid": "NULL"})


def _insert_runs(conn: sqlite3.Connection, added: dict, *, artifacts: bool = False) -> int:
    """Importe les runs de `temp._new_runs` et tout ce qui en dépend ; remplit `temp._new_trials`. Rend le décalage des numéros d'essai, à relire
    dans CHAQUE transaction : un entraînement peut en avoir créé depuis la précédente. `artifacts` : le chemin des modèles vient de
    `temp._artifacts` (essai de `src` -> chemin sur ce PC)."""
    in_new_runs = "WHERE s.run_id IN (SELECT run_id FROM temp._new_runs)"
    by_new_trial = "WHERE s.trial_id IN (SELECT trial_id FROM temp._new_trials)"
    path = {"artifact_path": "(SELECT a.path FROM temp._artifacts a WHERE a.trial_id = s.trial_id)"} if artifacts else None

    def add(table: str, **kw) -> None:
        added[table] = added.get(table, 0) + _insert(conn, table, **kw)

    add("run", where=in_new_runs)
    off = _trial_offset(conn)
    conn.execute("DELETE FROM temp._new_trials")
    conn.execute(f"INSERT INTO temp._new_trials SELECT s.trial_id FROM src.trial s {in_new_runs}")
    add("trial", off=off, where=in_new_runs, override=path)
    for table in TRIAL_KEYED:
        add(table, off=off, where=by_new_trial)
    for table in RUN_KEYED:
        add(table, or_ignore=True, where=in_new_runs)
    for table, serial in RUN_SERIAL.items():                # `off` ne touche que les colonnes `trial_id`
        add(table, skip=(serial,), off=off, where=in_new_runs)
    return off


def _absent_here(conn: sqlite3.Connection, table: str) -> str:
    """Condition « cette ligne de `src` (alias `s`) n'est pas ici », sur tout son contenu sauf son numéro."""
    cols = [c for c in _shared_columns(conn, table) if c != REGISTERS[table][0]]
    same = " AND ".join(f'm."{c}" IS s."{c}"' for c in cols)
    return f"NOT EXISTS (SELECT 1 FROM main.{table} m WHERE {same})"


def _insert_journal(conn: sqlite3.Connection, where: str = "") -> int:
    """Journal de prédictions : chaque PC garde SA chaîne ; les lignes de l'autre sont recopiées telles quelles (empreintes et trial_id compris,
    ils sont hachés), dans l'ordre de leur chaîne, marquées `imported_from` (migration 0050). Une ligne déjà présente (même `entry_hash`) est
    ignorée."""
    return _insert(conn, "prediction_journal", or_ignore=True, skip=("journal_id",), where=f"{where} ORDER BY s.journal_id",
                   override={"imported_from": "COALESCE(s.imported_from, 'import')"})


_CACHE = "PRAGMA cache_size = -65536"      # 64 Mo, comme `tracking.db.connect` : trois fois plus vite qu'avec les 2 Mo d'office


def merge_databases(dst_path: str, src_path: str, *, fast: bool = False) -> dict:
    """Fusionne la recherche de `src_path` dans `dst_path` (modifiée en place, en UNE transaction :
    en cas d'erreur, rien n'est écrit). Les deux bases doivent être migrées à la même version.
    `fast` : ni fsync ni journal, réservé à une COPIE de travail jetable (un échec ou une coupure en
    cours de route l'abîme : on la jette, jamais la base d'origine).

    Renvoie : `new_runs` (nombre) et `new_run_ids` (liste), `local_only_runs` (runs de `dst` absents de `src`), `discarded_runs` (runs de
    `src` écartés ici, laissés de côté : `discarded_here`), `trial_offset`, `new_trial_ids` (identifiants d'essai côté `src` des runs
    importés) et le détail des lignes ajoutées."""
    conn = sqlite3.connect(dst_path, isolation_level=None, timeout=120)
    try:
        if fast:
            # Ni fsync ni journal : une fusion de plusieurs Go écrit ~10x plus vite, et en cas d'échec
            # l'appelant jette la copie de travail.
            conn.execute("PRAGMA journal_mode = DELETE")
            conn.execute("PRAGMA synchronous = OFF")
            conn.execute("PRAGMA journal_mode = OFF")
        conn.execute(_CACHE)
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("ATTACH DATABASE ? AS src", (src_path,))
        for table in ("run", "trial", "prediction"):
            _shared_columns(conn, table)

        dst_runs = {r[0] for r in conn.execute("SELECT run_id FROM main.run")}
        src_runs = {r[0] for r in conn.execute("SELECT run_id FROM src.run")}
        discarded = (src_runs - dst_runs) & discarded_here(conn)
        new_runs = sorted(src_runs - dst_runs - discarded)
        report: dict = {"new_runs": len(new_runs), "new_run_ids": new_runs, "local_only_runs": len(dst_runs - src_runs),
                        "discarded_runs": len(discarded), "trial_offset": 0, "new_trial_ids": [], "added": {}}

        _temp_tables(conn)
        conn.executemany("INSERT INTO temp._new_runs VALUES (?)", [(r,) for r in new_runs])
        added = report["added"]

        conn.execute("BEGIN")
        try:
            # Ordre = dépendances (clés étrangères) : snapshot, job, run, trial, puis tout le reste.
            _insert_context(conn, added)
            off = _insert_runs(conn, added)
            report["trial_offset"] = off
            report["new_trial_ids"] = [t for (t,) in conn.execute("SELECT trial_id FROM temp._new_trials ORDER BY trial_id")]
            # Registre des essais (DSR) et registre d'accès au holdout : union dédoublonnée sur tout le contenu.
            for table in DEDUPED_REGISTERS:
                added[table] = _insert(conn, table, skip=(REGISTERS[table][0],), where=f"WHERE {_absent_here(conn, table)}")

            added["champion"] = _merge_champions(conn, off)

            # Listes de suivi : par nom (insensible à la casse, comme leur contrainte d'unicité) ; une liste déjà présente n'est jamais modifiée.
            added["watchlist"] = _insert(
                conn, "watchlist", skip=("watchlist_id",),
                where="WHERE NOT EXISTS (SELECT 1 FROM main.watchlist m WHERE m.name = s.name)")
            added["prediction_journal"] = _insert_journal(conn)
            # Carnet de recherche : pas de clé naturelle, union dédoublonnée sur le contenu (sans l'identifiant propre à chaque base).
            note = [c for c in _shared_columns(conn, "research_note") if c not in ("note_id", "updated_at", "revisions", "status")]
            same = " AND ".join(f'm."{c}" IS s."{c}"' for c in note)
            added["research_note"] = _insert(
                conn, "research_note", skip=("note_id",),
                where=f"WHERE NOT EXISTS (SELECT 1 FROM main.research_note m WHERE {same})")

            for table in _BY_KEY:
                if table != "snapshot":
                    added[table] = _insert(conn, table, or_ignore=True)
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise

        orphans = conn.execute("PRAGMA foreign_key_check").fetchall()
        if orphans:
            raise MergeError(f"Fusion incohérente ({len(orphans)} clé(s) étrangère(s) orpheline(s), "
                             f"ex. {orphans[0]}) : abandonnée.")
        return report
    finally:
        conn.close()


def _merge_champions(conn: sqlite3.Connection, off: int) -> int:
    """Le champion le plus récent gagne pour une même (cible, horizon). Seuls les champions dont le
    run est importé sont repris : leur `trial_id` est connu (décalé), alors que celui d'un run déjà
    présent localement n'a pas de correspondance sûre entre les deux bases. Un run écarté ici n'est
    pas importé (`discarded_here`) : il ne reprend donc jamais son titre par ce chemin.

    Les fichiers de modèle sont copiés APRÈS cette transaction : un champion qui remplacerait celui d'ici est donc d'abord mis de côté
    (`sync_champion_pending`), et l'appelant le couronne une fois les modèles copiés (`apply_pending_champions`), si le sien est arrivé."""
    from patrick.tracking.champion_retire import macro_run

    # Une cible macro retirée (`tracking/champion_retire.py`) ne reprend pas son titre depuis l'autre PC.
    no_macro = f"AND NOT EXISTS (SELECT 1 FROM src.run r WHERE r.run_id = s.run_id AND {macro_run('r')})"
    cols = _shared_columns(conn, "champion")
    exprs = [f"s.trial_id + {off}" if c == "trial_id" else f's."{c}"' for c in cols]
    conn.execute(
        "INSERT OR REPLACE INTO main.sync_champion_pending (target, horizon, run_id, promoted_at, reason, holdout_f1_dir) "
        "SELECT s.target, s.horizon, s.run_id, s.promoted_at, s.reason, s.holdout_f1_dir FROM src.champion s "
        "JOIN src.trial t ON t.trial_id = s.trial_id AND t.artifact_path IS NOT NULL "
        "JOIN main.champion m ON m.target = s.target AND m.horizon = s.horizon AND m.promoted_at < s.promoted_at "
        f"WHERE s.run_id IN (SELECT run_id FROM temp._new_runs) {no_macro}")
    before = conn.total_changes
    conn.execute(
        f'INSERT OR REPLACE INTO main.champion ({", ".join(chr(34) + c + chr(34) for c in cols)}) '
        f'SELECT {", ".join(exprs)} FROM src.champion AS s '
        f"WHERE s.run_id IN (SELECT run_id FROM temp._new_runs) {no_macro} AND NOT EXISTS ("
        "SELECT 1 FROM main.champion m WHERE m.target = s.target AND m.horizon = s.horizon "
        "AND m.promoted_at >= s.promoted_at) AND NOT EXISTS ("
        "SELECT 1 FROM main.sync_champion_pending p WHERE p.target = s.target AND p.horizon = s.horizon AND p.run_id = s.run_id)")
    return conn.total_changes - before


def _can_take_the_title(artifact_path: str | None) -> bool:
    """Un champion d'un autre PC peut-il remplacer celui d'ici ? Pas tant que son modèle n'est pas ici : il ne saurait pas prédire, et celui
    qu'il remplace, si. Les 18 et 19/12/2026, 148 champions d'ici ont perdu leur titre ainsi. Un essai qui n'a jamais eu de fichier n'attend rien."""
    from patrick.tracking import usage

    return not artifact_path or usage.find_model(artifact_path) is not None


# --------------------------------------------------------------------------
# Lot d'un autre PC (`sync.reception`)
# --------------------------------------------------------------------------

# Un lot est rangé en plusieurs petites transactions : PATRICK peut être ouvert, un entraînement ou les prédictions peuvent écrire, et chacun
# n'attend une écriture que 30 s (`tracking.db.connect`). Un run a en général 8 000 prédictions, mais jusqu'à un million en validation croisée
# à chemins multiples : cinq runs d'un seul tenant ont gardé la base 37 s (14/12/2026).
RUNS_PER_TRANSACTION = 5
PREDICTIONS_PER_TRANSACTION = 50_000     # un run plus gros passe seul : environ 15 s pour un million de prédictions
REGISTER_ROWS_PER_TRANSACTION = 5_000
PAUSE_S = 0.15                           # entre deux transactions : un programme qui attend la base réessaie toutes les 0,1 s au plus


@contextmanager
def _write(conn: sqlite3.Connection) -> Iterator[None]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    time.sleep(PAUSE_S)


def _run_batches(conn: sqlite3.Connection, run_ids: list[str]) -> Iterator[list[str]]:
    """Paquets de runs à écrire d'un seul tenant, dans l'ordre."""
    sizes = dict(conn.execute("SELECT t.run_id, COUNT(*) FROM src.trial t JOIN src.prediction p USING (trial_id) GROUP BY t.run_id"))
    batch, rows = [], 0
    for run_id in run_ids:
        n = sizes.get(run_id, 0)
        if batch and (len(batch) == RUNS_PER_TRANSACTION or rows + n > PREDICTIONS_PER_TRANSACTION):
            yield batch
            batch, rows = [], 0
        batch.append(run_id)
        rows += n
    if batch:
        yield batch


def _chunks(items: list, size: int) -> Iterator[list]:
    return (items[i:i + size] for i in range(0, len(items), size))


def merge_packet(dst_path: str, src_path: str, *, receipt: dict, champions: Iterable[dict], artifacts: dict[int, str]) -> dict:
    """Range dans `dst_path` le lot `src_path` d'un autre PC (base au schéma d'ici, liens internes déjà contrôlés). Un run arrive entier ou pas du
    tout ; un lot coupé en route se reprend en rappelant cette fonction : ce qui est déjà là est reconnu. Un run écarté ici (`discarded_here`)
    est laissé de côté. Le reçu (`receipt` : pc, number,
    sha256, created_at) n'est écrit qu'à la fin, dans la même transaction que les champions.
    `artifacts` : essai du lot -> chemin du modèle sur ce PC, déjà copié : un run visible a toujours son modèle.

    Renvoie `new_run_ids`, `champions` (nombre appliqué), `replaced` (champions d'ici remplacés) et les lignes ajoutées par table (`added`)."""
    conn = sqlite3.connect(dst_path, isolation_level=None, timeout=120)
    try:
        conn.execute("PRAGMA foreign_keys = ON")            # chaque ligne est contrôlée à son insertion : pas de relecture de toute la base
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute(_CACHE)
        conn.execute("ATTACH DATABASE ? AS src", (src_path,))
        for table in (*CORE, *TRIAL_KEYED, *RUN_KEYED, *RUN_SERIAL, *REGISTERS):
            _shared_columns(conn, table)
        _temp_tables(conn)
        conn.execute("CREATE TEMP TABLE _artifacts (trial_id INTEGER PRIMARY KEY, path TEXT NOT NULL)")
        conn.executemany("INSERT INTO temp._artifacts VALUES (?, ?)", artifacts.items())
        new_runs = [r for (r,) in conn.execute("SELECT run_id FROM src.run WHERE run_id NOT IN (SELECT run_id FROM main.run) "
                                               f"AND run_id NOT IN ({_DISCARDED}) ORDER BY rowid")]
        added: dict[str, int] = {}

        with _write(conn):
            _insert_context(conn, added)
        for batch in _run_batches(conn, new_runs):
            with _write(conn):
                conn.execute("DELETE FROM temp._new_runs")
                conn.executemany("INSERT INTO temp._new_runs VALUES (?)", [(r,) for r in batch])
                _insert_runs(conn, added, artifacts=True)
        for table in REGISTERS:
            _add_register_rows(conn, table, added)
        return {"new_run_ids": new_runs, "added": added, **_close_packet(conn, receipt, champions, len(new_runs))}
    finally:
        conn.close()


def _close_packet(conn: sqlite3.Connection, receipt: dict, champions: Iterable[dict], runs: int) -> dict:
    """Fin d'un lot : ses champions et son reçu, ensemble."""
    with _write(conn):
        conn.executemany("INSERT OR REPLACE INTO main.sync_champion_pending (target, horizon, run_id, promoted_at, reason, holdout_f1_dir) "
                         "VALUES (:target, :horizon, :run_id, :promoted_at, :reason, :holdout_f1_dir)", champions)
        replaced, applied = _apply_pending(conn)
        conn.execute("INSERT INTO main.sync_received (pc, number, sha256, created_at, runs, champions) "
                     "VALUES (:pc, :number, :sha256, :created_at, :runs, :champions)", {**receipt, "runs": runs, "champions": applied})
    return {"champions": applied, "replaced": replaced}


def close_known_packet(dst_path: str, *, receipt: dict, champions: Iterable[dict], runs: list[str], jobs: list[str],
                       marks: dict[str, list]) -> dict | None:
    """Reçu d'un lot dont la base est illisible mais dont tout le contenu est déjà ici, arrivé par une fusion complète : ses runs, ses travaux
    et la dernière ligne de chacun de ses registres (`marks` : registre -> [clé là-bas, témoin]). Sinon `None`, et rien n'est écrit. Un run
    écarté ici (`discarded_here`) ne reviendra pas : il ne manque pas."""
    conn = sqlite3.connect(dst_path, isolation_level=None, timeout=120)
    try:
        discarded = discarded_here(conn)
        wanted = [("run", "run_id", r) for r in runs if r not in discarded] + [("job", "job_id", j) for j in jobs]
        wanted += [(table, REGISTERS[table][1], witness) for table, (_key, witness) in marks.items()]
        if not all(conn.execute(f"SELECT 1 FROM {table} WHERE {column} = ? LIMIT 1", (value,)).fetchone() for table, column, value in wanted):
            return None
        conn.execute("PRAGMA foreign_keys = ON")
        return {"new_run_ids": [], "added": {}, **_close_packet(conn, receipt, champions, 0)}
    finally:
        conn.close()


def _add_register_rows(conn: sqlite3.Connection, table: str, added: dict) -> None:
    """Lignes d'un registre, dans leur ordre. Pour un registre dédoublonné par contenu, la recherche des doublons (longue) se fait hors de
    toute écriture : seul un passage à la fois reçoit (verrou de `sync.reception`), les lignes écrites ici entre-temps sont d'autres lignes."""
    key = REGISTERS[table][0]
    where = f"WHERE {_absent_here(conn, table)}" if table in DEDUPED_REGISTERS else ""
    rows = [k for (k,) in conn.execute(f"SELECT s.{key} FROM src.{table} s {where} ORDER BY s.{key}")]
    added[table] = 0
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS _rows (k INTEGER PRIMARY KEY)")
    for batch in _chunks(rows, REGISTER_ROWS_PER_TRANSACTION):
        with _write(conn):
            conn.execute("DELETE FROM temp._rows")
            conn.executemany("INSERT INTO temp._rows VALUES (?)", [(k,) for k in batch])
            chosen = f"WHERE s.{key} IN (SELECT k FROM temp._rows)"
            added[table] += (_insert(conn, table, skip=(key,), where=f"{chosen} ORDER BY s.{key}") if table in DEDUPED_REGISTERS
                             else _insert_journal(conn, chosen))


def apply_pending_champions(dst_path: str) -> tuple[list[dict], int]:
    """Réessaie les champions mis de côté : leur run ou leur modèle a pu arriver depuis, par un autre lot, par la publication complète ou par
    `patrick champions restore-models`."""
    conn = sqlite3.connect(dst_path, isolation_level=None, timeout=120)
    try:
        if conn.execute("SELECT 1 FROM sync_champion_pending LIMIT 1").fetchone() is None:
            return [], 0
        conn.execute("PRAGMA foreign_keys = ON")
        with _write(conn):
            return _apply_pending(conn)
    finally:
        conn.close()


def _apply_pending(conn: sqlite3.Connection) -> tuple[list[dict], int]:
    """Le champion le plus récent gagne, avec sa date d'origine (une date neuve le ferait repartir vers le PC qui l'a annoncé). Son essai se
    retrouve par `is_best` : les numéros d'essai sont propres à chaque base. Celui dont le run n'est pas ici attend, de même que celui qui
    remplacerait le champion d'ici sans avoir son modèle sur ce PC (`_can_take_the_title`). Celui dont le run est
    écarté ici (`discarded_here`) est oublié : ce run ne reviendra pas, et ne reprend pas un titre perdu ici ; de même celui d'une cible
    macro, qui n'a plus de titre (`tracking/champion_retire.py`). Rend les champions d'ici
    remplacés et le nombre de champions appliqués."""
    from patrick.tracking import champions
    from patrick.tracking.champion_retire import macro_run
    from patrick.tracking.db import SHADOW_ERROR

    keys = ("target", "horizon", "run_id", "promoted_at", "reason", "holdout_f1_dir")
    replaced, applied = [], 0
    discarded = discarded_here(conn)
    for row in conn.execute(f"SELECT {', '.join(keys)} FROM main.sync_champion_pending ORDER BY promoted_at").fetchall():
        target, horizon, run_id, promoted_at, reason, f1 = row
        cell = (target, horizon)
        here = conn.execute("SELECT run_id, trial_id, promoted_at, reason, holdout_f1_dir FROM main.champion "
                            "WHERE target = ? AND horizon = ?", cell).fetchone()
        macro = conn.execute(f"SELECT 1 FROM main.run r WHERE r.run_id = ? AND {macro_run('r')}", (run_id,)).fetchone()
        if run_id not in discarded and not macro and (here is None or here[2] < promoted_at):
            trial = conn.execute("SELECT trial_id, artifact_path FROM main.trial WHERE run_id = ? AND is_best = 1 "
                                 "ORDER BY trial_id DESC LIMIT 1", (run_id,)).fetchone()
            if trial is None or (here is not None and here[0] != run_id and not _can_take_the_title(trial[1])):
                continue
            conn.execute("INSERT OR REPLACE INTO main.champion (target, horizon, run_id, trial_id, promoted_at, reason, holdout_f1_dir) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?)", (*cell, run_id, trial[0], promoted_at, reason, f1))
            # Une ombre promue là-bas cesse d'en être une ici, comme dans `champions.promote`.
            conn.execute("DELETE FROM main.shadow_challenger WHERE run_id = ?", (run_id,))
            conn.execute("UPDATE main.run SET status = 'done', error = NULL WHERE run_id = ? AND error = ?", (run_id, SHADOW_ERROR))
            if here is not None and here[0] != run_id:
                replaced.append(dict(zip(("target", "horizon", "run_id", "trial_id", "promoted_at", "reason", "holdout_f1_dir"),
                                         (*cell, *here), strict=True)))
                # La référence de dérive d'ici décrit l'ancien champion, et le lot n'a pas celle du nouveau : mieux vaut aucune qu'une fausse.
                if symbol := champions.target_symbol(conn, run_id):
                    conn.execute("DELETE FROM main.drift_feature_reference WHERE symbol = ? AND horizon = ?", (symbol, horizon))
            applied += 1
        conn.execute("DELETE FROM main.sync_champion_pending WHERE target = ? AND horizon = ? AND run_id = ?", (*cell, run_id))
    return replaced, applied
