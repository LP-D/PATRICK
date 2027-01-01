"""AUC de direction du pipeline en l'ABSENCE de signal : biais moyen et dispersion, par horizon, en validation croisée et sur le holdout.

Les vraies étapes de `pipeline/engine.py` (variables, plis, holdout) tournent sur des cours placebo : le signe de tous les rendements d'une
date est tiré à pile ou face, le même pour tous les cours. Volatilité et corrélations restent, la direction n'a plus rien de prévisible.
Rapport : `docs/research/auc-sans-signal-2026-12-27.md`.

    python scripts/mesure_auc_sans_signal.py exporter DOSSIER RUN_ID...        # lecture seule (`mode=ro`) : instantanés réels des runs
    python scripts/mesure_auc_sans_signal.py monde DOSSIER CIBLE GRAINE...     # 15 à 25 min par graine sur un fil ; reprend où il s'est arrêté
    python scripts/mesure_auc_sans_signal.py analyser DOSSIER                  # moins d'une minute
    python scripts/mesure_auc_sans_signal.py theorie                           # règles fixes sur des marches aléatoires, moins d'une minute

Rien n'est écrit hors de DOSSIER : base, magasin et caches des mondes y sont temporaires. Fixer `OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS`,
`MKL_NUM_THREADS` et `NUMBA_NUM_THREADS` à 1 pour rester sur un fil. Le premier RUN_ID donne la configuration commune à tous les mondes.
"""
from __future__ import annotations

import gc
import json
import os
import shutil
import sqlite3
import sys
import time
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import rankdata

HORIZONS = (1, 5, 20, 30)
HOLDOUT_MONTHS = {1: 15, 5: 15, 20: 18, 30: 24}      # ADR 0046 ; les mondes calculent 24 mois, l'analyse coupe
ALGOS = ("XGBoost", "LightGBM", "LogisticRegression")
TREES = ALGOS[:2]
N_FEATURES = (5, 9)
# Niveaux (taux, volatilités implicites) laissés réels : aucun n'est un cours. Les prix publiés par FRED, eux, sont tirés comme les autres.
LEVELS = {"IDX_VIX", "IDX_VXN", "IDX_TNX", "IDX_FVX", "IDX_TYX", "IDX_IRX"}
FRED_PRICES = {"SP500_Level", "Brent_Oil_FRED", "WTI_Oil_FRED", "USD_JPY", "GBP_USD", "USD_CNY", "USD_CHF", "USD_CAD"}
CONFIG_KEYS = ("features", "sampler", "sampling", "models", "validation", "data_quality", "selection")


# --- mesures -----------------------------------------------------------------------------------------------------------------------------

def auc(y: np.ndarray, p: np.ndarray) -> float:
    y, n = np.asarray(y) > 0, len(y)
    n1 = int(y.sum())
    return float("nan") if n1 in (0, n) else float((rankdata(p)[y].sum() - n1 * (n1 + 1) / 2) / (n1 * (n - n1)))


def anchored_auc(y: np.ndarray, p: np.ndarray, window: int = 120, min_past: int = 20) -> float:
    """AUC « ancrée » : chaque prédiction est classée parmi les `window` PRÉCÉDENTES, pas parmi tout le bloc. Le rang est connu le jour même :
    sans signal et à hausse et baisse équiprobables, son espérance est 0,5 exactement."""
    y, p = np.asarray(y, dtype=float), np.asarray(p, dtype=float)
    rank = np.full(len(p), np.nan)
    for i in range(min_past, len(p)):
        past = p[max(0, i - window):i]
        rank[i] = (past < p[i]).mean() + 0.5 * (past == p[i]).mean()
    ok = np.isfinite(rank)
    return float(0.5 + 4 * np.mean((rank[ok] - 0.5) * (y[ok] - 0.5))) if ok.any() else float("nan")


def flip_signs(real: pd.DataFrame, prices: list[str], seed: int) -> pd.DataFrame:
    """Cours placebo : `sign[t]` multiplie le rendement logarithmique daté de t de toutes les colonnes de `prices`."""
    sign = pd.Series(np.random.default_rng(seed).choice([-1.0, 1.0], len(real)), index=real.index)
    out = real.copy()
    for c in prices:
        s = np.log(real[c].dropna())
        out[c] = np.exp(s.iloc[0] + (s.diff() * sign.reindex(s.index)).fillna(0).cumsum()).reindex(real.index)
    return out


# --- mondes placebo ----------------------------------------------------------------------------------------------------------------------

def export(work: Path, run_ids: list[str]) -> None:
    from patrick.config.schema import RunConfig
    from patrick.core import paths
    from patrick.data.sources.yfinance_source import clean_symbol
    from patrick.data.store import DataStore

    work.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(f"file:{Path(paths.db_path()).as_posix()}?mode=ro", uri=True)
    for i, run_id in enumerate(run_ids):
        snapshot, raw_config = conn.execute("SELECT snapshot_id, config_json FROM run WHERE run_id = ?", (run_id,)).fetchone()
        cfg = RunConfig.model_validate_json(raw_config)
        if i == 0:
            dump = cfg.model_dump(mode="json")
            (work / "base_config.json").write_text(json.dumps({k: dump[k] for k in CONFIG_KEYS}), encoding="utf-8")
        name = clean_symbol(cfg.objective.target_symbol)
        df = DataStore().load(cfg.objective.raw_cache_key(), snapshot_id=snapshot)
        df.to_parquet(work / f"{name}.parquet")
        (work / f"{name}.json").write_text(json.dumps({"objective": cfg.objective.model_dump(mode="json"), "universe": cfg.universe.model_dump(
            mode="json"), "run": run_id}), encoding="utf-8")
        cached = sorted(Path(paths.cache_dir()).rglob(f"*ohlc_{name}_*.parquet"))
        if cached:
            shutil.copy(cached[-1], work / f"ohlc_{name}.parquet")
        print(name, df.shape, "avec barres" if cached else "sans barres")
    conn.close()


def _seed(name: str, seed: int) -> int:
    """Tirages propres à chaque cible : deux cibles de même graine ne partagent pas leurs signes."""
    return seed + 1000 * (sum(map(ord, name)) % 997)


def worlds(work: Path, name: str, seeds: list[int]) -> None:
    tmp = work / f"tmp_{name}_{os.getpid()}"
    for d in ("store", "cache", "fc", "out"):
        (tmp / d).mkdir(parents=True)
    # avant tout import de `patrick` : la base et les caches réels ne sont jamais ouverts
    os.environ.update(PATRICK_DB_PATH=str(tmp / "p.db"), PATRICK_DATA_ROOT=str(tmp), PATRICK_STORE_ROOT=str(tmp / "store"),
                      PATRICK_CACHE_ROOT=str(tmp / "cache"), PATRICK_FEATURE_CACHE="0", PATRICK_FEATURE_CACHE_ROOT=str(tmp / "fc"),
                      PATRICK_PARAMETRIC_JOBS="1")
    warnings.filterwarnings("ignore")
    from patrick.data.sources.yfinance_source import clean_symbol
    from patrick.pipeline import engine

    meta = json.loads((work / f"{name}.json").read_text(encoding="utf-8"))
    base = json.loads((work / "base_config.json").read_text(encoding="utf-8"))
    real, bars = pd.read_parquet(work / f"{name}.parquet"), work / f"ohlc_{name}.parquet"
    target = clean_symbol(meta["objective"]["target_symbol"])
    quoted = ({clean_symbol(t) for t in meta["universe"]["yf_tickers"]} | {target}) - LEVELS | FRED_PRICES
    prices = [c for c in real.columns if c in quoted and (real[c].dropna() > 0).all()]
    ohlc = pd.read_parquet(bars) if bars.exists() else None
    engine.download_ohlc = lambda *a, **k: ohlc          # les volatilités de barres ne changent pas quand la barre est retournée
    _memoise_real_series(engine, set(prices))
    (work / "res").mkdir(exist_ok=True)
    try:
        for seed in seeds:
            if not (work / "res" / f"{name}_{seed}.parquet").exists():
                _one_world(engine, _config(base, meta, tmp), flip_signs(real, prices, _seed(name, seed)), target, tmp, work / "res" / f"{name}_{seed}.parquet")
            gc.collect()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _memoise_real_series(engine, prices: set[str]) -> None:
    """Les séries laissées réelles donnent les mêmes variables à chaque graine : calculées une seule fois."""
    memo: dict[tuple, pd.DataFrame] = {}

    def wrap(module, fname: str) -> None:
        original = getattr(module, fname)

        def wrapped(s, *a, **k):
            col = k.get("prefix")
            if col is None or col in prices:
                return original(s, *a, **k)
            key = (fname, col, hash(s.to_numpy(dtype=float).tobytes()), str(sorted((x, str(v)) for x, v in k.items() if x != "conn")))
            if key not in memo:
                memo[key] = original(s, *a, **k)
            return memo[key].copy()
        setattr(module, fname, wrapped)

    for module, fname in ((engine.technical, "build_technical_features"), (engine.spike, "build_spike_features_base"),
                          (engine.spike, "build_spike_features_parametric"), (engine.vol_models, "build_vol_model_features_base"),
                          (engine.vol_models, "build_vol_model_features_parametric")):
        wrap(module, fname)


def _config(base: dict, meta: dict, tmp: Path):
    """Réglages du run de référence, sans pré-criblage ni réglage d'hyperparamètres : six modèles par pli et par horizon."""
    from patrick.config.schema import RunConfig

    cfg = RunConfig.model_validate({
        **base, "name": "placebo", "universe": meta["universe"], "tuning": {"enabled": False}, "output": {"dir": str(tmp / "out"), "seed": 42},
        "objective": {**meta["objective"], "horizons": list(HORIZONS), "regimes": ["GLOBAL"], "task": "direction"},
        "selection": {**base["selection"], "n_features_grid": list(N_FEATURES), "screening_mode": "exhaustive"}})
    cfg.models.algos = list(ALGOS)
    cfg.validation.n_wf_folds, cfg.validation.holdout_months = 5, max(HOLDOUT_MONTHS.values())
    return cfg


def _one_world(engine, cfg, raw: pd.DataFrame, target: str, tmp: Path, out: Path) -> None:
    from patrick.tracking import db as trackdb

    t0 = time.time()
    raw = engine._align_raw(raw, cfg, resumed=cfg.objective.alignment.version > 0)
    conn = trackdb.connect(str(tmp / "p.db"))
    snapshot_id, config_hash, run_ids = engine._register_runs(conn, cfg, raw, 42, None)
    st = engine._RunState(config=cfg, conn=conn, raw=raw, target_col=target, seed=42, t0=t0, snapshot_id=snapshot_id, config_hash=config_hash,
                          run_ids=run_ids, all_dates_full=raw.index)
    st.universe = engine._FoldUniverse(raw, target, cfg)
    st.base_pool = engine.build_base_feature_pool(raw, cfg, target)
    engine._prepare_walkforward(st, time.time())
    engine._scan_walkforward(st)
    cv = pd.read_sql("SELECT t.run_id, t.algo, t.n_features N, p.fold_index fold, p.ts, p.y_true, p.p_up FROM prediction p "
                     "JOIN trial t USING(trial_id) WHERE p.split = 'test'", conn)
    cv["horizon"] = cv.pop("run_id").map({v: k for k, v in run_ids.items()})
    frames = [cv.assign(part="cv")]
    for h in HORIZONS:
        for algo in ALGOS:
            for n in N_FEATURES:
                best = {"horizon": h, "regime": "GLOBAL", "N": n, "sampler": cfg.sampler.candidates[0], "algo": algo}
                ev = engine._evaluate_holdout(conn, snapshot_id, st.pool_builder, target, st.feature_pool, cfg, st.all_dates_full, st.n_wf, best, 42,
                                              universe=st.universe, purpose="diagnostic", run_id=run_ids[h])
                if ev:
                    frames.append(pd.DataFrame({"algo": algo, "N": n, "fold": -1, "ts": ev["test_dates"], "y_true": ev["y_true"], "p_up": ev["p_up"],
                                                "horizon": h, "part": "holdout"}))
    preds = pd.concat(frames, ignore_index=True)
    preds["ts"], preds["y"] = pd.to_datetime(preds.ts), (preds.pop("y_true") >= 2).astype("int8")
    preds.to_parquet(out)
    conn.close()
    for p in tmp.glob("p.db*"):
        p.unlink()
    print(f"{out.stem} : {time.time() - t0:.0f} s, {len(st.feature_pool)} variables", flush=True)


# --- analyse -----------------------------------------------------------------------------------------------------------------------------

def cut_holdout(g: pd.DataFrame, horizon: int) -> pd.DataFrame:
    """Les premiers mois du holdout, à la durée que le pipeline donne à cet horizon."""
    return g[g.ts < g.ts.min() + pd.DateOffset(months=HOLDOUT_MONTHS[horizon])]


def bias(g: pd.DataFrame) -> dict[str, float]:
    """Un monde (cible x graine) = une observation : ses modèles et ses plis partagent le même tirage. `corrige` retire de la moyenne ce
    qu'expliquent deux grandeurs d'espérance nulle sans signal (AUC ancrée - 0,5 ; covariance brute) : même espérance, moins de bruit."""
    w = g.groupby(["cible", "graine"])[["auc", "ancree", "c1"]].mean().dropna()
    x, n = w.auc.to_numpy(), len(w)
    out = {"mondes": n, "auc": x.mean(), "ecart_type": x.std(ddof=1), "erreur_type": x.std(ddof=1) / n ** 0.5}
    if n > 5:
        design = np.column_stack([np.ones(n), w.ancree - 0.5, w.c1])
        beta, *_ = np.linalg.lstsq(design, x, rcond=None)
        resid = x - design @ beta
        out |= {"corrige": beta[0], "err_corrige": float(np.sqrt(np.linalg.pinv(design.T @ design)[0, 0] * (resid @ resid) / (n - 3)))}
    return out | {"ancree": w.ancree.mean(), "err_ancree": w.ancree.std(ddof=1) / n ** 0.5}


def _show(title: str, table: pd.DataFrame) -> None:
    print(f"\n== {title}\n{table.round(4).to_string()}", flush=True)


def analyse(work: Path) -> None:
    from patrick.validation.forecast_tests import delong_test
    from patrick.validation.pooled_signal import (
        causal_test,  # le rapport du 27/12 jugeait l'ancien test par décalage (ADR 0060)
    )

    pairs = (((("LightGBM", 5), ("XGBoost", 5))), (("XGBoost", 9), ("XGBoost", 5)), (("LogisticRegression", 9), ("XGBoost", 5)),
             (("LogisticRegression", 9), ("LightGBM", 9)))
    rows, duels, shifts = [], [], []
    for f in sorted((work / "res").glob("*.parquet")):
        if f.stem.startswith("mets_"):
            continue
        name, seed = f.stem.rsplit("_", 1)
        d = pd.read_parquet(f).sort_values("ts")
        d["ts"] = pd.to_datetime(d.ts)
        for (part, h, algo, n, fold), g in d.groupby(["part", "horizon", "algo", "N", "fold"]):
            g = cut_holdout(g, h) if part == "holdout" else g
            y, p = g.y.to_numpy(float), g.p_up.to_numpy(float)
            rows.append({"cible": name, "graine": seed, "part": part, "h": h, "algo": algo, "N": n, "auc": auc(y, p), "ancree": anchored_auc(y, p),
                         "c1": np.mean((p - 0.5) * (y - 0.5)), "famille": "arbres" if algo in TREES else "logistique"})
        for h, g in d[d.part == "holdout"].groupby("horizon"):
            wide = cut_holdout(g, h).pivot_table(index="ts", columns=["algo", "N"], values="p_up")
            y = g.groupby("ts").y.first().reindex(wide.index).to_numpy(float)
            if y.min() == y.max():
                continue
            for a, b in pairs:
                pa, pb = wide[a].to_numpy(), wide[b].to_numpy()
                o = delong_test(y, pa, pb, h=h)
                duels.append({"duel": f"{a[0]}-{a[1]} / {b[0]}-{b[1]}", "h": h, "ecart": auc(y, pa) - auc(y, pb), "z": o["z"], "p": o["p_value"]})
            for a in (("XGBoost", 5), ("LogisticRegression", 9)):
                shifts.append({"modele": a[0], "h": h, "faux": causal_test(y, wide[a].to_numpy(), h)["p_value"] < 0.05})
    r, q = pd.DataFrame(rows), pd.DataFrame(duels)
    for part in ("cv", "holdout"):
        sub = r[r.part == part]
        _show(f"{part}, tous modèles", pd.DataFrame({h: bias(g) for h, g in sub.groupby("h")}).T)
        _show(f"{part}, par famille", pd.DataFrame({k: bias(g) for k, g in sub.groupby(["famille", "h"])}).T)
        _show(f"{part}, moyenne par cible", sub.pivot_table(index="cible", columns="h", values="auc"))
    # le « champion » : meilleure moyenne des plis parmi les six modèles, puis son holdout
    cv = r[r.part == "cv"].groupby(["cible", "graine", "h", "algo", "N"]).auc.mean().reset_index()
    best = cv.loc[cv.groupby(["cible", "graine", "h"]).auc.idxmax()]
    m = best.merge(r[r.part == "holdout"].drop(columns=["part", "famille"]), on=["cible", "graine", "h", "algo", "N"], suffixes=("_cv", "_ho"))
    _show("gagnant de la validation croisée", m.groupby("h").agg(auc_cv=("auc_cv", "mean"), auc_holdout=("auc_ho", "mean"), sd_holdout=("auc_ho", "std"),
          part_au_dessus=("auc_ho", lambda x: (x > 0.5).mean()), q95_holdout=("auc_ho", lambda x: x.quantile(0.95))))
    q["premier_gagne"], q["net_premier"], q["net_second"] = q.ecart > 0, (q.z > 0) & (q.p < 0.10), (q.z < 0) & (q.p < 0.10)
    _show("duels sur le holdout (net : DeLong unilatéral à 5 %)", q.groupby(["duel", "h"]).agg(n=("ecart", "size"), ecart=("ecart", "mean"),
          err=("ecart", lambda x: x.std() / len(x) ** 0.5), premier_gagne=("premier_gagne", "mean"), net_premier=("net_premier", "mean"),
          net_second=("net_second", "mean")))
    _show("test par décalage : faux positifs à 5 %", pd.DataFrame(shifts).pivot_table(index="modele", columns="h", values="faux"))


# --- théorie : règles fixes sur des marches aléatoires -----------------------------------------------------------------------------------

def theory(n_worlds: int = 1000) -> None:
    rng = np.random.default_rng(0)
    out = []
    for months, rows in ((15, 315), (24, 504), (36, 750)):
        for h in HORIZONS:
            acc: dict[str, list[float]] = {k: [] for k in ("retour 60 j", "élan 60 j", "niveau bas", "retour 60 j, ancrée")}
            for _ in range(n_worlds):
                x = np.cumsum(rng.standard_normal(300 + rows + h))
                t = np.arange(300, 300 + rows)
                y, gain = x[t + h] > x[t], x[t] - x[t - 60]
                acc["retour 60 j"].append(auc(y, -gain))
                acc["élan 60 j"].append(auc(y, gain))
                acc["niveau bas"].append(auc(y, -x[t]))
                if len(acc["retour 60 j, ancrée"]) < 200:
                    acc["retour 60 j, ancrée"].append(anchored_auc(y, -gain))
            out.append({"mois": months, "h": h, **{k: np.nanmean(v) for k, v in acc.items()}})
    _show("règles fixes, sans apprentissage, sur marches aléatoires", pd.DataFrame(out).set_index(["mois", "h"]))


def main(argv: list[str]) -> int:
    match argv:
        case ["exporter", work, *runs] if runs:
            export(Path(work), runs)
        case ["monde", work, name, *seeds] if seeds:
            worlds(Path(work), name, [int(s) for s in seeds])
        case ["analyser", work]:
            analyse(Path(work))
        case ["theorie"]:
            theory()
        case _:
            print(__doc__)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
