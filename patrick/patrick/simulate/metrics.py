"""Performance metrics (Phase 4.4), pure functions on daily-return series --
no dependency on SQLite or on `prediction` (see `simulate/engine.py` for the
assembly from the database).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.core.perf import (
    TRADING_DAYS,
    downside_deviation,
    newey_west_lags,
    periods_per_year,
    sharpe_hac_error,
)

TRADING_DAYS_PER_YEAR = TRADING_DAYS      # nom historique, gardé pour les appelants


def _periods(returns, periods: int | None) -> int:
    """`periods` donné, sinon déduit de l'index (CO5 : 365 pour une série qui contient les week-ends, 252 sinon)."""
    return int(periods) if periods else periods_per_year(getattr(returns, "index", None))


def cagr(equity: pd.Series, start: float | None = None) -> float:
    """Rendement annualisé, sur la durée calendaire. `start` : capital d'AVANT le premier rendement, pour une courbe `(1 + r).cumprod()` dont le
    premier point contient déjà ce rendement (CO1 du 25/12) ; il est daté de la veille du premier point, comme dans `strategylab/robustness.py`."""
    base = equity.iloc[0] if start is None and len(equity) else start
    if len(equity) < 2 or base is None or base <= 0:
        return float("nan")
    n_years = ((equity.index[-1] - equity.index[0]).days + (start is not None)) / 365.25
    if n_years <= 0:
        return float("nan")
    return float((equity.iloc[-1] / base) ** (1 / n_years) - 1)


def annualized_vol(returns: pd.Series, periods: int | None = None) -> float:
    if len(returns) < 2:
        return float("nan")
    return float(returns.std(ddof=1) * np.sqrt(_periods(returns, periods)))


def sharpe_ratio(returns: pd.Series, risk_free: float = 0.0, periods: int | None = None) -> float:
    n = _periods(returns, periods)
    excess = returns - risk_free / n
    if len(excess) < 2 or excess.std(ddof=1) == 0:
        return float("nan")
    return float(excess.mean() / excess.std(ddof=1) * np.sqrt(n))


def sortino_ratio(returns: pd.Series, risk_free: float = 0.0, periods: int | None = None) -> float:
    """Rendement excédentaire moyen / écart à la baisse sur TOUTES les séances (CO4 : l'ancien calcul prenait l'écart-type des
    seules séances négatives autour de leur propre moyenne, ce qui surévaluait le ratio ; voir `core/perf.downside_deviation`)."""
    n = _periods(returns, periods)
    excess = returns - risk_free / n
    if len(excess) < 2 or int((excess < 0).sum()) < 1:
        return float("nan")
    dd = downside_deviation(excess)
    if not dd > 1e-12:
        return float("nan")
    return float(excess.mean() / dd * np.sqrt(n))


def max_drawdown(equity: pd.Series, start: float | None = None) -> tuple[float, int]:
    """(max depth as a negative fraction, duration in days of the longest
    trough -- from the previous peak until the return above that peak, not
    just to the lowest point).

    `start` : capital d'AVANT le premier rendement (CO1 du 25/12). Une courbe `(1 + r).cumprod()` commence après lui : sans ce sommet de
    départ, une perte dès le premier jour ne compte pas (-10 %, +2 %, +3 % donnait un repli de 0). Une courbe qui part déjà du capital (la
    valeur d'un fonds) n'en a pas besoin."""
    if len(equity) < 2:
        return float("nan"), 0
    running_max = equity.cummax()
    if start is not None:
        running_max = running_max.clip(lower=start)
    drawdown = equity / running_max - 1
    max_dd = float(drawdown.min())

    underwater = drawdown < -1e-12
    max_duration = 0
    current_start = None
    for date, is_under in underwater.items():
        if is_under and current_start is None:
            current_start = date
        elif not is_under and current_start is not None:
            max_duration = max(max_duration, (date - current_start).days)
            current_start = None
    if current_start is not None:
        max_duration = max(max_duration, (equity.index[-1] - current_start).days)
    return max_dd, max_duration


def hit_rate(trade_returns: pd.Series) -> float:
    if len(trade_returns) == 0:
        return float("nan")
    return float((trade_returns > 0).mean())


def profit_factor(trade_returns: pd.Series) -> float:
    if len(trade_returns) == 0:
        return float("nan")
    gains = float(trade_returns[trade_returns > 0].sum())
    losses = float(-trade_returns[trade_returns < 0].sum())
    if losses == 0:
        return float("inf") if gains > 0 else float("nan")
    return gains / losses


def sharpe_confidence_interval(returns: pd.Series, lags: int | None = None, level: float = 0.95,
                               periods: int | None = None) -> dict:
    """I14 (200 idées) : intervalle de confiance du Sharpe annualisé corrigé de l'autocorrélation (Lo 2002, estimateur GMM).

    Une stratégie en tranches de h jours tient des positions qui se recouvrent : ses rendements quotidiens sont autocorrélés et
    l'erreur-type iid du Sharpe, √((1 + SR²/2)/T), est fausse. Méthode delta sur (moyenne, variance) avec une matrice de covariance
    de long terme de Newey-West (noyau de Bartlett, `lags` retards ; défaut : règle de Newey-West 4·(T/100)^(2/9)). Renvoie le Sharpe
    annualisé, l'erreur-type corrigée et l'iid (annualisées), et les bornes de l'intervalle."""
    from scipy import stats

    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    t = len(r)
    nan = float("nan")
    out = {"sharpe": nan, "se": nan, "se_iid": nan, "low": nan, "high": nan, "lags": None, "level": level}
    if t < 30:
        return out
    mu, var = float(r.mean()), float(r.var())
    if var <= 0:
        return out
    sigma = np.sqrt(var)
    n = _periods(returns, periods)
    sr = mu / sigma
    lags = newey_west_lags(t) if lags is None else max(int(lags), 0)
    se = sharpe_hac_error(r, lags)
    z = float(stats.norm.ppf(0.5 + level / 2.0))
    scale = np.sqrt(n)
    out.update(sharpe=float(sr * scale), se=se * scale, se_iid=float(np.sqrt((1 + sr * sr / 2.0) / t) * scale),
               low=float((sr - z * se) * scale), high=float((sr + z * se) * scale), lags=lags)
    return out


def performance_summary(equity: pd.Series, returns: pd.Series, exposure: pd.Series) -> dict:
    """Groups all Phase 4.4 metrics for a given leg (strategy or
    buy-and-hold) -- `exposure` is only used for the average exposure
    (constant 1.0 for buy-and-hold).

    `equity` = `(1 + returns).cumprod()`, base 1. Un premier rendement nul est le jour du signal, avant toute position (`engine.simulate`) :
    ce point EST le départ. Sinon le capital de départ (1) précède la courbe (CO1)."""
    start = 1.0 if len(returns) and float(returns.iloc[0]) != 0.0 else None
    max_dd, max_dd_days = max_drawdown(equity, start)
    return {
        "cagr": cagr(equity, start),
        "annualized_vol": annualized_vol(returns),
        "sharpe": sharpe_ratio(returns),
        "sortino": sortino_ratio(returns),
        "max_drawdown": max_dd,
        "max_drawdown_days": max_dd_days,
        "avg_exposure": float(exposure.abs().mean()) if len(exposure) else float("nan"),
    }
