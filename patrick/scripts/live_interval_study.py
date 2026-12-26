"""QT2 (25/12/2026) : couverture de l'intervalle à 95 % de la « bonne direction » en réel (page `/reel`), par simulation.

    python scripts/live_interval_study.py [--reps 400]

Monde sans talent : les actifs partagent un facteur de marché, chaque modèle annonce chaque jour un sens (persistant), jugé h séances plus tard. La
vraie part de bonnes directions vaut 50 % : un intervalle à 95 % doit la contenir 95 fois sur 100. On compare l'intervalle de Wilson sur le nombre
de lignes (l'ancien) à celui de `tracking/live_board.block_interval` (blocs de semaines).
"""
from __future__ import annotations

import argparse

import numpy as np
from scipy.signal import lfilter

from patrick.tracking import live_board as lb


def world(rng, assets: int, days: int, horizons: tuple[int, ...], beta: float, common: float):
    """(semaine, horizon, juste) de chaque jugement ; `common` : part commune des annonces des modèles (ils lisent les mêmes variables)."""
    n = days + max(horizons)
    ret = beta * rng.standard_normal((n, 1)) + np.sqrt(1 - beta ** 2) * rng.standard_normal((n, assets))
    path = np.vstack([np.zeros(assets), np.cumsum(ret, axis=0)])
    weeks, hs, hits = [], [], []
    for h in horizons:
        noise = np.sqrt(common) * rng.standard_normal((days, 1)) + np.sqrt(1 - common) * rng.standard_normal((days, assets))
        call = lfilter([1.0], [1.0, -0.8], noise, axis=0) > 0
        up = path[h:h + days] > path[:days]
        ok = (call == up)[: days - h + 1]                     # à la date de lecture, les derniers signaux ne sont pas jugés
        weeks.append(np.repeat(np.arange(len(ok)) // 5, assets))
        hs.append(np.full(ok.size, h))
        hits.append(ok.ravel())
    return np.concatenate(weeks), np.concatenate(hs), np.concatenate(hits).astype(int)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=400)
    reps = ap.parse_args().reps
    rng = np.random.default_rng(26)
    cases = {"une classe (40 actifs), h=1": (40, (1,), 0.6, 0.3), "une classe, h=5": (40, (5,), 0.6, 0.3), "une classe, h=10": (40, (10,), 0.6, 0.3),
             "tout, h=1 à 10": (60, (1, 2, 3, 5, 7, 10), 0.45, 0.2), "un modèle, h=1": (1, (1,), 0.0, 0.0), "un modèle, h=5": (1, (5,), 0.0, 0.0),
             "un modèle, h=10": (1, (10,), 0.0, 0.0)}
    print(f"{'monde':<30}{'jours':>6} | couverture lignes  blocs | demi-largeur lignes  blocs | par semaine : lignes  blocs")
    for label, (assets, horizons, beta, common) in cases.items():
        for days in (60, 200):
            cov, width, cell = np.zeros(2), np.zeros(2), [[], []]
            for _ in range(reps):
                week, h, hit = world(rng, assets, days, horizons, beta, common)
                n, k = len(hit), int(hit.sum())
                counts = (np.bincount(week).tolist(), np.bincount(week, hit).tolist(), np.bincount(week, h).tolist())
                blocks = {w: lb.Block(*c) for w, c in enumerate(zip(*counts, strict=True))}
                for j, ci in enumerate((lb.wilson(k, n), lb.block_interval(blocks))):
                    cov[j] += ci[0] <= 0.5 <= ci[1]
                    width[j] += (ci[1] - ci[0]) / 2
                if assets > 1:
                    spread = lb.between_weeks(blocks)
                    for b in blocks.values():
                        for j, ci in enumerate((lb.wilson(b.hits, b.n), lb.week_interval(b, spread))):
                            cell[j].append(ci[0] <= 0.5 <= ci[1])
            tail = f"{100 * np.mean(cell[0]):>6.0f} %{100 * np.mean(cell[1]):>6.0f} %" if cell[0] else "     —"
            print(f"{label:<30}{days:>6} | {100 * cov[0] / reps:>14.0f} %{100 * cov[1] / reps:>5.0f} % | {100 * width[0] / reps:>14.1f} pt{100 * width[1] / reps:>5.1f} pt | {tail}")


if __name__ == "__main__":
    main()
