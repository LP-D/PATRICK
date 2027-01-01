"""Classement entre actifs des signaux réels, par horizon (page `/reel`, ADR 0060) : calcul pur dans `validation/cross_section.py`.

Trois scores sur les mêmes lignes : la P(hausse) du modèle de l'horizon ; la moyenne des P(hausse) de TOUS les horizons du même actif le
même jour (la formule de l'avis d'ensemble, `live_board`) ; la part de hausses passées de l'actif, référence sans modèle. Lecture seule :
la moyenne n'est jamais écrite dans `prediction.p_up`, que lisent le journal, la calibration, les duels et les fonds."""
from __future__ import annotations

import sqlite3
import threading

import pandas as pd

from patrick.system import interprocess_lock
from patrick.validation import cross_section

MIN_PAST = 250              # étiquettes passées en dessous desquelles un modèle n'a pas de référence
_MEMO: dict[tuple[str, int, str], float | None] = {}
_LOCK = threading.Lock()


def _past_rates(conn: sqlite3.Connection, first_day: dict[int, str]) -> dict[int, float]:
    """`{essai: part de hausses}` de son test et de son contrôle final, étiquettes déjà échues à `first_day` (date limite par essai). Une valeur
    ne change jamais : gardée en mémoire par base et par essai."""
    db = interprocess_lock.sqlite_file(conn)
    out = {}
    for trial_id, cutoff in first_day.items():
        key = (str(db), trial_id, cutoff)
        if db is None or key not in _MEMO:
            n, ups = conn.execute("SELECT COUNT(*), SUM(y_true >= 2) FROM prediction INDEXED BY sqlite_autoindex_prediction_1 "
                                  "WHERE trial_id = ? AND ts < ? AND split IN ('test', 'holdout') AND y_true IS NOT NULL", (trial_id, cutoff)).fetchone()
            rate = ups / n if n >= MIN_PAST else None
            if db is not None:
                with _LOCK:
                    _MEMO[key] = rate
        else:
            rate = _MEMO[key]
        if rate is not None:
            out[trial_id] = rate
    return out


def table(conn: sqlite3.Connection, signals: list[tuple], champions: dict[int, dict], min_assets: int = cross_section.MIN_ASSETS,
          min_side: int = cross_section.MIN_SIDE) -> list[dict]:
    """Une ligne par horizon mesurable. `signals` : `(essai, date, hausse réalisée ou None, P(hausse))` de tous les signaux réels, jugés ou non."""
    d = pd.DataFrame(signals, columns=["trial_id", "ts", "up", "model"])
    d["model"], d["up"] = pd.to_numeric(d["model"]), pd.to_numeric(d["up"])
    d = d.dropna(subset=["model"])
    if d.empty:
        return []
    d["day"] = d["ts"].astype(str).str[:10]
    d["target"] = d["trial_id"].map(lambda t: champions[t]["target"])
    d["horizon"] = d["trial_id"].map(lambda t: champions[t]["horizon"])
    group = d.groupby(["target", "day"])["model"]
    d["average"] = group.transform("mean").where(group.transform("size") >= 2)         # un seul horizon : rien à moyenner
    judged = d.dropna(subset=["up"])
    enough = judged.groupby(["horizon", "day"])["target"].transform("nunique") >= min_assets
    judged = judged[enough]
    if judged.empty:
        return []
    first = {}
    for trial_id, day in judged.groupby("trial_id")["day"].min().items():
        gap = int(1.5 * champions[trial_id]["horizon"]) + 5                              # `horizon` séances en jours de calendrier, au large
        first[int(trial_id)] = (pd.Timestamp(day) - pd.Timedelta(days=gap)).strftime("%Y-%m-%d")
    judged = judged.assign(up=(judged["up"] >= 0.5).astype(float), past=judged["trial_id"].map(_past_rates(conn, first)).astype(float))
    out = []
    for horizon, rows in judged.groupby("horizon"):
        res = cross_section.compare(rows, int(horizon), ["model", "average", "past"], "model", min_assets, min_side)
        if res is not None:
            out.append({"horizon": int(horizon), **res})
    return out
