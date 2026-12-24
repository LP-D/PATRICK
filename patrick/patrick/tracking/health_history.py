"""Mémoire de la page Santé : l'état de chaque contrôle jour après jour (AM6), la taille de la base et des caches (IM6), la place libre (AM4), et
le dernier état complet, lisible par une tâche planifiée sans ouvrir PATRICK (IM7).

Un fichier par PC, `<base>.health.json`, à côté de la base : rien n'est dans la base, donc rien ne se mélange entre deux PC à la
synchronisation. Écrit à la fin de la nuit et à l'ouverture de /sante. Illisible ou absent : la page s'affiche sans historique."""
from __future__ import annotations

import contextlib
import itertools
import json
import logging
import os
import statistics
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from patrick.core import paths, settings
from patrick.core.clock import local_now
from patrick.data.store import _read_json, update_json

logger = logging.getLogger(__name__)

DAYS = 30
KEEP_DAYS = 60
SEVERITY = {"unknown": 0, "ok": 1, "warning": 2, "error": 3}

# --- seuils d'alerte des disques, réglables (AM4) ---
KEY_WARN_GB, KEY_ERROR_GB, KEY_WARN_DAYS = "health_disk_warn_gb", "health_disk_error_gb", "health_disk_warn_days"
DEFAULTS = {KEY_WARN_GB: 50, KEY_ERROR_GB: 15, KEY_WARN_DAYS: 14}
LIMITS = {KEY_WARN_GB: (1, 5000), KEY_ERROR_GB: (0, 5000), KEY_WARN_DAYS: (0, 365)}
PACE_DAYS, PACE_MIN = 14, 3              # rythme : médiane des variations des 14 derniers jours, à partir de trois variations

# --- croissance inhabituelle (IM6) ---
GROWTH_MIN = 5                           # variations passées nécessaires pour dire ce qui est habituel
GROWTH_RATIO = 3.0
GROWTH_FLOOR = {"db": 1e9, "feature_cache": 20e9, "cache": 2e9}      # en dessous, une hausse n'est jamais signalée


def path(db_file: str | None = None) -> Path:
    return Path(f"{db_file or paths.db_path()}.health.json")


def load(db_file: str | None = None) -> dict:
    try:
        data = _read_json(str(path(db_file)))
    except (OSError, ValueError):                            # tenu par un antivirus, ou abîmé : la page s'affiche sans historique
        return {}
    return data if isinstance(data, dict) else {}


def _days(db_file: str | None) -> dict[str, dict]:
    days = load(db_file).get("days")
    return days if isinstance(days, dict) else {}


def _day(now: datetime | None) -> str:
    return (now or local_now()).astimezone(local_now().tzinfo).date().isoformat()


def record(items: list[dict], db_file: str | None = None, now: datetime | None = None, complete: bool = False) -> None:
    """Garde, pour aujourd'hui, le PIRE état de chaque contrôle, les tailles et la place libre. `complete` : `items` est la page entière, gardée
    aussi comme dernier état (`last`). N'écrit que s'il y a du nouveau ; une écriture impossible est journalisée, la page s'affiche quand même."""
    day = _day(now)
    known = _days(db_file).get(day, {})
    states = {i["key"]: i["status"] for i in items if SEVERITY[i["status"]] > SEVERITY.get(known.get("states", {}).get(i["key"], ""), -1)}
    sizes = {name: size for i in items for name, size in (i.get("sizes") or {}).items() if name not in known.get("sizes", {})}
    free = {i["key"]: i["gauge"]["free"] for i in items if i.get("gauge") and i["key"] not in known.get("free", {})}
    if not (states or sizes or free or complete):
        return
    target = path(db_file)
    try:
        with contextlib.suppress(FileNotFoundError):
            json.loads(target.read_text(encoding="utf-8"))
    except ValueError:                                       # abîmé (PC éteint pendant une écriture) : mis de côté, l'historique repart
        os.replace(target, target.with_suffix(".abime"))
    except OSError:
        pass
    try:
        with update_json(str(target), sort_keys=True) as data:
            days = data.setdefault("days", {})
            entry = days.setdefault(day, {})
            for name, new in (("states", states), ("sizes", sizes), ("free", free)):
                entry.setdefault(name, {}).update(new)
            oldest = (date.fromisoformat(day) - timedelta(days=KEEP_DAYS)).isoformat()
            for old in [d for d in days if d < oldest]:
                del days[old]
            if complete:
                data["last"] = export(items, now)
    except (OSError, ValueError, TypeError) as exc:                        # `LockTimeout` est une `OSError`
        logger.warning("Historique de la santé non écrit : %s: %s", type(exc).__name__, exc)


def export(items: list[dict], now: datetime | None = None) -> dict:
    """L'état de santé en JSON : `{"generated_at", "overall", "ok", "checks": [{"key", "status", "value", "detail"}]}`."""
    from patrick.tracking import health

    state = health.overall(items)
    return {"generated_at": (now or datetime.now(UTC)).astimezone(UTC).isoformat(timespec="seconds"), "overall": state, "ok": state == "ok",
            "checks": [{k: i[k] for k in ("key", "status", "value", "detail")} for i in items]}


def strips(db_file: str | None = None, now: datetime | None = None) -> dict[str, list[dict]]:
    """`{contrôle: [{"day", "status"}]}` sur `DAYS` jours, du plus ancien à aujourd'hui ; `status` None : aucune mesure ce jour-là."""
    today, days = date.fromisoformat(_day(now)), _days(db_file)
    window = [(today - timedelta(days=n)).isoformat() for n in range(DAYS - 1, -1, -1)]
    keys = {key for d in window for key in days.get(d, {}).get("states", {})}
    return {key: [{"day": d, "status": days.get(d, {}).get("states", {}).get(key)} for d in window] for key in keys}


def _changes(series: list[tuple[date, float]]) -> list[float]:
    """Variation par jour entre deux mesures qui se suivent (un PC éteint trois jours compte pour trois jours)."""
    return [(b - a) / (d2 - d1).days for (d1, a), (d2, b) in itertools.pairwise(series)]


def _series(db_file: str | None, group: str, name: str, before: str, window: int) -> list[tuple[date, float]]:
    oldest = (date.fromisoformat(before) - timedelta(days=window)).isoformat()
    return [(date.fromisoformat(d), float(entry[group][name])) for d, entry in sorted(_days(db_file).items())
            if oldest <= d < before and name in entry.get(group, {})]


def days_left(key: str, free_gb: float, db_file: str | None = None, now: datetime | None = None) -> float | None:
    """Jours avant que le disque soit plein au rythme actuel ; None : pas assez de mesures, ou la place ne baisse pas."""
    today = _day(now)
    changes = _changes([*_series(db_file, "free", key, today, PACE_DAYS), (date.fromisoformat(today), free_gb)])
    if len(changes) < PACE_MIN:
        return None
    pace = statistics.median(changes)
    return round(free_gb / -pace, 1) if pace < 0 else None


def thresholds() -> dict[str, int]:
    saved = settings.load()
    return {key: saved[key] if isinstance(saved.get(key), int) and not isinstance(saved.get(key), bool) else default
            for key, default in DEFAULTS.items()}


def set_thresholds(values: dict) -> dict[str, int]:
    """Enregistre les seuils donnés ; vide = valeur d'origine. `ValueError` si un seuil est hors limites ou si « à corriger » dépasse « à surveiller »."""
    updates: dict[str, int | None] = {}
    for key, (low, high) in LIMITS.items():
        if key in values:
            raw = str(values[key] if values[key] is not None else "").strip()
            updates[key] = int(raw) if raw else None
            if raw and not low <= int(raw) <= high:
                raise ValueError(f"seuil hors limites ({low} à {high})")
    after = {**thresholds(), **{k: DEFAULTS[k] if v is None else v for k, v in updates.items()}}
    if after[KEY_ERROR_GB] > after[KEY_WARN_GB]:
        raise ValueError("le seuil « à corriger » doit rester sous le seuil « à surveiller »")
    settings.save(updates)
    return thresholds()


def _tree_bytes(root: Path) -> int:
    total, todo = 0, [str(root)]
    while todo:
        with os.scandir(todo.pop()) as entries:
            for e in entries:
                try:
                    if e.is_dir(follow_symlinks=False):
                        todo.append(e.path)
                    else:
                        total += e.stat(follow_symlinks=False).st_size     # déjà dans la liste du dossier sous Windows : aucun fichier ouvert
                except OSError:                                            # effacé entre-temps par l'éviction
                    continue
    return total


def sizes(db_file: str | None = None, now: datetime | None = None) -> dict[str, int]:
    """Octets de la base et des deux caches. Les caches (des dizaines de milliers de fichiers) ne sont mesurés qu'une fois par jour."""
    known = _days(db_file).get(_day(now), {}).get("sizes", {})
    base = Path(db_file or paths.db_path())
    out = {"db": base.stat().st_size} if base.exists() else {}
    for name, folder in (("feature_cache", paths.feature_cache_dir), ("cache", paths.cache_dir)):
        try:
            out[name] = int(known[name]) if name in known else _tree_bytes(folder())
        except OSError:                                                    # dossier absent, ou disque des données débranché
            continue
    return out


def growth(measured: dict[str, int], db_file: str | None = None, now: datetime | None = None) -> list[dict]:
    """Chaque taille face à d'habitude : `[{"name", "bytes", "change", "usual", "abnormal"}]`, en octets par jour. `usual` None : moins de
    `GROWTH_MIN` variations connues. Anormale : plus de `GROWTH_RATIO` fois la variation médiane, et au-dessus du plancher du dossier."""
    today, rows = _day(now), []
    for name, size in measured.items():
        past = _series(db_file, "sizes", name, today, DAYS)
        changes = _changes([*past, (date.fromisoformat(today), float(size))])
        usual = statistics.median(abs(c) for c in changes[:-1]) if len(changes) > GROWTH_MIN else None
        change = changes[-1] if changes else None
        rows.append({"name": name, "bytes": size, "change": change, "usual": usual,
                     "abnormal": usual is not None and change is not None and change > max(GROWTH_FLOOR[name], GROWTH_RATIO * usual)})
    return rows
