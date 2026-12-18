"""Taille du test de Diebold-Mariano dans les QUEUES, là où la famille Benjamini-Hochberg décide (2026-12-15, ADR 0042).

`test_dm_equal_loss_world.py` mesure la taille à 5 % avec des prédicteurs indépendants du chemin. Il ne voyait pas ce qui a fait échouer
le test de validité du 2026-12-14 (NULL_32) : avec des prédictions PERSISTANTES (« toujours hausse », momentum) face à la persistance, un
holdout dont le chemin dérive d'un côté rend la moyenne du différentiel grande ET sa variance estimée autour de cette moyenne petite
(défaut de l'intervalle de Wald d'une proportion). Mesuré sous H0 (marche aléatoire gaussienne, 100 000 tirages) avec la variance autour de
la moyenne : P(p unilatérale <= 0,001) = 0,0064 à h = 5 (6 fois le nominal), 0,0076 à h = 20 ; BH à 10 % rejetait au moins un monde nul
sur 50 dans 39 % des familles au lieu de 10 %. Variance sous H0 (autour de 0) : 0,0015 et 0,0002.

Les marges laissent la place au hasard des tirages (graines fixes) : le nombre de p <= 0,001 suit une loi de Poisson ; la borne est à
3 fois le nominal, l'ancienne variance la dépasse d'un facteur 2 à 3.
"""
from __future__ import annotations

import numpy as np
import pytest

from patrick.validation.diebold_mariano import diebold_mariano, one_sided_better_p

TAIL = 0.001


def _random_walk_direction_losses(rng: np.random.Generator, n: int, h: int, model: str) -> tuple[np.ndarray, np.ndarray]:
    """Pertes 0/1 de direction sur une marche aléatoire (rendements N(0, 1 %)), étiquette = signe du rendement à h jours. Baseline :
    la persistance (signe des h derniers jours). Modèle : « toujours hausse » ou une pièce. Aucun des deux ne voit le futur : H0 vraie."""
    warm = 2 * h
    log_price = np.concatenate([[0.0], np.cumsum(rng.normal(0, 0.01, warm + n + h))])
    t = np.arange(warm, warm + n)
    up = log_price[t + h] >= log_price[t]
    persistence = log_price[t] >= log_price[t - h]
    pred = np.ones(n, dtype=bool) if model == "always_up" else rng.random(n) < 0.5
    return (pred != up).astype(float), (persistence != up).astype(float)


@pytest.mark.parametrize(("h", "n", "model", "draws"), [(5, 257, "always_up", 10000), (20, 500, "coin", 4000)])
def test_the_one_sided_dm_does_not_over_reject_in_the_tail_with_persistent_predictions(h, n, model, draws):
    rng = np.random.default_rng(20261215 + h)
    hits = 0
    for _ in range(draws):
        out = diebold_mariano(*_random_walk_direction_losses(rng, n, h, model), h=h)
        p = one_sided_better_p(out["p_value"], out["dm_stat"])
        hits += p is not None and p <= TAIL
    assert hits / draws < 3 * TAIL, f"P(p unilatérale <= {TAIL}) = {hits / draws:.4f} sous H0 (h={h}, {model}) : la variance du DM est trop petite"
