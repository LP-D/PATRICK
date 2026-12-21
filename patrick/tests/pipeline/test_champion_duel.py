"""Champion / challenger duel (`pipeline/champion_duel.py`), fast: the
holdout evaluation (`engine._evaluate_holdout`) is replaced by known
scores, the decision logic and its database effects are real."""
from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from patrick.config.schema import RunConfig
from patrick.pipeline import champion_duel, engine
from patrick.tracking import champions
from patrick.tracking import db as trackdb
from patrick.validation import metric_panel

H = 5


def _config(name: str, flat_thr: float = 0.003, holdout_months: int = 15, **features) -> RunConfig:
    raw = {"name": name,
           "objective": {"target_symbol": "^TEST", "horizons": [H], "regimes": ["GLOBAL"], "flat_thr": flat_thr},
           "validation": {"holdout_months": holdout_months}}
    if features:
        raw["features"] = features
    return RunConfig.model_validate(raw)


def _run_with_best(conn, tmp_path, run_id: str, config: RunConfig, algo: str, started: str) -> int:
    trackdb.upsert_snapshot(conn, "snap1", "hash1", None, None, None)
    trackdb.create_run(conn, run_id, target="^TEST", horizon=H, snapshot_id="snap1",
                       config_json=config.model_dump_json(), config_hash="h", git_sha="sha", seed=42)
    with conn:
        conn.execute("UPDATE run SET status = 'done', started_at = datetime('now', ?) WHERE run_id = ?",
                     (started, run_id))
    tid = trackdb.create_trial(conn, run_id, "GLOBAL", algo, "SMOTE", 4, "shap")
    path = str(tmp_path / f"{run_id}_best_model_h{H}.joblib")
    with open(path, "wb") as f:
        f.write(b"model")
    with open(path[: -len(".joblib")] + "_meta.json", "w") as f:
        json.dump({"feature_names": ["a", "b", "c", "d"], "best_params": {"max_depth": 3}, "N": 4,
                   "algo": algo, "sampler": "SMOTE", "regime": "GLOBAL"}, f)
    trackdb.mark_best_trial(conn, tid, artifact_path=path)
    return tid


@pytest.fixture
def setup(conn, tmp_path, monkeypatch):
    """An incumbent (older run, algo 'ChampAlgo') and this run's challenger
    ('ChalAlgo'); `scores` sets what each side scores on the holdout (AUC_dir and F1_dir alike, unless `aucs` / `f1s` override one),
    `briers` its Brier_up (0.245 for both by default), `mccs` its MCC_4cls. A value of None in `aucs` / `briers` drops the metric."""
    # The incumbent was trained with another target threshold and holdout
    # length: the duel must score it with THIS run's definitions.
    champ_tid = _run_with_best(conn, tmp_path, "champ_run", _config("old", flat_thr=0.01, holdout_months=12),
                               "ChampAlgo", "-2 days")
    chal_config = _config("new")
    chal_tid = _run_with_best(conn, tmp_path, "chal_run", chal_config, "ChalAlgo", "-1 hours")
    # LogisticRegression : la référence linéaire rejouée à chaque duel (A35), informative.
    scores = {"ChampAlgo": 0.55, "ChalAlgo": 0.60, "LogisticRegression": 0.52}
    aucs: dict[str, float | None] = {}
    f1s: dict[str, float] = {}
    briers: dict[str, float | None] = {"ChampAlgo": 0.245, "ChalAlgo": 0.245, "LogisticRegression": 0.245}
    mccs: dict[str, float] = {"ChampAlgo": 0.05, "ChalAlgo": 0.05, "LogisticRegression": 0.05}
    calls = []

    def fake_evaluate(conn_, snapshot_id, pool_builder, target_col, feature_pool, config, all_dates_full,
                      n_wf, best_cfg, seed, universe=None):
        calls.append({"algo": best_cfg["algo"], "config": config, "pool_builder": pool_builder,
                      "n_wf": n_wf, "best_cfg": best_cfg})
        algo = best_cfg["algo"]
        score = scores[algo]
        if score is None:
            return None
        metrics = {"F1_dir": f1s.get(algo, score), "AUC_dir": aucs.get(algo, score), "Brier_up": briers.get(algo),
                   "MCC_4cls": mccs.get(algo)}
        return {"metrics": {k: v for k, v in metrics.items() if v is not None}, "n_test": 300}

    monkeypatch.setattr(engine, "_evaluate_holdout", fake_evaluate)
    monkeypatch.setattr(engine, "_FoldUniverse", lambda raw, target_col, config: "universe")
    dates = pd.bdate_range("2010-01-01", periods=1000)
    st = SimpleNamespace(conn=conn, config=chal_config, run_ids={H: "chal_run"}, target_col="IDX_TEST",
                         snapshot_id="snap1", seed=42, raw=pd.DataFrame(index=dates),
                         pool_builder=SimpleNamespace(fold_cuts=[400, 500, 600, 700, 800, 900]),
                         feature_pool=["a", "b"], all_dates_full=dates, n_wf=900, universe=None,
                         is_walkforward=True, has_holdout=True)
    best_h = {"horizon": H, "regime": "GLOBAL", "N": 4, "sampler": "SMOTE", "algo": "ChalAlgo",
              "best_params": "{}"}
    return SimpleNamespace(st=st, best_h=best_h, champ_tid=champ_tid, chal_tid=chal_tid,
                           scores=scores, aucs=aucs, f1s=f1s, briers=briers, mccs=mccs, calls=calls, conn=conn)


def _duel(s):
    return champion_duel.duel_and_promote(s.st, {H: s.best_h}, {H: s.chal_tid})[H]


def _run_exists(conn, run_id: str) -> bool:
    return conn.execute("SELECT COUNT(*) FROM run WHERE run_id = ?", (run_id,)).fetchone()[0] == 1


def test_a_better_challenger_takes_the_title_and_the_old_champion_is_archived_then_pruned(setup):
    d = _duel(setup)

    assert d["decision"] == "challenger_wins"
    cur = champions.current(setup.conn, "^TEST", H)
    assert (cur["run_id"], cur["trial_id"], cur["implicit"]) == ("chal_run", setup.chal_tid, False)
    archived = champions.list_archive(setup.conn, "^TEST", H)
    assert [(a["run_id"], a["role"]) for a in archived] == [("champ_run", "replaced_champion")]
    duel = json.loads(archived[0]["duel_json"])
    assert duel["winner"] == "challenger"
    assert duel["challenger"]["f1_dir"] == pytest.approx(0.60)
    assert duel["champion"]["f1_dir"] == pytest.approx(0.55)
    assert duel["holdout_start"] == str(setup.st.all_dates_full[900].date())
    assert not _run_exists(setup.conn, "champ_run")
    assert _run_exists(setup.conn, "chal_run")


def test_a_worse_challenger_is_archived_then_pruned_and_the_champion_becomes_explicit(setup):
    setup.scores["ChalAlgo"] = 0.50

    d = _duel(setup)

    assert d["decision"] == "champion_wins"
    cur = champions.current(setup.conn, "^TEST", H)
    assert (cur["run_id"], cur["implicit"]) == ("champ_run", False)
    assert [(a["run_id"], a["role"]) for a in champions.list_archive(setup.conn)] == [
        ("chal_run", "rejected_challenger")]
    assert not _run_exists(setup.conn, "chal_run")
    assert _run_exists(setup.conn, "champ_run")


def test_a_narrowly_beaten_challenger_is_kept_in_shadow(setup):
    """I35 : battu de moins de `SHADOW_MAX_GAP`, le challenger reste en ombre (meilleur essai, modèle, prédictions hors échantillon)."""
    setup.scores["ChalAlgo"] = 0.545
    d = _duel(setup)
    assert d["decision"] == "champion_wins" and d["shadow"] == "chal_run" and d["pruned_run"] is None
    assert _run_exists(setup.conn, "chal_run")
    status, error = setup.conn.execute("SELECT status, error FROM run WHERE run_id = 'chal_run'").fetchone()
    assert trackdb.status_label(status, error) == "shadow"
    (shadow,) = champions.list_shadows(setup.conn)
    assert (shadow["run_id"], shadow["champion_run_id"], shadow["score_gap"]) == ("chal_run", "champ_run", pytest.approx(0.005))
    assert champions.current(setup.conn, "^TEST", H)["run_id"] == "champ_run"
    assert [(a["run_id"], a["role"]) for a in champions.list_archive(setup.conn)] == [("chal_run", "rejected_challenger")]


def test_a_clearly_beaten_challenger_gets_no_shadow(setup):
    setup.scores["ChalAlgo"] = 0.50
    d = _duel(setup)
    assert "shadow" not in d and d["pruned_run"] == "chal_run" and champions.list_shadows(setup.conn) == []


def test_a_tie_keeps_the_champion(setup):
    setup.scores["ChalAlgo"] = 0.55
    assert _duel(setup)["decision"] == "champion_wins"
    assert champions.current(setup.conn, "^TEST", H)["run_id"] == "champ_run"


def test_the_f1_takes_no_part_a_better_f1_with_a_worse_auc_loses(setup):
    # ADR 0023 : le challenger a le meilleur F1 mais classe moins bien (AUC_dir) : le champion reste.
    setup.f1s.update({"ChampAlgo": 0.50, "ChalAlgo": 0.60})
    setup.aucs.update({"ChampAlgo": 0.58, "ChalAlgo": 0.54})

    d = _duel(setup)

    assert (d["decision"], d["reason"]) == ("champion_wins", "auc_not_better")
    assert (d["criterion"], d["challenger_score"], d["champion_score"]) == ("AUC_dir+Brier_up", 0.54, 0.58)
    duel = json.loads(champions.list_archive(setup.conn, "^TEST", H)[0]["duel_json"])
    assert duel["criterion"] == "AUC_dir+Brier_up" and duel["rule"].startswith("AUC_dir strictly greater")
    assert duel["challenger"]["panel"] == {"AUC_dir": 0.54, "Brier_up": 0.245, "MCC_4cls": 0.05, "Acc_dir_p": None}


def test_a_better_auc_takes_the_title_even_with_a_lower_f1(setup):
    setup.f1s.update({"ChampAlgo": 0.60, "ChalAlgo": 0.55})
    setup.aucs.update({"ChampAlgo": 0.52, "ChalAlgo": 0.57})

    d = _duel(setup)

    assert (d["decision"], d["reason"]) == ("challenger_wins", "better")
    assert champions.current(setup.conn, "^TEST", H)["run_id"] == "chal_run"


def test_a_better_auc_with_clearly_less_reliable_probabilities_does_not_take_the_title(setup):
    setup.briers.update({"ChampAlgo": 0.245, "ChalAlgo": 0.245 + metric_panel.BRIER_TOLERANCE + 0.001})

    d = _duel(setup)

    assert (d["decision"], d["reason"]) == ("champion_wins", "brier_worse")
    assert champions.current(setup.conn, "^TEST", H)["run_id"] == "champ_run"


def test_a_brier_within_the_tolerance_does_not_block_a_better_auc(setup):
    setup.briers.update({"ChampAlgo": 0.245, "ChalAlgo": 0.245 + metric_panel.BRIER_TOLERANCE / 2})

    assert _duel(setup)["decision"] == "challenger_wins"


def test_the_auc_alone_decides_when_a_side_has_no_brier(setup):
    setup.briers["ChampAlgo"] = None

    d = _duel(setup)

    assert (d["decision"], d["criterion"]) == ("challenger_wins", "AUC_dir")


def test_the_mcc_decides_when_a_side_has_no_up_probability(setup):
    setup.aucs["ChampAlgo"] = None                   # ni P(hausse) ni AUC_dir ni Brier pour la reprise du champion
    setup.briers["ChampAlgo"] = None
    setup.mccs.update({"ChampAlgo": 0.02, "ChalAlgo": 0.06})

    d = _duel(setup)

    assert (d["decision"], d["criterion"]) == ("challenger_wins", "MCC_4cls")


def test_a_run_recorded_with_the_f1_criterion_is_judged_like_the_others(setup):
    setup.st.config = setup.st.config.model_copy(update={
        "selection": setup.st.config.selection.model_copy(update={"criterion": "F1_dir"})})
    setup.aucs.update({"ChampAlgo": 0.58, "ChalAlgo": 0.54})

    d = _duel(setup)

    assert (d["decision"], d["criterion"]) == ("champion_wins", "AUC_dir+Brier_up")


def test_both_sides_are_scored_on_the_same_split_with_the_challengers_target_definition(setup):
    _duel(setup)

    champ_call = next(c for c in setup.calls if c["algo"] == "ChampAlgo")
    chal_call = next(c for c in setup.calls if c["algo"] == "ChalAlgo")
    assert champ_call["n_wf"] == chal_call["n_wf"] == 900
    assert champ_call["config"].objective == setup.st.config.objective
    assert champ_call["config"].validation == setup.st.config.validation
    assert champ_call["config"].name == "old"  # the champion's own configuration otherwise
    assert champ_call["best_cfg"]["best_params"] == {"max_depth": 3}
    assert champ_call["pool_builder"] is setup.st.pool_builder  # same feature settings -> pool reused


def test_the_champions_pool_is_rebuilt_when_its_feature_settings_differ(setup, monkeypatch):
    other = _config("old", flat_thr=0.01, holdout_months=12, families=["technical", "long_cycle"])
    with setup.conn:
        setup.conn.execute("UPDATE run SET config_json = ? WHERE run_id = 'champ_run'", (other.model_dump_json(),))
    built = {}

    class FakeBuilder:
        def __init__(self, raw, config, target_col, base_pool, fold_cuts, conn=None, snapshot_id=None, donor_config=None):
            built["families"] = config.features.families
            built["fold_cuts"] = fold_cuts
            built["donor_config"] = donor_config
            self.fold_cuts = fold_cuts

        def get(self, cut):
            return pd.DataFrame(columns=["IDX_TEST", "lc_1", "lc_2"])

    monkeypatch.setattr(engine, "build_base_feature_pool", lambda raw, config, target_col: pd.DataFrame())
    monkeypatch.setattr(engine, "_FoldPoolBuilder", FakeBuilder)

    _duel(setup)

    champ_call = next(c for c in setup.calls if c["algo"] == "ChampAlgo")
    assert built["families"] == ["technical", "long_cycle"]
    assert built["fold_cuts"] == setup.st.pool_builder.fold_cuts
    assert built["donor_config"] is setup.st.config         # mêmes données, mêmes coupes : les séries communes sont reprises
    assert isinstance(champ_call["pool_builder"], FakeBuilder)


def test_first_model_of_a_pair_is_crowned_directly(setup):
    with setup.conn:
        setup.conn.execute("UPDATE run SET status = 'failed' WHERE run_id = 'champ_run'")
    d = _duel(setup)
    assert d["decision"] == "promoted_first"
    cur = champions.current(setup.conn, "^TEST", H)
    assert (cur["run_id"], cur["reason"]) == ("chal_run", "first")
    assert champions.list_archive(setup.conn) == []


@pytest.mark.parametrize("unscorable", ["ChalAlgo", "ChampAlgo"])
def test_nothing_changes_when_one_side_cannot_be_scored(setup, unscorable):
    setup.scores[unscorable] = None
    assert _duel(setup)["decision"] == "not_compared"
    assert champions.list_champions(setup.conn) == []
    assert champions.list_archive(setup.conn) == []
    assert _run_exists(setup.conn, "chal_run") and _run_exists(setup.conn, "champ_run")


def test_nothing_changes_without_a_holdout(setup):
    setup.st.has_holdout = False
    assert _duel(setup)["decision"] == "not_compared"
    assert champions.list_archive(setup.conn) == []
    assert _run_exists(setup.conn, "chal_run") and _run_exists(setup.conn, "champ_run")


def test_a_failing_duel_keeps_the_status_quo_and_does_not_raise(setup, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(engine, "_evaluate_holdout", broken)
    d = _duel(setup)
    assert d["decision"] == "error" and "boom" in d["error"]
    assert champions.list_champions(setup.conn) == []
    assert _run_exists(setup.conn, "chal_run") and _run_exists(setup.conn, "champ_run")


def test_the_challengers_known_holdout_evaluation_is_reused(setup):
    known = {"metrics": {"F1_dir": 0.70, "AUC_dir": 0.61, "Brier_up": 0.244, "MCC_4cls": 0.04}, "n_test": 300}
    d = champion_duel.duel_and_promote(setup.st, {H: setup.best_h}, {H: setup.chal_tid}, {H: known})[H]
    assert d["challenger_f1_dir"] == pytest.approx(0.70)
    assert [c["algo"] for c in setup.calls] == ["LogisticRegression", "ChampAlgo"]   # la référence linéaire, puis le titulaire


@pytest.mark.parametrize("winner", ["challenger", "champion"])
def test_the_test_figures_are_noted_before_the_loser_is_pruned(setup, winner):
    """Le modèle battu est élagué avec ses prédictions : ce qu'il valait, sens par sens, n'existe plus que dans la décision du lancement."""
    if winner == "champion":
        setup.aucs["ChalAlgo"] = 0.40
    setup.conn.execute("INSERT INTO fold_metric (trial_id, fold_index, split, metric, value) VALUES (?, 7, 'test', 'AUC_dir', 0.53)", (setup.chal_tid,))
    setup.conn.executemany("INSERT INTO prediction (trial_id, ts, fold_index, split, y_true, y_pred, p_up) VALUES (?, ?, 7, 'test', ?, 2, ?)",
                           [(setup.chal_tid, f"2020-{i:04d}", 2.0 if i % 3 else 1.0, 0.4 + (i % 10) / 50) for i in range(120)])
    d = _duel(setup)
    assert d["decision"] == f"{winner}_wins" and _run_exists(setup.conn, "chal_run") is (winner == "challenger")
    assert d["tested"]["run_id"] == "chal_run" and d["tested"]["panel"]["AUC_dir"] == pytest.approx(0.53)
    assert d["tested"]["sides"]["up"]["n"] >= 20 and d["tested"]["sides"]["down"]["n"] >= 20


def test_the_linear_baseline_is_replayed_and_recorded_without_deciding(setup):
    """A35 : la configuration du challenger rejouée avec une logistique sur le même holdout. Le challenger la bat (0,60 contre 0,52) :
    noté dans la décision, dans le duel archivé et dans `duel_outcome` ; la décision du duel, elle, ne change pas."""
    d = _duel(setup)
    assert d["decision"] == "challenger_wins"
    linear = d["linear_baseline"]
    assert linear["challenger_beats_linear"] is True and linear["linear_score"] == pytest.approx(0.52)
    lin_call = next(c for c in setup.calls if c["algo"] == "LogisticRegression")
    assert lin_call["best_cfg"]["N"] == setup.best_h["N"] and lin_call["best_cfg"]["sampler"] == setup.best_h["sampler"]
    row = setup.conn.execute("SELECT linear_score, beats_linear FROM duel_outcome").fetchone()
    assert row == (pytest.approx(0.52), 1)
    duel = json.loads(champions.list_archive(setup.conn, "^TEST", H)[0]["duel_json"])
    assert duel["linear_baseline"]["challenger_beats_linear"] is True


def test_a_challenger_below_the_linear_baseline_still_wins_its_duel_but_says_so(setup):
    setup.scores["LogisticRegression"] = 0.65
    d = _duel(setup)
    assert d["decision"] == "challenger_wins"
    assert d["linear_baseline"]["challenger_beats_linear"] is False
    assert setup.conn.execute("SELECT beats_linear FROM duel_outcome").fetchone() == (0,)


def test_a_linear_challenger_is_not_compared_with_itself(setup):
    setup.scores["LogisticRegression"] = 0.60
    setup.best_h["algo"] = "LogisticRegression"
    d = _duel(setup)
    assert d["linear_baseline"] is None
    assert [c["algo"] for c in setup.calls].count("LogisticRegression") == 1


def _drift_rows(conn):
    return conn.execute(
        "SELECT feature, reference_json, computed_at FROM drift_feature_reference "
        "WHERE symbol = '^TEST' AND horizon = ? ORDER BY feature", (H,)).fetchall()


@pytest.fixture
def drift(setup):
    """The champion's drift reference (features a, b), then the challenger's export overwrites it
    (a changed, c new) -- `export_best_model` does that BEFORE the duel. `st.drift_reference_before` is
    what `engine._export_models` remembered right before that export."""
    conn = setup.conn
    trackdb.save_drift_reference(conn, "^TEST", H, "a", {"edges": [0, 1]})
    trackdb.save_drift_reference(conn, "^TEST", H, "b", {"edges": [0, 2]})
    before = _drift_rows(conn)
    setup.st.drift_reference_before = {H: before}
    trackdb.save_drift_reference(conn, "^TEST", H, "a", {"edges": [9, 9]})
    trackdb.save_drift_reference(conn, "^TEST", H, "c", {"edges": [7, 7]})
    return SimpleNamespace(before=before, after_export=_drift_rows(conn))


def test_a_rejected_challenger_gives_the_drift_reference_back_to_the_champion(setup, drift):
    setup.scores["ChalAlgo"] = 0.50

    assert _duel(setup)["decision"] == "champion_wins"

    assert _drift_rows(setup.conn) == drift.before  # a back to the champion's, c (challenger only) gone
    assert not _run_exists(setup.conn, "chal_run")


def test_a_winning_challenger_keeps_the_drift_reference_of_its_export(setup, drift):
    assert _duel(setup)["decision"] == "challenger_wins"
    assert _drift_rows(setup.conn) == drift.after_export


def test_an_unjudged_challenger_keeps_the_drift_reference_of_its_export(setup, drift):
    """Nothing is pruned when the duel cannot compare: the challenger is still the latest run, the one the
    app uses -- its own reference is the right one."""
    setup.scores["ChalAlgo"] = None
    assert _duel(setup)["decision"] == "not_compared"
    assert _drift_rows(setup.conn) == drift.after_export


def test_a_run_without_a_remembered_reference_leaves_the_table_alone(setup, drift):
    """No snapshot (a state built by hand, a run without export): nothing to put back."""
    del setup.st.drift_reference_before
    setup.scores["ChalAlgo"] = 0.50
    assert _duel(setup)["decision"] == "champion_wins"
    assert _drift_rows(setup.conn) == drift.after_export


def test_a_suspect_challenger_never_takes_the_title(setup):
    """F1_dir 0.99 = fuite de données (data/alignment.py), pas une performance."""
    setup.scores["ChalAlgo"] = 0.99
    d = _duel(setup)
    assert d["decision"] == "suspect_not_promoted"
    assert champions.list_champions(setup.conn) == []
    assert champions.list_archive(setup.conn) == []
    assert _run_exists(setup.conn, "chal_run") and _run_exists(setup.conn, "champ_run")


def test_a_suspect_champion_is_replaced_by_a_sane_challenger_even_if_it_scores_lower(setup):
    setup.scores["ChampAlgo"] = 0.97       # le titulaire « parfait » est une fuite
    setup.scores["ChalAlgo"] = 0.52
    d = _duel(setup)
    assert d["decision"] == "challenger_wins" and d["why"] == "suspect champion"
    cur = champions.current(setup.conn, "^TEST", H)
    assert (cur["run_id"], cur["reason"]) == ("chal_run", "replaced_suspect_champion")
    assert [(a["run_id"], a["role"]) for a in champions.list_archive(setup.conn)] == [("champ_run", "replaced_champion")]


def test_a_champion_that_cannot_predict_anymore_gives_way_to_a_sane_challenger(setup):
    """01/12/2026 : le duel rejoue la RECETTE du champion, qui sait se passer d'une série écartée ; son modèle enregistré ne le sait pas. Un
    champion muet depuis plusieurs jours (`live_failure`, colonnes absentes) cède le titre à un challenger évaluable, même moins bien noté."""
    from patrick.tracking import relaunch_stats

    relaunch_stats.record_live_failure(setup.conn, "champ_run", "Training pool columns missing from the fresh data: ['LE=F_vs_ma50'] -- x")
    setup.conn.execute("UPDATE live_failure SET n = ? WHERE run_id = 'champ_run'", (relaunch_stats.MIN_FAILURES,))
    setup.conn.commit()
    setup.scores["ChalAlgo"] = 0.50
    d = _duel(setup)
    assert d["decision"] == "challenger_wins" and d["why"] == "mute champion"
    cur = champions.current(setup.conn, "^TEST", H)
    assert (cur["run_id"], cur["reason"]) == ("chal_run", "replaced_mute_champion")
    assert not _run_exists(setup.conn, "champ_run")


def _as_fx(s, champ_rule: int, chal_rule: int) -> None:
    """La cellule devient EURUSD=X : le champion entraîné sous la règle des séances `champ_rule`, le challenger sous `chal_rule`."""
    def cfg(name: str, rule: int) -> RunConfig:
        return RunConfig.model_validate({"name": name, "objective": {"target_symbol": "EURUSD=X", "horizons": [H], "regimes": ["GLOBAL"],
                                                                     "session_rule": rule}, "validation": {"holdout_months": 15}})
    champ, chal = cfg("old", champ_rule), cfg("new", chal_rule)
    with s.conn:
        s.conn.execute("UPDATE run SET target = 'EURUSD=X', config_json = ? WHERE run_id = 'champ_run'", (champ.model_dump_json(),))
        s.conn.execute("UPDATE run SET target = 'EURUSD=X', config_json = ? WHERE run_id = 'chal_run'", (chal.model_dump_json(),))
    s.st.config = chal


def test_a_champion_trained_before_an_alignment_fix_gives_way_to_an_aligned_challenger(setup):
    """18/12/2026 : le duel rejoue la RECETTE du champion avec l'alignement du challenger, la fuite n'y paraît plus et le champion gardait
    son titre (120 duels sur 124 pour les 27 champions d'avant correction), son modèle enregistré restant celui d'avant. Un challenger
    aligné, évaluable et sain lui succède sans duel, même moins bien noté."""
    _as_fx(setup, champ_rule=1, chal_rule=2)
    setup.scores["ChalAlgo"] = 0.50
    d = _duel(setup)
    assert d["decision"] == "challenger_wins" and d["why"] == "legacy champion"
    cur = champions.current(setup.conn, "EURUSD=X", H)
    assert (cur["run_id"], cur["reason"]) == ("chal_run", "replaced_legacy_champion")
    archived = champions.list_archive(setup.conn)
    assert [(a["run_id"], a["role"]) for a in archived] == [("champ_run", "replaced_champion")]
    assert "alignement" in json.loads(archived[0]["duel_json"])["reason"]
    assert not _run_exists(setup.conn, "champ_run")
    assert [c["algo"] for c in setup.calls if c["algo"] == "ChampAlgo"] == []       # rien à rejouer : la recette n'est pas en cause


def test_a_challenger_under_the_same_old_rule_does_not_profit_from_it(setup):
    _as_fx(setup, champ_rule=1, chal_rule=1)
    setup.scores["ChalAlgo"] = 0.50
    assert _duel(setup)["decision"] == "champion_wins"


def test_an_aligned_champion_is_judged_on_the_holdout_as_usual(setup):
    _as_fx(setup, champ_rule=2, chal_rule=2)
    setup.scores["ChalAlgo"] = 0.50
    assert _duel(setup)["decision"] == "champion_wins"


def test_a_challenger_worse_than_its_baseline_does_not_replace_a_legacy_champion(setup):
    _as_fx(setup, champ_rule=1, chal_rule=2)
    _dm(setup.conn, "chal_run", 2.4, 0.01)
    assert _duel(setup)["decision"] == "worse_than_baseline_not_promoted"


def test_a_single_day_without_prediction_does_not_cost_the_title(setup):
    from patrick.tracking import relaunch_stats

    relaunch_stats.record_live_failure(setup.conn, "champ_run", "Training pool columns missing from the fresh data: ['LE=F_vs_ma50'] -- x")
    setup.scores["ChalAlgo"] = 0.50
    assert _duel(setup)["decision"] == "champion_wins"              # une panne d'un jour (fournisseur) n'est pas un modèle muet


def test_a_champion_whose_auc_alone_is_implausible_is_replaced_too(setup):
    """Le challenger était jugé sur F1 ET AUC (`suspect_reason`), le champion rejoué sur le seul F1 : une AUC de 0,95 avec un F1 ordinaire
    (fuite qui classe sans trancher) gardait le titre. Même règle des deux côtés depuis le 24/11."""
    setup.scores["ChampAlgo"] = 0.55
    setup.aucs["ChampAlgo"] = 0.95
    setup.scores["ChalAlgo"] = 0.52
    d = _duel(setup)
    assert d["decision"] == "challenger_wins" and d["why"] == "suspect champion"
    duel = json.loads(champions.list_archive(setup.conn)[0]["duel_json"])
    assert "AUC" in duel["reason"]


def test_suspect_reason_reads_the_direction_auc_used_for_selection():
    from patrick.validation import suspicion
    assert suspicion.suspect_reason({"F1_dir": 0.55, "AUC_dir": 0.93}) == "AUC_dir 0.93 ≥ 0.85"
    assert suspicion.suspect_reason({"F1_dir": 0.55, "AUC_dir": 0.60}) is None


def test_an_explicit_suspect_champion_is_replaced_without_re_evaluating_it(setup):
    champions.promote(setup.conn, "^TEST", H, "champ_run", setup.champ_tid, reason="first", holdout_f1_dir=0.99)
    setup.scores["ChalAlgo"] = 0.51
    d = _duel(setup)
    assert d["decision"] == "challenger_wins"
    assert not [c for c in setup.calls if c["algo"] == "ChampAlgo"], "le titulaire suspect n'est pas rejoué"


def _champion_live_rows(conn, trial_id: int, n: int, hits: int) -> None:
    days = pd.bdate_range("2026-01-05", periods=n)
    conn.executemany("INSERT INTO prediction (trial_id, ts, split, y_true, y_pred, y_proba) VALUES (?, ?, 'live', ?, 3, 0.6)",
                     [(trial_id, str(day.date()), 1.0 if i < hits else 0.0) for i, day in enumerate(days)])
    conn.commit()


def test_a_champion_clearly_wrong_in_live_use_loses_the_title_to_a_lower_scored_challenger(setup):
    setup.scores["ChalAlgo"] = 0.50                                            # moins bon sur le holdout
    _champion_live_rows(setup.conn, setup.champ_tid, 40, 5)                  # 12,5 % de bonnes directions en réel

    d = _duel(setup)

    assert d["decision"] == "challenger_wins" and d["live_override"] is True
    assert d["champion_live"] == {"n": 40, "hits": 5, "failing": True}
    assert champions.current(setup.conn, "^TEST", H)["run_id"] == "chal_run"
    duel = json.loads(champions.list_archive(setup.conn, "^TEST", H)[0]["duel_json"])
    assert "live" in duel["rule"] and duel["champion_live"]["failing"] is True


def test_a_champion_with_an_ordinary_live_record_is_still_judged_on_the_holdout(setup):
    setup.scores["ChalAlgo"] = 0.50
    _champion_live_rows(setup.conn, setup.champ_tid, 40, 19)                  # 48 % : dans le bruit

    d = _duel(setup)

    assert d["decision"] == "champion_wins" and "live_override" not in d


def test_a_suspect_challenger_does_not_profit_from_a_failing_champion(setup):
    setup.scores["ChalAlgo"] = 0.97
    _champion_live_rows(setup.conn, setup.champ_tid, 40, 5)

    assert _duel(setup)["decision"] == "suspect_not_promoted"
    assert champions.list_champions(setup.conn) == [] and _run_exists(setup.conn, "champ_run")


def _dm(conn, run_id, stat, p, sample="holdout"):
    trackdb.save_dm_result(conn, run_id, {"baseline": "persistence", "dm_stat": stat, "p_value": p}, sample=sample)


def test_a_challenger_significantly_worse_than_its_baseline_never_takes_the_title(setup):
    _dm(setup.conn, "chal_run", 2.4, 0.01)
    d = _duel(setup)
    assert d["decision"] == "worse_than_baseline_not_promoted" and "persistence" in d["why"]
    assert champions.list_archive(setup.conn) == []
    assert _run_exists(setup.conn, "champ_run")


def test_the_baseline_guard_reads_only_a_significant_loss_on_the_holdout(setup):
    _dm(setup.conn, "chal_run", -2.4, 0.01)                     # significativement MEILLEUR : rien n'est bloqué
    assert champion_duel.worse_than_baseline(setup.conn, "chal_run") is None
    _dm(setup.conn, "chal_run", 2.4, 0.20)
    assert champion_duel.worse_than_baseline(setup.conn, "chal_run") is None
    _dm(setup.conn, "chal_run", 2.4, 0.01, sample="last_wf_fold")
    assert champion_duel.worse_than_baseline(setup.conn, "chal_run") is None
    assert _duel(setup)["decision"] == "challenger_wins"


def test_the_duel_records_a_delong_test_on_the_common_holdout_dates():
    rng = np.random.default_rng(7)
    dates = pd.bdate_range("2024-01-01", periods=300)
    y = rng.integers(0, 4, 300)
    up = np.isin(y, (2, 3))
    chal = {"y_true": y, "p_up": np.clip(0.5 + 0.3 * up + rng.normal(0, 0.2, 300), 0, 1), "test_dates": dates}
    champ = {"y_true": y[10:], "p_up": rng.random(290), "test_dates": dates[10:]}
    rec = champion_duel.delong_record(chal, champ, 1)
    assert rec["n"] == 290 and rec["auc_challenger"] > rec["auc_champion"] and rec["p_value"] < 0.01
    assert champion_duel.delong_record(chal, {**champ, "p_up": None}, 1) is None


# --- C27 : DeLong décisif (décision du 2026-12-11, ADR 0038) ---------------------------------------------------------------------------

def _delong(z: float, p: float):
    return lambda chal_eval, champ_eval, horizon: {"auc_challenger": 0.6, "auc_champion": 0.55, "z": z, "p_value": p, "n": 300}


def test_delong_gate_only_judges_auc_duels_it_can_test():
    rec = {"z": 2.0, "p_value": 0.0455}
    assert champion_duel.delong_gate(metric_panel.CRITERION_AUC_BRIER, rec, 0.05)["significant"]          # unilatéral : 0,023
    assert not champion_duel.delong_gate(metric_panel.CRITERION_AUC, {"z": 1.0, "p_value": 0.317}, 0.05)["significant"]
    assert champion_duel.delong_gate(metric_panel.CRITERION_AUC, {"z": -2.0, "p_value": 0.0455}, 0.05)["p_one_sided"] > 0.9
    assert champion_duel.delong_gate(metric_panel.CRITERION_MCC, rec, 0.05) is None                    # pas d'AUC : règle d'avant
    assert champion_duel.delong_gate(metric_panel.CRITERION_AUC, {"z": float("nan"), "p_value": float("nan")}, 0.05) is None
    assert champion_duel.delong_gate(metric_panel.CRITERION_AUC, None, 0.05) is None
    assert champion_duel.delong_gate(metric_panel.CRITERION_AUC, rec, 0.0) is None                     # réglage à 0 : jamais décisif


def test_an_auc_win_in_the_noise_keeps_the_champion_and_shadows_the_challenger(setup, monkeypatch):
    monkeypatch.setattr(champion_duel, "delong_record", _delong(0.8, 0.42))
    d = _duel(setup)
    assert d["decision"] == "champion_wins" and d["in_noise"] and d["shadow"] == "chal_run"
    assert d["delong_gate"] == {"alpha": champion_duel.DELONG_ALPHA, "p_one_sided": 0.21, "significant": False}
    assert champions.current(setup.conn, "^TEST", H)["run_id"] == "champ_run"
    (archived,) = champions.list_archive(setup.conn)
    duel = json.loads(archived["duel_json"])
    assert duel["rule"] == champion_duel.RULE_DELONG and duel["winner"] == "champion"


def test_a_significant_auc_win_takes_the_title(setup, monkeypatch):
    monkeypatch.setattr(champion_duel, "delong_record", _delong(3.0, 0.0027))
    d = _duel(setup)
    assert d["decision"] == "challenger_wins" and d["delong_gate"]["significant"] and "in_noise" not in d
    assert champions.current(setup.conn, "^TEST", H)["run_id"] == "chal_run"


def test_an_untestable_delong_keeps_the_rule_of_before(setup, monkeypatch):
    monkeypatch.setattr(champion_duel, "delong_record", lambda *a: None)
    d = _duel(setup)
    assert d["decision"] == "challenger_wins" and "delong_gate" not in d


def test_the_machine_setting_at_zero_restores_the_rule_of_before(setup, monkeypatch):
    from patrick.core import settings

    settings.save({champion_duel.KEY_DELONG_ALPHA: 0})
    monkeypatch.setattr(champion_duel, "delong_record", _delong(0.8, 0.42))
    assert _duel(setup)["decision"] == "challenger_wins"


def test_a_champion_failing_in_live_use_still_loses_to_a_win_in_the_noise(setup, monkeypatch):
    monkeypatch.setattr(champion_duel, "delong_record", _delong(0.8, 0.42))
    _champion_live_rows(setup.conn, setup.champ_tid, 120, 30)
    d = _duel(setup)
    assert d["decision"] == "challenger_wins" and d.get("live_override") and "in_noise" not in d


# -- ADR 0046 : victoire sur l'AUC sous 15 blocs indépendants, non testable ---------------------------------------------------------

def _untestable(n_rows: int):
    """DeLong enregistré mais non calculé (moins de `MIN_BLOCKS` blocs) : p et z NaN, `n` lignes communes."""
    nan = float("nan")
    return lambda chal_eval, champ_eval, horizon: {"auc_challenger": 0.6, "auc_champion": 0.55, "z": nan, "p_value": nan, "n": n_rows}


def test_untestable_gate_only_judges_auc_duels_under_the_block_minimum():
    from patrick.validation.forecast_tests import MIN_BLOCKS

    gate = champion_duel.untestable_gate(metric_panel.CRITERION_AUC_BRIER, {"n": 290}, 30, 0.05)
    assert gate == {"alpha": 0.05, "p_one_sided": None, "significant": False, "testable": False, "blocks": 9.67, "min_blocks": MIN_BLOCKS}
    assert champion_duel.untestable_gate(metric_panel.CRITERION_AUC, {"n": 300}, 20, 0.05) is None          # 15 blocs : testable
    assert champion_duel.untestable_gate(metric_panel.CRITERION_AUC, {"n": 299}, 20, 0.05)["blocks"] == 14.95
    assert champion_duel.untestable_gate(metric_panel.CRITERION_MCC, {"n": 10}, 30, 0.05) is None          # pas d'AUC : règle d'avant
    assert champion_duel.untestable_gate(metric_panel.CRITERION_AUC, None, 30, 0.05) is None               # rien d'enregistré
    assert champion_duel.untestable_gate(metric_panel.CRITERION_AUC, {"n": 10}, 30, 0.0) is None           # réglage à 0


def test_an_auc_win_under_fifteen_blocks_keeps_the_champion_and_shadows_the_challenger(setup, monkeypatch):
    monkeypatch.setattr(champion_duel, "delong_record", _untestable(14 * H))
    d = _duel(setup)
    assert d["decision"] == "champion_wins" and d["untestable"] and "in_noise" not in d and d["shadow"] == "chal_run"
    assert d["delong_gate"]["testable"] is False and d["delong_gate"]["blocks"] == 14.0
    assert champions.current(setup.conn, "^TEST", H)["run_id"] == "champ_run"
    assert _run_exists(setup.conn, "champ_run")
    (archived,) = champions.list_archive(setup.conn)
    duel = json.loads(archived["duel_json"])
    assert duel["rule"] == champion_duel.RULE_UNTESTABLE and duel["winner"] == "champion"


def test_an_auc_win_with_enough_blocks_but_no_p_value_keeps_the_rule_of_before(setup, monkeypatch):
    monkeypatch.setattr(champion_duel, "delong_record", _untestable(15 * H))      # variance nulle, par exemple
    d = _duel(setup)
    assert d["decision"] == "challenger_wins" and "delong_gate" not in d


def test_the_machine_setting_at_zero_also_lifts_the_block_minimum(setup, monkeypatch):
    from patrick.core import settings

    settings.save({champion_duel.KEY_DELONG_ALPHA: 0})
    monkeypatch.setattr(champion_duel, "delong_record", _untestable(10 * H))
    assert _duel(setup)["decision"] == "challenger_wins"


def test_a_champion_failing_in_live_use_still_loses_to_an_untestable_win(setup, monkeypatch):
    monkeypatch.setattr(champion_duel, "delong_record", _untestable(10 * H))
    _champion_live_rows(setup.conn, setup.champ_tid, 120, 30)
    d = _duel(setup)
    assert d["decision"] == "challenger_wins" and d.get("live_override") and "untestable" not in d


def test_a_shadow_kept_for_a_win_in_the_noise_keeps_its_own_drift_reference(setup, drift, monkeypatch):
    monkeypatch.setattr(champion_duel, "delong_record", _delong(0.8, 0.42))
    _duel(setup)
    assert _drift_rows(setup.conn) == drift.before
    (stored,) = setup.conn.execute("SELECT drift_reference_json FROM shadow_challenger WHERE run_id = 'chal_run'").fetchone()
    assert [tuple(r) for r in json.loads(stored)] == drift.after_export


# -- holdout à une seule direction (ADR 0044) ----------------------------------------------------------------------------------------------

def _one_direction(setup, algo: str, f1: float = 1.0) -> None:
    """Holdout sans les deux directions : `Acc_dir_p` calculée, `AUC_dir` absente, F1 trivial."""
    setup.f1s[algo] = f1
    setup.aucs[algo] = None
    real = engine._evaluate_holdout

    def with_acc(*args, **kwargs):
        out = real(*args, **kwargs)
        if out is not None and args[8]["algo"] == algo:
            out["metrics"]["Acc_dir_p"] = 1.0
        return out
    engine._evaluate_holdout = with_acc


def test_suspect_reason_ignores_the_f1_of_a_one_direction_holdout():
    from patrick.validation import suspicion
    assert suspicion.one_direction({"F1_dir": 1.0, "Acc_dir_p": 1.0, "Brier_up": 0.0003})
    assert suspicion.suspect_reason({"F1_dir": 1.0, "Acc_dir_p": 1.0, "Brier_up": 0.0003}) is None
    # ancien run sans AUC_dir ni Acc_dir_p : toujours suspect ; F1 1,00 avec une AUC calculée : toujours suspect
    assert suspicion.suspect_reason({"F1_dir": 0.9, "Brier_up": 0.1}) == "F1_dir 0.90 ≥ 0.80"
    assert suspicion.suspect_reason({"F1_dir": 1.0, "Acc_dir_p": 1.0, "AUC_dir": 0.99}) is not None


def test_a_one_direction_challenger_is_neither_suspect_nor_promoted_over_a_champion(setup, monkeypatch):
    monkeypatch.setattr(engine, "_evaluate_holdout", engine._evaluate_holdout)
    _one_direction(setup, "ChalAlgo")
    d = _duel(setup)
    assert d["decision"] == "holdout_not_evaluable" and d["challenger_f1_dir"] is None
    assert champions.list_archive(setup.conn) == []
    assert _run_exists(setup.conn, "chal_run") and _run_exists(setup.conn, "champ_run")
    assert not [c for c in setup.calls if c["algo"] == "ChampAlgo"], "le titulaire n'est pas rejoué"


def test_a_one_direction_challenger_in_an_empty_cell_is_promoted_without_its_f1(setup, monkeypatch):
    """Précédent `first_no_holdout` : une cellule vide reçoit son premier modèle ; aucun F1 enregistré, sinon le duel suivant l'éjecterait."""
    monkeypatch.setattr(engine, "_evaluate_holdout", engine._evaluate_holdout)
    with setup.conn:
        setup.conn.execute("UPDATE run SET status = 'failed' WHERE run_id = 'champ_run'")
    _one_direction(setup, "ChalAlgo")
    assert _duel(setup)["decision"] == "promoted_first"
    cur = champions.current(setup.conn, "^TEST", H)
    assert cur["run_id"] == "chal_run" and cur["holdout_f1_dir"] is None


def test_a_one_direction_value_model_is_still_judged_on_its_ic(setup, monkeypatch):
    """Valeur exacte (`__val`) : l'IC classe les rendements même quand ils ont tous le même signe ; le duel se joue normalement."""
    monkeypatch.setattr(engine, "_evaluate_holdout", engine._evaluate_holdout)
    real = engine._evaluate_holdout
    ics = {"ChalAlgo": 0.10, "ChampAlgo": 0.05, "LogisticRegression": 0.0}

    def with_ic(*args, **kwargs):
        out = real(*args, **kwargs)
        if out is not None:
            algo = args[8]["algo"]
            out["metrics"].update(IC=ics[algo], Acc_dir_p=1.0, F1_dir=1.0)
            out["metrics"].pop("AUC_dir", None)
        return out
    monkeypatch.setattr(engine, "_evaluate_holdout", with_ic)
    d = _duel(setup)
    assert d["decision"] == "challenger_wins" and d["criterion"] == metric_panel.CRITERION_IC
    cur = champions.current(setup.conn, "^TEST", H)
    assert cur["run_id"] == "chal_run" and cur["holdout_f1_dir"] is None


# -- horizon descriptif (ADR 0045) ---------------------------------------------------------------------------------------------------------

@pytest.fixture
def descriptive(monkeypatch):
    """L'horizon des tests (H) devient descriptif, comme h252 depuis l'ADR 0045."""
    from patrick.config import defaults as D

    monkeypatch.setattr(D, "DESCRIPTIVE_HORIZONS", frozenset({H}))


def test_at_a_descriptive_horizon_the_champion_keeps_the_title_without_a_holdout_replay(setup, descriptive):
    d = _duel(setup)                                                           # le challenger est mieux noté (0,60 contre 0,55)
    assert d["decision"] == "descriptive_not_compared" and d["champion"] == "champ_run"
    assert champions.current(setup.conn, "^TEST", H)["run_id"] == "champ_run"
    assert champions.list_archive(setup.conn) == []
    assert _run_exists(setup.conn, "chal_run") and _run_exists(setup.conn, "champ_run")
    assert not [c for c in setup.calls if c["algo"] == "ChampAlgo"], "le titulaire n'est pas rejoué"


def test_at_a_descriptive_horizon_an_empty_cell_takes_its_first_model(setup, descriptive):
    with setup.conn:
        setup.conn.execute("UPDATE run SET status = 'failed' WHERE run_id = 'champ_run'")
    assert _duel(setup)["decision"] == "promoted_first"


def test_at_a_descriptive_horizon_a_legacy_champion_is_still_replaced(setup, descriptive):
    _as_fx(setup, champ_rule=1, chal_rule=2)
    d = _duel(setup)
    assert d["decision"] == "challenger_wins" and d["why"] == "legacy champion"


def test_at_a_descriptive_horizon_a_champion_failing_in_live_use_still_loses_the_title(setup, descriptive):
    setup.scores["ChalAlgo"] = 0.50
    _champion_live_rows(setup.conn, setup.champ_tid, 40, 5)
    d = _duel(setup)
    assert d["decision"] == "challenger_wins" and d["live_override"] is True


def test_a_descriptive_duel_counts_as_a_lost_relaunch():
    from patrick.webapp import launch_batches

    assert "descriptive_not_compared" in launch_batches.LOST_DUELS
