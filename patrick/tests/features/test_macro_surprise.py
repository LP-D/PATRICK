"""I30 (200 idées, 2026-12-11) : surprises macro à la date de publication seulement."""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.features import macro_surprise


def _cpi_column(days):
    """Indice mensuel publié le 13 de chaque mois (déjà aligné, comme le cadre brut) : +0,2 % par mois, +1 % en juin 2015."""
    months = pd.date_range("2010-01-13", "2016-12-13", freq="MS") + pd.Timedelta(days=12)
    growth = np.full(len(months), 0.002)
    growth[months == pd.Timestamp("2015-06-13")] = 0.01
    growth += np.random.default_rng(0).normal(0, 0.0005, len(months))
    level = pd.Series(100 * np.cumprod(1 + growth), index=months)
    return level.reindex(level.index.union(days)).ffill().reindex(days)


def test_a_print_far_from_the_recent_trend_is_a_large_surprise_known_only_from_its_release():
    days = pd.bdate_range("2010-01-04", "2016-12-30")
    raw = pd.DataFrame({"CPI": _cpi_column(days)}, index=days)
    feats = macro_surprise.build_macro_surprise_features(raw, {"CPI": "CPIAUCSL", "OTHER": "DGS10"})
    assert list(feats.columns) == ["CPI_surprise_z"]
    z = feats["CPI_surprise_z"]
    assert z.loc["2015-06-12"] < 4 < z.loc["2015-06-15"]                  # publiée le samedi 13 : vue le lundi suivant
    assert z.loc["2015-07-14"] < 0                                         # retour à la tendance : surprise à la baisse
    assert macro_surprise.macro_surprise_dependencies("CPI_surprise_z", raw.columns) == frozenset({"CPI"})
    assert macro_surprise.macro_surprise_dependencies("CPI_mom_5", raw.columns) is None
