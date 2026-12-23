"""QT47 : vitesse d'absorption d'une nouvelle, mesurée sur l'agitation en trop."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.text import absorption as ab

DAYS = pd.bdate_range("2026-09-01", periods=60)


def _market(symbol_seed, half_life_min=None, start="09:30", n=78):
    """(cours en 5 minutes à New York, dépêches à 11 h UTC-locale) ; une dépêche tous les trois jours, après laquelle l'agitation bondit puis décroît."""
    rng = np.random.default_rng(symbol_seed)
    idx, vol, events = [], [], []
    for d, day in enumerate(DAYS):
        t = pd.date_range(f"{day.date()} {start}", periods=n, freq="5min", tz="America/New_York")
        v = np.full(n, 1e-3)
        if d >= 12 and d % 3 == 0:
            pos = 20 + int(rng.integers(0, 15))
            events.append(t[pos].tz_convert("UTC") + pd.Timedelta(minutes=1))
            if half_life_min:
                k = np.arange(n - pos) * 5 / half_life_min
                v[pos:] *= 1 + 6 * 0.5 ** k
        idx.append(t)
        vol.append(v)
    index = idx[0].append(idx[1:])
    r = rng.normal(0, 1, len(index)) * np.concatenate(vol)
    return pd.Series(100 * np.exp(np.cumsum(r)), index=index), events


def _world(half_life_min, n_symbols=14):
    closes, rows = {}, []
    for s in range(n_symbols):
        closes[f"S{s}"], ev = _market(s, half_life_min)
        rows += [{"symbol": f"S{s}", "published_at": t, "known_at": t + pd.Timedelta(minutes=30)} for t in ev]
    return pd.DataFrame(rows), closes


def test_the_planted_half_life_is_recovered():
    res = ab.measure(*_world(20.0))
    assert res["status"] == "ok" and res["n"] > 200
    assert 12 < res["half_life_min"] < 28 and res["half_life_ci"][0] < res["half_life_min"] < res["half_life_ci"][1]
    assert abs(res["excess_before"]) < 0.1 < res["excess_after"]


def test_a_random_price_gets_no_half_life():
    """En signant par le mouvement final, le hasard donnerait une demi-vie au milieu de la fenêtre."""
    res = ab.measure(*_world(None))
    assert res["status"] == "insufficient" and res["half_life_min"] is None and abs(res["excess_after"]) < 0.1


def test_a_story_told_after_the_move_gets_no_half_life():
    """L'agitation a commencé une heure avant l'heure imprimée : ce n'est pas la dépêche que l'on mesurerait."""
    ev, closes = _world(90.0)
    late = ev.assign(published_at=ev["published_at"] + pd.Timedelta(minutes=60), known_at=ev["known_at"] + pd.Timedelta(minutes=60))
    res = ab.measure(late, closes)
    assert res["excess_after_ci"][0] > 0 and res["status"] == "insufficient" and res["half_life_min"] is None


def test_following_the_move_of_a_random_price_loses_the_costs():
    res = ab.measure(*_world(None))
    assert res["n_tradable"] > 200 and res["net_after_seen"] == pytest.approx(-2 * ab.COST_BPS / 1e4, abs=8e-4)


def test_the_normal_level_ignores_the_future():
    close, _ = _market(3)
    cut = close.index[40 * 78]
    changed = close.copy()
    changed[changed.index >= cut] *= np.exp(np.random.default_rng(1).normal(0, .05, int((changed.index >= cut).sum())))
    a, b = ab._bars(close), ab._bars(changed)
    pd.testing.assert_frame_equal(a[a.index < cut], b[b.index < cut])


def test_closed_market_overlaps_and_missing_prices_are_counted():
    ev, closes = _world(None, 1)
    first = ev.iloc[0]
    more = pd.DataFrame([{"symbol": "S0", "published_at": first.published_at + pd.Timedelta(minutes=20), "known_at": first.known_at},
                         {"symbol": "S0", "published_at": first.published_at + pd.Timedelta(hours=9), "known_at": first.known_at},
                         {"symbol": "ZZ", "published_at": first.published_at, "known_at": first.known_at}])
    kept, _, left = ab.event_paths(pd.concat([ev, more], ignore_index=True), closes)
    assert len(kept) == len(ev) and left == {"no_price": 1, "market_closed": 1, "overlap": 1}


def test_half_life_is_interpolated_inside_a_bar():
    assert ab.half_life(np.array([4.0, 0.0, 0.0])) == pytest.approx(2.5)
    assert ab.half_life(np.array([1.0, 1.0, 1.0, 1.0])) == pytest.approx(10.0)
