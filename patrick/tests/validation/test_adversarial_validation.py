"""QT38 : validation adverse, comparée aux fenêtres passées."""
from __future__ import annotations

import numpy as np

from patrick.validation.drift import adversarial_validation


def _noise(seed, n=1000, d=4):
    return np.random.default_rng(seed).normal(size=(n, d))


def test_no_change_raises_no_alarm_and_a_shift_is_found_with_its_variable():
    quiet = [adversarial_validation(_noise(s), 40, ["a", "b", "c", "d"]) for s in range(4)]
    assert sum(r["shifted"] for r in quiet) <= 1 and all(0.3 < r["usual_auc"] < 0.7 for r in quiet)
    X = _noise(9)
    X[-40:, 2] += 2.0
    got = adversarial_validation(X, 40, ["a", "b", "c", "d"])
    assert got["shifted"] and got["auc"] > 0.8 and got["top"][0]["feature"] == "c"


def test_a_change_seen_only_in_the_combination_is_found():
    X = _noise(3)
    X[-40:, 1] = X[-40:, 0] + 0.05 * X[-40:, 1]                     # mêmes lois une à une, corrélation neuve
    got = adversarial_validation(X, 40)
    assert got["auc"] > got["usual_auc"] + 0.1


def test_a_trending_variable_is_not_called_a_shift():
    """Toute période d'une marche aléatoire est reconnaissable : l'AUC brute est haute, la comparaison au passé ne s'y trompe pas."""
    got = adversarial_validation(np.cumsum(_noise(5), axis=0), 40)
    assert got["usual_auc"] > 0.6 and not got["shifted"]


def test_a_short_history_gives_no_verdict():
    assert adversarial_validation(_noise(0, 400), 40) is None
    assert adversarial_validation(_noise(0, 1000), 10) is None
