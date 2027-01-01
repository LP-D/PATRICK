"""Puissance de l'AUC ancrée face à un vrai signal simulé, à côté de l'AUC brute (VF16, 2027-01-01). Données simulées seulement.

Un signal persistant `x` (demi-vie choisie) pousse un peu les rendements quotidiens ; le modèle imaginé le connaît parfaitement et l'annonce.
Sa force est réglée pour que l'AUC vraie (échantillon infini) vaille 0,52 à 0,60. On compte combien de fois chaque mesure dépasse son propre
seuil à 5 %, tiré de mondes identiques où le signal n'a plus d'effet : les deux mesures ont donc le même taux de fausses alertes, et seule
leur capacité à voir le signal diffère. Rapport : `docs/research/puissance-cout-age-2027-01-01.md`.

    python scripts/mesure_puissance_auc_ancree.py            # une demi-minute, un fil, aucun fichier écrit
"""
from __future__ import annotations

import math
import sys

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from scipy.stats import rankdata

ROWS = {1: 315, 5: 315, 20: 378, 30: 504}       # séances du holdout par horizon (ADR 0046)
HALF_LIVES = (5, 60, 250)                       # séances : le signal se renouvelle chaque semaine, chaque trimestre, chaque année
TRUE_AUC = (0.52, 0.55, 0.60)
WINDOW, MIN_PAST = 120, 20                      # mêmes réglages que `mesure_auc_sans_signal.anchored_auc`


def raw_auc(y: np.ndarray, p: np.ndarray) -> np.ndarray:
    """AUC de chaque ligne (mondes x séances)."""
    n1 = y.sum(axis=1)
    n0 = y.shape[1] - n1
    with np.errstate(invalid="ignore", divide="ignore"):
        return ((rankdata(p, axis=1) * y).sum(axis=1) - n1 * (n1 + 1) / 2) / (n1 * n0)


def anchored_auc(y: np.ndarray, p: np.ndarray) -> np.ndarray:
    """La même AUC ancrée que `mesure_auc_sans_signal.anchored_auc`, pour tous les mondes à la fois."""
    padded = np.concatenate([np.full((len(p), WINDOW), np.nan), p], axis=1)
    past = sliding_window_view(padded, WINDOW, axis=1)[:, MIN_PAST:-1]
    now = p[:, MIN_PAST:, None]
    known = np.minimum(np.arange(MIN_PAST, p.shape[1]), WINDOW)
    rank = ((past < now).sum(axis=2) + 0.5 * (past == now).sum(axis=2)) / known
    return 0.5 + 4 * np.mean((rank - 0.5) * (y[:, MIN_PAST:] - 0.5), axis=1)


def strength(true_auc: float, phi: float, h: int) -> float | None:
    """Poussée quotidienne `b` qui donne cette AUC vraie. Gaussien : AUC = 1/2 + 2 asin(r / racine(2)) / pi, r = corrélation entre `x` et le
    rendement à `h` séances. None quand un signal aussi bref ne peut pas l'atteindre."""
    r = math.sqrt(2) * math.sin(math.pi * (true_auc - 0.5) / 2)
    lags = np.arange(h)
    cov, var = float((phi ** lags).sum()), float((phi ** np.abs(lags[:, None] - lags)).sum())
    room = cov ** 2 - r ** 2 * var
    return r * math.sqrt(h / room) if room > 0 else None


def world(rng: np.random.Generator, n: int, rows: int, h: int, phi: float, b: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """`(hausse à h séances, signal annoncé, règle « contre le mouvement des 60 derniers jours »)`, mondes x séances."""
    T = 60 + rows + h
    shocks = rng.standard_normal((n, T)) * math.sqrt(1 - phi ** 2)
    x = np.empty((n, T))
    x[:, 0] = rng.standard_normal(n)
    for t in range(1, T):
        x[:, t] = phi * x[:, t - 1] + shocks[:, t]
    price = np.concatenate([np.zeros((n, 1)), np.cumsum(b * x + rng.standard_normal((n, T)), axis=1)], axis=1)   # x[t] pousse la séance t -> t + 1
    t = np.arange(60, 60 + rows)
    return (price[:, t + h] > price[:, t]).astype(float), x[:, t], price[:, t - 60] - price[:, t]


def thresholds(rng: np.random.Generator, n: int, rows: int, h: int, phi: float) -> tuple[float, float]:
    y, p, _ = world(rng, n, rows, h, phi, 0.0)
    return float(np.nanquantile(raw_auc(y, p), 0.95)), float(np.quantile(anchored_auc(y, p), 0.95))


def measure(n: int = 1500, seed: int = 0) -> dict:
    """`power` : {(h, demi-vie, AUC vraie): (brute, ancrée, moyenne brute, moyenne ancrée)} ; `false_alarms` : {h: (brute, ancrée)} de la règle de
    retour sans aucun signal ; `length` : {(séances, AUC vraie): (brute, ancrée)} à 5 séances, demi-vie 60."""
    rng = np.random.default_rng(seed)
    power, alarms, length = {}, {}, {}
    for h, rows in ROWS.items():
        for life in HALF_LIVES:
            phi = 0.5 ** (1 / life)
            cut_raw, cut_anc = thresholds(rng, n, rows, h, phi)
            if life == 60:
                y, _, contrarian = world(rng, n, rows, h, phi, 0.0)
                alarms[h] = float(np.mean(raw_auc(y, contrarian) > cut_raw)), float(np.mean(anchored_auc(y, contrarian) > cut_anc))
            for target in TRUE_AUC:
                b = strength(target, phi, h)
                if b is None:
                    continue
                y, p, _ = world(rng, n, rows, h, phi, b)
                a, c = raw_auc(y, p), anchored_auc(y, p)
                power[h, life, target] = float(np.mean(a > cut_raw)), float(np.mean(c > cut_anc)), float(np.nanmean(a)), float(c.mean())
    phi = 0.5 ** (1 / 60)
    for rows in (315, 756, 1512):
        cut_raw, cut_anc = thresholds(rng, n // 2, rows, 5, phi)
        for target in TRUE_AUC:
            y, p, _ = world(rng, n // 2, rows, 5, phi, strength(target, phi, 5))
            length[rows, target] = float(np.mean(raw_auc(y, p) > cut_raw)), float(np.mean(anchored_auc(y, p) > cut_anc))
    return {"power": power, "false_alarms": alarms, "length": length}


def main() -> int:
    res = measure()
    print("h | demi-vie | AUC vraie | puissance brute | puissance ancrée | moyenne brute | moyenne ancrée")
    for (h, life, target), v in res["power"].items():
        print(f"{h} | {life} | {target:.2f} | {v[0]:.0%} | {v[1]:.0%} | {v[2]:.3f} | {v[3]:.3f}")
    print("fausses alertes d'une règle de retour, sans signal (brute, ancrée) :", {h: tuple(round(x, 3) for x in v) for h, v in res["false_alarms"].items()})
    print("longueur (5 séances, demi-vie 60) :", {k: tuple(round(x, 2) for x in v) for k, v in res["length"].items()})
    return 0


if __name__ == "__main__":
    sys.exit(main())
