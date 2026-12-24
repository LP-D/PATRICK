"""Options d'ajustement d'un run (`RunConfig.models.options`, lot « variables et modèles » du 23/12/2026), toutes désactivées par défaut.

- arrêt anticipé des arbres boostés sur un bloc temporel purgé (AM31) ;
- pondération récente des lignes (AM29) ;
- `subsample_freq` de LightGBM ;
- signes imposés aux arbres de l'objectif « valeur exacte » (AM30, `models/monotone.py`) ;
- perte asymétrique de XGBoost (QT37, `models/cost_loss.py`) ;
- trou d'un horizon avant la validation interne des réseaux (AM31).

Elles voyagent en clair, dans l'argument `options` de `get_classifier` / `get_regressor`, jamais dans un état global du processus : le duel
rejoue la configuration du champion pendant la fin du run du challenger, et chacun doit garder les siennes."""
from __future__ import annotations

import numpy as np
from sklearn.base import BaseEstimator, clone, is_regressor

BOOSTED = {"XGBoost": "n_estimators", "LightGBM": "n_estimators", "GradientBoosting": "n_estimators", "CatBoost": "iterations"}
MIN_VALID_ROWS = 40
MIN_FIT_ROWS = 60


def fit_options(config, horizon: int, names: list[str] | None = None) -> dict:
    """`{}` quand le run n'a aucune option, sinon `{"options": {...}}` à fusionner dans les arguments du modèle. `names` : variables retenues,
    dans l'ordre des colonnes, pour les signes imposés."""
    chosen = config.models.options
    if chosen is None:
        return {}
    options = {k: v for k, v in chosen.model_dump().items() if k != "monotone"}
    if chosen.monotone and names is not None and config.objective.task == "value":
        from patrick.models.monotone import signs_for
        signs = signs_for(names, config.objective.target_symbol, config.objective.target_source)
        if any(signs):
            options["monotone"] = signs
    return {"options": {**options, "gap": int(horizon)}} if options else {}


def recency_weights(n: int, half_life: float) -> np.ndarray:
    """Poids `0,5 ** (âge / demi-vie)`, la dernière ligne ayant l'âge 0, ramenés à une moyenne de 1 (les seuils de poids minimal par
    feuille gardent alors leur sens)."""
    if n <= 0:
        return np.zeros(0)
    age = np.arange(n - 1, -1, -1, dtype=float)
    w = np.exp2(-age / float(half_life))
    return w * (n / w.sum())


def purged_tail(n: int, fraction: float, gap: int) -> tuple[int, int] | None:
    """`(fin de l'ajustement, début de la validation)` : la validation est la fin du train, séparée de l'ajustement par `gap` lignes (l'horizon :
    aucune étiquette d'ajustement ne recouvre la validation). `None` quand le train est trop court : pas d'arrêt anticipé."""
    start = n - max(MIN_VALID_ROWS, round(n * float(fraction)))
    end = start - max(int(gap), 0)
    return (end, start) if end >= MIN_FIT_ROWS else None


def _staged(model, X: np.ndarray, algo: str, n_trees: int):
    """Prédictions du modèle après 1, 2... `n_trees` arbres (probabilités, ou valeurs pour un régresseur)."""
    regressor = is_regressor(model)
    if algo == "XGBoost":
        for k in range(1, n_trees + 1):
            yield (model.predict(X, iteration_range=(0, k)) if regressor else model.predict_proba(X, iteration_range=(0, k)))
    elif algo == "LightGBM":
        for k in range(1, n_trees + 1):
            yield (model.predict(X, num_iteration=k) if regressor else model.predict_proba(X, num_iteration=k))
    else:
        yield from (model.staged_predict(X) if regressor else model.staged_predict_proba(X))


def _valid_loss(prediction, y: np.ndarray, classes: list | None) -> float:
    p = np.asarray(prediction, dtype=float)
    if classes is None:
        return float(np.mean((np.asarray(y, dtype=float) - p.ravel()) ** 2))
    picked = p[np.arange(len(y)), [classes.index(v) for v in y]]
    return float(-np.mean(np.log(np.clip(picked, 1e-12, None))))


def best_tree_count(losses, patience: int) -> int:
    """Nombre d'arbres de la plus petite perte, la recherche s'arrêtant après `patience` arbres sans progrès."""
    best, best_k = np.inf, 1
    for k, loss in enumerate(losses, start=1):
        if loss < best:
            best, best_k = loss, k
        elif k - best_k >= patience:
            break
    return best_k


class TemporalFit(BaseEstimator):
    """Un modèle de la grille dont l'ajustement tient compte du temps. Les lignes doivent être dans l'ordre des dates (échantillonneur « none »,
    vérifié par `RunConfig`).

    Arrêt anticipé : une sonde est ajustée sur le début du train, sa perte est lue arbre par arbre sur la fin purgée, puis le modèle est
    refait sur TOUT le train avec le nombre d'arbres retenu. Le modèle final est donc un modèle ordinaire (`native`), sans trace du découpage."""

    def __init__(self, algo: str, base, patience: int = 0, fraction: float = 0.15, gap: int = 0, half_life: int = 0):
        self.algo = algo
        self.base = base
        self.patience = patience
        self.fraction = fraction
        self.gap = gap
        self.half_life = half_life

    def _weights(self, n: int, sample_weight) -> np.ndarray | None:
        if not self.half_life:
            return None if sample_weight is None else np.asarray(sample_weight, dtype=float)
        w = recency_weights(n, self.half_life)
        return w if sample_weight is None else w * np.asarray(sample_weight, dtype=float)

    def _tree_count(self, X, y, w) -> int | None:
        cut = purged_tail(len(y), self.fraction, self.gap) if self.patience and self.algo in BOOSTED else None
        if cut is None:
            return None
        end, start = cut
        probe = clone(self.base)
        if not is_regressor(probe) and len(np.unique(y[:end])) < 2:
            return None
        probe.fit(X[:end], y[:end], **({} if w is None else {"sample_weight": w[:end]}))
        X_valid, y_valid, classes = X[start:], y[start:], None
        if not is_regressor(probe):
            classes = np.asarray(probe.classes_).ravel().tolist()
            known = np.isin(y_valid, classes)              # classe absente de la sonde : elle n'a aucune probabilité à noter
            X_valid, y_valid = X_valid[known], y_valid[known]
        if len(y_valid) < MIN_VALID_ROWS // 2:
            return None
        limit = int(probe.get_params()[BOOSTED[self.algo]])
        return best_tree_count((_valid_loss(p, y_valid, classes) for p in _staged(probe, X_valid, self.algo, limit)), int(self.patience))

    def fit(self, X, y, sample_weight=None):
        X, y = np.asarray(X), np.asarray(y).ravel()
        w = self._weights(len(y), sample_weight)
        self.n_trees_ = self._tree_count(X, y, w)
        self.model_ = clone(self.base)
        if self.n_trees_ is not None:
            self.model_.set_params(**{BOOSTED[self.algo]: self.n_trees_})
        self.model_.fit(X, y, **({} if w is None else {"sample_weight": w}))
        self.n_features_in_ = X.shape[1]
        return self

    def __sklearn_tags__(self):
        return self.base.__sklearn_tags__()

    @property
    def classes_(self):
        return self.model_.classes_

    @property
    def feature_importances_(self):
        return self.model_.feature_importances_

    def predict(self, X):
        return self.model_.predict(X)

    def predict_proba(self, X):
        return self.model_.predict_proba(X)


def native(model):
    """Le modèle ordinaire ajusté par un `TemporalFit` (tout autre modèle est rendu tel quel) : ce qu'un run exporte."""
    return model.model_ if isinstance(model, TemporalFit) else model


def apply_options(algo: str, base, options: dict | None):
    """`base` avec les options de temps du run, ou `base` lui-même quand elles ne le concernent pas."""
    options = options or {}
    patience = int(options.get("early_stopping_rounds", 0)) if algo in BOOSTED else 0
    half_life = int(options.get("recency_half_life", 0))
    if not patience and not half_life:
        return base
    return TemporalFit(algo, base, patience=patience, fraction=float(options.get("early_stopping_fraction", 0.15)),
                       gap=int(options.get("gap", 0)), half_life=half_life)
