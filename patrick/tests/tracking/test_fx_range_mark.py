"""Marquage des modèles de change de la règle des séances 2 qui lisent le plus haut et le plus bas du jour (ADR 0007, 27/12/2026)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from patrick.config.schema import RunConfig
from patrick.pipeline import champion_duel
from patrick.tracking import champions
from patrick.tracking import db as trackdb
from patrick.validation import suspicion

LEAK, CLEAN = ["EURUSD=X_ret_1d", "EURUSD=X_pk_10d"], ["EURUSD=X_ret_1d", "EURUSD=X_vol_10d"]


def _config(rule: int, target: str = "EURUSD=X") -> RunConfig:
    return RunConfig.model_validate({"name": "t", "objective": {"target_symbol": target, "horizons": [1], "session_rule": rule}})


@pytest.fixture()
def base(tmp_path):
    conn = trackdb.connect(str(tmp_path / "patrick.db"))
    trackdb.upsert_snapshot(conn, "snap", "hash", 0, 1, "api")

    def add(run_id: str, rule: int, features: list[str] | None, target: str = "EURUSD=X") -> None:
        trackdb.create_run(conn, run_id, target=target, horizon=1, snapshot_id="snap",
                           config_json=_config(rule, target).model_dump_json(), config_hash="x", git_sha="x", seed=1)
        model = tmp_path / f"{run_id}.joblib"
        if features is not None:
            (tmp_path / f"{run_id}_meta.json").write_text(json.dumps({"feature_names": features}), encoding="utf-8")
        with conn:
            conn.execute("INSERT INTO trial (run_id, regime, algo, sampler, n_features, selector, params_json, is_best, artifact_path) "
                         "VALUES (?, 'GLOBAL', 'RF', 'none', 2, 'shap', '{}', 1, ?)", (run_id, str(model)))
    yield SimpleNamespace(conn=conn, add=add)
    conn.close()


def test_only_a_rule_two_fx_model_that_reads_the_range_is_marked(base):
    base.add("leak", 2, LEAK)
    base.add("cross", 2, ["GC_F_ret_1d__ratio__EURUSD=X_yz_20d"])
    base.add("clean", 2, CLEAN)
    base.add("fixed", 3, LEAK)
    base.add("gold", 2, ["GC_F_pk_10d"], target="GC=F")
    base.add("pruned", 2, None)                                                    # modèle absent : rien n'est affirmé
    ids = ["leak", "cross", "clean", "fixed", "gold", "pruned"]
    expected = dict.fromkeys(["leak", "cross"], suspicion.FX_RANGE_REASON)
    assert trackdb.alignment_reasons(base.conn, ids) == expected
    assert {r["run_id"]: r["suspect"] for r in trackdb.list_all_runs(base.conn) if r["suspect"]} == expected
    assert {i: why for i in ids if (why := champions.alignment_reason_of(base.conn, i))} == expected


def test_the_marked_champion_is_listed_as_one_to_replace(base):
    base.add("leak", 2, LEAK)
    trial_id = base.conn.execute("SELECT trial_id FROM trial").fetchone()[0]
    champions.promote(base.conn, "EURUSD=X", 1, "leak", trial_id, reason="test")
    assert trackdb.legacy_alignment_champions(base.conn) == [("EURUSD=X", 1, "leak", suspicion.FX_RANGE_REASON)]


def test_the_duel_gives_the_title_to_a_sane_challenger_only(base):
    for run_id, rule, names in (("leak", 2, LEAK), ("fixed", 3, LEAK), ("resumed", 2, LEAK), ("clean", 2, CLEAN)):
        base.add(run_id, rule, names)

    def reason(champion: str, challenger: str, rule: int) -> str | None:
        return champion_duel.legacy_reason(SimpleNamespace(conn=base.conn, config=_config(rule)), {"run_id": champion}, challenger)

    assert reason("leak", "fixed", 3) == suspicion.FX_RANGE_REASON
    assert reason("leak", "resumed", 2) is None                                    # un run repris a la même fuite : duel ordinaire
    assert reason("clean", "fixed", 3) is None
