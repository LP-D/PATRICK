"""Signal d'une paire cible-horizon, mesuré en regroupant les runs, et test sans biais de fenêtre courte (ADR 0060).

Pourquoi regrouper : le F1 d'UN run sur 15 mois de holdout (~270 jours) a un écart-type de bruit de ~0,04 à 1 jour et de ~0,12 (AUC) à
30 jours : on ne distingue rien run par run. Ici : une ligne par paire (cible, horizon), le score de tous ses runs moyenné date par date.

Pourquoi pas une AUC ordinaire : sur une fenêtre courte, elle compare chaque score aux scores FUTURS de la fenêtre. Un score qui dépend du
niveau du cours (presque tous) paraît alors prédictif sans l'être : quand le cours est haut par rapport au reste de la fenêtre, la suite est
forcément plus basse. Sur des marches aléatoires de 310 séances, un écart à la moyenne donnait une AUC de 0,51 à 0,66, et l'ancien test par décalage
circulaire (qui ne reproduit pas ce lien) voyait un signal dans 10 à 37 % des cas au lieu de 5 %.

La mesure retenue ne regarde que le passé : `S = somme (y_t - p0) x g_t`, où `g_t` est le rang du score du jour parmi les scores DÉJÀ vus, recentré
sur sa moyenne passée, et `p0` le taux de hausse d'AVANT la fenêtre. Sans pouvoir prédictif, chaque terme est d'espérance nulle. La variance de
`S` tient compte du recouvrement des étiquettes (deux rendements sur h jours séparés de k jours ont une corrélation 1 - k/h) et de l'incertitude
sur `p0` (`DRIFT_SD` : le marché peut monter plus souvent qu'avant ; un score presque constant ne doit pas passer pour prédictif). L'AUC
affichée est la même somme, remise à l'échelle d'une AUC. Unilatéral : seule une AUC AU-DESSUS du hasard est une découverte. Les p-values de
plusieurs paires sont corrigées ensemble (Benjamini-Hochberg, `validation/fdr.py`)."""
from __future__ import annotations

import bisect

import numpy as np
import pandas as pd

from patrick.core.lazy import lazy_module
from patrick.validation.fdr import benjamini_hochberg

_scipy_stats = lazy_module("scipy.stats")      # A48 (200 idées) : chargé au premier calcul, pas au démarrage

MIN_DATES = 80
BURN_IN = 20                # premières dates : trop peu de passé pour un rang, elles ne comptent pas
MIN_BLOCKS = 8              # périodes d'un horizon sans recouvrement en dessous desquelles rien n'est mesuré
# Écart-type du taux de hausse entre la fenêtre et l'avant. Mesuré le 25/12/2026 sur 5 351 paires, bruit d'échantillonnage retiré : ~0,02 à 0,03 à tous
# les horizons de 1 à 30 jours.
DRIFT_SD = 0.03


def past_rank(score) -> np.ndarray:
    """Rang centile (centré sur 0) de chaque valeur parmi celles qui la PRÉCÈDENT ; NaN sur les `BURN_IN` premières."""
    values = np.asarray(score, dtype=float).ravel()
    out = np.full(len(values), np.nan)
    seen: list[float] = []
    for i, value in enumerate(values):
        if i >= BURN_IN:
            out[i] = (bisect.bisect_left(seen, value) + bisect.bisect_right(seen, value)) / (2 * i) - 0.5
        bisect.insort(seen, value)
    return out


def _position(score: np.ndarray) -> np.ndarray:
    """`past_rank` moins sa moyenne passée : un score qui monte sans cesse reste au rang le plus haut, il ne doit pas compter comme un pari."""
    ranks = past_rank(score)[BURN_IN:]
    before = np.concatenate([[0.0], np.cumsum(ranks)[:-1]]) / np.maximum(1, np.arange(len(ranks)))
    return ranks - before


def causal_test(y, score, horizon: int, base_rate: float | None = None) -> dict:
    """`{auc, p_value, null_sd, n}` de `score` contre la direction `y` (0/1), lignes dans l'ordre des dates. `base_rate` : taux de hausse connu
    AVANT la première date (0,5 à défaut). `auc` et `p_value` sont NaN sous `MIN_DATES` lignes, sous `MIN_BLOCKS` périodes de `horizon`
    séances, ou quand `y` n'a qu'une direction."""
    y = np.asarray(y, dtype=float).ravel()
    s = np.asarray(score, dtype=float).ravel()
    keep = np.isfinite(s) & np.isfinite(y)
    y, s, h = y[keep], s[keep], max(1, int(horizon))
    n = len(y)
    out = {"auc": float("nan"), "p_value": float("nan"), "null_sd": float("nan"), "n": int(n)}
    if n < MIN_DATES or n / h < MIN_BLOCKS or len(np.unique(y)) < 2:
        return out
    p0 = 0.5 if base_rate is None or not np.isfinite(base_rate) else min(0.9, max(0.1, float(base_rate)))
    g, u = _position(s), y[BURN_IN:] - p0
    m, spread = len(g), p0 * (1 - p0)
    variance = (DRIFT_SD * g.sum()) ** 2
    for k in range(min(h, m)):
        overlap = 2 / np.pi * np.arcsin(1 - k / h)          # corrélation des SIGNES de deux rendements qui se recouvrent
        variance += (1 if k == 0 else 2) * spread * overlap * float(g[k:] @ g[:m - k])
    if variance <= 0:
        return out
    total, sd = float(u @ g), float(np.sqrt(variance))
    out["auc"] = float(np.clip(0.5 + total / (m * spread), 0.0, 1.0))
    out["null_sd"] = sd / (m * spread)
    out["p_value"] = float(_scipy_stats.t.sf(total / sd, df=m / h))
    return out


def pool_scores(frames: list[pd.Series], min_coverage: float = 0.6) -> pd.Series:
    """Moyenne, date par date, des rangs PASSÉS des scores de plusieurs runs (index = dates). Une date n'est gardée que si au moins
    `min_coverage` des runs la couvrent : la moyenne d'un seul run ne doit pas faire croire à un consensus."""
    if not frames:
        return pd.Series(dtype=float)
    ranked = [pd.Series(past_rank(f.dropna().sort_index()), index=f.dropna().sort_index().index) for f in frames]
    table = pd.concat(ranked, axis=1, join="outer").sort_index()
    return table.dropna(thresh=max(1, int(np.ceil(min_coverage * table.shape[1])))).mean(axis=1)


def test_pair(frames: list[pd.Series], y: pd.Series, horizon: int, base_rate: float | None = None) -> dict:
    """Test d'une paire : `frames` = P(hausse) de chaque run (index = dates), `y` = direction réelle (0/1, index = dates), `base_rate` = taux de
    hausse d'avant. Renvoie `n_runs`, `n_dates`, `auc` (score regroupé), `auc_run_mean` (même mesure pour un run seul, en moyenne), `p_value`,
    `null_sd`."""
    y = y.sort_index()
    pooled = pool_scores(frames) if len(frames) > 1 else (frames[0].dropna().sort_index() if frames else pd.Series(dtype=float))
    common = pooled.index.intersection(y.index)
    out = {"n_runs": len(frames), "n_dates": len(common), "auc": float("nan"), "auc_run_mean": float("nan"),
           "p_value": float("nan"), "null_sd": float("nan")}
    if len(common) < MIN_DATES:
        return out
    res = causal_test(y.loc[common].to_numpy(), pooled.loc[common].to_numpy(), horizon, base_rate)
    out.update({"auc": res["auc"], "p_value": res["p_value"], "null_sd": res["null_sd"]})
    if len(frames) == 1:
        out["auc_run_mean"] = res["auc"]
        return out
    singles = []
    for frame in frames:
        both = frame.dropna().sort_index().index.intersection(y.index)
        singles.append(causal_test(y.loc[both].to_numpy(), frame.loc[both].to_numpy(), horizon, base_rate)["auc"])
    singles = [a for a in singles if np.isfinite(a)]
    if singles:
        out["auc_run_mean"] = float(np.mean(singles))
    return out


def adjust(results: dict[str, dict], alpha: float = 0.10) -> dict[str, dict]:
    """Ajoute `q_value` et `significant` (Benjamini-Hochberg au niveau `alpha`) à `{clé: résultat de test_pair}` ; les p-values NaN sont
    ignorées (la paire reste dans le résultat, sans q-value)."""
    adjusted = benjamini_hochberg({k: v["p_value"] for k, v in results.items()}, alpha=alpha)
    table = adjusted.get("results", {})
    return {k: {**v, "q_value": table.get(k, {}).get("adjusted_p_value"), "significant": bool(table.get(k, {}).get("significant", False))}
            for k, v in results.items()}
