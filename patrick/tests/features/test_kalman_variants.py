"""Paquet 2 des 200 idées : filtre de Kalman des runs neufs (C9, C10, A6), cible sans `bfill` (C9), purge CPCV par la plus longue
fenêtre des variables (A12). Les runs enregistrés gardent l'ancien filtre (`kalman`) et leur purge."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.config import defaults as D
from patrick.config.schema import RunConfig
from patrick.data.store import DataStore
from patrick.features import kalman_variants as kv
from patrick.features import lookback, vol_models
from patrick.features import target as feat_target
from patrick.pipeline import engine, identity
from patrick.validation import cpcv as cpcv_module


def _trending(n: int, seed: int = 0) -> pd.Series:
    rng = np.random.default_rng(seed)
    level = 100 + np.cumsum(rng.normal(0.05, 1.0, n))
    return pd.Series(level + rng.normal(0, 0.5, n), index=pd.bdate_range("2005-01-03", periods=n))


def test_the_moment_estimates_do_not_depend_on_the_train_length_unlike_the_old_rule():
    """C10 : sur un cours en tendance, 10 % de la variance du NIVEAU croît avec le train ; les moments des différences, non."""
    y = _trending(6000).to_numpy()
    short, long_ = kv.moment_covariances(y[:1500]), kv.moment_covariances(y[:6000])
    assert short[0] == pytest.approx(0.25, abs=0.1) and long_[0] == pytest.approx(0.25, abs=0.1)     # vrai bruit : 0,25
    assert short[1] == pytest.approx(1.0, abs=0.15) and long_[1] == pytest.approx(1.0, abs=0.15)     # vraie variance d'état : 1
    old_short, old_long = 0.1 * np.var(y[:1500]), 0.1 * np.var(y[:6000])
    assert old_long > 20 * old_short                                                                  # l'ancienne règle dérive


def test_the_new_filter_is_causal_fits_on_the_train_and_starts_at_the_first_known_value():
    """C9 : avant la première valeur connue, rien (l'ancien filtre y mettait une valeur future) ; changer l'avenir ne change pas le passé."""
    s = _trending(1200)
    s.iloc[:100] = np.nan
    out = kv.kalman_moments_level(s, fit_end_idx=800)
    assert out.iloc[:100].isna().all() and out.iloc[100:].notna().all()
    future = s.copy()
    future.iloc[900:] += 40.0
    again = kv.kalman_moments_level(future, fit_end_idx=800)
    pd.testing.assert_series_equal(out.iloc[:900], again.iloc[:900])
    old = vol_models.kalman_filtered_level(s, fit_end_idx=800)
    assert old.iloc[:100].notna().all()                                                 # l'ancien filtre, rejoué tel quel


def test_the_new_models_go_through_the_vol_model_registry_with_their_own_columns():
    s = _trending(400)
    df = vol_models.build_vol_model_features_parametric(s, prefix="PX", models=["kalman_mm", "kalman"], fit_end_idx=300)
    assert list(df.columns) == ["PX_kalman_mm_filtered", "PX_kalman_filtered"]
    em = kv.kalman_em_level(s, fit_end_idx=300)
    assert em.name == "kalman_em_filtered" and em.notna().all()


def test_a_fresh_run_swaps_the_old_filter_and_the_form_still_shows_it_as_kalman():
    assert kv.new_run_models(["egarch", "kalman", "hmm", "kalman_mm"]) == ["egarch", "kalman_mm", "hmm"]
    assert kv.form_models(["egarch", "kalman_mm"]) == ["egarch", "kalman"]
    assert "kalman_em" in D.ALL_VOL_MODELS


def test_the_feature_cache_key_carries_the_filter_code_only_for_the_runs_that_use_it():
    old = RunConfig.model_validate({"objective": {"target_symbol": "^GSPC"}})
    assert "kalman" in old.features.vol_models and "kalman_code" not in identity._features_payload(old)
    new = old.model_copy(deep=True)
    new.features.vol_models = kv.new_run_models(new.features.vol_models)
    assert identity._features_payload(new)["kalman_code"] == kv.CODE_HASH
    assert engine._config_hash(new) != engine._config_hash(old)


def test_the_longest_feature_window_sets_the_cpcv_post_test_purge():
    """A12 : 252 barres pour les familles par défaut ; cycles longs et fenêtres Guida regardent jusqu'à 756 barres."""
    base = RunConfig.model_validate({"objective": {"target_symbol": "^GSPC"}})
    assert lookback.max_feature_lookback(base) == cpcv_module.CPCV_FEATURE_LOOKBACK_BARS
    lc = base.model_copy(deep=True)
    lc.features.families = [*lc.features.families, "long_cycle"]
    assert lookback.max_feature_lookback(lc) == 756
    guida = base.model_copy(deep=True)
    guida.features.enable_guida_features = True
    assert lookback.max_feature_lookback(guida) == max(D.GUIDA_LOOKBACKS)


class _Stop(Exception):
    pass


@pytest.mark.parametrize(("snapshot_id", "families", "models", "purge"), [
    (None, ["technical", "long_cycle", "vol_models"], ["egarch", "kalman_mm"], 756),
    (None, ["technical", "vol_models"], ["egarch", "kalman_mm"], 252),
    ("snap", ["technical", "long_cycle", "vol_models"], ["egarch", "kalman"], None),
])
def test_only_a_fresh_run_gets_the_new_filter_and_the_lookback_purge(tmp_path, monkeypatch, snapshot_id, families, models, purge):
    def stop():
        raise _Stop

    monkeypatch.setattr(engine, "_reset_calibration_skips", stop)                 # appelé juste après les règles des runs neufs
    config = RunConfig.model_validate({"objective": {"target_symbol": "^GSPC"},
                                       "features": {"families": families, "vol_models": ["egarch", "kalman"]}})
    with pytest.raises(_Stop):
        engine.run_pipeline(config, store=DataStore(root=str(tmp_path / "store")), db_path=str(tmp_path / "t.db"),
                            snapshot_id=snapshot_id)
    assert config.features.vol_models == models
    assert config.validation.cpcv_post_test_purge_bars == purge


def test_a_target_series_that_starts_late_gets_no_invented_labels():
    """C9 côté cible : avant la première cotation, pas de rendement, donc pas d'étiquette (l'ancien `bfill` y mettait des rendements nuls)."""
    rng = np.random.default_rng(1)
    idx = pd.bdate_range("2010-01-01", periods=1200)
    px = pd.Series(100 * np.cumprod(1 + rng.normal(0.0003, 0.01, 1200)), index=idx)
    full, _reg, _thr = feat_target.build_target(px, 5, 900, 0.003)
    late = px.copy()
    late.iloc[:150] = np.nan
    cut, _reg2, _thr2 = feat_target.build_target(late, 5, 900, 0.003)
    assert cut.index[0] >= idx[150] and len(cut) < len(full)
