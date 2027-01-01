"""`hmm_fast` donne les mêmes probabilités que les deux filtres HMM d'origine, à l'arrondi près (1e-9), et leur laisse la main quand il ne
peut pas calculer. L'oracle est la fonction d'origine, avec la même graine et le même hmmlearn."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from threadpoolctl import threadpool_limits

from patrick.features import hmm_fast, pool_cache, regime_detection, vol_models

TOLERANCE = 1e-9
ROOT = Path(__file__).resolve().parents[2]


def _prices(n: int = 700, seed: int = 0) -> pd.Series:
    rng = np.random.default_rng(seed)
    vol = np.where((np.arange(n) // 90) % 3 == 2, 0.03, 0.007)
    return pd.Series(100 * np.exp(np.cumsum(rng.standard_t(4, n) * vol)), index=pd.bdate_range("2010-01-04", periods=n), name="px")


@pytest.fixture(autouse=True)
def _one_thread():
    """Sur plusieurs fils, l'estimation d'origine change au dernier chiffre d'un appel à l'autre (k-means) : comparer à un seul fil."""
    with threadpool_limits(1):
        yield


@pytest.fixture
def no_reference(monkeypatch):
    """Échoue si la version rapide se rabat sur le calcul d'origine."""
    def refuse(*args, **kwargs):
        raise AssertionError("série ordinaire passée par le calcul d'origine")
    monkeypatch.setattr(hmm_fast, "_reference_states", refuse)
    monkeypatch.setattr(hmm_fast, "_reference_probs", refuse)


STATES, PROBS = hmm_fast._reference_states, hmm_fast._reference_probs


def test_both_fast_versions_are_installed():
    # Échoue si l'une des fonctions d'origine a changé : revérifier `hmm_fast`, puis mettre à jour son empreinte.
    assert hmm_fast.STATES_INSTALLED and hmm_fast.PROBS_INSTALLED
    assert vol_models.hmm_filtered_states is hmm_fast.hmm_filtered_states
    assert regime_detection._causal_forward_filtered_probs is hmm_fast.causal_forward_filtered_probs


def test_feature_cache_fingerprint_does_not_read_this_module():
    assert "hmm_fast.py" not in pool_cache._FEATURE_SOURCES


@pytest.mark.parametrize("n_states", [2, 3, 4])
@pytest.mark.parametrize("fit_end", [None, 50, 450])
def test_states_match_the_original(n_states, fit_end, no_reference):
    s = _prices(seed=n_states)
    s.iloc[[0, 100, 101]] = np.nan
    pd.testing.assert_frame_equal(hmm_fast.hmm_filtered_states(s, n_states, 42, fit_end), STATES(s, n_states, 42, fit_end),
                                  check_exact=False, rtol=0, atol=TOLERANCE)


@pytest.mark.parametrize("n_states", [2, 3, 4])
@pytest.mark.parametrize("fit_end", [None, 50, 450])
def test_regime_probabilities_match_the_original(n_states, fit_end, no_reference):
    x = _prices(seed=n_states).pct_change().dropna().to_numpy().reshape(-1, 1)
    fast, model = hmm_fast.causal_forward_filtered_probs(x, n_states, 42, fit_end)
    ref, ref_model = PROBS(x, n_states, 42, fit_end)
    np.testing.assert_allclose(fast, ref, rtol=0, atol=TOLERANCE)
    np.testing.assert_array_equal(model.means_, ref_model.means_)
    np.testing.assert_array_equal(model.covars_, ref_model.covars_)


def test_the_filter_does_not_read_the_future(no_reference):
    s = _prices()
    changed = s.copy()
    changed.iloc[600:] *= 3
    a, b = (hmm_fast.hmm_filtered_states(v, 2, 42, 450) for v in (s, changed))
    pd.testing.assert_frame_equal(a.iloc[:590], b.iloc[:590], check_exact=True)


def test_a_short_series_gives_none(no_reference):
    assert hmm_fast.hmm_filtered_states(_prices(100)) is None


def test_without_numba_the_original_runs(monkeypatch):
    s = _prices(300)
    x = s.pct_change().dropna().to_numpy().reshape(-1, 1)
    monkeypatch.setitem(sys.modules, "numba", None)          # `import numba` lève ImportError
    hmm_fast._compiled.cache_clear()
    try:
        pd.testing.assert_frame_equal(hmm_fast.hmm_filtered_states(s), STATES(s), check_exact=True)
        np.testing.assert_array_equal(hmm_fast.causal_forward_filtered_probs(x, 2, 42, None)[0], PROBS(x, 2, 42, None)[0])
    finally:
        hmm_fast._compiled.cache_clear()


def test_a_non_finite_result_is_left_to_the_original(monkeypatch):
    s = _prices(300)
    monkeypatch.setattr(hmm_fast, "forward_filter", lambda x, model: None)
    pd.testing.assert_frame_equal(hmm_fast.hmm_filtered_states(s), STATES(s), check_exact=True)


def test_importing_the_features_does_not_import_numba():
    code = "import sys, patrick.features; sys.exit('numba' in sys.modules)"
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT)}, check=False)
    assert done.returncode == 0


def test_processes_starting_together_share_the_compiled_cache(tmp_path):
    """Les workers du pool paramétrique compilent en même temps dans le même dossier : aucun ne doit planter."""
    code = "from patrick.features import hmm_fast; import sys; sys.exit(hmm_fast._compiled() is None)"
    env = {**os.environ, "PYTHONPATH": str(ROOT), "NUMBA_CACHE_DIR": str(tmp_path)}
    procs = [subprocess.Popen([sys.executable, "-c", code], cwd=ROOT, env=env) for _ in range(3)]
    assert [p.wait(timeout=120) for p in procs] == [0, 0, 0]
