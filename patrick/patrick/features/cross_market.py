"""Variables de tension de marché croisées (`FeaturesConfig.enable_cross_market_features`, ADR 0035).

Trois mesures documentées que la découverte automatique d'interactions (`features/interactions.py`, rapports et différences entre les
variables les plus importantes) ne construit pas, ou seulement par hasard :

- `vix_term` : log(VIX à 9 jours / VIX à 30 jours). Au-dessus de 0, la courbe de volatilité implicite est inversée : le marché paie plus
  cher la protection immédiate que celle d'un mois, signe de tension aiguë ;
- `vrp` : prime de variance, VIX moins la volatilité réalisée du S&P 500 sur 22 séances (annualisée, en points). Elle prédit les
  rendements des actions à quelques mois (Bollerslev, Tauchen et Zhou, 2009) ; jamais construite par les interactions, qui ne calculent pas
  de volatilité réalisée ;
- `hy_ig` : écart de crédit haut rendement moins écart de crédit catégorie investissement (OAS de FRED) : le prix du risque de défaut seul,
  sans le niveau général des taux.

Pour chacune : niveau, z-score sur 252 séances, variation sur 5 et 22 séances. Calculées sur les jours ouvrés (séries qui ne cotent pas le
week-end) puis reportées sur le week-end pour une cible crypto. Toutes causales ; une mesure dont une jambe manque à l'univers est sautée.

Les colonnes s'appellent `<cible>_xmkt_<mesure>_*` : préfixées par la cible pour que leurs dépendances soient retrouvées
(`cross_market_dependencies`) sans garder tout l'univers à la prédiction.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.data.sources.yfinance_source import clean_symbol

MARK = "_xmkt_"
Z_WINDOW = 252
CHG_WINDOWS: tuple[int, ...] = (5, 22)
RV_WINDOW = 22

_VIX, _VIX9D, _SPX = clean_symbol("^VIX"), clean_symbol("^VIX9D"), clean_symbol("^GSPC")
_HY, _IG = "HY_OAS", "IG_OAS"           # clés FRED de `config/defaults.DEFAULT_UNIVERSE_FRED_SERIES`

# mesure -> colonnes brutes dont elle dépend
MEASURES: dict[str, tuple[str, ...]] = {
    "vix_term": (_VIX9D, _VIX),
    "vrp": (_VIX, _SPX),
    "hy_ig": (_HY, _IG),
}


def _measure(name: str, raw: pd.DataFrame) -> pd.Series:
    if name == "vix_term":
        return np.log(raw[_VIX9D].where(raw[_VIX9D] > 0) / raw[_VIX].where(raw[_VIX] > 0))
    if name == "vrp":
        spx = raw[_SPX].where(raw[_SPX] > 0)
        realized = np.log(spx).diff().rolling(RV_WINDOW).std() * np.sqrt(252) * 100
        return raw[_VIX] - realized
    return raw[_HY] - raw[_IG]


def build_cross_market_features(raw: pd.DataFrame, target_symbol: str) -> pd.DataFrame:
    """Colonnes `<cible>_xmkt_*` ; DataFrame vide si aucune mesure n'a ses deux jambes dans `raw`."""
    target_col = clean_symbol(target_symbol)
    if target_col not in raw.columns:
        return pd.DataFrame(index=raw.index)
    weekdays = raw.index.dayofweek < 5
    days = raw.loc[weekdays]
    prefix = f"{target_col}{MARK}"
    cols: dict[str, pd.Series] = {}
    for name, legs in MEASURES.items():
        if not all(leg in raw.columns for leg in legs):
            continue
        m = _measure(name, days)
        sd = m.rolling(Z_WINDOW).std().replace(0, np.nan)
        block = {f"{prefix}{name}_level": m, f"{prefix}{name}_z_{Z_WINDOW}d": (m - m.rolling(Z_WINDOW).mean()) / sd}
        block.update({f"{prefix}{name}_chg_{w}d": m.diff(w) for w in CHG_WINDOWS})
        cols.update({k: v.reindex(raw.index).ffill() for k, v in block.items()})
    return pd.DataFrame(cols, index=raw.index) if cols else pd.DataFrame(index=raw.index)


def cross_market_dependencies(feature: str, raw_columns) -> frozenset[str] | None:
    """Séries brutes dont dépend une colonne `<cible>_xmkt_<mesure>_*` : la cible et les deux jambes de la mesure ; None pour toute autre
    colonne."""
    if MARK not in feature:
        return None
    owner, rest = feature.split(MARK, 1)
    cols = set(raw_columns)
    if owner not in cols:
        return None
    for name, legs in MEASURES.items():
        if rest.startswith(name + "_"):
            return frozenset({owner} | (set(legs) & cols))
    return None
