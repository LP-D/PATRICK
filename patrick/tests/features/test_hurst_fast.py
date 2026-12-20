"""`hurst_fast.rolling_hurst` donne exactement ce que donnait `spike.rolling_hurst` : mêmes octets pour chaque valeur (NaN compris),
même index, même nom, même type. L'oracle est le calcul d'origine écrit en clair (`rolling(w).apply(_hurst_of_window)`), donc
indépendant de la version installée dans `spike`.

Pas de marque `slow` : ces tests passent aussi dans la CI (Linux, autre processeur, autre libm), ce qui vérifie l'égalité ailleurs que
sur le PC de Léon.
"""
from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
import pytest

from patrick.config import defaults as D
from patrick.features import hurst_fast, pool_cache, spike


def _reference(series, window):
    return np.log(series.clip(lower=1e-8)).rolling(window).apply(spike._hurst_of_window, raw=True)


def _assert_bit_identical(fast: pd.Series, ref: pd.Series) -> None:
    pd.testing.assert_index_equal(fast.index, ref.index, exact=True)
    assert fast.name == ref.name
    assert fast.dtype == ref.dtype == np.float64
    a, b = fast.to_numpy().view(np.uint64), ref.to_numpy().view(np.uint64)
    diff = np.flatnonzero(a != b)
    assert diff.size == 0, (f"{diff.size} valeurs diffèrent, première en position {diff[0]} : "
                            f"{float(fast.iloc[diff[0]]).hex()} au lieu de {float(ref.iloc[diff[0]]).hex()}")


def _walk(n: int, seed: int, vol: float = 0.01, name: str | None = "px") -> pd.Series:
    rng = np.random.default_rng(seed)
    return pd.Series(100 * np.exp(np.cumsum(rng.normal(0, vol, n))), index=pd.bdate_range("2000-01-03", periods=n), name=name)


def test_fast_version_is_installed_in_spike():
    # Échoue si `spike.rolling_hurst` ou `spike._hurst_of_window` a changé : revérifier ce module, puis mettre à jour
    # `_REFERENCE_SOURCE_SHA256`.
    assert hurst_fast.INSTALLED
    assert spike.rolling_hurst is hurst_fast.rolling_hurst


def test_feature_cache_fingerprint_does_not_read_this_module():
    assert "hurst_fast.py" not in pool_cache._FEATURE_SOURCES


@pytest.mark.parametrize("window", [20, 25, 33, 66, 100, 130, 252, 504])
@pytest.mark.parametrize("seed, vol", [(0, 0.01), (1, 0.002), (2, 0.05)])
def test_identical_on_random_walks(window, seed, vol):
    s = _walk(700, seed, vol)
    _assert_bit_identical(hurst_fast.rolling_hurst(s, window), _reference(s, window))


def _edge_series() -> dict[str, pd.Series]:
    base = _walk(420, 7)
    out = {}
    s = base.copy(); s.iloc[:50] = np.nan; out["nan_au_debut"] = s
    s = base.copy(); s.iloc[200:211] = np.nan; s.iloc[330] = np.nan; out["trous_de_nan"] = s
    s = base.copy(); s.iloc[100:260] = 42.0; out["palier_constant"] = s
    s = base.copy(); s.iloc[:] = np.where(np.arange(len(s)) % 2 == 0, 10.0, 11.0); out["alterne_periode_2"] = s
    s = base.copy(); s.iloc[150:300] = np.where(np.arange(150) % 2 == 0, 10.0, 11.0) * (1 + 1e-12 * np.arange(150))
    out["alterne_presque"] = s
    s = base.copy(); s.iloc[80:200] = 0.0; s.iloc[250:260] = -3.0; s.iloc[300:302] = 1e-300; out["sous_le_plancher"] = s
    s = base.copy(); s.iloc[120] = np.inf; s.iloc[260] = -np.inf; out["infinis"] = s
    out["float32"] = base.astype(np.float32)
    out["entiers"] = pd.Series(np.round(base.to_numpy()).astype(np.int64), index=base.index, name="px")
    out["sans_nom_index_entier"] = pd.Series(base.to_numpy(), name=None)
    out["pas_de_bruit"] = pd.Series(np.full(420, 5.0), index=base.index, name="px")
    return out


@pytest.mark.parametrize("window", [66, 100])
@pytest.mark.parametrize("case", list(_edge_series()))
def test_identical_on_edge_series(case, window):
    s = _edge_series()[case]
    with warnings.catch_warnings():
        warnings.simplefilter("error")    # aucun avertissement nouveau (log de 0, NaN...)
        fast = hurst_fast.rolling_hurst(s, window)
    _assert_bit_identical(fast, _reference(s, window))


@pytest.mark.parametrize("n_offset", [-1, 0, 1, 2])
def test_identical_around_the_window_length(n_offset):
    window = 100
    s = _walk(window + n_offset, 3)
    _assert_bit_identical(hurst_fast.rolling_hurst(s, window), _reference(s, window))


def test_identical_on_empty_series():
    s = pd.Series([], dtype=np.float64, name="px")
    _assert_bit_identical(hurst_fast.rolling_hurst(s, 100), _reference(s, 100))


@pytest.mark.parametrize("window", [1, 5, 19, np.int64(66)])
def test_windows_outside_the_block_path_match_too(window):
    s = _walk(200, 4)
    _assert_bit_identical(hurst_fast.rolling_hurst(s, window), _reference(s, window))


def test_time_based_window_and_dataframe_fall_back_to_the_original():
    s = _walk(300, 5)
    _assert_bit_identical(hurst_fast.rolling_hurst(s, "120D"), _reference(s, "120D"))
    df = pd.DataFrame({"a": s, "b": _walk(300, 6).to_numpy()}, index=s.index)
    pd.testing.assert_frame_equal(hurst_fast.rolling_hurst(df, 66), _reference(df, 66), check_exact=True)


def test_public_lstsq_fallback_is_identical(monkeypatch):
    monkeypatch.setattr(hurst_fast, "_GELSD", None)
    s = _walk(400, 8)
    _assert_bit_identical(hurst_fast.rolling_hurst(s, 66), _reference(s, 66))


def test_spike_base_pool_is_identical_with_guida_windows(monkeypatch):
    s = _walk(800, 9)
    fast = spike.build_spike_features_base(s, prefix="px", guida_windows=list(D.GUIDA_LOOKBACKS))
    monkeypatch.setattr(spike, "rolling_hurst", hurst_fast._reference)
    ref = spike.build_spike_features_base(s, prefix="px", guida_windows=list(D.GUIDA_LOOKBACKS))
    assert list(fast.columns) == list(ref.columns)
    assert any("hurst" in c for c in fast.columns)
    for col in fast.columns:
        _assert_bit_identical(fast[col], ref[col])
