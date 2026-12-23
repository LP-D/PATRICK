"""Fichier importé (`user_<nom>`) comme variable d'un entraînement (IM18) : délai obligatoire, jamais lu en avance, hachage inchangé sans lui."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

from patrick.config.schema import RunConfig, UniverseConfig
from patrick.data import requested_series, user_series
from patrick.data.store import DataStore
from patrick.pipeline import identity

DAYS = pd.bdate_range("2024-01-01", periods=300)


@pytest.fixture
def store(tmp_path):
    s = DataStore(root=str(tmp_path / "s"))
    s.save("user_pmi", pd.DataFrame({"PMI composite": np.arange(300.0)}, index=DAYS))
    return s


def _config(**universe):
    return RunConfig.model_validate({"objective": {"target_symbol": "^GSPC"}, "universe": universe})


def test_a_value_is_never_read_before_its_publication(store):
    got = user_series.columns(store, {"user_pmi": 3}, DAYS)["user_pmi__PMI_composite"]
    assert got.iloc[:3].isna().all() and (got.iloc[3:].to_numpy() == np.arange(297.0)).all()


def test_a_weekend_value_waits_for_the_next_session_after_its_delay(tmp_path):
    s = DataStore(root=str(tmp_path / "w"))
    saturdays = pd.date_range("2024-01-06", periods=60, freq="W-SAT")
    s.save("user_w", pd.DataFrame({"v": np.arange(60.0)}, index=saturdays))
    got = user_series.columns(s, {"user_w": 1}, DAYS[DAYS <= saturdays[-1]])["user_w__v"]
    assert np.isnan(got.loc["2024-01-05"]) and got.loc["2024-01-08"] == 0.0 and got.loc["2024-01-12"] == 0.0 and got.loc["2024-01-15"] == 1.0


def test_an_outdated_or_missing_file_stops_the_ingestion_by_name(store):
    later = pd.bdate_range("2024-01-01", periods=330)
    with pytest.raises(user_series.UserSeriesError, match="user_pmi"):
        user_series.columns(store, {"user_pmi": 1}, later)
    with pytest.raises(user_series.UserSeriesError, match="user_absent"):
        user_series.columns(store, {"user_absent": 1}, DAYS)


@pytest.mark.parametrize("bad", [{"user_pmi": 0}, {"user_pmi": None}, {"user_pmi": 1000}, {"raw_SPY": 1}, {"user_../x": 1}])
def test_the_delay_is_mandatory_and_only_imported_files_are_accepted(bad):
    with pytest.raises(ValidationError):
        UniverseConfig(user_series=bad)


def test_without_an_imported_file_the_hash_and_the_series_mark_are_unchanged(monkeypatch, store):
    config, seen = _config(), []
    real = identity.hashlib.sha256
    monkeypatch.setattr(identity.hashlib, "sha256", lambda b=b"": (seen.append(b), real(b))[1])
    before = identity._config_hash(config)
    assert not any(b"user_series" in b for b in seen)
    assert identity._config_hash(_config(user_series={"user_pmi": 1})) != before
    assert identity._config_hash(_config(user_series={"user_pmi": 2})) != identity._config_hash(_config(user_series={"user_pmi": 1}))
    assert requested_series.requested(config.universe, store) == {"yf": [], "fred": {}}


def test_a_file_imported_again_is_not_served_from_the_old_table(store):
    universe = UniverseConfig(user_series={"user_pmi": 1})
    before = requested_series.digest(universe, store)
    store.save("user_pmi", pd.DataFrame({"PMI composite": np.arange(300.0) + 1}, index=DAYS))
    assert requested_series.digest(universe, store) != before


def test_ingestion_adds_the_columns_and_leaves_the_others_identical(store, monkeypatch, tmp_path):
    from conftest import OLD_ENOUGH_START

    from patrick.config.schema import DataQualityConfig, ObjectiveConfig
    from patrick.data import ingest as ingest_module
    from patrick.data.sources import yfinance_source

    monkeypatch.setenv("PATRICK_CACHE_ROOT", str(tmp_path / "cache"))
    days = pd.bdate_range(OLD_ENOUGH_START, pd.Timestamp.today().normalize())
    target = pd.Series(100 * np.cumprod(1 + np.random.default_rng(0).normal(0, 0.01, len(days))), index=days, name="TEST")
    monkeypatch.setattr(yfinance_source, "download_target", lambda *a, **k: target.copy())
    store.save("user_pmi", pd.DataFrame({"PMI composite": np.arange(float(len(days)))}, index=days))

    def run(**extra):
        universe = UniverseConfig(yf_tickers=[], fred_series={}, start_date=OLD_ENOUGH_START, **extra)
        return ingest_module.ingest(ObjectiveConfig(target_symbol="TEST"), universe, store, data_quality=DataQualityConfig())
    plain, with_file = run(), run(user_series={"user_pmi": 2})
    assert list(with_file.columns) == ["TEST", "user_pmi__PMI_composite"]
    pd.testing.assert_frame_equal(with_file[["TEST"]], plain, check_freq=False)
    assert with_file["user_pmi__PMI_composite"].iloc[-1] == len(days) - 3
    assert run(user_series={"user_pmi": 5})["user_pmi__PMI_composite"].iloc[-1] == len(days) - 6      # un autre délai : un autre tableau
    assert list(run().columns) == ["TEST"]


def test_the_column_becomes_variables_and_a_model_reading_it_keeps_it(store):
    from patrick.pipeline import engine
    from patrick.selection.universe_reduction import restrict_to_required_series

    config = _config(user_series={"user_pmi": 1}).model_copy(deep=True)
    config.features.families = ["technical"]
    rng = np.random.default_rng(2)
    raw = pd.DataFrame({c: 100 * np.cumprod(1 + rng.normal(0, 0.01, 300)) for c in ("IDX_GSPC", "SPY", "user_pmi__PMI_composite")}, index=DAYS)
    engine.download_ohlc, real = (lambda *a, **k: None), engine.download_ohlc
    try:
        pool = engine._build_base_feature_pool(raw, config, "IDX_GSPC")
    finally:
        engine.download_ohlc = real
    mine = [c for c in pool.columns if c.startswith("user_pmi__PMI_composite")]
    assert len(mine) > 5
    assert "user_pmi__PMI_composite" in restrict_to_required_series(raw, [mine[-1]], "IDX_GSPC").columns


# ------------------------------------------------------------------------------------------------ formulaire de lancement
def _submit(extra):
    from starlette.datastructures import FormData

    from patrick.webapp import forms
    base = [("horizons", "5"), ("regimes", "all"), ("families", "technical"), ("vol_models", "ewma"), ("samplers", "none"), ("algos", "LightGBM")]
    return forms.build_config_dict(FormData([*base, *extra]), target_symbol="^GSPC", name="t")


def test_the_form_requires_the_delay_of_a_ticked_file(monkeypatch, store):
    from patrick.webapp.i18n import server
    config, errors = _submit([("user_series", "user_pmi"), ("user_lag_user_pmi", "")])
    [message] = [e for e in errors if "user_pmi" in e]
    assert "required" in server.translate(message, "en") and "user_series" not in config["universe"]
    config, errors = _submit([("user_series", "user_pmi"), ("user_lag_user_pmi", "5")])
    assert not [e for e in errors if "user_pmi" in e] and config["universe"]["user_series"] == {"user_pmi": 5}
    assert "user_series" not in _submit([("user_lag_user_pmi", "5")])[0]["universe"]              # délai saisi, case décochée : rien


def test_the_form_proposes_files_unticked_and_a_relaunch_keeps_its_choice(monkeypatch, store):
    from patrick.webapp import forms
    monkeypatch.setenv("PATRICK_STORE_ROOT", store.root)
    [fresh] = forms.to_view(forms.default_config_dict())["user_files"]
    assert (fresh["key"], fresh["checked"], fresh["lag"]) == ("user_pmi", False, "")
    [again] = forms.to_view({"universe": {"user_series": {"user_pmi": 5}}})["user_files"]
    assert again["checked"] and again["lag"] == 5


def test_launch_page_shows_the_file_in_both_languages(monkeypatch, store, tmp_path):
    from fastapi.testclient import TestClient

    from patrick.webapp.app import app
    monkeypatch.setenv("PATRICK_STORE_ROOT", store.root)
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    for lang, word in (("fr", "Délai de publication"), ("en", "Publication delay")):
        page = TestClient(app).get(f"/launch?lang={lang}").text
        assert 'name="user_series" value="user_pmi"' in page and word in page


def test_a_relaunch_by_the_server_keeps_the_ticked_file(monkeypatch, store):
    """« Runs conseillés » : la vue est soumise sans navigateur, le fichier coché et son délai doivent suivre."""
    from patrick.webapp import forms
    monkeypatch.setenv("PATRICK_STORE_ROOT", store.root)
    base = forms.default_config_dict()
    base["universe"]["user_series"] = {"user_pmi": 5}
    config, errors = forms.build_config_dict(forms.FormFromView(forms.to_view(base)), target_symbol="^GSPC", name="t")
    assert not errors and config["universe"]["user_series"] == {"user_pmi": 5}
    config, _ = forms.build_config_dict(forms.FormFromView(forms.to_view(forms.default_config_dict())), target_symbol="^GSPC", name="t")
    assert "user_series" not in config["universe"]
