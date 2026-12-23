"""`patrick reproduce <run_id>` (I32 des 200 idées, 2026-12-11) : rejouer un run et comparer ses résultats au bit près.

Le run est rejoué comme une reprise (`patrick resume`) : même configuration enregistrée (règles de son époque comprises), même snapshot
de données (`run.snapshot_id`, relu du lac local), même graine ; mais dans un dossier de travail neuf (base SQLite et `optuna.db`
vides), pour que rien de l'original ne soit relu. Les empreintes comparées sont celles de `benchmark compare` (flottants normalisés),
restreintes au run : mesures par pli, prédictions, stabilité des variables, références, DM ; les essais sont repérés par leur contenu
(horizon, régime, algorithme, rééchantillonneur, nombre de variables, sélecteur, paramètres), jamais par leur identifiant.

Le manifeste dit d'avance ce qui peut empêcher l'identité : code (SHA), bibliothèques, plateforme. Une différence n'est donc une
alerte que si ces trois-là coïncident.
"""
from __future__ import annotations

import itertools
import os
import sqlite3
import statistics
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import pandas as pd

from patrick.benchmark.artifacts import _TRIAL_KEY, _df_digest

_ARTIFACTS: dict[str, str] = {
    "fold_metrics": (f"SELECT {_TRIAL_KEY}, fold_metric.fold_index, fold_metric.split, fold_metric.metric, fold_metric.value "
                     "FROM fold_metric JOIN trial ON fold_metric.trial_id = trial.trial_id JOIN run ON trial.run_id = run.run_id "
                     "WHERE run.run_id = ? ORDER BY 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11"),
    "predictions": (f"SELECT {_TRIAL_KEY}, prediction.ts, prediction.split, prediction.fold_index, prediction.y_true, "
                    "prediction.y_pred, prediction.y_proba, prediction.p_up "
                    "FROM prediction JOIN trial ON prediction.trial_id = trial.trial_id JOIN run ON trial.run_id = run.run_id "
                    "WHERE run.run_id = ? AND prediction.split != 'live' ORDER BY 1, 2, 3, 4, 5, 6, 7, 8, 9, 10"),
    "feature_stability": ("SELECT feature, selection_freq FROM feature_stability WHERE run_id = ? ORDER BY 1"),
    "baseline_metrics": ("SELECT baseline, split, metric, value FROM baseline_metric WHERE run_id = ? ORDER BY 1, 2, 3"),
    "dm_results": ("SELECT kind, baseline, dm_stat, p_value FROM dm_result WHERE run_id = ? ORDER BY 1, 2"),
}


def run_tables(conn: sqlite3.Connection, run_id: str) -> dict[str, pd.DataFrame]:
    out = {}
    for name, query in _ARTIFACTS.items():
        try:
            out[name] = pd.read_sql_query(query, conn, params=(run_id,))
        except (sqlite3.OperationalError, pd.errors.DatabaseError):      # table absente d'une base ancienne : artefact vide
            out[name] = pd.DataFrame()
    return out


def run_digests(conn: sqlite3.Connection, run_id: str) -> dict[str, str]:
    return {name: _df_digest(df) for name, df in run_tables(conn, run_id).items()}


def compare_runs(conn_a: sqlite3.Connection, run_a: str, conn_b: sqlite3.Connection, run_b: str) -> dict:
    a, b = run_tables(conn_a, run_a), run_tables(conn_b, run_b)
    diffs = []
    for name in _ARTIFACTS:
        if _df_digest(a[name]) == _df_digest(b[name]):
            continue
        item: dict = {"artifact": name, "rows": [len(a[name]), len(b[name])]}
        if a[name].shape == b[name].shape and list(a[name].columns) == list(b[name].columns) and len(a[name]):
            num = a[name].select_dtypes("number").columns
            if len(num):
                item["max_abs_diff"] = float((a[name][num] - b[name][num]).abs().max().max())
        diffs.append(item)
    return {"identical": not diffs, "differences": diffs}


def reproduce(conn: sqlite3.Connection, run_id: str, work_dir: str, run_fn: Callable | None = None) -> dict:
    """Rejoue `run_id` dans `work_dir` (créé, doit être vide) et compare. `run_fn` : `run_pipeline` par défaut (remplaçable en test)."""
    from patrick.config.schema import RunConfig
    from patrick.tracking import db as trackdb
    from patrick.tracking.manifest import build_manifest

    row = conn.execute("SELECT config_json, snapshot_id, target, horizon, git_sha FROM run WHERE run_id = ?", (run_id,)).fetchone()
    if row is None:
        raise KeyError(run_id)
    config_json, snapshot_id, target, horizon, git_sha = row
    os.makedirs(work_dir, exist_ok=True)
    if os.listdir(work_dir):
        raise ValueError(f"le dossier de travail {work_dir} n'est pas vide")
    config = RunConfig.from_stored_json(config_json)
    config.output.dir = work_dir
    db_path = os.path.join(work_dir, "patrick.db")
    if run_fn is None:
        from patrick.pipeline.engine import run_pipeline as run_fn
    run_fn(config, snapshot_id=snapshot_id, db_path=db_path)
    new = trackdb.connect(db_path)
    try:
        hit = new.execute("SELECT run_id FROM run WHERE target = ? AND horizon = ? ORDER BY started_at DESC LIMIT 1",
                          (target, horizon)).fetchone()
        if hit is None:
            raise RuntimeError("le rejeu n'a pas produit de run pour cette cible et cet horizon")
        result = compare_runs(conn, run_id, new, hit[0])
    finally:
        new.close()
    current = trackdb.current_git_sha()
    return {"run_id": run_id, "replay_run_id": hit[0], "work_dir": work_dir, **result,
            "same_code": bool(git_sha) and git_sha == current, "original_git_sha": git_sha, "current_git_sha": current,
            "manifest": build_manifest(conn, run_id)}


# ------------------------------------------------------------------------------------------------ AM27 : stabilité sur plusieurs graines
STABILITY_METRICS = ("AUC_dir", "Brier_up", "Acc_dir", "F1_dir")


@contextmanager
def _own_feature_cache(folder: str) -> Iterator[None]:
    """Les rejeux écrivent leurs variables dans `folder`, jamais dans le vrai cache ni dans la réserve partagée."""
    names = {"PATRICK_FEATURE_CACHE_ROOT": folder, "PATRICK_FEATURE_CACHE_SHARED_ROOT": folder}
    before = {k: os.environ.get(k) for k in names}
    os.environ.update(names)
    try:
        yield
    finally:
        for k, v in before.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _seed_result(conn: sqlite3.Connection, run_id: str) -> dict:
    """Moyennes des plis de test du modèle retenu, son algorithme et ses directions de test (`{date: hausse}`)."""
    trial_id, algo = conn.execute("SELECT trial_id, algo FROM trial WHERE run_id = ? AND is_best = 1 LIMIT 1", (run_id,)).fetchone()
    metrics = dict(conn.execute(
        f"SELECT metric, AVG(value) FROM fold_metric WHERE trial_id = ? AND split IN ('test', 'test_path') "
        f"AND metric IN ({', '.join('?' * len(STABILITY_METRICS))}) GROUP BY metric", (trial_id, *STABILITY_METRICS)))
    calls = {(ts, path): pred >= 2 for ts, path, pred in conn.execute(
        "SELECT ts, path_id, y_pred FROM prediction WHERE trial_id = ? AND split IN ('test', 'test_path') AND y_pred IS NOT NULL", (trial_id,))}
    n_holdout = conn.execute("SELECT COUNT(*), MIN(ts), MAX(ts) FROM prediction WHERE trial_id = ? AND split = 'holdout'", (trial_id,)).fetchone()
    return {"algo": algo, "metrics": metrics, "calls": calls, "holdout": n_holdout}


def stability(conn: sqlite3.Connection, run_id: str, work_dir: str, n_seeds: int = 5, run_fn: Callable | None = None) -> dict:
    """AM27 (lot J, 2026-12-23) : le même run rejoué avec `n_seeds` graines (la sienne, puis les suivantes), chacune dans un dossier neuf. Un écart
    entre deux modèles plus petit que l'écart entre deux graines du même modèle ne veut rien dire.

    Le rapport ne lit que les plis de TEST. Le pipeline évalue aussi le contrôle final de chaque rejeu : ces lectures sont inscrites au registre
    de la base d'origine (`holdout_access`, motif `diagnostic`), et aucun chiffre du contrôle final n'est rendu ici. Rien n'est promu.

    Un modèle qui ne tire rien au hasard (LightGBM sans rééchantillonnage : son `subsample` est inactif) donne un écart nul, sans être stable pour
    autant. L'OHLC de la cible n'est dans aucun instantané : comme tout entraînement, un rejeu le lit dans le cache brut, ou le télécharge."""
    from patrick.config.schema import RunConfig
    from patrick.tracking import db as trackdb

    row = conn.execute("SELECT config_json, snapshot_id, target, horizon FROM run WHERE run_id = ?", (run_id,)).fetchone()
    if row is None:
        raise KeyError(run_id)
    if n_seeds < 2:
        raise ValueError("il faut au moins deux graines pour mesurer un écart")
    config_json, snapshot_id, target, horizon = row
    os.makedirs(work_dir, exist_ok=True)
    if os.listdir(work_dir):
        raise ValueError(f"le dossier de travail {work_dir} n'est pas vide")
    if run_fn is None:
        from patrick.pipeline.engine import run_pipeline as run_fn
    first = RunConfig.from_stored_json(config_json).output.seed
    seeds, results = list(range(first, first + n_seeds)), []
    with _own_feature_cache(os.path.join(work_dir, "feature_cache")):
        for seed in seeds:
            folder = os.path.join(work_dir, f"seed-{seed}")
            os.makedirs(folder)
            config = RunConfig.from_stored_json(config_json)
            config.output.seed = seed
            config.objective.horizons = [int(horizon)]           # les autres horizons du lancement coûteraient du temps et liraient leur contrôle final
            config.output.dir = folder
            db_path = os.path.join(folder, "patrick.db")
            run_fn(config, snapshot_id=snapshot_id, db_path=db_path)
            new = trackdb.connect(db_path)
            try:
                hit = new.execute("SELECT run_id FROM run WHERE target = ? AND horizon = ? ORDER BY started_at DESC LIMIT 1", (target, horizon)).fetchone()
                if hit is None:
                    raise RuntimeError(f"la graine {seed} n'a pas produit de run pour cette cible et cet horizon")
                result = _seed_result(new, hit[0])
            finally:
                new.close()
            n, start, end = result.pop("holdout")
            if n:
                trackdb.record_holdout_access(conn, target, horizon, "diagnostic", run_id=run_id, holdout_start=start, holdout_end=end, n_rows=n,
                                              detail=f"stabilité, graine {seed}")
            results.append({"seed": seed, **result})
    spread = {}
    for metric in STABILITY_METRICS:
        values = [r["metrics"][metric] for r in results if metric in r["metrics"]]
        if len(values) >= 2:
            spread[metric] = {"mean": statistics.fmean(values), "sd": statistics.stdev(values), "min": min(values), "max": max(values)}
    shares = []
    for a, b in itertools.combinations([r.pop("calls") for r in results], 2):
        common = a.keys() & b.keys()
        if common:
            shares.append(sum(a[k] == b[k] for k in common) / len(common))
    return {"run_id": run_id, "target": target, "horizon": horizon, "work_dir": work_dir, "seeds": results, "spread": spread,
            "same_direction": statistics.fmean(shares) if shares else None}
