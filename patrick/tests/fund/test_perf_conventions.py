"""Conventions communes des mesures de performance (`core/perf.py`, AM2/CO4/CO5 du 25/11)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.analysis import stats_core
from patrick.core import perf
from patrick.simulate import metrics


def _returns(freq: str, n: int = 500, seed: int = 0) -> pd.Series:
    rng = np.random.default_rng(seed)
    return pd.Series(rng.normal(0.0004, 0.01, n), index=pd.date_range("2020-01-01", periods=n, freq=freq))


def test_sortino_uses_the_downside_deviation_over_every_session():
    """CO4 : l'ancien calcul prenait l'écart-type des seules séances négatives, autour de leur propre moyenne."""
    r = _returns("B")
    dd = np.sqrt(np.mean(np.minimum(r.to_numpy(), 0) ** 2))
    assert metrics.sortino_ratio(r) == pytest.approx(r.mean() / dd * np.sqrt(252))
    assert metrics.sortino_ratio(r) == pytest.approx(stats_core.sortino(r.to_numpy()))
    old = r.mean() / r[r < 0].std(ddof=1) * np.sqrt(252)
    assert old > metrics.sortino_ratio(r)                      # l'ancien ratio était surévalué


def test_a_series_with_weekends_is_annualised_on_365_days_and_a_business_day_one_on_252():
    assert perf.periods_per_year(_returns("D").index) == 365
    assert perf.periods_per_year(_returns("B").index) == 252
    assert perf.periods_per_year(None) == 252
    crypto = _returns("D")
    assert metrics.sharpe_ratio(crypto) == pytest.approx(crypto.mean() / crypto.std(ddof=1) * np.sqrt(365))
    assert metrics.sharpe_ratio(crypto, periods=252) == pytest.approx(crypto.mean() / crypto.std(ddof=1) * np.sqrt(252))


def test_sortino_without_any_loss_is_undefined():
    r = pd.Series([0.01] * 30, index=pd.date_range("2020-01-01", periods=30, freq="B"))
    assert np.isnan(metrics.sortino_ratio(r))


# --- CO1 du 25/12 : une courbe `(1 + r).cumprod()` commence APRÈS le premier rendement -------------------------------------

LOSS_FIRST = pd.Series([-0.10, 0.02, 0.03], index=pd.bdate_range("2026-01-05", periods=3))


def test_a_loss_on_the_first_day_counts_in_the_drawdown_and_the_annual_return():
    summary = metrics.performance_summary((1 + LOSS_FIRST).cumprod(), LOSS_FIRST, LOSS_FIRST * 0 + 1)
    assert summary["max_drawdown"] == pytest.approx(-0.10)
    assert summary["cagr"] < 0                                      # +5 % en deux jours, avant : la perte de 10 % n'y était pas


def test_the_rl_summary_counts_the_first_day_too():
    from patrick.rl import metrics as rl_metrics
    out = rl_metrics.summarize(LOSS_FIRST.to_numpy(), np.ones(3), np.zeros(3), LOSS_FIRST.index)
    assert out["max_drawdown"] == pytest.approx(-0.10) and out["cagr"] < 0 and out["total_return"] < 0
    ruined = rl_metrics.summarize(np.array([-1.2, 0.1, 0.1]), np.ones(3), np.zeros(3), LOSS_FIRST.index)
    assert ruined["cagr"] == -1.0 and ruined["max_drawdown"] == -1.0


def test_a_curve_that_starts_at_the_capital_is_read_as_before():
    """La valeur d'un fonds part du capital, et la première ligne d'une simulation est le jour du signal (rendement nul) : rien ne change."""
    r = pd.concat([pd.Series([0.0], index=[pd.Timestamp("2026-01-02")]), LOSS_FIRST])
    nav = 1000 * (1 + r).cumprod()
    assert metrics.max_drawdown(nav)[0] == pytest.approx(-0.10)
    summary = metrics.performance_summary((1 + r).cumprod(), r, r)
    assert summary["cagr"] == pytest.approx(metrics.cagr(nav)) and summary["max_drawdown"] == pytest.approx(-0.10)


def test_a_strategy_study_counts_the_entry_costs_of_the_first_day():
    from patrick.strategylab import metrics as study
    equity = 990.0 * (1 + LOSS_FIRST * 0).cumprod()                 # 1 % de frais d'entrée, puis plus rien
    ret = pd.Series([-0.01, 0.0, 0.0], index=LOSS_FIRST.index)
    out = study.core(ret, equity, start=1000.0)
    assert out["max_dd"] == pytest.approx(-0.01) and out["total_return"] == pytest.approx(-0.01) and out["cagr"] < 0
    assert study.periodic(equity, 1000.0)["monthly"] == {"2026": [pytest.approx(-0.01), *[None] * 11]}


# --- PR3 et PR4 du 25/12 : une seule source --------------------------------------------------------------------------------

def test_up_classes_and_trading_days_have_one_definition():
    """Les paquets de ce lot ne réécrivent ni le couple de classes « hausse » ni les 252 séances."""
    import re
    from pathlib import Path

    from patrick.core import direction_classes
    from patrick.models import calibration
    from patrick.simulate import engine
    assert calibration.UP_CLASSES is direction_classes.UP_CLASSES is engine._UP_CLASSES
    assert [direction_classes.is_up(c) for c in (0, 1, 2.0, 3)] == [False, False, True, True]
    root = Path(perf.__file__).resolve().parents[1]
    rewritten = re.compile(r"^_?(UP_CLASSES\s*=\s*\(|(TRADING_DAYS\w*|TD|PERIODS)\s*=\s*252)", re.MULTILINE)
    found = [p.relative_to(root).as_posix() for pkg in ("simulate", "validation", "rl", "models", "strategylab", "wealth", "tracking", "live", "fund")
             for p in (root / pkg).rglob("*.py") if rewritten.search(p.read_text(encoding="utf-8"))]
    assert found == []
