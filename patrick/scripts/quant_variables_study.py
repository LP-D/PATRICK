"""Mesure des 25 familles FE1 à FE25 (protocole et résultats : docs/research/quant-3-variables-2026-12-26.md). Aucun code du pipeline n'est touché.

    python scripts/quant_variables_study.py data  DOSSIER        copie les cours du cache local (lecture seule), télécharge les volumes
    python scripts/quant_variables_study.py run   DOSSIER CIBLE  prédictions hors échantillon d'une cible, avec et sans chaque famille
    python scripts/quant_variables_study.py stats DOSSIER        écarts d'AUC, intervalles par blocs, correction de Holm

Rien n'est écrit hors de DOSSIER. `run` prend quelques minutes par cible, sur deux fils au plus."""
from __future__ import annotations

import math
import os
import sys
import time
import warnings
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")

import numpy as np
import pandas as pd
from scipy.stats import norm
from sklearn.linear_model import LogisticRegression

from patrick.core import paths
from patrick.data.session_calendar import (
    CURRENT_SESSION_RULE,
    is_yahoo_fx_pair,
    session_lag_days,
)
from patrick.data.sources.yfinance_source import clean_symbol
from patrick.features import (
    calendar,
    cycle_timing,
    daily_liquidity,
    long_cycle,
    market_link,
    market_network,
    momentum_shape,
    neutralize,
    path_signature,
    path_topology,
    technical,
    vol_texture,
)

warnings.filterwarnings("ignore")
TARGETS = ["^GSPC", "^FCHI", "AAPL", "JPM", "MC.PA", "EURUSD=X", "USDJPY=X", "GC=F", "CL=F", "TLT", "HYG", "BTC-USD"]
OTHERS = ["^GDAXI", "^FTSE", "^N225", "EEM", "IEF", "LQD", "SI=F", "HG=F", "GBPUSD=X",
          "XLK", "XLF", "XLE", "XLV", "XLI", "XLP", "XLU", "XLY", "XLB"]
END, FIRST_TEST_YEAR, MIN_TRAIN = pd.Timestamp("2025-09-30"), 2010, 1000
HORIZONS = (5, 20)
MARKET = {t: "^GSPC" for t in TARGETS} | {"^GSPC": "EEM", "MC.PA": "^FCHI", "^FCHI": "^GDAXI"}
SECTOR = {"AAPL": "XLK", "JPM": "XLF"}
CLASSES = {"equity": "^GSPC", "rates": "IEF", "credit": "LQD", "metal": "GC=F", "oil": "CL=F", "fx": "EURUSD=X"}
CLOUD = ["^GSPC", "^GDAXI", "^FTSE", "^N225"]
NEUTRAL_FACTORS = {"equity": ["^GSPC", "^GDAXI", "^N225", "EEM"], "rates": ["TLT", "IEF", "LQD"], "commodity": ["GC=F", "CL=F", "HG=F"]}
N_CODES, BLOCK_DAYS, DRAWS, SEED = 25, 60, 2000, 0
CODES = {"FE1": "Plus haut de 52 semaines", "FE2": "Momentum résiduel", "FE3": "Continuité de l'information", "FE4": "Accélération", "FE5": "Effet MAX",
         "FE6": "Bêta de baisse et de hausse", "FE7": "Co-asymétrie", "FE8": "Dépendance de queue", "FE9": "Écart achat-vente", "FE10": "Lambda de Kyle",
         "FE11": "Volume anormal", "FE12": "Accord prix-volume", "FE13": "Même mois", "FE14": "Cycle d'échéance", "FE15": "Avance-retard",
         "FE16": "Entropie de transfert", "FE17": "Centralité", "FE18": "Absorption", "FE19": "Turbulence", "FE20": "Rugosité de la volatilité",
         "FE21": "Volatilité de la volatilité, levier", "FE22": "Signature", "FE23": "Homologie persistante", "FE24": "Temps depuis événement",
         "FE25": "Neutralisation", "bruit": "Témoin : quatre colonnes de bruit"}


def prepare(folder: Path) -> None:
    import yfinance as yf

    folder.mkdir(parents=True, exist_ok=True)
    for s in [*TARGETS, *OTHERS]:
        frame = pd.read_parquet(paths.cache_dir() / f"ohlc_{clean_symbol(s)}_2000-01-01.parquet")
        frame.index = pd.DatetimeIndex(frame.index).tz_localize(None).normalize()
        if s in TARGETS:
            got = yf.download(s, start="2000-01-01", progress=False, auto_adjust=True, threads=False)
            if isinstance(got.columns, pd.MultiIndex):
                got = got.droplevel(1, axis=1)
            got.index = pd.DatetimeIndex(got.index).tz_localize(None).normalize()
            frame["Volume"] = got["Volume"].reindex(frame.index) if len(got) else np.nan
        frame = frame[~frame.index.duplicated(keep="last")].sort_index().loc[:END]
        frame.to_parquet(folder / f"{clean_symbol(s)}.parquet")
        print(s, frame.shape, frame.index[0].date(), frame.index[-1].date(), flush=True)


def aligned_prices(folder: Path, target: str, index: pd.DatetimeIndex) -> pd.DataFrame:
    """Log des clôtures de tout le panel aux dates de la cible, retardées d'une barre quand elles suivent la clôture de la cible."""
    cols = {}
    for s in [*TARGETS, *OTHERS]:
        c = pd.read_parquet(folder / f"{clean_symbol(s)}.parquet")["Close"]
        c = np.log(c.where(c > 0)).dropna()
        c = c.reindex(c.index.union(index)).ffill(limit=5).reindex(index)
        cols[s] = c if s == target else c.shift(session_lag_days(s, "yfinance", target, "yfinance", CURRENT_SESSION_RULE))
    return pd.DataFrame(cols)


def reference(price: pd.Series) -> pd.DataFrame:
    return pd.concat([technical.build_technical_features(price, "px"), long_cycle.build_long_cycle_features(price, "px"),
                      calendar.build_calendar_features(pd.DatetimeIndex(price.index), "px")], axis=1)


def families(target: str, bars: pd.DataFrame, logs: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Toutes les familles qui ne dépendent pas du pli. FE15 est construite dans la boucle des plis."""
    x = logs[target]
    r = logs.diff()
    y, m = r[target], r[MARKET[target]]
    sector = r[SECTOR[target]] if target in SECTOR else None
    if is_yahoo_fx_pair(target):                                                # barre datée d = début de la journée d : extrêmes connus le lendemain
        bars = bars.shift(1)
    volume = bars["Volume"] if daily_liquidity.has_volume(bars.loc["2010":]) else None
    out: dict[str, dict[str, pd.Series]] = {
        "FE1": momentum_shape.high_52w(x), "FE3": momentum_shape.information_continuity(x), "FE4": momentum_shape.acceleration(x),
        "FE5": momentum_shape.max_effect(x), "FE2": market_link.residual_momentum(y, m, sector), "FE6": market_link.split_beta(y, m),
        "FE7": market_link.coskewness(y, m), "FE8": market_link.tail_dependence(y, m), "FE9": daily_liquidity.effective_spread(bars),
        "FE13": cycle_timing.same_month(x), "FE14": cycle_timing.expiry_cycle(x), "FE24": cycle_timing.since_event(x),
        "FE16": market_network.transfer_entropy(y, {k: r[s] for k, s in CLASSES.items() if s != target}),
        "FE17": market_network.centrality(r, target), "FE18": market_network.absorption(r), "FE19": market_network.turbulence(r),
        "FE20": vol_texture.roughness(bars["High"], bars["Low"]), "FE21": vol_texture.vol_dynamics(x),
        "FE22": path_signature.path_signature(x, volume), "FE23": path_topology.persistence(r[CLOUD]),
    }
    if volume is not None:
        out |= {"FE10": daily_liquidity.kyle_lambda(bars), "FE11": daily_liquidity.abnormal_volume(bars), "FE12": daily_liquidity.volume_agreement(bars)}
    own = reference(np.exp(x)).filter(regex=r"ret_|zscore_|vs_ma|vol_|rsi")
    others = {g: [reference(np.exp(logs[s])) for s in members if s != target] for g, members in NEUTRAL_FACTORS.items()}
    out["FE25"] = {f"neutral_{c}": neutralize.neutralize(own[c], pd.DataFrame({g: sum(f[c] for f in fs) / len(fs) for g, fs in others.items()}))
                   for c in own}
    rng, noise = np.random.default_rng(SEED), {}
    for k in range(4):
        e, z = rng.normal(size=len(x)), np.zeros(len(x))
        for t in range(1, len(x)):
            z[t] = 0.95 * z[t - 1] + e[t]
        noise[f"noise{k}"] = pd.Series(z, index=x.index)
    out["bruit"] = noise
    return {k: pd.DataFrame(v, index=x.index).replace([np.inf, -np.inf], np.nan) for k, v in out.items()}


def fit_predict(train: np.ndarray, label: np.ndarray, test: np.ndarray, trees: bool) -> np.ndarray:
    if trees:
        from lightgbm import LGBMClassifier

        model = LGBMClassifier(n_estimators=60, learning_rate=0.05, num_leaves=7, min_child_samples=100, colsample_bytree=0.5, subsample=0.7,
                               subsample_freq=1, n_jobs=2, random_state=SEED, verbose=-1)
        return np.asarray(model.fit(train, label).predict_proba(test))[:, 1]
    middle = np.nan_to_num(np.nanmedian(train, axis=0))
    train, test = np.where(np.isfinite(train), train, middle), np.where(np.isfinite(test), test, middle)
    mean, sd = train.mean(axis=0), train.std(axis=0)
    sd = np.where(sd > 1e-12, sd, 1.0)
    model = LogisticRegression(C=0.01, max_iter=500).fit(np.clip((train - mean) / sd, -5, 5), label)
    return model.predict_proba(np.clip((test - mean) / sd, -5, 5))[:, 1]


def run(folder: Path, target: str) -> None:
    start = time.time()
    bars = pd.read_parquet(folder / f"{clean_symbol(target)}.parquet")
    index = pd.DatetimeIndex(bars.index)
    logs = aligned_prices(folder, target, index)
    base, sets = reference(np.exp(logs[target])), families(target, bars, logs)
    returns = logs.diff()
    print(f"{target} : {len(sets)} familles en {time.time() - start:.0f} s", flush=True)
    rows = []
    for h in HORIZONS:
        ahead = logs[target].shift(-h) - logs[target]
        label = (ahead > 0).astype(int)
        for year in range(FIRST_TEST_YEAR, END.year + 1):
            test = np.flatnonzero((index.year == year) & ahead.notna())
            if not len(test) or test[0] - h < MIN_TRAIN:
                continue
            train = np.arange(252, test[0] - h)                         # purge : la dernière étiquette d'entraînement s'arrête avant le test
            train = train[ahead.notna().to_numpy()[train]]
            leaders = market_network.select_leaders(returns, target, index[test[0] - 1], h)
            now = {**sets, "FE15": pd.DataFrame(market_network.lead_lag(returns, leaders), index=index)}
            for code, extra in {"base": None, **now}.items():
                full = base if extra is None else pd.concat([base, extra], axis=1)
                values = full.to_numpy(dtype=float)
                for trees in (False, True):
                    p = fit_predict(values[train], label.to_numpy()[train], values[test], trees)
                    rows.append(pd.DataFrame({"date": index[test], "y": label.to_numpy()[test], "p": p, "h": h, "code": code,
                                              "model": "lgbm" if trees else "logit"}))
    pd.concat(rows).assign(target=target).to_parquet(folder / f"pred_{clean_symbol(target)}.parquet")
    print(f"{target} : fini en {time.time() - start:.0f} s", flush=True)


def block_auc(y: np.ndarray, p: np.ndarray, block: np.ndarray, draws: np.ndarray) -> np.ndarray:
    """AUC de chaque tirage de blocs `[tirage, bloc]` ; les ex æquo comptent pour moitié. L'AUC est une forme quadratique des poids des blocs :
    la table des paires (hausse du bloc i, baisse du bloc j) bien classées se calcule une seule fois."""
    order = np.argsort(p, kind="stable")
    y, p, member = y[order] > 0, p[order], np.eye(draws.shape[1])[block[order]]
    starts = np.flatnonzero(np.r_[True, np.diff(p) > 0])
    neg = np.add.reduceat(member * ~y[:, None], starts, axis=0)
    pos = np.add.reduceat(member * y[:, None], starts, axis=0)
    pairs = pos.T @ (np.cumsum(neg, axis=0) - neg / 2)
    return ((draws @ pairs) * draws).sum(axis=1) / ((draws @ pos.sum(axis=0)) * (draws @ neg.sum(axis=0)))


def stats(folder: Path) -> None:
    rng = np.random.default_rng(SEED)
    first = pd.Timestamp(f"{FIRST_TEST_YEAR}-01-01")
    n_blocks = math.ceil(((END - first).days + 1) / BLOCK_DAYS)
    draws = np.stack([np.bincount(rng.integers(0, n_blocks, n_blocks), minlength=n_blocks) for _ in range(DRAWS)]).astype(float)
    draws = np.concatenate([np.ones((1, n_blocks)), draws])                     # ligne 0 : l'échantillon réel
    cells, levels = {}, []
    for target in TARGETS:
        pred = pd.read_parquet(folder / f"pred_{clean_symbol(target)}.parquet")
        for (model, h), part in pred.groupby(["model", "h"]):
            groups = {c: g.sort_values("date") for c, g in part.groupby("code")}
            block = ((groups["base"]["date"] - first).dt.days // BLOCK_DAYS).to_numpy()
            ref = block_auc(groups["base"]["y"].to_numpy(), groups["base"]["p"].to_numpy(), block, draws)
            levels.append({"model": model, "h": h, "target": target, "auc": ref[0]})
            for code, g in groups.items():
                if code != "base":
                    cells[model, code, target, h] = block_auc(g["y"].to_numpy(), g["p"].to_numpy(), block, draws) - ref
        print(target, flush=True)
    level = pd.DataFrame(levels)
    print(level.pivot_table(index="target", columns=["model", "h"], values="auc").round(4).to_string())
    rows = []
    for model in ("logit", "lgbm"):
        for code in CODES:
            keys = [k for k in cells if k[0] == model and k[1] == code]
            whole = np.mean([cells[k] for k in keys], axis=0)
            per = {h: np.mean([cells[k] for k in keys if k[3] == h], axis=0) for h in HORIZONS}
            se = whole[1:].std(ddof=1)
            rows.append({"model": model, "code": code, "targets": len({k[2] for k in keys}), "delta": whole[0], "se": se,
                         "low95": whole[0] - 1.96 * se, "high95": whole[0] + 1.96 * se, "high998": whole[0] + norm.isf(0.05 / N_CODES / 2) * se,
                         "p": norm.sf(whole[0] / se), **{f"delta{h}": per[h][0] for h in HORIZONS},
                         "positive": sum(cells[k][0] > 0 for k in keys), "cells": len(keys)})
    table = pd.DataFrame(rows)
    table["holm"] = np.nan
    for model in ("logit", "lgbm"):
        mine = table[(table["model"] == model) & (table["code"] != "bruit")].sort_values("p")
        table.loc[mine.index, "holm"] = np.minimum(1, np.maximum.accumulate(mine["p"].to_numpy() * np.arange(len(mine), 0, -1)))
    table.to_csv(folder / "stats.csv", index=False)
    pd.Series({"|".join(map(str, k)): v[0] for k, v in cells.items()}).to_csv(folder / "cells.csv")
    print(table.round(5).to_string())


if __name__ == "__main__":
    where = Path(sys.argv[2])
    if sys.argv[1] == "data":
        prepare(where)
    elif sys.argv[1] == "run":
        run(where, sys.argv[3])
    else:
        stats(where)
