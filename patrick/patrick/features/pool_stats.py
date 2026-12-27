"""Taux de réussite du cache de variables, cumulé (OP3) : une ligne JSON par job du worker ou par passe de prédictions, dans
`logs/feature_cache_stats.jsonl` à côté de la base. `patrick storage report` en lit les 30 derniers jours.

`late_hits` compte les lectures d'un pool resté plus d'un jour sans être lu : ce sont elles, et elles seules, qu'un plafond plus bas
ferait perdre. C'est une mesure, jamais une condition : aucune erreur ne remonte à l'appelant."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from patrick.core import paths
from patrick.core.clock import parse_utc, utc_now
from patrick.features import pool_cache
from patrick.system import interprocess_lock

DAYS = 30
_KEEP_DAYS = 90
_TRIM_BYTES = 2_000_000             # le fichier n'est réécrit que passé cette taille (environ 200 octets par ligne)
_FIELDS = ("hits", "misses", "late_hits", "compute_s")


def stats_file() -> Path:
    return paths.logs_dir() / "feature_cache_stats.jsonl"


def _rows(since: datetime) -> list[dict]:
    try:
        lines = stats_file().read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            row = json.loads(line)
            if parse_utc(row["at"]) >= since and isinstance(row["stages"], dict):
                out.append(row)
        except (ValueError, KeyError, TypeError):       # ligne coupée par un arrêt : ignorée
            continue
    return out


def record(source: str, stats: dict[str, dict], now: datetime | None = None) -> bool:
    """Ajoute les compteurs de `pool_cache.take_stats` ; False si rien n'a été écrit (compteurs vides, fichier occupé ou illisible)."""
    if not stats:
        return False
    now = now or utc_now()
    path = stats_file()
    line = json.dumps({"at": now.isoformat(timespec="seconds"), "source": source, "stages": stats}, ensure_ascii=False)
    try:
        with interprocess_lock.file_lock(path.with_suffix(".lock"), timeout_s=5.0, poll_s=0.1):     # worker et passe écrivent tous deux
            if path.exists() and path.stat().st_size > _TRIM_BYTES:
                kept = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in _rows(now - timedelta(days=_KEEP_DAYS)))
                path.write_text(kept, encoding="utf-8")
            with open(path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
    except OSError:                                     # `LockTimeout` compris
        return False
    return True


def take_and_record(source: str) -> str:
    """Relève les compteurs du processus, les cumule et rend la phrase du journal ('' s'il n'y a rien à dire)."""
    stats = pool_cache.take_stats()
    record(source, stats)
    return pool_cache.stats_line(stats)


def summary(days: int = DAYS, now: datetime | None = None) -> dict[str, dict]:
    """`{étape: {"hits", "misses", "late_hits", "compute_s", "rate"}}` sur `days` jours ; vide sans mesure."""
    out: dict[str, dict] = {}
    for row in _rows((now or utc_now()) - timedelta(days=days)):
        for stage, counts in row["stages"].items():
            total = out.setdefault(stage, dict.fromkeys(_FIELDS, 0))
            for name in _FIELDS:
                total[name] += counts.get(name, 0)
    for total in out.values():
        asked = total["hits"] + total["misses"]
        total["rate"] = total["hits"] / asked if asked else 0.0
    return out


def report_lines(days: int = DAYS) -> list[str]:
    """Lignes de `patrick storage report`."""
    stages = summary(days)
    if not stages:
        return [f"  réussite du cache sur {days} jours : pas encore mesurée"]
    return [f"  réussite du cache sur {days} jours, {stage} : {s['rate']:.0%} ({s['hits']} lus, dont {s['late_hits']} après plus d'un jour ; "
            f"{s['misses']} calculés en {s['compute_s'] / 3600:.1f} h)" for stage, s in sorted(stages.items())]
