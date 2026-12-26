"""ADR 0050 : `predict_live` n'écrit et ne juge que sur des séances closes où la cible a réellement coté.

Le vrai `predict_live`, de faux modèles déterministes, un faux téléchargement et une horloge figée. Cible `TGT` : une action américaine
(clôture à 21 h UTC en hiver, publiée à 21 h 15). Le 21/12/2026 est un lundi.
"""
from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from conftest import OLD_ENOUGH_START
from sklearn.preprocessing import RobustScaler
from test_predict_pass_memo import _LinearModel, _WindowModel

from patrick.config.schema import RunConfig
from patrick.data import ingest as ingest_module
from patrick.data.freshness import ShortHistoryError
from patrick.data.store import DataStore
from patrick.live import predict as predict_module
from patrick.pipeline import engine
from patrick.tracking import db as trackdb
from patrick.tracking import live_computed


def _at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=UTC)


def _raw(end: str, col: str = "TGT", days: pd.DatetimeIndex | None = None) -> pd.DataFrame:
    idx = days if days is not None else pd.bdate_range("2025-12-01", end)
    rng = np.random.default_rng(5)
    base = pd.bdate_range("2025-12-01", "2027-03-01")                      # mêmes cours quelle que soit la fin demandée
    full = pd.DataFrame({col: 100 * np.exp(np.cumsum(rng.normal(0, 0.01, len(base)))),
                         "AAA": 50 * np.exp(np.cumsum(rng.normal(0, 0.012, len(base))))}, index=base)
    return full.reindex(full.index.union(idx)).ffill().loc[idx]


class _Lab:
    """Un modèle exporté, une base, une horloge et une source de données que chaque test fait avancer."""

    def __init__(self, tmp_path, monkeypatch, symbol: str = "TGT", col: str = "TGT", model=_LinearModel, trained_on: str = "2026-12-18"):
        monkeypatch.setenv("PATRICK_FEATURE_CACHE", "0")
        monkeypatch.setattr(engine, "download_ohlc", lambda *a, **k: None)
        self.db, self.store, self.col = str(tmp_path / "p.db"), DataStore(root=str(tmp_path / "store")), col
        config = RunConfig.model_validate({
            "name": "after-close", "objective": {"target_symbol": symbol, "horizons": [1]},
            "universe": {"yf_tickers": ["AAA"], "fred_series": {}, "start_date": OLD_ENOUGH_START}, "features": {"families": ["technical"]}})
        pool = engine.build_full_feature_pool(_raw("2026-12-18", col), config, col, [])
        self.names = [c for c in pool.columns if c != col and pool[c].iloc[-30:].notna().all() and pool[c].notna().sum() > 120][::5][:8]
        conn = trackdb.connect(self.db)
        trackdb.upsert_snapshot(conn, "s", "h", 0, 0, None)
        trackdb.create_run(conn, "r", target=symbol, horizon=1, snapshot_id="s", config_json=config.model_dump_json(), config_hash="h",
                           git_sha="g", seed=42)
        conn.execute("UPDATE run SET status = 'done', finished_at = ? WHERE run_id = 'r'", (trained_on,))
        self.trial = trackdb.create_trial(conn, "r", "GLOBAL", "Fake", "none", len(self.names), "shap")
        trackdb.mark_best_trial(conn, self.trial, artifact_path="m.joblib")
        conn.commit()
        conn.close()
        bundle = {"model": model(len(self.names), seed=1), "feature_pool": self.names, "feature_names": self.names, "target_col": col,
                  "scaler": RobustScaler().fit(pool[self.names].dropna().to_numpy()), "interaction_formulas": []}
        monkeypatch.setattr(predict_module.model_files, "require_model", str)          # modèle factice : aucun fichier à trouver
        monkeypatch.setattr(predict_module, "joblib", SimpleNamespace(load=lambda path: bundle))
        monkeypatch.setattr(predict_module, "utc_now", lambda: self.now)
        monkeypatch.setattr(predict_module, "ingest", self._ingest)
        self.now, self.raw, self.quoted, self.downloads = _at(22, 15), _raw("2026-12-22", col), None, 0

    def _ingest(self, *a, **k) -> pd.DataFrame:
        self.downloads += 1
        raw = self.raw.copy()
        quoted = self.quoted if self.quoted is not None else [str(d.date()) for d in raw.index]
        raw.attrs[ingest_module.TARGET_DAYS_ATTR] = quoted
        raw.attrs[ingest_module.TARGET_LAST_OBS_ATTR] = "2026-12-22"          # la porte de fraîcheur n'est pas le sujet ici
        return raw

    def predict(self, **kwargs) -> dict:
        return predict_module.predict_live("r", db_path=self.db, store=self.store, **kwargs)

    def rows(self, columns: str = "substr(ts, 1, 10), live_backfill, live_bar_final") -> list[tuple]:
        conn = trackdb.connect(self.db)
        try:
            return conn.execute(f"SELECT {columns} FROM prediction WHERE split = 'live' ORDER BY ts").fetchall()
        finally:
            conn.close()

    def through(self) -> str | None:
        conn = trackdb.connect(self.db)
        try:
            return live_computed.through(conn, "r")
        finally:
            conn.close()


@pytest.fixture
def lab(tmp_path, monkeypatch):
    return lambda **kwargs: _Lab(tmp_path, monkeypatch, **kwargs)


def test_during_the_session_the_signal_is_the_one_of_the_last_close(lab):
    lab = lab()
    out = lab.predict()
    assert lab.rows() == [("2026-12-21", 0, 1)]                    # un vrai signal du jour, pas une barre rattrapée ; rien pour le 22
    assert out["ts"][:10] == "2026-12-21" and out["new_signal"] and lab.through() == "2026-12-21"

    lab.now = _at(22, 21, 20)                                      # la séance du 22 est close
    lab.predict()
    assert lab.rows() == [("2026-12-21", 0, 1), ("2026-12-22", 0, 1)] and lab.through() == "2026-12-22"


def test_a_signal_computed_the_next_day_reads_nothing_of_that_day(lab):
    lab = lab()
    lab.raw.loc["2026-12-22"] *= 3                                  # une séance du 22 invraisemblable, en cours
    lab.predict()
    seen_in_session = lab.rows("ts, y_pred, y_proba, p_up, live_thr_lo, live_thr_hi, live_ref_price")

    conn = trackdb.connect(lab.db)
    conn.execute("DELETE FROM prediction")
    conn.commit()
    conn.close()
    lab.raw = _raw("2026-12-21")                                    # les mêmes données, arrêtées à la clôture du 21
    lab.predict()
    assert lab.rows("ts, y_pred, y_proba, p_up, live_thr_lo, live_thr_hi, live_ref_price") == seen_in_session


def test_a_window_model_also_writes_the_signal_of_the_last_close(lab):
    lab = lab(model=_WindowModel)
    lab.predict()
    assert lab.rows() == [("2026-12-21", 0, 1)]


def test_a_model_that_could_not_write_its_signal_stays_to_do(lab):
    """Un réseau à fenêtre sans assez d'historique n'écrit rien et ne rattrape jamais une séance passée : la passe suivante doit le reprendre."""
    class TooLong(_WindowModel):
        window = 10_000

    lab = lab(model=TooLong)
    assert lab.predict()["n_written"] == 0 and lab.rows() == []
    assert lab.through() is None


def test_signals_and_verdicts_written_during_the_session_before_the_rule(lab):
    """Le jour de la mise en service : un signal du 22 existe déjà, et celui du 21 est jugé sur un cours en séance. Rien ne casse ; le verdict
    est refait à la clôture."""
    lab = lab()
    lab.predict()
    conn = trackdb.connect(lab.db)
    trackdb.add_predictions(conn, lab.trial, fold_index=0, split="live", ts=["2026-12-22 00:00:00"], y_true=[None], y_pred=[2], y_proba=[0.5])
    close = lab.raw["TGT"]
    truth = float(close.loc["2026-12-22"] > close.loc["2026-12-21"])
    trackdb.update_prediction_outcome(conn, lab.trial, "2026-12-21 00:00:00", 1.0 - truth, None)      # jugé sur un cours en séance trompeur
    conn.commit()
    conn.close()

    out = lab.predict()
    assert out["ts"][:10] == "2026-12-21" and out["n_outcomes_updated"] == 0 and lab.through() == "2026-12-21"
    lab.now = _at(22, 21, 20)
    lab.predict()
    assert lab.rows("substr(ts, 1, 10), y_true") == [("2026-12-21", truth), ("2026-12-22", None)] and lab.through() == "2026-12-22"


def test_a_target_whose_only_bar_is_the_running_session_is_skipped_and_its_price_kept(lab):
    """CT=F depuis le 10/12/2026 : Yahoo ne sert que la barre du jour. Coupé à la dernière clôture, il ne reste rien : le modèle est sauté
    (`ShortHistoryError`), il reste à faire, et le cours du jour est noté quand même."""
    lab = lab()
    lab.raw = lab.raw.iloc[-1:]
    with pytest.raises(ShortHistoryError):
        lab.predict()
    assert lab.rows() == [] and lab.through() is None
    conn = trackdb.connect(lab.db)
    last = trackdb.asset_last_values(conn, ["TGT"])["TGT"]
    conn.close()
    assert (last["session_date"], last["value"], last["bar_final"]) == ("2026-12-22", lab.raw["TGT"].iloc[-1], False)


def test_a_close_the_source_has_not_published_yet_is_neither_written_nor_marked_as_done(lab):
    """Entre minuit et 3 h UTC, Yahoo omet parfois la dernière barre et le tableau reporte la précédente : 501 signaux du 9 au 22/12."""
    lab = lab()
    lab.now, lab.quoted = _at(22, 23), [str(d.date()) for d in lab.raw.index[:-1]]          # close depuis deux heures, pas de barre du 22
    lab.predict()
    assert lab.rows() == [("2026-12-21", 0, 1)] and lab.through() == "2026-12-21"            # le modèle reste à faire

    lab.quoted = None                                                                       # la source a rattrapé son retard
    lab.predict()
    assert lab.rows()[-1] == ("2026-12-22", 0, 1) and lab.through() == "2026-12-22"


def test_no_signal_on_a_day_the_target_did_not_quote(lab):
    lab = lab()
    days = pd.date_range("2026-12-14", "2026-12-22")
    lab.raw = _raw("", days=_raw("2026-12-11").index.union(days))                            # samedi et dimanche : une crypto de l'univers
    lab.quoted = [str(d.date()) for d in lab.raw.index if d.dayofweek < 5]
    conn = trackdb.connect(lab.db)
    conn.execute("UPDATE run SET finished_at = '2026-12-17'")
    conn.commit()
    conn.close()
    lab.predict()
    assert [r[0] for r in lab.rows()] == ["2026-12-18", "2026-12-21"]


def test_a_download_made_before_the_close_is_not_reused_after_it(lab):
    lab = lab()
    cache = predict_module.RawCache()
    lab.now = _at(22, 21)
    lab.predict(raw_cache=cache)
    lab.now = _at(22, 21, 14)
    lab.predict(raw_cache=cache)
    assert lab.downloads == 1                                       # l'horizon suivant du même actif lit le même téléchargement
    lab.now = _at(22, 21, 16)
    lab.predict(raw_cache=cache)
    assert lab.downloads == 2 and lab.rows()[-1][0] == "2026-12-22"


def test_a_download_started_before_the_close_does_not_count_as_the_close(lab, monkeypatch):
    lab = lab()
    lab.now = _at(22, 21, 14)
    slow = lab._ingest

    def ingest_that_ends_after_the_close(*a, **k):
        lab.now = _at(22, 21, 20)
        return slow(*a, **k)

    monkeypatch.setattr(predict_module, "ingest", ingest_that_ends_after_the_close)
    lab.predict()
    assert lab.rows()[-1][0] == "2026-12-21" and lab.through() == "2026-12-21"


def test_a_signal_is_judged_on_a_close_never_on_a_price_of_the_session(lab):
    lab = lab()
    lab.predict()                                                   # signal du 21, horizon 1 séance : jugé à la clôture du 22
    out = lab.predict()
    assert out["n_outcomes_updated"] == 0 and lab.rows("y_true") == [(None,)]
    lab.now = _at(22, 21, 20)
    assert lab.predict()["n_outcomes_updated"] == 1 and lab.rows("y_true")[0][0] in (0.0, 1.0)


def test_a_model_trained_during_the_session_waits_for_its_close(lab):
    """Son ajustement final a pu lire un cours du 22 : la réponse, même partielle, au signal du 21 à un jour."""
    lab = lab(trained_on="2026-12-22 15:00:00")
    lab.now = _at(22, 16)
    assert lab.predict()["new_signal"] is False and lab.rows() == []
    lab.now = _at(22, 21, 20)
    lab.predict()
    assert lab.rows() == [("2026-12-22", 0, 1)]


def test_a_model_trained_on_a_weekend_gives_the_signal_of_friday(lab):
    lab = lab(trained_on="2026-12-20 10:00:00")
    lab.now, lab.raw = _at(20, 12), _raw("2026-12-18")
    lab.predict()
    assert lab.rows() == [("2026-12-18", 0, 1)]


def test_the_last_price_shown_is_still_the_one_of_the_session(lab):
    lab = lab()
    lab.predict()
    conn = trackdb.connect(lab.db)
    last = trackdb.asset_last_values(conn, ["TGT"])["TGT"]
    conn.close()
    assert last["session_date"] == "2026-12-22" and last["bar_final"] is False


def test_a_currency_pair_gets_its_signal_of_the_day_during_the_day(lab):
    lab = lab(symbol="EURUSD=X", col="EURUSD_X")
    lab.now = _at(22, 10)
    lab.predict()
    assert lab.rows()[-1] == ("2026-12-22", 0, 0) and lab.through() == "2026-12-22"


def test_a_failed_prediction_is_not_marked_as_done(lab, monkeypatch):
    lab = lab()

    def down(*a, **k):
        raise RuntimeError("réseau coupé")

    monkeypatch.setattr(predict_module, "ingest", down)
    with pytest.raises(RuntimeError):
        lab.predict()
    assert lab.through() is None


def test_a_shadow_signal_is_not_the_champion_s_work(lab):
    lab = lab()
    lab.predict(split="shadow")
    assert lab.through() is None
