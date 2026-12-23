from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

REGIME_LABELS = ("CALM", "NORMAL", "STRESS", "CRASH")


@dataclass(frozen=True)
class RegimeThresholds:
    calm_vix: float = 15.0
    normal_vix: float = 25.0
    stress_vix: float = 35.0
    crash_vix: float = 50.0
    calm_vix_percentile: float = 25.0
    normal_vix_percentile: float = 50.0
    stress_vix_percentile: float = 75.0
    crash_vix_percentile: float = 90.0
    market_return_calm: float = 0.0
    market_return_stress: float = -0.02
    market_return_crash: float = -0.08
    realized_vol_calm: float = 0.12
    realized_vol_stress: float = 0.20
    realized_vol_crash: float = 0.35


DEFAULT_REGIME_THRESHOLDS = RegimeThresholds()


def _as_array_1d(values: Sequence[float] | np.ndarray, name: str) -> np.ndarray:
    """Coerce `values` to a 1D float array, raising if it isn't already 1D."""
    arr = np.asarray(values, dtype=float)
    if arr.ndim != 1:
        raise ValueError(f"{name} must be a 1D array")
    return arr


def classify_regime_daily(
    vix: Sequence[float] | np.ndarray,
    vix_percentile: Sequence[float] | np.ndarray,
    market_return: Sequence[float] | np.ndarray,
    realized_vol: Sequence[float] | np.ndarray,
    thresholds: RegimeThresholds = DEFAULT_REGIME_THRESHOLDS,
) -> tuple[np.ndarray, np.ndarray]:
    """Classifies each day by observed regime — no regime prediction.

    Returns (regime_labels, confidence_scores). Confidence is a value in
    [0, 1] based on relative distance to the nearest thresholds.
    """
    vix_arr = _as_array_1d(vix, "vix")
    vix_pct = _as_array_1d(vix_percentile, "vix_percentile")
    ret_arr = _as_array_1d(market_return, "market_return")
    vol_arr = _as_array_1d(realized_vol, "realized_vol")
    if not (len(vix_arr) == len(vix_pct) == len(ret_arr) == len(vol_arr)):
        raise ValueError("All regime inputs must have the same length")

    labels = np.empty(len(vix_arr), dtype=object)
    confidence = np.zeros(len(vix_arr), dtype=float)

    for i in range(len(vix_arr)):
        v = vix_arr[i]
        pct = vix_pct[i]
        ret = ret_arr[i]
        vol = vol_arr[i]

        if (
            v >= thresholds.crash_vix
            or pct >= thresholds.crash_vix_percentile
            or ret <= thresholds.market_return_crash
            or vol >= thresholds.realized_vol_crash
        ):
            labels[i] = "CRASH"
            score = max(
                (v - thresholds.stress_vix) / max(thresholds.crash_vix - thresholds.stress_vix, 1e-9),
                (pct - thresholds.stress_vix_percentile) / max(thresholds.crash_vix_percentile - thresholds.stress_vix_percentile, 1e-9),
                (thresholds.market_return_stress - ret) / max(thresholds.market_return_stress - thresholds.market_return_crash, 1e-9),
                (vol - thresholds.realized_vol_stress) / max(thresholds.realized_vol_crash - thresholds.realized_vol_stress, 1e-9),
            )
            confidence[i] = float(np.clip(score, 0.0, 1.0))
        elif (
            v >= thresholds.stress_vix
            or pct >= thresholds.stress_vix_percentile
            or ret <= thresholds.market_return_stress
            or vol >= thresholds.realized_vol_stress
        ):
            labels[i] = "STRESS"
            score = max(
                (v - thresholds.normal_vix) / max(thresholds.stress_vix - thresholds.normal_vix, 1e-9),
                (pct - thresholds.normal_vix_percentile) / max(thresholds.stress_vix_percentile - thresholds.normal_vix_percentile, 1e-9),
                (thresholds.market_return_calm - ret) / max(thresholds.market_return_calm - thresholds.market_return_stress, 1e-9),
                (vol - thresholds.realized_vol_calm) / max(thresholds.realized_vol_stress - thresholds.realized_vol_calm, 1e-9),
            )
            confidence[i] = float(np.clip(score, 0.0, 1.0))
        elif (
            v >= thresholds.normal_vix
            or pct >= thresholds.normal_vix_percentile
            or ret <= thresholds.market_return_calm
            or vol >= thresholds.realized_vol_calm
        ):
            labels[i] = "NORMAL"
            score = max(
                (v - thresholds.calm_vix) / max(thresholds.normal_vix - thresholds.calm_vix, 1e-9),
                (pct - thresholds.calm_vix_percentile) / max(thresholds.normal_vix_percentile - thresholds.calm_vix_percentile, 1e-9),
                (thresholds.market_return_calm - ret) / max(thresholds.market_return_calm - thresholds.market_return_stress, 1e-9),
                (vol - thresholds.realized_vol_calm) / max(thresholds.normal_vix - thresholds.calm_vix, 1e-9),
            )
            confidence[i] = float(np.clip(score, 0.0, 1.0))
        else:
            labels[i] = "CALM"
            score = max(
                (thresholds.normal_vix - v) / max(thresholds.normal_vix - thresholds.calm_vix, 1e-9),
                (thresholds.normal_vix_percentile - pct) / max(thresholds.normal_vix_percentile - thresholds.calm_vix_percentile, 1e-9),
                (ret - thresholds.market_return_calm) / max(abs(thresholds.market_return_calm) + 1e-9, 1.0),
                (thresholds.realized_vol_calm - vol) / max(thresholds.realized_vol_calm, 1e-9),
            )
            confidence[i] = float(np.clip(score, 0.0, 1.0))

    return labels, confidence
