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
from collections.abc import Iterable
from dataclasses import dataclass

from patrick.config.target_label import split_run_label
from patrick.config.targets import is_withdrawn_target
from patrick.core.clock import utc_today
from patrick.core.direction_classes import is_up
from patrick.data.session_calendar import classify_asset_class
from patrick.tracking import live_rows, ranking

_CHUNK = 500
MIN_GROUP = 30               # jugements en dessous desquels une ligne de tableau n'est pas affichée
MIN_PAST = 200               # jugements passés d'une classe avant de recaler son seuil
CONSENSUS_DAYS = 10          # un signal plus vieux n'entre pas dans l'avis d'ensemble
Z95 = 1.96
WEEK_DAYS = 5                # séances d'un bloc
MIN_BLOCKS = 4               # semaines nécessaires pour mesurer leur dispersion


def wilson(hits: float, n: float, z: float = Z95) -> tuple[float, float] | None:
    """Intervalle de Wilson d'une proportion (95 % par défaut) sur `n` jugements INDÉPENDANTS (nombre effectif, pas forcément entier)."""
    if n <= 0:
        return None
    p, z2 = hits / n, z * z
    centre = (p + z2 / (2 * n)) / (1 + z2 / n)
    half = z * math.sqrt(max(p * (1 - p), 0.0) / n + z2 / (4 * n * n)) / (1 + z2 / n)
    return max(0.0, centre - half), min(1.0, centre + half)


# QT2 (25/12, ADR 0053) : les actifs montent et baissent ensemble et les horizons se recouvrent. Sur le nombre de lignes, l'intervalle « à 95 % »
# ne contenait la vraie valeur que 43 à 79 % du temps (`scripts/live_interval_study.py`). L'incertitude se lit donc entre SEMAINES.
@dataclass
class Block:
    """Jugements d'une semaine : effectif, bonnes directions, somme des horizons (séances)."""
    n: int = 0
    hits: int = 0
    horizons: int = 0


def week_blocks(rows: Iterable[tuple]) -> dict:
    """`{semaine: Block}` à partir de `(semaine, juste 0/1, horizon)`."""
    out: dict = defaultdict(Block)
    for week, hit, horizon in rows:
        block = out[week]
        block.n += 1
        block.hits += hit
        block.horizons += horizon
    return dict(sorted(out.items()))


def _t95(df: float) -> float:
    from scipy import stats

    return float(stats.t.ppf(0.975, max(1.0, df)))


def _few_weeks(p: float, n: int, weeks: int, horizon: float) -> tuple[float, float] | None:
    """Trop peu de semaines pour mesurer leur dispersion : au plus un jugement indépendant par horizon écoulé (`live_edge`, `n_eff`)."""
    n_eff = min(float(n), max(1.0, weeks * WEEK_DAYS / max(1.0, horizon)))
    return wilson(p * n_eff, n_eff)


def block_interval(blocks: dict) -> tuple[float, float] | None:
    """Intervalle à 95 % de la part de bonnes directions, par blocs de semaines : variance d'un rapport entre blocs, avec les covariances de
    Newey-West jusqu'à l'horizon moyen (deux semaines voisines partagent des séances), ramenée à un nombre effectif de jugements (jamais plus
    que de lignes) ; quantile de Student sur le nombre de blocs indépendants."""
    n = sum(b.n for b in blocks.values())
    if not n:
        return None
    p, horizon = sum(b.hits for b in blocks.values()) / n, sum(b.horizons for b in blocks.values()) / n
    if len(blocks) < MIN_BLOCKS:
        return _few_weeks(p, n, len(blocks), horizon)
    gaps = [b.hits - p * b.n for b in blocks.values()]
    lags = min(math.ceil(horizon / WEEK_DAYS), len(gaps) - 1)
    var = sum(g * g for g in gaps)
    for k in range(1, lags + 1):
        var += 2 * (1 - k / (lags + 1)) * sum(a * b for a, b in zip(gaps[k:], gaps, strict=False))
    var = max(var, 0.0) / (n * n)
    n_eff = min(float(n), p * (1 - p) / var) if var > 0 else float(n)
    even = n * n / sum(b.n ** 2 for b in blocks.values())                 # semaines de même poids : une semaine à peine jugée ne compte pas pour une
    return wilson(p * max(n_eff, 1.0), max(n_eff, 1.0), _t95(even / (1 + horizon / WEEK_DAYS) - 1))


def between_weeks(blocks: dict) -> tuple[float, int]:
    """`(variance entre semaines de la part de bonnes directions, nombre de semaines)`, hasard du tirage de chaque semaine déduit."""
    n, weeks = sum(b.n for b in blocks.values()), len(blocks)
    size = n - sum(b.n ** 2 for b in blocks.values()) / n if n else 0.0
    if size <= 0:
        return 0.0, weeks
    p = sum(b.hits for b in blocks.values()) / n
    spread = sum(b.n * (b.hits / b.n - p) ** 2 for b in blocks.values())
    return max(0.0, (spread - (weeks - 1) * p * (1 - p)) / size), weeks


def week_interval(block: Block, spread: tuple[float, int]) -> tuple[float, float] | None:
    """Intervalle à 95 % d'UNE semaine : une semaine seule ne dit pas combien ses jugements dépendent les uns des autres, on prend la dispersion
    mesurée entre toutes les semaines (`between_weeks`)."""
    if not block.n:
        return None
    p, (between, weeks) = block.hits / block.n, spread
    if weeks < MIN_BLOCKS:
        return _few_weeks(p, block.n, 1, block.horizons / block.n)
    base = max(p * (1 - p), 1.0 / (4 * block.n))
    n_eff = max(1.0, base / (between + base / block.n))
    return wilson(p * n_eff, n_eff, _t95(weeks - 1))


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


def _stat(n: int, hits: int, ups: int, pred_ups: int, ci: tuple[float, float] | None = None) -> dict:
    return {"n": n, "hits": hits, "rate": hits / n if n else None, "ci_low": ci[0] if ci else None, "ci_high": ci[1] if ci else None,
            "up_rate": ups / n if n else None, "pred_up_rate": pred_ups / n if n else None,
            # ce que le modèle ajoute à « toujours hausse » ou « toujours baisse », la meilleure des deux
            "edge": (hits / n - max(ups / n, 1 - ups / n)) if n else None}


def _blocks(rows: Iterable[dict]) -> dict:
    return week_blocks((r["week"], r["hit"], r["horizon"]) for r in rows)


def _by_week(judged: list[dict]) -> list[dict]:
    blocks = _blocks(judged)
    spread = between_weeks(blocks)
    return _group(judged, lambda r: r["week"], lambda key, _rows: week_interval(blocks[key], spread))


def _group(judged: list[dict], key, interval=lambda _key, rows: block_interval(_blocks(rows))) -> list[dict]:
    acc: dict = defaultdict(lambda: [0, 0, 0, 0])
    members: dict = defaultdict(list)
    for row in judged:
        members[key(row)].append(row)
        a = acc[key(row)]
        a[0] += 1
        a[1] += row["hit"]
        a[2] += row["up"]
        a[3] += row["pred_up"]
    return [{"key": k, **_stat(n, hits, up, pred_up, interval(k, members[k]))} for k, (n, hits, up, pred_up) in acc.items()]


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
        ups = sum(1 for _, _, y_pred, _ in signals if is_up(y_pred))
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
    rows_of: dict[int, list[dict]] = defaultdict(list)
    for row in judged:
        rows_of[row["trial_id"]].append(row)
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
        ci = block_interval(_blocks(rows_of[trial_id]))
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
        up, pred_up = int(float(y_true) >= 0.5), int(is_up(y_pred))
        judged.append({**meta, "trial_id": trial_id, "week": _week(ts), "up": up, "pred_up": pred_up, "hit": int(up == pred_up), "p_up": p_up})

    def table(key) -> list[dict]:
        return sorted((r for r in _group(judged, key) if r["n"] >= MIN_GROUP), key=lambda r: -r["n"])

    total = _group(judged, lambda r: "all")
    return {"n_champions": len(champions), "n_models_judged": len({(r["target"], r["horizon"]) for r in judged}),
            "total": total[0] if total else _stat(0, 0, 0, 0),
            "by_week": sorted(_by_week(judged), key=lambda r: r["key"]), "by_class": table(lambda r: r["asset_class"]),
            "by_horizon": sorted(table(lambda r: r["horizon"]), key=lambda r: r["key"]), "by_algo": table(lambda r: r["algo"]),
            "bias": _bias_shadow(judged), "ranking": ranking.table(conn, signals, champions), "consensus": _consensus(conn, champions, today), "gaps": _gaps(conn, judged, champions)}
