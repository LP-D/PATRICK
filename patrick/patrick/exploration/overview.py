"""Vue d'ensemble de la page Exploration : courbes comparées d'une sélection et nuage de points d'un couple (fonctions pures sur un `Panel`).

Les statistiques sont calculées sur TOUTES les dates ; seules les courbes envoyées au navigateur sont allégées quand la sélection est
très grande (`step` > 1, signalé dans la réponse et affiché). Une série qui n'est pas un prix (niveau ≤ 0, ou traitée en différences)
n'a ni base 100, ni baisse depuis un plus haut, ni volatilité en pour cent : elle est écartée de la vue et nommée dans `skipped`."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from patrick.exploration.panel import Panel
from patrick.exploration.studies import clean

VIEWS = ("rebased", "level", "drawdown", "vol")
MAX_CELLS = 120_000                # points x séries envoyés au navigateur
MAX_SCATTER = 1500


def _is_price(pan: Panel, col: str) -> bool:
    return pan.transforms.get(col) in ("log", "simple") and bool((pan.levels[col] > 0).all())


def _step(n_rows: int, n_cols: int, cap: int = MAX_CELLS) -> int:
    return max(1, math.ceil(n_rows * max(1, n_cols) / cap))


def _thin(n: int, step: int) -> np.ndarray:
    """Un indice sur `step`, compté depuis la fin : la dernière date est toujours gardée."""
    return np.arange(n - 1, -1, -step)[::-1]


def curves(pan: Panel, view: str = "rebased", window: int = 60) -> dict:
    if view not in VIEWS:
        raise ValueError(f"vue inconnue : {view}")
    cols = list(pan.levels.columns)
    kept = cols if view == "level" else [c for c in cols if _is_price(pan, c)]
    if view == "vol" and window >= len(pan.returns):
        raise ValueError(f"Fenêtre trop longue : {window} périodes pour {len(pan.returns)} observations.")
    levels = pan.levels[kept]
    if view == "rebased":
        data = 100.0 * levels / levels.iloc[0] if kept else levels
    elif view == "drawdown":
        data = levels / levels.cummax() - 1.0
    elif view == "vol":
        data = (pan.returns[kept].rolling(window).std() * math.sqrt(pan.periods_per_year)).iloc[window - 1:]
    else:
        data = levels
    step = _step(len(data), len(kept))
    data = data.iloc[_thin(len(data), step)]
    years = (pan.levels.index[-1] - pan.levels.index[0]).days / 365.25
    rows = []
    for c in cols:
        row = {"symbol": c, "last": pan.levels[c].iloc[-1], "price": _is_price(pan, c), "total": None, "cagr": None, "vol": None, "max_drawdown": None}
        if row["price"]:
            growth = float(pan.levels[c].iloc[-1] / pan.levels[c].iloc[0])
            row.update(total=growth - 1.0, vol=float(pan.returns[c].std() * math.sqrt(pan.periods_per_year)),
                       cagr=growth ** (1.0 / years) - 1.0 if years >= 1.0 else None,          # sous un an, annualiser gonflerait le chiffre
                       max_drawdown=float((pan.levels[c] / pan.levels[c].cummax() - 1.0).min()))
        rows.append(row)
    return clean({
        "view": view, "window": window, "dates": [d.strftime("%Y-%m-%d") for d in data.index], "step": step, "n_obs": pan.n_obs,
        "series": [{"symbol": c, "values": [round(float(v), 6) if np.isfinite(v) else None for v in data[c]]} for c in kept],
        "skipped": [c for c in cols if c not in kept], "rows": rows,
    })


def scatter(pan: Panel, a: str, b: str, lag: int = 0) -> dict:
    """Rendement de B (axe vertical) contre celui de A, `lag` périodes plus tôt, avec la droite des moindres carrés."""
    if a == b:
        raise ValueError("Choisis deux actifs différents.")
    x, y = pan.returns[a].shift(lag), pan.returns[b]
    both = pd.concat([x, y], axis=1, keys=["x", "y"]).dropna()
    if len(both) < 30:
        raise ValueError(f"Seulement {len(both)} points : il en faut au moins 30.")
    slope = intercept = corr = None
    if both["x"].std() > 0 and both["y"].std() > 0:
        slope, intercept = (float(v) for v in np.polyfit(both["x"], both["y"], 1))
        corr = float(both["x"].corr(both["y"]))
    step = _step(len(both), 1, MAX_SCATTER)
    shown = both.iloc[_thin(len(both), step)]
    return clean({
        "a": a, "b": b, "lag": lag, "x": [round(float(v), 6) for v in shown["x"]], "y": [round(float(v), 6) for v in shown["y"]],
        "dates": [d.strftime("%Y-%m-%d") for d in shown.index], "slope": slope, "intercept": intercept, "corr": corr,
        "r2": None if corr is None else corr ** 2, "n_obs": len(both), "n_shown": len(shown),
        "pct_a": pan.transforms.get(a) != "diff", "pct_b": pan.transforms.get(b) != "diff",
    })
