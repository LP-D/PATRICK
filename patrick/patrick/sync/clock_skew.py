"""Horloges décalées entre deux PC (CO39 des 300 idées) : le dire AVANT de fusionner.

Fonds, patrimoine et champions se fusionnent à la date : la version modifiée en dernier l'emporte. Un PC dont l'horloge avance de dix minutes
gagne à tort toute modification faite de part et d'autre dans ce délai. Chaque fichier publié porte l'heure de son PC (`created_at`) ; un
fichier « écrit dans le futur » prouve que l'horloge de l'autre avance sur celle d'ici, d'au moins l'écart lu (le trajet du dossier partagé
le réduit). L'inverse se voit de l'autre côté : des deux PC, c'est toujours celui dont l'horloge retarde qui affiche l'avis.

Rien n'est bloqué ni corrigé : on ne sait pas lequel des deux a la bonne heure."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from patrick.core.clock import parse_utc

TOLERANCE = timedelta(minutes=2)                 # Windows garde l'heure à quelques secondes près


def _latest_files(folder: Path, own: str) -> list[Path]:
    """Les fichiers d'état des autres PC : fonds, patrimoine et dernier lot de runs. Le nom du PC est dans le nom du fichier ou du dossier."""
    from patrick.sync import packets

    files = [p for prefix in ("funds-", "wealth-") for p in folder.glob(f"{prefix}*.json") if p.stem != f"{prefix}{own}"]
    root = folder / packets.DIR
    for pc in root.iterdir() if root.is_dir() else ():
        if pc.is_dir() and pc.name != own:
            files += sorted(p for p in pc.glob("*.json") if packets.NAME_RE.fullmatch(p.name))[-1:]
    return files


def ahead(folder: str | Path, own: str, now: datetime | None = None) -> dict[str, timedelta]:
    """`{PC: avance minimale de son horloge sur celle d'ici}`, au-delà de `TOLERANCE`. Un fichier illisible ou sans date ne dit rien."""
    out: dict[str, timedelta] = {}
    for path in _latest_files(Path(folder), own):
        try:
            meta = json.loads(path.read_text(encoding="utf-8"))
            pc, gap = str(meta["pc"]), parse_utc(str(meta["created_at"])) - (now or datetime.now(UTC))
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if pc != own and gap > max(TOLERANCE, out.get(pc, TOLERANCE)):
            out[pc] = gap
    return out


def _duration(gap: timedelta) -> str:
    minutes = int(gap.total_seconds() // 60)
    return f"{minutes} min" if minutes < 120 else f"{minutes // 60} h"


def warnings(folder: str | Path, own: str, now: datetime | None = None) -> list[str]:
    """Une ligne par PC en avance, pour le compte rendu du passage. Un dossier partagé qui ne répond pas ne dit rien : l'échange le dira."""
    try:
        found = ahead(folder, own, now)
    except OSError:
        return []
    return [f"horloge de {pc} en avance d'au moins {_duration(gap)} sur celle de ce PC : à date de modification proche, la mauvaise version peut "
            "l'emporter. Vérifie l'heure de Windows sur les deux PC" for pc, gap in sorted(found.items())]
