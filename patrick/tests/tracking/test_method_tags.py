"""C34 / D47 (200 idées) : un run aux règles d'une autre époque le dit, et les tableaux qui mélangent des méthodes le signalent."""
from __future__ import annotations

from patrick.config import defaults as D
from patrick.config.schema import RunConfig
from patrick.tracking import method_tags as mt

FRESH = {"validation": {"method_version": D.CURRENT_METHOD_VERSION, "sign_first_classes": True, "drop_stale_returns": True,
                        "holdout_boundary_purge": True,
                        "metric_digits": None},
         "selection": {"one_se_rule": True, "criterion": "AUC_dir"}, "features": {"vol_models": ["egarch", "kalman_mm"]}}


def test_a_fresh_run_has_no_tag_and_an_old_stored_run_lists_every_older_rule():
    assert mt.tags(FRESH) == []
    old = {"validation": {}, "selection": {}, "features": {"vol_models": ["egarch", "kalman"]}}     # champs absents : règles d'alors
    assert mt.tags(old) == ["method_version", "one_se_rule", "criterion", "sign_first_classes", "drop_stale_returns",
                            "holdout_boundary_purge", "kalman", "metric_digits"]


def test_stored_reading_matches_the_config_loader():
    """Un champ absent prend la valeur que `RunConfig.from_stored_json` lui donne à la reprise (la règle d'alors)."""
    loaded = RunConfig.from_stored_json('{"objective": {"target_symbol": "^GSPC"}}')
    sig = mt.signature({"objective": {"target_symbol": "^GSPC"}})
    assert sig["one_se_rule"] is loaded.selection.one_se_rule is False
    assert sig["criterion"] == loaded.selection.criterion == "F1_dir"
    assert sig["method_version"] == loaded.validation.method_version
    assert sig["metric_digits"] == loaded.validation.metric_digits == 4


def test_value_runs_are_not_flagged_for_their_own_criterion():
    value = {**FRESH, "selection": {"one_se_rule": True, "criterion": "IC"}}
    assert mt.tags(value) == []


def test_mixed_tables_name_the_rules_that_differ():
    resumed = {**FRESH, "selection": {"one_se_rule": False, "criterion": "AUC_dir"}}
    assert mt.mismatched([FRESH, resumed]) == ["one_se_rule"]
    assert mt.mismatched([FRESH, dict(FRESH)]) == [] and mt.mismatched([FRESH]) == []
