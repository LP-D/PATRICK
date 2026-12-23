"""Lot L : rapprochement d'un relevé (IM29), plus-values par année (IM31), échéancier (IM32), écart de rendement (QT39), duration (QT40).
Comptes, titres et cours inventés ; chaque chiffre se refait à la main."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.wealth import bonds, gains, ledger, performance, reconcile, schedule


def _mv(i=None, **kw):
    out = ledger.normalize_movement(kw)
    out["movement_id"] = i
    return out


# ------------------------------------------------------------------ IM29

def test_reconciliation_sorts_missing_extra_duplicated_and_differing_movements():
    buy = {"kind": "buy", "symbol": "FIC.PA", "quantity": 2, "price": 50}
    held = [
        _mv(1, ts="2025-03-03", **buy),                                             # identique
        _mv(2, ts="2025-03-03", **buy),                                             # saisi deux fois
        _mv(3, ts="2025-03-12", kind="deposit", amount=300),                        # 2 jours d'écart
        _mv(4, ts="2025-03-20", kind="buy", symbol="AUT.PA", quantity=5, price=10), # quantité différente
        _mv(5, ts="2025-03-22", kind="dividend", symbol="FIC.PA", amount=7),        # absent du relevé
        _mv(6, ts="2024-12-31", kind="deposit", amount=999),                        # hors de la période du relevé
    ]
    statement = [_mv(ts="2025-03-03", **buy), _mv(ts="2025-03-10", kind="deposit", amount=300),
                 _mv(ts="2025-03-20", kind="buy", symbol="AUT.PA", quantity=6, price=10),
                 _mv(ts="2025-03-28", kind="fee", amount=4)]
    r = reconcile.reconcile(statement, held)
    assert (r["start"], r["end"], r["matched"]) == ("2025-03-03", "2025-03-28", 1)
    assert [(g["ledger"]["movement_id"], g["days"]) for g in r["date_gaps"]] == [(3, 2)]
    assert [(g["ledger"]["movement_id"], g["fields"]) for g in r["gaps"]] == [(4, ["quantity", "amount"])]
    assert [m["movement_id"] for m in r["duplicates"]] == [2]
    assert [m["movement_id"] for m in r["extra"]] == [5]
    assert [m["kind"] for m in r["missing"]] == ["fee"]


def test_reconciliation_of_an_identical_statement_is_clean_and_an_empty_one_says_nothing():
    held = [_mv(1, ts="2025-03-03", kind="deposit", amount=300)]
    r = reconcile.reconcile([_mv(ts="2025-03-03", kind="deposit", amount=300)], held)
    assert r["matched"] == 1 and not any(r[k] for k in ("date_gaps", "gaps", "missing", "extra", "duplicates"))
    assert reconcile.reconcile([], held) is None


def test_the_same_amount_under_another_symbol_is_a_gap_not_two_errors():
    r = reconcile.reconcile([_mv(ts="2025-03-03", kind="dividend", symbol="FIC.PA", amount=7)],
                            [_mv(1, ts="2025-03-03", kind="dividend", symbol="AUT.PA", amount=7)])
    assert r["gaps"][0]["fields"] == ["symbol"] and not r["missing"] and not r["extra"]


# ------------------------------------------------------------------ IM31

def test_gains_are_split_by_year_and_wrapper():
    days = pd.bdate_range("2023-01-02", "2025-03-31")
    px = pd.Series(np.where(days < "2024-01-01", 110.0, 130.0), index=days)
    pea = [_mv(1, ts="2023-01-02", kind="deposit", amount=2000),
           _mv(2, ts="2023-01-02", kind="buy", symbol="FIC.PA", quantity=10, price=100),
           _mv(3, ts="2024-06-03", kind="sell", symbol="FIC.PA", quantity=4, price=130, fees=2),
           _mv(4, ts="2024-07-01", kind="dividend", symbol="FIC.PA", amount=6)]
    cto = [_mv(5, ts="2024-01-02", kind="deposit", amount=500), _mv(6, ts="2025-01-02", kind="interest", amount=9)]
    rows = gains.by_year([({"kind": "PEA"}, pea), ({"kind": "CTO"}, cto)], lambda s: px, today="2025-03-31")
    by = {(r["year"], r["kind"]): r for r in rows}
    assert by[2023, "PEA"]["latent"] == pytest.approx(100) and by[2023, "PEA"]["realized"] == 0
    assert by[2024, "PEA"]["realized"] == pytest.approx(4 * 130 - 2 - 400)
    assert by[2024, "PEA"]["income"] == 6 and by[2024, "PEA"]["latent"] == pytest.approx(6 * 30)
    assert by[2025, "CTO"]["income"] == 9 and by[2025, "PEA"]["partial"] is True
    assert rows[0]["year"] == 2025 and (2023, "CTO") not in by                # le plus récent d'abord, rien avant l'ouverture


def test_a_position_closed_long_ago_keeps_its_realised_gain():
    mvs = [_mv(1, ts="2023-01-02", kind="buy", symbol="FIC.PA", quantity=1, price=100),
           _mv(2, ts="2023-02-02", kind="sell", symbol="FIC.PA", quantity=1, price=90)]
    rows = gains.by_year([({"kind": "CTO"}, mvs)], lambda s: None, today="2024-02-01")
    assert [(r["year"], r["realized"], r["latent"]) for r in rows] == [(2024, 0.0, 0.0), (2023, -10.0, 0.0)]


# ------------------------------------------------------------------ IM32

def test_schedule_lists_coupons_redemption_and_term_deposit():
    mvs = [_mv(1, ts="2024-06-10", kind="buy", symbol="OBL", quantity=1000, price=0.95, rate=0.03, maturity="2026-05-25"),
           _mv(2, ts="2025-01-06", kind="term_deposit", amount=2000, rate=0.02, maturity="2026-01-06")]
    events = schedule.upcoming([({"name": "C1"}, mvs)], today="2025-06-01")
    assert [(e["date"], e["kind"], round(e["amount"], 2), e["certain"]) for e in events] == [
        ("2026-01-06", "term_deposit", 2040.0, True), ("2026-05-25", "coupon", 30.0, True), ("2026-05-25", "redemption", 1000.0, True)]


def test_past_dividends_are_offered_as_an_estimate_on_the_quantity_still_held():
    mvs = [_mv(1, ts="2024-01-02", kind="buy", symbol="FIC.PA", quantity=10, price=10),
           _mv(2, ts="2025-05-05", kind="dividend", symbol="FIC.PA", amount=20),
           _mv(3, ts="2025-05-20", kind="sell", symbol="FIC.PA", quantity=5, price=10),
           _mv(4, ts="2024-05-05", kind="dividend", symbol="FIC.PA", amount=99),     # plus de douze mois : ignoré
           _mv(5, ts="2025-07-01", kind="dividend", symbol="FIC.PA", amount=3)]      # déjà saisi, à venir
    events = schedule.upcoming([({"name": "C1"}, mvs)], today="2025-06-01")
    assert [(e["date"], e["kind"], e["amount"], e["certain"]) for e in events] == [
        ("2025-07-01", "recorded", 3.0, True), ("2026-05-05", "dividend", 10.0, False)]


def test_a_bond_without_a_known_coupon_only_shows_its_redemption():
    mvs = [_mv(1, ts="2024-06-10", kind="buy", symbol="OBL", quantity=1000, price=0.95, maturity="2025-12-01")]
    assert [e["kind"] for e in schedule.upcoming([({"name": "C"}, mvs)], today="2025-06-01")] == ["redemption"]


# ------------------------------------------------------------------ QT39

def test_the_gap_between_both_returns_is_explained_by_the_largest_contribution():
    days = pd.bdate_range("2024-01-01", periods=200)
    px = pd.Series(np.r_[np.linspace(100, 150, 100), np.linspace(150, 120, 100)], index=days)
    d1 = days[100]
    mvs = [_mv(1, ts=days[0], kind="deposit", amount=1000), _mv(2, ts=days[0], kind="buy", symbol="F", quantity=10, price=100),
           _mv(3, ts=d1, kind="deposit", amount=9000), _mv(4, ts=d1, kind="buy", symbol="F", quantity=60, price=150)]
    p = performance.performance_summary(mvs, lambda s: px, end=days[-1])
    g = p["return_gap"]
    assert g["twr"] == pytest.approx(0.20) and g["money_weighted"] == p["xirr_period"]
    assert g["gap"] == pytest.approx(g["money_weighted"] - g["twr"]) and g["gap"] < -0.2
    assert g["flow_date"] == d1.date().isoformat() and g["flow_amount"] == 9000
    assert g["before"] == pytest.approx(0.5) and g["after"] == pytest.approx(-0.2)


def test_without_a_later_flow_there_is_no_contribution_to_blame():
    days = pd.bdate_range("2024-01-01", periods=30)
    mvs = [_mv(1, ts=days[0], kind="deposit", amount=1000)]
    g = performance.performance_summary(mvs, lambda s: None, end=days[-1])["return_gap"]
    assert g["flow_date"] is None and g["gap"] == pytest.approx(0, abs=1e-9)


# ------------------------------------------------------------------ QT40

def test_duration_and_convexity_match_a_small_move_of_the_yield():
    rate, mat, day, y, h = 0.03, "2033-05-25", "2025-09-10", 0.035, 1e-4
    m = bonds.risk_measures(rate, mat, day, y)
    p0, up, dn = (bonds.dirty_price(rate, mat, day, y + d) for d in (0.0, h, -h))
    assert m["modified"] == pytest.approx(-(up - dn) / (2 * h) / p0, rel=1e-6)
    assert m["convexity"] == pytest.approx((up - 2 * p0 + dn) / h ** 2 / p0, rel=1e-4)
    assert m["macaulay"] == pytest.approx(m["modified"] * (1 + y))


def test_aggregate_rate_exposure_weights_by_value_and_says_what_it_covers():
    def row(value, **kw):
        return {"symbol": "O", "value": value, "is_bond": True, "is_term_deposit": False, "rate": 0.03, "maturity": "2033-05-25", "ytm": 0.035, **kw}
    one = bonds.risk_measures(0.03, "2033-05-25", "2025-09-10", 0.035)
    short = bonds.risk_measures(0.01, "2027-05-25", "2025-09-10", 0.02)
    rows = [row(3000), row(1000, rate=0.01, maturity="2027-05-25", ytm=0.02), row(500, ytm=None),
            row(2000, is_bond=False, is_term_deposit=True), row(3500, is_bond=False)]
    e = bonds.rate_exposure(rows, 10_000, "2025-09-10")
    assert e["duration"] == pytest.approx(0.75 * one["modified"] + 0.25 * short["modified"])
    assert e["convexity"] == pytest.approx(0.75 * one["convexity"] + 0.25 * short["convexity"])
    assert e["bond_value"] == 4000 and e["unknown_value"] == 500 and e["term_deposit_value"] == 2000
    assert e["share"] == pytest.approx(0.4) and e["wealth_duration"] == pytest.approx(0.4 * e["duration"])
    exact = 3000 * (bonds.dirty_price(0.03, "2033-05-25", "2025-09-10", 0.045) / bonds.dirty_price(0.03, "2033-05-25", "2025-09-10", 0.035) - 1)
    assert bonds.rate_exposure(rows[:1], 3000, "2025-09-10")["up"] == pytest.approx(exact, rel=0.01)
    assert bonds.rate_exposure(rows[3:], 10_000, "2025-09-10") is None


def test_the_last_quote_lookup_gives_what_the_full_scan_gave():
    """OP35 : la recherche par dichotomie remplace le filtrage de tout l'historique, même résultat, dates hors séance comprises."""
    days = pd.bdate_range("2024-01-01", periods=30)
    ordered = pd.Series(np.arange(30.0) + 10, index=days)
    for series in (ordered, ordered.sample(frac=1, random_state=1), ordered.iloc[:0]):
        for day in pd.date_range("2023-12-28", "2024-02-20"):
            kept = series[series.index <= day]
            assert performance._price_at(series, day) == (float(kept.iloc[-1]) if len(kept) else None)
            if len(series):
                quotes = performance.DailyQuotes(series)
                sorted_kept = kept.sort_index()
                assert quotes.last(day, None) == (float(sorted_kept.iloc[-1]) if len(kept) else None)
                assert quotes.last(day, "2024-02-05") == (float(sorted_kept.iloc[-1]) if len(kept) and sorted_kept.index[-1] >= pd.Timestamp("2024-02-05") else None)
