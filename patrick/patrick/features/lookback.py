"""Plus longue fenêtre des variables d'un run (A12 des 200 idées) : largeur de la purge du train APRÈS chaque groupe de test du CPCV.

Une ligne d'entraînement placée juste après un groupe de test porte, dans ses variables, les rendements réalisés de ce groupe tant que sa
fenêtre le recouvre. La règle des runs neufs (2026-12-06) purgeait 252 barres, la plus longue fenêtre des familles par défaut ; mais les
familles « cycles longs » (rendements et z-scores sur 2 et 3 ans) et les fenêtres Guida (jusqu'à 756 barres) regardent plus loin. La
purge suit donc la plus longue fenêtre des familles que le run construit, jamais moins de 252.

Les filtres récursifs (EGARCH, Kalman, HMM, filtre particulaire) ont une mémoire infinie qui décroît géométriquement : ils restent
couverts par le plancher de 252 barres, pas au-delà. Le walk-forward n'est pas concerné : le train y précède toujours le test (C12).
"""
from __future__ import annotations

from patrick.config import defaults as D
from patrick.features import guida, long_cycle, optional_families, vol_models
from patrick.validation import cpcv as cpcv_module


def max_feature_lookback(config) -> int:
    """Plus longue fenêtre (en barres) des familles de variables du run `config`, au moins `CPCV_FEATURE_LOOKBACK_BARS`."""
    f = config.features
    windows = [cpcv_module.CPCV_FEATURE_LOOKBACK_BARS]
    if "technical" in f.families:
        lb = f.technical_lookbacks
        windows += [*lb.returns_windows, *lb.zscore_windows, *lb.ma_ratio_windows, *lb.rolling_vol_windows, *lb.ohlc_vol_windows]
    if "long_cycle" in f.families:
        windows += [*long_cycle.RETURN_WINDOWS, *long_cycle.LEVEL_WINDOWS]
    if f.enable_guida_features:
        windows += [*D.GUIDA_LOOKBACKS, *guida.CROSS_SECTIONAL_MOMENTUM_WINDOWS,
                    *(long_ for _short, long_ in vol_models.GUIDA_VOL_PROXY_PAIRS)]
    windows.append(optional_families.max_window(f.families))
    return int(max(windows))
