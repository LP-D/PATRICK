"""QT1 (25/12/2026) : taille du test du Sharpe probabiliste / déflaté sous H0 (vrai Sharpe nul), par simulation.

    python scripts/dsr_size_study.py [--reps 4000]

Chaque monde donne des rendements quotidiens de stratégie dont l'espérance est nulle ; on compte la part des tirages où le test unilatéral à 5 %
conclut à tort (« le Sharpe est positif »). Trois erreurs-types : indépendante (Mertens / Bailey et López de Prado, celle du DSR), Newey-West
(retards max(h, règle de 1994), celle de `simulate/metrics.sharpe_confidence_interval`) et la plus grande des deux. `best50` : le meilleur de
50 essais jugé contre le Sharpe maximal attendu (DSR). Le rapport est dans `docs/research/mesures-lot-a-2026-12-26.md`.
"""
from __future__ import annotations

import argparse

import numpy as np
from scipy.signal import lfilter
from scipy.stats import norm

EULER = 0.5772156649015329


def errors(r: np.ndarray, lags: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(Sharpe par période, erreur-type indépendante, erreur-type Newey-West) de chaque ligne de `r`."""
    n = r.shape[1]
    d = r - r.mean(1, keepdims=True)
    var = (d ** 2).mean(1)
    sd = np.sqrt(var)
    sr = r.mean(1) / r.std(1, ddof=1)
    skew, kurt = (d ** 3).mean(1) / sd ** 3, (d ** 4).mean(1) / var ** 2
    iid = np.sqrt(np.maximum(1 - skew * sr + (kurt - 1) / 4 * sr ** 2, 0) / (n - 1))
    psi = d / sd[:, None] - (r.mean(1) / (2 * sd ** 3))[:, None] * (d ** 2 - var[:, None])      # fonction d'influence du Sharpe
    lrv = (psi ** 2).mean(1)
    for k in range(1, lags + 1):
        lrv += 2 * (1 - k / (lags + 1)) * (psi[:, k:] * psi[:, :-k]).sum(1) / n
    return sr, iid, np.sqrt(np.maximum(lrv, 1e-12) / n)


def garch(rng, reps: int, n: int, alpha: float = 0.08, beta: float = 0.90) -> np.ndarray:
    z, s2 = rng.standard_normal((reps, n)), np.ones(reps)
    out = np.empty((reps, n))
    for t in range(n):
        out[:, t] = np.sqrt(s2) * z[:, t]
        s2 = (1 - alpha - beta) + alpha * out[:, t] ** 2 + beta * s2
    return 0.01 * out


def tranches(signal: np.ndarray, h: int) -> np.ndarray:
    """Exposition : moyenne des h derniers signaux, décalée d'un jour (`simulate/engine._build_exposure`)."""
    c = np.cumsum(np.pad(signal, ((0, 0), (h, 0))), axis=1)
    return ((c[:, h:] - c[:, :-h]) / h)[:, :-1]


def worlds(rng, reps: int, n: int):
    for h in (1, 5, 21):
        ret = garch(rng, reps, n + h + 1)
        yield f"tranches h={h}, signal tiré au sort", h, (tranches(rng.choice([-1.0, 1.0], ret.shape), h) * ret[:, 1:])[:, -n:]
        slow = np.sign(lfilter([1.0], [1.0, -0.98], rng.standard_normal(ret.shape), axis=1))
        yield f"tranches h={h}, signal persistant (0,98)", h, (tranches(slow, h) * ret[:, 1:])[:, -n:]
        yield f"tranches h={h}, persistant, actif qui dérive (+10 %/an)", h, (tranches(slow, h) * (ret[:, 1:] + 0.0004))[:, -n:]
    for phi in (-0.1, 0.1, 0.2):
        yield f"rendements autocorrélés ({phi:+.1f})", 1, 0.01 * lfilter([1.0], [1.0, -phi], rng.standard_normal((reps, n + 50)), axis=1)[:, -n:]
    for h in (5, 21):
        e = rng.standard_normal((reps, n + h))
        yield f"rendements à {h} jours notés chaque jour", h, 0.01 * lfilter(np.ones(h), [1.0], e, axis=1)[:, -n:]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=4000)
    reps = ap.parse_args().reps
    z05 = norm.ppf(0.95)
    m0 = (1 - EULER) * norm.ppf(1 - 1 / 50) + EULER * norm.ppf(1 - 1 / (50 * np.e))
    print(f"{'monde':<62}{'n':>6} | {'iid':>6}{'NW':>7}{'max':>7} | best50 {'iid':>6}{'NW':>7}{'max':>7}")
    for n in (250, 750):
        rng = np.random.default_rng(26 + n)
        for label, h, r in worlds(rng, reps, n):
            sr, iid, hac = errors(r, max(h, int(4 * (n / 100) ** (2 / 9))))
            cells, best = [], []
            top = sr[: reps // 50 * 50].reshape(-1, 50).argmax(1) + np.arange(reps // 50) * 50
            for se in (iid, hac, np.maximum(iid, hac)):
                cells.append(100 * np.mean(sr / se > z05))
                best.append(100 * np.mean(sr[top] / se[top] - m0 > z05))
            print(f"{label:<62}{n:>6} | {cells[0]:>5.1f}%{cells[1]:>6.1f}%{cells[2]:>6.1f}% |        {best[0]:>5.1f}%{best[1]:>6.1f}%{best[2]:>6.1f}%")


if __name__ == "__main__":
    main()
