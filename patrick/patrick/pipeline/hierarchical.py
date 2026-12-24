"""QT36 : un modèle par actif, rapproché du modèle de sa classe d'actifs (indices américains, change, crypto...). ÉTUDE hors ligne, pas un algorithme de la grille.

    python -m patrick.pipeline.hierarchical --horizon 21

Un actif seul a peu d'observations indépendantes à un horizon long ; toute sa classe en a davantage, mais ses actifs ne se comportent pas tous
pareil. Ici chaque actif garde sa logistique, dont les coefficients sont tirés vers ceux de la classe avec une force `shrink` : 0 = chacun pour
soi, très grande = un seul modèle par classe. La force est choisie sur la fin de l'entraînement, jamais sur le bloc de test.

Les variables sont les mêmes pour tous et ne lisent que le cours de l'actif (rendements, volatilité, écart au plus haut). Lecture seule d'un
instantané du magasin ; rien n'est enregistré."""
from __future__ import annotations

import argparse
import math

import numpy as np
import pandas as pd

SHRINK_GRID = (0.003, 0.03, 0.3, 3.0)           # par observation
BASE_RIDGE = 0.01
RETURN_WINDOWS = (5, 21, 63, 252)
MIN_CLASS = 4


def features(price: pd.Series) -> pd.DataFrame:
    """Variables communes à tous les actifs, sans unité, lues sur les cours passés."""
    x = np.log(price.where(price > 0))
    r = x.diff()
    vol = r.rolling(63).std()
    out = {f"mom_{w}": x.diff(w) / (vol * math.sqrt(w)) for w in RETURN_WINDOWS}
    calm = r.rolling(21).std()
    out["vol_ratio"] = np.log(calm.where(calm > 0) / r.rolling(252).std())
    out["drawdown"] = (x - x.rolling(252).max()) / (vol * math.sqrt(252))
    return pd.DataFrame(out).replace([np.inf, -np.inf], np.nan).clip(-5, 5)


def fit_logit(X: np.ndarray, y: np.ndarray, centre: np.ndarray, pull: float, steps: int = 25) -> np.ndarray:
    """Logistique pénalisée par `pull * n / 2 * |b - centre|²`, constante comprise (Newton ; le problème est convexe)."""
    b, n = centre.copy(), len(y)
    for _ in range(steps):
        p = 1 / (1 + np.exp(-np.clip(X @ b, -30, 30)))
        gradient = X.T @ (p - y) + pull * n * (b - centre)
        hessian = (X * (p * (1 - p))[:, None]).T @ X + pull * n * np.eye(X.shape[1])
        step = np.linalg.solve(hessian, gradient)
        b = b - step
        if np.abs(step).max() < 1e-8:
            break
    return b


def fit_class(panels: dict[str, tuple[np.ndarray, np.ndarray]], shrink: float) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    """`(coefficients de la classe, {actif: coefficients})`. Chaque actif pèse autant dans le modèle de classe, quelle que soit sa longueur."""
    size = min(len(y) for _, y in panels.values())
    X = np.vstack([x[-size:] for x, _ in panels.values()])
    y = np.concatenate([t[-size:] for _, t in panels.values()])
    pooled = fit_logit(X, y, np.zeros(X.shape[1]), BASE_RIDGE)
    return pooled, {k: fit_logit(x, t, pooled, shrink) for k, (x, t) in panels.items()}


def _auc(y: np.ndarray, score: np.ndarray) -> float | None:
    from sklearn.metrics import roc_auc_score
    return float(roc_auc_score(y, score)) if 0 < y.mean() < 1 else None


def _mean(values) -> float:
    kept = [v for v in values if v is not None]
    return float(np.mean(kept)) if kept else float("nan")


def walk_forward(prices: pd.DataFrame, horizon: int, folds: int = 5) -> list[dict]:
    """AUC de direction de chaque actif et de chaque pli pour les trois modèles. Une purge d'un horizon sépare toujours ajustement et test."""
    data = {}
    for name in prices.columns:
        p = prices[name].where(prices[name] > 0)
        frame = features(p)
        frame["y"] = (p.shift(-horizon) > p).astype(float).where(p.shift(-horizon).notna())
        data[name] = frame.dropna()
    dates = prices.index
    cuts = np.linspace(len(dates) // 2, len(dates), folds + 1).astype(int)
    rows = []
    for k in range(folds):
        start, stop = cuts[k], cuts[k + 1]
        train_end, inner = dates[start - horizon - 1], int(start * 0.8)
        panels, tests, scales = {}, {}, {}
        for name, frame in data.items():
            train, test = frame[frame.index <= train_end], frame[(frame.index >= dates[start]) & (frame.index < dates[stop - 1])]
            if len(train) < 500 or len(test) < 60:
                continue
            X = train.drop(columns="y").to_numpy()
            scales[name] = (X.mean(axis=0), X.std(axis=0) + 1e-12)
            panels[name], tests[name] = (_design(X, scales[name]), train["y"].to_numpy()), test
        if len(panels) < MIN_CLASS:
            continue
        # force choisie à l'intérieur de l'entraînement : ajustée jusqu'à `inner`, jugée sur la suite, un horizon plus loin
        fit_part = {n: (X[data[n].index[:len(y)] <= dates[inner - horizon - 1]], y[data[n].index[:len(y)] <= dates[inner - horizon - 1]])
                    for n, (X, y) in panels.items()}
        judge = {n: (X[data[n].index[:len(y)] >= dates[inner]], y[data[n].index[:len(y)] >= dates[inner]]) for n, (X, y) in panels.items()}
        usable = [n for n in panels if len(fit_part[n][1]) >= 250 and len(judge[n][1]) >= 60]
        best = SHRINK_GRID[-1]
        if len(usable) >= MIN_CLASS:
            scores = []
            for shrink in SHRINK_GRID:
                _, own = fit_class({n: fit_part[n] for n in usable}, shrink)
                scores.append(_mean(_auc(judge[n][1], judge[n][0] @ own[n]) for n in usable))
            best = SHRINK_GRID[int(np.nanargmax(scores))]
        pooled, own = fit_class(panels, best)
        for name, test in tests.items():
            X, y = _design(test.drop(columns="y").to_numpy(), scales[name]), test["y"].to_numpy()
            alone = fit_logit(*panels[name], np.zeros(X.shape[1]), BASE_RIDGE)
            rows.append({"asset": name, "fold": k + 1, "shrink": best, "alone": _auc(y, X @ alone), "class": _auc(y, X @ pooled),
                         "hierarchical": _auc(y, X @ own[name])})
    return rows


def _design(X: np.ndarray, scale: tuple[np.ndarray, np.ndarray]) -> np.ndarray:
    return np.column_stack([np.ones(len(X)), (X - scale[0]) / scale[1]])


def compare(rows: list[dict]) -> dict[str, float]:
    """AUC moyennes et écart du modèle hiérarchique à chacun des deux autres, avec une erreur-type prise ENTRE PLIS : les actifs d'une classe
    bougent ensemble, un pli est donc la vraie unité d'observation."""
    frame = pd.DataFrame(rows)
    if frame.empty:
        return {}
    per_fold = frame.groupby("fold")[["alone", "class", "hierarchical"]].mean()
    out = {name: float(per_fold[name].mean()) for name in per_fold}
    for other in ("alone", "class"):
        gap = per_fold["hierarchical"] - per_fold[other]
        out[f"gain_vs_{other}"] = float(gap.mean())
        out[f"se_vs_{other}"] = float(gap.std(ddof=1) / math.sqrt(len(gap))) if len(gap) > 1 else float("nan")
    return out


def main(argv: list[str] | None = None) -> None:
    from patrick.data.session_calendar import classify_asset_class
    from patrick.data.sources.yfinance_source import clean_symbol
    from patrick.data.store import DataStore
    from patrick.webapp import forms

    parser = argparse.ArgumentParser(description="Modèle hiérarchique par classe d'actifs, comparé au modèle seul et au modèle de classe.")
    parser.add_argument("--horizon", type=int, default=21)
    parser.add_argument("--snapshot-of", default="^GSPC", help="cible dont le dernier instantané fournit les cours de l'univers")
    args = parser.parse_args(argv)
    raw = DataStore().load(f"raw_{args.snapshot_of}")
    groups: dict[str, list[str]] = {}
    for symbol in dict.fromkeys([args.snapshot_of, *forms.universe_excluding(args.snapshot_of)[0]]):
        if clean_symbol(symbol) in raw.columns:
            groups.setdefault(classify_asset_class(symbol), []).append(clean_symbol(symbol))
    print(f"cours de l'instantané de {args.snapshot_of}, {raw.index[0].date()} -> {raw.index[-1].date()}, horizon {args.horizon} j")
    for name, members in sorted(groups.items()):
        if len(members) < MIN_CLASS or name == "volatility_index":
            continue
        got = compare(walk_forward(raw.loc[raw.index.dayofweek < 5, members], args.horizon))
        if got:
            print(f"{name:<24} {len(members):>3} actifs : seul {got['alone']:.4f}, classe {got['class']:.4f}, hiérarchique {got['hierarchical']:.4f} ; "
                  f"écart à « seul » {got['gain_vs_alone']:+.4f} ± {got['se_vs_alone']:.4f}, à « classe » {got['gain_vs_class']:+.4f} ± {got['se_vs_class']:.4f}")


if __name__ == "__main__":
    main()
