"""Références du banc `ml_bench`. Un nouveau modèle s'y ajoute par une ligne `Entry(nom, calcul, base directe, code)`, réglage fixé avant la mesure.

Les 25 modèles du lot 4 n'y sont plus : aucun n'a passé la règle. Leur code, leurs tests et leurs entrées sont au commit cité par
`docs/research/quant-4-modeles-2026-12-26.md`."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np
from lightgbm import LGBMClassifier
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression

from patrick.models.linear import LinearClassifier
from patrick.models.ml_bench import SEED, Cell, Entry, p_up

BOOST: dict[str, Any] = {"n_estimators": 200, "max_depth": 5, "learning_rate": 0.05, "num_leaves": 31, "min_child_samples": 10,
                         "subsample": 0.8, "verbose": -1, "n_jobs": 1}         # réglages de LightGBM dans `models/registry.py`


def _lgbm(**kw) -> LGBMClassifier:
    return LGBMClassifier(**{**BOOST, "random_state": SEED, **kw})


def four(factory: Callable) -> Callable[[Cell], np.ndarray]:
    """Classifieur appris sur les 4 classes."""
    return lambda c: p_up(factory().fit(c.X_tr, c.y_tr), c.X_te)


def two(factory: Callable) -> Callable[[Cell], np.ndarray]:
    """Classifieur appris sur la direction seule."""
    return lambda c: p_up(factory().fit(c.X_tr, c.up_tr), c.X_te)


def _frequency(c: Cell) -> np.ndarray:
    """Aucune variable : fréquence des hausses de l'entraînement, et loi normale constante pour le CRPS."""
    c.extra.update(mu=np.full(len(c.test), c.z_tr.mean()), sigma=np.full(len(c.test), c.z_tr.std()))
    return np.full(len(c.test), c.up_tr.mean())


ENTRIES: list[Entry] = [
    Entry("frequence", _frequency),
    Entry("logit", four(lambda: LinearClassifier(class_weight=None))),          # type: ignore[arg-type]
    Entry("lgbm", four(_lgbm)),
    Entry("logit_prod", four(LinearClassifier)),
    Entry("lgbm_prod", four(lambda: _lgbm(class_weight="balanced"))),
    Entry("rf", four(lambda: RandomForestClassifier(200, max_depth=6, min_samples_leaf=5, random_state=SEED, n_jobs=1))),
    Entry("logit_2", two(lambda: LogisticRegression(C=1.0, max_iter=500))),
]
