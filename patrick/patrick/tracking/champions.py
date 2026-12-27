"""Champion / challenger, database layer (migration 0025).

One model "in title" per (target, horizon). Without an explicit `champion`
row yet, the incumbent is the model the app already uses today: the latest
'done' run of that (target, horizon) with an exported best trial
(`implicit=True`) -- the first duel then crowns explicitly.

A replaced champion or a rejected challenger keeps only its descriptive
record in `model_archive` (features, algorithm, parameters, walk-forward /
holdout metrics, duel scores, live track record, config); `prune_run` then
deletes its heavy rows and model files, in short transactions (a worker may
be writing at the same time). `trial_registry` is never pruned: the DSR
n_trials must keep counting every configuration ever tested. The duel
itself lives in `pipeline/champion_duel.py`.
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import time

from patrick.core import model_files
from patrick.tracking.db import SHADOW_ERROR

logger = logging.getLogger(__name__)

_CLASS_UP = {2, 3}  # 4-class index -> UP (UP_FAIBLE, UP_FORT), as in history._CLASS_DIRECTION
_PRUNE_BATCH = 2000
# I35 (200 idées, 2026-12-08) : un challenger battu d'au plus `SHADOW_MAX_GAP` sur le critère du duel (ou battu par la seule tolérance de
# Brier) reste en OMBRE : il prédit chaque jour sans décider (`split='shadow'`) et se compare au champion sur des données réellement
# postérieures au duel. Le duel décide sur le holdout, qui a servi à choisir (KNOWN_ISSUES) ; seule l'ombre juge sur l'avenir. Un par
# cellule (le plus récent remplace le précédent, alors élagué). INFORMATIF : l'ombre ne prend jamais le titre d'elle-même.
SHADOW_MAX_GAP = 0.01
SHADOW_MIN_INDEPENDENT = 30
SHADOW_ALPHA = 0.05
# Décision du 2026-12-11 (ADR 0038) : une ombre NETTEMENT meilleure en réel prend le titre (`promote_ahead_shadows`, après les signaux
# de la nuit). « Nettement » = verdict `shadow_ahead` de `shadow_record` (au moins `SHADOW_MIN_INDEPENDENT` appels indépendants, McNemar
# exact sous `SHADOW_ALPHA`, l'ombre a raison plus souvent) ET un Brier de P(hausse) pas pire que celui du champion de plus de la
# tolérance du duel (`metric_panel.BRIER_TOLERANCE`) quand les deux sont connus. Réglage machine `shadow_auto_promote` (faux = l'ombre
# reste informative, comme avant).
KEY_SHADOW_AUTO_PROMOTE = "shadow_auto_promote"
RULE_SHADOW_LIVE = ("shadow challenger clearly ahead of the champion on the same live days (McNemar exact on independent calls, "
                    "Brier of P(up) not worse beyond the duel tolerance): the shadow takes the title")


def current(conn: sqlite3.Connection, target: str, horizon: int,
            exclude_run_ids=()) -> dict | None:
    """The model in title for (target, horizon): the explicit `champion` row,
    else the implicit incumbent (latest 'done' run with an exported best
    trial, `exclude_run_ids` left out -- the run being evaluated must not
    compete against itself). None if neither exists."""
    row = conn.execute(
        "SELECT run_id, trial_id, reason, promoted_at, holdout_f1_dir FROM champion "
        "WHERE target = ? AND horizon = ?", (target, horizon)).fetchone()
    if row is not None and row[0] not in exclude_run_ids:
        return {"run_id": row[0], "trial_id": row[1], "reason": row[2], "promoted_at": row[3],
                "holdout_f1_dir": row[4], "implicit": False}
    excluded = list(exclude_run_ids)
    placeholders = ",".join("?" * len(excluded))
    not_excluded = f"AND r.run_id NOT IN ({placeholders}) " if excluded else ""
    row = conn.execute(
        "SELECT r.run_id, t.trial_id FROM run r JOIN trial t ON t.run_id = r.run_id "
        "WHERE r.target = ? AND r.horizon = ? AND r.status = 'done' "
        "AND t.is_best = 1 AND t.artifact_path IS NOT NULL "
        f"{not_excluded}"
        "ORDER BY r.started_at DESC, t.trial_id DESC LIMIT 1",
        (target, horizon, *excluded)).fetchone()
    if row is None:
        return None
    return {"run_id": row[0], "trial_id": row[1], "reason": "implicit_latest", "promoted_at": None,
            "holdout_f1_dir": None, "implicit": True}


def promote(conn: sqlite3.Connection, target: str, horizon: int, run_id: str, trial_id: int,
            reason: str, holdout_f1_dir: float | None = None) -> None:
    with conn:
        conn.execute(
            "INSERT INTO champion (target, horizon, run_id, trial_id, reason, holdout_f1_dir) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(target, horizon) DO UPDATE SET "
            "run_id = excluded.run_id, trial_id = excluded.trial_id, reason = excluded.reason, "
            "holdout_f1_dir = excluded.holdout_f1_dir, promoted_at = datetime('now')",
            (target, horizon, run_id, trial_id, reason, holdout_f1_dir))
        # I35 : une ombre promue cesse d'en être une -- sinon elle serait prédite deux fois par jour, et ses lignes `shadow` (même clé
        # essai + jour) écraseraient ses lignes `live`. Son statut redevient « done ».
        if conn.execute("DELETE FROM shadow_challenger WHERE run_id = ?", (run_id,)).rowcount:
            conn.execute("UPDATE run SET status = 'done', error = NULL WHERE run_id = ? AND error = ?", (run_id, SHADOW_ERROR))


def best_trial(conn: sqlite3.Connection, run_id: str) -> dict | None:
    row = conn.execute(
        "SELECT trial_id, regime, algo, sampler, n_features, params_json, artifact_path FROM trial "
        "WHERE run_id = ? AND is_best = 1 ORDER BY trial_id DESC LIMIT 1", (run_id,)).fetchone()
    if row is None:
        return None
    keys = ("trial_id", "regime", "algo", "sampler", "n_features", "params_json", "artifact_path")
    return dict(zip(keys, row, strict=False))


def model_meta(artifact_path: str | None) -> dict:
    """The meta json written next to the exported model
    (`tracking.export.export_best_model`), {} if absent."""
    if not artifact_path:
        return {}
    meta_path = model_files.find_file(artifact_path[: -len(".joblib")] + "_meta.json")
    if meta_path is None:
        return {}
    with open(meta_path, encoding="utf-8") as f:
        return json.load(f)


def _metrics(conn: sqlite3.Connection, trial_id: int, split: str) -> dict:
    return {metric: value for metric, value in conn.execute(
        "SELECT metric, AVG(value) FROM fold_metric WHERE trial_id = ? AND split = ? GROUP BY metric",
        (trial_id, split))}


def _live_record(conn: sqlite3.Connection, trial_id: int) -> dict:
    """Live track record: `y_true` of a live row is binary (1.0 = the price
    went up, see predict.py) while `y_pred` is the 4-class index."""
    rows = conn.execute("SELECT y_pred, y_true FROM prediction WHERE trial_id = ? AND split = 'live'",
                        (trial_id,)).fetchall()
    resolved = [(int(p), float(t)) for p, t in rows if p is not None and t is not None]
    hits = sum((p in _CLASS_UP) == (t > 0.5) for p, t in resolved)
    return {"n_predictions": len(rows), "n_resolved": len(resolved),
            "hit_rate": (hits / len(resolved)) if resolved else None}


def archive(conn: sqlite3.Connection, run_id: str, role: str, duel: dict | None = None) -> int:
    """Descriptive record of a run's best model, before it is pruned.
    `role`: 'replaced_champion' | 'rejected_challenger' | 'superseded'."""
    run = conn.execute(
        "SELECT target, horizon, started_at, finished_at, snapshot_id, git_sha, config_json "
        "FROM run WHERE run_id = ?", (run_id,)).fetchone()
    if run is None:
        raise ValueError(f"Run not found: {run_id}")
    target, horizon, started_at, finished_at, snapshot_id, git_sha, config_json = run
    trial = best_trial(conn, run_id) or {}
    meta = model_meta(trial.get("artifact_path"))
    params = meta.get("best_params")
    if params is None and trial.get("params_json"):
        params = json.loads(trial["params_json"])
    trial_id = trial.get("trial_id")
    with conn:
        cur = conn.execute(
            "INSERT INTO model_archive (target, horizon, run_id, trial_id, role, run_started_at, "
            "run_finished_at, snapshot_id, git_sha, algo, sampler, regime, n_features, "
            "feature_names_json, params_json, wf_metrics_json, holdout_metrics_json, duel_json, "
            "live_json, config_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (target, horizon, run_id, trial_id, role, started_at, finished_at, snapshot_id, git_sha,
             trial.get("algo"), trial.get("sampler"), trial.get("regime"), trial.get("n_features"),
             json.dumps(meta.get("feature_names")) if meta.get("feature_names") is not None else None,
             json.dumps(params) if params is not None else None,
             json.dumps(_metrics(conn, trial_id, "test")) if trial_id else None,
             json.dumps(_metrics(conn, trial_id, "holdout")) if trial_id else None,
             json.dumps(duel) if duel is not None else None,
             json.dumps(_live_record(conn, trial_id)) if trial_id else None,
             config_json))
    return cur.lastrowid


def _delete_in_batches(conn: sqlite3.Connection, table: str, column: str, value) -> int:
    total = 0
    while True:
        with conn:
            n = conn.execute(
                f"DELETE FROM {table} WHERE rowid IN "
                f"(SELECT rowid FROM {table} WHERE {column} = ? LIMIT {_PRUNE_BATCH})", (value,)).rowcount
        total += n
        if n < _PRUNE_BATCH:
            return total
        time.sleep(0.01)  # lets a concurrent writer (worker) take the lock in between


def _files_of_no_other_trial(conn: sqlite3.Connection, paths: list[str]) -> list[str]:
    """Those of `paths` no trial left in the database refers to (separators are mixed on Windows)."""
    names = {p: os.path.normcase(os.path.normpath(p)) for p in paths}
    if not names:
        return []
    used = {os.path.normcase(os.path.normpath(p)) for (p,) in conn.execute("SELECT artifact_path FROM trial WHERE artifact_path IS NOT NULL")}
    return [p for p, name in names.items() if name not in used]


def prune_run(conn: sqlite3.Connection, run_id: str) -> dict:
    """Deletes a run's heavy rows and model files, never its `trial_registry`
    entries. Refuses the champion in title. A shadow challenger (I35) stops being one.
    A model file another run still refers to stays: before 2026-12-23 two runs of the
    same configuration could share one (`export._model_path`)."""
    if conn.execute("SELECT 1 FROM champion WHERE run_id = ?", (run_id,)).fetchone():
        raise ValueError(f"{run_id} is a champion in title: never pruned")
    with conn:
        conn.execute("DELETE FROM shadow_challenger WHERE run_id = ?", (run_id,))
    trials = conn.execute("SELECT trial_id, artifact_path FROM trial WHERE run_id = ?", (run_id,)).fetchall()
    counts = dict.fromkeys(("prediction", "fold_metric", "holdout_diagnostic", "simulation"), 0)
    for trial_id, _path in trials:
        for table in counts:
            counts[table] += _delete_in_batches(conn, table, "trial_id", trial_id)
    for table in ("trial", "baseline_metric", "dm_result", "feature_stability",
                  "run_feature_stability", "run_phase_timing", "run"):
        counts[table] = _delete_in_batches(conn, table, "run_id", run_id)
    for path in _files_of_no_other_trial(conn, [path for _trial_id, path in trials if path]):
        for file_path in (path, path[: -len(".joblib")] + "_meta.json"):
            if os.path.exists(file_path):
                os.remove(file_path)
    with conn:
        conn.execute("UPDATE model_archive SET pruned = 1 WHERE run_id = ?", (run_id,))
    return counts


def shadow_eligible(challenger_score: float | None, champion_score: float | None) -> bool:
    """I35 : le challenger battu l'a-t-il été de peu (au plus `SHADOW_MAX_GAP` ; un écart négatif = battu par la tolérance de Brier) ?"""
    if challenger_score is None or champion_score is None:
        return False
    return float(champion_score) - float(challenger_score) <= SHADOW_MAX_GAP


def keep_as_shadow(conn: sqlite3.Connection, target: str, horizon: int, run_id: str, trial_id: int, champion_run_id: str | None,
                   criterion: str | None = None, gap: float | None = None) -> None:
    """I35 : garde le challenger battu `run_id` en ombre de la cellule. Élagage léger (ses autres essais et leurs lignes lourdes ; son
    essai gagnant, son modèle et ses prédictions hors échantillon restent), statut « failed » + `SHADOW_ERROR` (hors des sélections du
    dernier run terminé d'une cellule : jamais pris pour son modèle ; affiché « shadow »), et l'ombre précédente de la cellule est élaguée."""
    previous = conn.execute("SELECT run_id FROM shadow_challenger WHERE target = ? AND horizon = ?", (target, int(horizon))).fetchone()
    if previous is not None and previous[0] != run_id:
        archive(conn, previous[0], role="retired_shadow")
        prune_run(conn, previous[0])
    for (other,) in conn.execute("SELECT trial_id FROM trial WHERE run_id = ? AND trial_id != ?", (run_id, trial_id)).fetchall():
        for table in ("prediction", "fold_metric", "holdout_diagnostic", "simulation"):
            _delete_in_batches(conn, table, "trial_id", other)
    with conn:
        conn.execute("DELETE FROM trial WHERE run_id = ? AND trial_id != ?", (run_id, trial_id))
        conn.execute("UPDATE run SET status = 'failed', error = ? WHERE run_id = ?", (SHADOW_ERROR, run_id))
        conn.execute(
            "INSERT INTO shadow_challenger (target, horizon, run_id, trial_id, champion_run_id, criterion, score_gap) VALUES "
            "(?, ?, ?, ?, ?, ?, ?) ON CONFLICT(target, horizon) DO UPDATE SET run_id = excluded.run_id, trial_id = excluded.trial_id, "
            "champion_run_id = excluded.champion_run_id, since = datetime('now'), criterion = excluded.criterion, "
            "score_gap = excluded.score_gap",
            (target, int(horizon), run_id, int(trial_id), champion_run_id, criterion, gap))


def list_shadows(conn: sqlite3.Connection) -> list[dict]:
    try:
        rows = conn.execute("SELECT target, horizon, run_id, trial_id, champion_run_id, since, criterion, score_gap "
                            "FROM shadow_challenger ORDER BY target, horizon").fetchall()
    except sqlite3.OperationalError:          # base pas encore migrée (0067)
        return []
    keys = ("target", "horizon", "run_id", "trial_id", "champion_run_id", "since", "criterion", "score_gap")
    return [dict(zip(keys, r, strict=True)) for r in rows]


def _judged_calls(conn: sqlite3.Connection, trial_id: int, split: str) -> dict[str, tuple[bool, float | None, bool]]:
    """`{jour: (bonne direction, P(hausse), hausse réalisée)}` des signaux jugés d'un essai."""
    rows = conn.execute("SELECT ts, y_pred, y_true, p_up FROM prediction WHERE trial_id = ? AND split = ? AND y_true IS NOT NULL",
                        (trial_id, split)).fetchall()
    return {str(ts)[:10]: ((round(y_pred) >= 2) == (float(y_true) >= 0.5), p_up, float(y_true) >= 0.5) for ts, y_pred, y_true, p_up in rows}


def shadow_record(conn: sqlite3.Connection, target: str, horizon: int) -> dict | None:
    """I35 : l'ombre de la cellule contre le champion en titre, sur les signaux jugés des MÊMES jours (postérieurs à l'entraînement de
    l'ombre, donc au duel) : réussite et Brier de P(hausse) ; test de McNemar exact sur les appels indépendants (un tous les `horizon`
    jours) où l'un des deux seulement a raison. None sans ombre."""
    from scipy import stats

    shadow = next((s for s in list_shadows(conn) if s["target"] == target and s["horizon"] == int(horizon)), None)
    if shadow is None:
        return None
    champ = current(conn, target, int(horizon))
    out = {**shadow, "algo": (best_trial(conn, shadow["run_id"]) or {}).get("algo"), "n_common": 0, "n_independent": 0,
           "hit_shadow": None, "hit_champion": None, "brier_shadow": None, "brier_champion": None, "p_value": None, "verdict": "too_early"}
    if champ is None:
        return out
    mine, theirs = _judged_calls(conn, shadow["trial_id"], "shadow"), _judged_calls(conn, champ["trial_id"], "live")
    common = sorted(set(mine) & set(theirs))
    out["n_common"] = len(common)
    if not common:
        return out
    indep = common[::max(1, int(horizon))]
    a = [mine[d][0] for d in indep]
    b = [theirs[d][0] for d in indep]
    out.update(n_independent=len(indep), hit_shadow=round(sum(a) / len(a), 4), hit_champion=round(sum(b) / len(b), 4))
    with_p = [(mine[d][1], theirs[d][1], float(mine[d][2])) for d in common if mine[d][1] is not None and theirs[d][1] is not None]
    if with_p:
        out["brier_shadow"] = round(sum((ps - up) ** 2 for ps, _pc, up in with_p) / len(with_p), 4)
        out["brier_champion"] = round(sum((pc - up) ** 2 for _ps, pc, up in with_p) / len(with_p), 4)
    only_shadow = sum(1 for x, y in zip(a, b, strict=True) if x and not y)
    only_champ = sum(1 for x, y in zip(a, b, strict=True) if y and not x)
    if only_shadow + only_champ:
        out["p_value"] = round(float(stats.binomtest(only_shadow, only_shadow + only_champ, 0.5).pvalue), 4)
    if len(indep) >= SHADOW_MIN_INDEPENDENT:
        if out["p_value"] is not None and out["p_value"] < SHADOW_ALPHA:
            out["verdict"] = "shadow_ahead" if only_shadow > only_champ else "champion_ahead"
        else:
            out["verdict"] = "no_difference"
    return out


def stash_shadow_drift_reference(conn: sqlite3.Connection, run_id: str, rows: list[tuple]) -> None:
    """Garde la référence de dérive de l'ombre `run_id` (`db.get_drift_references`), rendue au champion de sa cellule : elle lui revient
    s'il est promu. Sans effet si `run_id` n'est pas une ombre, ou sur une base pas encore migrée (0071)."""
    try:
        with conn:
            conn.execute("UPDATE shadow_challenger SET drift_reference_json = ? WHERE run_id = ?",
                         (json.dumps([list(r) for r in rows]), run_id))
    except sqlite3.OperationalError:
        pass


def auto_promote_enabled() -> bool:
    from patrick.core import settings

    return bool(settings.load().get(KEY_SHADOW_AUTO_PROMOTE, True))


def _ahead_enough(record: dict) -> bool:
    from patrick.validation.metric_panel import BRIER_TOLERANCE

    if record.get("verdict") != "shadow_ahead":
        return False
    bs, bc = record.get("brier_shadow"), record.get("brier_champion")
    return bs is None or bc is None or float(bs) <= float(bc) + BRIER_TOLERANCE


def target_symbol(conn: sqlite3.Connection, run_id: str) -> str | None:
    row = conn.execute("SELECT config_json FROM run WHERE run_id = ?", (run_id,)).fetchone()
    try:
        symbol = ((json.loads(row[0]) or {}).get("objective") or {}).get("target_symbol") if row and row[0] else None
    except (TypeError, ValueError, AttributeError):
        return None
    return str(symbol) if symbol else None


def _drift_rows_of(conn: sqlite3.Connection, run_id: str) -> list[tuple] | None:
    try:
        row = conn.execute("SELECT drift_reference_json FROM shadow_challenger WHERE run_id = ?", (run_id,)).fetchone()
    except sqlite3.OperationalError:
        return None
    if row is None or not row[0]:
        return None
    try:
        return [tuple(r) for r in json.loads(row[0])]
    except (TypeError, ValueError):
        return None


def promote_ahead_shadows(conn: sqlite3.Connection) -> list[dict]:
    """Promeut chaque ombre nettement meilleure que son champion en réel (`_ahead_enough`) : le champion est archivé (`replaced_champion`,
    le bilan de l'ombre dans `duel_json`) puis élagué, comme après un duel perdu ; la référence de dérive de l'ombre lui est rendue (aucune
    si elle n'a pas été gardée). Une panne sur une cellule n'arrête pas les autres. Rend la liste des promotions."""
    if not auto_promote_enabled():
        return []
    promoted = []
    for shadow in list_shadows(conn):
        target, horizon = shadow["target"], int(shadow["horizon"])
        try:
            record = shadow_record(conn, target, horizon)
            champ = current(conn, target, horizon)
            if record is None or champ is None or champ["run_id"] == shadow["run_id"] or not _ahead_enough(record):
                continue
            duel = {"rule": RULE_SHADOW_LIVE, "criterion": "live_mcnemar", "winner": "challenger", "shadow_record": record,
                    "challenger": {"run_id": shadow["run_id"], "trial_id": shadow["trial_id"]},
                    "champion": {"run_id": champ["run_id"], "trial_id": champ["trial_id"]}}
            _crown_shadow(conn, shadow, champ, duel, reason="shadow_ahead_live")
            promoted.append({"target": target, "horizon": horizon, "run_id": shadow["run_id"], "replaced": champ["run_id"],
                             "n_independent": record["n_independent"], "p_value": record["p_value"],
                             "hit_shadow": record["hit_shadow"], "hit_champion": record["hit_champion"]})
        except (sqlite3.Error, ValueError, OSError):
            logger.exception("promotion de l'ombre %s h=%s impossible", target, horizon)
    return promoted


def _crown_shadow(conn: sqlite3.Connection, shadow: dict, champ: dict, duel: dict, reason: str) -> None:
    """L'ombre prend le titre de sa cellule : le champion est archivé (`replaced_champion`, `duel` dans `duel_json`) puis élagué, comme après
    un duel perdu ; la référence de dérive gardée pour l'ombre lui est rendue (aucune si elle ne l'a pas été)."""
    from patrick.tracking import db as trackdb

    target, horizon = shadow["target"], int(shadow["horizon"])
    drift_rows = _drift_rows_of(conn, shadow["run_id"])
    symbol = target_symbol(conn, shadow["run_id"])
    promote(conn, target, horizon, shadow["run_id"], shadow["trial_id"], reason=reason)
    archive(conn, champ["run_id"], role="replaced_champion", duel=duel)
    prune_run(conn, champ["run_id"])
    if symbol:
        trackdb.replace_drift_references(conn, symbol, horizon, drift_rows or [])


RULE_LEGACY_SHADOW = ("champion trained before an alignment fix (validation/suspicion.py::alignment_reason): its aligned shadow "
                      "challenger, already judged sane and evaluable on the holdout, takes the title")


def alignment_reason_of(conn: sqlite3.Connection, run_id: str) -> str | None:
    """`suspicion.alignment_reason` du run `run_id` (cible et configuration enregistrées), None s'il n'en a pas ou s'il est introuvable."""
    from patrick.tracking.run_queries import fx_model_features
    from patrick.validation import suspicion

    row = conn.execute("SELECT target, config_json FROM run WHERE run_id = ?", (run_id,)).fetchone()
    if row is None:
        return None
    try:
        cfg = json.loads(row[1]) if row[1] else {}
    except (TypeError, ValueError):
        return None
    return suspicion.alignment_reason(row[0], cfg if isinstance(cfg, dict) else {}, fx_model_features(conn, [run_id]).get(run_id))


def replace_legacy_champions(conn: sqlite3.Connection) -> list[dict]:
    """Rattrapage du 18/12/2026 : jusqu'ici un champion entraîné avant une correction d'alignement gagnait le duel contre sa relance (le duel
    rejoue sa recette avec le nouvel alignement, la fuite n'y paraît plus) ; une relance battue de peu restait en ombre. Une ombre alignée
    d'un tel champion prend maintenant le titre, comme le duel le fait désormais (`champion_duel.legacy_reason`) : elle a déjà été jugée
    évaluable et saine sur le holdout. Indépendant du réglage `shadow_auto_promote`, qui porte sur la promotion par le réel. Une cible macro
    retirée n'est pas concernée. Rend la liste des remplacements ; une panne sur une cellule n'arrête pas les autres."""
    from patrick.validation import suspicion

    replaced = []
    for shadow in list_shadows(conn):
        target, horizon = shadow["target"], int(shadow["horizon"])
        try:
            champ = current(conn, target, horizon)
            if champ is None or champ["implicit"] or champ["run_id"] == shadow["run_id"]:
                continue
            why = alignment_reason_of(conn, champ["run_id"])
            if not why or why == suspicion.MACRO_TARGET_REASON or alignment_reason_of(conn, shadow["run_id"]):
                continue
            duel = {"rule": RULE_LEGACY_SHADOW, "reason": why, "winner": "challenger",
                    "challenger": {"run_id": shadow["run_id"], "trial_id": shadow["trial_id"]},
                    "champion": {"run_id": champ["run_id"], "trial_id": champ["trial_id"]}}
            _crown_shadow(conn, shadow, champ, duel, reason="replaced_legacy_champion")
            replaced.append({"target": target, "horizon": horizon, "run_id": shadow["run_id"], "replaced": champ["run_id"], "reason": why})
        except (sqlite3.Error, ValueError, OSError):
            logger.exception("remplacement du champion d'avant correction %s h=%s impossible", target, horizon)
    return replaced


def delete_non_champion_run(conn: sqlite3.Connection, run_id: str) -> dict:
    """Archive and prune a finished run unless it is still the current model."""
    run = conn.execute(
        "SELECT target, horizon, status FROM run WHERE run_id = ?", (run_id,)
    ).fetchone()
    if run is None:
        raise ValueError(f"Run not found: {run_id}")
    target, horizon, status = run
    if status in {"running", "queued"}:
        raise ValueError(f"Cannot delete a {status} run: {run_id}")
    incumbent = current(conn, target, horizon)
    if incumbent is not None and incumbent["run_id"] == run_id:
        raise ValueError(f"{run_id} is the current model for {target} h={horizon}: promote another model first")
    archive(conn, run_id, role="user_deleted")
    return prune_run(conn, run_id)


def plan_initialization(conn: sqlite3.Connection) -> list[dict]:
    """`patrick champions init`: for each (target, horizon) having exported
    models, the one kept in title -- the explicit champion if any, else the
    latest (what the app already uses) -- and the others to supersede.
    Existing runs are not dueled retroactively: replaying every old
    configuration on a common holdout would cost hours of training."""
    from patrick.tracking.champion_retire import macro_run

    pairs = conn.execute(
        "SELECT DISTINCT r.target, r.horizon FROM run r JOIN trial t ON t.run_id = r.run_id "
        f"WHERE r.status = 'done' AND t.is_best = 1 AND t.artifact_path IS NOT NULL AND NOT COALESCE({macro_run('r')}, 0) "
        "ORDER BY r.target, r.horizon").fetchall()
    plan = []
    for target, horizon in pairs:
        keep = current(conn, target, horizon)
        others = [r[0] for r in conn.execute(
            "SELECT DISTINCT r.run_id FROM run r JOIN trial t ON t.run_id = r.run_id "
            "WHERE r.target = ? AND r.horizon = ? AND r.status = 'done' AND t.is_best = 1 "
            "AND t.artifact_path IS NOT NULL AND r.run_id != ? ORDER BY r.started_at",
            (target, horizon, keep["run_id"]))]
        plan.append({"target": target, "horizon": horizon, "keep": keep["run_id"],
                     "keep_trial": keep["trial_id"], "explicit": not keep["implicit"], "supersede": others})
    return plan


def apply_initialization(conn: sqlite3.Connection, plan: list[dict]) -> dict:
    promoted = superseded = 0
    for item in plan:
        if not item["explicit"]:
            promote(conn, item["target"], item["horizon"], item["keep"], item["keep_trial"],
                    reason="initial_latest")
            promoted += 1
        for run_id in item["supersede"]:
            archive(conn, run_id, role="superseded")
            prune_run(conn, run_id)
            superseded += 1
    return {"promoted": promoted, "superseded": superseded}


def holdout_panels(conn: sqlite3.Connection, trial_ids: list[int]) -> dict[int, dict]:
    """`{trial_id: panneau du holdout}` (ADR 0023 : AUC_dir, Brier_up, MCC_4cls, Acc_dir_p), en une requête par lot de 400 essais."""
    from patrick.validation import metric_panel

    raw: dict[int, dict[str, float]] = {}
    ids = [t for t in trial_ids if t is not None]
    m_ph = ",".join("?" for _ in metric_panel.PANEL_KEYS)
    for i in range(0, len(ids), 400):
        chunk = ids[i:i + 400]
        t_ph = ",".join("?" for _ in chunk)
        for trial_id, metric, value in conn.execute(
                f"SELECT trial_id, metric, AVG(value) FROM fold_metric WHERE trial_id IN ({t_ph}) AND split = 'holdout' "
                f"AND metric IN ({m_ph}) GROUP BY trial_id, metric", [*chunk, *metric_panel.PANEL_KEYS]):
            raw.setdefault(trial_id, {})[metric] = value
    return {trial_id: metric_panel.panel(raw.get(trial_id)) for trial_id in ids}


def winner_bias(conn: sqlite3.Connection, trial_id: int | None, target: str, horizon: int, auc: float | None,
                n_readers: int | None = None) -> dict | None:
    """D2 (200 idées, 2026-12-08) : l'AUC du holdout d'un essai, corrigée du gain attendu du meilleur des runs qui ont lu ce holdout
    (`validation/winner_bias.py`, ADR 0005) -- celle qu'il faut lire à côté d'un champion, élu parmi eux. Effectif et part de hausses
    lus dans ses prédictions du holdout ; `n_readers` = runs distincts du registre des lectures (`holdout_access`) si non donné.
    `None` sans AUC, sans prédiction du holdout ou sans hausse ni baisse."""
    from patrick.tracking import stats as trackstats
    from patrick.validation import winner_bias as wb

    if trial_id is None or auc is None:
        return None
    n, share_up = conn.execute(
        "SELECT COUNT(*), AVG(CASE WHEN y_true >= 2 THEN 1.0 ELSE 0.0 END) FROM prediction "
        "WHERE trial_id = ? AND split = 'holdout' AND y_true IS NOT NULL", (trial_id,)).fetchone()
    if not n or share_up is None:
        return None
    if n_readers is None:
        n_readers = int(trackstats.holdout_reads(conn, target, int(horizon)).get("n_runs") or 1)
    return wb.deflated_auc(float(auc), int(n), int(horizon), float(share_up), n_readers)


def list_champions(conn: sqlite3.Connection, with_panel: bool = False) -> list[dict]:
    """Le modèle en titre de chaque (cible, horizon). `with_panel` : ajoute `holdout_panel`, le panneau de métriques de son holdout."""
    rows = conn.execute(
        "SELECT c.target, c.horizon, c.run_id, c.trial_id, c.reason, c.promoted_at, c.holdout_f1_dir, "
        "t.algo, t.n_features FROM champion c LEFT JOIN trial t ON t.trial_id = c.trial_id "
        "ORDER BY c.target, c.horizon").fetchall()
    keys = ("target", "horizon", "run_id", "trial_id", "reason", "promoted_at", "holdout_f1_dir",
            "algo", "n_features")
    out = [dict(zip(keys, r, strict=False)) for r in rows]
    if with_panel:
        panels = holdout_panels(conn, [c["trial_id"] for c in out])
        for c in out:
            c["holdout_panel"] = panels.get(c["trial_id"])
    return out


def list_archive(conn: sqlite3.Connection, target: str | None = None, horizon: int | None = None) -> list[dict]:
    where, params = [], []
    if target is not None:
        where.append("target = ?")
        params.append(target)
    if horizon is not None:
        where.append("horizon = ?")
        params.append(horizon)
    sql = ("SELECT archive_id, target, horizon, run_id, role, decided_at, algo, n_features, "
           "wf_metrics_json, duel_json FROM model_archive"
           + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY decided_at DESC, archive_id DESC")
    keys = ("archive_id", "target", "horizon", "run_id", "role", "decided_at", "algo", "n_features",
            "wf_metrics_json", "duel_json")
    return [dict(zip(keys, r, strict=False)) for r in conn.execute(sql, params).fetchall()]


def training_data_end(conn: sqlite3.Connection, trial_ids: list[int]) -> dict[int, str]:
    """AM28 (lot J, 2026-12-23) : `{essai: dernier jour appris}` (AAAA-MM-JJ). Le modèle exporté est réajusté sur tout l'historique étiqueté, contrôle
    final compris (`tracking/export.py`) : la dernière ligne du contrôle final est donc la dernière que le modèle a apprise. L'âge du run
    ne le dit pas : à 30 jours d'horizon, un modèle entraîné hier s'arrête un mois et demi plus tôt. Absent sans contrôle final."""
    out: dict[int, str] = {}
    for trial_id in trial_ids:
        row = conn.execute("SELECT ts FROM prediction INDEXED BY sqlite_autoindex_prediction_1 WHERE trial_id = ? AND split = 'holdout' "
                           "ORDER BY ts DESC LIMIT 1", (trial_id,)).fetchone()
        if row and row[0]:
            out[trial_id] = str(row[0])[:10]
    return out
