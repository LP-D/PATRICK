"""OP19 et OP21 (23/12/2026) : l'avis de lancement (135 s) et l'usage des variables (196 s au premier calcul)."""
from __future__ import annotations

import json

import pytest

from patrick.tracking import db as trackdb
from patrick.tracking import usage


def test_the_runs_of_one_configuration_are_found_without_reading_the_whole_table(tmp_path):
    """82 % de l'avis de lancement : `run` lue en entier (une configuration de plusieurs Ko par ligne), une fois par cible, faute d'index."""
    conn = trackdb.connect(str(tmp_path / "p.db"))
    plan = " ".join(str(r[-1]) for r in conn.execute(
        "EXPLAIN QUERY PLAN SELECT run_id, horizon FROM run WHERE config_hash = ? AND status = 'done'", ("h",)))
    assert "SCAN" not in plan and "idx_run_config_hash" in plan
    conn.close()


def _detail(tmp_path, run_id, features):
    (tmp_path / "runs" / run_id / "m_meta.json").write_text(json.dumps({"algo": "XGBoost", "N": len(features), "feature_names": features}))


@pytest.fixture
def base(tmp_path, monkeypatch):
    monkeypatch.setenv(usage.ARTIFACT_BASE_ENV, str(tmp_path))
    monkeypatch.setattr(usage, "_META", {})
    conn = trackdb.connect(str(tmp_path / "p.db"))
    trackdb.upsert_snapshot(conn, "s1", "h1", None, None, None)
    for run_id in ("r1", "r2"):
        trackdb.create_run(conn, run_id, target="XLV", horizon=1, snapshot_id="s1", config_hash="h", git_sha="g", seed=1,
                           config_json=json.dumps({"name": run_id, "universe": {"yf_tickers": ["^GSPC", "XLV"]}}))
        tid = trackdb.create_trial(conn, run_id, "GLOBAL", "XGBoost", "SMOTE", 1, "shap")
        (tmp_path / "runs" / run_id).mkdir(parents=True)
        _detail(tmp_path, run_id, ["IDX_GSPC_ret_1d"])
        trackdb.mark_best_trial(conn, tid, artifact_path=f"runs/{run_id}/m.joblib")
        with conn:
            conn.execute("UPDATE run SET status = 'done' WHERE run_id = ?", (run_id,))
    yield conn
    conn.close()


@pytest.fixture
def reads(tmp_path, monkeypatch):
    seen = []
    real = type(tmp_path).read_text
    monkeypatch.setattr(type(tmp_path), "read_text", lambda self, *a, **k: (seen.append(self.name), real(self, *a, **k))[1])
    return lambda: len([name for name in seen if name == "m_meta.json"])


def _restart():
    usage._META.clear()


def test_after_a_restart_only_new_or_changed_details_are_read(base, tmp_path, reads):
    first = usage.analyse(base)
    assert reads() == 2
    _restart()
    assert usage.analyse(base) == first
    assert reads() == 2, "le premier calcul après un démarrage relisait les 7 689 fiches"

    _detail(tmp_path, "r2", ["IDX_GSPC_ret_1d", "IDX_GSPC_ret_5d"])
    _restart()
    changed = usage.analyse(base)
    assert reads() == 3 and changed["n_features_distinct"] == 2


def test_a_damaged_memory_is_rebuilt_and_a_vanished_detail_is_forgotten(base, tmp_path, reads):
    first = usage.analyse(base)
    store = usage.meta_store(base)
    store.write_bytes(b"{ coupure")
    _restart()
    assert usage.analyse(base) == first and reads() == 4

    (tmp_path / "runs" / "r1" / "m_meta.json").unlink()
    _detail(tmp_path, "r2", ["NFCI"])
    _restart()
    assert usage.analyse(base)["n_with_features"] == 1
    assert len(json.loads(store.read_text(encoding="utf-8"))["files"]) == 1


def test_a_memory_that_cannot_be_written_never_breaks_the_page(base, monkeypatch):
    def refused(*args):
        raise PermissionError("fichier ouvert ailleurs")

    monkeypatch.setattr(usage.os, "replace", refused)
    assert usage.analyse(base)["n_with_features"] == 2
