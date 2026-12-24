"""IM13 : bibliothèque de stratégies personnelles, nommées et versionnées.

    <racine de données>/strategylab/library.json
    {"version": 1, "strategies": [{"id", "name", "created", "updated", "versions": [{"v": 1, "at", "note", "spec", "run_id"}]}]}

Enregistrer sous un nom déjà pris ajoute une version ; une description identique à la dernière version n'en ajoute pas. Une version n'est jamais
modifiée après coup, sauf `run_id` : l'étude qui en montre le résultat, ajoutée si elle manquait (elle peut avoir été supprimée depuis). `spec` est la
description complétée par `service.normalise`. Écriture atomique ; un fichier illisible n'est jamais écrasé.
"""
from __future__ import annotations

import json
import secrets
import threading
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from patrick.core import paths
from patrick.strategylab import metrics, service

MAX_STRATEGIES = 200
MAX_VERSIONS = 50
MAX_COMPARED = 3
_lock = threading.Lock()


def library_path() -> Path:
    return paths.data_root() / "strategylab" / "library.json"


def _read() -> list[dict]:
    path = library_path()
    if not path.is_file():
        return []
    try:
        return json.loads(path.read_text(encoding="utf-8"))["strategies"]
    except (json.JSONDecodeError, OSError, KeyError, TypeError) as exc:
        raise service.StudyError(f"Bibliothèque illisible ({path.name}) : elle n'a pas été modifiée.") from exc


def _store(strategies: list[dict]) -> None:
    from patrick.strategylab import jobs
    jobs._write(library_path(), {"version": 1, "strategies": strategies})


def _without_name(spec: dict) -> dict:
    return {k: v for k, v in spec.items() if k != "name"}


def listing() -> list[dict]:
    """Stratégies de la plus récemment modifiée à la plus ancienne, avec leurs versions mais sans les descriptions."""
    rows = [{**s, "versions": [{k: v for k, v in ver.items() if k != "spec"} for ver in s["versions"]]} for s in _read()]
    return sorted(rows, key=lambda s: s["updated"], reverse=True)


def save(name: str, spec: dict, note: str = "", run_id: str | None = None) -> dict:
    """Nouvelle stratégie, ou nouvelle version si le nom existe (sans tenir compte des majuscules). `added` dit si une version a été ajoutée."""
    name = str(name or "").strip()[:80]
    if not name:
        raise service.StudyError("Donnez un nom à la stratégie.")
    spec = service.normalise(spec)
    service.compile_strategy(spec)                                          # une description invalide n'entre pas dans la bibliothèque
    now = datetime.now(UTC).isoformat(timespec="seconds")
    with _lock:
        strategies = _read()
        found = next((s for s in strategies if s["name"].casefold() == name.casefold()), None)
        if found and _without_name(found["versions"][-1]["spec"]) == _without_name(spec):
            if run_id and found["versions"][-1].get("run_id") != run_id:
                found["versions"][-1]["run_id"] = run_id
                _store(strategies)
            return {"id": found["id"], "v": found["versions"][-1]["v"], "added": False}
        if found is None:
            if len(strategies) >= MAX_STRATEGIES:
                raise service.StudyError(f"Au plus {MAX_STRATEGIES} stratégies enregistrées.")
            found = {"id": secrets.token_hex(6), "name": name, "created": now, "versions": []}
            strategies.append(found)
        if len(found["versions"]) >= MAX_VERSIONS:
            raise service.StudyError(f"Au plus {MAX_VERSIONS} versions par stratégie : enregistrez sous un autre nom.")
        v = found["versions"][-1]["v"] + 1 if found["versions"] else 1
        found["versions"].append({"v": v, "at": now, "note": str(note or "").strip()[:200], "spec": spec, "run_id": run_id})
        found["updated"] = now
        _store(strategies)
        return {"id": found["id"], "v": v, "added": True}


def load(strategy_id: str, v: int | None = None) -> dict | None:
    """Description d'une version (la dernière par défaut)."""
    found = next((s for s in _read() if s["id"] == strategy_id), None)
    if found is None:
        return None
    version = found["versions"][-1] if v is None else next((x for x in found["versions"] if x["v"] == v), None)
    return None if version is None else {"id": found["id"], "name": found["name"], **version}


def delete(strategy_id: str) -> None:
    with _lock:
        strategies = _read()
        kept = [s for s in strategies if s["id"] != strategy_id]
        if len(kept) == len(strategies):
            raise service.StudyError("Stratégie inconnue.")
        _store(kept)


# ------------------------------------------------------------------------------------------------- comparaison (AF14)
def _flat(spec: dict, prefix: str = "") -> dict[str, str]:
    """Réglages mis à plat (`costs.commission`) pour ne montrer que ceux qui diffèrent."""
    out: dict[str, str] = {}
    for k, v in spec.items():
        if isinstance(v, dict) and k != "rules":
            out.update(_flat(v, f"{prefix}{k}."))
        elif k == "membership":
            out[k] = f"{len(v or [])} lignes"
        else:
            out[prefix + k] = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return out


def compare(results: list[dict]) -> dict:
    """Deux ou trois études superposées sur leurs SEULES dates communes, base 100 au premier jour commun, et leurs réglages différents.

    Les courbes enregistrées sont échantillonnées (au plus 1 500 points) : la pire baisse est lue sur ces points, elle peut manquer un creux de
    quelques séances. Le rendement annualisé est exact."""
    if not 2 <= len(results) <= MAX_COMPARED:
        raise service.StudyError(f"Choisissez deux ou {MAX_COMPARED} études.")
    curves = [pd.Series(r["series"]["equity"], index=pd.DatetimeIndex(r["series"]["dates"]), dtype=float).dropna() for r in results]
    start, end = max(c.index[0] for c in curves), min(c.index[-1] for c in curves)
    if (end - start).days < 30:
        raise service.StudyError("Ces études ont moins d'un mois de dates communes.")
    index = pd.DatetimeIndex(sorted(set().union(*(c.index for c in curves))))
    index = index[(index >= start) & (index <= end)]
    rows = []
    for r, c in zip(results, curves, strict=True):
        c = c.reindex(index.union(c.index)).interpolate(method="time").reindex(index)
        rows.append({"name": r["spec"].get("name") or "", "values": [float(v) for v in 100 * c / c.iloc[0]], "total_return": float(c.iloc[-1] / c.iloc[0] - 1),
                     "cagr": metrics.cagr(c), "max_dd": float(metrics.drawdown(c).min())})
    flats = [_flat({k: v for k, v in r["spec"].items() if k != "name"}) for r in results]
    keys = [k for k in dict.fromkeys(k for f in flats for k in f) if len({f.get(k) for f in flats}) > 1]
    return {"start": index[0].date().isoformat(), "end": index[-1].date().isoformat(), "dates": [d.date().isoformat() for d in index], "rows": rows,
            "differences": [{"key": k, "values": [f.get(k) for f in flats]} for k in keys]}
