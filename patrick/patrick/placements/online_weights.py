"""Portefeuille universel de Cover (1991) et gradient exponentiel de Helmbold et al. (1998) (AL15).

Deux règles sans modèle : elles garantissent de ne pas finir trop loin du meilleur mélange constant choisi APRÈS coup, quels que soient les cours.
La garantie ne dit rien du meilleur support, et elle est démontrée sans frais.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def universal_weights(R: pd.DataFrame, samples: int = 4000, seed: int = 0) -> pd.DataFrame:
    """Poids au début de chaque ligne : moyenne des mélanges constants, pondérée par leur richesse passée (tirages uniformes sur le simplexe)."""
    X = 1 + R.to_numpy(dtype=float)
    mixes = np.random.default_rng(seed).dirichlet(np.ones(X.shape[1]), samples)
    wealth = np.cumsum(np.log(X @ mixes.T), axis=0)
    before = np.vstack([np.zeros(samples), wealth[:-1]])
    share = np.exp(before - before.max(axis=1, keepdims=True))
    return pd.DataFrame(share @ mixes / share.sum(axis=1, keepdims=True), index=R.index, columns=R.columns)


def gradient_weights(R: pd.DataFrame, rate: float = 0.05) -> pd.DataFrame:
    """Gradient exponentiel : chaque poids est multiplié par `exp(rate × rendement relatif)`. `rate` = 0,05 : valeur de l'article."""
    X = 1 + R.to_numpy(dtype=float)
    w = np.full(X.shape[1], 1 / X.shape[1])
    out = []
    for x in X:
        out.append(w)
        g = rate * x / (w @ x)
        w = w * np.exp(g - g.max())
        w = w / w.sum()
    return pd.DataFrame(out, index=R.index, columns=R.columns)
