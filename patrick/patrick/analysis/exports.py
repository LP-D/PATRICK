"""Exports de l'analyse d'un run : prédictions et courbes d'équité en CSV (colonnes numériques et dates seulement, jamais de texte libre),
données de toutes les sections pour un rapport HTML autonome."""
from __future__ import annotations

import contextlib
import csv
import io
import sqlite3

import numpy as np

from patrick.analysis import frames, sec_perf
from patrick.analysis import stats_core as sc
from patrick.analysis.context import Ctx
from patrick.analysis.registry import SECTIONS, get_frame


def _fmt(v) -> str:
    if v is None:
        return ""
    if isinstance(v, (float, np.floating)):
        return "" if not np.isfinite(v) else repr(round(float(v), 8))
    return str(v)


PREDICTION_COLUMNS = ["date", "split", "fold", "path", "true_class", "pred_class", "true_up", "pred_up", "confidence", "p_up",
                      "p_up_calibrated", "forward_return", "correct"]


def predictions_csv(conn: sqlite3.Connection, run_id: str, trial_id: int | None = None) -> str | None:
    """Toutes les prédictions stockées de l'essai retenu (ou de `trial_id`), avec la classe réelle, la direction, la confiance, P(hausse)
    et le rendement futur réalisé quand le niveau de la cible est connu. `correct` : la direction prédite est la direction réelle."""
    fr = frames.load_frame(conn, run_id, trial_id)
    if fr is None:
        return None
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(PREDICTION_COLUMNS)
    for r in fr.df.sort_values(["ts", "path"], kind="mergesort").itertuples(index=False):
        resolved = r.ut == r.ut
        w.writerow([r.ts.strftime("%Y-%m-%d"), r.split_name, r.fold, r.path, _fmt(r.yt), _fmt(r.yp), _fmt(r.ut), int(bool(r.up)), _fmt(r.conf),
                    _fmt(r.p_up), _fmt(r.p_cal), _fmt(r.ret), (int((r.ut >= 0.5) == bool(r.up)) if resolved else "")])
    return out.getvalue()


def predictions_parquet(conn: sqlite3.Connection, run_id: str, trial_id: int | None = None) -> bytes | None:
    """D43 (200 idées, 2026-12-08) : les mêmes colonnes que `predictions_csv`, en Parquet (types conservés : dates, entiers, flottants,
    valeurs manquantes en nul) pour pandas, polars ou DuckDB."""
    import numpy as np
    import pandas as pd

    fr = frames.load_frame(conn, run_id, trial_id)
    if fr is None:
        return None
    d = fr.df.sort_values(["ts", "path"], kind="mergesort")
    resolved = d["ut"].notna()
    correct = pd.array(np.where(resolved, ((d["ut"] >= 0.5) == d["up"].astype(bool)).astype(int), 0), dtype="Int8")
    correct[~resolved.to_numpy()] = pd.NA
    table = pd.DataFrame({
        "date": pd.to_datetime(d["ts"]).dt.normalize(), "split": d["split_name"].astype(str), "fold": d["fold"], "path": d["path"],
        "true_class": d["yt"], "pred_class": d["yp"], "true_up": d["ut"], "pred_up": d["up"].astype(bool).astype("int8"),
        "confidence": d["conf"], "p_up": d["p_up"], "p_up_calibrated": d["p_cal"], "forward_return": d["ret"], "correct": correct,
    })
    buf = io.BytesIO()
    table.to_parquet(buf, index=False)
    return buf.getvalue()


def equity_csv(conn: sqlite3.Connection, run_id: str, cost_bps: float = 5.0) -> str | None:
    """Rendements quotidiens bruts, rotation et valeur nette des trois stratégies simulées (long/court, long/à plat, achat-garde)."""
    fr = frames.load_frame(conn, run_id)
    if fr is None or fr.levels is None:
        return None
    d = fr.df[fr.df["split_name"].isin(["test", "holdout", "live"])]
    d = Ctx(conn, fr, {}).one_path(d).sort_values("ts", kind="mergesort")
    strat = sec_perf.build_strategies(fr, d)
    if strat is None:
        return None
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    head = ["date"]
    for s in sec_perf.STRATEGIES:
        head += [f"{s}_gross", f"{s}_turnover", f"{s}_net", f"{s}_equity_net"]
    w.writerow(head)
    nets = {s: sec_perf._net(strat[s], cost_bps) for s in sec_perf.STRATEGIES}
    eqs = {s: sc.equity_from_returns(nets[s].to_numpy()) for s in sec_perf.STRATEGIES}
    for i, t in enumerate(strat["dates"]):
        row = [t.strftime("%Y-%m-%d")]
        for s in sec_perf.STRATEGIES:
            row += [_fmt(strat[s]["gross"].iloc[i]), _fmt(strat[s]["turn"].iloc[i]), _fmt(nets[s].iloc[i]), _fmt(eqs[s][i])]
        w.writerow(row)
    return out.getvalue()


def all_sections(conn: sqlite3.Connection, run_id: str, db_key: str = "") -> dict | None:
    """Données de chaque section (paramètres par défaut) : alimente le rapport HTML autonome. Une section en échec est omise (le rapport
    affiche « indisponible »), les autres restent."""
    fr = get_frame(conn, run_id, None, db_key)
    if fr is None:
        return None
    out = {}
    for name, fn in SECTIONS.items():
        if name == "paths" and not fr.is_cpcv:
            continue
        with contextlib.suppress(Exception):          # une section en échec ne doit pas empêcher l'export des autres
            out[name] = sc.jsonable(fn(Ctx(conn, fr, {})))
    return out
