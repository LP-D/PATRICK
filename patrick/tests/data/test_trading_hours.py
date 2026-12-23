"""Horaires de cotation datés (`data/trading_hours.py`) : séance principale, séances étendues, séance de nuit américaine (23/5)
depuis le 06/12/2026, changement d'horaire de Tokyo, heure d'été, et ce que `session_calendar` en tire."""
from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from patrick.data import session_calendar as sc
from patrick.data import trading_hours as th

NY = ZoneInfo("America/New_York")


def ny(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp).replace(tzinfo=NY)


def utc(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp).replace(tzinfo=UTC)


@pytest.mark.parametrize("now, expected", [
    # Avant le 23/5 : pré-ouverture 4 h - 9 h 30 et après-clôture 16 h - 20 h, rien la nuit.
    ("2026-11-30T03:00", th.CLOSED),
    ("2026-11-30T05:00", th.EXTENDED),
    ("2026-11-30T10:00", th.REGULAR),
    ("2026-11-30T17:00", th.EXTENDED),
    ("2026-11-30T22:00", th.CLOSED),
    ("2026-11-29T21:30", th.CLOSED),           # dimanche soir avant le lancement
    # 23/5 : du dimanche 21 h au vendredi 20 h, pause de 20 h à 21 h.
    ("2026-12-06T20:30", th.CLOSED),           # dimanche avant 21 h
    ("2026-12-06T21:30", th.EXTENDED),         # premier soir de la séance de nuit
    ("2026-12-07T02:00", th.EXTENDED),         # la nuit continue jusqu'à 4 h
    ("2026-12-07T10:00", th.REGULAR),
    ("2026-12-07T20:30", th.CLOSED),           # pause quotidienne
    ("2026-12-07T23:00", th.EXTENDED),
    ("2026-12-11T19:59", th.EXTENDED),         # vendredi, dernière minute de la semaine
    ("2026-12-11T21:30", th.CLOSED),           # vendredi soir : pas de séance de nuit (le samedi n'est pas un jour ouvré)
    ("2026-12-12T12:00", th.CLOSED),           # samedi
    ("2026-12-13T21:30", th.EXTENDED),         # dimanche soir suivant
])
def test_us_stocks_follow_the_23_5_schedule_from_6_december_2026(now, expected):
    assert th.session_state("us", ny(now)) == expected


def test_us_indices_are_only_computed_during_the_regular_session():
    assert th.schedule_key("^GSPC", "equities_us") == "us_index"
    assert th.session_state("us_index", ny("2026-12-07T23:00")) == th.CLOSED
    assert th.session_state("us_index", ny("2026-12-07T10:00")) == th.REGULAR


@pytest.mark.parametrize("symbol, asset_class, key", [
    ("AAPL", "equities_us", "us"),
    ("^VIX", "volatility_index", "vix"),
    ("AIR.PA", "equities_europe", "pa"),
    ("7203.T", "equities_asia_pacific", "t"),
    ("RELIANCE.NS", "equities_asia_pacific", "ns"),
    ("^N225", "equities_asia_pacific", "t"),
    ("XYZ.ZZ", "equities_europe", "equities_europe"),   # suffixe inconnu : fenêtre de la classe
    (None, "equities_europe", "equities_europe"),
    ("BTC-USD", "crypto", None),
    ("EURUSD=X", "fx", None),
    ("GC=F", "futures", None),
    ("DGS10", "macro", None),
])
def test_schedule_key_prefers_the_venue_of_the_symbol(symbol, asset_class, key):
    assert th.schedule_key(symbol, asset_class) == key


def test_tokyo_close_moved_from_15_00_to_15_30_on_5_november_2024():
    assert th.schedule_on("t", date(2024, 11, 4)).close.strftime("%H:%M") == "15:00"
    assert th.schedule_on("t", date(2024, 11, 5)).close.strftime("%H:%M") == "15:30"
    assert th.regular_close_utc("t", date(2024, 11, 5)) == utc("2024-11-05T06:30")


def test_regular_close_follows_daylight_saving_time():
    assert th.regular_close_utc("us", date(2026, 10, 14)) == utc("2026-10-14T20:00")     # EDT
    assert th.regular_close_utc("us", date(2026, 12, 9)) == utc("2026-12-09T21:00")      # EST
    assert th.regular_close_utc("pa", date(2026, 7, 1)) == utc("2026-07-01T15:30")       # CEST
    assert th.regular_close_utc("pa", date(2026, 12, 9)) == utc("2026-12-09T16:30")      # CET


def test_the_known_changes_are_dated_and_ordered():
    days = [day for day, _, _ in th.CHANGES]
    assert days == sorted(days)
    assert date(2026, 12, 6) in [day for day, venue, _ in th.CHANGES if venue == "us"]


# --- session_calendar : état du marché ---------------------------------------------------------------------------------

def test_market_state_says_extended_during_the_us_overnight_session():
    monday_night = ny("2026-12-07T23:00")
    assert sc.market_state("equities_us", monday_night, "AAPL") == sc.EXTENDED
    assert sc.market_is_open("equities_us", monday_night, "AAPL") is False       # pas la séance principale
    assert sc.market_state("equities_us", monday_night, "^GSPC") == sc.CLOSED      # l'indice n'est pas calculé la nuit
    assert sc.market_state("crypto", monday_night) == sc.REGULAR
    assert sc.market_state("macro", monday_night) is None


def test_a_holiday_closes_the_regular_and_after_hours_sessions_but_not_the_following_night():
    # Jeudi 26/11/2026 (Thanksgiving) : actualisation à 11 h sans barre du jour.
    refreshed = ny("2026-11-26T11:00")
    assert sc.market_state_now("equities_us", ny("2026-11-26T12:00"), date(2026, 11, 25), refreshed, "AAPL") == sc.CLOSED
    assert sc.market_state_now("equities_us", ny("2026-11-26T17:00"), date(2026, 11, 25), refreshed, "AAPL") == sc.CLOSED
    # Pré-ouverture : rien ne permet encore de conclure, l'horaire fait foi.
    assert sc.market_state_now("equities_us", ny("2026-12-08T05:00"), date(2026, 12, 7), ny("2026-12-08T04:30"),
                               "AAPL") == sc.EXTENDED
    # Le soir d'un jour sans barre, la séance de nuit appartient au lendemain : elle n'est pas fermée pour autant.
    assert sc.market_state_now("equities_us", ny("2026-12-08T22:00"), date(2026, 12, 7), ny("2026-12-08T21:30"),
                               "AAPL") == sc.EXTENDED
    assert sc.market_open_now("equities_us", ny("2026-12-08T22:00"), date(2026, 12, 7), ny("2026-12-08T21:30"),
                              "AAPL") is False
