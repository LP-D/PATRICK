"""Les modèles passés au banc `ml_bench` : références, bases directes, puis un réglage unique par code ML1 à ML25, fixé avant les mesures.

Un code se compare à sa base directe, le même modèle SANS l'idée : la logistique à deux classes pour un modèle linéaire, LightGBM à quatre
classes pour un traitement des étiquettes. ML9, ML10 et ML25 suivent le temps à l'intérieur du bloc de test (étiquettes lues avec un horizon
de retard) : leur base est la logistique réajustée tous les `REFIT` jours, qui lit les mêmes étiquettes."""
from __future__ import annotations

from collections.abc import Callable

import numpy as np
from lightgbm import LGBMClassifier, LGBMRegressor
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.tree import DecisionTreeClassifier

from patrick.models import ml_labels as labels
from patrick.models import ml_linear as linear
from patrick.models import ml_panel as shared
from patrick.models import ml_trees as trees
from patrick.models.linear import LinearClassifier
from patrick.models.ml_bench import (
    AUX_HORIZONS,
    DONORS,
    SEED,
    Cell,
    Entry,
    classes_of,
    p_up,
)

REFIT = 63
# Colonnes de `ml_bench.features`, par famille (ML10).
GROUPS = ((0, 1, 2, 3), (4, 5, 6, 13), (7, 8, 9), (10, 11, 12), (14, 15, 16, 19), (17, 18), (20, 21), (22, 23))


def _lgbm(**kw) -> LGBMClassifier:
    return LGBMClassifier(**{**trees.BOOST, "random_state": SEED, **kw})


def _logit_two() -> LogisticRegression:
    return LogisticRegression(C=1.0, max_iter=500)


def four(factory: Callable) -> Callable[[Cell], np.ndarray]:
    return lambda c: p_up(factory().fit(c.X_tr, c.y_tr), c.X_te)


def two(factory: Callable[[Cell], object]) -> Callable[[Cell], np.ndarray]:
    return lambda c: p_up(factory(c).fit(c.X_tr, c.up_tr), c.X_te)          # type: ignore[attr-defined]


def _known(c: Cell) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(variables, direction, ligne utilisable) de tout le passé puis du bloc de test, dans l'ordre. Une étiquette n'est lue que `horizon` lignes plus tard."""
    rows = np.arange(c.test[-1] + 1)
    return c.scale(c.asset.X[rows]), (c.asset.ret[rows] > 0).astype(int), np.abs(c.asset.z[rows]) >= 0.25


def refitted(factory: Callable[[Cell], object]) -> Callable[[Cell], np.ndarray]:
    """Réajustement tous les `REFIT` jours du bloc de test, sur les étiquettes déjà connues."""
    def run(c: Cell) -> np.ndarray:
        X, up, usable = _known(c)
        out = np.empty(len(c.test))
        for start in range(0, len(c.test), REFIT):
            first = c.test[start]
            past = np.flatnonzero(usable[: first - c.horizon])
            block = c.test[start:start + REFIT]
            out[start:start + REFIT] = p_up(factory(c).fit(X[past], up[past]), X[block])          # type: ignore[attr-defined]
        return out
    return run


def walked(factory: Callable[[Cell], object]) -> Callable[[Cell], np.ndarray]:
    def run(c: Cell) -> np.ndarray:
        X, up, _ = _known(c)
        return factory(c).walk(X, up, delay=c.horizon)[c.test]          # type: ignore[attr-defined]
    return run


def _with_dist(c: Cell, mu: np.ndarray, sigma: np.ndarray) -> np.ndarray:
    from scipy.stats import norm
    c.extra.update(mu=mu, sigma=sigma)
    return np.asarray(norm.cdf(mu / sigma))


def _frequency(c: Cell) -> np.ndarray:
    """Aucune variable : fréquence des hausses de l'entraînement, et loi normale constante pour le CRPS."""
    c.extra.update(mu=np.full(len(c.test), c.z_tr.mean()), sigma=np.full(len(c.test), c.z_tr.std()))
    return np.full(len(c.test), c.up_tr.mean())


def _value(c: Cell) -> np.ndarray:
    """Base de ML5 : LightGBM sur la valeur, écart-type constant estimé sur la fin purgée de l'entraînement."""
    def model():
        return LGBMRegressor(**{**trees.BOOST, "random_state": SEED})
    head, tail = linear.purged_tail(len(c.z_tr), c.horizon)
    sigma = float(np.std(c.z_tr[tail] - model().fit(c.X_tr[head], c.z_tr[head]).predict(c.X_tr[tail])))
    return _with_dist(c, np.asarray(model().fit(c.X_tr, c.z_tr).predict(c.X_te)), np.full(len(c.test), sigma))


def _ngboost(c: Cell) -> np.ndarray:
    return _with_dist(c, *trees.NaturalBoosting(random_state=SEED).fit(c.X_tr, c.z_tr).predict_dist(c.X_te))


def _smoothed(c: Cell) -> np.ndarray:
    soft = labels.smooth_labels(c.ret_tr, *c.bounds, width=0.1 * float(np.std(c.ret_tr)))
    return p_up(labels.fit_soft(_lgbm, c.X_tr, soft), c.X_te)


def _uniqueness(c: Cell) -> np.ndarray:
    """Base de ML14 : unicité moyenne de chaque étiquette (même définition que `models/uniqueness.py`, sans matrice lignes x séances)."""
    start, span = c.asset.calendar.get_indexer(c.asset.dates[c.train]), c.horizon + 1
    alive = np.zeros(start[-1] + span + 1)
    np.add.at(alive, start, 1)
    np.add.at(alive, start + span, -1)
    total = np.r_[0.0, np.cumsum(1 / np.maximum(np.cumsum(alive), 1))]
    return (total[start + span] - total[start]) / span


def _clear(c: Cell) -> np.ndarray:
    keep = labels.clear_moves(c.z_tr)
    return p_up(_lgbm().fit(c.X_tr[keep], c.y_tr[keep]), c.X_te)


def _confident(c: Cell) -> np.ndarray:
    keep = labels.confident_mask(labels.out_of_fold(_lgbm, c.X_tr, c.y_tr, gap=c.horizon), c.y_tr)
    return p_up(_lgbm().fit(c.X_tr[keep], c.y_tr[keep]), c.X_te)


def _mixup(c: Cell) -> np.ndarray:
    return p_up(labels.fit_soft(_lgbm, *labels.temporal_mixup(c.X_tr, c.y_tr, 4)), c.X_te)


def _neighbours(c: Cell) -> np.ndarray:
    return p_up(linear.TrajectoryNeighbours(spacing=max(c.horizon, 20)).fit(c.asset.paths[c.train], c.up_tr), c.asset.paths[c.test])


def _sharpe(c: Cell) -> np.ndarray:
    """Position quotidienne : appris sur le rendement de la séance suivante, jours plats compris (le portefeuille les traverse)."""
    rows = np.flatnonzero(c.panel.train_mask(c.asset, c.horizon, c.fold, keep_flat=True))
    return p_up(linear.SharpeLinear().fit(c.scale(c.asset.X[rows]), c.asset.next_ret[rows]), c.X_te)


def _dro(c: Cell) -> np.ndarray:
    regime = np.digitize(c.asset.X[c.train][:, 12], [1 / 3, 2 / 3])            # rang de volatilité sur un an : calme, normal, agité
    return p_up(linear.GroupDROLogit().fit(c.X_tr, c.up_tr, groups=regime), c.X_te)


def _distilled(c: Cell) -> np.ndarray:
    teacher = p_up(_lgbm().fit(c.X_tr, c.y_tr), c.X_tr)
    return trees.DistilledTree().fit(c.X_tr, teacher).probability_up(c.X_te)


def _net(auxiliary: bool) -> Callable[[Cell], np.ndarray]:
    """Même réseau, mêmes lignes (purgées de l'horizon le plus long) : avec ou sans les autres horizons."""
    def run(c: Cell) -> np.ndarray:
        rows = np.flatnonzero(c.panel.train_mask(c.asset, max(AUX_HORIZONS), c.fold))
        main = AUX_HORIZONS.index(c.horizon)
        Y = c.asset.aux[rows] if auxiliary else c.asset.aux[rows][:, main]
        return p_up(shared.MultiHorizonNet(main=main if auxiliary else 0, random_state=SEED).fit(c.scale(c.asset.X[rows]), Y), c.X_te)
    return run


def _pool(c: Cell, symbols: tuple[str, ...]) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Entraînement de plusieurs actifs, chacun mis à sa propre échelle : (variables, rendements en volatilités, classes, dates)."""
    parts = []
    for symbol in symbols:
        if symbol not in c.panel.frame:
            continue
        own = c.panel.cell(symbol, c.horizon, c.fold)
        if len(own.train) >= 250 and len(np.unique(own.y_tr)) == 4:
            parts.append((own.X_tr, own.z_tr, classes_of(own.ret_tr, *own.bounds), own.asset.dates[own.train].to_numpy()))
    X, z, y, dates = (np.concatenate(v) for v in zip(*parts, strict=True))
    return X, z, y, dates


def _transfer(c: Cell) -> np.ndarray:
    X, _, y, _ = _pool(c, (c.asset.symbol, *DONORS[c.asset.symbol]))
    source = _lgbm().fit(X, y)
    return p_up(shared.TransferBoosting(source, random_state=SEED).fit(c.X_tr, c.y_tr), c.X_te)


def _ranked(kind: str) -> Callable[[Cell], np.ndarray]:
    """Un modèle pour toutes les cibles d'un pli (`panel.memo`). P(hausse) affichée : sigmoïde du score, seul l'ordre du jour a un sens."""
    def run(c: Cell) -> np.ndarray:
        key = (kind, c.horizon, c.fold)
        if key not in c.panel.memo:
            X, z, _, dates = _pool(c, c.panel.targets)
            c.panel.memo[key] = (shared.DateRanker(random_state=SEED).fit(X, z, dates) if kind == "rank"
                                 else LGBMRegressor(**{**trees.BOOST, "random_state": SEED}).fit(X, z))
        score = np.asarray(c.panel.memo[key].predict(c.X_te))
        c.extra["rank"] = score
        return linear.sigmoid(score)
    return run


ENTRIES: list[Entry] = [
    # Références et bases directes
    Entry("frequence", _frequency),
    Entry("logit", four(lambda: LinearClassifier(class_weight=None))),          # type: ignore[arg-type]
    Entry("lgbm", four(_lgbm)),
    Entry("logit_prod", four(LinearClassifier)),
    Entry("lgbm_prod", four(lambda: _lgbm(class_weight="balanced"))),
    Entry("rf", four(lambda: RandomForestClassifier(200, max_depth=6, min_samples_leaf=5, random_state=SEED, n_jobs=1))),
    Entry("logit_2", two(lambda c: _logit_two())),
    Entry("logit_suivie", refitted(lambda c: _logit_two())),
    Entry("unicite", lambda c: p_up(_lgbm().fit(c.X_tr, c.y_tr, sample_weight=_uniqueness(c)), c.X_te)),
    Entry("lgbm_valeur", _value),
    Entry("lgbm_panel", _ranked("value")),
    Entry("reseau_seul", _net(False)),
    Entry("arbre_direct", two(lambda c: DecisionTreeClassifier(max_depth=3, min_samples_leaf=100, random_state=SEED))),
    # Les 25 codes
    Entry("extratrees", four(trees.build_extra_trees), "rf", "ML1"),
    Entry("foret_honnete", four(trees.HonestForest), "rf", "ML2"),
    Entry("dart", four(trees.build_dart), "lgbm", "ML3"),
    Entry("feuilles_lin", four(trees.build_linear_tree), "lgbm", "ML4"),
    Entry("ngboost", _ngboost, "lgbm_valeur", "ML5", main="crps"),
    Entry("nystrom", two(lambda c: linear.NystromSVM(gap=c.horizon)), "logit_2", "ML6"),
    Entry("alea_100", two(lambda c: linear.RandomFeatureRidge(100, gap=c.horizon))),
    Entry("alea_1000", two(lambda c: linear.RandomFeatureRidge(1000, gap=c.horizon))),
    Entry("alea_4000", two(lambda c: linear.RandomFeatureRidge(4000, gap=c.horizon)), "alea_100", "ML7"),
    Entry("voisins", _neighbours, "logit_2", "ML8"),
    Entry("dynamique", walked(lambda c: linear.DynamicLogit(weight=1 / c.horizon)), "logit_suivie", "ML9"),
    Entry("moyenne_dyn", walked(lambda c: linear.DynamicModelAveraging(GROUPS, weight=1 / c.horizon)), "logit_suivie", "ML10"),
    Entry("horseshoe", two(lambda c: linear.HorseshoeLogit(weight=1 / c.horizon)), "logit_2", "ML11"),
    Entry("focale", four(trees.FocalBoosting), "lgbm", "ML12"),
    Entry("lissage", _smoothed, "lgbm", "ML13"),
    Entry("ampleur", lambda c: p_up(_lgbm().fit(c.X_tr, c.y_tr, sample_weight=labels.magnitude_weights(c.z_tr)), c.X_te), "unicite", "ML14"),
    Entry("sans_ambigus", _clear, "lgbm", "ML15"),
    Entry("lambdarank", _ranked("rank"), "lgbm_panel", "ML16", main="ic"),
    Entry("sharpe_lin", _sharpe, "logit_2", "ML17", main="sharpe"),
    Entry("multi_tache", _net(True), "reseau_seul", "ML18"),
    Entry("group_dro", _dro, "logit_2", "ML20"),
    Entry("invariante", two(lambda c: linear.InvariantLogit()), "logit_2", "ML21"),
    Entry("confiant", _confident, "lgbm", "ML22"),
    Entry("mixup", _mixup, "lgbm", "ML23"),
    Entry("distille", _distilled, "lgbm", "ML24"),
    Entry("fenetre", refitted(lambda c: linear.WindowLogit(gap=c.horizon)), "logit_suivie", "ML25"),
    Entry("transfert", _transfer, "lgbm", "ML19"),
]
