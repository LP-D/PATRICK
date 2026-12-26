"""VAR bayésien de Minnesota (VO18), contagion de Diebold et Yilmaz (VO19), causalité de Granger variable dans le temps (VO20).

- VO18 : a priori conjugué « chaque variable est une marche aléatoire » (coefficients nuls si les séries sont des variations). La force du resserrement est
  choisie par la vraisemblance marginale sur le passé (Giannone, Lenza et Primiceri 2015), donc sans regarder les prévisions jugées.
- VO19 : décomposition généralisée de la variance (Pesaran et Shin 1998), qui ne dépend pas de l'ordre des variables. L'indice n'est PAS nul entre séries
  indépendantes : l'erreur d'estimation du VAR le relève. `noise_floor` donne ce plancher ; un niveau ne se lit que contre lui.
- VO20 : Shi, Phillips et Hurn (2018), fenêtres à début mobile. Seuils par bootstrap sous l'absence de causalité, chocs multipliés par des N(0,1).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.econometrics.sample_size import require

TIGHTNESS = (0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1.0)


def _values(df: pd.DataFrame, minimum: int, what: str) -> tuple[np.ndarray, pd.Index, list[str]]:
    d = pd.DataFrame(df).replace([np.inf, -np.inf], np.nan).dropna()
    if d.shape[1] < 2:
        raise ValueError("Il faut au moins deux séries.")
    require(len(d), minimum, what)
    if (d.std() == 0).any():
        raise ValueError("Une des séries est constante.")
    return d.to_numpy(dtype=float), d.index, [str(c) for c in d.columns]


def _lagged(v: np.ndarray, p: int) -> tuple[np.ndarray, np.ndarray]:
    """Y et X = [1, y_{t-1}, ..., y_{t-p}]."""
    n = len(v)
    return v[p:], np.column_stack([np.ones(n - p), *[v[p - k:n - k] for k in range(1, p + 1)]])


# ---------------------------------------------------------------- VO18
def _posterior(v: np.ndarray, p: int, tightness: float, own_mean: float) -> tuple[np.ndarray, float]:
    """Moyenne a posteriori des coefficients et log de la vraisemblance marginale, à une constante près (loi normale-Wishart inverse)."""
    Y, X = _lagged(v, p)
    n, k = Y.shape
    sigma2 = np.array([np.var(np.diff(v[:, i]) if own_mean == 1 else v[:, i], ddof=1) for i in range(k)])
    prior_var = np.concatenate([[1e4], *[(tightness / lag) ** 2 / sigma2 for lag in range(1, p + 1)]])
    b0 = np.zeros((X.shape[1], k))
    b0[1:k + 1] = own_mean * np.eye(k)
    precision = np.diag(1 / prior_var)
    post = X.T @ X + precision
    b = np.linalg.solve(post, X.T @ Y + precision @ b0)
    resid = Y - X @ b
    dof = k + 2
    scale = np.diag(sigma2) + resid.T @ resid + (b - b0).T @ precision @ (b - b0)
    logml = -0.5 * k * (np.linalg.slogdet(post)[1] + np.sum(np.log(prior_var))) - 0.5 * (n + dof) * np.linalg.slogdet(scale)[1]
    return b, float(logml)


def fit_bvar(df: pd.DataFrame, lags: int = 4, tightness: float | None = None, own_mean: float = 0.0) -> dict:
    """`own_mean` : 0 pour des variations, 1 pour des niveaux. `coefficients[l][i][j]` : effet de j au retard l+1 sur i."""
    v, _, names = _values(df, 10 * lags + 30, "un VAR bayésien")
    grid = TIGHTNESS if tightness is None else (tightness,)
    fits = {t: _posterior(v, lags, t, own_mean) for t in grid}
    best = max(fits, key=lambda t: fits[t][1])
    b, k = fits[best][0], v.shape[1]
    return {"names": names, "tightness": best, "log_marginal": {t: f[1] for t, f in fits.items()}, "intercept": b[0],
            "coefficients": b[1:].reshape(lags, k, k).transpose(0, 2, 1), "lags": lags}


def _iterate(v: np.ndarray, b: np.ndarray, p: int, horizon: int) -> np.ndarray:
    hist = [row for row in v[-p:]]
    total = np.zeros(v.shape[1])
    for _ in range(horizon):
        step = np.concatenate([[1.0], *hist[::-1][:p]]) @ b
        total += step
        hist.append(step)
    return total


def bvar_forecasts(changes: pd.DataFrame, *, lags: int = 4, horizon: int = 1, min_train: int = 260, refit_every: int = 26) -> dict[str, pd.DataFrame]:
    """Variation cumulée prévue sur `horizon` périodes, hors échantillon : `bvar`, `ols` (VAR sans a priori), `drift` (moyenne passée), et `actual`.
    La marche aléatoire prévoit zéro. La ligne d'une date est la prévision faite à cette date."""
    v, index, names = _values(changes, min_train + 50, "une prévision par VAR bayésien")
    ends = range(min_train, len(v) - horizon + 1)
    out = {k: np.empty((len(ends), v.shape[1])) for k in ("bvar", "ols", "drift", "actual")}
    b = ols = np.empty(0)
    for i, end in enumerate(ends):
        past = v[:end]
        if i % refit_every == 0:
            fits = [_posterior(past, lags, t, 0.0) for t in TIGHTNESS]
            b = max(fits, key=lambda f: f[1])[0]
            Y, X = _lagged(past, lags)
            ols = np.linalg.lstsq(X, Y, rcond=None)[0]
        out["bvar"][i], out["ols"][i] = _iterate(past, b, lags, horizon), _iterate(past, ols, lags, horizon)
        out["drift"][i], out["actual"][i] = past.mean(axis=0) * horizon, v[end:end + horizon].sum(axis=0)
    dates = index[[e - 1 for e in ends]]
    return {k: pd.DataFrame(a, index=dates, columns=names) for k, a in out.items()}


# ---------------------------------------------------------------- VO19
def generalized_fevd(coefs: np.ndarray, sigma: np.ndarray, horizon: int) -> np.ndarray:
    """Part de la variance d'erreur de i due à j, lignes ramenées à 1. `coefs[l]` : matrice du retard l+1."""
    p, k = coefs.shape[:2]
    psi = [np.eye(k)]
    for h in range(1, horizon):
        psi.append(sum((psi[h - m - 1] @ coefs[m] for m in range(min(p, h))), np.zeros((k, k))))
    num = sum(((a @ sigma) ** 2 for a in psi), np.zeros((k, k))) / np.diag(sigma)
    den = sum((np.diag(a @ sigma @ a.T) for a in psi), np.zeros(k))
    theta = num / den[:, None]
    return theta / theta.sum(axis=1, keepdims=True)


def _spillover(v: np.ndarray, lags: int, horizon: int) -> np.ndarray:
    Y, X = _lagged(v, lags)
    b = np.linalg.lstsq(X, Y, rcond=None)[0]
    resid = Y - X @ b
    k = v.shape[1]
    return generalized_fevd(b[1:].reshape(lags, k, k).transpose(0, 2, 1), resid.T @ resid / (len(Y) - X.shape[1]), horizon)


def connectedness(df: pd.DataFrame, *, lags: int = 2, horizon: int = 10, window: int | None = None, step: int = 5, noise_reps: int = 200, seed: int = 0) -> dict:
    """Table de contagion (en %), indice total, `to`, `from`, `net` par série ; avec `window`, l'indice glissant. `noise_floor` : quantile à 95 % de l'indice
    quand chaque série est décalée au hasard en rond (dépendance propre gardée, liens rompus), sur une longueur de fenêtre."""
    v, index, names = _values(df, max(100, 10 * lags * df.shape[1]), "un indice de contagion")
    k = v.shape[1]
    size = window or len(v)
    if size < 5 * (lags * k + 1) or size > len(v):
        raise ValueError(f"Fenêtre de {size} points incompatible avec {k} séries et {lags} retards.")

    def total(t: np.ndarray) -> float:
        return 100.0 * float(1 - np.trace(t) / k)

    table = 100 * _spillover(v, lags, horizon)
    off = table - np.diag(np.diag(table))
    rng = np.random.default_rng(seed)
    noise = []
    for _ in range(noise_reps):
        shifted = np.column_stack([np.roll(v[:, j], rng.integers(0, len(v))) for j in range(k)])
        first = int(rng.integers(0, len(v) - size + 1))
        noise.append(total(_spillover(shifted[first:first + size], lags, horizon)))
    rolling = None
    if window:
        ends = range(window, len(v) + 1, step)
        rolling = pd.Series([total(_spillover(v[e - window:e], lags, horizon)) for e in ends], index=index[[e - 1 for e in ends]])
    return {"table": pd.DataFrame(table, index=names, columns=names), "total": float(off.sum() / k), "from": dict(zip(names, off.sum(axis=1), strict=True)),
            "to": dict(zip(names, off.sum(axis=0), strict=True)), "net": dict(zip(names, off.sum(axis=0) - off.sum(axis=1), strict=True)),
            "rolling": rolling, "noise_floor": float(np.quantile(noise, 0.95)) if noise else None, "n_obs": len(v)}


# ---------------------------------------------------------------- VO20
def _sse(cxx, cxy, cyy, idx) -> np.ndarray:
    xx, xy = cxx[:, idx][:, :, idx], cxy[:, idx]
    ridge = 1e-10 * np.trace(xx, axis1=1, axis2=2)[:, None, None] * np.eye(len(idx))
    b = np.linalg.solve(xx + ridge, xy[:, :, None])[:, :, 0]
    return cyy - np.sum(b * xy, axis=1)


def _evolving_wald(y: np.ndarray, x: np.ndarray, p: int, window: int, step: int) -> tuple[np.ndarray, np.ndarray]:
    """Plus grand Wald sur les fenêtres finissant en e (longueur >= `window`), pour e = window, window + step, ..."""
    Y, X = _lagged(np.column_stack([y, x]), p)
    t = Y[:, 0]
    n, k = X.shape
    cxx = np.concatenate([np.zeros((1, k, k)), np.cumsum(X[:, :, None] * X[:, None, :], axis=0)])
    cxy = np.concatenate([np.zeros((1, k)), np.cumsum(X * t[:, None], axis=0)])
    cyy = np.concatenate([[0.0], np.cumsum(t * t)])
    ends = np.arange(window, n + 1, step)
    pairs = [(e, s) for e in ends for s in range(e - window, -1, -step)]
    e, s = np.array([a for a, _ in pairs]), np.array([b for _, b in pairs])
    own = [0, *[1 + 2 * lag for lag in range(p)]]
    dxx, dxy, dyy = cxx[e] - cxx[s], cxy[e] - cxy[s], cyy[e] - cyy[s]
    full, restricted = _sse(dxx, dxy, dyy, list(range(k))), _sse(dxx, dxy, dyy, own)
    wald = (e - s - k) * (restricted - full) / full
    first = np.searchsorted(e, ends)
    return ends + p - 1, np.maximum.reduceat(wald, first)


def time_varying_granger(effect: pd.Series, cause: pd.Series, *, lags: int = 2, window: int | None = None, step: int = 5, reps: int = 199,
                         level: float = 0.05, seed: int = 0) -> dict:
    """`cause` aide-t-elle à prévoir `effect`, et à quelles dates ? Séries stationnaires (rendements). `pvalue` : au moins une date sur tout l'échantillon.
    `critical` : seuil date par date ; environ `level` des dates le dépassent par hasard, d'où `min_run` dates de suite pour un épisode."""
    d = pd.concat([pd.Series(effect).rename("y"), pd.Series(cause).rename("x")], axis=1)
    v, index, _ = _values(d, 150, "une causalité variable dans le temps")
    size = window or max(50, int(len(v) * 0.2))
    if size < 10 * lags + 20 or size > len(v) - 20:
        raise ValueError(f"Fenêtre de {size} points hors limites pour {len(v)} observations.")
    y, x = v[:, 0], v[:, 1]
    pos, stat = _evolving_wald(y, x, lags, size, step)
    Yy, Xy = _lagged(y[:, None], lags)
    Yx, Xx = _lagged(v, lags)
    by, bx = np.linalg.lstsq(Xy, Yy[:, 0], rcond=None)[0], np.linalg.lstsq(Xx, Yx[:, 1], rcond=None)[0]
    ry, rx = Yy[:, 0] - Xy @ by, Yx[:, 1] - Xx @ bx
    rng, null = np.random.default_rng(seed), np.empty((reps, len(stat)))
    for r in range(reps):                                             # y sans x, x libre ; même multiplicateur pour les deux chocs du jour
        w = rng.standard_normal(len(ry))
        ys, xs = y[:lags].tolist(), x[:lags].tolist()
        for uy, ux in zip((ry * w).tolist(), (rx * w).tolist(), strict=True):
            ny = by[0] + sum(by[1 + k] * ys[-1 - k] for k in range(lags)) + uy
            nx = bx[0] + sum(bx[1 + 2 * k] * ys[-1 - k] + bx[2 + 2 * k] * xs[-1 - k] for k in range(lags)) + ux
            ys.append(ny)
            xs.append(nx)
        null[r] = _evolving_wald(np.array(ys), np.array(xs), lags, size, step)[1]
    critical = np.quantile(null, 1 - level, axis=0)
    above, min_run = stat > critical, 3
    edges = np.flatnonzero(np.diff(np.concatenate([[0], above.astype(int), [0]])))
    dates = index[pos]
    runs = [{"start": dates[i], "end": dates[j - 1], "points": int(j - i)} for i, j in zip(edges[::2], edges[1::2], strict=True) if j - i >= min_run]
    return {"stat": pd.Series(stat, index=dates), "critical": pd.Series(critical, index=dates), "sup": float(stat.max()),
            "pvalue": float((1 + np.sum(null.max(axis=1) >= stat.max())) / (reps + 1)), "episodes": runs, "window": size, "lags": lags, "n_obs": len(v)}
