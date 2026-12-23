"""CO36 : un run RL arrêté garde ses plis terminés, annoncés comme partiels partout où ils se lisent, et comptés comme un essai."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from patrick.analysis import rl_sections
from patrick.rl import data as rl_data
from patrick.rl import partial, run, walkforward
from patrick.rl.config import RLRunConfig
from patrick.rl.history import delete_rl_run
from patrick.tracking import db
from patrick.tracking import jobs as jobs_db
from patrick.webapp.app import app


class Stop(BaseException):
    """Le processus est tué : aucun `except Exception` ne doit pouvoir le rattraper."""


def _config(tmp_path, **rl) -> RLRunConfig:
    return RLRunConfig.model_validate({
        "name": "coupe", "objective": {"target_symbol": "^GSPC"},
        "rl": {"n_folds": 4, "min_train_frac": 0.5, "max_features": 4, "bootstrap_samples": 200, "n_seeds": 1, **rl},
        "output": {"dir": str(tmp_path / "runs" / "coupe"), "seed": 1}})


def _data(n=1400) -> rl_data.RLData:
    rng = np.random.default_rng(0)
    price = pd.Series(100 * np.cumprod(1 + rng.normal(0.0003, 0.01, n + 1)), index=pd.bdate_range("2015-01-01", periods=n + 1))
    feats = pd.DataFrame(rng.normal(size=(n, 6)), index=price.index[:-1], columns=[f"f{i}" for i in range(6)])
    return rl_data.RLData(dates=price.index[:-1], features=feats, fwd_ret=(price.shift(-1) / price - 1).to_numpy()[:-1], price=price, target_col="X")


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    c = db.connect(db.default_db_path())
    yield c
    c.close()


def _launch(conn, monkeypatch, cfg, stop_after: int | None):
    """`run_rl` avec un agent factice ; `stop_after` plis terminés, puis le processus meurt."""
    fits = []

    def train(core, settings, seed, start, end, on_progress, **_):
        if stop_after is not None and len(fits) == stop_after:
            raise Stop
        fits.append(seed)
        return type("M", (), {"save": lambda self, path: open(path, "wb").close()})()

    monkeypatch.setattr("patrick.rl.agents.require_rl", lambda: None)
    monkeypatch.setattr("patrick.rl.agents.train_agent", train)
    monkeypatch.setattr("patrick.rl.agents.policy_from_model", lambda model, settings: lambda obs: 1.0)
    monkeypatch.setattr(run, "ingest", lambda *a, **k: None)
    monkeypatch.setattr(run, "ensure_launchable_target", lambda raw, *a, **k: raw)
    monkeypatch.setattr("patrick.pipeline.engine._align_raw", lambda raw, *a, **k: raw)
    monkeypatch.setattr(rl_data, "build_rl_data", lambda *a, **k: _data())
    job = jobs_db.enqueue_job(conn, cfg.model_dump_json())
    jobs_db.claim_next_job(conn, 123)
    try:
        result = run.run_rl(cfg, store=object(), db_path=db.default_db_path(), job_id=job, progress=lambda line: None)
    except Stop:
        assert jobs_db.finish_user_stopped_job(conn, job)
        return job, None
    jobs_db.finish_job(conn, job, "done", result_json=json.dumps(result))
    return job, result


def test_a_stopped_run_shows_its_finished_folds_as_partial(conn, tmp_path, monkeypatch):
    job, _ = _launch(conn, monkeypatch, _config(tmp_path), stop_after=2)
    for lang, text in (("fr", "run arrêté après 2 plis sur 4"), ("en", "run stopped after 2 of 4 folds")):
        assert text in TestClient(app, base_url="http://localhost").get(f"/runs/{job}/panel?lang={lang}").text
    panel = TestClient(app, base_url="http://localhost").get(f"/runs/{job}/panel?lang=fr").text
    assert "Volatilité cible" in panel and "2 / 4" in panel
    for section in ("overview", "folds", "equity", "returns", "stats"):
        out = rl_sections.build(conn, job, section)
        assert out["available"] and out["partial"] == {"k": 2, "n": 4}, section
    assert rl_sections.build(conn, job, "overview")["reading"]["verdict"] is None


def test_the_partial_figures_are_those_of_the_same_folds_of_a_full_run(conn, tmp_path, monkeypatch):
    seen = []
    keep = partial.save
    monkeypatch.setattr(partial, "save", lambda out_dir, job_id, payload: (seen.append(payload), keep(out_dir, job_id, payload)))
    cfg = _config(tmp_path)
    _, result = _launch(conn, monkeypatch, cfg, stop_after=None)
    assert [p["folds_done"] for p in seen] == [1, 2, 3] and not list((tmp_path / "runs" / "coupe").glob("rl_partial*"))
    assert seen[1]["folds"] == result["folds"][:2] and "partial" not in result
    assert seen[1]["strategy"]["n"] == sum(f["n_test"] for f in result["folds"][:2])


def test_a_partial_result_counts_as_a_trial_even_once_deleted(conn, tmp_path, monkeypatch):
    job, _ = _launch(conn, monkeypatch, _config(tmp_path), stop_after=1)
    assert run.count_prior_rl_runs(db.default_db_path(), "^GSPC") == 1
    assert delete_rl_run(conn, job) == {"kept_as_trial": True, "files_removed": 1}
    assert run.count_prior_rl_runs(db.default_db_path(), "^GSPC") == 1
    assert rl_sections.build(conn, job, "overview")["available"] is False


def test_a_run_stopped_before_its_first_fold_leaves_nothing(conn, tmp_path, monkeypatch):
    job, _ = _launch(conn, monkeypatch, _config(tmp_path), stop_after=0)
    assert run.count_prior_rl_runs(db.default_db_path(), "^GSPC") == 0
    assert rl_sections.build(conn, job, "overview")["available"] is False
    assert delete_rl_run(conn, job)["kept_as_trial"] is False


def test_the_last_fold_is_never_announced_as_partial(tmp_path):
    seen = []
    walkforward.run_walkforward(_data(), _config(tmp_path, n_folds=2), lambda *a, **k: object(), lambda m, s: lambda obs: 0.0,
                                lambda ps: ps[0], progress=lambda line: None, on_fold=seen.append)
    assert [p["folds_done"] for p in seen] == [1]
