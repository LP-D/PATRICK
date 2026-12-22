"""`kalman_variants_fast._filtered` donne exactement ce que donnait `kalman_variants._filtered` : mêmes octets pour chaque valeur (NaN et signe
du zéro compris), même index, même nom, même type. L'oracle est la fonction d'origine, qui appelle le vrai pykalman.

Pas de marque `slow` : ces tests passent aussi dans la CI (Linux), comme ceux de `test_kalman_fast.py`.
"""
from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
import pykalman
import pytest

from patrick.features import (
    kalman_fast,
    kalman_variants,
    kalman_variants_fast,
    parametric_parallel,
    pool_cache,
    vol_models,
)

NAMES = {False: "kalman_mm_filtered", True: "kalman_em_filtered"}
PUBLIC = {False: kalman_variants.kalman_moments_level, True: kalman_variants.kalman_em_level}


def _assert_bit_identical(fast: pd.Series, ref: pd.Series) -> None:
    pd.testing.assert_index_equal(fast.index, ref.index, exact=True)
    assert fast.name == ref.name
    assert fast.dtype == ref.dtype == np.float64
    # Comparaison des octets : `check_exact=True` tiendrait -0.0 et 0.0 pour égaux.
    a, b = fast.to_numpy().view(np.uint64), ref.to_numpy().view(np.uint64)
    diff = np.flatnonzero(a != b)
    assert diff.size == 0, (f"{diff.size} valeurs diffèrent, première en position {diff[0]} : "
                            f"{float(fast.iloc[diff[0]]).hex()} au lieu de {float(ref.iloc[diff[0]]).hex()}")


def _reference(s: pd.Series, fit_end: int | None, em: bool = False) -> pd.Series:
    return kalman_variants_fast._reference(s, fit_end, NAMES[em], em)


def _walk(n: int, seed: int, vol: float = 0.01, noise: float = 0.0, name: str | None = "px") -> pd.Series:
    rng = np.random.default_rng(seed)
    level = 100 * np.exp(np.cumsum(rng.normal(0, vol, n)))
    return pd.Series(level + rng.normal(0, noise, n), index=pd.bdate_range("2000-01-03", periods=n), name=name)


def _count(monkeypatch, owner, attribute: str) -> list[int]:
    calls = [0]
    real = getattr(owner, attribute)

    def counted(*args, **kwargs):
        calls[0] += 1
        return real(*args, **kwargs)

    monkeypatch.setattr(owner, attribute, counted)
    return calls


def test_fast_version_is_installed_in_kalman_variants():
    # Échoue si `kalman_variants._filtered` a changé : revérifier ce module, puis mettre à jour `_REFERENCE_SOURCE_SHA256`.
    assert kalman_variants_fast.INSTALLED
    assert kalman_variants._filtered is kalman_variants_fast._filtered
    assert kalman_variants_fast._reference is not kalman_variants_fast._filtered


def test_feature_cache_fingerprints_do_not_read_this_module():
    assert "kalman_variants_fast.py" not in pool_cache._FEATURE_SOURCES
    assert kalman_variants.__file__ != kalman_variants_fast.__file__      # `CODE_HASH` ne lit que `kalman_variants.py`


@pytest.mark.parametrize("em", [False, True])
def test_registry_runs_the_fast_version_without_the_pykalman_filter(monkeypatch, em):
    s, model = _walk(120, 0, noise=0.3), "kalman_em" if em else "kalman_mm"
    ref = _reference(s, 80, em)
    filters = _count(monkeypatch, pykalman.KalmanFilter, "filter")
    ems = _count(monkeypatch, pykalman.KalmanFilter, "em")
    out = vol_models.build_vol_model_features_parametric(s, prefix="px", models=[model], fit_end_idx=80)
    assert (filters[0], ems[0]) == (0, int(em))               # l'estimation EM reste celle de pykalman
    assert list(out.columns) == [f"px_{NAMES[em]}"]
    _assert_bit_identical(out.iloc[:, 0].rename(NAMES[em]), ref)


@pytest.mark.parametrize("fit_end", [None, 0, 4, 5, 6, 250, 499, 500, 10_000])
@pytest.mark.parametrize("seed, vol, noise", [(0, 0.01, 0.0), (1, 0.0005, 0.5), (2, 0.08, 5.0)])
def test_moments_identical_on_random_walks(fit_end, seed, vol, noise):
    s = _walk(500, seed, vol, noise)
    _assert_bit_identical(kalman_variants.kalman_moments_level(s, fit_end), _reference(s, fit_end))


def _smooth_trend() -> pd.Series:
    """Différences positivement corrélées : aucun bruit d'observation estimé, r au plancher (1e-12) et q ordinaire."""
    slope = pd.Series(np.random.default_rng(9).normal(0, 1, 340)).rolling(40).mean().dropna().to_numpy()
    return pd.Series(100 + np.cumsum(slope), index=pd.bdate_range("2000-01-03", periods=len(slope)), name="px")


def _edge_series() -> dict[str, pd.Series]:
    base = _walk(300, 7, noise=0.4)
    noise = np.random.default_rng(8).normal(0, 1, 300)
    out = {}
    s = base.copy(); s.iloc[:50] = np.nan; out["nan_au_debut"] = s
    s = base.copy(); s.iloc[:200] = np.nan; out["commence_apres_la_coupe"] = s
    for left in (4, 5, 6):
        s = base.copy(); s.iloc[:150 - left] = np.nan; out[f"{left}_valeurs_avant_la_coupe"] = s
    s = base.copy(); s.iloc[120:131] = np.nan; s.iloc[200] = np.nan; s.iloc[-3:] = np.nan; out["trous_de_nan"] = s
    s = base.copy(); s.iloc[:] = np.nan; out["tout_nan"] = s
    s = base.copy(); s.iloc[:] = np.nan; s.iloc[150] = 3.0; out["une_seule_valeur"] = s
    s = base.copy(); s.iloc[0] = -np.inf; s.iloc[80] = np.inf; s.iloc[160] = -np.inf; out["infinis"] = s
    out["constante"] = pd.Series(np.full(300, 5.0), index=base.index, name="px")
    out["zeros"] = pd.Series(np.zeros(300), index=base.index, name="px")
    s = pd.Series(np.zeros(300), index=base.index, name="px"); s.iloc[:20] = np.nan; s.iloc[20:40] = -0.0; s.iloc[100:120] = -0.0
    out["zeros_negatifs_apres_nan"] = s
    out["tendance_lisse"] = _smooth_trend()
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
def test_moments_identical_on_edge_series(case, fit_end, monkeypatch):
    s = _edge_series()[case]
    ref = _reference(s, fit_end)
    calls = _count(monkeypatch, kalman_variants_fast, "_reference")
    with warnings.catch_warnings():
        warnings.simplefilter("error")    # aucun avertissement nouveau
        fast = kalman_variants.kalman_moments_level(s, fit_end)
    _assert_bit_identical(fast, ref)
    assert calls[0] == 0, "série ordinaire passée par le calcul d'origine"


def test_edge_series_reach_the_floor_of_both_covariances():
    """Sans ces cas, la plage 1e-12 à 1e-6 de `pinv` ne serait vérifiée que hors du filtre."""
    series, floor = _edge_series(), kalman_variants._FLOOR
    assert kalman_variants.moment_covariances(series["constante"].to_numpy()) == (floor, floor)
    r, q = kalman_variants.moment_covariances(series["tendance_lisse"].to_numpy())
    assert r == floor and q > 1e-6


@pytest.mark.parametrize("em", [False, True])
@pytest.mark.parametrize("n", [0, 1, 4, 5, 6, 7])
@pytest.mark.parametrize("fit_end", [None, 2, 6])
def test_identical_on_short_series(n, fit_end, em):
    s = _walk(n, 3)
    _assert_bit_identical(PUBLIC[em](s, fit_end), _reference(s, fit_end, em))


@pytest.mark.parametrize("case", ["nan_au_debut", "commence_apres_la_coupe", "5_valeurs_avant_la_coupe", "trous_de_nan", "constante",
                                  "zeros_negatifs_apres_nan", "tendance_lisse", "minuscules", "grands", "saut_apres_la_coupe"])
def test_em_identical_on_edge_series(case, monkeypatch):
    s = _edge_series()[case]
    ref = _reference(s, 150, em=True)
    calls = _count(monkeypatch, pykalman.KalmanFilter, "filter")
    _assert_bit_identical(kalman_variants.kalman_em_level(s, 150), ref)
    assert calls[0] == 0


def test_input_series_is_left_untouched():
    s = _edge_series()["trous_de_nan"]
    before = s.copy(deep=True)
    kalman_variants.kalman_moments_level(s, 150)
    pd.testing.assert_series_equal(s, before, check_exact=True)


def test_extreme_magnitudes_use_the_original_computation(monkeypatch):
    s = _walk(60, 4, noise=0.3) * 1e70    # variance ~1e138 : LAPACK met à l'échelle
    ref, ref_em = _reference(s, 40), _reference(s, 40, em=True)
    calls = _count(monkeypatch, kalman_variants_fast, "_reference")
    ems = _count(monkeypatch, pykalman.KalmanFilter, "em")
    _assert_bit_identical(kalman_variants.kalman_moments_level(s, 40), ref)
    assert (calls[0], ems[0]) == (1, 0)
    _assert_bit_identical(kalman_variants.kalman_em_level(s, 40), ref_em)
    assert (calls[0], ems[0]) == (1, 1)   # la passe finale de pykalman, sans refaire l'estimation


@pytest.mark.filterwarnings("ignore:overflow encountered", "ignore:invalid value encountered")
@pytest.mark.parametrize("em", [False, True])
def test_overflowing_variance_raises_like_the_original(em):
    s = _walk(60, 5) * 1e200              # variance infinie : pykalman lève, la version rapide aussi
    with pytest.raises(ValueError):
        _reference(s, 40, em)
    with pytest.raises(ValueError):
        PUBLIC[em](s, 40)


def test_the_covariances_are_read_from_kalman_variants_at_each_call(monkeypatch):
    """Changer l'estimation (donc `CODE_HASH`) change aussi la version rapide : rien n'est recopié ici."""
    s = _walk(80, 6, noise=0.5)
    before = kalman_variants.kalman_moments_level(s, 60)
    monkeypatch.setattr(kalman_variants, "moment_covariances", lambda fit_values: (4.0, 0.5))
    after = kalman_variants.kalman_moments_level(s, 60)
    assert not after.equals(before)
    _assert_bit_identical(after, _reference(s, 60))


@pytest.mark.parametrize("n_jobs", [1, 2])
def test_parametric_pool_is_identical_in_process_and_in_workers(n_jobs):
    raw = pd.DataFrame({name: _walk(300, seed, noise=0.2).to_numpy() for seed, name in enumerate(["AAA", "BBB", "CCC"])},
                       index=pd.bdate_range("2000-01-03", periods=300))
    raw.iloc[::17, 1] = np.nan
    raw.iloc[:60, 2] = np.nan
    parts = parametric_parallel.build_parts(raw, ["vol_models"], ["kalman_mm"], 200, 250, None, None, n_jobs)
    assert len(parts) == 3
    for col, part in zip(raw.columns, parts, strict=True):
        assert list(part.columns) == [f"{col}_kalman_mm_filtered"]
        _assert_bit_identical(part.iloc[:, 0].rename("kalman_mm_filtered"), _reference(raw[col], 200))


def test_the_shared_filter_covers_the_floor_of_the_moments():
    assert kalman_fast._MIN_MAGNITUDE < kalman_variants._FLOOR
