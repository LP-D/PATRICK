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

# Ce que devient CHAQUE table du schéma quand deux PC échangent leur recherche. Une seule liste, lue par la fusion et par l'envoi au fil
# de l'eau (`sync.packets`) ; `tests/sync/test_sync_merge.py` refuse une table non classée. Trois tables ajoutées au schéma après la
# fusion (`dm_brier_result`, `dm_logloss_result`, `run_placebo`) n'y avaient pas été inscrites : leurs lignes ne voyageaient pas (12/12/2026).
CORE = ("snapshot", "data_quality_issue", "job", "run", "trial")
# Rattachées à un run par `run_id`, clé primaire naturelle : INSERT OR IGNORE.
RUN_KEYED = ("baseline_metric", "dm_result", "dm_brier_result", "dm_logloss_result", "feature_stability", "run_feature_stability",
             "run_placebo", "screening_decision")
# Rattachées à un run par `run_id`, clé auto-incrémentée propre à chaque base (laissée à la base d'arrivée).
RUN_SERIAL = {"run_phase_timing": "phase_timing_id", "model_archive": "archive_id"}
# Rattachées à un essai (`trial_id`), décalé comme `trial`.
TRIAL_KEYED = ("fold_metric", "holdout_diagnostic", "prediction")
# Registres qui ne font que s'allonger : table -> (clé auto-incrémentée, colonne qui témoigne que la ligne est bien la même).
REGISTERS = {"trial_registry": ("registry_id", "recorded_at"), "holdout_access": ("access_id", "accessed_at"),
             "prediction_journal": ("journal_id", "entry_hash")}
CACHES = ("vol_model_cache", "shap_selection_cache", "shap_explanation_cache")
# Voyagent par la publication complète seulement (ni run, ni registre).
FULL_ONLY = ("watchlist", "research_note", "excluded_symbol", "drift_feature_reference")
# Restent sur le PC qui les a produites : état d'exécution, suivi en direct, données retéléchargeables, vues recalculées.
LOCAL = ("schema_version", "worker_heartbeat", "machine_idle", "job_phase_timing", "relaunch_log", "duel_outcome", "shadow_challenger",
         "live_failure", "rl_live_position", "drift_psi_history", "drift_break", "pooled_signal", "asset_last_value", "chart_note",
         "econ_release", "earn_alias", "earn_batch", "earn_batch_item", "earn_calendar", "earn_instrument", "earn_result", "earn_snapshot",
         "earn_state", "earn_study_cache", "news_item", "news_body", "news_link", "news_score", "phase9_journal", "phase9_snapshot")
# Données personnelles : jamais dans la recherche partagée (fonds et patrimoine ont leur propre fichier par PC).
PERSONAL_PREFIXES = ("wealth_", "fund_")
PERSONAL_EXACT = ("simulation",)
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


def _trial_offset(conn: sqlite3.Connection) -> int:
    top = conn.execute("SELECT COALESCE(MAX(trial_id), 0) FROM main.trial").fetchone()[0]
    seq = conn.execute("SELECT COALESCE((SELECT seq FROM main.sqlite_sequence WHERE name = 'trial'), 0)").fetchone()[0]
    return max(top, seq)


def merge_databases(dst_path: str, src_path: str, *, fast: bool = False) -> dict:
    """Fusionne la recherche de `src_path` dans `dst_path` (modifiée en place, en UNE transaction :
    en cas d'erreur, rien n'est écrit). Les deux bases doivent être migrées à la même version.
    `fast` : ni fsync ni journal, réservé à une COPIE de travail jetable (un échec ou une coupure en
    cours de route l'abîme : on la jette, jamais la base d'origine).

    Renvoie : `new_runs` (nombre) et `new_run_ids` (liste), `local_only_runs` (runs de `dst` absents de `src`), `trial_offset`,
    `new_trial_ids` (identifiants d'essai côté `src` des runs importés) et le détail des lignes ajoutées."""
    conn = sqlite3.connect(dst_path, isolation_level=None, timeout=120)
    try:
        if fast:
            # Ni fsync ni journal : une fusion de plusieurs Go écrit ~10x plus vite, et en cas d'échec
            # l'appelant jette la copie de travail.
            conn.execute("PRAGMA journal_mode = DELETE")
            conn.execute("PRAGMA synchronous = OFF")
            conn.execute("PRAGMA journal_mode = OFF")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("ATTACH DATABASE ? AS src", (src_path,))
        for table in ("run", "trial", "prediction"):
            _shared_columns(conn, table)

        dst_runs = {r[0] for r in conn.execute("SELECT run_id FROM main.run")}
        src_runs = {r[0] for r in conn.execute("SELECT run_id FROM src.run")}
        new_runs = sorted(src_runs - dst_runs)
        report: dict = {"new_runs": len(new_runs), "new_run_ids": new_runs, "local_only_runs": len(dst_runs - src_runs),
                        "trial_offset": 0, "new_trial_ids": [], "added": {}}

        conn.execute("CREATE TEMP TABLE _new_runs (run_id TEXT PRIMARY KEY)")
        conn.executemany("INSERT INTO _new_runs VALUES (?)", [(r,) for r in new_runs])
        conn.execute("CREATE TEMP TABLE _new_snapshots (snapshot_id TEXT PRIMARY KEY)")
        conn.execute("INSERT INTO _new_snapshots SELECT snapshot_id FROM src.snapshot "
                     "WHERE snapshot_id NOT IN (SELECT snapshot_id FROM main.snapshot)")

        added = report["added"]
        in_new_runs = "WHERE s.run_id IN (SELECT run_id FROM temp._new_runs)"

        conn.execute("BEGIN")
        try:
            # Ordre = dépendances (clés étrangères) : snapshot, job, run, trial, puis tout le reste.
            added["snapshot"] = _insert(conn, "snapshot", or_ignore=True)
            added["data_quality_issue"] = _insert(
                conn, "data_quality_issue", skip=("id",),
                where="WHERE s.snapshot_id IN (SELECT snapshot_id FROM temp._new_snapshots)")
            added["job"] = _insert(
                conn, "job", or_ignore=True,
                override={"status": "CASE WHEN s.status IN ('queued', 'running') THEN 'error' ELSE s.status END",
                          "error": "CASE WHEN s.status IN ('queued', 'running') "
                                   "THEN COALESCE(s.error, 'Interrompu : importé par patrick sync') ELSE s.error END",
                          "worker_pid": "NULL"})
            added["run"] = _insert(conn, "run", where=in_new_runs)

            off = _trial_offset(conn)
            report["trial_offset"] = off
            report["new_trial_ids"] = [r[0] for r in conn.execute(
                "SELECT trial_id FROM src.trial WHERE run_id IN (SELECT run_id FROM temp._new_runs) ORDER BY trial_id")]
            conn.execute("CREATE TEMP TABLE _new_trials (trial_id INTEGER PRIMARY KEY)")
            conn.executemany("INSERT INTO _new_trials VALUES (?)", [(t,) for t in report["new_trial_ids"]])
            added["trial"] = _insert(conn, "trial", off=off, where=in_new_runs)
            by_new_trial = "WHERE s.trial_id IN (SELECT trial_id FROM temp._new_trials)"
            for table in TRIAL_KEYED:
                added[table] = _insert(conn, table, off=off, where=by_new_trial)

            for table in RUN_KEYED:
                added[table] = _insert(conn, table, or_ignore=True, where=in_new_runs)
            for table, serial in RUN_SERIAL.items():        # `off` ne touche que les colonnes `trial_id`
                added[table] = _insert(conn, table, skip=(serial,), off=off, where=in_new_runs)

            # Registre des essais (DSR) : union dédoublonnée sur tout le contenu.
            reg = [c for c in _shared_columns(conn, "trial_registry") if c != "registry_id"]
            same = " AND ".join(f'm."{c}" IS s."{c}"' for c in reg)
            added["trial_registry"] = _insert(
                conn, "trial_registry", skip=("registry_id",),
                where=f"WHERE NOT EXISTS (SELECT 1 FROM main.trial_registry m WHERE {same})")

            # Registre d'accès au holdout : même règle (union dédoublonnée sur tout le contenu).
            acc = [c for c in _shared_columns(conn, "holdout_access") if c != "access_id"]
            same = " AND ".join(f'm."{c}" IS s."{c}"' for c in acc)
            added["holdout_access"] = _insert(
                conn, "holdout_access", skip=("access_id",),
                where=f"WHERE NOT EXISTS (SELECT 1 FROM main.holdout_access m WHERE {same})")

            added["champion"] = _merge_champions(conn, off)

            # Listes de suivi : par nom (insensible à la casse, comme leur contrainte d'unicité) ; une liste déjà présente n'est jamais modifiée.
            added["watchlist"] = _insert(
                conn, "watchlist", skip=("watchlist_id",),
                where="WHERE NOT EXISTS (SELECT 1 FROM main.watchlist m WHERE m.name = s.name)")
            # Journal de prédictions : chaque PC garde SA chaîne ; les lignes de l'autre sont recopiées telles quelles (empreintes et trial_id compris, ils sont hachés),
            # dans l'ordre de leur chaîne, marquées `imported_from` (migration 0050). Une ligne déjà présente (même `entry_hash`) est ignorée.
            added["prediction_journal"] = _insert(
                conn, "prediction_journal", or_ignore=True, skip=("journal_id",), where="ORDER BY s.journal_id",
                override={"imported_from": "COALESCE(s.imported_from, 'import')"})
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
    présent localement n'a pas de correspondance sûre entre les deux bases."""
    cols = _shared_columns(conn, "champion")
    exprs = [f"s.trial_id + {off}" if c == "trial_id" else f's."{c}"' for c in cols]
    before = conn.total_changes
    conn.execute(
        f'INSERT OR REPLACE INTO main.champion ({", ".join(chr(34) + c + chr(34) for c in cols)}) '
        f'SELECT {", ".join(exprs)} FROM src.champion AS s '
        "WHERE s.run_id IN (SELECT run_id FROM temp._new_runs) AND NOT EXISTS ("
        "SELECT 1 FROM main.champion m WHERE m.target = s.target AND m.horizon = s.horizon "
        "AND m.promoted_at >= s.promoted_at)")
    return conn.total_changes - before
