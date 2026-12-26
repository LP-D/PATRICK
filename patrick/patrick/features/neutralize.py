"""Neutralisation d'une variable (FE25, lot 3 des 200 idées quant, 26/12/2026) : ce qu'il en reste une fois retirés des facteurs communs.
NON BRANCHÉ.

Le momentum d'une action monte avec celui de tout le marché ; son résidu dit ce qui lui est propre. La régression est refaite à chaque date sur
la seule fenêtre passée : une régression sur toute la série laisserait l'avenir choisir les coefficients d'hier."""
from __future__ import annotations

import numpy as np
import pandas as pd

NEUTRAL_WINDOW = 252
RIDGE = 1e-3
WINDOWS = {"neutralize": NEUTRAL_WINDOW}            # à ajouter à la profondeur de la variable neutralisée


def neutralize(variable: pd.Series, factors: pd.DataFrame, window: int = NEUTRAL_WINDOW) -> pd.Series:
    """Résidu en t de la régression (avec constante) de `variable` sur `factors` sur la fenêtre finissant en t, en écarts-types des résidus.
    Une faible pénalité, relative à la variance de chaque facteur, évite les coefficients démesurés de facteurs presque confondus."""
    y, x = variable.to_numpy(dtype=float), factors.to_numpy(dtype=float)
    out = np.full(len(y), np.nan)
    if len(y) >= window and x.shape[1]:
        whole = np.concatenate([x, y[:, None]], axis=1)
        whole[~np.isfinite(whole).all(axis=1)] = np.nan
        blocks = np.lib.stride_tricks.sliding_window_view(whole, window, axis=0)     # [date, colonne, séance]
        ends = np.flatnonzero(np.isfinite(blocks).all(axis=(1, 2)))
        for some in np.array_split(ends, max(1, len(ends) // 1000)):
            z = blocks[some] - blocks[some].mean(axis=2, keepdims=True)
            fx, fy = z[:, :-1], z[:, -1:]
            gram = fx @ fx.transpose(0, 2, 1)
            diag = np.einsum("nii->ni", gram)
            gram = gram + np.einsum("ni,ij->nij", RIDGE * diag + 1e-18, np.eye(x.shape[1]))
            beta = np.linalg.solve(gram, fx @ fy.transpose(0, 2, 1))
            rest = (fy - beta.transpose(0, 2, 1) @ fx)[:, 0]
            sd = np.sqrt((rest ** 2).mean(axis=1))
            scale = np.sqrt((fy[:, 0] ** 2).mean(axis=1))
            out[some + window - 1] = np.where(sd > 1e-9 * (scale + 1e-300), rest[:, -1] / np.where(sd > 0, sd, 1.0), 0.0)
    return pd.Series(out, index=variable.index)
