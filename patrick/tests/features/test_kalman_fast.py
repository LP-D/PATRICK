"""`kalman_fast.kalman_filtered_level` donne exactement ce que donnait `vol_models.kalman_filtered_level` : mêmes octets pour chaque valeur
(NaN et signe du zéro compris), même index, même nom, même type. L'oracle est la fonction d'origine, qui appelle le vrai pykalman : une
version de pykalman, de scipy ou de numpy qui calculerait autrement ferait échouer ces tests.

Pas de marque `slow` : ces tests passent aussi dans la CI (Linux, autre processeur, autre libm), ce qui vérifie l'égalité ailleurs que
sur le PC de Léon.
"""
from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
import pytest
from scipy import linalg

from patrick.features import kalman_fast, parametric_parallel, pool_cache, vol_models


def _assert_bit_identical(fast: pd.Series, ref: pd.Series) -> None:
    pd.testing.assert_index_equal(fast.index, ref.index, exact=True)
    assert fast.name == ref.name
    assert fast.dtype == ref.dtype == np.float64
    # Comparaison des octets : `check_exact=True` tiendrait -0.0 et 0.0 pour égaux.
    a, b = fast.to_numpy().view(np.uint64), ref.to_numpy().view(np.uint64)
    diff = np.flatnonzero(a != b)
    assert diff.size == 0, (f"{diff.size} valeurs diffèrent, première en position {diff[0]} : "
                            f"{float(fast.iloc[diff[0]]).hex()} au lieu de {float(ref.iloc[diff[0]]).hex()}")


def _walk(n: int, seed: int, vol: float = 0.01, name: str | None = "px") -> pd.Series:
    rng = np.random.default_rng(seed)
    return pd.Series(100 * np.exp(np.cumsum(rng.normal(0, vol, n))), index=pd.bdate_range("2000-01-03", periods=n), name=name)


def _count_reference(monkeypatch) -> list[int]:
    """Nombre d'appels au calcul d'origine depuis la version rapide (repli)."""
    calls = [0]
    real = kalman_fast._reference

    def counted(*args, **kwargs):
        calls[0] += 1
        return real(*args, **kwargs)

    monkeypatch.setattr(kalman_fast, "_reference", counted)
    return calls


def test_fast_version_is_installed_in_vol_models():
    # Échoue si `vol_models.kalman_filtered_level` a changé : revérifier ce module, puis mettre à jour `_REFERENCE_SOURCE_SHA256`.
    assert kalman_fast.INSTALLED
    assert vol_models.kalman_filtered_level is kalman_fast.kalman_filtered_level
    assert kalman_fast._reference is not kalman_fast.kalman_filtered_level


def test_feature_cache_fingerprint_does_not_read_this_module():
    assert "kalman_fast.py" not in pool_cache._FEATURE_SOURCES


def test_registry_runs_the_fast_version_and_never_pykalman(monkeypatch):
    calls = _count_reference(monkeypatch)
    s = _walk(300, 0)
    out = vol_models.build_vol_model_features_parametric(s, prefix="px", models=["kalman"], fit_end_idx=200)
    assert calls[0] == 0
    assert list(out.columns) == ["px_kalman_filtered"]
    _assert_bit_identical(out["px_kalman_filtered"].rename("kalman_filtered"), kalman_fast._reference(s, 200))


def test_scipy_pinv_of_a_positive_number_is_its_rounded_inverse():
    """La seule étape opaque de pykalman en dimension 1. Toute la plage que laisse passer `local_level_filter`, et surtout le voisinage des
    planchers : 1e-6 pour `kalman`, 1e-12 pour `kalman_mm` (`kalman_variants._FLOOR`)."""
    rng = np.random.default_rng(0)
    lo, hi = kalman_fast._MIN_MAGNITUDE, kalman_fast._MAX_MAGNITUDE
    xs = [1e-12, 2e-12, 1.0 + 1e-12, 1e-6]
    for a, b, n in [(1e-13, 1e-6, 2000), (1e-6, 1e6, 2000), (lo, 1e-13, 1000), (1e6, hi, 1000)]:
        xs += np.exp(rng.uniform(np.log(a), np.log(b), n)).tolist()
    assert [float(linalg.pinv(np.array([[x]]))[0, 0]).hex() for x in xs] == [(1.0 / x).hex() for x in xs]


@pytest.mark.parametrize("fit_end", [None, 0, 3, 5, 250, 499, 500, 10_000])
@pytest.mark.parametrize("seed, vol", [(0, 0.01), (1, 0.0005), (2, 0.08)])
def test_identical_on_random_walks(fit_end, seed, vol):
    s = _walk(500, seed, vol)
    _assert_bit_identical(kalman_fast.kalman_filtered_level(s, fit_end), kalman_fast._reference(s, fit_end))


def _edge_series() -> dict[str, pd.Series]:
    base = _walk(300, 7)
    noise = np.random.default_rng(8).normal(0, 1, 300)
    out = {}
    s = base.copy(); s.iloc[:50] = np.nan; out["nan_au_debut"] = s
    s = base.copy(); s.iloc[120:131] = np.nan; s.iloc[200] = np.nan; s.iloc[-3:] = np.nan; out["trous_de_nan"] = s
    s = base.copy(); s.iloc[:] = np.nan; out["tout_nan"] = s
    s = base.copy(); s.iloc[:] = np.nan; s.iloc[150] = 3.0; out["une_seule_valeur"] = s
    s = base.copy(); s.iloc[80] = np.inf; s.iloc[160] = -np.inf; out["infinis"] = s
    out["constante"] = pd.Series(np.full(300, 5.0), index=base.index, name="px")
    out["zeros"] = pd.Series(np.zeros(300), index=base.index, name="px")
    s = pd.Series(np.zeros(300), index=base.index, name="px"); s.iloc[:40] = -0.0; s.iloc[100:120] = -0.0; out["zeros_negatifs"] = s
    out["autour_de_zero"] = pd.Series(noise, index=base.index, name="px")
    out["negatifs"] = -base
    out["minuscules"] = base * 1e-9
    out["denormalises"] = pd.Series(noise * 1e-310, index=base.index, name="px")
    out["grands"] = base * 1e12
    s = base.copy(); s.iloc[200:] *= 1e6; out["saut_apres_la_coupe"] = s
    out["float32"] = base.astype(np.float32)
    out["entiers"] = pd.Series(np.round(base.to_numpy()).astype(np.int64), index=base.index, name="px")
    out["sans_nom_index_entier"] = pd.Series(base.to_numpy(), name=None)
    return out


@pytest.mark.parametrize("fit_end", [None, 150])
@pytest.mark.parametrize("case", list(_edge_series()))
def test_identical_on_edge_series(case, fit_end, monkeypatch):
    s = _edge_series()[case]
    ref = kalman_fast._reference(s, fit_end)
    calls = _count_reference(monkeypatch)
    with warnings.catch_warnings():
        warnings.simplefilter("error")    # aucun avertissement nouveau
        fast = kalman_fast.kalman_filtered_level(s, fit_end)
    _assert_bit_identical(fast, ref)
    assert calls[0] == 0, "série ordinaire passée par le calcul d'origine"


@pytest.mark.parametrize("n", [0, 1, 4, 5, 6, 7])
@pytest.mark.parametrize("fit_end", [None, 2, 6])
def test_identical_on_short_series(n, fit_end):
    s = _walk(n, 3)
    _assert_bit_identical(kalman_fast.kalman_filtered_level(s, fit_end), kalman_fast._reference(s, fit_end))


def test_input_series_is_left_untouched():
    s = _edge_series()["trous_de_nan"]
    before = s.copy(deep=True)
    kalman_fast.kalman_filtered_level(s, 150)
    pd.testing.assert_series_equal(s, before, check_exact=True)


def test_extreme_magnitudes_use_the_original_computation(monkeypatch):
    s = _walk(60, 4) * 1e70               # variance ~1e142 : LAPACK met à l'échelle
    ref = kalman_fast._reference(s, 40)
    calls = _count_reference(monkeypatch)
    _assert_bit_identical(kalman_fast.kalman_filtered_level(s, 40), ref)
    assert calls[0] == 1


@pytest.mark.filterwarnings("ignore:overflow encountered")
def test_overflowing_variance_raises_like_the_original():
    s = _walk(60, 5) * 1e200              # variance infinie : pykalman lève, la version rapide aussi
    with pytest.raises(ValueError):
        kalman_fast._reference(s, 40)
    with pytest.raises(ValueError):
        kalman_fast.kalman_filtered_level(s, 40)


def test_filter_refuses_parameters_outside_the_verified_range():
    v = np.arange(5.0)
    for r, q in [(np.nan, 1.0), (1.0, np.nan), (np.inf, 1.0), (1.0, np.inf), (0.0, 1.0), (-1.0, 1.0), (1.0, -1.0), (1e101, 1.0), (1e-101, 1.0),
                 (1e-101, 0.0)]:
        assert kalman_fast.local_level_filter(v, 0.0, r, q) is None
    assert kalman_fast.local_level_filter(np.array([1.0, np.inf, 2.0]), 0.0, 1.0, 1.0) is None


@pytest.mark.parametrize("n_jobs", [1, 2])
def test_parametric_pool_is_identical_in_process_and_in_workers(n_jobs):
    raw = pd.DataFrame({name: _walk(300, seed).to_numpy() for seed, name in enumerate(["AAA", "BBB", "CCC"])},
                       index=pd.bdate_range("2000-01-03", periods=300))
    raw.iloc[::17, 1] = np.nan
    parts = parametric_parallel.build_parts(raw, ["vol_models"], ["kalman"], 200, 250, None, None, n_jobs)
    assert len(parts) == 3
    for col, part in zip(raw.columns, parts, strict=True):
        assert list(part.columns) == [f"{col}_kalman_filtered"]
        _assert_bit_identical(part.iloc[:, 0].rename("kalman_filtered"), kalman_fast._reference(raw[col], 200))
