"""Horaires des places de cotation, DATÉS, en heure locale de la place (l'heure d'été suit le fuseau, via `zoneinfo`).

Deux notions à ne pas confondre :
- la SÉANCE PRINCIPALE fait la barre quotidienne Yahoo : son ouverture donne le cours « Open », sa fin l'enchère de clôture dont
  le cours officiel est le « Close ». Les données du projet sont des barres quotidiennes : c'est elle qui dit quand une barre
  devient finale (`session_calendar.bar_is_final`) ;
- les SÉANCES ÉTENDUES (pré-ouverture, après-clôture, nuit) : on peut y négocier, mais leurs cours n'entrent ni dans la barre
  quotidienne ni dans sa clôture. Vérifié le 07/12/2026 sur AAPL, QQQ et ^GSPC, premier jour ouvré du 23/5 américain : la barre
  du jour s'ouvre au cours de 9 h 30, et les séries horaires `prepost` de Yahoo commencent à 4 h (rien entre 21 h et 4 h).

Les horaires changent. Chaque place a une suite de périodes `Schedule(since=...)` : la dernière dont `since` <= jour s'applique
(changements connus dans `CHANGES`). Pour une classe d'actifs qui regroupe plusieurs places (Europe, Asie-Pacifique...), la fenêtre
les couvre à peu près ; quand le symbole désigne sa place (suffixe Yahoo, indice connu), ce sont les horaires de cette place.
Pauses de midi des places asiatiques : `LUNCH`, sans effet sur la clôture. Jours fériés et demi-séances : `data/exchange_holidays.py`, pour les
places et les années dont le calendrier officiel a été relevé ; ailleurs, un férié est détecté par `session_calendar.market_open_now`.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from patrick.data import exchange_holidays

REGULAR, EXTENDED, CLOSED = "regular", "extended", "closed"


@dataclass(frozen=True)
class Schedule:
    since: date                                     # premier jour de validité (inclus)
    tz: str                                         # fuseau de la place
    open: time                                      # séance principale, heure locale
    close: time                                     # fin de la séance principale (clôture officielle)
    extended: tuple[tuple[time, time], ...] = ()    # fenêtres négociables du même jour ouvré, hors séance principale
    overnight: tuple[time, time] | None = None      # séance de nuit (début le soir, fin le matin), rattachée au jour ouvré suivant


_ORIGIN = date(1970, 1, 1)
TOKYO_CLOSE_CHANGE = date(2024, 11, 5)
US_OVERNIGHT_SINCE = date(2026, 12, 6)              # premier soir de la séance de nuit (dimanche 21 h, heure de New York)

_NY = "America/New_York"
_US_PREPOST = ((time(4, 0), time(9, 30)), (time(16, 0), time(20, 0)))
_US_STOCKS = (
    Schedule(_ORIGIN, _NY, time(9, 30), time(16, 0), _US_PREPOST),
    # 23/5 : Nasdaq et NYSE Arca cotent du dimanche 21 h au vendredi 20 h, pause de 20 h à 21 h. Séance principale inchangée.
    Schedule(US_OVERNIGHT_SINCE, _NY, time(9, 30), time(16, 0), _US_PREPOST, overnight=(time(21, 0), time(4, 0))),
)


def _fixed(tz: str, opens: tuple[int, int], closes: tuple[int, int]) -> tuple[Schedule, ...]:
    return (Schedule(_ORIGIN, tz, time(*opens), time(*closes)),)


# Par place : clé = suffixe Yahoo en minuscules (`AIR.PA` -> `pa`), `us` pour une action américaine sans suffixe.
_VENUES: dict[str, tuple[Schedule, ...]] = {
    "us": _US_STOCKS,
    # Indices américains : calculés pendant la séance principale seulement (pas de séance étendue).
    "us_index": _fixed(_NY, (9, 30), (16, 0)),
    "vix": _fixed(_NY, (9, 30), (16, 15)),
    "pa": _fixed("Europe/Paris", (9, 0), (17, 30)),
    "as": _fixed("Europe/Amsterdam", (9, 0), (17, 30)),
    "br": _fixed("Europe/Brussels", (9, 0), (17, 30)),
    "ls": _fixed("Europe/Lisbon", (8, 0), (16, 30)),
    "de": _fixed("Europe/Berlin", (9, 0), (17, 30)),
    "f": _fixed("Europe/Berlin", (8, 0), (20, 0)),
    "l": _fixed("Europe/London", (8, 0), (16, 30)),
    "ir": _fixed("Europe/Dublin", (8, 0), (16, 30)),
    "mi": _fixed("Europe/Rome", (9, 0), (17, 30)),
    "mc": _fixed("Europe/Madrid", (9, 0), (17, 30)),
    "co": _fixed("Europe/Copenhagen", (9, 0), (17, 0)),
    "st": _fixed("Europe/Stockholm", (9, 0), (17, 30)),
    "he": _fixed("Europe/Helsinki", (10, 0), (18, 30)),
    "ol": _fixed("Europe/Oslo", (9, 0), (16, 20)),
    "sw": _fixed("Europe/Zurich", (9, 0), (17, 30)),
    "vi": _fixed("Europe/Vienna", (9, 0), (17, 30)),
    "t": (Schedule(_ORIGIN, "Asia/Tokyo", time(9, 0), time(15, 0)),
          Schedule(TOKYO_CLOSE_CHANGE, "Asia/Tokyo", time(9, 0), time(15, 30))),
    "hk": _fixed("Asia/Hong_Kong", (9, 30), (16, 0)),
    "ss": _fixed("Asia/Shanghai", (9, 30), (15, 0)),
    "sz": _fixed("Asia/Shanghai", (9, 30), (15, 0)),
    "ks": _fixed("Asia/Seoul", (9, 0), (15, 30)),
    "tw": _fixed("Asia/Taipei", (9, 0), (13, 30)),
    "si": _fixed("Asia/Singapore", (9, 0), (17, 0)),
    "jk": _fixed("Asia/Jakarta", (9, 0), (16, 0)),
    "kl": _fixed("Asia/Kuala_Lumpur", (9, 0), (17, 0)),
    "ns": _fixed("Asia/Kolkata", (9, 15), (15, 30)),
    "bo": _fixed("Asia/Kolkata", (9, 15), (15, 30)),
    "ax": _fixed("Australia/Sydney", (10, 0), (16, 0)),
    "nz": _fixed("Pacific/Auckland", (10, 0), (16, 45)),
    "to": _fixed("America/Toronto", (9, 30), (16, 0)),
    "sa": _fixed("America/Sao_Paulo", (10, 0), (18, 0)),     # B3 : fin conservatrice (l'horaire suit l'heure d'été américaine)
    "mx": _fixed("America/Mexico_City", (8, 30), (15, 0)),
    "ba": _fixed("America/Argentina/Buenos_Aires", (11, 0), (17, 0)),
}

# Par classe d'actifs (`session_calendar.classify_asset_class`), quand le symbole ne désigne pas sa place : fenêtre approximative
# qui couvre les places de la classe.
_CLASSES: dict[str, tuple[Schedule, ...]] = {
    "equities_us": _US_STOCKS,
    "volatility_index": _VENUES["vix"],
    "equities_americas_other": _fixed(_NY, (9, 0), (16, 0)),
    "equities_europe": _fixed("Europe/Paris", (9, 0), (17, 30)),
    "equities_asia_pacific": _fixed("Asia/Tokyo", (9, 0), (17, 0)),
}

# Indices dont la place est connue (le préfixe `^` ne dit pas la région).
_INDEX_VENUE = {
    "^GSPC": "us_index", "^DJI": "us_index", "^IXIC": "us_index", "^RUT": "us_index", "^NYA": "us_index",
    "^XAX": "us_index", "^SOX": "us_index", "^DJT": "us_index",
    "^FCHI": "pa", "^N100": "pa", "^STOXX50E": "pa", "^AEX": "as", "^BFX": "br", "^GDAXI": "de", "^FTSE": "l",
    "^IBEX": "mc", "^SSMI": "sw",
    "^N225": "t", "^HSI": "hk", "000001.SS": "ss", "^KS11": "ks", "^TWII": "tw", "^STI": "si", "^JKSE": "jk",
    "^KLSE": "kl", "^NSEI": "ns", "^BSESN": "bo", "^AXJO": "ax", "^AORD": "ax", "^NZ50": "nz",
    "^GSPTSE": "to", "^BVSP": "sa", "^MXX": "mx", "^MERV": "ba",
}

# Pause de midi, heure locale (AM19) : aucune cotation, la place est fermée pour l'affichage. La clôture du jour n'en dépend pas.
# Tokyo : jpx.co.jp ; Hong Kong : hkex.com.hk ; Shanghai : sse.com.cn (Shenzhen a les mêmes horaires) ; Singapour : règlement SGX ; Kuala Lumpur :
# pages d'aide de courtiers. Jakarta n'y est pas : aucune source fiable trouvée.
LUNCH: dict[str, tuple[time, time]] = {
    "t": (time(11, 30), time(12, 30)), "hk": (time(12, 0), time(13, 0)), "ss": (time(11, 30), time(13, 0)), "sz": (time(11, 30), time(13, 0)),
    "si": (time(12, 0), time(13, 0)), "kl": (time(12, 30), time(14, 30)),
}
US_HALF_DAY_LATE_END = time(17, 0)                  # après-clôture un jour écourté (NYSE Arca), au lieu de 20 h

# Changements d'horaires connus, du plus ancien au plus récent : (premier jour, place, ce qui change).
CHANGES: tuple[tuple[date, str, str], ...] = (
    (TOKYO_CLOSE_CHANGE, "t", "Bourse de Tokyo : séance prolongée de 15 h à 15 h 30 (heure de Tokyo)."),
    (US_OVERNIGHT_SINCE, "us", ("Actions américaines : séance de nuit « 23/5 » sur Nasdaq et NYSE Arca, du dimanche 21 h au "
                                "vendredi 20 h (heure de New York), pause de 20 h à 21 h. La séance principale (9 h 30 - 16 h) "
                                "et la clôture officielle ne changent pas.")),
)


def schedule_key(symbol: str | None, asset_class: str) -> str | None:
    """Clé des horaires d'un actif : sa place si le symbole la désigne, sinon sa classe ; None pour une série sans séance de
    place (crypto, change, contrats à terme, FRED, inconnue)."""
    if asset_class not in _CLASSES:
        return None
    if symbol:
        if symbol in _INDEX_VENUE:
            return _INDEX_VENUE[symbol]
        if asset_class == "volatility_index":
            return "vix"
        if not symbol.startswith("^"):
            if asset_class == "equities_us":
                return "us"
            if "." in symbol:
                suffix = symbol.rsplit(".", 1)[1].lower()
                if suffix in _VENUES and suffix not in ("us", "us_index", "vix"):
                    return suffix
    return asset_class


def _periods(key: str) -> tuple[Schedule, ...] | None:
    return _VENUES.get(key) or _CLASSES.get(key)


def schedule_on(key: str, day: date) -> Schedule | None:
    """Horaires en vigueur le jour `day` (date locale de la place) pour la clé `key` (place ou classe)."""
    periods = _periods(key)
    if not periods:
        return None
    current = periods[0]
    for period in periods:
        if period.since <= day:
            current = period
    return current


def zone_of(key: str) -> ZoneInfo | None:
    periods = _periods(key)
    return ZoneInfo(periods[-1].tz) if periods else None


def regular_open_utc(key: str, session_date: date) -> datetime | None:
    sched = schedule_on(key, session_date)
    if sched is None:
        return None
    return datetime.combine(session_date, sched.open, tzinfo=ZoneInfo(sched.tz)).astimezone(UTC)


def regular_close_utc(key: str, session_date: date) -> datetime | None:
    """Fin de la séance principale de `session_date` en UTC, heure d'été et changements d'horaires compris."""
    sched = schedule_on(key, session_date)
    if sched is None:
        return None
    close = exchange_holidays.half_close(key, session_date) or sched.close
    return datetime.combine(session_date, close, tzinfo=ZoneInfo(sched.tz)).astimezone(UTC)


def is_trading_day(key: str, day: date) -> bool:
    """Jour ouvré, hors jours fériés connus de la place."""
    return day.weekday() < 5 and exchange_holidays.special_day(key, day) != "closed"


def session_state(key: str, now: datetime) -> str | None:
    """`regular` (séance principale), `extended` (négociable hors séance principale : pré-ouverture, après-clôture, nuit) ou
    `closed` à l'instant `now` (aware), du lundi au vendredi, fériés et demi-séances connus compris, fermé à la pause de midi ; None pour une clé inconnue. La séance de nuit qui commence le soir
    appartient au jour ouvré suivant : elle n'existe donc ni le vendredi soir ni le samedi soir, mais le dimanche soir oui."""
    zone = zone_of(key)
    sched = schedule_on(key, now.astimezone(zone).date()) if zone is not None else None
    if zone is None or sched is None:
        return None
    local = now.astimezone(zone)
    day, at = local.date(), local.time()
    if is_trading_day(key, day):
        early = exchange_holidays.half_close(key, day)
        if sched.open <= at < (early or sched.close):
            lunch = LUNCH.get(key)
            return CLOSED if lunch and lunch[0] <= at < lunch[1] else REGULAR
        extended = sched.extended if early is None else tuple(
            (early, US_HALF_DAY_LATE_END) if start == sched.close else (start, end) for start, end in sched.extended)
        if any(start <= at < end for start, end in extended):
            return EXTENDED
        if sched.overnight and at < sched.overnight[1]:
            return EXTENDED
    following = day + timedelta(days=1)
    nxt = schedule_on(key, following)
    if nxt is not None and nxt.overnight and at >= nxt.overnight[0] and is_trading_day(key, following):
        return EXTENDED
    return CLOSED


def in_evening_overnight(key: str, now: datetime) -> bool:
    """`now` tombe dans la partie du soir d'une séance de nuit (rattachée au jour ouvré suivant)."""
    zone = zone_of(key)
    if zone is None:
        return False
    local = now.astimezone(zone)
    nxt = schedule_on(key, local.date() + timedelta(days=1))
    return bool(nxt and nxt.overnight and local.time() >= nxt.overnight[0])


def changes_for(key: str) -> list[tuple[date, str]]:
    """Changements d'horaires connus d'une place (ou de la classe `equities_us` pour `us`)."""
    wanted = "us" if key in ("us", "equities_us") else key
    return [(day, text) for day, venue, text in CHANGES if venue == wanted]
