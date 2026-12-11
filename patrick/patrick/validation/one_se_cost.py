"""A40 (200 idées, 2026-12-11) : coût (ou gain) de la règle d'une erreur type (ADR 0006) mesuré sur les balayages réels.

Le tableau du balayage d'un run (`<nom>_leaderboard.csv`, une ligne par configuration et par pli de test) permet un choix HORS
échantillon sans rien relancer : on choisit sur les plis 1 à K-1, une fois avec le maximum de la moyenne, une fois avec la règle 1-SE
(`Leaderboard.best(one_se=True)`, la même fonction que le pipeline), et on juge les deux choix sur le pli K, que ni l'un ni l'autre n'a
vu. Le holdout ne sert pas : seul le modèle exporté y a des prédictions, celui que la règle n'a pas retenu n'en a pas."""
from __future__ import annotations

import math
from collections.abc import Iterable

import numpy as np
import pandas as pd

from patrick.pipeline.leaderboard import DEFAULT_GROUP_COLS, Leaderboard

SCORED = ("AUC_dir", "Brier_up", "F1_dir")


def _scored(ev: pd.DataFrame, cols: list[str], pick: dict) -> dict | None:
    """Scores, sur le pli jugé, de la configuration `pick` ; None si elle n'y figure pas."""
    mask = np.ones(len(ev), dtype=bool)
    for c in cols:
        mask &= (ev[c] == pick[c]).to_numpy()
    row = ev[mask]
    return None if row.empty else {m: float(row[m].iloc[0]) for m in SCORED if m in row.columns and pd.notna(row[m].iloc[0])}


def held_out_picks(board: pd.DataFrame, metric: str = "AUC_dir") -> list[dict]:
    """Par horizon du tableau : les deux choix (maximum, 1-SE) faits sur les plis sauf le dernier, et leurs scores sur le dernier."""
    out = []
    if board.empty or metric not in board.columns or "fold" not in board.columns:
        return out
    for horizon, df in board.groupby("horizon") if "horizon" in board.columns else [(None, board)]:
        df = df.dropna(subset=[metric])
        folds = sorted(df["fold"].unique())
        if len(folds) < 3:
            continue
        last = folds[-1]
        sel, ev = df[df["fold"] != last], df[df["fold"] == last]
        cols = [c for c in DEFAULT_GROUP_COLS if c in df.columns]
        board_sel = Leaderboard()
        board_sel.rows = sel.to_dict("records")
        plain = board_sel.best(metric=metric, group_cols=tuple(cols), one_se=False)
        parsim = board_sel.best(metric=metric, group_cols=tuple(cols), one_se=True)
        if plain is None or parsim is None:
            continue

        a, b = _scored(ev, cols, plain), _scored(ev, cols, parsim)
        if a is None or b is None or metric not in a or metric not in b:
            continue
        out.append({"horizon": horizon, "n_configs": int(sel.groupby(cols).ngroups), "same": all(plain[c] == parsim[c] for c in cols),
                    "plain_N": plain.get("N"), "one_se_N": parsim.get("N"),
                    **{f"plain_{m}": a.get(m) for m in SCORED}, **{f"one_se_{m}": b.get(m) for m in SCORED}})
    return out


def summarize(picks: Iterable[dict], metric: str = "AUC_dir") -> dict:
    """Écart 1-SE moins maximum sur le pli jugé : moyenne et IC à 95 % (loi normale), médiane, part des cas où la règle fait mieux,
    sur tous les choix et sur ceux où les deux règles diffèrent."""
    frame = pd.DataFrame(list(picks))
    if frame.empty:
        return {"n": 0}
    out: dict = {"n": len(frame), "share_same": float(frame["same"].mean())}
    diff_frame = frame[~frame["same"]]
    out["n_different"] = len(diff_frame)
    out["median_N"] = {"plain": float(frame["plain_N"].median()), "one_se": float(frame["one_se_N"].median())}
    for m in SCORED:
        a, b = f"plain_{m}", f"one_se_{m}"
        if a not in diff_frame.columns or diff_frame.empty:
            continue
        d = (diff_frame[b] - diff_frame[a]).dropna()
        if d.empty:
            continue
        better = (d < 0) if m == "Brier_up" else (d > 0)
        se = float(d.std(ddof=1) / math.sqrt(len(d))) if len(d) > 1 else float("nan")
        out[m] = {"mean": float(d.mean()), "ci95": (float(d.mean() - 1.96 * se), float(d.mean() + 1.96 * se)), "median": float(d.median()),
                  "share_one_se_better": float(better.mean()), "share_tied": float((d == 0).mean()),
                  "mean_over_all": float(d.sum() / len(frame))}
    return out
