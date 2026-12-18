"""I35 (paquet 8 des 200 idées) : le challenger battu de peu reste en ombre de sa cellule, prédit chaque jour en `split='shadow'`
(jamais dans le journal, les fonds ni /predictions) et se juge contre le champion sur les mêmes jours."""
from __future__ import annotations

import json

import numpy as np
import pytest

from patrick.tracking import champions
from patrick.tracking import db as trackdb


def _run(conn, run_id, target="^TEST", horizon=5, started="-1 day"):
    trackdb.upsert_snapshot(conn, "snap1", "hash1", None, None, None)
    trackdb.create_run(conn, run_id, target=target, horizon=horizon, snapshot_id="snap1",
                       config_json='{"name": "cfg"}', config_hash="h", git_sha="sha", seed=42)
    with conn:
        conn.execute("UPDATE run SET status = 'done', started_at = datetime('now', ?) WHERE run_id = ?", (started, run_id))


def _best(conn, tmp_path, run_id, algo="XGBoost"):
    tid = trackdb.create_trial(conn, run_id, "GLOBAL", algo, "SMOTE", 3, "shap")
    path = str(tmp_path / f"{run_id}_best_model_h5.joblib")
    with open(path, "wb") as f:
        f.write(b"model")
    with open(path[: -len(".joblib")] + "_meta.json", "w") as f:
        json.dump({"feature_names": ["a"], "best_params": {}, "N": 1, "algo": algo, "sampler": "SMOTE", "regime": "GLOBAL"}, f)
    trackdb.mark_best_trial(conn, tid, artifact_path=path)
    return tid


@pytest.fixture
def cell(conn, tmp_path):
    _run(conn, "champ", started="-3 days")
    champ_tid = _best(conn, tmp_path, "champ")
    _run(conn, "chal", started="-1 day")
    other = trackdb.create_trial(conn, "chal", "GLOBAL", "RandomForest", "SMOTE", 3, "shap")
    chal_tid = _best(conn, tmp_path, "chal", algo="LightGBM")
    return conn, champ_tid, chal_tid, other


def _calls(conn, trial_id, split, days, hits, p_up):
    """Signaux « hausse » (classe 2) jugés : `hits[i]` = la hausse a eu lieu."""
    trackdb.add_predictions(conn, trial_id, 0, split, [f"{d} 00:00:00" for d in days], [1.0 if h else 0.0 for h in hits],
                            [2.0] * len(days), [0.6] * len(days), p_up=[p_up] * len(days))


def test_only_a_narrow_defeat_earns_the_shadow():
    assert champions.shadow_eligible(0.595, 0.60)
    assert champions.shadow_eligible(0.62, 0.60)                    # battu par la tolérance de Brier, meilleur en AUC
    assert not champions.shadow_eligible(0.58, 0.60)
    assert not champions.shadow_eligible(None, 0.60) and not champions.shadow_eligible(0.6, None)


def test_a_shadow_keeps_its_best_trial_only_and_is_never_the_model_of_the_cell(cell):
    conn, _champ_tid, chal_tid, other = cell
    champions.keep_as_shadow(conn, "^TEST", 5, "chal", chal_tid, "champ", criterion="auc_brier", gap=0.004)
    status, error = conn.execute("SELECT status, error FROM run WHERE run_id = 'chal'").fetchone()
    assert trackdb.status_label(status, error) == "shadow" and error == trackdb.SHADOW_ERROR
    assert [r[0] for r in conn.execute("SELECT trial_id FROM trial WHERE run_id = 'chal'")] == [chal_tid]
    assert other not in [r[0] for r in conn.execute("SELECT trial_id FROM trial")]
    (shadow,) = champions.list_shadows(conn)
    assert (shadow["run_id"], shadow["trial_id"], shadow["champion_run_id"], shadow["score_gap"]) == ("chal", chal_tid, "champ", 0.004)
    assert champions.current(conn, "^TEST", 5)["run_id"] == "champ"          # l'ombre n'est jamais prise pour le modèle


def test_a_new_shadow_retires_the_previous_one(cell, tmp_path):
    conn, _champ_tid, chal_tid, _ = cell
    champions.keep_as_shadow(conn, "^TEST", 5, "chal", chal_tid, "champ")
    _run(conn, "chal2", started="-1 hours")
    tid2 = _best(conn, tmp_path, "chal2")
    champions.keep_as_shadow(conn, "^TEST", 5, "chal2", tid2, "champ")
    assert [s["run_id"] for s in champions.list_shadows(conn)] == ["chal2"]
    assert conn.execute("SELECT COUNT(*) FROM run WHERE run_id = 'chal'").fetchone()[0] == 0
    assert ("chal", "retired_shadow") in [(a["run_id"], a["role"]) for a in champions.list_archive(conn)]


def test_a_promoted_shadow_stops_being_one(cell):
    conn, _champ_tid, chal_tid, _ = cell
    champions.keep_as_shadow(conn, "^TEST", 5, "chal", chal_tid, "champ")
    champions.promote(conn, "^TEST", 5, "chal", chal_tid, reason="manual")
    assert champions.list_shadows(conn) == []
    assert conn.execute("SELECT status, error FROM run WHERE run_id = 'chal'").fetchone() == ("done", None)
    assert champions.current(conn, "^TEST", 5)["run_id"] == "chal"


def test_pruning_a_shadow_run_removes_its_row(cell):
    conn, _champ_tid, chal_tid, _ = cell
    champions.keep_as_shadow(conn, "^TEST", 5, "chal", chal_tid, "champ")
    champions.prune_run(conn, "chal")
    assert champions.list_shadows(conn) == []


def test_the_shadow_record_compares_the_same_days_and_says_too_early_first(cell):
    conn, champ_tid, chal_tid, _ = cell
    champions.keep_as_shadow(conn, "^TEST", 5, "chal", chal_tid, "champ")
    days = [str(d) for d in np.arange(np.datetime64("2027-01-04"), np.datetime64("2027-01-04") + np.timedelta64(20, "D"))]
    _calls(conn, chal_tid, "shadow", days, [1] * 20, 0.7)
    _calls(conn, champ_tid, "live", days, [1] * 20, 0.6)
    rec = champions.shadow_record(conn, "^TEST", 5)
    assert rec["n_common"] == 20 and rec["n_independent"] == 4 and rec["verdict"] == "too_early"
    assert rec["hit_shadow"] == 1.0 and rec["brier_shadow"] == pytest.approx(0.09) and rec["brier_champion"] == pytest.approx(0.16)
    assert rec["algo"] == "LightGBM"


def test_a_shadow_clearly_ahead_on_enough_independent_calls_is_flagged(cell):
    conn, champ_tid, chal_tid, _ = cell
    champions.keep_as_shadow(conn, "^TEST", 5, "chal", chal_tid, "champ")
    n = 5 * champions.SHADOW_MIN_INDEPENDENT
    days = [str(d) for d in np.arange(np.datetime64("2027-01-04"), np.datetime64("2027-01-04") + np.timedelta64(n, "D"))]
    rng = np.random.default_rng(0)
    real = (rng.random(n) < 0.5).astype(int)
    # l'ombre annonce « hausse » quand la hausse a lieu (juste), le champion annonce toujours « hausse »
    trackdb.add_predictions(conn, chal_tid, 0, "shadow", [f"{d} 00:00:00" for d in days], real.astype(float),
                            np.where(real == 1, 2.0, 1.0), [0.6] * n, p_up=list(np.where(real == 1, 0.8, 0.2)))
    _calls(conn, champ_tid, "live", days, list(real), 0.6)
    rec = champions.shadow_record(conn, "^TEST", 5)
    assert rec["n_independent"] == champions.SHADOW_MIN_INDEPENDENT
    assert rec["verdict"] == "shadow_ahead" and rec["p_value"] < champions.SHADOW_ALPHA
    assert rec["hit_shadow"] == 1.0 and rec["hit_champion"] < 0.8


def test_no_shadow_no_record(conn):
    assert champions.shadow_record(conn, "^TEST", 5) is None and champions.list_shadows(conn) == []


def test_shadow_rows_never_reach_the_latest_signal_of_a_cell(cell):
    """/predictions, la fiche d'un actif et les fonds lisent le dernier signal réel : une ligne `shadow` plus récente n'y entre pas."""
    from patrick.tracking import history

    conn, champ_tid, chal_tid, _ = cell
    champions.keep_as_shadow(conn, "^TEST", 5, "chal", chal_tid, "champ")
    trackdb.add_predictions(conn, champ_tid, 0, "live", ["2027-01-04 00:00:00"], [None], [3.0], [0.7], p_up=[0.8])
    trackdb.add_predictions(conn, chal_tid, 0, "shadow", ["2027-01-05 00:00:00"], [None], [0.0], [0.9], p_up=[0.1])
    cell_ = history.latest_predictions_by_target_and_horizon(conn, ["^TEST"], [5])[("^TEST", 5)]
    assert (cell_["split"], cell_["trial_id"], cell_["direction"]) == ("live", champ_tid, "UP")
    assert history.latest_predictions_by_target(conn, ["^TEST"])["^TEST"]["split"] == "live"


def test_a_challenger_that_reproduces_the_champion_is_not_kept_as_a_shadow():
    from patrick.pipeline.champion_duel import same_predictions
    a = {"y_pred": np.array([1, 2, 3]), "p_up": np.array([0.4, 0.6, 0.7])}
    assert same_predictions(a, {"y_pred": [1, 2, 3], "p_up": [0.4, 0.6, 0.7]})              # même modèle relancé : rien à apprendre
    assert not same_predictions(a, {"y_pred": [1, 2, 3], "p_up": [0.4, 0.6, 0.71]})
    assert not same_predictions(a, {"y_pred": [1, 2, 2], "p_up": [0.4, 0.6, 0.7]})
    assert not same_predictions(a, None) and not same_predictions({"y_pred": [1]}, {"y_pred": [1, 2]})
    assert same_predictions({"y_pred": [1], "p_up": None}, {"y_pred": [1], "p_up": None})


# --- Promotion automatique d'une ombre nettement meilleure (décision du 2026-12-11, ADR 0038) ------------------------------------------

def _ahead(conn, champ_tid, chal_tid, shadow_p_up=0.8):
    """L'ombre a raison à chaque appel, le champion annonce toujours « hausse » : verdict `shadow_ahead`."""
    n = 5 * champions.SHADOW_MIN_INDEPENDENT
    days = [str(d) for d in np.arange(np.datetime64("2027-01-04"), np.datetime64("2027-01-04") + np.timedelta64(n, "D"))]
    real = (np.random.default_rng(0).random(n) < 0.5).astype(int)
    trackdb.add_predictions(conn, chal_tid, 0, "shadow", [f"{d} 00:00:00" for d in days], real.astype(float),
                            np.where(real == 1, 2.0, 1.0), [0.6] * n,
                            p_up=list(np.where(real == 1, shadow_p_up, 1 - shadow_p_up)))
    _calls(conn, champ_tid, "live", days, list(real), 0.6)


def _symbol_config(conn, run_id):
    with conn:
        conn.execute("UPDATE run SET config_json = ? WHERE run_id = ?", (json.dumps({"objective": {"target_symbol": "^TEST"}}), run_id))


def test_a_shadow_clearly_ahead_in_live_use_takes_the_title_and_gets_its_drift_reference_back(cell):
    conn, champ_tid, chal_tid, _ = cell
    _symbol_config(conn, "chal")
    champions.keep_as_shadow(conn, "^TEST", 5, "chal", chal_tid, "champ")
    champions.stash_shadow_drift_reference(conn, "chal", [("a", '{"edges": [9, 9]}', "2027-01-01")])
    trackdb.save_drift_reference(conn, "^TEST", 5, "a", {"edges": [0, 1]})          # celle du champion, remise après le duel
    _ahead(conn, champ_tid, chal_tid)

    (promoted,) = champions.promote_ahead_shadows(conn)

    assert (promoted["run_id"], promoted["replaced"]) == ("chal", "champ")
    cur = champions.current(conn, "^TEST", 5)
    assert (cur["run_id"], cur["reason"]) == ("chal", "shadow_ahead_live")
    assert champions.list_shadows(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM run WHERE run_id = 'champ'").fetchone()[0] == 0        # élagué comme après un duel
    archived = {a["run_id"]: a for a in champions.list_archive(conn)}
    duel = json.loads(archived["champ"]["duel_json"])
    assert archived["champ"]["role"] == "replaced_champion" and duel["rule"] == champions.RULE_SHADOW_LIVE
    assert duel["shadow_record"]["verdict"] == "shadow_ahead"
    assert trackdb.get_drift_references(conn, "^TEST", 5) == [("a", '{"edges": [9, 9]}', "2027-01-01")]


def test_a_shadow_ahead_on_calls_but_with_worse_probabilities_is_not_promoted(cell):
    conn, champ_tid, chal_tid, _ = cell
    champions.keep_as_shadow(conn, "^TEST", 5, "chal", chal_tid, "champ")
    _ahead(conn, champ_tid, chal_tid, shadow_p_up=0.05)                     # bons appels, P(hausse) à l'envers : Brier bien pire
    assert champions.shadow_record(conn, "^TEST", 5)["verdict"] == "shadow_ahead"
    assert champions.promote_ahead_shadows(conn) == []
    assert champions.current(conn, "^TEST", 5)["run_id"] == "champ"


def test_a_shadow_too_early_to_judge_is_not_promoted(cell):
    conn, champ_tid, chal_tid, _ = cell
    champions.keep_as_shadow(conn, "^TEST", 5, "chal", chal_tid, "champ")
    days = [str(d) for d in np.arange(np.datetime64("2027-01-04"), np.datetime64("2027-01-04") + np.timedelta64(20, "D"))]
    _calls(conn, chal_tid, "shadow", days, [1] * 20, 0.7)
    _calls(conn, champ_tid, "live", days, [0] * 20, 0.6)
    assert champions.promote_ahead_shadows(conn) == []
    assert [s["run_id"] for s in champions.list_shadows(conn)] == ["chal"]


def test_the_machine_setting_turns_the_promotion_off(cell):
    from patrick.core import settings

    conn, champ_tid, chal_tid, _ = cell
    champions.keep_as_shadow(conn, "^TEST", 5, "chal", chal_tid, "champ")
    _ahead(conn, champ_tid, chal_tid)
    settings.save({champions.KEY_SHADOW_AUTO_PROMOTE: False})
    assert champions.promote_ahead_shadows(conn) == []
    assert champions.current(conn, "^TEST", 5)["run_id"] == "champ"


def test_a_shadow_without_a_kept_reference_leaves_its_cell_without_one(cell):
    """Jamais la référence de l'ancien champion pour le nouveau modèle : la cellule n'en a plus jusqu'à son prochain run."""
    conn, champ_tid, chal_tid, _ = cell
    _symbol_config(conn, "chal")
    champions.keep_as_shadow(conn, "^TEST", 5, "chal", chal_tid, "champ")
    trackdb.save_drift_reference(conn, "^TEST", 5, "a", {"edges": [0, 1]})
    _ahead(conn, champ_tid, chal_tid)
    assert len(champions.promote_ahead_shadows(conn)) == 1
    assert trackdb.get_drift_references(conn, "^TEST", 5) == []


# -- 18/12/2026 : rattrapage des champions entraînés avant une correction d'alignement ---------------------------------------------------

def _fx_cell(conn, tmp_path, champ_rule: int, shadow_rule: int):
    """EURUSD=X h5 : un champion explicite entraîné sous la règle des séances `champ_rule`, une relance battue de peu gardée en ombre."""
    def cfg(rule):
        return json.dumps({"objective": {"target_symbol": "EURUSD=X", "session_rule": rule}})
    _run(conn, "champ", target="EURUSD=X", started="-3 days")
    champ_tid = _best(conn, tmp_path, "champ")
    _run(conn, "chal", target="EURUSD=X", started="-1 day")
    chal_tid = _best(conn, tmp_path, "chal", algo="LightGBM")
    with conn:
        conn.execute("UPDATE run SET config_json = ? WHERE run_id = 'champ'", (cfg(champ_rule),))
        conn.execute("UPDATE run SET config_json = ? WHERE run_id = 'chal'", (cfg(shadow_rule),))
    champions.promote(conn, "EURUSD=X", 5, "champ", champ_tid, reason="won_duel")
    champions.keep_as_shadow(conn, "EURUSD=X", 5, "chal", chal_tid, "champ")
    return champ_tid, chal_tid


def test_an_aligned_shadow_replaces_a_champion_trained_before_the_fix(conn, tmp_path):
    _fx_cell(conn, tmp_path, champ_rule=1, shadow_rule=2)

    (done,) = champions.replace_legacy_champions(conn)

    assert (done["run_id"], done["replaced"]) == ("chal", "champ") and "alignement" in done["reason"]
    cur = champions.current(conn, "EURUSD=X", 5)
    assert (cur["run_id"], cur["reason"]) == ("chal", "replaced_legacy_champion")
    assert champions.list_shadows(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM run WHERE run_id = 'champ'").fetchone()[0] == 0
    (archived,) = champions.list_archive(conn)
    assert archived["role"] == "replaced_champion" and json.loads(archived["duel_json"])["rule"] == champions.RULE_LEGACY_SHADOW


def test_a_shadow_under_the_same_old_rule_does_not_replace_it(conn, tmp_path):
    _fx_cell(conn, tmp_path, champ_rule=1, shadow_rule=1)
    assert champions.replace_legacy_champions(conn) == []
    assert champions.current(conn, "EURUSD=X", 5)["run_id"] == "champ"


def test_an_aligned_champion_keeps_its_title_and_its_shadow(conn, tmp_path):
    _fx_cell(conn, tmp_path, champ_rule=2, shadow_rule=2)
    assert champions.replace_legacy_champions(conn) == []
    assert [s["run_id"] for s in champions.list_shadows(conn)] == ["chal"]


def test_the_catch_up_does_not_depend_on_the_live_promotion_setting(conn, tmp_path):
    from patrick.core import settings

    _fx_cell(conn, tmp_path, champ_rule=1, shadow_rule=2)
    settings.save({champions.KEY_SHADOW_AUTO_PROMOTE: False})
    assert len(champions.replace_legacy_champions(conn)) == 1
