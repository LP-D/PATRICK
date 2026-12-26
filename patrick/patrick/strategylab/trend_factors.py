"""Tendance et facteurs en portefeuille : SX1, SX2, SX3, SX9. Chaque fonction rend des poids DÉCIDÉS à la clôture de la ligne, calculés avec les
seuls cours connus à cette clôture ; l'exécution (`weight_path.simulate`) attend au moins la séance suivante."""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.strategylab.weight_path import on_schedule, quick_returns

TD = 252


def returns(close: pd.DataFrame) -> pd.DataFrame:
    return close.pct_change(fill_method=None)


def ewma_vol(close: pd.DataFrame, com: int = 60) -> pd.DataFrame:
    """Volatilité annualisée, moyenne mobile exponentielle (60 séances, comme Moskowitz et al.)."""
    return returns(close).ewm(com=com, min_periods=com).std() * np.sqrt(TD)


def cap_gross(w: pd.DataFrame, limit: float) -> pd.DataFrame:
    gross = w.abs().sum(axis=1)
    return w.mul((limit / gross.where(gross > limit)).fillna(1.0), axis=0)


def trend_signal(close: pd.DataFrame, horizon: int) -> pd.DataFrame:
    """Rendement de l'horizon divisé par sa volatilité attendue, borné à [-1, 1] : un signal continu, pas un signe."""
    vol = ewma_vol(close) * np.sqrt(horizon / TD)
    return (np.log(close / close.shift(horizon)) / vol).clip(-1, 1)


def vol_scaled(signal: pd.DataFrame, close: pd.DataFrame, target: float = 0.40, max_gross: float = 2.0) -> pd.DataFrame:
    vol = ewma_vol(close)
    ok = signal.notna() & vol.gt(1e-6)
    n = ok.sum(axis=1).replace(0, np.nan)
    return cap_gross((signal * target / vol).where(ok).div(n, axis=0).fillna(0.0), max_gross)


def time_series_momentum(close: pd.DataFrame, horizons=(63, 126, 252), long_only: bool = False, binary: bool = False, freq: str = "weekly") -> pd.DataFrame:
    """SX1 : moyenne des signaux continus de plusieurs horizons, taille 40 % / volatilité par ligne, levier brut au plus 2 (1 en long seul)."""
    signals = [trend_signal(close, h) for h in horizons]
    s = sum(signals[1:], signals[0]) / len(signals)
    if binary:
        s = np.sign(s)
    if long_only:
        s = s.clip(lower=0)
    return on_schedule(vol_scaled(s, close, max_gross=1.0 if long_only else 2.0), freq)


def sorted_portfolio(score: pd.DataFrame, share: float = 0.3, long_only: bool = False, freq: str = "monthly") -> pd.DataFrame:
    """Achat des meilleurs scores, vente des pires (parts égales, 100 % de chaque côté) ; en long seul, les meilleurs seulement."""
    n = score.notna().sum(axis=1)
    k = np.floor(n * share).where(n >= 4)
    hi, lo = score.rank(axis=1, ascending=False, method="first"), score.rank(axis=1, method="first")
    w = hi.le(k, axis=0).astype(float).div(k, axis=0)
    if not long_only:
        w = w - lo.le(k, axis=0).astype(float).div(k, axis=0)
    return on_schedule(w.fillna(0.0), freq)


def momentum_score(close: pd.DataFrame, n: int = 252, skip: int = 21) -> pd.DataFrame:
    return close.shift(skip) / close.shift(n) - 1


def constant_volatility(weights: pd.DataFrame, close: pd.DataFrame, target: float = 0.12, window: int = 126, max_scale: float = 2.0) -> pd.DataFrame:
    """SX2 : le portefeuille multiplié par `target` / volatilité réalisée de SES propres rendements sur `window` séances (Barroso, Santa-Clara)."""
    own = quick_returns(weights, returns(close), 0.0)
    first = weights.abs().sum(axis=1).gt(0).idxmax()
    vol = own.where(own.index > first).rolling(window).std() * np.sqrt(TD)
    return weights.mul((target / vol).clip(upper=max_scale), axis=0).where(weights.notna().any(axis=1) & vol.notna())


def rolling_beta(rets: pd.DataFrame, market: pd.Series, window: int = 252) -> pd.DataFrame:
    mk = market.reindex(rets.index)
    return rets.rolling(window).cov(mk).div(mk.rolling(window).var(), axis=0)


def residual_momentum_score(close: pd.DataFrame, market: pd.Series, n: int = 252, skip: int = 21) -> pd.DataFrame:
    """SX3 : somme des résidus au marché de t-n à t-skip, divisée par leur écart type (Blitz, Huij, Martens 2011). Le bêta d'une séance est celui de la veille."""
    r = returns(close)
    e = r - rolling_beta(r, market).shift(1).mul(market.reindex(r.index), axis=0)
    win = e.rolling(n - skip)
    return (win.mean() / win.std()).shift(skip)


def low_beta_weights(close: pd.DataFrame, market: pd.Series, freq: str = "monthly") -> pd.DataFrame:
    """SX9 : bêta rétréci vers 1 (0,6 / 0,4, Frazzini et Pedersen), poids proportionnels au rang dans la moitié au plus petit bêta, sans vente."""
    beta = 0.6 * rolling_beta(returns(close), market) + 0.4
    rank = beta.rank(axis=1)
    middle = (beta.notna().sum(axis=1) + 1) / 2
    w = rank.rsub(middle, axis=0).clip(lower=0)
    total = w.sum(axis=1)
    return on_schedule(w.div(total.where(total > 0), axis=0).fillna(0.0), freq)
