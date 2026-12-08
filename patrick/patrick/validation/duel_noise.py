"""Taux de faux remplacements de la règle du duel à talent égal (A24 des 200 idées, 2026-12-08).

La règle du duel (ADR 0023, `validation/metric_panel.py`) remplace le champion quand le challenger a une `AUC_dir` STRICTEMENT plus haute
et un `Brier_up` au plus `BRIER_TOLERANCE` (0,005) au-dessus. Aucune de ces deux bornes n'avait été chiffrée : à talent égal, combien de
duels le challenger gagne-t-il par le seul bruit du holdout ?

Simulation : une variable latente z (le signal), la direction réelle y = 1(z + bruit > 0) ; deux modèles de MÊME talent prédisent
P(hausse) = sigmoïde(pente x (z + leur propre bruit)), bruits indépendants. Lignes indépendantes : un holdout réel, aux étiquettes
qui se chevauchent sur h jours, a moins de lignes indépendantes que de lignes ; le bruit réel est donc PLUS grand que celui simulé ici,
et les taux mesurés sont des bornes basses. `delong_alpha` : la même règle, plus un test de DeLong unilatéral significatif au seuil donné
(la variante « DeLong décisif » de la correction 27, qui reste à décider).
"""
from __future__ import annotations

import numpy as np

from patrick.validation.metric_panel import BRIER_TOLERANCE


def _auc(y: np.ndarray, p: np.ndarray) -> float:
    order = np.argsort(p, kind="mergesort")
    ranks = np.empty(len(p))
    ranks[order] = np.arange(1, len(p) + 1)
    n_pos = int(y.sum())
    n_neg = len(y) - n_pos
    if n_pos == 0 or n_neg == 0:
        return float("nan")
    return float((ranks[y == 1].sum() - n_pos * (n_pos + 1) / 2) / (n_pos * n_neg))


def false_replacement_rate(n_rows: int, tolerance: float = BRIER_TOLERANCE, n_sims: int = 2000, seed: int = 0,
                           signal: float = 0.3, slope: float = 0.5, delong_alpha: float | None = None) -> dict:
    """`{"rate", "auc_only_rate", "brier_blocks", "n_rows", "tolerance", "n_sims"}` : part des duels gagnés par un challenger de talent
    égal au champion. `auc_only_rate` : la même chose sans la condition sur le Brier ; `brier_blocks` : part des victoires à l'AUC que la
    tolérance du Brier annule. `signal` : corrélation de z avec la direction (AUC vraie ~ 0,55-0,60, comme les champions en base)."""
    from patrick.validation.forecast_tests import delong_test

    rng = np.random.default_rng(seed)
    wins = auc_wins = 0
    for _ in range(n_sims):
        z = rng.normal(size=n_rows)
        y = (signal * z + np.sqrt(1 - signal ** 2) * rng.normal(size=n_rows) > 0).astype(float)
        p_champ = 1 / (1 + np.exp(-slope * (z + rng.normal(size=n_rows))))
        p_chal = 1 / (1 + np.exp(-slope * (z + rng.normal(size=n_rows))))
        auc_ok = _auc(y, p_chal) > _auc(y, p_champ)
        brier_ok = np.mean((p_chal - y) ** 2) <= np.mean((p_champ - y) ** 2) + tolerance
        if auc_ok and delong_alpha is not None:
            out = delong_test(y, p_chal, p_champ, h=1)
            auc_ok = bool(np.isfinite(out["p_value"]) and out["z"] > 0 and out["p_value"] / 2 < delong_alpha)
        auc_wins += int(auc_ok)
        wins += int(auc_ok and brier_ok)
    return {"rate": wins / n_sims, "auc_only_rate": auc_wins / n_sims,
            "brier_blocks": (auc_wins - wins) / auc_wins if auc_wins else 0.0,
            "n_rows": n_rows, "tolerance": tolerance, "n_sims": n_sims}
