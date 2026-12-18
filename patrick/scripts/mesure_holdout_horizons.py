"""Taille et contenu du holdout et des plis de test, par horizon : les mesures de l'ADR 0045 (juger les modèles aux horizons longs).

LECTURE SEULE (`mode=ro`) : sans risque pendant qu'un worker tourne. Quelques minutes sur la base réelle.

    python scripts/mesure_holdout_horizons.py [chemin de patrick.db, par défaut celle de `paths.db_path()`] [horizon long, défaut 252]

1. Pour le meilleur essai de chaque run terminé : lignes du holdout, blocs indépendants (lignes / horizon : deux étiquettes voisines
   partagent h - 1 jours de rendement), holdout à une seule direction, holdout sous `forecast_tests.MIN_BLOCKS` blocs (DeLong et
   Diebold-Mariano n'y sont pas calculés), lignes et blocs des plis de test walk-forward.
2. À l'horizon long, sur les étiquettes des plis de test (dernier run de direction de chaque cible) : part des fenêtres de L lignes
   consécutives qui n'ont qu'une direction, et accord entre la dernière étiquette du dernier pli et celles du holdout.
3. À l'horizon long : issues des duels, champions, règles de fonds et p-values de Diebold-Mariano.
"""
from __future__ import annotations

import collections
import json
import sqlite3
import statistics
import sys
from pathlib import Path

from patrick.core import paths
from patrick.validation.forecast_tests import MIN_BLOCKS

UP = (2, 3)                       # classes de hausse (UP_FAIBLE, UP_FORT)
WINDOWS = (63, 126, 252, 378, 504, 756)


def _is_value(column: str) -> str:
    """Condition SQL : le run est de valeur exacte (`symbole__val`, ADR 0029)."""
    return f"{column} LIKE '%\\_\\_val' ESCAPE '\\'"


def _one_direction(n: int, n_up: int) -> bool:
    return n > 0 and n_up in (0, n)


def _counts(conn: sqlite3.Connection, trial_id: int) -> dict[str, list[tuple[int, int, int]]]:
    """`{split: [(pli, lignes, hausses)]}` pour `test` et `holdout`. `+split` : clé primaire plutôt que `idx_pred_split` (voir
    `tracking/history.evaluation_sizes`)."""
    out: dict[str, list[tuple[int, int, int]]] = collections.defaultdict(list)
    for split, fold, n, n_up in conn.execute(
            "SELECT split, fold_index, COUNT(*), SUM(y_true IN (2, 3)) FROM prediction WHERE trial_id = ? "
            "AND +split IN ('test', 'holdout') GROUP BY split, fold_index", (trial_id,)):
        out[split].append((fold, n, n_up or 0))
    return out


def by_horizon(conn: sqlite3.Connection) -> None:
    runs = conn.execute("SELECT r.horizon, t.trial_id FROM run r JOIN trial t ON t.run_id = r.run_id AND t.is_best = 1 "
                        "WHERE r.status = 'done'").fetchall()
    rows: dict[int, list[dict]] = collections.defaultdict(list)
    for horizon, trial_id in runs:
        counts = _counts(conn, trial_id)
        ho = counts.get("holdout", [])
        rows[horizon].append({"ho_n": sum(n for _, n, _ in ho), "ho_up": sum(u for _, _, u in ho), "test": counts.get("test", [])})
    print(f"1. Holdout et plis de test par horizon (meilleur essai de chaque run terminé ; seuil des tests : {MIN_BLOCKS} blocs)")
    print("   h | runs | avec holdout | lignes min/méd/max | blocs méd | 1 direction | sous le seuil | blocs des plis méd | plis à 1 direction")
    for h in sorted(rows):
        rs = rows[h]
        ho = [r for r in rs if r["ho_n"] > 0]
        wf = [r for r in rs if r["test"]]
        folds = [f for r in wf for f in r["test"]]
        n_ho = sorted(r["ho_n"] for r in ho)
        span = f"{n_ho[0]}/{n_ho[len(n_ho) // 2]}/{n_ho[-1]}" if n_ho else "-"
        blocks = f"{statistics.median(r['ho_n'] / h for r in ho):.2f}" if ho else "-"
        one = f"{100 * sum(_one_direction(r['ho_n'], r['ho_up']) for r in ho) / len(ho):.0f} %" if ho else "-"
        below = f"{100 * sum(r['ho_n'] / h < MIN_BLOCKS for r in ho) / len(ho):.0f} %" if ho else "-"
        wf_blocks = f"{statistics.median(sum(n for _, n, _ in r['test']) / h for r in wf):.1f}" if wf else "-"
        wf_one = f"{100 * sum(_one_direction(n, u) for _, n, u in folds) / len(folds):.0f} %" if folds else "-"
        print(f"   {h} | {len(rs)} | {len(ho)} | {span} | {blocks} | {one} | {below} | {wf_blocks} | {wf_one}")


def long_horizon(conn: sqlite3.Connection, horizon: int) -> None:
    latest: dict[str, int] = {}
    for target, trial_id in conn.execute(
            f"SELECT r.target, t.trial_id FROM run r JOIN trial t ON t.run_id = r.run_id AND t.is_best = 1 "
            f"WHERE r.status = 'done' AND r.horizon = ? AND NOT ({_is_value('r.target')}) ORDER BY r.started_at", (horizon,)):
        latest[target] = trial_id
    shares: dict[int, list[float]] = {w: [] for w in WINDOWS}
    agree: list[float] = []
    for trial_id in latest.values():
        folds: dict[int, list[bool]] = collections.defaultdict(list)
        holdout: list[bool] = []
        for split, fold, y in conn.execute("SELECT split, fold_index, y_true FROM prediction WHERE trial_id = ? "
                                           "AND +split IN ('test', 'holdout') ORDER BY ts", (trial_id,)):
            (folds[fold] if split == "test" else holdout).append(y in UP)
        for w in WINDOWS:
            total = one = 0
            for seq in folds.values():
                for start in range(0, len(seq) - w + 1, 5):
                    window = seq[start:start + w]
                    total += 1
                    one += all(window) or not any(window)
            if total:
                shares[w].append(one / total)
        if holdout and folds:
            last = folds[max(folds)][-1]
            agree.append(sum(v == last for v in holdout) / len(holdout))
    print(f"\n2. h{horizon}, étiquettes des plis de test du dernier run de direction de {len(latest)} cibles")
    for w in WINDOWS:
        if shares[w]:
            print(f"   fenêtre de {w} lignes ({w / horizon:.2f} bloc) : {100 * statistics.mean(shares[w]):.0f} % à une seule direction "
                  f"({len(shares[w])} cibles)")
    if agree:
        print(f"   dernière étiquette du dernier pli = étiquette du holdout : {100 * statistics.mean(agree):.0f} % des lignes en moyenne "
              f"({len(agree)} cibles)")


def usage(conn: sqlite3.Connection, horizon: int) -> None:
    print(f"\n3. h{horizon} : duels, champions, fonds, Diebold-Mariano")
    print("   duels :", conn.execute("SELECT decision, COUNT(*) FROM duel_outcome WHERE horizon = ? GROUP BY decision ORDER BY 2 DESC",
                                     (horizon,)).fetchall())
    print("   champions (direction, valeur exacte) :", conn.execute(
        f"SELECT SUM(NOT ({_is_value('target')})), SUM({_is_value('target')}) FROM champion WHERE horizon = ?",
        (horizon,)).fetchone())
    trial_horizon = dict(conn.execute("SELECT t.trial_id, r.horizon FROM trial t JOIN run r ON r.run_id = t.run_id"))
    rules = [json.loads(cfg or "{}") for (cfg,) in conn.execute("SELECT config_json FROM fund_rule")]
    at_h = [r for r in rules if trial_horizon.get(r.get("trial_id")) == horizon]
    print(f"   règles de fonds sur un modèle h{horizon} : {len(at_h)} sur {len(rules)} (actives : {sum(not r.get('retired_on') for r in at_h)})")
    for table in ("dm_result", "dm_brier_result"):
        n, with_p = conn.execute(f"SELECT COUNT(*), SUM(x.p_value IS NOT NULL) FROM {table} x JOIN run r ON r.run_id = x.run_id "
                                 "WHERE r.horizon = ?", (horizon,)).fetchone()
        print(f"   {table} : {n} lignes, {with_p or 0} avec une p-value")


def main(db_path: str, horizon: int = 252) -> int:
    conn = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
    try:
        by_horizon(conn)
        long_horizon(conn, horizon)
        usage(conn, horizon)
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else paths.db_path(), int(sys.argv[2]) if len(sys.argv) > 2 else 252))
