"""Carte des thèmes d'actualité par semaine et par actif (IM38) : de quoi parlent les nouvelles, et pour quels actifs.

Lecture DESCRIPTIVE : les thèmes sont ajustés d'un coup sur toute la période montrée, donc avec le vocabulaire de la fin pour décrire le début.
Ce n'est pas une variable de modèle et rien n'est enregistré ; pour un modèle, voir `text/topics.py` (ajustement sur le passé seulement).

Méthode : factorisation en matrices positives (NMF) du TF-IDF, une voix par événement (`text/clusters.py`). Mesuré le 2026-12-23 sur
2 046 événements : 0,3 s et des thèmes lisibles, contre 8 s et des thèmes mélangés pour le LDA de `topics.py` sur ces textes courts.
Les thèmes restent fragiles : ajustés sur une moitié des textes, ils ne partagent qu'environ la moitié de leurs mots principaux avec le tout.
"""
from __future__ import annotations

import re
import sqlite3

import numpy as np
import pandas as pd

from patrick.text import clusters, store

MAX_LAG_HOURS = 72.0
WEEKS = 8
N_TOPICS = 8
N_ASSETS = 12
MIN_EVENTS = 30
_FILLER = re.findall(r"\w+", "january february march april may june july august september october november december monday tuesday wednesday thursday "
                             "friday saturday sunday said says say new year years week month mr ms how why what will could")


def _text(title: str, summary) -> str:
    return f"{title}. {summary}" if isinstance(summary, str) else title


def build(conn: sqlite3.Connection, now=None, weeks: int = WEEKS, n_topics: int = N_TOPICS) -> dict | None:
    """`topics` (mots principaux, total), `weeks` (lundi, événements par thème), `assets` (les plus cités, événements par thème) ;
    `None` s'il y a moins de `MIN_EVENTS` événements. Un événement compte dans son thème dominant, ou dans `none` si aucun mot connu."""
    from sklearn.decomposition import NMF
    from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS, TfidfVectorizer

    now = pd.Timestamp.now(tz="UTC") if now is None else pd.Timestamp(now)
    this_monday = now.normalize() - pd.Timedelta(days=now.weekday())
    start = this_monday - pd.Timedelta(weeks=weeks - 1)
    items = store.load_items(conn, start=start, max_lag_hours=MAX_LAG_HOURS)
    items = clusters.with_events(items[items["known_at"] <= now])
    events = items[items["item_id"] == items["event_id"]]
    if len(events) < MIN_EVENTS:
        return None
    vec = TfidfVectorizer(stop_words=list(ENGLISH_STOP_WORDS.union(_FILLER)), sublinear_tf=True, min_df=3, max_df=0.5,
                          token_pattern=r"(?u)\b[^\W\d_]{3,}\b")
    try:
        x = vec.fit_transform([_text(t, s) for t, s in zip(events["title"], events["summary"], strict=True)])
    except ValueError:                      # aucun mot commun à trois événements
        return None
    k = min(n_topics, *x.shape)
    model = NMF(k, init="nndsvd", random_state=0, max_iter=400)
    load = model.fit_transform(x)
    main = np.where(load.max(axis=1) > 1e-9, load.argmax(axis=1), -1)
    size = np.bincount(main[main >= 0], minlength=k)
    order = np.argsort(-size, kind="stable")                                          # le thème le plus fourni d'abord
    rank = np.empty(k, dtype=int)
    rank[order] = np.arange(k)
    main = np.where(main >= 0, rank[main], -1)
    vocab = vec.get_feature_names_out()
    topics = [{"words": [str(w) for w in vocab[np.argsort(-model.components_[j], kind="stable")[:4]]], "n": int(size[j])} for j in order]

    def counts(mask) -> dict:
        part = main[mask]
        return {"n": len(part), "counts": np.bincount(part[part >= 0], minlength=k).tolist(), "none": int((part < 0).sum())}

    monday = (events["known_at"].dt.normalize() - pd.to_timedelta(events["known_at"].dt.weekday, unit="D")).dt.strftime("%Y-%m-%d").to_numpy()
    rows = [{"monday": str(m), "partial": m == this_monday.strftime("%Y-%m-%d"), **counts(monday == m)} for m in np.unique(monday)]
    links = store.load_links(conn).merge(items[["item_id", "event_id"]], on="item_id").drop_duplicates(["symbol", "event_id"])
    top = links.groupby("symbol").size().sort_values(ascending=False, kind="stable").head(N_ASSETS).index
    ids = events["item_id"].to_numpy()
    assets = [{"symbol": s, **counts(np.isin(ids, links.loc[links["symbol"] == s, "event_id"]))} for s in top]
    return {"topics": topics, "weeks": rows, "assets": assets, "n_events": len(events)}
