"""Score de nouveauté d'une news : 1 − similarité maximale avec les news PARUES AVANT (dans une fenêtre).

Une dépêche reprise dix fois par dix agences n'apporte d'information que la première fois ; sans ce score, le volume
d'articles confond « événement important » et « événement très recopié ».

Point-in-time par construction : seules les news **strictement antérieures** comptent (deux news simultanées ne se voient pas),
et le vectoriseur par hachage n'a aucune statistique de corpus à ajuster (pas d'IDF calculé sur le futur). Le score d'une
news ne change donc jamais quand de nouvelles news arrivent.

C47 (200 idées, 2026-12-07) : seules les news « fraîches » servent de RÉFÉRENCE (`reference`, vue dans les 72 h de sa
publication, `aggregate.MAX_LAG_HOURS`). Une news relue des mois plus tard porte l'heure de sa première observation : sans ce filtre,
elle comptait comme une dépêche de la semaine et rabaissait la nouveauté des vraies news qui la suivaient (263 des 519 news de la
base étaient dans ce cas). Les news périmées reçoivent toujours un score, mais ne pèsent plus sur celui des autres (`VERSION` 2).
"""
from __future__ import annotations

import functools

import numpy as np
import pandas as pd

VERSION = "2"           # 2 : les news périmées ne servent plus de référence (C47)



@functools.cache
def _vectorizer():
    """Le vectoriseur (sans état : hachage), construit au premier usage -- sklearn n'est pas chargé au démarrage de l'application
    (A48 des 200 idées)."""
    from sklearn.feature_extraction.text import HashingVectorizer
    return HashingVectorizer(n_features=2 ** 18, alternate_sign=False, norm="l2", ngram_range=(1, 2), lowercase=True)


def novelty_scores(texts, times, window_days: float = 7.0, index=None, reference=None) -> pd.Series:
    """1 − similarité maximale avec les news strictement antérieures de la fenêtre. `reference` (booléens alignés sur `texts`,
    défaut : toutes) dit lesquelles peuvent servir d'antériorité ; chaque news est notée, référence ou non."""
    texts = list(texts)
    n = len(texts)
    out_index = pd.Index(index) if index is not None else pd.RangeIndex(n)
    if n == 0:
        return pd.Series(dtype=float, index=out_index)
    t = pd.DatetimeIndex(times)
    if t.tz is not None:
        t = t.tz_convert("UTC").tz_localize(None)
    ns = t.as_unit("ns").asi8
    order = np.argsort(ns, kind="stable")
    sorted_ns = ns[order]
    ref = np.ones(n, dtype=bool) if reference is None else np.asarray(reference, dtype=bool)
    ref_sorted = ref[order]
    xs = _vectorizer().transform([texts[i] for i in order]).tocsr()
    window = int(window_days * 86_400 * 1e9)
    scores_sorted = np.ones(n)
    for pos in range(n):
        hi = np.searchsorted(sorted_ns, sorted_ns[pos], side="left")       # strictement antérieures
        lo = np.searchsorted(sorted_ns, sorted_ns[pos] - window, side="left")
        prior = lo + np.flatnonzero(ref_sorted[lo:hi])
        if len(prior):
            sims = (xs[prior] @ xs[pos].T).toarray()
            scores_sorted[pos] = 1.0 - min(1.0, max(0.0, float(sims.max())))
    scores = np.empty(n)
    scores[order] = scores_sorted
    return pd.Series(scores, index=out_index)
