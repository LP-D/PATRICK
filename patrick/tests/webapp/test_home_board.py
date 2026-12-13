"""Tuiles de tête de la Synthèse (refonte v5) : courbe hebdomadaire et carte des signaux du jour (`webapp/home_board.py`)."""
from __future__ import annotations

import re

import pytest

from patrick.webapp import home_board


def _opinion(target: str, score: float, horizons: list[int], asset_class: str = "indices") -> dict:
    return {"target": target, "score": score, "horizons": horizons, "n_horizons": len(horizons), "asset_class": asset_class,
            "direction": "UP" if score >= 0.5 else "DOWN"}


def _sides(box: str) -> dict[str, float]:
    return {k: float(v) for k, v in re.findall(r"(left|top|width|height):([\d.]+)%", box)}


def test_weekly_series_skips_weeks_without_a_judged_prediction_and_keeps_the_best_naive_strategy():
    board = {"by_week": [
        {"key": "2026-11-02", "n": 40, "rate": 0.55, "ci_low": 0.40, "ci_high": 0.69, "up_rate": 0.60},
        {"key": "2026-11-09", "n": 0, "rate": None, "ci_low": None, "ci_high": None, "up_rate": None},
        {"key": "2026-11-16", "n": 30, "rate": 0.45, "ci_low": 0.29, "ci_high": 0.62, "up_rate": 0.30}]}
    series = home_board.weekly_series(board)
    assert series["weeks"] == ["2026-11-02", "2026-11-16"]
    assert series["naive"] == [0.60, 0.70]                 # « toujours hausse », puis « toujours baisse »
    assert home_board.weekly_series({}) == {"weeks": [], "n": [], "rate": [], "low": [], "high": [], "naive": []}


def test_only_corrected_discoveries_count_as_proven():
    rows = [{"target": "^VIX", "horizon": "5", "significant": True}, {"target": "AAPL", "horizon": 1, "significant": False}]
    assert home_board.proven_pairs(rows) == {("^VIX", 5)}


def test_a_strong_opinion_without_a_proven_signal_is_never_marked_as_proven():
    board = home_board.signal_map([_opinion("AAPL", 0.95, [1, 5], "actions"), _opinion("^VIX", 0.52, [5])], {("^VIX", 5)})
    tiles = {c["target"]: c for g in board["groups"] for c in g["tiles"]}
    assert tiles["^VIX"]["proven"] and not tiles["AAPL"]["proven"]
    assert (board["n_shown"], board["n_total"], board["n_proven"]) == (2, 2, 1)


def test_a_signal_proven_on_another_horizon_does_not_color_the_tile():
    board = home_board.signal_map([_opinion("^VIX", 0.80, [1, 10])], {("^VIX", 5)})
    assert board["n_proven"] == 0


def test_proven_targets_survive_the_tile_limit():
    crowd = [_opinion(f"T{i:02d}", 0.99, [1]) for i in range(10)]
    board = home_board.signal_map([*crowd, _opinion("^VIX", 0.51, [5])], {("^VIX", 5)}, max_tiles=4)
    shown = {c["target"] for g in board["groups"] for c in g["tiles"]}
    assert "^VIX" in shown and len(shown) == 4
    assert (board["n_shown"], board["n_total"]) == (4, 11)


def test_the_map_fills_its_frame_and_area_follows_the_number_of_horizons():
    rows = [_opinion("A", 0.7, [1, 5, 10]), _opinion("B", 0.6, [1]), _opinion("C", 0.4, [1, 5], "crypto")]
    board = home_board.signal_map(rows, set())
    area = {g["key"]: _sides(g["box"])["width"] * _sides(g["box"])["height"] for g in board["groups"]}
    assert sum(area.values()) == pytest.approx(10_000, rel=0.01)
    assert area["indices"] / area["crypto"] == pytest.approx(4 / 2, rel=0.02)
    for group in board["groups"]:
        for tile in group["tiles"]:
            s = _sides(tile["box"])
            assert s["left"] + s["width"] <= 100.1 and s["top"] + s["height"] <= 100.1


def test_an_empty_day_draws_no_map():
    assert home_board.signal_map([], set()) == {"groups": [], "n_shown": 0, "n_total": 0, "n_proven": 0}
