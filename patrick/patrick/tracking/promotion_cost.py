"""VF21 (2027-01-01) : minutes de calcul dépensées pour chaque champion remplacé, par famille de modèles essayée.

Un lancement (job) entraîne ses modèles puis les oppose au champion en place, horizon par horizon ; l'issue est dans `duel_outcome` depuis le
15/11/2026. Sa durée, veille et pauses déduites, est partagée à parts égales entre ses horizons ; seuls les horizons où un duel a eu lieu
comptent (une première promotion ne remplace personne). Un modèle battu est effacé : on ne connaît donc pas SA famille, seulement les
familles que le lancement a essayées ensemble, et c'est ce qui regroupe ici. Lecture seule."""
from __future__ import annotations

import json
import sqlite3
from collections import defaultdict

import numpy as np

from patrick.config.defaults import ALL_DL_ALGOS
from patrick.tracking.eta import active_seconds, load_idle, parse_utc

WON, LOST = "challenger_wins", "champion_wins"
N_BOOT = 2000


def _kind(algos: list[str]) -> str:
    deep = [a in ALL_DL_ALGOS for a in algos]
    return "réseaux" if all(deep) else "mélange" if any(deep) else "arbres et classiques"


def summary(jobs: list[dict], seed: int = 0) -> dict:
    """`{n_jobs, duels, wins, minutes, per_win, lo, hi}` de lancements `{minutes, duels, wins}`. Intervalle à 95 % en retirant au sort les
    LANCEMENTS : les horizons d'un même lancement gagnent ou perdent ensemble. `hi` None quand trop de tirages n'ont aucune victoire."""
    minutes, wins = np.array([j["minutes"] for j in jobs], dtype=float), np.array([j["wins"] for j in jobs], dtype=float)
    out = {"n_jobs": len(jobs), "duels": int(sum(j["duels"] for j in jobs)), "wins": int(wins.sum()), "minutes": float(minutes.sum()),
           "per_win": float(minutes.sum() / wins.sum()) if wins.sum() else None, "lo": None, "hi": None}
    if len(jobs) < 10 or not wins.sum():
        return out
    pick = np.random.default_rng(seed).integers(0, len(jobs), (N_BOOT, len(jobs)))
    total = wins[pick].sum(axis=1)
    ratio = np.divide(minutes[pick].sum(axis=1), total, out=np.full(N_BOOT, np.inf), where=total > 0)
    lo, hi = np.quantile(ratio, [0.025, 0.975], method="higher")
    return {**out, "lo": float(lo), "hi": float(hi) if np.isfinite(hi) else None}


def measure(conn: sqlite3.Connection) -> dict:
    """`{"total", "by_kind": [...], "by_algos": [...]}`, du moins cher au plus cher par champion remplacé."""
    idle = load_idle(conn)
    jobs: list[dict] = []
    for raw, started_at, finished_at, n, wins, losses in conn.execute(
            "SELECT j.config_json, j.started_at, j.finished_at, COUNT(*), SUM(d.decision = ?), SUM(d.decision = ?) "
            "FROM duel_outcome d JOIN job j ON j.job_id = d.job_id GROUP BY d.job_id", (WON, LOST)):
        start, end = parse_utc(started_at), parse_utc(finished_at)
        models = (json.loads(raw or "{}") or {}).get("models")
        algos = sorted(models.get("algos") or []) if isinstance(models, dict) else []
        duels = wins + losses
        if start is None or end is None or not algos or not duels:
            continue
        jobs.append({"algos": " + ".join(algos), "kind": _kind(algos), "duels": duels, "wins": wins,
                     "minutes": active_seconds(start, end, idle) / 60 * duels / n})

    def grouped(key: str) -> list[dict]:
        acc: dict[str, list[dict]] = defaultdict(list)
        for job in jobs:
            acc[job[key]].append(job)
        rows = [{"key": k, **summary(v)} for k, v in acc.items()]
        return sorted(rows, key=lambda r: (r["per_win"] is None, r["per_win"] or 0.0))
    return {"total": summary(jobs), "by_kind": grouped("kind"), "by_algos": grouped("algos")}
