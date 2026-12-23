"""Dépêches presque identiques regroupées en un seul événement (AM38, AM39, AF41).

Règle causale : les dépêches sont lues dans l'ordre où elles sont connues ; chacune rejoint le groupe dont la PREMIÈRE dépêche lui
ressemble le plus (similarité des titres ≥ `THRESHOLD`, dans les `WINDOW_HOURS` précédentes), sinon elle ouvre un groupe. Le groupe d'une
dépêche ne dépend donc que de ce qui était déjà connu, et ne change pas quand d'autres arrivent. Comparer à la première dépêche, et non à la
dernière, évite qu'un groupe dérive de proche en proche vers un autre sujet.

Seuil mesuré le 2026-12-23 sur les 2 087 nouvelles utilisables de la base : au-dessus de 0,70 toutes les paires lues sont la même
dépêche ; entre 0,60 et 0,70 presque toujours le même événement ; à 0,55 apparaissent des rubriques quotidiennes au titre récurrent.
À 0,60 : 41 rapprochements, un seul faux à la lecture (deux entretiens accordés à des revues au nom voisin).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.text import novelty

THRESHOLD = 0.60
WINDOW_HOURS = 72.0
_CHUNK = 512


def similarities(titles) -> np.ndarray:
    """Matrice des similarités (cosinus sur mots et paires de mots) ; petits ensembles seulement."""
    x = novelty._vectorizer().transform(list(titles))
    return (x @ x.T).toarray()


def assign(titles, known_at, published_at=None) -> np.ndarray:
    """Pour chaque dépêche, la position (dans l'entrée) de la première de son groupe."""
    titles = list(titles)
    n = len(titles)
    out = np.arange(n)
    if n < 2:
        return out
    known = _ns(known_at)
    order = np.lexsort((np.arange(n), known if published_at is None else _ns(published_at), known))
    known = known[order]
    x = novelty._vectorizer().transform([titles[i] for i in order]).tocsr()
    window = int(WINDOW_HOURS * 3600 * 1e9)
    head = np.arange(n)                                 # position triée de la première dépêche du groupe
    for lo in range(0, n, _CHUNK):
        hi = min(n, lo + _CHUNK)
        first = int(np.searchsorted(known, known[lo] - window, side="left"))
        sims = (x[lo:hi] @ x[first:hi].T).tocsr()
        for row in range(hi - lo):
            pos = lo + row
            a, b = sims.indptr[row], sims.indptr[row + 1]
            cols, vals = sims.indices[a:b] + first, sims.data[a:b]
            ok = (vals >= THRESHOLD) & (cols < pos) & (known[cols] >= known[pos] - window) & (head[cols] == cols)
            if ok.any():
                cols, vals = cols[ok], vals[ok]
                head[pos] = cols[np.lexsort((cols, -vals))[0]]
    out[order] = order[head]
    return out


def _ns(times) -> np.ndarray:
    return pd.DatetimeIndex(pd.to_datetime(pd.Series(list(times)), utc=True)).as_unit("ns").asi8


def with_events(items: pd.DataFrame) -> pd.DataFrame:
    """`items` (colonnes `item_id`, `title`, `known_at`, `published_at`) avec `event_id` = identifiant de la première dépêche du groupe."""
    ids = items["item_id"].to_numpy()
    return items.assign(event_id=ids[assign(items["title"], items["known_at"], items["published_at"])] if len(ids) else ids)
