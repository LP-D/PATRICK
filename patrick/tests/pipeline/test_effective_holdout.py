"""ADR 0046 : durée du holdout d'un lot selon son horizon non descriptif le plus long (18 mois avec h20, 24 mois avec h30)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.config import defaults as D
from patrick.config.schema import RunConfig
from patrick.pipeline import engine


def test_required_months_follow_the_longest_non_descriptive_horizon():
    assert D.required_holdout_months([1, 5, 10, 15]) is None
    assert D.required_holdout_months([5, 20]) == 18
    assert D.required_holdout_months([20, 30]) == 24
    assert D.required_holdout_months([1, 60]) == 24                  # au-delà de h30 : maximum du schéma
    assert D.required_holdout_months([1, 252]) is None               # h252 descriptif (ADR 0045)
    assert D.required_holdout_months([5, *D.DESCRIPTIVE_HORIZONS]) is None
    assert D.required_holdout_months([]) is None


def _dates(years: float) -> pd.DatetimeIndex:
    return pd.bdate_range(end="2026-12-18", periods=int(years * 261))


def test_effective_months_raise_the_configured_value_but_never_lower_it():
    dates = _dates(12)
    assert engine._effective_holdout_months(dates, [5, 30], 15, 0.4) == 24
    assert engine._effective_holdout_months(dates, [5, 20], 12, 0.4) == 18
    assert engine._effective_holdout_months(dates, [5, 20], 24, 0.4) == 24      # valeur de profil plus haute : gardée
    assert engine._effective_holdout_months(dates, [1, 10], 12, 0.4) == 12      # jusqu'à h15 : inchangée
    assert engine._effective_holdout_months(dates, [30], 0, 0.4) == 0           # holdout désactivé : reste désactivé


def test_a_short_history_keeps_the_longest_holdout_it_can_afford():
    dates = _dates(3.0)
    full = engine._effective_holdout_months(dates, [30], 15, 0.4)
    assert 15 < full < 24
    assert engine._walk_forward_span(dates, full, 0.4) < len(dates)            # holdout gardé
    assert engine._walk_forward_span(dates, full + 1, 0.4, warn=False) == len(dates)
    tiny = _dates(1.5)                                                          # même 15 mois ne tiennent pas : comme avant
    assert engine._effective_holdout_months(tiny, [30], 15, 0.4) == 15


def _config(horizons: list[int], months: int = 15, scheme: str = "walkforward") -> RunConfig:
    return RunConfig.model_validate({
        "name": "holdout_effectif",
        "objective": {"target_symbol": "^T", "horizons": horizons, "regimes": ["GLOBAL"]},
        "universe": {"yf_tickers": ["X"]},
        "features": {"families": ["technical"]},
        "validation": {"scheme": scheme, "n_wf_folds": 2, "min_train_frac": 0.4, "holdout_months": months,
                       "n_groups": 4, "k_test_groups": 1},
        "selection": {"method": "shap", "n_features_grid": [4], "shap_sample": 80},
        "sampler": {"candidates": ["none"]},
        "models": {"algos": ["LightGBM"]},
        "tuning": {"enabled": False},
    })


def _raw(years: float = 12) -> pd.DataFrame:
    dates = _dates(years)
    rng = np.random.default_rng(3)
    return pd.DataFrame({"IDX_T": 100 * np.cumprod(1 + rng.normal(0, 0.01, len(dates))),
                         "X": 50 * np.cumprod(1 + rng.normal(0, 0.01, len(dates)))}, index=dates)


def test_apply_raises_a_walkforward_batch_and_logs_it(capsys):
    config = _config([5, 30])
    engine._apply_effective_holdout(_raw(), config)
    assert config.validation.holdout_months == 24
    assert "[HOLDOUT] 15 -> 24 months" in capsys.readouterr().out
    cpcv = _config([5, 30], scheme="cpcv")                                      # pas de holdout terminal : rien à relever
    engine._apply_effective_holdout(_raw(), cpcv)
    assert cpcv.validation.holdout_months == 15


class _Stop(Exception):
    pass


@pytest.mark.parametrize("snapshot_id, expected", [(None, 24), ("snap", 15)])
def test_the_pipeline_applies_it_before_alignment_and_only_on_a_fresh_run(tmp_path, monkeypatch, snapshot_id, expected):
    """Un run neuf relève la durée avant l'alignement (et donc avant l'enregistrement de `config_json`) ; une reprise rejoue la durée
    enregistrée dans sa configuration."""
    from patrick.data.store import DataStore

    seen: list[int] = []

    def stop(raw, config, resumed):
        seen.append(config.validation.holdout_months)
        raise _Stop

    raw = _raw()
    monkeypatch.setattr(engine, "ingest", lambda *a, **k: raw)
    monkeypatch.setattr(engine, "ensure_launchable_target", lambda raw, *a, **k: raw)
    monkeypatch.setattr(engine, "load_snapshot", lambda *a, **k: raw)
    monkeypatch.setattr(engine, "_align_raw", stop)
    with pytest.raises(_Stop):
        engine.run_pipeline(_config([5, 30]), store=DataStore(root=str(tmp_path / "store")), db_path=str(tmp_path / "p.db"),
                            snapshot_id=snapshot_id)
    assert seen == [expected]
