"""ADR 0045, décision 4 (2026-12-18) : la frontière du holdout est fermée.

L'étiquette d'une ligne est faite du cours h séances plus loin. Avant ce changement, deux sortes de lignes voyaient ainsi des cours
du holdout :

- les h dernières lignes de l'entraînement du holdout (`engine._evaluate_holdout`), sans purge ;
- les h dernières lignes de test du dernier pli walk-forward (`engine._FoldContext`), sur lesquelles le modèle était choisi.

Avec `validation.holdout_boundary_purge` (vrai pour un run neuf), les premières sortent de l'entraînement et le dernier pli s'arrête
h lignes avant le holdout. Faux, l'ancien comportement est rejoué (runs enregistrés, hachage inchangé).
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.config.schema import RunConfig
from patrick.pipeline import engine
from patrick.pipeline.identity import _config_hash

N, N_WF, H = 600, 500, 5
CUTS = [300, 400, N_WF]
TARGET = "IDX_T"


def _pool() -> pd.DataFrame:
    rng = np.random.default_rng(3)
    idx = pd.bdate_range("2015-01-01", periods=N)
    return pd.DataFrame({TARGET: 100 * np.cumprod(1 + rng.normal(0, 0.01, N)),
                         "F1": rng.normal(size=N), "F2": rng.normal(size=N)}, index=idx)


class _Pools:
    """Le constructeur de variables réduit à son rôle ici : la même table pour chaque coupure (cours du holdout compris, comme le vrai)."""

    def __init__(self, pool: pd.DataFrame):
        self.pool, self.fold_cuts = pool, CUTS

    def get(self, cut: int) -> pd.DataFrame:
        return self.pool


def _config(on: bool) -> RunConfig:
    return RunConfig.model_validate({"name": "b", "objective": {"target_symbol": "^T", "horizons": [H], "regimes": ["GLOBAL"]},
                                     "validation": {"holdout_boundary_purge": on}})


def _test_dates(on: bool, fold_idx: int, *, holdout_follows: bool = True) -> list[str]:
    pool = _pool()
    ctx = engine._FoldContext(_Pools(pool), TARGET, ["F1", "F2"], _config(on), pool.index[:N_WF], CUTS,
                              holdout_follows=holdout_follows)
    prepared = ctx.prepare(H, fold_idx, "GLOBAL")
    assert prepared is not None
    return prepared.test_dates


def test_the_last_fold_stops_h_rows_before_the_holdout():
    dates = _pool().index
    old, new = _test_dates(False, 1), _test_dates(True, 1)
    # Avant : le dernier pli testait jusqu'à la veille du holdout, dont les h dernières étiquettes sont faites de cours du holdout.
    assert old[-1] == str(dates[N_WF - 1].date())
    assert new[-1] < str(dates[N_WF - H].date()) and new == [d for d in old if d < str(dates[N_WF - H].date())]
    assert len(old) - len(new) <= H


def test_earlier_folds_and_runs_without_holdout_are_unchanged():
    assert _test_dates(True, 0) == _test_dates(False, 0)
    assert _test_dates(True, 1, holdout_follows=False) == _test_dates(False, 1)


def test_a_horizon_longer_than_a_fold_drops_the_last_fold_and_shortens_the_one_before(capsys):
    """À h252, un pli (environ 260 lignes sur 10 ans d'historique) est à peine plus long que h : aucun pli ne teste les h dernières
    lignes avant le holdout. Le pli vidé est exclu avec l'avertissement habituel, et le run continue sans lui."""
    pool, long_h = _pool(), 120                                        # plis de 100 lignes ici
    # Sans l'embargo, qui retire déjà les h premières lignes de chaque pli de test (il viderait les deux plis à lui seul ici).
    config = RunConfig.model_validate({"name": "b", "objective": {"target_symbol": "^T", "horizons": [long_h], "regimes": ["GLOBAL"]},
                                       "validation": {"holdout_boundary_purge": True, "embargo_enabled": False}})
    ctx = engine._FoldContext(_Pools(pool), TARGET, ["F1", "F2"], config, pool.index[:N_WF], CUTS, holdout_follows=True)
    assert ctx.prepare(long_h, 1, "GLOBAL") is None
    assert "fold 2 excluded" in capsys.readouterr().out
    before = ctx.prepare(long_h, 0, "GLOBAL").test_dates
    assert before[0] == str(pool.index[CUTS[0]].date()) and before[-1] < str(pool.index[N_WF - long_h].date())


class _Stop(Exception):
    pass


def _holdout_train_dates(on: bool, monkeypatch) -> pd.DatetimeIndex:
    """Les dates d'entraînement du holdout, lues au moment où le modèle serait entraîné."""
    seen = {}

    def spy(config, target_series, tr_mask, te_mask, horizon):
        seen["train"] = target_series.index[tr_mask]
        raise _Stop

    monkeypatch.setattr(engine, "_select", lambda *a, **k: [0, 1])
    monkeypatch.setattr(engine, "_value_data", spy)
    pool = _pool()
    best = {"horizon": H, "regime": "GLOBAL", "N": 2, "sampler": "none", "algo": "XGBoost", "best_params": {}}
    with pytest.raises(_Stop):
        engine._evaluate_holdout(None, "snap", _Pools(pool), TARGET, ["F1", "F2"], _config(on), pool.index, N_WF, best, 42,
                                 purpose="final_eval")
    return seen["train"]


def test_no_holdout_training_label_reaches_the_holdout(monkeypatch):
    dates = _pool().index
    old, new = _holdout_train_dates(False, monkeypatch), _holdout_train_dates(True, monkeypatch)
    assert old[-1] == dates[N_WF - 1]                       # avant : la veille du holdout, étiquette faite de ses cours
    assert new[-1] < dates[N_WF - H]                        # aucune étiquette d'entraînement n'atteint le holdout
    assert list(new) == [d for d in old if d < dates[N_WF - H]]


def test_the_switch_is_off_for_a_stored_run_and_out_of_its_hash():
    """Un run enregistré avant le champ est relu avec `False` (l'ancien comportement) et garde son hachage ; un run neuf le change."""
    stored = _config(False)
    old_json = stored.model_dump_json(exclude={"validation": {"holdout_boundary_purge"}})       # configuration d'avant le champ
    assert RunConfig.from_stored_json(old_json).validation.holdout_boundary_purge is False
    assert _config_hash(RunConfig.model_validate_json(old_json)) == _config_hash(stored)
    assert _config_hash(_config(True)) != _config_hash(stored)
