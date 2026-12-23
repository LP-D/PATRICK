"""Cible dont l'historique vient d'être recollé (`ingest.TARGET_REPAIRED_ATTR`) : son OHLC, lui, peut avoir des trous (23/12/2026).

Le cours de `CT=F` se retrouve dans les instantanés du magasin, pas son ouverture, son plus haut ni son plus bas. `engine` prolonge l'OHLC
par report : une séance manquante donne une volatilité fausse, pas une case vide. Un modèle qui en lit une n'écrit donc rien tant que sa
fenêtre a un trou ; les autres modèles de la cible prédisent."""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import pytest
from sklearn.preprocessing import RobustScaler
from test_predict_pass_memo import (  # noqa: F401  (fixture)
    _LinearModel,
    _run_pass,
    _WindowModel,
    pass_setup,
)

from patrick.data.ingest import TARGET_REPAIRED_ATTR
from patrick.live import ohlc_holes
from patrick.live import predict as predict_module
from patrick.pipeline import engine

VOL = "TGT_yz_10d"


@pytest.fixture
def ohlc_pass(pass_setup, monkeypatch):  # noqa: F811
    """Le modèle à 1 jour lit une volatilité OHLC de la cible, comme le réseau à fenêtre (20 jours) ; les deux autres n'en lisent pas.
    `run(nom, séances absentes, reprise)` : les lignes écrites par la passe, `{horizon: {date: ligne}}`."""
    raw = pass_setup.raw
    rng = np.random.default_rng(3)
    close = raw["TGT"]
    open_ = close * np.exp(rng.normal(0, 0.004, len(close)))
    full = pd.DataFrame({"Open": open_, "High": np.maximum(open_, close) * 1.004, "Low": np.minimum(open_, close) * 0.996, "Close": close})
    horizon_of = {c.trial_id: c.horizon for c in pass_setup.candidates}
    for candidate, model in ((c, m) for c in pass_setup.candidates for h, m in ((1, _LinearModel), (20, _WindowModel)) if c.horizon == h):
        names = [pass_setup.bundles[candidate.artifact_path]["feature_names"][0], VOL]
        pass_setup.bundles[candidate.artifact_path].update(
            model=model(2, seed=5), feature_pool=names, feature_names=names, interaction_formulas=[],
            scaler=RobustScaler().fit(rng.normal(0, 0.02, (50, 2))))

    def run(name: str, absent=(), repaired: bool = True) -> dict:
        served = full.drop(index=list(absent))
        for module in (engine, ohlc_holes):
            monkeypatch.setattr(module, "download_ohlc", lambda *a, **k: served)

        def ingest(objective, universe, *a, **k):
            frame = raw.loc[universe.start_date:].copy()
            frame.attrs[TARGET_REPAIRED_ATTR] = repaired
            return frame

        monkeypatch.setattr(predict_module, "ingest", ingest)
        out: dict = {h: {} for h in horizon_of.values()}
        for row in _run_pass(pass_setup, name):
            out[horizon_of[row[0]]][next(v for v in row if isinstance(v, str) and v.startswith("20"))[:10]] = row
        return out
    return raw, run


def test_a_repaired_target_with_all_its_ohlc_predicts_as_before(ohlc_pass):
    _, run = ohlc_pass
    healthy = run("healthy", repaired=False)
    assert len(healthy[1]) == 4 and len(healthy[20]) == 1                   # 3 barres de rattrapage et celle du jour ; réseau : celle du jour
    assert run("repaired") == healthy


def test_a_missing_ohlc_session_silences_only_the_models_that_read_it(ohlc_pass, caplog):
    raw, run = ohlc_pass
    healthy = run("healthy", repaired=False)
    with caplog.at_level(logging.WARNING, logger="patrick.live.ohlc_holes"):
        rows = run("hole", absent=[raw.index[-3]])

    assert set(rows[1]) == {str(raw.index[-4].date())}                      # la seule barre d'avant le trou
    assert rows[1][str(raw.index[-4].date())] == healthy[1][str(raw.index[-4].date())]
    assert rows[20] == {}
    assert (rows[5], rows[10]) == (healthy[5], healthy[10])
    said = [r.getMessage() for r in caplog.records if r.getMessage().startswith("NO SIGNAL")]
    assert said and all("^TGT" in m and str(raw.index[-3].date()) in m for m in said)


def test_the_window_network_also_needs_the_ohlc_of_its_first_rows(ohlc_pass):
    raw, run = ohlc_pass
    window = _WindowModel.window                                            # 3 lignes lues, dont la première remonte 10 séances et une clôture
    assert run("inside", absent=[raw.index[-1 - 10 - (window - 1)]])[20] == {}
    assert len(run("outside", absent=[raw.index[-2 - 10 - (window - 1)]])[20]) == 1


def test_a_healthy_target_keeps_its_rows_whatever_its_ohlc(ohlc_pass):
    """Rien ne change pour une cible servie en entier : l'OHLC en retard d'une séance y est un cas connu, traité ailleurs."""
    raw, run = ohlc_pass
    rows = run("late", absent=[raw.index[-1]], repaired=False)
    assert len(rows[1]) == 4 and len(rows[20]) == 1
