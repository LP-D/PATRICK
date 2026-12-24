"""État du marché autour de la cible, sur option.

- `dispersion` (QT31) : écart entre les rendements des séries de l'univers et corrélation moyenne entre elles. Beaucoup de corrélation et peu
  de dispersion : tout bouge ensemble, un régime de tension. Le groupe est la classe d'actifs de la cible s'il compte au moins huit séries,
  sinon tout l'univers coté. Elles viennent du cadre déjà aligné du run : leurs retards de fuseau sont donc respectés.
- `variance_premium` (QT32) : variance implicite moins variance réalisée, pour une cible qui a son propre indice de volatilité dans l'univers.
  Le contexte `_xmkt_vrp` donne déjà à toutes les cibles l'écart VIX moins volatilité du S&P 500, en points ; ici chaque actif a le sien, en
  variance (Bollerslev, Tauchen et Zhou, 2009)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.data.sources.yfinance_source import clean_symbol

STATE_WINDOWS = (21, 63)
Z_WINDOW = 252
MIN_CLASS_MEMBERS = 8
MIN_MEMBERS = 5
PREMIUM_WINDOW = 22
MAX_WINDOW = max(STATE_WINDOWS) + Z_WINDOW

# cible -> colonnes possibles de sa volatilité implicite (indice Yahoo, puis série FRED du même indice)
IMPLIED: dict[str, tuple[str, ...]] = {
    **{t: ("^VIX",) for t in ("^GSPC", "SPY", "ES=F", "^SPX")},
    **{t: ("^VXN", "Nasdaq_Vol_VXN") for t in ("^NDX", "^IXIC", "QQQ", "NQ=F")},
    **{t: ("^RVX", "Russell2000_Vol_RVX") for t in ("^RUT", "IWM", "RTY=F")},
    **{t: ("^VXD",) for t in ("^DJI", "DIA", "YM=F")},
    **{t: ("^OVX", "Oil_Vol_OVX") for t in ("CL=F", "USO")},
    **{t: ("^GVZ", "Gold_Vol_GVZ") for t in ("GC=F", "GLD")},
    "EURUSD=X": ("^EVZ",),
}


def implied_column(target_symbol: str, raw_columns) -> str | None:
    cols = set(raw_columns)
    for name in IMPLIED.get(target_symbol, ()):
        for candidate in (clean_symbol(name), name):
            if candidate in cols:
                return candidate
    return None


def group_columns(target_symbol: str, universe: list[str], raw_columns) -> list[str]:
    from patrick.data.session_calendar import classify_asset_class

    cols = set(raw_columns)
    listed = {clean_symbol(s): classify_asset_class(s) for s in universe if clean_symbol(s) in cols}
    same = [c for c, k in listed.items() if k == classify_asset_class(target_symbol)]
    return sorted(same if len(same) >= MIN_CLASS_MEMBERS else listed)


def _mean_correlation(returns: np.ndarray, window: int) -> np.ndarray:
    """Moyenne des corrélations deux à deux sur chaque fenêtre passée, entre les séries complètes et mobiles de cette fenêtre."""
    out = np.full(len(returns), np.nan)
    for t in range(window - 1, len(returns)):
        block = returns[t - window + 1:t + 1]
        block = block[:, np.isfinite(block).all(axis=0)]
        block = block - block.mean(axis=0)
        norm = np.sqrt((block ** 2).sum(axis=0))
        block, norm = block[:, norm > 1e-12], norm[norm > 1e-12]
        n = len(norm)
        if n >= MIN_MEMBERS:
            out[t] = (((block / norm).sum(axis=1) ** 2).sum() - n) / (n * (n - 1))
    return out


def _z(s: pd.Series) -> pd.Series:
    sd = s.rolling(Z_WINDOW).std()
    return (s - s.rolling(Z_WINDOW).mean()) / sd.where(sd > 1e-12)


def dispersion(raw: pd.DataFrame, target_symbol: str, universe: list[str]) -> dict[str, pd.Series]:
    members = group_columns(target_symbol, universe, raw.columns)
    if len(members) < MIN_MEMBERS:
        return {}
    prices = raw.loc[raw.index.dayofweek < 5, members]
    returns = np.log(prices.where(prices > 0)).diff()
    enough = returns.notna().sum(axis=1) >= MIN_MEMBERS
    spread = returns.std(axis=1).where(enough)
    cols = {}
    for w in STATE_WINDOWS:
        cols[f"dispersion_{w}d"] = spread.rolling(w, min_periods=w // 2).mean()
        cols[f"meancorr_{w}d"] = pd.Series(_mean_correlation(returns.to_numpy(dtype=float), w), index=returns.index)
        cols[f"dispersion_{w}d_z"], cols[f"meancorr_{w}d_z"] = _z(cols[f"dispersion_{w}d"]), _z(cols[f"meancorr_{w}d"])
    return {k: v.reindex(raw.index).ffill(limit=5) for k, v in cols.items()}


def variance_premium(raw: pd.DataFrame, target_symbol: str) -> dict[str, pd.Series]:
    column, target = implied_column(target_symbol, raw.columns), clean_symbol(target_symbol)
    if column is None or target not in raw.columns:
        return {}
    implied = (pd.to_numeric(raw[column], errors="coerce") / 100.0) ** 2
    implied = implied.where(implied > 0)
    price = raw[target].where(raw[target] > 0)
    realized = (np.log(price).diff() ** 2).rolling(PREMIUM_WINDOW).mean() * 252
    premium = implied - realized
    return {"varprem": premium, "varprem_log": np.log(implied / realized.where(realized > 1e-12)), "varprem_z": _z(premium)}
