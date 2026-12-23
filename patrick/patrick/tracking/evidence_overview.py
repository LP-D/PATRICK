"""Trois lectures d'ensemble des preuves (lot J, 2026-12-23), affichées sur /sante-statistique. INFORMATIVES : aucune ne décide d'un duel, d'un
champion ou d'un fonds.

- `champion_shrinkage` (QT20) : AUC des champions rétrécies par classe et par horizon ;
- `live_shift` (QT21) : écart entre la précision du contrôle final et celle du réel, par horizon ;
- `duel_stream` (QT23) : les duels dans leur ordre d'arrivée, sous un contrôle en ligne des fausses découvertes.

Lecture seule ; les chiffres du contrôle final sont ceux déjà stockés, aucun modèle n'est réévalué."""
from __future__ import annotations

import json
import sqlite3
from collections import defaultdict

from patrick.config.target_label import split_run_label
from patrick.tracking import class_overview, live_edge, live_rows
from patrick.validation import feasibility
from patrick.validation.fdr import lord_plus_plus
from patrick.validation.winner_bias import auc_standard_error

DEFAULT_ROWS = 300            # taille d'un contrôle final sans ligne au registre d'accès (15 mois)
DUEL_ALPHA = 0.10
OTHER_CLASS = "other"


def _champions(conn: sqlite3.Connection, metric: str) -> list[tuple]:
    """`(cible, horizon, essai, mesure du contrôle final, lignes du contrôle final)` de chaque champion de direction."""
    rows_of = dict(conn.execute("SELECT run_id, MAX(n_rows) FROM holdout_access GROUP BY run_id"))      # lu d'un bloc : pas d'index sur run_id
    return [(target, horizon, trial, value, rows_of.get(run)) for target, horizon, trial, run, value in conn.execute(
        "SELECT c.target, c.horizon, c.trial_id, c.run_id, AVG(f.value) "
        "FROM champion c JOIN fold_metric f ON f.trial_id = c.trial_id AND f.split = 'holdout' AND f.metric = ? "
        "WHERE c.target NOT LIKE '%\\_\\_val' ESCAPE '\\' GROUP BY c.target, c.horizon, c.trial_id, c.run_id", (metric,))]


def champion_shrinkage(conn: sqlite3.Connection, class_of: dict[str, str]) -> list[dict]:
    """Une ligne par classe × horizon mesurable : effectif, moyenne, dispersion réelle, meilleure AUC brute et la même une fois rétrécie."""
    groups: dict[tuple[str, int], list[dict]] = defaultdict(list)
    for target, horizon, _trial, auc, n_rows in _champions(conn, "AUC_dir"):
        n = int(n_rows or DEFAULT_ROWS)
        if auc is None or not feasibility.is_measurable(n, horizon):
            continue
        half = feasibility.independent_blocks(n, horizon) / 2
        groups[(class_of.get(split_run_label(target)[0], OTHER_CLASS), int(horizon))].append(
            {"key": target, "auc": float(auc), "se": auc_standard_error(float(auc), half, half)})
    out = []
    for (cls, horizon), items in sorted(groups.items()):
        res = class_overview.shrink_auc(items)
        if res["mean"] is None:
            continue
        best = max(res["items"], key=lambda i: i["auc"])
        out.append({"class": cls, "horizon": horizon, "n": len(items), "mean": res["mean"], "tau": res["tau"], "best": best["key"],
                    "best_auc": best["auc"], "best_shrunk": best["shrunk"]})
    return out


def live_shift(conn: sqlite3.Connection) -> list[dict]:
    """Une ligne par horizon : les signaux réels des champions en titre (barres reconstituées exclues), contre la précision de leur contrôle final.

    Seulement les champions de la méthode 2 (ADR 0008) : avant elle, le contrôle final écartait les jours presque plats, que le réel juge ; les deux
    précisions ne portaient pas sur les mêmes jours."""
    same_days = {trial for (trial,) in conn.execute(
        "SELECT c.trial_id FROM champion c JOIN run r ON r.run_id = c.run_id WHERE json_extract(r.config_json, '$.validation.method_version') >= 2")}
    held = {trial: (int(h), float(acc)) for _t, h, trial, acc, _n in _champions(conn, "Acc_dir") if acc is not None and trial in same_days}
    rows: dict[int, list[tuple]] = defaultdict(list)
    if held:
        for trial, ts, hit in live_rows.fetch(conn, "ts, (y_pred >= 2) = (y_true >= 0.5)", held,
                                              "y_true IS NOT NULL AND y_pred IS NOT NULL AND COALESCE(live_backfill, 0) = 0"):
            horizon, acc = held[trial]
            rows[horizon].append((str(ts)[:10], hit, acc))
    return [live_edge.holdout_shift(rows[h], h) for h in sorted(rows)]


def duel_stream(conn: sqlite3.Connection, alpha: float = DUEL_ALPHA) -> dict:
    """Les duels archivés, du plus ancien au plus récent : p unilatérale du test de DeLong « le challenger classe mieux », seuil LORD++ du moment.

    Un duel sans test (d'avant le 04/12/2026, valeur exacte, trop peu de blocs) est compté à part : lui prêter p = 1 userait le budget."""
    tested, untested, won, kept = [], 0, 0, []
    for decided_at, target, horizon, raw in conn.execute(
            "SELECT decided_at, target, horizon, duel_json FROM model_archive WHERE role IN ('rejected_challenger', 'replaced_champion') "
            "AND duel_json IS NOT NULL ORDER BY decided_at, archive_id"):
        try:
            duel = json.loads(raw)
        except ValueError:
            continue
        test = duel.get("delong") or {}
        p, a, b = test.get("p_value"), test.get("auc_challenger"), test.get("auc_champion")
        if p is None or a is None or b is None:
            untested += 1
            continue
        tested.append({"decided_at": decided_at, "target": target, "horizon": int(horizon), "p_value": p / 2 if a > b else 1 - p / 2,
                       "challenger_won": duel.get("winner") == "challenger"})
    for duel, res in zip(tested, lord_plus_plus([d["p_value"] for d in tested], alpha), strict=True):
        duel.update({"level": res["level"], "discovery": res["discovery"]})
        won += duel["challenger_won"]
        if duel["discovery"] or duel["challenger_won"]:
            kept.append(duel)
    return {"alpha": alpha, "n_tested": len(tested), "n_untested": untested, "n_won": won, "n_discoveries": sum(d["discovery"] for d in tested),
            "n_won_and_discovered": sum(d["discovery"] and d["challenger_won"] for d in tested),
            "n_below_5pct": sum(d["p_value"] < 0.05 for d in tested), "next_level": lord_next_level(tested, alpha), "duels": kept[::-1][:30]}


def lord_next_level(tested: list[dict], alpha: float) -> float:
    """Le seuil qu'aurait le prochain duel."""
    return lord_plus_plus([d["p_value"] for d in tested] + [1.0], alpha)[-1]["level"]


def overview(conn: sqlite3.Connection, class_of: dict[str, str]) -> dict:
    shrinkage = champion_shrinkage(conn, class_of)
    return {"shrinkage": shrinkage, "cells": {(r["class"], r["horizon"]): r for r in shrinkage}, "classes": sorted({r["class"] for r in shrinkage}),
            "horizons": sorted({r["horizon"] for r in shrinkage}), "shift": live_shift(conn), "duels": duel_stream(conn),
            "min_effective": live_edge.MIN_EFFECTIVE}
