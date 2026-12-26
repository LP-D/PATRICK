"""Extraction, en LECTURE SEULE, des prédictions stockées qui servent aux mesures du lot quant 2 (PC1 à PC25).

    python scripts/quant2_extraction.py <dossier de sortie> [--base CHEMIN]

Tirage au hasard (graine fixe) et non sur le score : un champion est choisi au holdout, le comparer à lui-même recalibré avantagerait la
version stockée. Trois tableaux : `panel` (un run au hasard par actif et horizon 1, 5, 20), `multi` (tous les runs des paires qui en ont au
moins trois, objectif « valeur » compris) et `classes` (holdouts dont les 4 probabilités sont stockées), `index` (CAC 40 et DAX avec leurs
composants), plus les cours `prices`."""
from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

HORIZONS = (1, 5, 20)
N_ASSETS = 120
SEED = 20261226
INDICES = {"^FCHI": ".PA", "^GDAXI": ".DE"}
COLS = "ts, split, y_true, y_class, p_up, p_cls0, p_cls1, p_cls2, p_cls3"


def label(f: pd.DataFrame) -> pd.Series:
    """Hausse réalisée : `y_true` porte la classe 0..3 dans les plis et le holdout, mais 0 ou 1 dans les lignes `live` (la classe y est `y_class`)."""
    return (f["y_true"].where(f["split"] != "live", f["y_class"]) >= 2).astype(float)


def rows_of(conn: sqlite3.Connection, trial_id: int, splits: tuple[str, ...]) -> pd.DataFrame:
    # « + » : sans lui, SQLite peut prendre l'index de `path_id` ou de `split` et relire des millions de lignes au lieu de la clé primaire.
    marks = ",".join("?" * len(splits))
    f = pd.read_sql_query(f"SELECT {COLS} FROM prediction WHERE trial_id = ? AND +path_id = -1 AND +split IN ({marks}) AND p_up IS NOT NULL "
                          "AND y_true IS NOT NULL AND live_backfill = 0", conn, params=(trial_id, *splits))
    f["ts"] = pd.to_datetime(f["ts"].astype(str).str[:10])
    f = f[(f["split"] != "live") | f["y_class"].notna()]
    f["up"] = label(f)
    return f.sort_values("ts").drop_duplicates(["split", "ts"], keep="last")


def collect(conn: sqlite3.Connection, runs: pd.DataFrame, splits: tuple[str, ...], min_test: int = 0) -> pd.DataFrame:
    out = []
    for r in runs.itertuples():
        f = rows_of(conn, int(r.trial_id), splits)
        if (f["split"] == "holdout").sum() < 60 or (f["split"] == "test").sum() < min_test:
            continue
        out.append(f.assign(trial=int(r.trial_id), target=r.target, asset=r.asset, horizon=int(r.horizon), algo=r.algo))
    return pd.concat(out, ignore_index=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--base", type=Path, default=Path.home() / ".patrick" / "patrick.db")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(f"file:{a.base.as_posix()}?mode=ro", uri=True, timeout=30)
    runs = pd.read_sql_query("SELECT r.run_id, r.target, r.horizon, t.trial_id, t.algo FROM run r JOIN trial t ON t.run_id = r.run_id "
                             "AND t.is_best = 1 WHERE r.status = 'done' ORDER BY r.run_id", conn)
    runs["asset"] = runs["target"].str.replace("__val", "", regex=False)
    rng = np.random.default_rng(SEED)
    pick = runs.iloc[rng.permutation(len(runs))]
    direction = pick[(pick["target"] == pick["asset"]) & pick["horizon"].isin(HORIZONS)].drop_duplicates(["asset", "horizon"])
    full = direction.groupby("asset")["horizon"].nunique()
    assets = rng.permutation(np.sort(full[full == len(HORIZONS)].index.to_numpy()))[:N_ASSETS]
    panel = collect(conn, direction[direction["asset"].isin(assets)], ("test", "holdout", "live"), 500)
    panel.to_parquet(a.out / "panel.parquet")
    counts = runs.groupby(["asset", "horizon"])["run_id"].transform("count")
    multi = collect(conn, runs[(counts >= 3) & runs["horizon"].isin(HORIZONS)], ("test", "holdout"), 500)
    multi.to_parquet(a.out / "multi.parquet")
    recent = runs[runs["horizon"].isin((1, 5, 10, 20))].iloc[::-1]
    have = [r for r in recent.itertuples() if conn.execute(
        "SELECT 1 FROM prediction WHERE trial_id = ? AND +split = 'holdout' AND p_cls0 IS NOT NULL LIMIT 1", (int(r.trial_id),)).fetchone()]
    classes = collect(conn, pd.DataFrame(have), ("holdout",))
    classes.to_parquet(a.out / "classes.parquet")

    # PC18 : un indice et ses composants, un run au hasard chacun, holdout et plis de test
    parts = []
    for index, suffix in INDICES.items():
        g = direction[(direction["asset"] == index) | direction["asset"].str.endswith(suffix)]
        parts.append(collect(conn, g[g["horizon"].isin((1, 5))], ("test", "holdout"), 500).assign(index_symbol=index))
    index = pd.concat(parts, ignore_index=True)
    index.to_parquet(a.out / "index.parquet")

    from patrick.data.store import DataStore

    store, prices = DataStore(str(a.base.parent / "store")), {}
    for s in sorted({*panel["asset"], *multi["asset"], *classes["asset"], *index["asset"], "^GSPC"}):
        try:
            prices[s] = store.load_price(s)
        except (FileNotFoundError, KeyError, OSError) as exc:
            print("cours absent", s, exc)
    long = pd.concat([v.rename("close").rename_axis("ts").reset_index().assign(asset=k) for k, v in prices.items()], ignore_index=True)
    long.to_parquet(a.out / "prices.parquet")
    for n, f in (("panel", panel), ("multi", multi), ("classes", classes), ("index", index)):
        print(n, len(f), "lignes", f["trial"].nunique(), "modèles", f["asset"].nunique(), "actifs", f.groupby("split").size().to_dict())
    print("cours", len(prices))


if __name__ == "__main__":
    main()
