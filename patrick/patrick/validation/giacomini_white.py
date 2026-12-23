"""I6 (200 idées, 2026-12-08) : test d'aptitude prédictive CONDITIONNELLE de Giacomini et White (2006), en complément du
Diebold-Mariano.

Le DM demande si, EN MOYENNE, le modèle perd moins que sa baseline. Le GW demande si l'écart de perte est prévisible avec ce que l'on
savait au moment de prévoir : ici une constante et l'écart de perte de la prévision précédente déjà jugée (`h` lignes plus tôt), plus,
en option, des variables d'état (régime de volatilité, par exemple). Un GW significatif quand le DM ne l'est pas : l'avantage du modèle
existe dans certains états et s'inverse dans d'autres (`slope` > 0 : un avantage récent tend à durer).

Statistique : `n · Z̄' Ω⁻¹ Z̄` avec `Z_t = h_{t-τ} · d_t`, `Ω` covariance de long terme de `Z_t` (Newey-West, `h - 1` retards), loi du χ² à
`q` degrés de liberté (`q` = nombre d'instruments). Même règle de testabilité que le DM (`MIN_BLOCKS_PER_HORIZON` blocs de `h` lignes) :
en deçà, pas de verdict (NaN), jamais une p-value optimiste."""
from __future__ import annotations

import numpy as np

from patrick.core.lazy import lazy_module
from patrick.validation.diebold_mariano import MIN_BLOCKS_PER_HORIZON

# A48 (200 idées, 2026-12-09) : scipy chargé au premier calcul, pas à l'import (démarrage de l'application).
stats = lazy_module("scipy.stats")

MIN_ROWS = 20


def _newey_west(z: np.ndarray, lags: int) -> np.ndarray:
    """Covariance de long terme des colonnes de `z` (n x q), poids de Bartlett, autour de la moyenne."""
    n = len(z)
    c = z - z.mean(axis=0)
    omega = c.T @ c / n
    for k in range(1, min(lags, n - 1) + 1):
        g = c[k:].T @ c[:-k] / n
        omega += (1 - k / (lags + 1)) * (g + g.T)
    return omega


def giacomini_white(loss_a, loss_b, h: int = 1, instruments=None, window: int = 20) -> dict:
    """`loss_a` : pertes du modèle, `loss_b` : pertes de la baseline, alignées ligne à ligne dans l'ordre du temps. `h` : horizon (une
    prévision n'est jugée que `h` lignes plus tard : l'instrument est l'écart de perte `h` lignes avant). `instruments` : variables d'état
    supplémentaires (n x k), connues à la date de la prévision.

    `{"gw_stat", "p_value", "n_obs", "q", "slope", "untestable_reason"?}` ; `slope` : coefficient de l'écart de perte passé dans la
    régression de l'écart de perte sur les instruments."""
    d = np.asarray(loss_a, dtype=float) - np.asarray(loss_b, dtype=float)
    h = max(int(h), 1)
    n_all = len(d)
    nan = {"gw_stat": np.nan, "p_value": np.nan, "n_obs": n_all // h, "q": None, "slope": np.nan}
    if h > 1 and n_all < MIN_BLOCKS_PER_HORIZON * h:
        return {**nan, "untestable_reason": "horizon_too_long"}
    # Une ligne sur `h` : à l'horizon h, deux lignes voisines partagent h - 1 séances ; une sur h ne se recouvre plus (Newey-West sur
    # les lignes qui se chevauchent laissait le test rejeter 15 à 18 % du temps à 5 % sous H0, simulation du 2026-12-08).
    extra = None if instruments is None else np.asarray(instruments, dtype=float).reshape(n_all, -1)
    d = d[::h]
    extra = None if extra is None else extra[::h]
    m = len(d)
    window = max(1, min(int(window), m // 4))        # fenêtre raccourcie sur un court échantillon (peu de lignes sans recouvrement)
    if m - window < MIN_ROWS:
        return {**nan, "untestable_reason": "too_few_observations"}
    # instrument : moyenne des `window` derniers écarts déjà jugés (un seul écart 0/1 est trop bruité pour révéler un régime)
    past = np.convolve(d, np.ones(window) / window, "valid")          # past[k] = moyenne de d[k : k + window]
    target = d[window:]
    cols = [np.ones(len(target)), past[:-1]]
    if extra is not None:
        cols += [extra[window - 1:-1, j] for j in range(extra.shape[1])]
    H = np.column_stack(cols)
    keep = np.isfinite(H).all(axis=1) & np.isfinite(target)
    H, target = H[keep], target[keep]
    n = len(target)
    if n < MIN_ROWS:
        return {**nan, "n_obs": n, "untestable_reason": "too_few_observations"}
    # instruments constants (une colonne sans variation hors la constante) : retirés, sinon Ω est singulière
    varying = [0] + [j for j in range(1, H.shape[1]) if np.ptp(H[:, j]) > 0]
    H = H[:, varying]
    q = H.shape[1]
    Z = H * target[:, None]
    zbar = Z.mean(axis=0)
    omega = Z.T @ Z / n              # non centrée : sous H0, E[Z] = 0 (centrer la réduit et fait trop rejeter sur peu de lignes)
    try:
        stat = float(n * zbar @ np.linalg.solve(omega, zbar))
    except np.linalg.LinAlgError:
        return {**nan, "n_obs": n, "q": q, "untestable_reason": "singular_covariance"}
    if not np.isfinite(stat) or stat < 0:
        return {**nan, "n_obs": n, "q": q, "untestable_reason": "singular_covariance"}
    coef = np.linalg.lstsq(H, target, rcond=None)[0]
    # version F de la statistique (stat / q contre F(q, n - q)) : le χ² rejetait trop sur les quelques dizaines de lignes sans recouvrement
    p_value = float(stats.f.sf(stat / q, q, n - q))
    return {"gw_stat": round(stat, 4), "p_value": round(p_value, 4), "n_obs": n, "q": q,
            "slope": round(float(coef[1]), 4) if q > 1 and varying[1] == 1 else np.nan}


def volatility_predictability(loss_model, loss_base, vol, cuts, h: int = 1) -> dict:
    """QT24 (lot J, 2026-12-23) : l'avantage du modèle est-il nul à CHAQUE niveau de volatilité ? (Giacomini-White, instruments = une indicatrice
    par niveau.) Un modèle nul en moyenne peut gagner quand le marché est agité et rendre tout quand il est calme : le DM ne le voit pas.

    `vol` : volatilité connue à la date de la prévision. `cuts` : bornes des niveaux, calculées sur le passé seulement (avant la première
    ligne évaluée). Une ligne sur `h`, sans recouvrement ; loi F. Moins de `MIN_BLOCKS_PER_HORIZON` blocs, ou de `MIN_ROWS` lignes : NaN.
    Rend `stat`, `p_value`, `n_obs` et `levels` : `[{level, n, gain}]`, `gain` = perte de la référence - perte du modèle (> 0 : il aide)."""
    d = np.asarray(loss_base, dtype=float) - np.asarray(loss_model, dtype=float)
    v = np.asarray(vol, dtype=float)
    ok = np.isfinite(d) & np.isfinite(v)
    d, v = d[ok], v[ok]
    h = max(int(h), 1)
    level = np.searchsorted(np.asarray(cuts, dtype=float), v, side="right")
    levels = [{"level": k, "n": int((level == k).sum()), "gain": float(d[level == k].mean()) if (level == k).any() else None}
              for k in range(len(cuts) + 1)]
    out = {"stat": np.nan, "p_value": np.nan, "n_obs": len(d[::h]), "levels": levels}
    d, level = d[::h], level[::h]
    n = len(d)
    if n < max(MIN_BLOCKS_PER_HORIZON, MIN_ROWS):
        return {**out, "untestable_reason": "horizon_too_long" if h > 1 else "too_few_observations"}
    stat, q = 0.0, 0
    for k in range(len(cuts) + 1):
        dk = d[level == k]
        if len(dk) < 5 or not (dk ** 2).sum() > 0:       # niveau presque jamais rencontré : hors du test, pas de verdict sur lui
            continue
        stat += float(dk.sum() ** 2 / (dk ** 2).sum())    # n · z̄' Ω⁻¹ z̄, Ω non centrée et diagonale : les niveaux s'excluent
        q += 1
    if q == 0:
        return {**out, "untestable_reason": "too_few_observations"}
    return {**out, "stat": round(stat, 4), "p_value": round(float(stats.f.sf(stat / q, q, n - q)), 4)}
