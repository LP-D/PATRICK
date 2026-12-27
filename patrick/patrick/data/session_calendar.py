"""Per-asset-class time alignment (Phase 0.4): this project's DataFrames are
indexed by CALENDAR DATE (daily yfinance bars), with no close timestamp — a
"same date" join implicitly treats a Tokyo close (~08:00 UTC) and a New York
close (~20:00-21:00 UTC) of the same calendar day as simultaneous. This is
correct in one direction (Tokyo closes before New York the same day, using it
as a "same-day" feature for a US target is legitimate) but wrong in the
other: a feature whose "same-day" close happens AFTER the target's close
contains information not yet available at decision time.

Without real intraday timestamps (out of reach with daily yfinance bars —
getting them would require migrating the entire ingestion to hourly data,
out of scope here), the fix applied is a one-business-day shift: any feature
whose asset class closes (approximate UTC hour) AFTER the target's is
delayed by one bar before being joined — i.e. on date D, the feature used is
its value known as of D-1 (already fully elapsed before the target's close),
not its "same-day" value (not yet known). A documented approximation, better
than no alignment at all, but not equivalent to a true intraday as-of join.
"""
from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

from patrick.data import trading_hours

# Approximate UTC close hour per asset class (0-24 scale, latest value of the
# class — conservative: when in doubt, assume a late close, which delays MORE
# features rather than fewer, at the cost of some freshness, never at the
# cost of leaking information).
# ORDRE DES CLÔTURES pour l'alignement des variables (`session_lag_days`), qui fait partie de la définition d'un run : ces valeurs
# ne bougent pas avec l'heure d'été ni avec les changements d'horaires, sinon les runs enregistrés ne se rejoueraient plus. Les vraies
# fins de séance, datées et à l'heure d'été près, sont dans `data/trading_hours.py` (`session_close_utc`, `market_state`). La séance
# de nuit américaine (23/5, depuis le 06/12/2026) ne change pas l'alignement : la barre quotidienne reste celle de la séance
# principale, close à 16 h New York (ADR 0037).
CLOSE_UTC_HOUR = {
    "crypto": 24.0,           # 24/7, the "same-day" bar is only complete at the end of the UTC day
    "fx": 22.0,                # NY close convention ~5pm ET
    "futures": 21.0,           # CME/ICE settlement, late US afternoon
    "equities_us": 20.0,       # NYSE/NASDAQ ~4pm ET
    "volatility_index": 20.0,  # VIX & related, quoted on the same session as US indices
    "equities_americas_other": 21.0,
    "equities_europe": 16.5,   # Paris/Frankfurt/London ~16:30-17:30 UTC
    "equities_asia_pacific": 8.0,   # Tokyo/HK/Shanghai/Sydney, the earliest
    "macro": 24.0,              # FRED series used as a direct target (not yfinance)
    "other": 24.0,              # unknown -> treated as the latest (conservative)
}

_EU_SUFFIXES = (".PA", ".DE", ".AS", ".BR", ".MI", ".MC", ".LS", ".VI", ".L",
                ".IR", ".SW", ".ST", ".HE", ".CO", ".OL")
_ASIA_SUFFIXES = (".HK", ".T", ".SS", ".SZ", ".KS", ".TW", ".SI", ".JK", ".KL",
                   ".BO", ".NS", ".AX", ".NZ")
_AMERICAS_OTHER_SUFFIXES = (".SA", ".MX", ".TO", ".BA")

# Indices ("^"-prefixed) classified individually (the suffix alone isn't
# enough to distinguish their region) — not exhaustive: any absent index
# falls back to "other" (conservative handling, see CLOSE_UTC_HOUR["other"]).
_VOLATILITY_INDICES = ("^VIX", "^VIX3M", "^VVIX", "^VXN", "^OVX", "^GVZ", "^EVZ", "^VIX9D", "^VXD", "^MOVE", "^SKEW")

# Indices de TAUX : la valeur est un rendement en % (^TNX = 10 ans), pas un prix.
_YIELD_INDICES = ("^IRX", "^FVX", "^TNX", "^TYX")

_INDEX_REGION = {
    "^GSPC": "equities_us", "^DJI": "equities_us", "^IXIC": "equities_us",
    "^RUT": "equities_us", "^NYA": "equities_us", "^XAX": "equities_us", "^SOX": "equities_us", "^DJT": "equities_us",
    "^FCHI": "equities_europe", "^GDAXI": "equities_europe", "^FTSE": "equities_europe",
    "^STOXX50E": "equities_europe", "^IBEX": "equities_europe", "^N100": "equities_europe",
    "^BFX": "equities_europe", "^AEX": "equities_europe", "^SSMI": "equities_europe",
    "^HSI": "equities_asia_pacific", "^N225": "equities_asia_pacific",
    "^AXJO": "equities_asia_pacific", "^AORD": "equities_asia_pacific",
    "^BSESN": "equities_asia_pacific", "^NSEI": "equities_asia_pacific",
    "^KS11": "equities_asia_pacific", "^TWII": "equities_asia_pacific",
    "^STI": "equities_asia_pacific", "^JKSE": "equities_asia_pacific",
    "^KLSE": "equities_asia_pacific", "^NZ50": "equities_asia_pacific",
    "000001.SS": "equities_asia_pacific",
    "^BVSP": "equities_americas_other", "^MXX": "equities_americas_other",
    "^MERV": "equities_americas_other", "^GSPTSE": "equities_americas_other",
    "DX-Y.NYB": "fx",
}


def untradable_kind(symbol: str, source: str = "yfinance") -> str | None:
    """Pourquoi la série de `symbol` ne donne pas un P&L réalisable si on la traite comme un prix négociable, ou None.
    `volatility` : indice de volatilité (^VIX, ^VVIX, ^MOVE, ^SKEW...), qui ne se négocie que par des contrats à terme ou des produits cotés
    à report négatif, sans suivre l'indice ; `yield` : indice de taux (^TNX...), un rendement en %, pas un prix."""
    if source != "yfinance":
        return None
    if symbol in _VOLATILITY_INDICES:
        return "volatility"
    if symbol in _YIELD_INDICES:
        return "yield"
    return None


def classify_asset_class(symbol: str, source: str = "yfinance") -> str:
    """Asset class of a yfinance symbol, by ticker pattern — deliberately
    simple heuristic (no dependency on an external reference database).
    `source == "fred"`: macro series used as a direct target (Phase X5,
    baseline selection by asset class) -- distinct from "other" so it can be
    assigned the random-walk-with-drift baseline rather than the default,
    more conservative one."""
    if source == "fred":
        return "macro"
    if source != "yfinance":
        return "other"
    if symbol in _VOLATILITY_INDICES:
        return "volatility_index"
    if symbol in _INDEX_REGION:
        return _INDEX_REGION[symbol]
    if symbol.endswith(("-USD", "-USDT", "-USDC")):
        return "crypto"
    if symbol.endswith("=X"):
        return "fx"
    if symbol.endswith("=F"):
        return "futures"
    if symbol.endswith(_EU_SUFFIXES):
        return "equities_europe"
    if symbol.endswith(_ASIA_SUFFIXES):
        return "equities_asia_pacific"
    if symbol.endswith(_AMERICAS_OTHER_SUFFIXES):
        return "equities_americas_other"
    if symbol.startswith("^"):
        return "other"
    if "." not in symbol:
        return "equities_us"
    return "other"


# Règle d'alignement des cibles de change (`ObjectiveConfig.session_rule`, ADR 0007). 1 = règle d'origine (barre `=X` supposée
# clôturer à 22 h UTC), conservée pour tout run enregistré avant le champ. 2 = une barre Yahoo `=X` datée d porte le cours du
# DÉBUT de la journée d, pas de sa clôture : Brexit (chute de la livre le ven. 24/06/2016) lu à la date du lun. 27/06, choc du
# franc suisse (jeu. 15/01/2015) lu à la date du ven. 16/01, yen du Brexit à la date du 27/06. Le rendement d'un label `=X`
# daté d (prix d+1 / prix d) est donc le mouvement réel de la journée d : toute série cotée à sa vraie date (or, S&P 500...)
# dont la clôture du jour d est « connue » à la ligne d recouvre le label. Placebo EURUSD h=1 : exactitude 70,8 % -> 45,8 %
# et AUC 0,69 -> 0,51 quand les variables sont retardées d'un jour de plus.
# 3 (27/12/2026) = la règle 2, plus une barre de retard sur les volatilités haut/bas de la cible (`ohlc_lag_bars`) : la clôture de la barre d
# est le cours du début de la journée d, mais son plus haut et son plus bas couvrent toute cette journée, donc le mouvement du label. Milieu
# haut/bas moins clôture en d contre rendement d+1, 2010 à 09/2025 : corrélation de rang 0,74 à 0,77 (EURUSD, USDJPY, GBPUSD), 0,01 à 0,03 avec
# une barre de retard. L'ouverture, elle, est un cours du début de journée (0,02) : la famille `overnight` n'est pas retardée.
CURRENT_SESSION_RULE = 3


def is_yahoo_fx_pair(symbol: str, source: str = "yfinance") -> bool:
    return source == "yfinance" and symbol.endswith("=X")


def session_rule_tag(target_symbol: str, target_source: str, session_rule: int) -> str:
    """Suffixe de la version de cache d'un snapshot brut (`data/ingest.py`) : seule une cible de change sous la règle 2 est
    construite autrement ; toute autre cible garde la version (et donc les snapshots) d'avant."""
    if session_rule >= 2 and is_yahoo_fx_pair(target_symbol, target_source):
        return ":fx-start-of-day"
    return ""


def ohlc_lag_bars(target_symbol: str, target_source: str, session_rule: int) -> int:
    """Barres de retard des variables qui lisent le plus haut ou le plus bas de la cible : 1 pour une paire `=X` sous la règle 3, 0 sinon (tout
    run enregistré sous la règle 1 ou 2 rejoue ses variables d'origine). Les données brutes sont celles de la règle 2 : `session_rule_tag` ne
    change pas, donc les instantanés non plus."""
    return 1 if session_rule >= 3 and is_yahoo_fx_pair(target_symbol, target_source) else 0


# Clôture américaine des séries FRED quotidiennes de marché (VIXCLS, VXNCLS, écarts de crédit ICE BofA, anticipations d'inflation...) :
# en mode ALFRED la première publication tombe le soir même, donc la valeur du jour d est « connue » à la ligne d.
FRED_MARKET_CLOSE_UTC_HOUR = 20.0


def target_close_hour(target_symbol: str, target_source: str, rule: int = 1) -> float:
    """Heure UTC (0-24) à laquelle une ligne de cette cible est « décidée » : la clôture de sa classe, ou le début de journée
    d'une paire `=X` sous la règle 2."""
    if rule >= 2 and is_yahoo_fx_pair(target_symbol, target_source):
        return 1.0
    return CLOSE_UTC_HOUR[classify_asset_class(target_symbol, target_source)]


def session_lag_days(feature_symbol: str, feature_source: str,
                      target_symbol: str, target_source: str, rule: int = 1) -> int:
    """1 if the feature must be delayed by one bar before being joined to the
    target (its "same-day" close happens after the target's -> not yet known
    at decision time), 0 otherwise. Always 0 if the target itself is not
    yfinance (FRED: its own temporal correction is the subject of Phase 0.5,
    not this one — see module docstring).

    `rule >= 2`, cible `=X` : une autre paire `=X` suit la même convention de date (aucun retard) ; toute autre série cotée,
    DXY compris (cours de clôture réel), est retardée d'une barre. Voir `CURRENT_SESSION_RULE`."""
    if target_source != "yfinance":
        return 0
    if rule >= 2 and is_yahoo_fx_pair(target_symbol, target_source):
        return 0 if is_yahoo_fx_pair(feature_symbol, feature_source) else 1
    feature_class = classify_asset_class(feature_symbol, feature_source)
    target_class = classify_asset_class(target_symbol, target_source)
    return 1 if CLOSE_UTC_HOUR[feature_class] > CLOSE_UTC_HOUR[target_class] else 0


# Délai entre la fin de la séance principale et la publication du cours de clôture officiel (enchère de clôture, puis diffusion
# par Yahoo) : juste après l'heure de fermeture, la barre du jour porte encore le dernier cours échangé.
CLOSE_PUBLICATION_DELAY = timedelta(minutes=15)


def session_close_utc(asset_class: str, session_date: date, symbol: str | None = None) -> datetime:
    """Moment (UTC) où la barre quotidienne de `session_date` devient la clôture : fin de la séance principale de la place du
    symbole (ou de la classe), datée et à l'heure d'été près (`trading_hours`), plus `CLOSE_PUBLICATION_DELAY`. Pour une série
    sans séance de place (crypto, change, contrats à terme, FRED), la fin conservatrice de la classe (`CLOSE_UTC_HOUR` : une
    barre crypto ou macro se termine à minuit UTC)."""
    key = trading_hours.schedule_key(symbol, asset_class)
    close = trading_hours.regular_close_utc(key, session_date) if key else None
    if close is not None:
        return close + CLOSE_PUBLICATION_DELAY
    hours = CLOSE_UTC_HOUR.get(asset_class, CLOSE_UTC_HOUR["other"])
    return datetime.combine(session_date, time.min, tzinfo=UTC) + timedelta(hours=hours)


def bar_is_final(asset_class: str, session_date: date, now: datetime, symbol: str | None = None) -> bool:
    """True once the daily bar of `session_date` is the session's CLOSE and no longer a price in the making. Yahoo's
    daily bar of a session still running carries the current price: a signal computed from it starts from that price,
    not from the close. `now` must be timezone-aware. Les séances étendues (après-clôture, nuit) ne modifient plus la barre."""
    return now >= session_close_utc(asset_class, session_date, symbol)


def signal_ready_utc(symbol: str, source: str, session_date: date) -> datetime:
    """Moment (UTC) à partir duquel un signal daté `session_date` peut être calculé (ADR 0050) : la clôture de la séance
    (`session_close_utc`), sauf pour une paire `=X`. Sa barre porte le cours du DÉBUT de la journée (`CURRENT_SESSION_RULE`) : elle se lit
    dès minuit UTC, et à 22 h elle donne déjà le cours du lendemain, donc le mouvement à prédire."""
    if is_yahoo_fx_pair(symbol, source):
        return datetime.combine(session_date, time.min, tzinfo=UTC)
    return session_close_utc(classify_asset_class(symbol, source), session_date, symbol)


def last_closed_session(symbol: str, source: str, now: datetime) -> date:
    """La dernière séance de `symbol` dont le signal peut être calculé à `now` (avec fuseau). Les jours fériés ne sont pas connus : un jour
    férié en semaine compte pour une séance, l'appelant doit vérifier que la cible a coté."""
    weekends = classify_asset_class(symbol, source) == "crypto"
    day = now.astimezone(UTC).date()
    while (day.weekday() >= 5 and not weekends) or now < signal_ready_utc(symbol, source, day):
        day -= timedelta(days=1)
    return day


# --- Marché ouvert maintenant ? ------------------------------------------------------------------------------------
# Horaires datés par place ou par classe d'actifs dans `data/trading_hours.py` (heure locale, heure d'été gérée par le fuseau,
# changements d'horaires compris : séance de nuit américaine depuis le 06/12/2026...). Une actualisation faite au moins une heure
# après l'ouverture qui ne trouve toujours pas de barre du jour = séance fériée.
_HOLIDAY_GRACE = timedelta(hours=1)
REGULAR, EXTENDED, CLOSED = trading_hours.REGULAR, trading_hours.EXTENDED, trading_hours.CLOSED


def _round_the_clock_open(asset_class: str, now: datetime) -> bool:
    """Change et contrats à terme : du dimanche soir au vendredi 17 h (New York), pause quotidienne 17 h - 18 h des futures."""
    from zoneinfo import ZoneInfo

    local = now.astimezone(ZoneInfo("America/New_York"))
    weekday, at = local.weekday(), local.time()
    if weekday == 5:                                       # samedi : fermé
        return False
    if weekday == 6:                                       # dimanche : ouverture le soir (17 h devises, 18 h futures)
        return at >= (time(17, 0) if asset_class == "fx" else time(18, 0))
    if weekday == 4:                                       # vendredi : fermeture à 17 h
        return at < time(17, 0)
    return not (asset_class == "futures" and time(17, 0) <= at < time(18, 0))


def market_state(asset_class: str, now: datetime, symbol: str | None = None) -> str | None:
    """État de la place à `now` (aware) : `regular` (séance principale), `extended` (négociable hors séance principale :
    pré-ouverture, après-clôture, nuit), `closed` ; None pour une série sans séance (macro FRED, classe inconnue). Jours fériés
    non connus ici : voir `market_state_now`."""
    if asset_class == "crypto":
        return REGULAR
    if asset_class in ("macro", "other"):
        return None
    if asset_class in ("fx", "futures"):
        return REGULAR if _round_the_clock_open(asset_class, now) else CLOSED
    return trading_hours.session_state(trading_hours.schedule_key(symbol, asset_class) or "equities_us", now)


def market_is_open(asset_class: str, now: datetime, symbol: str | None = None) -> bool | None:
    """Le marché est-il en séance PRINCIPALE à `now` (aware) ? `None` pour une série sans séance (macro FRED, classe inconnue).
    Les jours fériés ne sont pas connus ici : voir `market_open_now`."""
    state = market_state(asset_class, now, symbol)
    return None if state is None else state == REGULAR


def market_state_now(asset_class: str, now: datetime, last_bar_date: date | None = None,
                     updated_at: datetime | None = None, symbol: str | None = None) -> str | None:
    """`market_state` + jours fériés des places boursières, détectés plutôt que listés : si la place devrait être ouverte (séance
    principale ou après-clôture du jour), que la dernière actualisation des cours date d'au moins une heure après l'ouverture du
    jour et que la dernière barre est antérieure à aujourd'hui, la place n'a pas ouvert (férié). La pré-ouverture et la partie du
    soir d'une séance de nuit (rattachée au lendemain) ne permettent pas de conclure : l'horaire fait foi."""
    from zoneinfo import ZoneInfo

    state = market_state(asset_class, now, symbol)
    key = trading_hours.schedule_key(symbol, asset_class)
    if state in (None, CLOSED) or key is None or last_bar_date is None or updated_at is None:
        return state
    zone = trading_hours.zone_of(key)
    if zone is None:
        return state
    local_now = now.astimezone(zone)
    sched = trading_hours.schedule_on(key, local_now.date())
    if (sched is None or local_now.weekday() >= 5 or local_now.time() < sched.open
            or trading_hours.in_evening_overnight(key, now)):
        return state
    opened_at = datetime.combine(local_now.date(), sched.open, tzinfo=ZoneInfo(sched.tz))
    if updated_at >= opened_at + _HOLIDAY_GRACE and last_bar_date < local_now.date():
        return CLOSED
    return state


def market_open_now(asset_class: str, now: datetime, last_bar_date: date | None = None,
                    updated_at: datetime | None = None, symbol: str | None = None) -> bool | None:
    """Séance principale en cours maintenant, jours fériés détectés (`market_state_now`) ; None pour une série sans séance."""
    state = market_state_now(asset_class, now, last_bar_date, updated_at, symbol)
    return None if state is None else state == REGULAR
