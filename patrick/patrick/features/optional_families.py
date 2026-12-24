"""Familles de variables sur option (QT26 à QT33, 23/12/2026), choisies par leur nom dans `features.families`. Aucune n'est cochée par défaut
et aucune n'a été mesurée en grand.

Elles décrivent la cible seule, pas chaque série de l'univers : quelques dizaines de colonnes au plus, nommées `<cible>_mx_*`. Leur code n'est
pas dans l'empreinte commune du cache (`pool_cache._FEATURE_SOURCES`), qui rendrait inutilisables plus de 100 Go de pools : leur propre
empreinte, `CODE_HASH`, entre dans la clé des seuls runs qui en choisissent une (`pipeline/identity._features_payload`)."""
from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path

import pandas as pd

from patrick.data.sources.yfinance_source import clean_symbol
from patrick.features import market_state, realized_shape, session_split

MARK = "_mx_"
FAMILIES = ("realized_moments", "jumps", "overnight", "amihud", "permutation_entropy", "dispersion", "variance_premium", "wavelets")
_FILES = ("optional_families.py", "realized_shape.py", "session_split.py", "market_state.py")
CODE_HASH = hashlib.sha256(b"".join((Path(__file__).parent / f).read_bytes().replace(b"\r\n", b"\n") for f in _FILES)).hexdigest()[:16]
_PRICE_ONLY = {"realized_moments": realized_shape.realized_moments, "jumps": realized_shape.jumps,
               "permutation_entropy": realized_shape.permutation_entropy, "wavelets": realized_shape.wavelets}
_WINDOWS = {**{f: realized_shape.MAX_WINDOW for f in _PRICE_ONLY}, "overnight": max(session_split.SPLIT_WINDOWS),
            "amihud": session_split.MAX_WINDOW, "dispersion": market_state.MAX_WINDOW,
            "variance_premium": market_state.PREMIUM_WINDOW + market_state.Z_WINDOW}


def chosen(families) -> list[str]:
    return [f for f in FAMILIES if f in families]


def max_window(families) -> int:
    """Plus longue fenêtre lue par les familles choisies (purge du CPCV, `features/lookback.py`)."""
    return max((_WINDOWS[f] for f in chosen(families)), default=0)


def build(raw: pd.DataFrame, config, load_ohlc: Callable[[], pd.DataFrame | None], load_bars: Callable[[], pd.DataFrame | None]) -> pd.DataFrame:
    """Colonnes `<cible>_mx_*` des familles choisies ; DataFrame vide quand la cible n'a pas de quoi les calculer. `load_ohlc` et `load_bars`
    (clôture et volume) ne sont appelés que si une famille les lit."""
    symbol = config.objective.target_symbol
    target = clean_symbol(symbol)
    cols: dict[str, pd.Series] = {}
    additive = config.objective.target_source == "fred"
    for family in chosen(config.features.families):
        if family in _PRICE_ONLY:
            got = _PRICE_ONLY[family](realized_shape.level(raw[target], additive))
        elif family == "overnight":
            got = {} if additive else session_split.overnight(load_ohlc(), raw.index)
        elif family == "amihud":
            got = {} if additive else session_split.amihud(load_bars(), raw.index)
        elif family == "dispersion":
            got = market_state.dispersion(raw, symbol, list(config.universe.yf_tickers))
        else:
            got = market_state.variance_premium(raw, symbol)
        cols.update({f"{target}{MARK}{name}": series for name, series in got.items()})
    return pd.DataFrame(cols, index=raw.index)


def optional_dependencies(feature: str, raw_columns) -> frozenset[str] | None:
    """Séries brutes dont dépend une colonne `<cible>_mx_*` (None pour toute autre). La dispersion lit tout le groupe : toutes les séries, comme
    le rang parmi les pairs. La prime de variance lit la cible et les indices de volatilité présents."""
    if MARK not in feature:
        return None
    owner, rest = feature.split(MARK, 1)
    cols = set(raw_columns)
    if owner not in cols:
        return None
    if rest.startswith(("dispersion_", "meancorr_")):
        return frozenset(cols)
    if rest.startswith("varprem"):
        names = {n for options in market_state.IMPLIED.values() for n in options}
        return frozenset({owner} | ({clean_symbol(n) for n in names} & cols) | (names & cols))
    return frozenset({owner})
