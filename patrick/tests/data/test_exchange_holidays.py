"""Jours fériés, demi-séances (AM18) et pauses de midi (AM19) dans les horaires de cotation, d'après les calendriers officiels des places."""
from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from patrick.data import exchange_holidays as eh
from patrick.data import session_calendar as sc
from patrick.data import trading_hours as th


def at(zone: str, stamp: str) -> datetime:
    return datetime.fromisoformat(stamp).replace(tzinfo=ZoneInfo(zone))


NY = "America/New_York"


@pytest.mark.parametrize(("key", "zone", "stamp", "expected"), [
    ("us", NY, "2026-12-24T12:59", th.REGULAR),
    ("us", NY, "2026-12-24T13:00", th.EXTENDED),            # après-clôture jusqu'à 17 h les jours écourtés
    ("us", NY, "2026-12-24T17:30", th.CLOSED),
    ("us", NY, "2026-12-24T22:00", th.CLOSED),              # la nuit appartient au 25, férié
    ("us", NY, "2026-12-25T11:00", th.CLOSED),
    ("us", NY, "2026-12-25T05:00", th.CLOSED),
    ("us", NY, "2027-07-05T22:00", th.EXTENDED),            # le soir d'un férié, la nuit appartient au lendemain ouvré
    ("us_index", NY, "2026-12-24T14:00", th.CLOSED),
    ("vix", NY, "2026-12-24T13:10", th.REGULAR),
    ("pa", "Europe/Paris", "2027-03-29T11:00", th.CLOSED),  # lundi de Pâques
    ("de", "Europe/Berlin", "2027-12-24T11:00", th.CLOSED),
    ("l", "Europe/London", "2027-12-24T13:00", th.CLOSED),
    ("t", "Asia/Tokyo", "2026-12-31T10:00", th.CLOSED), ("t", "Asia/Tokyo", "2027-01-04T10:00", th.REGULAR),
    ("ss", "Asia/Shanghai", "2026-10-07T10:00", th.CLOSED), ("sz", "Asia/Shanghai", "2026-10-08T10:00", th.REGULAR),
    ("tw", "Asia/Taipei", "2027-02-02T10:00", th.CLOSED), ("sw", "Europe/Zurich", "2027-05-17T11:00", th.CLOSED),
    ("to", "America/Toronto", "2027-12-24T13:30", th.CLOSED), ("ax", "Australia/Sydney", "2026-12-24T14:00", th.REGULAR),
    ("pa", "Europe/Paris", "2026-12-24T14:00", th.REGULAR), ("pa", "Europe/Paris", "2026-12-31T14:05", th.CLOSED),
    ("ls", "Europe/Lisbon", "2026-12-24T13:00", th.REGULAR), ("ls", "Europe/Lisbon", "2026-12-24T13:05", th.CLOSED),
    ("mi", "Europe/Rome", "2026-12-24T11:00", th.CLOSED), ("ol", "Europe/Oslo", "2026-12-31T11:00", th.CLOSED),
    ("ir", "Europe/Dublin", "2026-12-28T11:00", th.CLOSED), ("ir", "Europe/Dublin", "2027-12-24T12:35", th.CLOSED),
    ("mc", "Europe/Madrid", "2027-12-31T13:59", th.REGULAR), ("mc", "Europe/Madrid", "2027-12-31T14:00", th.CLOSED),
    ("hk", "Asia/Hong_Kong", "2026-12-24T14:00", th.CLOSED), ("tw", "Asia/Taipei", "2026-12-25T10:00", th.CLOSED),
    ("ss", "Asia/Shanghai", "2027-02-05T10:00", th.CLOSED), ("sz", "Asia/Shanghai", "2027-02-15T10:00", th.REGULAR),
    ("mx", "America/Mexico_City", "2027-11-15T10:00", th.CLOSED),
    ("ax", "Australia/Sydney", "2026-12-24T14:30", th.CLOSED), ("sa", "America/Sao_Paulo", "2026-12-31T12:00", th.CLOSED),
])
def test_the_session_follows_the_official_calendar(key, zone, stamp, expected):
    assert th.session_state(key, at(zone, stamp)) == expected


@pytest.mark.parametrize(("key", "zone", "inside", "back"), [
    ("t", "Asia/Tokyo", "2026-12-23T12:00", "2026-12-23T12:30"), ("hk", "Asia/Hong_Kong", "2026-12-23T12:30", "2026-12-23T13:00"),
    ("ss", "Asia/Shanghai", "2026-12-23T12:15", "2026-12-23T13:00"), ("sz", "Asia/Shanghai", "2026-12-23T12:15", "2026-12-23T13:00"),
    ("si", "Asia/Singapore", "2026-12-23T12:30", "2026-12-23T13:00"), ("kl", "Asia/Kuala_Lumpur", "2026-12-23T13:30", "2026-12-23T14:30"),
])
def test_asian_exchanges_stop_at_noon(key, zone, inside, back):
    assert th.session_state(key, at(zone, inside)) == th.CLOSED
    assert th.session_state(key, at(zone, back)) == th.REGULAR


def test_the_daily_bar_is_final_earlier_on_a_half_day_only():
    assert th.regular_close_utc("us", date(2026, 12, 24)) == datetime(2026, 12, 24, 18, 0, tzinfo=UTC)
    assert th.regular_close_utc("us", date(2026, 12, 23)) == datetime(2026, 12, 23, 21, 0, tzinfo=UTC)
    assert not sc.bar_is_final("equities_us", date(2026, 12, 24), at(NY, "2026-12-24T13:14"), "AAPL")
    assert sc.bar_is_final("equities_us", date(2026, 12, 24), at(NY, "2026-12-24T13:15"), "AAPL")


def test_the_lunch_break_never_moves_the_close():
    assert th.regular_close_utc("t", date(2026, 12, 23)) == datetime(2026, 12, 23, 6, 30, tzinfo=UTC)


def test_the_alignment_of_the_variables_did_not_move():
    assert sc.CLOSE_UTC_HOUR == {"crypto": 24.0, "fx": 22.0, "futures": 21.0, "equities_us": 20.0, "volatility_index": 20.0,
                                 "equities_americas_other": 21.0, "equities_europe": 16.5, "equities_asia_pacific": 8.0, "macro": 24.0, "other": 24.0}


def test_a_year_without_an_official_list_keeps_the_usual_hours():
    assert eh.special_day("us", date(2029, 12, 25)) is None and not eh.covers("us", 2029)
    assert th.session_state("us", at(NY, "2029-12-25T11:00")) == th.REGULAR


def test_every_listed_day_is_a_weekday_of_a_covered_year():
    for calendar in eh.CALENDARS:
        for day in (*calendar.closed, *calendar.half):
            assert day.weekday() < 5 and day.year in calendar.years, (calendar.name, day)
        assert not set(calendar.closed) & set(calendar.half)


def test_the_next_special_days_are_listed_in_order():
    days = eh.upcoming(date(2026, 12, 23), days=30)
    assert [d["date"] for d in days] == sorted(d["date"] for d in days)
    us = [d for d in days if d["venue"] == "us"]
    assert [(d["date"], d["kind"]) for d in us] == [("2026-12-24", "half"), ("2026-12-25", "closed"), ("2027-01-01", "closed"), ("2027-01-18", "closed")]
    assert us[0]["close"] == "13:00"
