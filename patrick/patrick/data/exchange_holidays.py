"""Jours sans séance et demi-séances des places, recopiés des calendriers OFFICIELS (lus le 23/12/2026) : AM18 des 300 idées.

Une année absente de `years` n'est pas couverte : les horaires habituels s'appliquent, comme avant ce fichier (un jour férié y est alors
détecté à l'absence de barre, `session_calendar.market_state_now`). Rien n'est déduit ni complété de mémoire : une demi-séance fausse ferait
passer un cours en séance pour une clôture. Les demi-séances d'Euronext en 2027 (24 et 31 décembre) ne sont listées que pour Dublin : la place ne
publie pas encore l'heure de fin des autres, la barre du jour y attend donc l'heure habituelle. Celles de 2026 finissent avec la négociation au
dernier cours (14 h 05 à Paris), d'après l'annexe de fin d'année.

Sans calendrier au 24/12/2026, faute de page officielle lisible : Séoul, Singapour, Jakarta, Kuala Lumpur, Bombay, Auckland, Buenos Aires, Vienne,
Stockholm, Copenhague, Helsinki ; et São Paulo pour 2027.

À compléter chaque année : ajouter les dates et l'année dans `years`, avec la source."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, time, timedelta


@dataclass(frozen=True)
class ExchangeCalendar:
    name: str
    venues: tuple[str, ...]                     # clés de `trading_hours`
    years: tuple[int, ...]                      # années couvertes
    source: str
    closed: tuple[date, ...]
    half: tuple[date, ...] = ()
    half_close: time | None = None              # fin de la séance principale un jour écourté, heure locale


def _days(*stamps: str) -> tuple[date, ...]:
    return tuple(date.fromisoformat(s) for s in stamps)


_NYSE_CLOSED = _days(
    "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25", "2026-06-19", "2026-07-03", "2026-09-07", "2026-11-26", "2026-12-25",
    "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24",
    "2028-01-17", "2028-02-21", "2028-04-14", "2028-05-29", "2028-06-19", "2028-07-04", "2028-09-04", "2028-11-23", "2028-12-25")
_NYSE_HALF = _days("2026-11-27", "2026-12-24", "2027-11-26", "2028-07-03", "2028-11-24")
_NYSE_URL = "https://www.nyse.com/trade/hours-calendars"
_EURONEXT_URL = "https://www.euronext.com/en/trade/trading-hours-holidays"
_EURONEXT_CLOSED = ("2026-12-25", "2027-01-01", "2027-03-26", "2027-03-29")      # 2026 : à partir de la lecture du 24/12, comme Londres
_EURONEXT_HALF = _days("2026-12-24", "2026-12-31")

CALENDARS: tuple[ExchangeCalendar, ...] = (
    ExchangeCalendar("New York", ("us", "us_index"), (2026, 2027, 2028), _NYSE_URL, _NYSE_CLOSED, _NYSE_HALF, time(13, 0)),
    # Le VIX se calcule un quart d'heure de plus que les actions, comme les options : 13 h 15 un jour écourté.
    ExchangeCalendar("VIX", ("vix",), (2026, 2027, 2028), _NYSE_URL, _NYSE_CLOSED, _NYSE_HALF, time(13, 15)),
    ExchangeCalendar("Euronext", ("pa", "as", "br"), (2026, 2027), _EURONEXT_URL, _days(*_EURONEXT_CLOSED), _EURONEXT_HALF, time(14, 5)),
    ExchangeCalendar("Lisbonne", ("ls",), (2026, 2027), _EURONEXT_URL, _days(*_EURONEXT_CLOSED), _EURONEXT_HALF, time(13, 5)),
    ExchangeCalendar("Milan", ("mi",), (2026, 2027), _EURONEXT_URL, _days("2026-12-24", "2026-12-31", *_EURONEXT_CLOSED)),
    ExchangeCalendar("Dublin", ("ir",), (2026, 2027), _EURONEXT_URL,
                     _days("2026-12-28", "2027-05-03", "2027-12-27", "2027-12-28", *_EURONEXT_CLOSED),
                     (*_EURONEXT_HALF, *_days("2027-12-24", "2027-12-31")), time(12, 35)),
    ExchangeCalendar("Oslo", ("ol",), (2026, 2027), _EURONEXT_URL,
                     _days("2026-12-24", "2026-12-25", "2026-12-31", "2027-01-01", "2027-03-25", "2027-03-26", "2027-03-29", "2027-05-06", "2027-05-17", "2027-12-24", "2027-12-31"),
                     _days("2027-03-24"), time(13, 10)),
    ExchangeCalendar("Francfort", ("de", "f"), (2026, 2027, 2028),
                     "https://www.cashmarket.deutsche-boerse.com/cash-en/trading/trading-calendar-and-trading-hours",
                     _days("2026-01-01", "2026-04-03", "2026-04-06", "2026-05-01", "2026-12-24", "2026-12-25", "2026-12-31",
                           "2027-01-01", "2027-03-26", "2027-03-29", "2027-12-24", "2027-12-31",
                           "2028-04-14", "2028-04-17", "2028-05-01", "2028-12-25", "2028-12-26")),
    # La page de Londres ne montre plus que la fin de 2026 : l'année est couverte à partir de sa lecture, les jours passés sont sans effet.
    ExchangeCalendar("Londres", ("l",), (2026, 2027, 2028), "https://www.londonstockexchange.com/equities-trading/business-days",
                     _days("2026-12-25", "2026-12-28",
                           "2027-01-01", "2027-03-26", "2027-03-29", "2027-05-03", "2027-05-31", "2027-08-30", "2027-12-27",
                           "2028-01-03", "2028-04-14", "2028-04-17", "2028-05-01", "2028-05-29", "2028-08-28", "2028-12-25", "2028-12-26"),
                     _days("2026-12-24", "2026-12-31", "2027-12-24", "2027-12-31", "2028-12-22", "2028-12-29"), time(12, 30)),
    ExchangeCalendar("Madrid", ("mc",), (2026, 2027), "BME, communiqués du 20/11/2025 (2026) et du 25/11/2026 (2027)",
                     _days("2026-01-01", "2026-04-03", "2026-04-06", "2026-05-01", "2026-12-25", "2027-01-01", "2027-03-26", "2027-03-29"),
                     _days("2026-12-24", "2026-12-31", "2027-12-24", "2027-12-31"), time(14, 0)),
    ExchangeCalendar("Hong Kong", ("hk",), (2026, 2027), "HKEX, circulaires CT/077/26 du 01/06/2026 et CT/191/26 du 01/12/2026",
                     _days("2026-12-25", "2027-01-01", "2027-02-08", "2027-02-09", "2027-03-26", "2027-03-29", "2027-04-05", "2027-05-13", "2027-06-09",
                           "2027-07-01", "2027-09-16", "2027-10-01", "2027-10-08", "2027-12-27"),
                     _days("2026-12-24", "2026-12-31", "2027-02-05", "2027-12-24", "2027-12-31"), time(12, 0)),
    # Lus le 24/12/2026. Tokyo, Toronto, Sydney, São Paulo : 2026 couvert à partir de cette lecture, les jours passés sont sans effet.
    # Tokyo ferme les jours fériés nationaux, du 1er au 3 janvier et le 31 décembre (règlement de la place, règle 8).
    ExchangeCalendar("Tokyo", ("t",), (2026, 2027), "https://www8.cao.go.jp/chosei/shukujitsu/gaiyou.html et https://www.jpx.co.jp/english/corporate/about-jpx/calendar/",
                     _days("2026-12-31",
                           "2027-01-01", "2027-01-11", "2027-02-11", "2027-02-23", "2027-03-22", "2027-04-29", "2027-05-03", "2027-05-04", "2027-05-05",
                           "2027-07-19", "2027-08-11", "2027-09-20", "2027-09-23", "2027-10-11", "2027-11-03", "2027-11-23", "2027-12-31")),
    # Les deux places chinoises publient l'année suivante fin décembre (avis du 23/12/2026 pour 2027, identiques).
    ExchangeCalendar("Shanghai et Shenzhen", ("ss", "sz"), (2026, 2027), "https://www.sse.com.cn/disclosure/dealinstruc/closed/",
                     _days("2026-01-01", "2026-01-02", "2026-02-16", "2026-02-17", "2026-02-18", "2026-02-19", "2026-02-20", "2026-02-23", "2026-04-06",
                           "2026-05-01", "2026-05-04", "2026-05-05", "2026-06-19", "2026-09-25", "2026-10-01", "2026-10-02", "2026-10-05", "2026-10-06",
                           "2026-10-07",
                           "2027-01-01", "2027-02-05", "2027-02-08", "2027-02-09", "2027-02-10", "2027-02-11", "2027-02-12", "2027-04-05",
                           "2027-05-03", "2027-05-04", "2027-05-05", "2027-06-09", "2027-09-15", "2027-10-01", "2027-10-04", "2027-10-05", "2027-10-06",
                           "2027-10-07")),
    ExchangeCalendar("Taipei", ("tw",), (2026, 2027), "https://www.twse.com.tw/en/trading/holiday.html",
                     _days("2026-12-25", "2027-01-01", "2027-02-02", "2027-02-03", "2027-02-04", "2027-02-05", "2027-02-08", "2027-02-09", "2027-02-10", "2027-03-01",
                           "2027-04-05", "2027-04-06", "2027-04-30", "2027-06-09", "2027-09-15", "2027-09-28", "2027-10-11", "2027-10-25", "2027-12-24",
                           "2027-12-31")),
    ExchangeCalendar("Zurich", ("sw",), (2026, 2027), "SIX, Trading Guide, calendriers 2026 et 2027 (page 38)",
                     _days("2026-01-01", "2026-01-02", "2026-04-03", "2026-04-06", "2026-05-01", "2026-05-14", "2026-05-25", "2026-12-24", "2026-12-25",
                           "2026-12-31", "2027-01-01", "2027-03-26", "2027-03-29", "2027-05-06", "2027-05-17", "2027-12-24", "2027-12-31")),
    ExchangeCalendar("Toronto", ("to",), (2026, 2027), "https://www.tsx.com/en/trading/calendars-and-trading-hours/calendar",
                     _days("2026-12-25", "2026-12-28",
                           "2027-01-01", "2027-02-15", "2027-03-26", "2027-05-24", "2027-07-01", "2027-08-02", "2027-09-06", "2027-10-11", "2027-12-27",
                           "2027-12-28"),
                     _days("2026-12-24", "2027-12-24"), time(13, 0)),
    ExchangeCalendar("Sydney", ("ax",), (2026, 2027),
                     "https://www.asx.com.au/markets/market-resources/trading-hours-calendar/cash-market-trading-hours/trading-calendar",
                     _days("2026-12-25", "2026-12-28",
                           "2027-01-01", "2027-01-26", "2027-03-26", "2027-03-29", "2027-06-14", "2027-12-27", "2027-12-28"),
                     _days("2026-12-24", "2026-12-31", "2027-12-24", "2027-12-31"), time(14, 10)),
    ExchangeCalendar("São Paulo", ("sa",), (2026,),
                     "https://www.b3.com.br/en_us/solutions/platforms/puma-trading-system/for-members-and-traders/trading-calendar/holidays/",
                     _days("2026-12-24", "2026-12-25", "2026-12-31")),
    ExchangeCalendar("Mexico", ("mx",), (2027,), "https://www.bmv.com.mx/en/bmv-group/holiday-schedule",
                     _days("2027-01-01", "2027-02-01", "2027-03-15", "2027-03-25", "2027-03-26", "2027-09-16", "2027-11-02", "2027-11-15")),
)

_BY_VENUE = {venue: calendar for calendar in CALENDARS for venue in calendar.venues}


def covers(venue: str, year: int) -> bool:
    calendar = _BY_VENUE.get(venue)
    return calendar is not None and year in calendar.years


def last_days(today: date) -> list[dict]:
    """`{place, end, days}` : dernier jour couvert SANS trou à partir de cette année (ou la fin déjà passée) et jours restants, le plus proche d'abord."""
    rows = []
    for c in CALENDARS:
        year = today.year if today.year in c.years else max(y for y in c.years if y < today.year) if min(c.years) < today.year else None
        if c.name == "VIX" or year is None:                          # le VIX suit New York
            continue
        while year + 1 in c.years:
            year += 1
        rows.append({"place": c.name, "end": date(year, 12, 31).isoformat(), "days": (date(year, 12, 31) - today).days})
    return sorted(rows, key=lambda r: (r["end"], r["place"]))


def special_day(venue: str, day: date) -> str | None:
    """`closed` (aucune séance), `half` (séance écourtée) ou None (séance ordinaire, ou place ou année non couverte)."""
    calendar = _BY_VENUE.get(venue)
    if calendar is None:
        return None
    return "closed" if day in calendar.closed else "half" if day in calendar.half else None


def half_close(venue: str, day: date) -> time | None:
    return _BY_VENUE[venue].half_close if special_day(venue, day) == "half" else None


def upcoming(today: date, days: int = 45) -> list[dict]:
    """Les jours particuliers des `days` prochains jours, une ligne par calendrier et par date."""
    end = today + timedelta(days=days)
    rows = [{"date": day.isoformat(), "place": c.name, "venue": c.venues[0], "kind": kind, "source": c.source,
             "close": c.half_close.strftime("%H:%M") if kind == "half" and c.half_close else None}
            for c in CALENDARS if c.name != "VIX" for kind, listed in (("closed", c.closed), ("half", c.half)) for day in listed
            if today <= day <= end]
    return sorted(rows, key=lambda r: (r["date"], r["place"]))
