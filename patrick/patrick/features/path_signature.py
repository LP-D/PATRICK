"""Signature tronquée du chemin (temps, cours, volume) sur une fenêtre passée (FE22, lot 3 des 200 idées quant, 26/12/2026). NON BRANCHÉ.

La signature est la suite des intégrales itérées d'un chemin (Lyons, 1998) : le niveau 1 est l'accroissement, le niveau 2 contient les aires
(qui, du cours ou du volume, a bougé d'abord), le niveau 3 la forme. Elle résume l'ORDRE des mouvements, ce qu'aucune moyenne ne garde.
Chemin linéaire par morceaux, calculé exactement par l'identité de Chen."""
from __future__ import annotations

import numpy as np
import pandas as pd

SIGNATURE_WINDOW = 21
WINDOWS = {"signature": 2 * SIGNATURE_WINDOW + 1}


def signature(steps: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Niveaux 1, 2 et 3 de chemins `[chemin, pas, dimension]` donnés par leurs accroissements."""
    n, length, d = steps.shape
    one, two, three = np.zeros((n, d)), np.zeros((n, d, d)), np.zeros((n, d, d, d))
    for k in range(length):
        s = steps[:, k]
        ss = np.einsum("ni,nj->nij", s, s)
        three += np.einsum("nij,nk->nijk", two, s) + np.einsum("ni,njk->nijk", one, ss) / 2 + np.einsum("nij,nk->nijk", ss, s) / 6
        two += np.einsum("ni,nj->nij", one, s) + ss / 2
        one += s
    return one, two, three


def path_signature(x: pd.Series, volume: pd.Series | None = None) -> dict[str, pd.Series]:
    """Termes de la signature qui ne se déduisent pas des autres : aires de Lévy du niveau 2, et termes de niveau 3 du couple (temps, cours).
    Le cours est mis à l'échelle de sa volatilité sur la fenêtre et le temps va de 0 à 1 : sans unité, comparable d'un actif à l'autre."""
    w = SIGNATURE_WINDOW
    r = x.diff()
    sd = r.rolling(w).std()
    channels = [r]
    if volume is not None:
        v = np.log(volume.where(volume > 0))
        channels.append(v - v.rolling(w).mean())                            # canal cumulé : excès de volume accumulé
    data = np.stack([c.to_numpy(dtype=float) for c in channels], axis=1)
    out = np.full((len(x), 3 + 3 * (len(channels) - 1)), np.nan)
    if len(x) >= w:
        blocks = np.lib.stride_tricks.sliding_window_view(data, w, axis=0).transpose(0, 2, 1)
        ends = np.arange(w - 1, len(x))
        scale = sd.to_numpy()[ends]
        ok = np.isfinite(blocks).all(axis=(1, 2)) & (scale > 1e-12)
        steps = np.concatenate([np.full((int(ok.sum()), w, 1), 1.0 / w), blocks[ok]], axis=2)
        steps[:, :, 1] /= scale[ok, None] * np.sqrt(w)
        if len(channels) > 1:
            steps[:, :, 2] /= w
        one, two, three = signature(steps)
        area = (two - two.transpose(0, 2, 1)) / 2
        got = [area[:, 0, 1], three[:, 0, 1, 1], three[:, 1, 1, 0]]
        if len(channels) > 1:
            got += [one[:, 2], area[:, 0, 2], area[:, 1, 2]]
        out[ends[ok]] = np.stack(got, axis=1)
    names = ["sig_area_tp", "sig_tpp", "sig_ppt", "sig_v", "sig_area_tv", "sig_area_pv"][:out.shape[1]]
    return {name: pd.Series(out[:, i], index=x.index) for i, name in enumerate(names)}
