"""A24 (200 idées, 2026-12-08) : à talent égal, la règle du duel remplace le champion une fois sur deux ; la tolérance du Brier n'y change
presque rien ; un DeLong décisif ramène les faux remplacements près de son seuil."""
from __future__ import annotations

from patrick.validation.duel_noise import false_replacement_rate


def test_equal_talent_wins_about_half_of_the_duels_and_the_brier_tolerance_barely_matters():
    r = false_replacement_rate(250, n_sims=400, seed=1)
    assert 0.40 <= r["rate"] <= 0.60
    assert r["brier_blocks"] < 0.03
    strict = false_replacement_rate(250, tolerance=0.0, n_sims=400, seed=1)
    assert strict["rate"] <= r["rate"]


def test_a_decisive_delong_test_keeps_false_replacements_near_its_level():
    r = false_replacement_rate(250, n_sims=300, seed=2, delong_alpha=0.05)
    assert r["rate"] <= 0.10
