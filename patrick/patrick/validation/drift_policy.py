"""Drift alert policy (decided 2026-09-26, docs/ops/politique-derive.md).

One action per (target, horizon), from what is stored (feature PSIs of the
latest measurement, resolved live calls):

- `retrain`: concept drift -- Page-Hinkley (`validation.drift`, calibrated
  to <= ~5 % false alarms over 250 independent calls) detects a falling hit
  rate on the INDEPENDENT live calls: one call every `horizon` sessions,
  overlapping h-day outcomes being autocorrelated; >= 30 required;
- `watch`: data drift -- at least 10 % of the model's features have a PSI
  above 0.25 (level `watch` below 30 %, `drift` above). Never a retrain on
  its own: inputs can shift while the model stays right, and every retrain
  adds trials to the DSR registry (F03);
- `ok`: measured, no signal;
- `unmeasured`: no PSI measurement yet.

A measurement older than `STALE_DAYS` is flagged stale (the action is kept,
the badge says it is old); the nightly job (`scripts/daily_predict.py`)
re-measures pairs older than `REMEASURE_DAYS`.

C30 (200 idées, 2026-12-07): 30 independent calls means 30 × horizon
sessions of live -- about 7 years at h = 60 -- so the concept test stays
out of reach for long horizons. `ok` then only says the DATA is stable:
`concept_testable` is False, the label says so ("données stables · concept
non testable") and `years_to_testable` gives the live time still needed,
instead of a plain "stable" that reads as "no drift".

Paquet 8 (200 idées, 2026-12-08) :
- A29 : une variable compte comme « dérivée » quand son PSI dépasse SON seuil (`drift_psi_history.threshold`, quantile 95 % des PSI de
  fenêtres de 30 lignes de son propre passé, jamais sous 0,25) ; mesure sans seuil (avant la migration 0067) : 0,25 comme avant ;
- I22 : `rupture`, troisième motif d'action entre `retrain` et `watch` : la volatilité de la cible a changé de régime (Bai et Perron,
  `structural_break`) APRÈS la date d'entraînement du modèle ; le modèle n'a jamais vu ce régime. Pas un réentraînement automatique ;
- I23 : ADWIN sur les mêmes appels indépendants, à côté de Page-Hinkley (`concept_drift_adwin`), informatif ;
- A28 : le seuil de Page-Hinkley tient à tous les horizons : le test porte sur les appels INDÉPENDANTS (un tous les `horizon` jours),
  dont la loi sous l'hypothèse nulle ne dépend pas de l'horizon. Simulé (1 500 tirages) : 0 à 1,9 % de fausses alertes pour 30 à 250
  appels et une réussite de 50 à 65 % ; c'est le NOMBRE d'appels, pas l'horizon, qui manque aux longs horizons (C30).
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Sequence

import pandas as pd

from patrick.validation import drift as drift_lib

SIGNIFICANT_PSI = drift_lib.PSI_ALERT_THRESHOLD
WATCH_SHARE = 0.10
DRIFT_SHARE = 0.30
MIN_INDEPENDENT_CALLS = 30
STALE_DAYS = 14
REMEASURE_DAYS = 7

ACTION_LABELS = {"retrain": "réentraîner", "rupture": "rupture de régime", "watch": "surveiller", "ok": "stable",
                 "unmeasured": "non mesurée"}
# I22 : fenêtre de la recherche de rupture (années de cours), pas hebdomadaire.
BREAK_YEARS = 3
BREAK_MIN_FRAC = 0.15
OK_UNTESTABLE_LABEL = "données stables · concept non testable"
SESSIONS_PER_YEAR = 252


def independent_calls(hits: Sequence[int], horizon: int) -> list[int]:
    """One resolved live call every `horizon` sessions (oldest first)."""
    return list(hits)[::max(1, int(horizon))]


def _age_days(measured_at: str | None, today: dt.date) -> int | None:
    if not measured_at:
        return None
    return (today - pd.Timestamp(measured_at).date()).days


def needs_remeasure(measured_at: str | None, today: dt.date) -> bool:
    age = _age_days(measured_at, today)
    return age is None or age >= REMEASURE_DAYS


def structural_break(close: pd.Series, trained_until: str | dt.date | None, years: int = BREAK_YEARS,
                     min_frac: float = BREAK_MIN_FRAC) -> dict | None:
    """I22 : ruptures de la volatilité de la cible sur ses `years` dernières années : Bai et Perron (`econometrics/breaks.py`) sur la
    moyenne HEBDOMADAIRE des |rendements logarithmiques| (moins de bruit que le quotidien, ~150 points). `after_training` : la dernière
    rupture tombe après `trained_until`. None quand la série est trop courte."""
    import numpy as np

    from patrick.econometrics.breaks import bai_perron

    s = pd.Series(close).dropna().astype(float)
    s = s[s > 0]
    if s.empty:
        return None
    s.index = pd.to_datetime(s.index)
    s = s[s.index >= s.index[-1] - pd.DateOffset(years=years)]
    weekly = np.log(s).diff().abs().resample("W").mean().dropna()
    try:
        res = bai_perron(weekly, max_breaks=3, min_frac=min_frac)
    except ValueError:
        return None
    out = {"n_breaks": int(res["n_breaks"]), "break_date": None, "after_training": False, "level_before": None, "level_after": None,
           "trained_until": None if trained_until is None else str(pd.Timestamp(trained_until).date())}
    if res["n_breaks"]:
        last = res["breaks"][-1]
        before, after = res["segments"][-2], res["segments"][-1]
        out.update(break_date=last, level_before=round(float(before["mean"]), 6), level_after=round(float(after["mean"]), 6),
                   after_training=trained_until is not None and pd.Timestamp(last) > pd.Timestamp(trained_until))
    return out


def assess(psis: Sequence[float] | None, measured_at: str | None, hits: Sequence[int],
           horizon: int, today: dt.date, thresholds: Sequence[float | None] | None = None,
           rupture: dict | None = None) -> dict:
    """`thresholds` (A29) : seuil propre de chaque PSI, dans le même ordre (None = seuil commun) ; `rupture` (I22) : dernière ligne de
    `drift_break` de la cellule (`structural_break`)."""
    out: dict = {"share_significant": None, "n_significant": None, "n_features": 0,
                 "data_level": "unmeasured", "stale": None, "age_days": None,
                 "n_independent": 0, "concept_drift": None, "concept_hit_rate": None,
                 "concept_testable": False, "years_to_testable": None, "concept_drift_adwin": None,
                 "rupture": None, "own_thresholds": False}
    reasons = []
    if psis:
        limits = [max(SIGNIFICANT_PSI, t) if t is not None else SIGNIFICANT_PSI
                  for t in (thresholds if thresholds is not None and len(thresholds) == len(psis) else [None] * len(psis))]
        out["own_thresholds"] = any(t is not None for t in (thresholds or []))
        n_sig = sum(1 for p, limit in zip(psis, limits, strict=True) if p > limit)
        share = n_sig / len(psis)
        level = "drift" if share >= DRIFT_SHARE else "watch" if share >= WATCH_SHARE else "stable"
        age = _age_days(measured_at, today)
        out.update(share_significant=round(share, 4), n_significant=n_sig, n_features=len(psis),
                   data_level=level, age_days=age, stale=age is not None and age > STALE_DAYS)
        reasons.append(f"{n_sig}/{len(psis)} feature(s) avec PSI > "
                       + ("leur seuil propre" if out["own_thresholds"] else f"{SIGNIFICANT_PSI:g}")
                       + (f", mesure vieille de {age} j" if out["stale"] else ""))
    else:
        reasons.append("PSI jamais mesuré")

    indep = independent_calls(hits, horizon)
    out["n_independent"] = len(indep)
    if len(indep) >= MIN_INDEPENDENT_CALLS:
        ph = drift_lib.page_hinkley_test(indep)
        out["concept_drift"] = ph["drift_detected"]
        out["concept_hit_rate"] = round(1 - ph["mean_error_rate"], 4)
        out["concept_drift_adwin"] = drift_lib.adwin_test(indep)["drift_detected"]
        reasons.append(f"Page-Hinkley sur {len(indep)} appels live indépendants : "
                       + ("baisse de la réussite détectée" if ph["drift_detected"] else "pas de rupture"))
        out["concept_testable"] = True
    else:
        missing_sessions = (MIN_INDEPENDENT_CALLS - len(indep)) * max(1, int(horizon))
        out["years_to_testable"] = round(missing_sessions / SESSIONS_PER_YEAR, 1)
        reasons.append(f"dérive de concept non testable : {len(indep)}/{MIN_INDEPENDENT_CALLS} appels "
                       f"live indépendants (un tous les {horizon} j), encore ≈ {out['years_to_testable']:g} an(s) de live")

    if rupture and rupture.get("break_date"):
        out["rupture"] = {k: rupture.get(k) for k in ("break_date", "after_training", "level_before", "level_after", "trained_until")}
        if rupture.get("after_training"):
            before, after = rupture.get("level_before"), rupture.get("level_after")
            ratio = f" (volatilité x{after / before:.2f})" if before and after else ""
            reasons.append(f"rupture de la volatilité de la cible le {rupture['break_date']}{ratio}, après l'entraînement du modèle")

    if out["concept_drift"]:
        action = "retrain"
    elif out["rupture"] and out["rupture"]["after_training"]:
        action = "rupture"
    elif out["data_level"] in ("watch", "drift"):
        action = "watch"
    elif out["data_level"] == "stable":
        action = "ok"
    else:
        action = "unmeasured"
    out["action"] = action
    out["action_label"] = OK_UNTESTABLE_LABEL if action == "ok" and not out["concept_testable"] else ACTION_LABELS[action]
    out["reason"] = " ; ".join(reasons) + "."
    return out
