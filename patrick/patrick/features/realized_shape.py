"""Forme des rendements passés de la cible, lue sur ses seuls cours : quatre familles sur option (lot « variables et modèles », 23/12/2026).

- `realized_moments` (QT26) : asymétrie et aplatissement réalisés (Amaya et al., 2015). `spike` donne déjà une asymétrie sur 20 séances ; ici
  les fenêtres longues et l'aplatissement, absent du pool.
- `jumps` (QT27) : variance quotidienne séparée en part continue et part de sauts par la variation bipuissance (Barndorff-Nielsen et
  Shephard, 2004). Estimée sur des rendements QUOTIDIENS : une mesure grossière, faite pour des données intrajournalières.
- `permutation_entropy` (QT30) : désordre des motifs de trois ou quatre rendements consécutifs (Bandt et Pompe, 2002). 1 = aucun motif.
- `wavelets` (QT33) : ondelettes « à trous » dont le filtre ne lit que le passé. Une décomposition ordinaire de toute la série regarderait
  vers l'avant.

Chaque valeur en t ne lit que des cours datés de t ou avant. Aucune décision (logarithme ou différence) ne dépend de la série entière."""
from __future__ import annotations

import itertools
import math

import numpy as np
import pandas as pd

MOMENT_WINDOWS = (22, 63, 126)
JUMP_WINDOWS = (22, 63)
ENTROPY_SPECS = ((3, 63), (3, 126), (4, 126))
WAVELET_LEVELS = 5
WAVELET_WINDOW = 63
# Daubechies à 4 coefficients, normalisés pour la version non décimée (somme 1) : [t, t-1, t-2, t-3].
_S3 = math.sqrt(3.0)
_SCALING = np.array([1 + _S3, 3 + _S3, 3 - _S3, 1 - _S3]) / 8.0
MAX_WINDOW = max(*MOMENT_WINDOWS, *JUMP_WINDOWS, *(w for _, w in ENTROPY_SPECS), 3 * (2 ** WAVELET_LEVELS - 1) + WAVELET_WINDOW)


def level(price: pd.Series, additive: bool = False) -> pd.Series:
    """Logarithme du cours (manquant s'il est nul ou négatif), ou le niveau lui-même pour une série qui peut changer de signe (FRED)."""
    s = pd.to_numeric(price, errors="coerce").astype(float)
    return s if additive else np.log(s.where(s > 0))


def _ratio(a: pd.Series, b: pd.Series) -> pd.Series:
    return a / b.where(b > 1e-18)


def realized_moments(x: pd.Series) -> dict[str, pd.Series]:
    r = x.diff()
    out = {}
    for w in MOMENT_WINDOWS:
        s2, s3, s4 = ((r ** k).rolling(w).sum() for k in (2, 3, 4))
        out[f"rskew_{w}d"] = _ratio(math.sqrt(w) * s3, s2 ** 1.5)
        out[f"rkurt_{w}d"] = _ratio(w * s4, s2 ** 2)
    return out


def jumps(x: pd.Series) -> dict[str, pd.Series]:
    r = x.diff()
    pair = r.abs() * r.abs().shift(1)
    out = {}
    for w in JUMP_WINDOWS:
        rv = (r ** 2).rolling(w).sum()
        continuous = np.minimum(math.pi / 2 * pair.rolling(w).sum() * w / (w - 1), rv)
        up = (r.clip(lower=0) ** 2).rolling(w).sum()
        out[f"contvol_{w}d"] = np.sqrt(continuous * 252 / w)
        out[f"jumpshare_{w}d"] = (1 - _ratio(continuous, rv)).clip(0, 1)
        out[f"signedjump_{w}d"] = _ratio(2 * up - rv, rv)            # variance des hausses moins celle des baisses, en part du total
    return out


def permutation_entropy(x: pd.Series) -> dict[str, pd.Series]:
    r = x.diff().to_numpy(dtype=float)
    out = {}
    for order, w in ENTROPY_SPECS:
        value = np.full(len(r), np.nan)
        if len(r) >= order:
            pieces = np.lib.stride_tricks.sliding_window_view(r, order)
            valid = np.isfinite(pieces).all(axis=1)
            code = np.zeros(len(pieces), dtype=int)
            ranks = np.argsort(pieces, axis=1, kind="stable")
            for k, perm in enumerate(itertools.permutations(range(order))):
                code[(ranks == perm).all(axis=1)] = k
            n_words = w - order + 1
            hits = pd.DataFrame(0.0, index=range(len(pieces)), columns=range(math.factorial(order)))
            hits = hits.to_numpy(copy=True)
            hits[np.arange(len(pieces)), code] = 1.0
            hits[~valid] = np.nan
            share = pd.DataFrame(hits).rolling(n_words).sum().to_numpy() / n_words
            with np.errstate(divide="ignore", invalid="ignore"):
                terms = np.where(share > 1e-12, share * np.log(share), 0.0)
            h = -terms.sum(axis=1) / math.log(math.factorial(order))
            value[order - 1:] = np.where(np.isfinite(share).all(axis=1), h, np.nan)
        out[f"permentropy_{order}_{w}d"] = pd.Series(value, index=x.index)
    return out


def causal_wavelet(x: pd.Series, levels: int = WAVELET_LEVELS) -> tuple[list[pd.Series], pd.Series]:
    """`(détails du niveau 1 à levels, tendance)` : à chaque niveau, la tendance est une moyenne pondérée de quatre valeurs PASSÉES espacées de
    2^(niveau-1) séances, et le détail est ce qu'elle retire. `x` = somme des détails + tendance, exactement, à chaque date."""
    details, smooth = [], x
    for j in range(levels):
        coarser = sum(c * smooth.shift(k * 2 ** j) for k, c in enumerate(_SCALING))
        details.append(smooth - coarser)
        smooth = coarser
    return details, smooth


def wavelets(x: pd.Series) -> dict[str, pd.Series]:
    details, trend = causal_wavelet(x)
    step = x.diff().rolling(WAVELET_WINDOW).std()
    energy = [(d ** 2).rolling(WAVELET_WINDOW).mean() for d in details]
    total = sum(energy)
    out = {"wav_gap": _ratio(x - trend, step), "wav_slope": _ratio(trend.diff(5), step),
           "wav_noise_share": _ratio(energy[0] + energy[1], total)}
    out.update({f"wav_d{j + 1}": _ratio(d, step) for j, d in enumerate(details)})
    return out
