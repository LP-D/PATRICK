"""Compare une option à la configuration d'origine d'un champion, pli par pli, sans toucher à la production.

    python -m patrick.pipeline.compare_options --targets ^GSPC EURUSD=X --horizon 5 --patch '{"models": {"options": {"recency_half_life": 750}}}'

Le champion de chaque cible est rejoué deux fois sur l'instantané de données de son run : ses réglages, puis les mêmes plus `--patch` (et `--algo`
pour changer d'algorithme). Mêmes plis, même nombre de variables, même graine : seule l'option diffère. Le contrôle final n'est JAMAIS lu : une
option choisie dessus ne pourrait plus y être jugée.

La vraie base et les instantanés sont lus en lecture seule ; base, cache et cache de variables d'écriture sont des dossiers temporaires, effacés
à la fin. Le champion a été choisi et réglé sur ces mêmes plis, l'option non : la comparaison est un peu défavorable à l'option, surtout avec
`--algo` qui prend les réglages par défaut. Un run de variables lourdes prend plusieurs minutes par cible : à lancer quand le PC est libre."""
from __future__ import annotations

import argparse
import json
import math
import os
import sqlite3
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager

import numpy as np

from patrick.features.optional_families import FAMILIES

METRICS = ("AUC_dir", "Brier_up", "F1_dir", "IC", "R2_oos")
LOWER_IS_BETTER = {"Brier_up"}
_ISOLATED = ("PATRICK_DB_PATH", "PATRICK_CACHE_ROOT", "PATRICK_FEATURE_CACHE_ROOT", "PATRICK_SETTINGS_PATH", "PATRICK_FEATURE_CACHE_SHARED_ROOT",
             "PATRICK_DATA_ROOT")


@contextmanager
def isolated() -> Iterator[None]:
    """Écritures détournées vers un dossier temporaire ; le magasin d'instantanés, seulement lu, reste le vrai."""
    before = {k: os.environ.get(k) for k in (*_ISOLATED, "PATRICK_STORE_ROOT")}
    with tempfile.TemporaryDirectory(prefix="patrick_compare_", ignore_cleanup_errors=True) as tmp:
        from patrick.data.store import DataStore
        os.environ["PATRICK_STORE_ROOT"] = DataStore().root
        os.environ.update({"PATRICK_DB_PATH": os.path.join(tmp, "patrick.db"), "PATRICK_CACHE_ROOT": os.path.join(tmp, "cache"),
                           "PATRICK_FEATURE_CACHE_ROOT": os.path.join(tmp, "features"),
                           # réglages vides : aucun dossier partagé n'est configuré, rien n'y est publié
                           "PATRICK_SETTINGS_PATH": os.path.join(tmp, "settings.json"), "PATRICK_FEATURE_CACHE_SHARED_ROOT": "",
                           "PATRICK_DATA_ROOT": tmp})
        try:
            yield
        finally:
            for key, value in before.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


def merged(base: dict, patch: dict) -> dict:
    """`base` avec les clés de `patch`, sous-dictionnaires fusionnés."""
    out = dict(base)
    for key, value in patch.items():
        out[key] = merged(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else value
    return out


def champion_case(db_path: str, target: str, horizon: int) -> dict | None:
    """Configuration, instantané et réglages du champion en titre, lus en lecture seule."""
    conn = sqlite3.connect("file:" + db_path.replace("\\", "/") + "?mode=ro", uri=True, timeout=10)
    try:
        row = conn.execute(
            "SELECT r.run_id, r.config_json, r.snapshot_id, r.seed, t.regime, t.n_features, t.sampler, t.algo, t.params_json "
            "FROM champion c JOIN run r ON r.run_id = c.run_id JOIN trial t ON t.trial_id = c.trial_id "
            "WHERE c.target = ? AND c.horizon = ?", (target, int(horizon))).fetchone()
    finally:
        conn.close()
    keys = ("run_id", "config_json", "snapshot_id", "seed", "regime", "n_features", "sampler", "algo", "params_json")
    return None if row is None else dict(zip(keys, row, strict=True))


def evaluate(raw, config, case: dict, horizon: int) -> list[dict | None]:
    """Mesures de chaque pli de test, dans le domaine d'avant le contrôle final."""
    from patrick.data.sources.yfinance_source import clean_symbol
    from patrick.models.fit_options import fit_options
    from patrick.pipeline import engine as E
    from patrick.tracking import db as trackdb
    from patrick.validation.walkforward import build_fold_cuts

    target_col = clean_symbol(config.objective.target_symbol)
    v = config.validation
    n_wf = E._walk_forward_span(raw.index, v.holdout_months, v.min_train_frac)
    dates = raw.index[:n_wf]
    cuts = build_fold_cuts(dates, v.n_wf_folds, v.min_train_frac)
    conn = trackdb.connect()
    try:
        builder = E._FoldPoolBuilder(raw, config, target_col, E.build_base_feature_pool(raw, config, target_col), cuts, conn=conn,
                                     snapshot_id=case["snapshot_id"])
        names = [c for c in builder.get(cuts[0]).columns if c != target_col]
        ctx = E._FoldContext(builder, target_col, names, config, dates, cuts, universe=E._FoldUniverse(raw, target_col, config),
                             holdout_follows=n_wf < len(raw.index))
        params = E._model_params(config, case["algo"], E._parse_params(case["params_json"]))
        # Deux configurations d'une même base partagent le cache de sélection : l'instantané porte la marque de la configuration
        mark = f"{case['snapshot_id']}|{E._config_hash(config)}"
        out: list[dict | None] = []
        for k in range(v.n_wf_folds):
            fold = ctx.prepare(horizon, k, case["regime"])
            if fold is None:
                out.append(None)
                continue
            cols = E._select(conn, target_col, horizon, mark, config, fold.X_tr, fold.y_tr, int(case["n_features"]), int(case["seed"]))
            options = fit_options(config, horizon, E._names_of(fold, names, cols))
            result = E._fit_eval_full(
                fold.X_tr[:, cols], fold.y_tr, fold.X_te[:, cols], fold.y_te, case["sampler"], case["algo"], int(case["seed"]),
                calibration=config.models.calibration, calibration_method=config.models.calibration_method,
                calibration_min_class_rows=config.models.calibration_min_class_rows, calibration_gap=horizon,
                sample_weight=fold.sample_weight, ind_matrix=fold.ind_matrix, value=fold.value, metric_digits=None,
                deep_skip_context_rows=config.models.deep_skip_context_rows,
                uniqueness_weights_enabled=config.sampling.uniqueness_weights, **{**options, **params})
            out.append({m: result[0][m] for m in METRICS if result[0].get(m) is not None})
        return out
    finally:
        conn.close()


def compare_target(raw, case: dict, horizon: int, patch: dict, algo: str | None = None, sampler: str | None = None,
                   families: tuple[str, ...] = ()) -> dict:
    """Différence (option - origine) de chaque mesure sur chaque pli. `sampler` : imposé aux DEUX côtés. `families` : ajoutées à
    celles du champion, du second côté seulement."""
    from patrick.config.schema import RunConfig

    stored = json.loads(case["config_json"])
    if sampler:
        stored, case = merged(stored, {"sampler": {"candidates": [sampler]}}), {**case, "sampler": sampler}
    changed = {**case, "algo": algo, "params_json": None} if algo else case
    # La grille du run d'origine contient d'autres algorithmes ; ne garder que celui qu'on rejoue évite qu'une option soit refusée à cause d'eux
    patched = merged(merged(stored, {"models": {"algos": [changed["algo"]]}}), patch)
    base = evaluate(raw, RunConfig.model_validate(merged(stored, {"models": {"algos": [case["algo"]]}})), case, horizon)
    if families:
        kept = RunConfig.model_validate(patched).features.families
        patched = merged(patched, {"features": {"families": list(dict.fromkeys([*kept, *families]))}})
    other = evaluate(raw, RunConfig.model_validate(patched), changed, horizon)
    pairs = [(a, b) for a, b in zip(base, other, strict=True) if a and b]
    return {m: [b[m] - a[m] for a, b in pairs if m in a and m in b] for m in METRICS}


def summary(per_target: dict[str, dict[str, list[float]]]) -> list[dict]:
    """Une ligne par mesure. L'erreur-type porte sur les moyennes PAR CIBLE : les plis d'une même cible se ressemblent, les compter comme des
    observations séparées donnerait une précision fictive."""
    rows = []
    for metric in METRICS:
        means = np.array([np.mean(d[metric]) for d in per_target.values() if d.get(metric)])
        if not len(means):
            continue
        se = float(means.std(ddof=1) / math.sqrt(len(means))) if len(means) > 1 else None
        better = means < 0 if metric in LOWER_IS_BETTER else means > 0
        rows.append({"metric": metric, "targets": len(means), "mean_diff": float(means.mean()), "se": se,
                     "t": None if not se else float(means.mean() / se), "better": int(better.sum())})
    return rows


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Compare une option à la configuration des champions, sur les plis de test (lecture seule).")
    parser.add_argument("--targets", nargs="+", required=True)
    parser.add_argument("--horizon", type=int, default=5)
    parser.add_argument("--patch", type=json.loads, default={}, help="champs de configuration à changer (JSON)")
    parser.add_argument("--algo", help="algorithme du second côté, avec ses réglages par défaut")
    parser.add_argument("--sampler", help="rééchantillonnage imposé aux deux côtés (« none » pour les options de temps)")
    parser.add_argument("--family", nargs="+", default=[], choices=FAMILIES, help="familles de variables ajoutées à celles du champion")
    args = parser.parse_args(argv)
    if not args.patch and not args.algo and not args.family:
        parser.error("rien à comparer : donner --patch, --algo ou --family")

    from patrick.config.schema import RunConfig
    from patrick.core import paths
    from patrick.data import alignment
    from patrick.data.store import DataStore

    db_path = paths.db_path()
    results: dict[str, dict[str, list[float]]] = {}
    with isolated():
        for target in args.targets:
            started = time.time()
            case = champion_case(db_path, target, args.horizon)
            if case is None:
                print(f"{target} : aucun champion à {args.horizon} j")
                continue
            objective = RunConfig.model_validate_json(case["config_json"]).objective
            try:
                raw = alignment.apply_spec(DataStore().load(objective.raw_cache_key(), snapshot_id=case["snapshot_id"]), objective.alignment)
                results[target] = compare_target(raw, case, args.horizon, args.patch, args.algo, args.sampler, tuple(args.family))
            except (FileNotFoundError, ValueError) as exc:
                print(f"{target} : non comparé ({exc})")
                continue
            shown = ", ".join(f"{m} {np.mean(d):+.4f}" for m, d in results[target].items() if d)
            print(f"{target} : {shown} ({time.time() - started:.0f} s)", flush=True)
    for row in summary(results):
        spread = "" if row["se"] is None else f" ± {row['se']:.4f} (t = {row['t'] or 0:.2f})"
        print(f"{row['metric']:<9} {row['mean_diff']:+.4f}{spread} ; meilleur sur {row['better']} cible(s) sur {row['targets']}")


if __name__ == "__main__":
    main()
