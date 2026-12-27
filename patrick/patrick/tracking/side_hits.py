"""Réussite par sens : que valent les annonces de hausse seules, et les annonces de baisse seules ?

Pourquoi (demande de Léon, 2026-12-13) : la « bonne direction » mélange les deux sens. Une stratégie qui n'achète que (long seul) ne vit
que des annonces de hausse, une stratégie qui ne vend que (short seul) que des annonces de baisse. On lit donc, par sens, la part des
annonces justes (la précision de ce sens), avec la même décision causale que `Acc_dir_p` (`validation/direction.py`), pli par pli, sur les
plis de test du meilleur essai.

Chaque part va avec sa **base** : la part des périodes qui sont allées dans ce sens, soit le score de « toujours acheter » ou « toujours
vendre ». Sans elle, 56 % à la hausse paraît bon alors que l'actif montait 59 % du temps. À savoir en lisant les deux écarts : le modèle
annonce toujours un sens, donc ils ont toujours le même signe (une annonce de hausse mieux placée que le hasard en ôte une mauvaise à la
baisse), et des tailles proches puisque la décision coupe à la médiane. Ce qui sépare les deux sens, c'est surtout la base.

Noté par le moteur à la fin d'un lancement (`champion_duel._tested`, dans le résumé du job). Pour les lancements d'avant, calcul à la
lecture sur `prediction` (clé primaire : ~40 ms par essai, ~0,5 s disque froid), gardé en mémoire par essai terminé. `batch_side_hits(..., cached_only=True)` ne lit jamais la base des prédictions : une page l'appelle sans risquer d'attendre.
"""
from __future__ import annotations

import sqlite3

import numpy as np

from patrick.core.direction_classes import UP_CLASSES
from patrick.tracking import db as trackdb

MIN_CALLS = 20           # en dessous, la part d'un sens ne se lit pas

# `+path_id` : sans le plus unaire SQLite délaisse la clé primaire et balaie toute la table (voir `metric_backfill.PREDICTIONS_SQL`).
_SQL = ("SELECT COALESCE(fold_index, 0), y_true, p_up FROM prediction WHERE trial_id = ? AND split = 'test' AND +path_id = -1 "
        "ORDER BY fold_index, ts")
_CACHE_MAX = 512
_cache: dict[tuple[str, str, int], dict | None] = {}
NOT_READY: dict[str, dict] = {}          # réponse de `cached_only` quand un essai n'est pas encore en mémoire (à comparer avec `is`)


def side_hits(folds) -> dict | None:
    """`{"up": {hit, n, base}, "down": {hit, n, base}}` pour des plis `(classes réelles 0-3, P(hausse))` chronologiques ; un sens annoncé
    moins de `MIN_CALLS` fois vaut None, None tout court s'il n'y a rien à lire."""
    # Ici et pas en tête : `direction` charge sklearn (~1 s), à payer au premier calcul et non au démarrage du serveur.
    from patrick.validation import direction

    said, went = [], []
    for y_class, p_up in folds:
        y, p = np.asarray(y_class, dtype=float), np.asarray(p_up, dtype=float)
        keep = np.isfinite(y) & np.isfinite(p)
        if keep.any():
            said.append(direction.direction_from_p_up(p[keep]))
            went.append(np.isin(y[keep].astype(int), UP_CLASSES).astype(int))
    if not said:
        return None
    decided, real = np.concatenate(said), np.concatenate(went)
    out = {}
    for side, code in (("up", 1), ("down", 0)):
        called = decided == code
        n = int(called.sum())
        out[side] = {"hit": float((real[called] == code).mean()), "n": n, "base": float((real == code).mean())} if n >= MIN_CALLS else None
    return out if any(out.values()) else None


def _read(conn: sqlite3.Connection, trial_id: int) -> dict | None:
    folds: dict[int, tuple[list, list]] = {}
    for fold, y_true, p_up in conn.execute(_SQL, (trial_id,)):
        ys, ps = folds.setdefault(fold, ([], []))
        ys.append(np.nan if y_true is None else y_true)
        ps.append(np.nan if p_up is None else p_up)
    return side_hits(folds.values())


def batch_side_hits(conn: sqlite3.Connection, run_ids: list[str], *, cached_only: bool = False) -> dict[str, dict]:
    """`{run_id: side_hits}` du meilleur essai de chaque run ; un run sans meilleur essai ou sans P(hausse) est absent.
    `cached_only` : `NOT_READY` dès qu'un essai n'est pas en mémoire."""
    path = next((row[2] for row in conn.execute("PRAGMA database_list") if row[1] == "main"), "")
    out = {}
    for run_id, trial_id in trackdb.best_trials(conn, run_ids).items():
        key = (path, run_id, trial_id)
        if key in _cache:
            hits = _cache[key]
        elif cached_only:
            return NOT_READY
        else:
            hits = _read(conn, trial_id)
            if path:                                   # un meilleur essai ne change plus ; une base en mémoire n'a pas de nom stable
                if len(_cache) >= _CACHE_MAX:
                    _cache.clear()
                _cache[key] = hits
        if hits:
            out[run_id] = hits
    return out
