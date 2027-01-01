"""Tableau de bord du résultat réel des champions (page `/reel`).

Tout part des prédictions quotidiennes (`split='live'`) des champions en titre :
- jugées (horizon écoulé) : part de bonnes directions par semaine, classe d'actifs, horizon et algorithme, toujours à côté de la
  stratégie naïve « toujours hausse » (la part de hausses réalisées) : un modèle qui fait 52 % quand 59 % des mouvements montent
  n'apporte rien ;
- biais de direction : part de hausses annoncées contre part de hausses réalisées, et ce qu'aurait donné un seuil de décision recalé
  sur le passé (MESURE SEULE : aucun signal n'est modifié) ;
- classement entre actifs, par horizon : le modèle seul, la moyenne des horizons et la part de hausses passées (`tracking/ranking.py`) ;
- avis d'ensemble : le dernier signal de chaque horizon d'une même cible, réunis en un avis.

Rappel : sur une ligne `live`, `y_true` est binaire (1 = hausse) ; `y_pred` est l'indice de classe (2 et 3 = hausse).
Lecture seule.
"""
from __future__ import annotations

import datetime as dt
import math
import sqlite3
from collections import defaultdict

from patrick.config.target_label import split_run_label
from patrick.config.targets import is_withdrawn_target
from patrick.core.clock import utc_today
from patrick.data.session_calendar import classify_asset_class
from patrick.tracking import live_rows, ranking

_CHUNK = 500
MIN_GROUP = 30               # jugements en dessous desquels une ligne de tableau n'est pas affichée
MIN_PAST = 200               # jugements passés d'une classe avant de recaler son seuil
CONSENSUS_DAYS = 10          # un signal plus vieux n'entre pas dans l'avis d'ensemble
Z95 = 1.96


def wilson(hits: int, n: int) -> tuple[float, float] | None:
    """Intervalle de Wilson à 95 % d'une proportion (les horizons qui se recouvrent le rendent optimiste : à lire comme un minimum)."""
    if n <= 0:
        return None
    p, z2 = hits / n, Z95 * Z95
    centre = (p + z2 / (2 * n)) / (1 + z2 / n)
    half = Z95 * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / (1 + z2 / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def _champions(conn: sqlite3.Connection) -> dict[int, dict]:
    out = {}
    for target, horizon, trial_id, algo in conn.execute(
            "SELECT champion.target, champion.horizon, champion.trial_id, trial.algo FROM champion "
            "LEFT JOIN trial ON trial.trial_id = champion.trial_id"):
        if is_withdrawn_target(target):
            continue                  # série macro : plus une cible, son « résultat réel » serait de la fausse information
        symbol = split_run_label(target)[0]
        out[int(trial_id)] = {"target": target, "symbol": symbol, "horizon": int(horizon), "algo": algo or "?",
                              "asset_class": classify_asset_class(symbol)}
    return out


def _rows(conn: sqlite3.Connection, trial_ids: list[int], where: str, params: tuple = ()) -> list[tuple]:
    return live_rows.fetch(conn, "ts, y_pred, y_true, p_up, p_up_calibrated", trial_ids, where, params)


def _stat(n: int, hits: int, ups: int, pred_ups: int) -> dict:
    ci = wilson(hits, n)
    return {"n": n, "hits": hits, "rate": hits / n if n else None, "ci_low": ci[0] if ci else None, "ci_high": ci[1] if ci else None,
            "up_rate": ups / n if n else None, "pred_up_rate": pred_ups / n if n else None,
            # ce que le modèle ajoute à « toujours hausse » ou « toujours baisse », la meilleure des deux
            "edge": (hits / n - max(ups / n, 1 - ups / n)) if n else None}


def _group(judged: list[dict], key) -> list[dict]:
    acc: dict = defaultdict(lambda: [0, 0, 0, 0])
    for row in judged:
        a = acc[key(row)]
        a[0] += 1
        a[1] += row["hit"]
        a[2] += row["up"]
        a[3] += row["pred_up"]
    return [{"key": k, **_stat(*v)} for k, v in acc.items()]


def _week(ts: str) -> str:
    day = dt.date.fromisoformat(str(ts)[:10])
    return (day - dt.timedelta(days=day.weekday())).isoformat()          # lundi de la semaine


def _bias_shadow(judged: list[dict]) -> dict | None:
    """Seuil de décision recalé, par classe d'actifs et de façon causale : chaque semaine, le seuil sur P(hausse) est celui qui, sur les
    semaines PASSÉES de la classe, aurait annoncé autant de hausses qu'il s'en est produit. Compare les bonnes directions avec ce seuil et
    avec le seuil d'origine, sur les mêmes lignes. Mesure seule."""
    rows = [r for r in judged if r["p_up"] is not None]
    by_class: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for row in rows:
        by_class[row["asset_class"]][row["week"]].append(row)
    n = base_hits = shadow_hits = 0
    for weeks in by_class.values():
        past: list[dict] = []
        for week in sorted(weeks):
            current = weeks[week]
            if len(past) >= MIN_PAST:
                share = sum(r["up"] for r in past) / len(past)
                scores = sorted(r["p_up"] for r in past)
                threshold = scores[min(len(scores) - 1, max(0, round((1 - share) * len(scores))))]
                for row in current:
                    n += 1
                    base_hits += row["hit"]
                    shadow_hits += int((row["p_up"] >= threshold) == bool(row["up"]))
            past += current
    if not n:
        return None
    return {"n": n, "rate": base_hits / n, "shadow_rate": shadow_hits / n, "gain": (shadow_hits - base_hits) / n}


def _consensus(conn: sqlite3.Connection, champions: dict[int, dict], today: dt.date) -> list[dict]:
    """Un avis par cible : moyenne de la P(hausse) du dernier signal de chaque horizon (à défaut, la part d'horizons haussiers)."""
    cutoff = (today - dt.timedelta(days=CONSENSUS_DAYS)).isoformat()
    latest: dict[int, tuple] = {}
    for trial_id, ts, y_pred, _y_true, p_up, calibrated in _rows(conn, list(champions), "ts >= ?", (cutoff,)):
        if trial_id not in latest or str(ts) > str(latest[trial_id][0]):
            latest[trial_id] = (ts, y_pred, p_up, calibrated)
    by_target: dict[str, list[tuple]] = defaultdict(list)
    uncalibrated: dict[str, int] = defaultdict(int)
    for trial_id, (ts, y_pred, p_up, calibrated) in latest.items():
        by_target[champions[trial_id]["target"]].append((champions[trial_id]["horizon"], ts, y_pred, p_up))
        if p_up is not None and not calibrated:
            uncalibrated[champions[trial_id]["target"]] += 1     # C33 : score brut, pas une probabilité calibrée
    out = []
    for target, signals in by_target.items():
        if len(signals) < 2:
            continue                                         # un seul horizon : pas un avis d'ensemble
        ups = sum(1 for _, _, y_pred, _ in signals if round(y_pred) >= 2)
        scores = [p for *_, p in signals if p is not None]
        score = sum(scores) / len(scores) if scores else ups / len(signals)
        out.append({"target": target, "asset_class": classify_asset_class(split_run_label(target)[0]), "n_horizons": len(signals), "n_up": ups,
                    "score": score, "direction": "UP" if score >= 0.5 else "DOWN",
                    "agreement": max(ups, len(signals) - ups) / len(signals),
                    "horizons": sorted(h for h, *_ in signals), "last": max(str(ts)[:10] for _, ts, *_ in signals),
                    "n_scores": len(scores), "n_uncalibrated": uncalibrated[target] if scores else 0})
    out.sort(key=lambda c: (-abs(c["score"] - 0.5), c["target"]))
    return out


def consensus_of(conn: sqlite3.Connection, target: str, today: dt.date | None = None) -> dict | None:
    """L'avis d'ensemble d'une seule cible (fiche d'un actif), ou None avec moins de deux horizons récents."""
    own = {t: m for t, m in _champions(conn).items() if m["target"] == target}
    found = _consensus(conn, own, today or utc_today()) if len(own) > 1 else []
    return found[0] if found else None


def _holdout_accuracy(conn: sqlite3.Connection, trial_ids: list[int]) -> dict[int, tuple[int, int]]:
    """`{trial_id: (bonnes directions, lignes)}` du holdout (4 classes : hausse = classe >= 2)."""
    out: dict[int, tuple[int, int]] = {}
    ids = sorted(trial_ids)
    for start in range(0, len(ids), _CHUNK):
        chunk = ids[start:start + _CHUNK]
        for trial_id, hits, n in conn.execute(
                "SELECT trial_id, SUM(CASE WHEN (y_pred >= 2) = (y_true >= 2) THEN 1 ELSE 0 END), COUNT(*) "
                "FROM prediction INDEXED BY sqlite_autoindex_prediction_1 "
                f"WHERE trial_id IN ({','.join('?' for _ in chunk)}) AND split = 'holdout' AND y_true IS NOT NULL AND y_pred IS NOT NULL "
                "GROUP BY trial_id", chunk):
            out[int(trial_id)] = (int(hits or 0), int(n))
    return out


def _gaps(conn: sqlite3.Connection, judged: list[dict], champions: dict[int, dict]) -> list[dict]:
    """D29 : par champion d'au moins `MIN_GROUP` jugements réels, exactitude directionnelle réelle contre celle de son holdout. Trié par
    écart (le réel le plus en dessous du holdout d'abord) : un écart durable signale une fuite, un régime qui a changé, ou un holdout chanceux."""
    by_trial: dict[int, list[int]] = defaultdict(lambda: [0, 0])
    for row in judged:
        acc = by_trial[row["trial_id"]]
        acc[0] += row["hit"]
        acc[1] += 1
    hold = _holdout_accuracy(conn, [t for t, (_h, n) in by_trial.items() if n >= MIN_GROUP])
    out = []
    for trial_id, (hits, n) in by_trial.items():
        if n < MIN_GROUP or trial_id not in hold or not hold[trial_id][1]:
            continue
        h_hits, h_n = hold[trial_id]
        live_rate, hold_rate = hits / n, h_hits / h_n
        meta = champions[trial_id]
        ci = wilson(hits, n)
        out.append({"target": meta["target"], "symbol": meta["symbol"], "horizon": meta["horizon"], "algo": meta["algo"], "n": n,
                    "live_rate": live_rate, "holdout_rate": hold_rate, "holdout_n": h_n, "gap": live_rate - hold_rate,
                    # le holdout est hors de l'intervalle à 95 % du réel : l'écart n'est probablement pas du hasard
                    "significant": bool(ci and not ci[0] <= hold_rate <= ci[1])})
    return sorted(out, key=lambda r: r["gap"])


def board(conn: sqlite3.Connection, today: dt.date | None = None) -> dict:
    """Tout ce que la page `/reel` affiche. `judged` : effectif total ; chaque tableau ne garde que les lignes d'au moins `MIN_GROUP`
    jugements (les semaines sont toutes gardées)."""
    today = today or utc_today()
    champions = _champions(conn)
    judged, signals = [], []
    for trial_id, ts, y_pred, y_true, p_up, _calibrated in _rows(conn, list(champions), ""):
        signals.append((trial_id, ts, y_true, p_up))
        if y_true is None:
            continue                                         # pas encore jugé : ne sert qu'à la moyenne des horizons du même jour
        meta = champions[trial_id]
        up, pred_up = int(float(y_true) >= 0.5), int(round(y_pred) >= 2)
        judged.append({**meta, "trial_id": trial_id, "week": _week(ts), "up": up, "pred_up": pred_up, "hit": int(up == pred_up), "p_up": p_up})

    def table(key, keep_all: bool = False) -> list[dict]:
        rows = [r for r in _group(judged, key) if keep_all or r["n"] >= MIN_GROUP]
        return sorted(rows, key=lambda r: str(r["key"]) if keep_all else -r["n"])

    total = _group(judged, lambda r: "all")
    return {"n_champions": len(champions), "n_models_judged": len({(r["target"], r["horizon"]) for r in judged}),
            "total": total[0] if total else _stat(0, 0, 0, 0),
            "by_week": table(lambda r: r["week"], keep_all=True), "by_class": table(lambda r: r["asset_class"]),
            "by_horizon": sorted(table(lambda r: r["horizon"]), key=lambda r: r["key"]), "by_algo": table(lambda r: r["algo"]),
            "bias": _bias_shadow(judged), "ranking": ranking.table(conn, signals, champions), "consensus": _consensus(conn, champions, today), "gaps": _gaps(conn, judged, champions)}
