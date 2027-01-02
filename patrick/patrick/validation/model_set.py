"""Ensemble de confiance de modèles et test SPA de Hansen sur une paire cible × horizon (FO1 et FO2 du 25/11).

Une paire a souvent des dizaines de runs ; le champion est le meilleur d'entre eux au holdout, donc le gagnant d'une course : son avance
peut n'être que du bruit. Deux lectures, sur les pertes de Brier de P(hausse) au holdout, dates communes à tous les candidats :

- **MCS** (Model Confidence Set, Hansen-Lunde-Nason 2011) : l'ensemble des modèles qu'on ne peut PAS distinguer statistiquement du
  meilleur, au seuil `size` (10 %). Un MCS de 12 modèles dit que le champion n'a rien de spécial parmi eux ; un MCS d'un seul modèle dit
  que son avance tient. Le fonds peut moyenner les probabilités de l'ensemble au lieu de parier sur un seul.
- **SPA** (Superior Predictive Ability, Hansen 2005) : « le MEILLEUR des candidats bat-il vraiment la référence, compte tenu de TOUS ceux
  qu'on a essayés ? ». La référence est le pile ou face (P(hausse) = 0,5) : une probabilité qui ne bat pas 0,5 en Brier n'apporte rien.
  p-value « consistante » de Hansen ; sous 5 %, au moins un modèle bat vraiment le hasard, après la recherche entière.

Tout est calculé à la demande sur les prédictions déjà stockées (aucun entraînement, aucune lecture du holdout comptée comme sélection :
c'est une lecture diagnostique). Bootstrap stationnaire par blocs (les pertes d'un horizon h se chevauchent : bloc = max(h, 5)).
"""
from __future__ import annotations

import sqlite3

import numpy as np
import pandas as pd

MAX_MODELS = 25
MIN_OBS = 40


def candidate_losses(conn: sqlite3.Connection, target: str, horizon: int, split: str = "holdout", max_models: int = MAX_MODELS) -> pd.DataFrame:
    """Pertes de Brier (P(hausse) contre hausse réalisée) de l'essai retenu de chaque run terminé de la paire, sur les dates communes.

    Colonnes = identifiants de run (les plus récents d'abord, au plus `max_models`), lignes = dates."""
    runs = [r[0] for r in conn.execute(
        "SELECT r.run_id FROM run r JOIN trial t ON t.run_id = r.run_id AND t.is_best = 1 "
        "WHERE r.target = ? AND r.horizon = ? AND r.status = 'done' ORDER BY r.started_at DESC LIMIT ?", (target, horizon, max_models))]
    series = {}
    for run_id in runs:
        rows = conn.execute(
            "SELECT p.ts, p.y_true, p.p_up FROM prediction p JOIN trial t ON t.trial_id = p.trial_id AND t.is_best = 1 "
            "WHERE t.run_id = ? AND p.split = ? AND p.p_up IS NOT NULL AND p.y_true IS NOT NULL", (run_id, split)).fetchall()
        if len(rows) < MIN_OBS:
            continue
        frame = pd.DataFrame(rows, columns=["ts", "y", "p"])
        frame["ts"] = frame["ts"].astype(str).str[:10]
        frame = frame.drop_duplicates("ts", keep="last").set_index("ts")
        up = (frame["y"].astype(float) >= 2).astype(float)
        series[run_id] = (frame["p"].astype(float) - up) ** 2
    if not series:
        return pd.DataFrame()
    losses = pd.DataFrame(series).dropna()
    return losses.sort_index()


def _benchmark_loss(conn: sqlite3.Connection, target: str, horizon: int, index: pd.Index, split: str) -> pd.Series:
    """Perte du pile ou face (P = 0,5) : 0,25 à chaque date, quelle que soit l'issue."""
    return pd.Series(0.25, index=index)


def evaluate(conn: sqlite3.Connection, target: str, horizon: int, *, split: str = "holdout", size: float = 0.10, reps: int = 1000,
             seed: int = 0) -> dict:
    """`{n_models, n_obs, champion_run, mcs: {included, pvalues}, spa: {p_consistent, p_lower, p_upper, best}, up_rate, reason}`."""
    from arch.bootstrap import MCS, SPA

    losses = candidate_losses(conn, target, horizon, split)
    champion = conn.execute("SELECT run_id FROM champion WHERE target = ? AND horizon = ?", (target, horizon)).fetchone()
    out: dict = {"target": target, "horizon": int(horizon), "split": split, "n_models": int(losses.shape[1]), "n_obs": len(losses),
                 "champion_run": champion[0] if champion else None, "mcs": None, "spa": None, "up_rate": None, "reason": None}
    if losses.shape[1] < 2 or len(losses) < MIN_OBS:
        out["reason"] = (f"{losses.shape[1]} modèle(s) avec au moins {MIN_OBS} prédictions communes au {split} : "
                         "il en faut deux pour comparer")
        return out
    block = max(int(horizon), 5)
    mcs = MCS(losses.to_numpy(), size=size, reps=reps, block_size=block, method="R", bootstrap="stationary", seed=seed)
    mcs.compute()
    cols = list(losses.columns)
    included = sorted(cols[i] for i in mcs.included)
    pvals = {cols[int(i)]: float(p) for i, p in mcs.pvalues["Pvalue"].items()}
    out["mcs"] = {"size": size, "included": included, "pvalues": pvals,
                  "mean_loss": {c: float(losses[c].mean()) for c in cols}, "champion_in": (champion[0] in included) if champion else None}
    bench = _benchmark_loss(conn, target, horizon, losses.index, split)
    spa = SPA(bench.to_numpy(), losses.to_numpy(), reps=reps, block_size=block, bootstrap="stationary", studentize=True, seed=seed)
    spa.compute()
    pv = spa.pvalues
    best = cols[int(np.argmin(losses.mean().to_numpy()))]
    out["spa"] = {"benchmark": "pile ou face (P = 0,5)", "p_consistent": float(pv["consistent"]), "p_lower": float(pv["lower"]),
                  "p_upper": float(pv["upper"]), "best": best, "best_loss": float(losses[best].mean()), "benchmark_loss": 0.25}
    out["up_rate"] = against_up_rate(conn, target, horizon, losses, split)
    return out


def against_up_rate(conn: sqlite3.Connection, target: str, horizon: int, losses: pd.DataFrame, split: str = "holdout") -> dict | None:
    """VF12 (2027-01-01) : quels modèles battent le taux de hausse, connu avant le contrôle final, et pas seulement le pile ou face ?

    Romano-Wolf (`multiplicity.romano_wolf`), à côté du SPA et sans rien y changer : sur une série qui monte souvent, annoncer toujours le
    taux de hausse suffit à battre 0,5. Référence de chaque modèle : la part de hausses de ses propres plis de test. None si elle manque ou
    si les blocs indépendants sont trop peu nombreux."""
    from patrick.validation.multiplicity import romano_wolf

    rates = {}
    for run_id in losses.columns:
        row = conn.execute("SELECT AVG(p.y_true >= 2) FROM prediction p JOIN trial t ON t.trial_id = p.trial_id AND t.is_best = 1 "
                           "WHERE t.run_id = ? AND p.split IN ('test', 'test_path') AND p.y_true IS NOT NULL", (run_id,)).fetchone()
        if row[0] is not None:
            rates[run_id] = float(row[0])
    if not rates:
        return None
    runs = list(rates)
    up = candidate_p_up(conn, target, horizon, runs[:1], split)["_up"].reindex(losses.index)
    gains = pd.DataFrame({r: (rates[r] - up) ** 2 - losses[r] for r in runs})
    res = romano_wolf(gains.to_numpy(), horizon)
    if not np.isfinite(res["p_adjusted"]).all():
        return None
    return {"rates": rates, "p_adjusted": dict(zip(runs, map(float, res["p_adjusted"]), strict=True)),
            "winners": [r for r, won in zip(runs, res["rejected"], strict=True) if won]}


def candidate_p_up(conn: sqlite3.Connection, target: str, horizon: int, run_ids: list[str], split: str = "holdout") -> pd.DataFrame:
    """P(hausse) de l'essai retenu de chaque run de `run_ids`, dates communes (colonnes = runs), plus la colonne `_up` (hausse réalisée)."""
    series, up = {}, None
    for run_id in run_ids:
        rows = conn.execute(
            "SELECT p.ts, p.y_true, p.p_up FROM prediction p JOIN trial t ON t.trial_id = p.trial_id AND t.is_best = 1 "
            "WHERE t.run_id = ? AND p.split = ? AND p.p_up IS NOT NULL AND p.y_true IS NOT NULL", (run_id, split)).fetchall()
        if not rows:
            continue
        frame = pd.DataFrame(rows, columns=["ts", "y", "p"])
        frame["ts"] = frame["ts"].astype(str).str[:10]
        frame = frame.drop_duplicates("ts", keep="last").set_index("ts")
        series[run_id] = frame["p"].astype(float)
        up = (frame["y"].astype(float) >= 2).astype(float) if up is None else up.combine_first((frame["y"].astype(float) >= 2).astype(float))
    if not series or up is None:
        return pd.DataFrame()
    out = pd.DataFrame(series).dropna()
    out["_up"] = up.reindex(out.index)
    return out.dropna().sort_index()


def ensemble_comparison(conn: sqlite3.Connection, target: str, horizon: int, *, split: str = "holdout", size: float = 0.10,
                        reps: int = 500, seed: int = 0) -> dict:
    """I25 (200 idées, 2026-12-11) : la moyenne des P(hausse) des modèles du MCS contre le champion seul, sur les dates communes.

    Lecture diagnostique, comme `evaluate` : le MCS est calculé sur le même échantillon que la comparaison (le gain de la moyenne y est
    donc flatté, comme l'avance du champion). Renvoie Brier et AUC de direction des deux, ou `reason`."""
    from sklearn.metrics import roc_auc_score

    res = evaluate(conn, target, horizon, split=split, size=size, reps=reps, seed=seed)
    out = {"target": target, "horizon": int(horizon), "n_members": 0, "reason": res.get("reason")}
    mcs, champion = res.get("mcs"), res.get("champion_run")
    if not mcs or not champion:
        out["reason"] = out["reason"] or "pas de champion ou pas de MCS"
        return out
    members = list(mcs["included"])
    out["n_members"] = len(members)
    frame = candidate_p_up(conn, target, horizon, sorted({*members, champion}), split)
    if frame.empty or champion not in frame or len(frame) < MIN_OBS or frame["_up"].nunique() < 2:
        out["reason"] = "dates communes insuffisantes"
        return out
    up = frame["_up"].to_numpy()
    avg = frame[[m for m in members if m in frame]].mean(axis=1).to_numpy()
    champ = frame[champion].to_numpy()
    out.update({"n_obs": len(frame), "champion_in": champion in members,
                "brier_champion": float(np.mean((champ - up) ** 2)), "brier_ensemble": float(np.mean((avg - up) ** 2)),
                "auc_champion": float(roc_auc_score(up, champ)), "auc_ensemble": float(roc_auc_score(up, avg))})
    return out
