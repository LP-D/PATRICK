"""Replis : profondeur et durée attendues (lot 6 des 200 idées quant, ADR 0066).

* `simulate_drawdown`         : loi du repli maximal sur un an en partant de la volatilité du jour (RM17) ;
* `max_drawdown_tail`, `expected_max_drawdown`, `drawdown_check` : repli maximal théorique d'un mouvement brownien (Magdon-Ismail et al. 2004)
  comparé à l'observé (RM18) ;
* `not_recovered`             : probabilité d'être encore sous le plus haut après N séances (RM19).

Repli : baisse depuis le plus haut atteint, en part positive (0,20 pour -20 %).
"""
from __future__ import annotations

import math

import numpy as np

from patrick.core.lazy import lazy_module

optimize = lazy_module("scipy.optimize")
special = lazy_module("scipy.special")
integrate = lazy_module("scipy.integrate")

YEAR = 252
MIN_DAYS = 500
DISCRETE = 0.5826               # -ζ(1/2)/√(2π) : à la clôture, un extrême paraît plus petit de 0,5826·σ√jour (Broadie, Glasserman, Kou 1997)


def max_drawdown(returns, axis: int = -1) -> np.ndarray:
    """Repli maximal de rendements simples (perte positive), le point de départ comptant comme premier plus haut."""
    log = np.cumsum(np.log1p(np.moveaxis(np.asarray(returns, dtype=float), axis, -1)), axis=-1)
    peak = np.maximum.accumulate(np.maximum(log, 0.0), axis=-1)
    return -np.expm1((log - peak).min(axis=-1))


# ---------------------------------------------------------------------------------------------- repli conditionnel (RM17)
def simulate_drawdown(returns, horizon: int = YEAR, n_paths: int = 2000, seed: int = 0, drift: bool = False, conditional: bool = True) -> dict:
    """Loi du repli maximal sur `horizon` séances, en partant de la volatilité prévue pour demain.

    GARCH(1,1) ajusté sur `returns`, chocs tirés dans ses résidus : la volatilité part du niveau du jour puis revient vers sa moyenne.
    `drift` faux : dérive nulle, car la moyenne passée est trop mal connue pour être prolongée. `conditional` faux : départ à la
    volatilité moyenne (pour mesurer ce que la volatilité du jour apporte)."""
    import pandas as pd

    from patrick.econometrics.variance_models import build_model
    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    if len(r) < MIN_DAYS:
        return {"available": False, "reason": "too_few_days", "n": len(r), "needed": MIN_DAYS}
    par = build_model(pd.Series(r * 100.0), "garch", "normal", "constant").fit(disp="off", show_warning=False).params
    alpha, beta, mu = float(par["alpha[1]"]), float(par["beta[1]"]), float(par["mu"]) / 100.0
    if alpha + beta >= 0.999:                                                          # volatilité sans retour : ramenée à un retour très lent
        beta = 0.999 - alpha
    mean_h = float(np.var(r))
    omega = mean_h * (1.0 - alpha - beta)                                              # niveau de long terme = variance observée
    e = r - mu
    h = np.empty(len(r) + 1)
    h[0] = mean_h
    for t in range(len(r)):
        h[t + 1] = omega + alpha * e[t] ** 2 + beta * h[t]
    z = e / np.sqrt(h[:-1])
    z = (z - z.mean()) / z.std()
    rng = np.random.default_rng(seed)
    pick = z[rng.integers(0, len(z), (n_paths, horizon))]
    cur = np.full(n_paths, h[-1] if conditional else mean_h)
    paths = np.empty((n_paths, horizon))
    for t in range(horizon):
        shock = np.sqrt(cur) * pick[:, t]
        paths[:, t] = np.maximum((mu if drift else 0.0) + shock, -0.99)
        cur = omega + alpha * shock ** 2 + beta * cur
    dd = np.sort(max_drawdown(paths))
    q = {str(p): float(np.quantile(dd, p)) for p in (0.05, 0.25, 0.5, 0.75, 0.9, 0.95)}
    return {"available": True, "n": len(r), "horizon": horizon, "vol_today": float(math.sqrt(h[-1] * YEAR)), "vol_mean": float(math.sqrt(mean_h * YEAR)),
            "quantiles": q, "mean": float(dd.mean()), "draws": dd}


# --------------------------------------------------------------------------------------------------- repli théorique (RM18)
def max_drawdown_tail(h: float, mu: float, sigma: float, horizon: float, terms: int = 400) -> float:
    """P(repli maximal > `h`) d'un mouvement brownien de dérive `mu` et volatilité `sigma` par période, sur `horizon` périodes.

    L'écart au plus haut est un brownien de dérive -`mu` réfléchi en 0 et tué en `h`. Sa survie se développe sur les fonctions propres
    sin(θ(1 - x/h)), où tan θ = θ/a et a = mu·h/sigma² (série de Magdon-Ismail, Atiya, Pratap et Abu-Mostafa 2004)."""
    if sigma <= 0 or horizon <= 0:
        raise ValueError("Volatilité et durée doivent être positives.")
    if h <= 0:
        return 1.0
    s2 = sigma * sigma
    a = mu * h / s2
    if a < -20.0:                    # e^(-a) noierait la série dans les arrondis : premier passage sans réflexion, depuis le plus haut
        h -= s2 / (2.0 * -mu)        # moyen que le mouvement atteint avant de plonger, sigma² / (2·|mu|)
        root = sigma * math.sqrt(horizon)
        return float(min(1.0, special.ndtr((-mu * horizon - h) / root) + math.exp(-2.0 * mu * h / s2 + special.log_ndtr((mu * horizon - h) / root))))
    n = np.arange(1, terms + 1)
    if abs(a) < 1e-6:
        a, th = 0.0, (n - 0.5) * math.pi
    else:
        lo, hi = (n - 0.5) * math.pi + 1e-12, (n + 0.5) * math.pi - 1e-12           # une racine par intervalle
        if 0.0 < a < 1.0:                                                           # et une de plus dans ]0, π/2[
            lo, hi = np.concatenate([[1e-9], lo]), np.concatenate([[math.pi / 2 - 1e-12], hi])

        def side(x):
            return np.sign(a * np.sin(x) - x * np.cos(x))
        left = side(lo)
        for _ in range(60):
            mid = (lo + hi) / 2
            same = side(mid) == left
            lo, hi = np.where(same, mid, lo), np.where(same, hi, mid)
        th = (lo + hi) / 2
    flat = mu * mu / (2 * s2) * horizon
    alive = float((2.0 * th * np.sin(th) / (th * th + a * a - a) * np.exp(-s2 * th * th / (2 * h * h) * horizon - flat)).sum()) * math.exp(-a)
    if a == 1.0:
        alive += 3.0 / math.e * math.exp(-flat)
    elif a > 1.0:                                                     # racine imaginaire θ = iη : la dérive positive ralentit l'extinction
        eta = optimize.brentq(lambda x: a * math.tanh(x) - x, 0.1 * math.sqrt(3 * (a - 1) / a), a + 1.0)
        log_term = eta - a + s2 * eta * eta / (2 * h * h) * horizon - flat
        alive += eta * -math.expm1(-2.0 * eta) / (eta * eta - a * a + a) * math.exp(log_term)
    return float(np.clip(1.0 - alive, 0.0, 1.0))


def expected_max_drawdown(mu: float, sigma: float, horizon: float) -> float:
    """Espérance du repli maximal (en logarithme), intégrale de `max_drawdown_tail`. Dérive nulle : √(π/2)·sigma·√horizon."""
    top = 8.0 * sigma * math.sqrt(horizon) + max(0.0, -mu) * horizon
    grid = np.linspace(0.0, top, 401)
    tail = np.array([max_drawdown_tail(h, mu, sigma, horizon) for h in grid])
    return float(integrate.simpson(tail, x=grid))


def drawdown_check(returns, reference=None, block: int = 20, n_boot: int = 1000, seed: int = 0) -> dict:
    """Le repli maximal observé est-il plus profond que ne l'expliquent la dérive et la volatilité ? Deux réponses.

    * `p_theory` : mouvement brownien, corrigé d'une surveillance à la clôture ;
    * `p_blocks` : séries rééchantillonnées par blocs, qui gardent les queues épaisses et une partie des grappes de volatilité.

    `reference` : rendements attendus de la stratégie (son backtest, ou l'histoire d'avant la période jugée), qui fixent dérive et volatilité.
    Sans elle, elles sont lues sur la période jugée : un repli profond baisse la dérive, donc paraît normal, et le test n'a presque pas de force."""
    from patrick.strategylab.robustness import stationary_bootstrap
    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    if len(r) < YEAR:
        return {"available": False, "reason": "too_few_days", "n": len(r), "needed": YEAR}
    base = r if reference is None else np.asarray(reference, dtype=float)
    base = base[np.isfinite(base)]
    if len(base) < YEAR:
        return {"available": False, "reason": "short_reference", "n": len(base), "needed": YEAR}
    x = np.log1p(base)
    mu, sigma, n = float(x.mean()), float(x.std(ddof=1)), len(r)
    if sigma == 0:
        return {"available": False, "reason": "no_risk", "n": n, "needed": YEAR}
    obs = float(max_drawdown(r))
    shift = 2 * DISCRETE * sigma                                      # le plus haut et le creux sont tous deux manqués
    boot = max_drawdown(base[stationary_bootstrap(base, n_boot, block, seed, length=n)])
    return {"available": True, "n": n, "observed": obs, "expected": float(-math.expm1(-max(0.0, expected_max_drawdown(mu, sigma, n) - shift))),
            "p_theory": max_drawdown_tail(-math.log1p(-obs) + shift, mu, sigma, n), "expected_blocks": float(boot.mean()),
            "p_blocks": float((1 + (boot >= obs).sum()) / (1 + n_boot))}


# ------------------------------------------------------------------------------------------------- durée sous l'eau (RM19)
def not_recovered(depth: float, days, mu: float, sigma: float, n_obs: int | None = None) -> np.ndarray:
    """Probabilité de n'avoir pas retrouvé le plus haut après chacun des `days` séances, depuis un repli `depth` (part positive).

    Premier passage d'un mouvement brownien, `mu` et `sigma` par séance en logarithme. `n_obs` : nombre de séances ayant servi à estimer
    `mu` ; l'incertitude de la dérive (σ²/n_obs) est alors intégrée, sans quoi la formule est trop sûre d'elle aux longues durées."""
    if not 0.0 <= depth < 1.0:
        raise ValueError("La profondeur doit être entre 0 et 1.")
    if sigma <= 0:
        raise ValueError("La volatilité doit être positive.")
    t = np.atleast_1d(np.asarray(days, dtype=float))
    d = -math.log1p(-depth)
    if d == 0:
        return np.zeros(len(t))
    d += DISCRETE * sigma
    if n_obs:
        nodes, w = np.polynomial.hermite_e.hermegauss(41)
        m, w = mu + nodes * sigma / math.sqrt(n_obs), w / w.sum()
    else:
        m, w = np.array([mu]), np.ones(1)
    root = sigma * np.sqrt(np.maximum(t, 1e-9))[:, None]
    up = special.ndtr((d - m * t[:, None]) / root)
    down = np.exp(2.0 * m * d / sigma ** 2 + special.log_ndtr((-d - m * t[:, None]) / root))
    return np.clip((up - down) @ w, 0.0, 1.0)
