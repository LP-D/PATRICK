"""Surprises macro (I30 des 200 idées, 2026-12-11) : écart de chaque nouvelle publication américaine à une prévision naïve, en écarts-types.

Pas de consensus des économistes gratuit et daté : la « prévision » est la moyenne des 12 variations publiées précédentes (inflation,
emploi, activité). Une surprise mesure donc l'écart à la tendance récente, pas au consensus de marché ; c'est une approximation assumée.

Point dans le temps : les colonnes FRED du cadre brut sont déjà posées à leur date de publication (`data/publication_lag.py`, ou ALFRED
quand il est actif). Une nouvelle publication est un changement de valeur de la colonne ; la surprise est calculée à cette date, puis
reportée jusqu'à la publication suivante. Une publication identique à la précédente (variation exactement nulle sur un niveau) passe
inaperçue : rare sur ces séries, sans biais d'anticipation.

Colonnes `<colonne FRED>_surprise_z` (dépendance : la colonne FRED seule). Sur option (`features.enable_macro_surprise_features`).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

MARK = "_surprise_z"
# identifiant FRED -> transformation de la publication : variation relative (niveaux de prix, d'activité) ou absolue (taux, effectifs)
SURPRISE_SERIES: dict[str, str] = {
    "CPIAUCSL": "pct", "CPILFESL": "pct", "PCEPI": "pct", "PCEPILFE": "pct", "PPIACO": "pct",
    "PAYEMS": "diff", "UNRATE": "diff", "INDPRO": "pct", "RSAFS": "pct", "DGORDER": "pct",
}
NAIVE_PRINTS = 12
SD_PRINTS = 24


def print_surprises(s: pd.Series, how: str) -> pd.Series:
    """Surprise de chaque publication (indexée à sa date de publication) d'une colonne alignée sur le calendrier."""
    s = s.dropna()
    prints = s[s.ne(s.shift(1))]
    change = prints.pct_change() if how == "pct" else prints.diff()
    past = change.shift(1)
    naive = past.rolling(NAIVE_PRINTS, min_periods=NAIVE_PRINTS // 2).mean()
    sd = past.rolling(SD_PRINTS, min_periods=SD_PRINTS // 2).std().replace(0, np.nan)
    return ((change - naive) / sd).iloc[1:]


def build_macro_surprise_features(raw: pd.DataFrame, fred_series: dict[str, str]) -> pd.DataFrame:
    out = {}
    for col, fred_id in fred_series.items():
        how = SURPRISE_SERIES.get(fred_id)
        if how is None or col not in raw.columns:
            continue
        z = print_surprises(raw[col], how)
        out[f"{col}{MARK}"] = z.reindex(z.index.union(raw.index)).ffill().reindex(raw.index)
    return pd.DataFrame(out, index=raw.index)


def macro_surprise_dependencies(feature: str, raw_columns) -> frozenset[str] | None:
    if not feature.endswith(MARK):
        return None
    owner = feature[: -len(MARK)]
    return frozenset({owner}) if owner in set(raw_columns) else None
