"""Sélection des variables d'un jeu d'entraînement, avec ses mémoires : cache SQLite par N, classement SHAP complet gardé par le processus.

Sorti tel quel de `pipeline/engine.py` (PR2, 26/12/2026), qui importe `_select` et `_select_batch`. Un test qui remplace `shap_order`, `select_features` ou une
borne vise CE module ; un test qui remplace `_select` pour le moteur vise `engine`, où il est appelé.
"""
from __future__ import annotations

import hashlib
import json

import numpy as np

from patrick.config.schema import RunConfig
from patrick.core.run_log import run_logger
from patrick.pipeline import parallel, pause
from patrick.selection import preselect
from patrick.selection._common import RANKING_VERSION
from patrick.selection.registry import select_features
from patrick.selection.shap_select import shap_order
from patrick.tracking import db as trackdb

log = run_logger()


def _pre(config: RunConfig) -> dict:
    """`{"pre": ...}` des options de présélection (CO31, OP33), vide pour un run qui n'en utilise pas."""
    options = preselect.options_of(config.selection)
    return {"pre": options} if options else {}


def _selector_config_hash(config: RunConfig, n_feat: int, seed: int) -> str:
    """S2: only the selector parameters that actually reach `select_features`/
    `shap_rank` -- method, the requested N, `shap_sample`, `pool_prefilter`,
    seed. Deliberately excludes `sampler`/`algo`/model hyperparameters and
    `selection.track_stability`: none of them are ever passed into
    `_select()`, confirmed by direct reading of every call site -- including
    one would make two selector configs that produce the SAME result look
    different (needless cache misses); omitting one that mattered would make
    two DIFFERENT results collide under the same key (silent corruption).

    `ranking` (`selection._common.RANKING_VERSION`): the ranking rule itself
    -- a change to it (e.g. the switch to a CPU-independent tie-break)
    changes the result for identical inputs, so it must change the key."""
    payload = json.dumps({
        "method": config.selection.method, "n_feat": n_feat,
        "shap_sample": config.selection.shap_sample,
        "pool_prefilter": config.features.pool_prefilter, "seed": seed,
        "ranking": RANKING_VERSION,
        **({"shap_recent": True} if config.validation.method_version >= 2 else {}),
        **_pre(config),
    }, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def _xy_data_hash(X_tr: np.ndarray, y_tr: np.ndarray) -> str:
    """The correctness guarantee of the selection cache key (see migration
    0014): `target`/`horizon`/`snapshot_id` alone under-specify the actual
    training data -- the same snapshot produces different (X_tr, y_tr) per
    regime and per fold/CPCV-combo. Measured cost on a generously-sized
    array (4000x1000, 32MB): ~40ms full SHA-256 vs ~10s for a real SHAP
    computation of the same size (0.4%) -- negligible, no cheaper summary
    hash needed."""
    h = hashlib.sha256(np.ascontiguousarray(X_tr).tobytes())
    h.update(np.ascontiguousarray(y_tr).tobytes())
    return h.hexdigest()


# Classement SHAP complet d'un jeu d'entraînement, par (empreinte de X et y, réglages du sélecteur sans N) : la sélection des N meilleures en
# est exactement le début (`selection.shap_select.shap_order`), donc la grille de N d'un même pli ne refait plus N fois le modèle pilote.
# Mémoire du processus seulement (le cache SQLite garde, lui, chaque sélection par N comme avant), bornée aux derniers jeux vus.
_SHAP_ORDERS: dict[tuple[str, str], np.ndarray] = {}
_SHAP_ORDERS_MAX = 256


def _shap_order_key(config: RunConfig, seed: int, data_hash: str) -> tuple[str, str]:
    return data_hash, _selector_config_hash(config, 0, seed)


def _remember_shap_order(key: tuple[str, str], order: np.ndarray) -> None:
    if key not in _SHAP_ORDERS and len(_SHAP_ORDERS) >= _SHAP_ORDERS_MAX:
        _SHAP_ORDERS.pop(next(iter(_SHAP_ORDERS)))
    _SHAP_ORDERS[key] = order


def _shap_order_args(config: RunConfig, X_tr: np.ndarray, y_tr: np.ndarray, seed: int) -> tuple[tuple, dict]:
    return ((X_tr, y_tr, config.features.pool_prefilter),
            {"shap_sample": config.selection.shap_sample, "seed": seed, "recent": config.validation.method_version >= 2, **_pre(config)})


_CONSTANT_NOTED: dict[str, None] = {}        # jeux d'entraînement déjà signalés (une ligne de journal par pli, pas par N)


def _note_constants(config: RunConfig, X_tr: np.ndarray, data_hash: str) -> None:
    if data_hash in _CONSTANT_NOTED:
        return
    _CONSTANT_NOTED[data_hash] = None
    while len(_CONSTANT_NOTED) > _SHAP_ORDERS_MAX:
        _CONSTANT_NOTED.pop(next(iter(_CONSTANT_NOTED)))
    if note := preselect.constant_note(X_tr, None, config.selection.drop_constant):
        log.info(note)


def _select(conn, target: str, horizon: int, snapshot_id: str,
            config: RunConfig, X_tr: np.ndarray, y_tr: np.ndarray, n_feat: int, seed: int) -> list[int]:
    pause.checkpoint()
    data_hash = _xy_data_hash(X_tr, y_tr)
    selector_hash = _selector_config_hash(config, n_feat, seed)
    cached = trackdb.get_cached_selection(conn, target, horizon, snapshot_id, data_hash, selector_hash)
    if cached is not None:
        return cached
    _note_constants(config, X_tr, data_hash)
    if config.selection.method == "shap":
        key = _shap_order_key(config, seed, data_hash)
        order = _SHAP_ORDERS.get(key)
        if order is None:
            args, kwargs = _shap_order_args(config, X_tr, y_tr, seed)
            order = shap_order(*args, **kwargs)
            _remember_shap_order(key, order)
        cols = [int(c) for c in order[:n_feat]]
    else:
        cols = [int(c) for c in select_features(config.selection.method, X_tr, y_tr, n_feat,
                                                 config.features.pool_prefilter, seed=seed,
                                                 shap_sample=config.selection.shap_sample,
                                                 shap_recent=config.validation.method_version >= 2, **_pre(config))]
    trackdb.save_cached_selection(conn, target, horizon, snapshot_id, data_hash, selector_hash, cols)
    return cols


def _select_batch(conn, target: str, horizon: int, snapshot_id: str, config: RunConfig,
                  items: list[tuple[np.ndarray, np.ndarray, int]], seed: int, jobs: int) -> list[list[int]]:
    """Same result as `[_select(conn, ..., X, y, n, seed) for X, y, n in items]`,
    with the cache misses computed by `jobs` worker processes (Sprint 2, exact):
    lookups and writes stay in this process, in the order of `items`; a key
    appearing twice is computed once. `jobs <= 1`: literally the loop above."""
    if jobs <= 1:
        return [_select(conn, target, horizon, snapshot_id, config, X, y, n, seed) for X, y, n in items]
    keys = [(_xy_data_hash(X, y), _selector_config_hash(config, n, seed)) for X, y, n in items]
    found: dict[tuple[str, str], list[int]] = {}
    todo: list[int] = []
    for i, key in enumerate(keys):
        if key in found:
            continue
        cached = trackdb.get_cached_selection(conn, target, horizon, snapshot_id, key[0], key[1])
        if cached is not None:
            found[key] = cached
        elif all(keys[j] != key for j in todo):
            todo.append(i)
            _note_constants(config, items[i][0], key[0])
    if config.selection.method == "shap":
        # Un classement complet par jeu d'entraînement distinct (et pas par N), calculé dans les processus ; chaque N en est le début.
        order_keys = [_shap_order_key(config, seed, keys[i][0]) for i in todo]
        missing = list(dict.fromkeys(k for k in order_keys if k not in _SHAP_ORDERS))
        first_item = {k: todo[order_keys.index(k)] for k in missing}
        tasks = [("shap_order", *_shap_order_args(config, items[first_item[k]][0], items[first_item[k]][1], seed)) for k in missing]
        for k, order in zip(missing, parallel.run_ordered(tasks, jobs), strict=True):
            _remember_shap_order(k, np.asarray(order))
        computed = [[int(c) for c in _SHAP_ORDERS[k][:items[i][2]]] for i, k in zip(todo, order_keys, strict=True)]
    else:
        tasks = [("select_features", (config.selection.method, items[i][0], items[i][1], items[i][2],
                                    config.features.pool_prefilter),
                  {"seed": seed, "shap_sample": config.selection.shap_sample,
                   "shap_recent": config.validation.method_version >= 2, **_pre(config)}) for i in todo]
        computed = [[int(c) for c in cols] for cols in parallel.run_ordered(tasks, jobs)]
    for i, cols in zip(todo, computed, strict=True):
        trackdb.save_cached_selection(conn, target, horizon, snapshot_id, keys[i][0], keys[i][1], cols)
        found[keys[i]] = cols
    return [found[k] for k in keys]
