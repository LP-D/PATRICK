"""Courbe des taux de Nelson, Siegel et Svensson (AL20).

Taux zéro-coupon continu à `t` années : `b0 + b1 f(t/τ1) + b2 (f(t/τ1) - e^(-t/τ1)) + b3 (f(t/τ2) - e^(-t/τ2))`, avec `f(x) = (1 - e^-x)/x`.
b0 : niveau long ; b0 + b1 : taux du jour le jour ; b2 et b3 : deux bosses. C'est la forme publiée par la BCE et la Réserve fédérale : leurs
paramètres se lisent tels quels. À τ fixés, le modèle est linéaire : on balaie une grille de τ et les b sont résolus exactement.

Unités : taux en fraction (0,03 = 3 %), maturités en années. `par` : taux actuariel d'une obligation cotée au pair, la forme sous laquelle les
Trésors publient leurs taux à échéance constante.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from patrick.core.lazy import lazy_module

_scipy_optimize = lazy_module("scipy.optimize")

TAUS = (0.5, 0.8, 1.2, 1.8, 2.7, 4.0, 6.0, 9.0, 13.0, 18.0)
BETA_MAX = 0.5                       # au-delà, les bosses se compensent et les paramètres ne se lisent plus


def _load(t: np.ndarray, tau: float) -> tuple[np.ndarray, np.ndarray]:
    x = np.maximum(np.asarray(t, dtype=float), 1e-9) / tau
    slope = -np.expm1(-x) / x
    return slope, slope - np.exp(-x)


@dataclass(frozen=True)
class Curve:
    beta: tuple[float, float, float, float]
    tau1: float
    tau2: float = 1.0

    def zero(self, t) -> np.ndarray:
        """Taux zéro-coupon continu."""
        b0, b1, b2, b3 = self.beta
        slope, hump = _load(t, self.tau1)
        return b0 + b1 * slope + b2 * hump + (b3 * _load(t, self.tau2)[1] if b3 else 0.0)

    def discount(self, t) -> np.ndarray:
        t = np.asarray(t, dtype=float)
        return np.exp(-self.zero(t) * t)

    def forward(self, t) -> np.ndarray:
        """Taux à terme instantané."""
        b0, b1, b2, b3 = self.beta
        x, y = np.asarray(t, dtype=float) / self.tau1, np.asarray(t, dtype=float) / self.tau2
        return b0 + b1 * np.exp(-x) + b2 * x * np.exp(-x) + b3 * y * np.exp(-y)

    def par(self, t, freq: int = 1) -> np.ndarray:
        """Taux au pair pour `freq` coupons par an ; sous une période, taux simple. Maturités hors grille : premier coupon plus court."""
        return np.array([self._par(float(x), freq) for x in np.atleast_1d(t)])

    def _par(self, t: float, freq: int) -> float:
        if t * freq <= 1 + 1e-9:
            return float((1 / self.discount(t) - 1) / t)
        times = np.arange(t, 1e-9, -1 / freq)[::-1]
        width = np.diff(np.concatenate([[0.0], times]))
        d = self.discount(times)
        return float((1 - d[-1]) / (d @ width))


def _solve(t: np.ndarray, y: np.ndarray, tau1: float, tau2: float | None) -> tuple[float, np.ndarray]:
    slope, hump = _load(t, tau1)
    X = np.column_stack([np.ones_like(t), slope, hump, *([_load(t, tau2)[1]] if tau2 else [])])
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    return float(((X @ beta - y) ** 2).sum()), beta


def _refine(t: np.ndarray, y: np.ndarray, start: tuple[float, ...]) -> tuple[float, Curve]:
    """Affine les τ autour de `start`. Deux τ voisins rendent les bosses colinéaires (les b explosent et se compensent) : on l'interdit."""
    def error(x: np.ndarray) -> float:
        got, beta = _solve(t, y, float(np.exp(x[0])), float(np.exp(x[1])) if len(x) > 1 else None)
        close = len(x) > 1 and x[1] - x[0] < np.log(1.3)
        out = np.abs(beta).max() >= BETA_MAX or close or x[0] < np.log(0.2) or x[-1] > np.log(30)
        return 1e8 * got + (1e6 if out else 0.0)

    x0 = np.log(np.array(start))
    res = _scipy_optimize.minimize(error, x0, method="Nelder-Mead", options={"xatol": 1e-4, "fatol": 1e-6, "maxiter": 300})
    x = res.x if res.fun <= error(x0) else x0
    taus = [float(v) for v in np.exp(x)]
    got, beta = _solve(t, y, taus[0], taus[1] if len(taus) > 1 else None)
    b = [float(v) for v in beta]
    return got, Curve((b[0], b[1], b[2], b[3] if len(b) > 3 else 0.0), taus[0], taus[1] if len(taus) > 1 else 1.0)


def fit_zero(t, y, taus: tuple[float, ...] = TAUS, svensson: bool = True, near: Curve | None = None) -> Curve:
    """Ajuste la courbe à des taux zéro-coupon continus (moindres carrés). `svensson=False` : Nelson-Siegel, trois paramètres et un seul τ.
    `near` : courbe voisine déjà ajustée, dont les τ servent de départ à la place de la grille."""
    t, y = np.asarray(t, dtype=float), np.asarray(y, dtype=float)
    if len(t) < (6 if svensson else 4):
        raise ValueError("Trop peu de maturités pour ajuster la courbe.")
    if near is not None:
        return _refine(t, y, (near.tau1, near.tau2) if svensson else (near.tau1,))[1]
    pairs = [(a, b) for a in taus for b in taus if b >= 1.4 * a] if svensson else [(a,) for a in taus]
    scored = []
    for p in pairs:
        got, beta = _solve(t, y, p[0], p[1] if len(p) > 1 else None)
        if np.abs(beta).max() < BETA_MAX:
            scored.append((got, p))
    if not scored:
        raise ValueError("Aucun ajustement stable de la courbe.")
    return min((_refine(t, y, p) for _, p in sorted(scored)[:3]), key=lambda x: x[0])[1]


def fit_par(t, y, freq: int = 2, svensson: bool = True, rounds: int = 5, taus: tuple[float, ...] = TAUS) -> Curve:
    """Ajuste la courbe à des taux au pair (taux à échéance constante). La cible en taux zéro-coupon est corrigée de l'écart restant sur les
    taux au pair ; quelques tours suffisent, les deux courbes sont proches."""
    t, y = np.asarray(t, dtype=float), np.asarray(y, dtype=float)
    goal = np.where(t * freq <= 1, np.log1p(y * t) / t, freq * np.log1p(y / freq))
    curve = fit_zero(t, goal, taus, svensson)
    best, best_error = curve, float(((y - curve.par(t, freq)) ** 2).sum())
    for _ in range(rounds):
        curve = fit_zero(t, curve.zero(t) + y - curve.par(t, freq), taus, svensson, near=curve)
        error = float(((y - curve.par(t, freq)) ** 2).sum())
        if error < best_error:
            best, best_error = curve, error
    return best
