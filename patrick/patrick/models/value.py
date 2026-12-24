"""Objectif « valeur exacte » (2026-11-24) : prédire le rendement de la cible à l'horizon, pas sa classe.

Intégré au pipeline comme une variante du modèle, pas comme un moteur à part : `ValueModel` est un régresseur (arbres ou réseau) qui
expose aussi `predict_proba` sur les 4 classes habituelles. Ces probabilités viennent de la distribution de ses ERREURS HORS ÉCHANTILLON
(prévision conforme par découpage) : on ajuste d'abord le régresseur sur le début de l'entraînement, on mesure ses erreurs sur la fin
(après un trou de `gap` lignes : le recouvrement des labels à horizon h), puis on le réajuste sur tout l'entraînement. Pour une ligne,
P(classe k) = part des erreurs e telles que « rendement prédit + e » tombe dans l'intervalle de la classe k (bornes q25 / 0 / q75 de son
régime, `features/target.py`). Tout l'aval (prédictions, baselines, Diebold-Mariano, duels de champions, signaux live) lit donc ces
modèles comme les autres, et leurs mesures de direction (AUC, Brier) restent comparables -- en plus de leurs mesures propres :

- `IC` : corrélation de rang (Spearman) entre rendement prédit et réalisé -- le critère de classement par défaut ;
- `R2_oos` : 1 − Σ(r − r̂)² / Σ r², la part de l'erreur quadratique gagnée sur la prévision « rendement nul » (> 0 : bat la marche
  aléatoire ; Campbell et Thompson, 2008) ;
- `MAE`, `RMSE` (en points de rendement) et `Hit_sign` (part des signes justes, lignes nulles exclues).

Mesures ajoutées le 2026-11-27 (ADR 0032), pour lire un modèle de valeur comme on lit un modèle de direction (panneau à quatre mesures,
`validation/metric_panel.py::VALUE_PANEL`) :
- `Cov80` : part des rendements réalisés tombés dans l'intervalle de prévision à 80 % (prévision + quantiles 10 % / 90 % des erreurs hors
  échantillon). C'est la fiabilité de l'incertitude du modèle, l'équivalent du Brier : les probabilités de classe que lisent les fonds viennent
  de ces mêmes erreurs. 0,80 = juste ; en dessous, le modèle se croit plus précis qu'il n'est ;
- `MAE_skill` : 1 − MAE / MAE de « rendement nul ». Même lecture que le R² hors échantillon, sur l'erreur absolue (les régresseurs sont ajustés
  avec une perte de Huber : un seul jour extrême ne doit pas décider) ;
- `MZ_slope` : pente de la régression du réalisé sur le prévu (Mincer et Zarnowitz, 1969). 1 = amplitudes justes ; entre 0 et 1 = prévisions
  trop amples (à rétrécir) ; au plus 0 = aucune information sur l'amplitude ;
- `Gain_sign` : rendement moyen capté en suivant le signe de la prévision (acheter si r̂ > 0, vendre sinon), avant frais, en rendement sur
  l'horizon : ce qu'un fonds gagnerait par position, à comparer à ses frais d'aller-retour.

Le rééchantillonnage (SMOTE...) et l'empilement n'existent pas pour cet objectif (`RunConfig._check_value_task`) ; la sélection de
variables et la découverte d'interactions restent celles du run (sur les classes de direction) : documenté comme une simplification.
"""
from __future__ import annotations

import numpy as np
from sklearn.base import BaseEstimator

from patrick.core.lazy import lazy_module
from patrick.models import additive, registry
from patrick.models import calibration as calibration_lib
from patrick.models.fit_options import apply_options, native

_scipy_stats = lazy_module("scipy.stats")      # A48 (200 idées) : chargé au premier calcul, pas au démarrage

CLASSES = np.array([0, 1, 2, 3])
RESIDUAL_FRAC = 0.25          # part de l'entraînement (la fin) qui mesure les erreurs hors échantillon
MAX_RESIDUALS = 2000          # au-delà, les plus récentes (mémoire n x m de `predict_proba`)
PSEUDO_COUNT = 0.5            # lissage : aucune classe à probabilité exactement nulle (log-loss, Brier)
VALUE_METRICS = ("IC", "R2_oos", "MAE", "RMSE", "Hit_sign", "Cov80", "MAE_skill", "MZ_slope", "Gain_sign")
INTERVAL_COVERAGE = 0.80      # intervalle de prévision dont `Cov80` mesure la couverture réelle

_DROP_FOR_REGRESSION = ("sampler", "gap", "class_weight", "auto_class_weights", "eval_metric", "objective", "loss_function", "stack", "cost_weight")


def get_regressor(algo: str, seed: int = 42, **overrides):
    """Régresseur de l'algorithme `algo`, mêmes hyperparamètres par défaut que le classifieur du même nom (`models/registry.py`)."""
    deep = overrides.pop("deep", None)
    overrides = {k: v for k, v in overrides.items() if k not in _DROP_FOR_REGRESSION}
    options = overrides.pop("options", None) or {}
    if algo in registry.DL_ALGOS:
        from patrick.models.deep import build_deep_regressor
        gap = {"val_gap": int(options["gap"])} if options.get("deep_purged_validation") else {}
        return build_deep_regressor(algo, seed=seed, **{**registry._DEEP_ACTIVE, **(deep or {}), **gap, **overrides})
    if options:
        from patrick.models.monotone import constraint_params
        options = {k: v for k, v in options.items() if k != "cost_loss"}              # QT37 : une perte de classes
        params = {**constraint_params(algo, options.get("monotone")), **registry._with_model_params(algo, options, overrides)}
        return apply_options(algo, _plain_regressor(algo, seed, params), options)
    return _plain_regressor(algo, seed, overrides)


def _plain_regressor(algo: str, seed: int, overrides: dict):
    n_jobs = registry.MODEL_N_JOBS
    if algo == "XGBoost":
        from xgboost import XGBRegressor
        params = {"n_estimators": 200, "max_depth": 4, "learning_rate": 0.05, "subsample": 0.8, "colsample_bytree": 0.8,
                  "min_child_weight": 3, "objective": "reg:pseudohubererror", "random_state": seed, "n_jobs": n_jobs, "verbosity": 0}
        params.update(overrides)
        return XGBRegressor(**params)
    if algo == "LightGBM":
        from lightgbm import LGBMRegressor
        params = {"n_estimators": 200, "max_depth": 5, "learning_rate": 0.05, "num_leaves": 31, "min_child_samples": 10,
                  "subsample": 0.8, "objective": "huber", "random_state": seed, "verbose": -1, "n_jobs": n_jobs}
        params.update(overrides)
        return LGBMRegressor(**params)
    if algo == "RandomForest":
        from sklearn.ensemble import RandomForestRegressor
        params = {"n_estimators": 200, "max_depth": 6, "min_samples_leaf": 5, "random_state": seed, "n_jobs": n_jobs}
        params.update(overrides)
        return RandomForestRegressor(**params)
    if algo == "GradientBoosting":
        from sklearn.ensemble import GradientBoostingRegressor
        params = {"n_estimators": 200, "learning_rate": 0.05, "max_depth": 4, "min_samples_leaf": 10, "subsample": 0.8,
                  "loss": "huber", "random_state": seed}
        params.update(overrides)
        return GradientBoostingRegressor(**params)
    if algo == "CatBoost":
        from catboost import CatBoostRegressor
        params = {"iterations": 200, "depth": 6, "learning_rate": 0.05, "loss_function": "RMSE", "random_state": seed,
                  "verbose": False, "allow_writing_files": False, "thread_count": n_jobs}
        params.update(overrides)
        return CatBoostRegressor(**params)
    if algo == "LogisticRegression":
        # I1 : version « valeur exacte » de la référence linéaire, régression à filet élastique (même C, même l1_ratio).
        from sklearn.linear_model import ElasticNet
        c = float(overrides.get("C", 1.0))
        return ElasticNet(alpha=1.0 / max(c, 1e-12) / 100.0, l1_ratio=float(overrides.get("l1_ratio", 0.5)), max_iter=5000,
                          random_state=seed)
    if algo == "OrdinalLogit":
        # I2 : en « valeur exacte » il n'y a plus de classes à ordonner : régression ridge (même C).
        from sklearn.linear_model import Ridge
        return Ridge(alpha=1.0 / max(float(overrides.get("C", 1.0)), 1e-12), random_state=seed)
    if algo in (additive.ADDITIVE_ALGO, additive.GP_ALGO):              # QT34, QT35
        return additive.build(algo, seed=seed, regressor=True, **overrides)
    raise ValueError(f"Algorithme sans version « valeur exacte » : '{algo}'")


def _fit(model, X, r, sample_weight):
    if sample_weight is not None and len(sample_weight) == len(X):
        try:
            return model.fit(X, r, sample_weight=sample_weight)
        except TypeError:
            pass
    return model.fit(X, r)


# I27 (200 idées, 2026-12-11) : quantiles conditionnels au lieu d'une loi d'erreurs commune à toutes les lignes. 19 quantiles de 5 % à
# 95 % ; la fonction de répartition d'une ligne est interpolée entre eux, bornée à 2,5 % / 97,5 % au-delà des extrêmes.
QUANTILE_TAUS = tuple(round(0.05 * k, 2) for k in range(1, 20))
QUANTILE_ALGOS = ("LightGBM",)
MIN_QUANTILE_ROWS = 200


def get_quantile_regressor(algo: str, tau: float, seed: int = 42, **overrides):
    """Régresseur du quantile `tau` (LightGBM, perte « pinball »), mêmes hyperparamètres que le régresseur du même nom."""
    if algo not in QUANTILE_ALGOS:
        raise ValueError(f"pas de régression quantile pour '{algo}' ({QUANTILE_ALGOS})")
    # options de temps retirées (la perte de la sonde n'est pas celle du quantile) ; `subsample_freq`, paramètre du modèle, reste
    kept = {k: v for k, v in (overrides.pop("options", None) or {}).items() if k == "lgbm_subsample_freq"}
    model = get_regressor(algo, seed=seed, **overrides, **({"options": kept} if kept else {}))
    model.set_params(objective="quantile", alpha=float(tau))
    return model


def quantile_class_proba(quantiles: np.ndarray, lo, hi, sign_first: bool = False) -> np.ndarray:
    """Probabilités (n, 4) des classes d'après les quantiles conditionnels de chaque ligne (mêmes règles que `class_proba`)."""
    q = np.asarray(quantiles, dtype=float)
    n = len(q)
    taus = np.asarray(QUANTILE_TAUS)
    lo = np.broadcast_to(np.asarray(lo, dtype=float), (n,))
    hi = np.broadcast_to(np.asarray(hi, dtype=float), (n,))
    left, right = taus[0] / 2, 1 - taus[0] / 2

    def cdf(x: np.ndarray) -> np.ndarray:
        return np.array([np.interp(x[i], q[i], taus, left=left, right=right) for i in range(n)])

    f_lo, f_0, f_hi = cdf(lo), cdf(np.zeros(n)), cdf(hi)
    if sign_first:
        down_strong = np.minimum(f_lo, f_0)
        up_weak = np.maximum(f_hi - f_0, 0)
        probs = np.stack([down_strong, f_0 - down_strong, up_weak, 1 - f_0 - up_weak], axis=1)
    else:
        top_0 = np.maximum(f_0, f_lo)
        top = np.maximum(f_hi, top_0)
        probs = np.stack([f_lo, np.maximum(f_0 - f_lo, 0), np.maximum(f_hi - top_0, 0), 1 - top], axis=1)
    probs = np.clip(probs, 0.0, None) + 1e-3
    return probs / probs.sum(axis=1, keepdims=True)


def class_proba(r_hat: np.ndarray, residuals: np.ndarray, lo, hi, sign_first: bool = False) -> np.ndarray:
    """Probabilités (n, 4) des classes DOWN_FORT / DOWN_FAIBLE / UP_FAIBLE / UP_FORT d'un rendement prédit `r_hat`, d'après la
    distribution des erreurs `residuals` ; `lo` / `hi` : bornes q25 / q75 de chaque ligne (scalaires ou tableaux de longueur n)."""
    r_hat = np.asarray(r_hat, dtype=float).ravel()
    res = np.sort(np.asarray(residuals, dtype=float).ravel())
    lo = np.broadcast_to(np.asarray(lo, dtype=float), r_hat.shape)
    hi = np.broadcast_to(np.asarray(hi, dtype=float), r_hat.shape)
    m = len(res)
    if m == 0:
        out = np.zeros((len(r_hat), 4))
        out[np.arange(len(r_hat)), np.searchsorted([0.0, 0.0, 0.0], r_hat)] = 1.0
        return out

    def below(x):                                    # nombre d'erreurs e avec r_hat + e < x
        return np.searchsorted(res, x - r_hat, side="left").astype(float)

    c_lo, c_0, c_hi = below(lo), below(np.zeros_like(r_hat)), below(hi)
    # Mêmes règles que `features/target.py::classify_return`. `sign_first` (run neuf) : le signe donne la direction, les bornes la force.
    # Sinon la règle d'avant le 2026-12-06, cas dégénérés compris (q25 > 0 ou q75 < 0). Chaque erreur dans une seule classe.
    if sign_first:
        down_strong = np.minimum(c_lo, c_0)
        up_weak = np.maximum(c_hi - c_0, 0)
        counts = np.stack([down_strong, c_0 - down_strong, up_weak, m - c_0 - up_weak], axis=1)
    else:
        top_0 = np.maximum(c_0, c_lo)
        top = np.maximum(c_hi, top_0)
        counts = np.stack([c_lo, np.maximum(c_0 - c_lo, 0), np.maximum(c_hi - top_0, 0), m - top], axis=1)
    counts = counts + PSEUDO_COUNT
    return counts / counts.sum(axis=1, keepdims=True)


class ValueModel(BaseEstimator):
    """Régresseur du rendement à l'horizon + distribution de ses erreurs hors échantillon (voir le module)."""

    is_value_model = True

    def __init__(self, algo: str = "LightGBM", seed: int = 42, params: dict | None = None, sign_first: bool = False,
                 distribution: str = "residuals"):
        self.algo = algo
        self.seed = seed
        self.params = params
        self.sign_first = sign_first
        self.distribution = distribution

    # Les réseaux à fenêtre lisent des lignes consécutives : le suivi live et le pipeline le savent par ces deux attributs.
    @property
    def needs_history(self) -> bool:
        return bool(getattr(getattr(self, "model_", None), "needs_history", False))

    @property
    def window(self) -> int:
        return int(getattr(getattr(self, "model_", None), "window", 1))

    def fit(self, X, y=None, r=None, sample_weight=None, gap: int = 0):
        """`y` : classes de direction (non utilisées, mais gardées pour l'interface) ; `r` : rendements à l'horizon (obligatoire)."""
        if r is None:
            raise ValueError("ValueModel.fit exige les rendements à l'horizon (r)")
        X = np.asarray(X, dtype=float)
        r = np.asarray(r, dtype=float).ravel()
        params = dict(self.params or {})
        split = calibration_lib.calibration_split(len(X), frac=RESIDUAL_FRAC, gap=gap)
        if split is not None:
            probe = get_regressor(self.algo, seed=self.seed, **params)
            sw = None if sample_weight is None else np.asarray(sample_weight)[:split.fit_end]
            _fit(probe, X[:split.fit_end], r[:split.fit_end], sw)
            residuals = r[split.cal_start:] - np.asarray(probe.predict(X[split.cal_start:])).ravel()
            self.residuals_in_sample_ = False
        self.model_ = get_regressor(self.algo, seed=self.seed, **params)
        self.model_ = native(_fit(self.model_, X, r, sample_weight))
        if split is None:                      # entraînement trop court pour un découpage : erreurs en échantillon (optimistes), signalé
            residuals = r - np.asarray(self.model_.predict(X)).ravel()
            self.residuals_in_sample_ = True
        residuals = residuals[np.isfinite(residuals)]
        self.residuals_ = residuals[-MAX_RESIDUALS:].astype(np.float64)
        self.classes_ = CLASSES
        self.quantile_models_ = None
        if getattr(self, "distribution", "residuals") == "quantile" and self.algo in QUANTILE_ALGOS and len(X) >= MIN_QUANTILE_ROWS:
            self.quantile_models_ = [_fit(get_quantile_regressor(self.algo, tau, seed=self.seed, **params), X, r, sample_weight)
                                     for tau in QUANTILE_TAUS]
        q = np.nanquantile(r, [0.25, 0.75]) if len(r) else np.array([0.0, 0.0])
        self.bounds_ = (float(min(q[0], 0.0)), float(max(q[1], 0.0)))   # bornes de repli quand l'appelant n'en donne pas
        self.n_features_in_ = X.shape[1]
        return self

    def predict_value(self, X, context: str = "train") -> np.ndarray:
        if self.needs_history:
            return np.asarray(self.model_.predict(X, context=context), dtype=float).ravel()
        return np.asarray(self.model_.predict(X), dtype=float).ravel()

    def predict_quantiles(self, X) -> np.ndarray | None:
        """(n, len(QUANTILE_TAUS)) quantiles conditionnels du rendement (triés : jamais croisés), None hors mode « quantile »."""
        models = getattr(self, "quantile_models_", None)
        if not models:
            return None
        return np.sort(np.column_stack([np.asarray(m.predict(X), dtype=float).ravel() for m in models]), axis=1)

    def predict_proba(self, X, bounds=None, context: str = "train") -> np.ndarray:
        lo, hi = bounds if bounds is not None else self.bounds_
        quantiles = self.predict_quantiles(X)
        if quantiles is not None:
            return quantile_class_proba(quantiles, lo, hi, getattr(self, "sign_first", False))
        return class_proba(self.predict_value(X, context=context), self.residuals_, lo, hi, getattr(self, "sign_first", False))

    def predict(self, X, bounds=None, context: str = "train") -> np.ndarray:
        return CLASSES[np.argmax(self.predict_proba(X, bounds=bounds, context=context), axis=1)]

    def interval(self, X, coverage: float = 0.8, context: str = "train") -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """`(prévision, borne basse, borne haute)` de l'intervalle de prévision à `coverage` (quantiles des erreurs hors échantillon)."""
        r_hat = self.predict_value(X, context=context)
        a = (1 - coverage) / 2
        quantiles = self.predict_quantiles(X)
        if quantiles is not None:                    # I27 : bornes propres à chaque ligne
            taus = np.asarray(QUANTILE_TAUS)
            low = np.array([np.interp(a, taus, row) for row in quantiles])
            high = np.array([np.interp(1 - a, taus, row) for row in quantiles])
            return r_hat, low, high
        lo, hi = np.quantile(self.residuals_, [a, 1 - a]) if len(self.residuals_) else (0.0, 0.0)
        return r_hat, r_hat + lo, r_hat + hi


MIN_CRPS_HISTORY = 100


def holdout_crps(r_true, r_hat, residuals, r_train) -> dict:
    """QT15 au contrôle final : `CRPS` de la prévision (rendement prévu + erreurs hors échantillon du modèle ajusté AVANT ce contrôle) et
    `CRPS_ref`, celui de la loi des rendements d'entraînement (« climatologie »). Le modèle exporté ne peut pas servir ici : il est refait sur
    tout l'historique, contrôle compris. Plus bas = mieux ; `{}` quand trop peu de lignes."""
    from patrick.validation.metrics import crps_sample

    r_true, r_hat = np.asarray(r_true, dtype=float).ravel(), np.asarray(r_hat, dtype=float).ravel()
    ok = np.isfinite(r_true) & np.isfinite(r_hat)
    res = np.asarray(residuals, dtype=float)
    history = np.asarray(r_train, dtype=float).ravel()
    history = history[np.isfinite(history)][-MAX_RESIDUALS:]
    if not ok.any() or len(res) < 10 or len(history) < MIN_CRPS_HISTORY:
        return {}
    return {"CRPS": float(np.mean(crps_sample(r_true[ok], r_hat[ok], res))),
            "CRPS_ref": float(np.mean(crps_sample(r_true[ok], np.zeros(int(ok.sum())), history)))}


def value_metrics(r_true, r_hat, residuals=None) -> dict:
    """Mesures propres à la valeur exacte (voir le module) ; `None` quand elles ne se calculent pas (trop peu de lignes, constantes).
    `residuals` : erreurs hors échantillon du modèle (`ValueModel.residuals_`), qui bornent son intervalle de prévision ; sans elles,
    `Cov80` reste absente."""
    r_true = np.asarray(r_true, dtype=float).ravel()
    r_hat = np.asarray(r_hat, dtype=float).ravel()
    ok = np.isfinite(r_true) & np.isfinite(r_hat)
    r_true, r_hat = r_true[ok], r_hat[ok]
    out = {k: None for k in VALUE_METRICS}
    if len(r_true) < 3:
        return out
    err = r_true - r_hat
    out["MAE"] = float(np.mean(np.abs(err)))
    out["RMSE"] = float(np.sqrt(np.mean(err ** 2)))
    denom = float(np.sum(r_true ** 2))
    out["R2_oos"] = float(1 - np.sum(err ** 2) / denom) if denom > 0 else None
    mae_zero = float(np.mean(np.abs(r_true)))
    out["MAE_skill"] = float(1 - out["MAE"] / mae_zero) if mae_zero > 0 else None
    if np.std(r_hat) > 0 and np.std(r_true) > 0:
        ic = _scipy_stats.spearmanr(r_hat, r_true).statistic
        out["IC"] = float(ic) if np.isfinite(ic) else None
        out["MZ_slope"] = float(np.cov(r_hat, r_true, ddof=0)[0, 1] / np.var(r_hat))
    nz = (r_true != 0) & (r_hat != 0)
    out["Hit_sign"] = float(np.mean(np.sign(r_true[nz]) == np.sign(r_hat[nz]))) if nz.any() else None
    out["Gain_sign"] = float(np.mean(np.sign(r_hat) * r_true))
    res = np.asarray(residuals if residuals is not None else [], dtype=float).ravel()
    res = res[np.isfinite(res)]
    if len(res) >= 10:
        a = (1 - INTERVAL_COVERAGE) / 2
        lo, hi = np.quantile(res, [a, 1 - a])
        out["Cov80"] = float(np.mean((err >= lo) & (err <= hi)))
    return out
