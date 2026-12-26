"""Valeur relative : SX4 (retour à la moyenne et liquidité), SX5 (paires, ratio de Kalman), SX6 (seuils optimaux d'Ornstein-Uhlenbeck), SX7
(arbitrage par composantes principales). Poids décidés à la clôture de la ligne avec les seuls cours passés."""
from __future__ import annotations

import itertools
import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from patrick.strategylab.trend_factors import returns, sorted_portfolio

TD = 252


# ---------------------------------------------------------------------------------------------------------------- SX4
def corwin_schultz(high: pd.DataFrame, low: pd.DataFrame, close: pd.DataFrame, window: int = 63) -> pd.DataFrame:
    """Écart acheteur-vendeur estimé sur les plus hauts et plus bas de deux séances (Corwin et Schultz, 2012), moyenne sur `window` séances ; les
    estimations négatives valent zéro, le saut de la nuit est retiré. Mesure de liquidité sans volumes (le cache de cours n'en garde pas)."""
    prev = close.shift(1)
    jump = (low - prev).clip(lower=0) + (high - prev).clip(upper=0)
    h, lo = high - jump, low - jump
    one = np.log(high / low) ** 2
    beta = np.log(h / lo) ** 2 + one.shift(1)
    gamma = np.log(np.maximum(h, high.shift(1)) / np.minimum(lo, low.shift(1))) ** 2
    k = 3 - 2 * math.sqrt(2)
    alpha = (np.sqrt(2 * beta) - np.sqrt(beta)) / k - np.sqrt(gamma / k)
    spread = 2 * (np.exp(alpha) - 1) / (1 + np.exp(alpha))
    return spread.clip(lower=0).rolling(window, min_periods=window * 2 // 3).mean()


def reversal_weights(close: pd.DataFrame, days: int = 5, spread: pd.DataFrame | None = None) -> pd.DataFrame:
    """Achat des perdants et vente des gagnants de la semaine. `spread` : seulement dans la moitié la moins liquide (plus grand écart estimé)."""
    score = -(close / close.shift(days) - 1)
    if spread is not None:
        score = score.where(spread.rank(axis=1, pct=True) > 0.5)
    return sorted_portfolio(score, freq="weekly")


# ---------------------------------------------------------------------------------------------------------------- SX5
def kalman_hedge(y: np.ndarray, x: np.ndarray, delta: float = 1e-7, noise: float = 1e-3) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Filtre (constante, pente) en marche aléatoire pour y = a + b x. Rend `(états filtrés, innovation, écart type prévu de l'innovation)` ;
    l'innovation de t n'utilise que l'état de t-1. Réglages pour des LOGARITHMES de cours : une mémoire d'environ 25 séances (les 1e-4 souvent cités,
    prévus pour des cours en dollars, suivent le cours du jour et ne laissent aucun écart)."""
    q = delta / (1 - delta) * np.eye(2)
    state, P = np.array([0.0, 1.0]), np.eye(2)
    states, innov, sd = np.empty((len(y), 2)), np.empty(len(y)), np.empty(len(y))
    for t in range(len(y)):
        P = P + q
        f = np.array([1.0, x[t]])
        v = float(f @ P @ f) + noise
        e = float(y[t] - f @ state)
        gain = P @ f / v
        state, P = state + gain * e, P - np.outer(gain, f @ P)
        states[t], innov[t], sd[t] = state, e, math.sqrt(v)
    return states, innov, sd


def hysteresis(z: np.ndarray, enter: np.ndarray | float, leave: np.ndarray | float, allowed: np.ndarray) -> np.ndarray:
    """Position sur l'écart : +1 sous -enter jusqu'à -leave, -1 au-dessus de +enter jusqu'à +leave ; 0 si la paire n'est pas admise."""
    hi, lo = np.broadcast_to(enter, z.shape), np.broadcast_to(leave, z.shape)
    out, pos = np.zeros(len(z)), 0
    for t in range(len(z)):
        if not allowed[t] or not math.isfinite(z[t]) or not math.isfinite(hi[t]):
            pos = 0
        else:
            if (pos == 1 and z[t] >= -lo[t]) or (pos == -1 and z[t] <= lo[t]):
                pos = 0
            if pos == 0:
                pos = 1 if z[t] <= -hi[t] else (-1 if z[t] >= hi[t] else 0)
        out[t] = pos
    return out


def yearly_calibration(index: pd.DatetimeIndex) -> list[tuple[int, int]]:
    """Tranches `[début, fin)` d'une année civile : tout ce qui est estimé au début ne lit que les séances d'avant."""
    years = index.year.to_numpy()
    starts = [0, *np.flatnonzero(years[1:] != years[:-1]) + 1, len(index)]
    return [(int(a), int(b)) for a, b in itertools.pairwise(starts)]


def cointegrated(y: np.ndarray, x: np.ndarray, window: int, slices: list[tuple[int, int]], level: float = 0.10) -> np.ndarray:
    """Paire admise l'année suivante si Engle-Granger rejette au seuil `level` sur les `window` séances d'avant."""
    from statsmodels.tsa.stattools import coint

    out = np.zeros(len(y), dtype=bool)
    for a, b in slices:
        if a >= window:
            out[a:b] = float(coint(y[a - window:a], x[a - window:a])[1]) < level
    return out


@dataclass
class PairPosition:
    side: pd.Series
    hedge: pd.Series


def _pair_logs(close: pd.DataFrame, a: str, b: str) -> pd.DataFrame:
    return np.log(close[[a, b]].dropna())


def kalman_pair(close: pd.DataFrame, a: str, b: str, enter: float = 2.0, n: int = 60, window: int = 504) -> PairPosition:
    """Entrée quand l'innovation dépasse `enter` fois son écart type des `n` séances d'avant, sortie quand elle change de signe."""
    logs = _pair_logs(close, a, b)
    y, x = logs[a].to_numpy(), logs[b].to_numpy()
    states, innov, _ = kalman_hedge(y, x)
    z = innov / pd.Series(innov).rolling(n).std().shift(1).to_numpy()
    ok = cointegrated(y, x, window, yearly_calibration(pd.DatetimeIndex(logs.index)))
    return PairPosition(pd.Series(hysteresis(z, enter, 0.0, ok), logs.index), pd.Series(states[:, 1], logs.index))


def rolling_pair(close: pd.DataFrame, a: str, b: str, enter: float = 2.0, leave: float = 0.5, n: int = 60, window: int = 504) -> PairPosition:
    """Référence de SX5 : pente des moindres carrés sur `n` séances, écart centré réduit."""
    logs = _pair_logs(close, a, b)
    ya, xb = logs[a], logs[b]
    slope = ya.rolling(n).cov(xb) / xb.rolling(n).var()
    level = ya.rolling(n).mean() - slope * xb.rolling(n).mean()
    resid_sd = np.sqrt((ya.rolling(n).var() - slope ** 2 * xb.rolling(n).var()).clip(lower=1e-12))
    z = (ya - level - slope * xb) / resid_sd
    ok = cointegrated(ya.to_numpy(), xb.to_numpy(), window, yearly_calibration(pd.DatetimeIndex(logs.index)))
    return PairPosition(pd.Series(hysteresis(z.to_numpy(), enter, leave, ok), logs.index), slope)


def pairs_weights(close: pd.DataFrame, positions: dict[tuple[str, str], PairPosition]) -> pd.DataFrame:
    """Une part égale du capital par paire, 100 % de brut par part ; les poids ne bougent qu'à l'entrée et à la sortie d'une paire."""
    w = pd.DataFrame(0.0, index=close.index, columns=sorted({s for p in positions for s in p}))
    for (a, b), p in positions.items():
        side = p.side.reindex(close.index).ffill().fillna(0.0)
        fresh = side.ne(side.shift(1).fillna(0.0))
        hedge = p.hedge.reindex(close.index).ffill().clip(0.2, 5.0).where(fresh).ffill().fillna(1.0)
        w[a] += side / (1 + hedge) / len(positions)
        w[b] -= side * hedge / (1 + hedge) / len(positions)
    changed = w.ne(w.shift(1)).any(axis=1)
    return w.where(changed)


# ---------------------------------------------------------------------------------------------------------------- SX6
@dataclass(frozen=True)
class OU:
    theta: float                   # niveau moyen
    mu: float                      # vitesse de retour, par an
    sigma: float                   # volatilité, par racine d'an

    @property
    def stationary_sd(self) -> float:
        return self.sigma / math.sqrt(2 * self.mu)


def fit_ou(x: np.ndarray, dt: float = 1 / TD) -> OU | None:
    """Maximum de vraisemblance (régression AR(1) exacte). None si la série ne revient pas à sa moyenne."""
    a, b = x[:-1], x[1:]
    var = float(a.var())
    if var <= 0:
        return None
    phi = float(np.mean((a - a.mean()) * (b - b.mean())) / var)
    if not 0 < phi < 1:
        return None
    theta = float((b.mean() - phi * a.mean()) / (1 - phi))
    s2 = float(np.mean((b - theta - phi * (a - theta)) ** 2))
    mu = -math.log(phi) / dt
    return OU(theta, mu, math.sqrt(s2 * 2 * mu / (1 - phi ** 2)))


_U = np.exp(np.linspace(-30, math.log(40.0), 2000))


def _log_F(p: OU, x: np.ndarray, r: float, sign: float) -> np.ndarray:
    """log F (sign = +1) ou log G (sign = -1) de Leung et Li : intégrale de u^(r/mu - 1) exp(k (x - theta) u - u²/2), en échelle logarithmique."""
    k = math.sqrt(2 * p.mu) / p.sigma
    expo = r / p.mu * np.log(_U) + sign * k * (np.asarray(x)[:, None] - p.theta) * _U - _U ** 2 / 2
    top = expo.max(axis=1, keepdims=True)
    return top[:, 0] + np.log(np.trapezoid(np.exp(expo - top), np.log(_U), axis=1))


def optimal_thresholds(p: OU, cost: float, r: float = 0.05) -> tuple[float, float] | None:
    """`(entrée d*, sortie b*)` d'un achat de l'écart (Leung et Li, 2015) : b* maximise (b - c) / F(b), d* maximise (V(d) - d - c) / G(d), les deux
    conditions du premier ordre de l'article. Niveaux comptés autour de `theta` décalé pour que l'écart reste positif. None si aucun gain n'est attendu.

    Décalage : l'actualisation porte sur le NIVEAU de l'écart ; on le compte depuis sa moyenne, sans quoi un niveau arbitraire changerait le seuil."""
    c0 = OU(0.0, p.mu, p.sigma)
    s = c0.stationary_sd
    grid = np.linspace(-6 * s, 6 * s, 1201)
    logF, logG = _log_F(c0, grid, r, 1.0), _log_F(c0, grid, r, -1.0)
    gain = grid - cost
    up = gain > 0
    if not up.any():
        return None
    i = int(np.argmax(np.where(up, np.log(np.where(up, gain, 1.0)) - logF, -np.inf)))
    value = np.where(grid < grid[i], gain[i] * np.exp(logF - logF[i]), gain)
    edge = value - grid - cost
    pos = edge > 0
    if not pos.any():
        return None
    j = int(np.argmax(np.where(pos, np.log(np.where(pos, edge, 1.0)) - logG, -np.inf)))
    return (p.theta + grid[j], p.theta + grid[i]) if j < i else None


def ou_pair(close: pd.DataFrame, a: str, b: str, cost: float = 0.003, window: int = 504) -> PairPosition:
    """Chaque année : pente, loi OU et seuils estimés sur les `window` séances d'avant ; vente de l'écart par symétrie."""
    logs = _pair_logs(close, a, b)
    y, x = logs[a].to_numpy(), logs[b].to_numpy()
    slices = yearly_calibration(pd.DatetimeIndex(logs.index))
    ok = cointegrated(y, x, window, slices)
    z, enter, leave, hedge = (np.full(len(y), np.nan) for _ in range(4))
    for lo, hi in slices:
        if lo < window or not ok[lo]:
            continue
        slope = float(np.polyfit(x[lo - window:lo], y[lo - window:lo], 1)[0])
        spread = y - slope * x
        p = fit_ou(spread[lo - window:lo])
        levels = optimal_thresholds(p, cost) if p else None
        if p is None or levels is None:
            continue
        z[lo:hi], hedge[lo:hi] = spread[lo:hi] - p.theta, slope
        enter[lo:hi], leave[lo:hi] = p.theta - levels[0], p.theta - levels[1]           # sortie au-delà de la moyenne : `leave` négatif
    return PairPosition(pd.Series(hysteresis(z, enter, leave, ok), logs.index), pd.Series(hedge, logs.index).fillna(1.0))


# ---------------------------------------------------------------------------------------------------------------- SX7
def pca_residual_weights(close: pd.DataFrame, factors: int = 5, corr_days: int = 252, ou_days: int = 60, open_at: float = 1.25,
                         close_long: float = 0.50, close_short: float = 0.75, min_speed: float = 8.4) -> pd.DataFrame:
    """Avellaneda et Lee (2010) : résidus aux premières composantes principales, chacun suivi comme un processus OU sur 60 séances ; achat sous
    -1,25 écart type, vente au-dessus de +1,25, sorties à -0,50 et +0,75. Chaque position est couverte par les portefeuilles propres. `min_speed` :
    vitesse de retour minimale (252 / 30 : retour en moins de 30 séances)."""
    r = returns(close)
    R = r.to_numpy()
    T, K = R.shape
    pos, out = np.zeros(K), np.zeros((T, K))
    for t in range(corr_days, T):
        win = R[t - corr_days + 1:t + 1]
        use = np.flatnonzero(np.isfinite(win).all(axis=0) & (np.nan_to_num(win).std(axis=0) > 1e-6))
        if len(use) < 3 * factors:
            pos[:] = 0
            continue
        X = win[:, use]
        sd = X.std(axis=0, ddof=1)
        _, vec = np.linalg.eigh(np.corrcoef(X, rowvar=False))
        Q = vec[:, -factors:] / sd[:, None]                       # portefeuilles propres (colonnes)
        F = X[-ou_days:] @ Q
        A = np.column_stack([np.ones(ou_days), F])
        coef, *_ = np.linalg.lstsq(A, X[-ou_days:], rcond=None)
        level = np.cumsum(X[-ou_days:] - A @ coef, axis=0)
        a, b = level[:-1], level[1:]
        am, bm = a.mean(axis=0), b.mean(axis=0)
        phi = ((a - am) * (b - bm)).mean(axis=0) / np.maximum(a.var(axis=0), 1e-18)
        good = (phi > 0) & (phi < math.exp(-min_speed / TD))
        safe = np.where(good, phi, 0.5)
        mean = (bm - safe * am) / (1 - safe)
        eq = np.sqrt(((b - mean - safe * (a - mean)) ** 2).mean(axis=0) / (1 - safe ** 2))
        s = np.full(K, np.nan)
        s[use] = np.where(good, (level[-1] - (mean - mean.mean())) / np.maximum(eq, 1e-12), np.nan)
        keep_long, keep_short = (pos > 0) & (s < -close_long), (pos < 0) & (s > close_short)
        before = pos
        pos = np.where(keep_long | (s < -open_at), 1.0, np.where(keep_short | (s > open_at), -1.0, 0.0))
        if np.array_equal(pos, before):                            # la couverture n'est refaite que lorsqu'une position change
            out[t] = np.nan
            continue
        w = pos[use] / len(use)
        out[t, use] = w - Q @ (coef[1:] @ w)
    return pd.DataFrame(out, index=close.index, columns=close.columns)
