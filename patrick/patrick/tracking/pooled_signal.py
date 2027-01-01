"""Signal regroupé par paire cible-horizon : lecture des prédictions du holdout, test, enregistrement (`pooled_signal`, migration 0049).

Calcul pur dans `validation/pooled_signal.py` ; ici seulement l'accès à la base. Lecture seule sur les prédictions : seules les lignes du
HOLDOUT (15 derniers mois, jamais vus à l'entraînement ni au choix du modèle) entrent, une série par run (son meilleur essai). Les runs
suspects (cible macro retirée, change d'avant l'alignement 2, score impossible) n'y entrent pas."""
from __future__ import annotations

import sqlite3

import pandas as pd

from patrick.data.session_calendar import classify_asset_class
from patrick.tracking import db as trackdb
from patrick.validation import pooled_signal as core

ALPHA = 0.10
MIN_BASE = 250              # étiquettes passées nécessaires pour mesurer le taux de hausse d'avant
REFRESH_DAYS = 7.0          # âge au-delà duquel `refresh_if_stale` recalcule (les holdouts ne bougent qu'avec de nouveaux runs)


def _good_run_ids(conn: sqlite3.Connection) -> dict[str, tuple[str, int]]:
    """`{run_id: (cible, horizon)}` des runs terminés, non archivés et non suspects."""
    return {r["run_id"]: (r["target"], int(r["horizon"])) for r in trackdb.list_all_runs(conn)
            if r["status"] == "done" and not r["suspect"] and r["horizon"]}


def holdout_pairs(conn: sqlite3.Connection) -> dict[tuple[str, int], dict]:
    """`{(cible, horizon): {"frames": [P(hausse) par run], "y": direction réelle, "run_ids": [...], "base_rate": taux de
    hausse d'avant}}` sur le holdout."""
    good = _good_run_ids(conn)
    if not good:
        return {}
    trials: dict[tuple[str, int], int] = {}
    rows = pd.read_sql_query(
        "SELECT t.run_id AS run_id, t.trial_id AS trial_id, p.ts AS ts, p.y_true AS y_true, p.p_up AS p_up "
        "FROM trial t JOIN prediction p ON p.trial_id = t.trial_id "
        "WHERE t.is_best = 1 AND p.split = 'holdout' AND p.p_up IS NOT NULL", conn)
    rows = rows[rows.run_id.isin(good)]
    out: dict[tuple[str, int], dict] = {}
    for run_id, group in rows.groupby("run_id"):
        key = good[run_id]
        group = group.drop_duplicates("ts").set_index(pd.to_datetime(group.drop_duplicates("ts").ts))
        entry = out.setdefault(key, {"frames": [], "ys": [], "run_ids": []})
        entry["frames"].append(group.p_up.astype(float))
        entry["ys"].append((group.y_true >= 2).astype(int))
        entry["run_ids"].append(run_id)
        trials[key] = max(trials.get(key, 0), int(group.trial_id.iloc[0]))
    for key, entry in out.items():                  # direction réelle d'une date : vote des runs (identique pour une cible brute)
        entry["y"] = (pd.concat(entry.pop("ys"), axis=1).mean(axis=1) >= 0.5).astype(int)
        entry["base_rate"] = _base_rate(conn, trials[key], entry["y"].index.min(), key[1])
    return out


def _base_rate(conn: sqlite3.Connection, trial_id: int, first: pd.Timestamp, horizon: int) -> float | None:
    """Taux de hausse de la cible AVANT le holdout : étiquettes du split `test` déjà échues à sa première date (`horizon` séances valent moins de
    `1,5 x horizon + 5` jours de calendrier). None sous `MIN_BASE` étiquettes : le test part alors de 0,5."""
    cutoff = (first - pd.Timedelta(days=int(1.5 * horizon) + 5)).strftime("%Y-%m-%d")
    n, ups = conn.execute("SELECT COUNT(*), SUM(y_true >= 2) FROM prediction INDEXED BY sqlite_autoindex_prediction_1 "
                          "WHERE trial_id = ? AND split = 'test' AND ts < ? AND y_true IS NOT NULL", (trial_id, cutoff)).fetchone()
    return ups / n if n >= MIN_BASE else None


def compute_all(conn: sqlite3.Connection, alpha: float = ALPHA) -> list[dict]:
    """Teste chaque paire puis corrige l'ensemble (Benjamini-Hochberg) ; renvoie une ligne par paire testable."""
    results: dict[str, dict] = {}
    for (target, horizon), entry in holdout_pairs(conn).items():
        res = core.test_pair(entry["frames"], entry["y"], horizon, entry["base_rate"])
        if res["n_dates"] >= core.MIN_DATES:
            results[f"{target}|{horizon}"] = {"target": target, "horizon": horizon, **res}
    adjusted = core.adjust(results, alpha=alpha)
    return sorted(adjusted.values(), key=lambda r: (r["q_value"] is None, r["q_value"] if r["q_value"] is not None else 1.0))


def save(conn: sqlite3.Connection, rows: list[dict]) -> None:
    with conn:
        conn.execute("DELETE FROM pooled_signal")
        conn.executemany(
            "INSERT INTO pooled_signal (target, horizon, n_runs, n_dates, auc, auc_run_mean, p_value, q_value, significant) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(r["target"], r["horizon"], r["n_runs"], r["n_dates"], _num(r["auc"]), _num(r["auc_run_mean"]), _num(r["p_value"]),
              r["q_value"], int(r["significant"])) for r in rows])


def refresh_if_stale(conn: sqlite3.Connection, max_age_days: float = REFRESH_DAYS) -> dict:
    """Recalcule la table quand elle est vide ou plus vieille que `max_age_days` : la Synthèse et les cartes de lots la lisent, et elle
    n'était écrite que par une commande à lancer à la main (vide le 2026-11-13, pour 3 375 champions). `{"refreshed", "n_pairs",
    "n_significant"}`. Le calcul ne fait que lire ; l'écriture est une transaction courte."""
    row = conn.execute("SELECT COUNT(*), MIN(computed_at) FROM pooled_signal").fetchone()
    if row[0]:
        age = conn.execute("SELECT julianday('now') - julianday(?)", (row[1],)).fetchone()[0]
        if age is not None and age < max_age_days:
            return {"refreshed": False, "n_pairs": int(row[0]), "n_significant": None}
    rows = compute_all(conn)
    if rows:                                         # rien de testable : on garde l'ancienne mesure plutôt qu'une table vide
        save(conn, rows)
    return {"refreshed": bool(rows), "n_pairs": len(rows), "n_significant": sum(1 for r in rows if r["significant"])}


def _num(value):
    return None if value is None or pd.isna(value) else float(value)


def load(conn: sqlite3.Connection) -> list[dict]:
    cur = conn.execute("SELECT target, horizon, n_runs, n_dates, auc, auc_run_mean, p_value, q_value, significant, computed_at "
                       "FROM pooled_signal ORDER BY q_value IS NULL, q_value, target, horizon")
    return [dict(zip(("target", "horizon", "n_runs", "n_dates", "auc", "auc_run_mean", "p_value", "q_value", "significant", "computed_at"),
                     row, strict=True)) for row in cur]


def class_summary(rows: list[dict]) -> list[dict]:
    """Par classe d'actifs : paires testées, paires significatives (BH), AUC regroupée moyenne. Plus forte AUC d'abord."""
    by_class: dict[str, list[dict]] = {}
    for row in rows:
        target = row["target"].split("__alpha_")[0]
        by_class.setdefault(classify_asset_class(target), []).append(row)
    out = []
    for key, items in by_class.items():
        aucs = [r["auc"] for r in items if r["auc"] is not None]
        out.append({"class": key, "n_pairs": len(items), "n_significant": sum(1 for r in items if r["significant"]),
                    "auc": sum(aucs) / len(aucs) if aucs else None})
    return sorted(out, key=lambda c: (c["auc"] is None, -(c["auc"] or 0.0)))


def summary(conn: sqlite3.Connection) -> dict | None:
    """Pour la Synthèse : `{n_tested, n_significant, alpha, computed_at, classes}` ou `None` si jamais calculé."""
    rows = load(conn)
    if not rows:
        return None
    return {"n_tested": sum(1 for r in rows if r["p_value"] is not None), "n_significant": sum(1 for r in rows if r["significant"]),
            "alpha": ALPHA, "computed_at": rows[0]["computed_at"], "classes": class_summary(rows)}


HEATMAP_MAX_TARGETS = 40


def heatmap(rows: list[dict], max_targets: int = HEATMAP_MAX_TARGETS) -> dict:
    """D10 (24/11) : grille cible x horizon de l'AUC regroupée. Les cibles qui ont au moins une paire significative (BH) d'abord, puis les
    plus fortes AUC, au plus `max_targets` ; classées par classe d'actifs. `{"horizons", "rows": [{"target", "class", "cells": {h: row}}]}`."""
    by_target: dict[str, dict[int, dict]] = {}
    for r in rows:
        by_target.setdefault(r["target"], {})[int(r["horizon"])] = r
    def rank(item):
        cells = item[1].values()
        best = max((c["auc"] or 0.0) for c in cells)
        return (not any(c["significant"] for c in cells), -best)
    kept = sorted(by_target.items(), key=rank)[:max_targets]
    horizons = sorted({h for _t, cells in kept for h in cells})
    out = [{"target": t, "class": classify_asset_class(t.split("__alpha_")[0]), "cells": cells} for t, cells in kept]
    out.sort(key=lambda r: (r["class"], r["target"]))
    return {"horizons": horizons, "rows": out, "n_targets": len(by_target)}

