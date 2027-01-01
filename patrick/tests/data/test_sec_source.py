"""Comptes datés de la SEC (`data/sources/sec_source.py`) et leur lecture à une date (`analysis/fundamentals_asof.py`) ; aucun réseau."""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from patrick.analysis import fundamentals_asof as asof
from patrick.data.sources import sec_source


def _row(end, val, filed, start=None, form="10-K"):
    return {"end": end, "val": val, "filed": filed, "form": form, **({"start": start} if start else {})}


def _payload(**tags):
    return {"facts": {"us-gaap": {t: {"units": {"USD": rows}} for t, rows in tags.items()}}}


class _Web:
    def __init__(self, payload, tickers="AAA, AAA-B"):
        self.payload, self.tickers, self.urls = payload, tickers, []

    def get(self, url, params=None, timeout=60):
        self.urls.append(url)
        body = {"hits": {"hits": [{"_id": "9", "_source": {"tickers": "AAAX"}}, {"_id": "42", "_source": {"tickers": self.tickers}}]}} if "search" in url else self.payload
        return type("R", (), {"status_code": 200, "json": lambda self: body, "raise_for_status": lambda self: None})()


INCOME = [_row("2023-12-31", 100, "2024-02-10", "2023-01-01"), _row("2023-12-31", 100, "2025-02-10", "2023-01-01"), _row("2023-12-31", 80, "2025-06-01", "2023-01-01")]


def test_only_new_values_are_kept_with_their_filing_date():
    df = sec_source.parse(_payload(NetIncomeLoss=INCOME))
    assert df[["value", "filed"]].to_numpy().tolist() == [[100.0, "2024-02-10"], [80.0, "2025-06-01"]]


def test_the_exact_symbol_is_looked_up_once_then_read_from_disk():
    web = _Web(_payload(NetIncomeLoss=INCOME))
    assert len(sec_source.company_facts("AAA", session=web)) == 2
    assert web.urls[-1].endswith("CIK0000000042.json")
    sec_source.company_facts("AAA", session=web)
    assert len(web.urls) == 2
    assert sec_source.company_facts("ZZZ", refresh=False, session=web) is None and len(web.urls) == 2
    assert sec_source.company_facts("ZZZ", session=web) is None                                  # inconnu de la SEC


def test_an_unknown_company_is_looked_up_again_after_a_few_days(monkeypatch):
    """DN1 : l'absence était gardée dix ans, une entrée en Bourse n'était donc jamais vue. Un numéro trouvé, lui, ne change pas."""
    web = _Web(_payload(NetIncomeLoss=INCOME), tickers="AAA")
    assert sec_source.cik_of("NEW", web) is None and sec_source.cik_of("NEW", web) is None and len(web.urls) == 1
    monkeypatch.setattr(sec_source, "UNKNOWN_DAYS", -1)
    web.tickers = "AAA, NEW"
    assert sec_source.cik_of("NEW", web) == 42 and sec_source.cik_of("NEW", web) == 42 and len(web.urls) == 2


def test_accounts_in_another_currency_are_named_not_read_as_dollars():
    """DN16 : une société qui publie en euros ou en normes IFRS rendait un tableau vide, sans dire pourquoi."""
    euros = {"facts": {"us-gaap": {"NetIncomeLoss": {"units": {"EUR": INCOME}}, "Assets": {"units": {"EUR": INCOME}}}}}
    ifrs = {"facts": {"ifrs-full": {"ProfitLoss": {"units": {"DKK": INCOME}}, "Assets": {"units": {"DKK": INCOME, "USD": INCOME}},
                                    "DilutedEarningsLossPerShare": {"units": {"CHF/shares": INCOME}}}}}
    assert sec_source.parse(euros).empty and sec_source.unread_currencies(euros) == ["EUR"]
    assert sec_source.unread_currencies(ifrs) == ["DKK", "USD (IFRS)"]
    both = _payload(NetIncomeLoss=INCOME)
    both["facts"]["us-gaap"]["NetIncomeLoss"]["units"]["CAD"] = INCOME
    assert sec_source.unread_currencies(both) == [] and sec_source.unread_currencies({}) == []           # les dollars suffisent

    df = sec_source.company_facts("AAA", session=_Web(euros))
    assert df.attrs["unread"] == ["EUR"] and sec_source.company_facts("AAA", refresh=False).attrs["unread"] == ["EUR"]


def test_an_outage_serves_the_last_copy(monkeypatch):
    sec_source.company_facts("AAA", session=_Web(_payload(NetIncomeLoss=INCOME)))
    monkeypatch.setattr(sec_source, "FRESH_DAYS", -1)

    class Down:
        @staticmethod
        def get(url, params=None, timeout=60):
            raise sec_source.requests.HTTPError("en panne")
    assert len(sec_source.company_facts("AAA", session=Down)) == 2


def _company(scale=1.0, fix=None):
    """Exercices civils ; ventes 1000, 1200, puis cumuls de mars : 300 en 2024 et 400 en 2025."""
    flows = {"Revenues": (1000, 1200, 300, 400), "NetIncomeLoss": (100, 150, 30, 50), "NetCashProvidedByUsedInOperatingActivities": (120, 160, 40, 60),
             "PaymentsToAcquirePropertyPlantAndEquipment": (20, 30, 5, 10)}
    tags = {t: [_row("2023-12-31", a * scale, "2024-02-10", "2023-01-01"), _row("2024-03-31", c * scale, "2024-05-02", "2024-01-01", "10-Q"),
                _row("2024-12-31", b * scale, "2025-02-10", "2024-01-01"), _row("2025-03-31", d * scale, "2025-05-02", "2025-01-01", "10-Q")]
            for t, (a, b, c, d) in flows.items()}
    tags["Assets"] = [_row("2023-12-31", 900, "2024-02-10"), _row("2024-12-31", 1000, "2025-02-10"), _row("2025-03-31", 1100, "2025-05-02", form="10-Q")]
    tags["StockholdersEquity"] = [_row("2024-12-31", 400, "2025-02-10"), _row("2025-03-31", 440, "2025-05-02", form="10-Q")]
    if fix:
        tags["NetIncomeLoss"].append(_row("2024-12-31", fix, "2025-09-01", "2024-01-01"))
    return sec_source.parse(_payload(**tags))


def test_a_figure_is_known_the_day_after_its_filing_and_the_twelve_months_roll():
    facts = _company()
    assert asof.snapshot(facts, "2024-02-10") is None
    assert asof.snapshot(facts, "2025-02-10")["end"] == "2023-12-31"                       # mars 2024 sans mars 2023 : pas de douze mois
    year = asof.snapshot(facts, "2025-02-11")
    assert (year["end"], year["revenue"], year["growth"]) == ("2024-12-31", 1200, pytest.approx(0.2))
    now = asof.snapshot(facts, "2025-05-03")
    assert (now["end"], now["revenue"], now["net_income"]) == ("2025-03-31", 1200 + 400 - 300, 150 + 50 - 30)
    assert now["cash_margin"] == pytest.approx((180 - 35) / 1300) and now["accruals"] == pytest.approx((170 - 180) / 1100)
    assert now["roe"] == pytest.approx(170 / 440) and now["liabilities_share"] == pytest.approx(0.6) and now["operating_margin"] is None


def test_a_later_correction_never_changes_the_past():
    before, after = _company(), _company(fix=90)
    for day in ("2025-02-11", "2025-05-03", "2025-09-01"):
        assert asof.snapshot(before, day) == asof.snapshot(after, day)
    assert asof.snapshot(after, "2025-09-02")["net_income"] == 90 + 50 - 30
    assert asof.corrections(after) == [{"end": "2024-12-31", "first": 150.0, "filed": "2025-02-10", "last": 90.0, "changed": "2025-09-01"}]
    assert asof.corrections(before) == []


def test_old_accounts_are_not_presented_as_current():
    assert asof.snapshot(_company(), "2027-01-01") is None


def test_the_replay_compares_the_kept_companies_with_the_others():
    days = pd.date_range("2012-01-01", "2020-12-31")
    facts, prices = {}, {}
    for i in range(12):
        good = i < 6
        rows = {"Revenues": [], "NetIncomeLoss": [], "Assets": []}
        for y in range(2011, 2020):
            rows["Revenues"].append(_row(f"{y}-12-31", 100, f"{y + 1}-02-10", f"{y}-01-01"))
            rows["NetIncomeLoss"].append(_row(f"{y}-12-31", 20 if good else 5, f"{y + 1}-02-10", f"{y}-01-01"))
            rows["Assets"].append(_row(f"{y}-12-31", 100, f"{y + 1}-02-10"))
        facts[f"S{i}"] = sec_source.parse(_payload(**rows))
        prices[f"S{i}"] = pd.Series(np.exp(np.arange(len(days)) / 365 * np.log(1.10 if good else 1.04)), index=days)
    read = asof.observations(facts, prices, {}, dt.date(2020, 12, 31))
    seen = asof.replay(read, [("net_margin", "min", 0.10)])
    assert [y["day"][:4] for y in seen["years"]] == [str(y) for y in range(2012, 2020)] and seen["years"][0]["n_kept"] == 6
    assert seen["mean_gap"] == pytest.approx(0.06, abs=1e-3) and seen["ci95"][0] == pytest.approx(0.06, abs=2e-3)
    assert asof.replay(read, [("roe", "min", 0.1)])["years"] == []         # ratio inconnu : personne ne passe

    # DN14 : quatre jours de départ, chacun avec son intervalle
    assert [s["start"] for s in seen["starts"]] == ["03-31", "06-30", "09-30", "12-31"]
    assert all(s["mean_gap"] == pytest.approx(0.06, abs=1e-3) and s["ci95"] and s["n"] >= 7 for s in seen["starts"])
    # DN13 : dividendes compris si la moitié au moins les a, et jamais mélangés avec des cours nus
    assert (seen["basis"], seen["n_without_dividends"]) == ("price", 0)
    paying = {s: pd.Series(p.to_numpy() * np.exp(np.arange(len(days)) / 365 * (0.05 if int(s[1:]) < 6 else 0.0)), index=days) for s, p in prices.items()}
    total = asof.replay(asof.observations(facts, prices, paying, dt.date(2020, 12, 31)), [("net_margin", "min", 0.10)])
    assert total["basis"] == "total" and total["mean_gap"] == pytest.approx(1.10 * np.exp(0.05) - 1.04, abs=2e-3)
    del paying["S11"]
    partial = asof.replay(asof.observations(facts, prices, paying, dt.date(2020, 12, 31)), [("net_margin", "min", 0.10)])
    assert partial["basis"] == "total" and partial["years"][0]["n_rest"] == 5 and partial["n_without_dividends"] > 0


def test_several_days_read_once_give_the_same_accounts_as_one_by_one():
    facts = _company(fix=90)
    days = [f"{y}-{m:02d}-11" for y in (2024, 2025, 2026) for m in range(1, 13)]
    assert asof.snapshots(facts, days) == {d: asof.snapshot(facts, d) for d in days}
