"""Budget de calcul hebdomadaire par classe d'actifs (IM25, 23/12/2026) : « pas plus de 10 h d'entraînement sur les devises cette semaine ».

Réglage de ce PC `weekly_hours_by_class` : `{classe: heures}`, classes de `session_calendar.classify_asset_class`. Une classe absente n'a pas
de limite, et sans aucun réglage rien n'est lu ni changé ; 0 = aucun entraînement de cette classe. Le worker saute les jobs d'une classe qui
a consommé ses heures et prend les suivants ; ils repartent le lundi à 0 h (heure du PC), ou dès que le budget est relevé.

Le compte est celui des jobs commencés ou poursuivis depuis lundi, sans les pauses ni les veilles du PC. Un job déjà parti va jusqu'au bout,
même s'il dépasse : le budget décide de ce qui COMMENCE. Une reprise après plantage ne compte que depuis sa reprise (`job.started_at`)."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
from collections.abc import Callable

from patrick.core import settings
from patrick.data.session_calendar import classify_asset_class

KEY = "weekly_hours_by_class"
CLASSES = ("equities_us", "equities_europe", "equities_asia_pacific", "equities_americas_other", "fx", "futures", "crypto",
           "volatility_index", "macro", "other")


def _hours(value) -> float | None:
    try:
        hours = float(value)
    except (TypeError, ValueError):
        return None
    return hours if 0 <= hours <= 24 * 7 else None


def budgets() -> dict[str, float]:
    raw = settings.load().get(KEY)
    if not isinstance(raw, dict):
        return {}
    return {name: hours for name in CLASSES if (hours := _hours(raw.get(name))) is not None}


def set_budgets(values: dict) -> dict[str, float]:
    """Remplace les budgets ; une valeur vide ou invalide retire la limite de la classe."""
    kept = {name: hours for name in CLASSES if (hours := _hours(values.get(name))) is not None}
    settings.save({KEY: kept or None})
    return kept


def job_class(config_json: str | None) -> str:
    try:
        objective = json.loads(config_json or "{}").get("objective") or {}
        return classify_asset_class(str(objective.get("target_symbol") or ""), objective.get("target_source") or "yfinance")
    except (ValueError, AttributeError):
        return "other"


def week_start(now: dt.datetime | None = None) -> dt.datetime:
    """Lundi 0 h, heure du PC (le décalage est celui de ce lundi-là : un changement d'heure en cours de semaine ne déplace pas la limite)."""
    local = (now or dt.datetime.now(dt.UTC)).astimezone().replace(tzinfo=None)
    monday = (local - dt.timedelta(days=local.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    return monday.astimezone()


def used(conn: sqlite3.Connection, now: dt.datetime | None = None) -> dict[str, float]:
    """`{classe: heures de calcul depuis lundi}`, jobs en cours compris."""
    from patrick.tracking import eta

    end = (now or dt.datetime.now(dt.UTC)).timestamp()
    start = week_start(now).timestamp()
    rows = conn.execute("SELECT config_json, started_at, finished_at FROM job WHERE started_at IS NOT NULL AND status != 'queued' "
                        "AND COALESCE(finished_at, '9999') > ?",
                        (dt.datetime.fromtimestamp(start, dt.UTC).strftime("%Y-%m-%d %H:%M:%S"),)).fetchall()
    idle = eta.load_idle(conn, end) if rows else []
    out: dict[str, float] = {}
    for config_json, started_at, finished_at in rows:
        begin, stop = eta.parse_utc(started_at), eta.parse_utc(finished_at) or end
        seconds = 0.0 if begin is None else eta.active_seconds(max(begin, start), min(stop, end), idle)
        if seconds > 0:
            name = job_class(config_json)
            out[name] = out.get(name, 0.0) + seconds / 3600
    return out


def exhausted(conn: sqlite3.Connection | None, now: dt.datetime | None = None) -> frozenset[str]:
    """Les classes qui ont consommé leur semaine ; vide, sans rien lire de la base, tant qu'aucun budget n'est réglé."""
    limits = budgets()
    if not limits:
        return frozenset()
    spent = used(conn, now) if any(limits.values()) else {}
    return frozenset(name for name, hours in limits.items() if spent.get(name, 0.0) >= hours)


class Gate:
    """Les classes épuisées vues par le worker, qui interroge la file chaque seconde : le compte est relu au plus une fois par minute, et tout
    de suite après un job (`refresh`). Le réglage, lui, est relu à chaque fois : relever un budget fait repartir la file aussitôt."""

    TTL_S = 60.0

    def __init__(self, clock: Callable[[], float]):
        self._clock = clock
        self._read: tuple[float, dict[str, float], frozenset[str]] | None = None

    def refresh(self) -> None:
        self._read = None

    def blocked(self, conn: sqlite3.Connection) -> frozenset[str]:
        limits = budgets()
        if not limits:
            return frozenset()
        now = self._clock()
        if self._read is None or self._read[1] != limits or now - self._read[0] > self.TTL_S:
            self._read = (now, limits, exhausted(conn))
        return self._read[2]
