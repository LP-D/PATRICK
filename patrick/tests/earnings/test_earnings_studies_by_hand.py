"""Études de résultats sur des cas calculés à la main : stratégies, intervalles, nouvelles et analystes, volatilité et liquidité.
`test_earnings_pipeline.py` vérifie seulement que chaque carte se calcule ; ici on vérifie les chiffres."""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from patrick.earnings.config import EarningsConfig
from patrick.earnings.studies import news_analysts as news
from patrick.earnings.studies import probabilistic, strategies, vol_liq

DAYS = pd.bdate_range("2026-01-05", periods=6)
PX = pd.DataFrame({"Open": [100, 102, 110, 99, 100, 105.0], "Close": [100, 104, 108, 100, 102, 103.0]}, index=DAYS)


def _ctx(df: pd.DataFrame, **kw):
    return SimpleNamespace(df=df, cfg=EarningsConfig(), **kw)


def _cells(result: dict) -> dict:
    """{libellé: ligne} du premier tableau d'une carte."""
    rows = next(b for b in result["blocks"] if b["type"] == "table")["rows"]
    return {r[0]: r[1:] for r in rows}


# ----------------------------------------------------------------------------------------------------------- stratégies
def test_a_trade_enters_at_the_open_and_pays_costs_and_gap():
    t = strategies.make_trade(PX, DAYS[1], 1, 2, 1.0, cost_bps=10, slip_gap=0.5)        # entrée 110, sortie 100, clôture d'avant 104
    assert (t.entry, t.exit) == (DAYS[2], DAYS[3]) and t.gross == pytest.approx(100 / 110 - 1)
    assert t.net == pytest.approx(t.gross - 0.002 - 0.5 * (110 / 104 - 1))
    short = strategies.make_trade(PX, DAYS[1], 1, 2, -1.0, cost_bps=10, slip_gap=0.5)
    assert short.gross == pytest.approx(-t.gross) and short.net < short.gross           # les frais se paient dans les deux sens


def test_a_trade_outside_the_prices_does_not_exist():
    def trade(day, a, b):
        return strategies.make_trade(PX, day, a, b, 1.0, 0, 0)
    assert trade(pd.Timestamp("2026-01-04"), 1, 2) is None                              # jour non coté
    assert trade(DAYS[4], 1, 2) is None and trade(DAYS[0], 0, 1) is None                # après la fin, sans clôture d'avant
    assert trade(DAYS[2], 2, 1) is None                                                 # sortie avant l'entrée


def _trade(day: str, net: float) -> strategies.Trade:
    d = pd.Timestamp(day)
    return strategies.Trade("A", d, d + pd.Timedelta(days=1), net, net, d)


def test_trades_of_one_week_count_as_one_observation():
    s = strategies.stats_of([_trade("2026-01-05", 0.04), _trade("2026-01-07", 0.02), _trade("2026-01-13", -0.05), _trade("2026-01-20", 0.01)], 1)
    assert (s["n"], s["n_cohorts"], s["hit"]) == (4, 3, 0.75) and s["mean"] == pytest.approx(0.005)
    np.testing.assert_allclose(s["equity"], [0.03, -0.02, -0.01])
    assert s["max_dd"] == pytest.approx(-0.05) and s["total"] == pytest.approx(-0.01)
    assert strategies.stats_of([], 1) == {"n": 0}


def test_the_configuration_is_chosen_without_the_holdout():
    days = pd.date_range("2024-01-01", periods=24, freq="7D")
    wiggle = [0.01, -0.01]
    good = [_trade(str(d.date()), (0.02 if i < 12 else -0.05) + wiggle[i % 2]) for i, d in enumerate(days)]
    late = [_trade(str(d.date()), (-0.02 if i < 12 else 0.05) + wiggle[i % 2]) for i, d in enumerate(days)]
    res = strategies.evaluate_grid({"bon avant": good, "bon après": late}, days[12], 2)
    assert res["chosen"] == "bon avant"                                                 # même si le holdout lui donne tort
    assert res["rows"][0][2]["mean"] == pytest.approx(-0.05)


# ------------------------------------------------------------------------------------------------------- probabilités
def test_pinball_loss_by_hand():
    y, q = np.array([1.0, 3.0]), np.array([2.0, 2.0])
    assert probabilistic._pinball(y, q, 0.9) == pytest.approx((0.1 + 0.9) / 2)          # dépasser coûte 9 fois plus à 90 %
    assert probabilistic._pinball(y, q, 0.5) == pytest.approx(0.5)


# ------------------------------------------------------------------------------------------------- nouvelles et analystes
def _news(*rows) -> pd.DataFrame:
    return pd.DataFrame([{"symbol": s, "known_at": pd.Timestamp(t, tz="UTC"), "score": x, "novelty": nov} for s, t, x, nov in rows])


def test_only_news_known_before_the_announcement_day_are_read():
    feed = _news(("A", "2026-03-10 00:00", 0.9, 0.9), ("A", "2026-03-09 23:59", 0.2, 0.5), ("A", "2026-03-03 00:00", 0.4, 0.1),
                 ("A", "2026-03-02 23:59", -1.0, 0.9), ("B", "2026-03-08 12:00", -1.0, 0.9))
    f = news.event_news_features(feed, "A", pd.Timestamp("2026-03-10"), pd.Timestamp("2026-03-01", tz="UTC"))
    assert f["n_art"] == 2 and f["sent_mean"] == pytest.approx(0.3) and f["novel_share"] == pytest.approx(0.5)
    assert np.isnan(f["attention_z"]) and np.isnan(f["sent_surprise"])                  # aucune fenêtre de référence couverte


def test_attention_and_surprise_compare_to_the_past_windows():
    day = pd.Timestamp("2026-03-10")
    rows = [("A", day - pd.Timedelta(days=7 * k + 1), 0.1 * k, 0.0) for k in (1, 2, 3, 4)]
    rows += [("A", day - pd.Timedelta(days=8, hours=1), 0.1, 0.0)]                      # fenêtre 1 : deux articles, les autres un seul
    rows += [("A", day - pd.Timedelta(days=i), 0.5, 0.0) for i in (1, 2, 3)]
    f = news.event_news_features(_news(*rows), "A", day, pd.Timestamp(day, tz="UTC") - pd.Timedelta(days=35))
    assert f["n_art"] == 3 and f["attention_z"] == pytest.approx((3 - 1.25) / 0.5)      # effectifs passés 2, 1, 1, 1
    assert f["sent_surprise"] == pytest.approx(0.5 - 0.25)


@pytest.mark.parametrize(("grade", "score"), [("Strong Buy", 1), ("Outperform", 1), ("Underperform", -1), ("Strong Sell", -1), ("Hold", 0), ("Neutral", 0)])
def test_analyst_grades(grade, score):
    assert news._grade_score(grade) == score


def test_an_unknown_grade_has_no_score():
    assert np.isnan(news._grade_score("")) and np.isnan(news._grade_score(np.nan))


def test_the_beat_rate_by_hand():
    df = pd.DataFrame({"symbol": ["A"] * 6 + ["B"] * 6, "sector": "Energy", "surprise_pct": [2.0] * 9 + [-4.0] * 3, "day0": pd.bdate_range("2026-01-05", periods=12)})
    res = news.f_analyst_bias(_ctx(df.assign(beat=(df["surprise_pct"] > 0).astype(float))), {})
    items = {i["label"]: i["value"] for i in res["blocks"][0]["items"]}
    assert items["Taux de dépassement"] == pytest.approx(0.75) and items["Surprise médiane"] == pytest.approx(0.02)
    assert res["pvalues"]["f.bias.beat_rate"] == pytest.approx(2 * (220 + 66 + 12 + 1) / 4096)      # binomiale : 9 sur 12 ou plus, deux côtés
    rows = {r[0]: r for r in res["blocks"][1]["rows"]}
    assert rows["A"][2] == 1.0 and rows["B"][2] == 0.5 and 0.5 <= rows["B"][3] <= rows["A"][3] <= 1.0


# ------------------------------------------------------------------------------------------------- volatilité, liquidité
def test_wilcoxon_needs_six_non_zero_values():
    assert np.isnan(vol_liq._wilcoxon([1, 2, 3, 4, 5, 0, np.nan]))
    assert vol_liq._wilcoxon([1, 2, 3, 4, 5, 6]) == pytest.approx(2 / 64)               # tous du même signe


def test_illiquidity_is_read_relative_to_its_usual_level():
    df = pd.DataFrame({"am_ev": [2.0, 4.0] * 4, "am_pre": [1.0, 2.0] * 4, "am_est": [1.0, 2.0] * 4, "day0": pd.bdate_range("2026-01-05", periods=8)})
    res = vol_liq.c_amihud(_ctx(df), {})
    cells = _cells(res)
    assert cells["Réaction (jours J0 et J+1)"][:3] == [8, 2.0, 2.0] and cells["Avant [−5, −1]"][:3] == [8, 1.0, 1.0]
    assert res["pvalues"] == {"c.amihud.event": pytest.approx(2 / 2 ** 8)}              # avant : aucun écart, donc aucun test
    assert vol_liq.c_amihud(_ctx(df.assign(am_est=0.0)), {})["status"] == "insufficient"


def test_straddle_returns_by_hand(monkeypatch):
    implied, realized = np.tile([0.10, 0.10], 10), np.tile([0.15, 0.05], 10)
    pairs = pd.DataFrame({"implied": implied, "realized": realized, "day0": pd.bdate_range("2025-01-06", periods=20, freq="W-MON")})
    monkeypatch.setattr(vol_liq, "_matched_option_pairs", lambda ctx: pairs)
    cells = _cells(vol_liq.b_straddle_backtest(_ctx(pairs), {"cost_pct": 5.0}))
    assert cells["Long straddle"][:3] == [20, pytest.approx(-0.05), 0.5]                # +50 % puis -50 %, moins 5 % de coût
    assert cells["Short straddle"][:3] == [20, pytest.approx(-0.05), 0.5]
