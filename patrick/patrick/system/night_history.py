"""Frise des dernières nuits (VI10 du 26/11) : durée de chaque étape sur les 30 dernières nuits, pour voir laquelle s'allonge.

Le journal de nuit (`runs/nightly.log`) mêle les quelques lignes de PowerShell (« == étape : python … », « termine (code 0) en 434 s ») et des
centaines de Mo de sortie des prédictions. On le lit par blocs en ne gardant que les lignes utiles (débuts de nuit, débuts d'étape,
fins d'étape) : quelques secondes même pour un journal de plusieurs Go (avant la rotation du 25/11). Le résultat est mis en cache par
taille et date du fichier : la page Santé ne relit rien tant que le journal n'a pas bougé.

Le journal est compressé puis recommencé quand il grossit : les nuits lues sont donc gardées dans `runs/nights.json`, et chaque archive récente
est lue une fois. `phase_medians` (AF31) compare la dernière nuit à la médiane des 30 précédentes.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import gzip
import json
import os
import re
import statistics
from pathlib import Path

from patrick.system import night_status
from patrick.system.night_status import _clean, repo_runs_dir

_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) (.*)$")
_START = "===== passage de nuit"
_STEP = re.compile(r"^== (.+?) : python ")
_DONE = re.compile(r"termine \(code (-?\d+)\) en ([\d\s \xa0]+) s")
_KEEP = (b"===== passage de nuit", b"== ", b"termine (code")
CHUNK = 8 * 1024 * 1024
STORE_NAME = "nights.json"
STORE_KEEP = 90                          # nuits gardées dans `nights.json`
ARCHIVE_MAX_BYTES = 64 * 1024 * 1024     # une archive plus grosse (2,8 Go décompressés le 26/11) coûterait une demi-minute à l'affichage
MIN_MEDIAN_N = 3
SLOW_RATIO, SLOW_MIN_S = 1.5, 300        # « plus longue que d'habitude » : moitié en plus et au moins cinq minutes
_cache: dict = {}


def _scan(path: Path, start: int) -> tuple[list[str], int]:
    """Lignes utiles à partir de l'octet `start` ; renvoie aussi l'octet où reprendre (début de la dernière ligne incomplète)."""
    out: list[str] = []
    rest = b""
    pos = start
    with (gzip.open if path.suffix == ".gz" else open)(path, "rb") as f:
        f.seek(start)
        while True:
            block = f.read(CHUNK)
            if not block:
                break
            pos += len(block)
            block = rest + block
            lines = block.split(b"\n")
            rest = lines.pop()
            for raw in lines:
                if any(k in raw for k in _KEEP):
                    out.append(raw.replace(b"\x00", b"").decode("utf-8", errors="replace"))
    return out, pos - len(rest)


def _useful_lines(path: Path) -> list[str]:
    """Le journal ne fait que grandir entre deux rotations : on ne relit que la fin ajoutée depuis la dernière lecture (30 s pour 2,8 Go
    la première fois, une fraction de seconde ensuite). Un fichier plus petit qu'avant (rotation) est relu en entier."""
    size = path.stat().st_size
    seen = _cache.get("scan")
    if not seen or seen["path"] != str(path) or size < seen["offset"]:
        seen = {"path": str(path), "offset": 0, "lines": []}
    new, offset = _scan(path, seen["offset"])
    seen = {"path": str(path), "offset": offset, "lines": seen["lines"] + new}
    _cache["scan"] = seen
    return seen["lines"]


def parse_nights(lines: list[str], limit: int = 30) -> list[dict]:
    """`[{"started", "steps": [{"name", "start", "seconds", "code"}]}]`, les plus récentes en dernier (au plus `limit`)."""
    nights: list[dict] = []
    for raw in lines:
        m = _LINE.match(_clean(raw))
        if not m:
            continue
        when, text = m.group(1), m.group(2)
        if _START in text:
            nights.append({"started": when, "steps": []})
            continue
        if not nights:
            continue
        sm = _STEP.match(text)
        if sm:
            nights[-1]["steps"].append({"name": sm.group(1), "start": when, "seconds": None, "code": None})
            continue
        dm = _DONE.search(text)
        if dm and nights[-1]["steps"] and nights[-1]["steps"][-1]["code"] is None:
            step = nights[-1]["steps"][-1]
            step["code"] = int(dm.group(1))
            step["seconds"] = int(re.sub(r"\D", "", dm.group(2)) or 0)
    return nights[-limit:]


def _load_store(runs_dir: Path) -> dict:
    with contextlib.suppress(OSError, ValueError):
        data = json.loads((runs_dir / STORE_NAME).read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("nights"), list) and isinstance(data.get("archives"), list):
            return data
    return {"nights": [], "archives": []}


def _merged(runs_dir: Path, current: list[dict]) -> list[dict]:
    """Nuits du journal courant, des archives récentes (chacune lue une fois) et des lectures précédentes, dans l'ordre du temps. Une écriture
    impossible (dossier en lecture seule) laisse seulement tout relire la fois suivante."""
    store = _load_store(runs_dir)
    by_start = {n["started"]: n for n in store["nights"]}
    archives = list(store["archives"])
    for path in sorted(runs_dir.glob("nightly-*.log.gz")):
        if path.name in archives:
            continue
        with contextlib.suppress(OSError, EOFError):
            if path.stat().st_size <= ARCHIVE_MAX_BYTES:
                for night in parse_nights(_scan(path, 0)[0], STORE_KEEP):
                    by_start.setdefault(night["started"], night)
            archives.append(path.name)
    by_start.update({n["started"]: n for n in current})
    nights = [by_start[k] for k in sorted(by_start)][-STORE_KEEP:]
    updated = {"nights": nights, "archives": archives}
    if updated != store:
        with contextlib.suppress(OSError):
            tmp = runs_dir / f"{STORE_NAME}.{os.getpid()}.tmp"
            tmp.write_text(json.dumps(updated, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, runs_dir / STORE_NAME)
    return nights


def history(runs_dir: Path | None = None, limit: int = 30) -> list[dict]:
    """Les dernières nuits de ce PC, avec leur position dans la frise (`offset` et `seconds` de chaque étape en heures). Une étape sans ligne de
    fin (`cut`) dure jusqu'à la dernière prédiction journalisée, ou jusqu'à la dernière écriture du journal pour la nuit la plus récente."""
    runs_dir = runs_dir or repo_runs_dir()
    path = runs_dir / "nightly.log"
    try:
        st = path.stat()
    except OSError:
        return []
    key = (str(path), st.st_size, st.st_mtime_ns, limit)
    if _cache.get("key") != key:
        nights = _merged(runs_dir, parse_nights(_useful_lines(path), STORE_KEEP))
        _cache.update(key=key, value=_layout(nights, runs_dir, st.st_mtime)[-limit:])
    return _cache["value"]


def phase_medians(nights: list[dict], window: int = 30) -> list[dict]:
    """Chaque étape de la DERNIÈRE nuit face à la médiane des `window` nuits d'avant : `[{"name", "seconds", "median", "n", "ratio", "slow",
    "cut"}]`. Les étapes coupées n'entrent pas dans la médiane ; pas de médiane sous `MIN_MEDIAN_N` nuits."""
    if not nights:
        return []
    past: dict[str, list[int]] = {}
    for night in nights[:-1][-window:]:
        for s in night["steps"]:
            if s["code"] is not None and s["seconds"] is not None:
                past.setdefault(s["name"], []).append(s["seconds"])
    rows = []
    for s in nights[-1]["steps"]:
        known = past.get(s["name"], [])
        median = round(statistics.median(known)) if len(known) >= MIN_MEDIAN_N else None
        seconds = s["seconds"]
        ratio = round(seconds / median, 2) if median and seconds is not None else None
        slow = ratio is not None and ratio >= SLOW_RATIO and seconds - median >= SLOW_MIN_S
        rows.append({"name": s["name"], "seconds": seconds, "median": median, "n": len(known), "ratio": ratio, "slow": slow, "cut": s["cut"]})
    return rows


def _layout(nights: list[dict], runs_dir: Path, log_mtime: float) -> list[dict]:
    from patrick.system import night_report

    out = []
    spans = None
    for i, night in enumerate(nights):
        t0 = night_status._local(night["started"])
        steps = []
        for j, s in enumerate(night["steps"]):
            start = night_status._local(s["start"])
            seconds, cut = s["seconds"], s["code"] is None and j == len(night["steps"]) - 1
            if cut:
                if spans is None:
                    spans = night_report.session_spans(runs_dir)
                until = night_status._local(nights[i + 1]["started"]) if i + 1 < len(nights) else dt.datetime.max.replace(tzinfo=dt.UTC)
                seen = [min(last, until) for begun, last in spans if start <= begun < until]
                if i == len(nights) - 1:
                    seen.append(dt.datetime.fromtimestamp(log_mtime, dt.UTC))
                seconds = max(0, round((max(seen).astimezone(dt.UTC) - start.astimezone(dt.UTC)).total_seconds())) if seen else None
            elif seconds is not None:
                # Durée écrite par PowerShell en heure de montre : rétablie quand l'heure a changé pendant l'étape.
                end = night_status._local((dt.datetime.fromisoformat(s["start"]) + dt.timedelta(seconds=seconds)).strftime("%Y-%m-%d %H:%M:%S"))
                seconds += round(((start.utcoffset() or dt.timedelta()) - (end.utcoffset() or dt.timedelta())).total_seconds())
            steps.append({**s, "seconds": seconds, "cut": cut, "offset_h": round((start.astimezone(dt.UTC) - t0.astimezone(dt.UTC)).total_seconds() / 3600, 3),
                          "hours": round((seconds or 0) / 3600, 3), "failed": s["code"] not in (0, None)})
        total = max((s["offset_h"] + s["hours"] for s in steps), default=0.0)
        out.append({"started": night["started"], "steps": steps, "total_h": round(total, 2)})
    return out
