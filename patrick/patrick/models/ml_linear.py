"""Lot 4 du 26/12/2026, modèles linéaires ou à base fixe, sur la direction (0 / 1) : ML6 Nyström, ML7 caractéristiques aléatoires, ML8 plus
proches trajectoires, ML9 coefficients variables, ML10 moyenne dynamique, ML11 horseshoe, ML17 perte de Sharpe, ML20 group DRO, ML21 invariance,
ML25 longueur d'historique. Mesures : `docs/research/quant-4-modeles-2026-12-26.md`.

`gap` est l'horizon des étiquettes : lignes laissées de côté entre l'ajustement et la fin d'échantillon qui sert à calibrer ou à choisir."""
from __future__ import annotations

import numpy as np
from sklearn.base import BaseEstimator, ClassifierMixin
from sklearn.kernel_approximation import Nystroem
from sklearn.linear_model import LogisticRegression
from sklearn.svm import LinearSVC


def sigmoid(v):
    return 1.0 / (1.0 + np.exp(-np.clip(v, -35, 35)))


def purged_tail(n: int, gap: int, share: float = 0.2) -> tuple[np.ndarray, np.ndarray]:
    """(lignes d'ajustement, lignes de fin), séparées de `gap` lignes."""
    cut = int(n * (1 - share))
    return np.arange(max(cut - gap, 1)), np.arange(cut, n)


def _weights(sample_weight, n: int) -> np.ndarray:
    return np.ones(n) if sample_weight is None else np.asarray(sample_weight, dtype=float)


class _Direction(ClassifierMixin, BaseEstimator):
    """Classes 0 / 1 ; les modèles ci-dessous n'écrivent que `_p(X)`."""

    def _p(self, X: np.ndarray) -> np.ndarray:
        raise NotImplementedError

    def predict_proba(self, X) -> np.ndarray:
        p = np.asarray(self._p(np.asarray(X, dtype=float)), dtype=float)
        return np.column_stack([1 - p, p])

    def predict(self, X) -> np.ndarray:
        return (self.predict_proba(X)[:, 1] > 0.5).astype(int)


class _Platt(_Direction):
    """Modèle à score : ajusté sur le début, échelle de Platt sur la fin purgée, puis réajusté sur tout."""

    gap: int

    def _fit_score(self, X: np.ndarray, y: np.ndarray, w: np.ndarray) -> None:
        raise NotImplementedError

    def _score(self, X: np.ndarray) -> np.ndarray:
        raise NotImplementedError

    def fit(self, X, y, sample_weight=None):
        X, y = np.asarray(X, dtype=float), np.asarray(y).astype(int)
        w = _weights(sample_weight, len(y))
        self.classes_, self.n_features_in_ = np.array([0, 1]), X.shape[1]
        head, tail = purged_tail(len(y), self.gap)
        self.platt_ = None
        if len(np.unique(y[head])) == 2 and len(np.unique(y[tail])) == 2:
            self._fit_score(X[head], y[head], w[head])
            self.platt_ = LogisticRegression(C=1.0).fit(self._score(X[tail])[:, None], y[tail], sample_weight=w[tail])
        self.rate_ = float(np.average(y, weights=w))
        self._fit_score(X, y, w)
        return self

    def _p(self, X):
        return np.full(len(X), self.rate_) if self.platt_ is None else self.platt_.predict_proba(self._score(X)[:, None])[:, 1]


class NystromSVM(_Platt):
    """ML6 : machine à vecteurs de support à noyau gaussien, approché par `n_components` points (Williams et Seeger, 2001)."""

    def __init__(self, n_components: int = 200, C: float = 0.01, gap: int = 0, random_state: int = 42):
        self.n_components, self.C, self.gap, self.random_state = n_components, C, gap, random_state

    def _fit_score(self, X, y, w):
        self.map_ = Nystroem(gamma=0.5 / X.shape[1], n_components=min(self.n_components, len(X)), random_state=self.random_state).fit(X)
        self.svm_ = LinearSVC(C=self.C, random_state=self.random_state).fit(self.map_.transform(X), y, sample_weight=w)

    def _score(self, X):
        return self.svm_.decision_function(self.map_.transform(X))


class RandomFeatureRidge(_Platt):
    """ML7 : `n_features` cosinus et sinus de combinaisons au hasard des variables, puis régression ridge, sur les `window` dernières lignes
    (Kelly, Malamud et Zhou, 2024). La complexité est `n_features / window` ; au-delà de 1, le modèle a plus de coefficients que de lignes."""

    def __init__(self, n_features: int = 4000, window: int = 1000, ridge: float = 1.0, gamma: float = 0.5, gap: int = 0, random_state: int = 42):
        self.n_features, self.window, self.ridge = n_features, window, ridge
        self.gamma, self.gap, self.random_state = gamma, gap, random_state

    def _map(self, X):
        z = X @ self.directions_
        return np.hstack([np.cos(z), np.sin(z)]) / np.sqrt(self.directions_.shape[1])

    def _fit_score(self, X, y, w):
        X, y, w = X[-self.window:], y[-self.window:], w[-self.window:]
        rng = np.random.default_rng(self.random_state)
        self.directions_ = rng.normal(size=(X.shape[1], self.n_features // 2)) * self.gamma / np.sqrt(X.shape[1])
        F, target = self._map(X), 2.0 * y - 1
        self.mean_, self.offset_ = np.average(F, axis=0, weights=w), np.average(target, weights=w)
        root = np.sqrt(w / w.mean())[:, None]
        A, b = (F - self.mean_) * root, (target - self.offset_) * root[:, 0]
        if A.shape[1] <= A.shape[0]:
            self.coef_ = np.linalg.solve(A.T @ A + self.ridge * np.eye(A.shape[1]), A.T @ b)
        else:                                                  # forme duale : même solution, système de la taille des lignes
            self.coef_ = A.T @ np.linalg.solve(A @ A.T + self.ridge * np.eye(A.shape[0]), b)

    def _score(self, X):
        return self.offset_ + (self._map(X) - self.mean_) @ self.coef_


class TrajectoryNeighbours(_Direction):
    """ML8 : fréquence des hausses après les `k` trajectoires passées les plus proches. Chaque ligne de `X` est une suite de log-cours, ramenée
    à moyenne nulle et écart-type 1 ; deux voisins retenus sont à plus de `spacing` lignes l'un de l'autre, sinon le même épisode compterait
    des dizaines de fois. La fréquence est tirée vers la moyenne (`prior` observations)."""

    def __init__(self, k: int = 50, spacing: int = 20, prior: float = 25.0):
        self.k, self.spacing, self.prior = k, spacing, prior

    @staticmethod
    def _shape(X):
        centred = X - X.mean(axis=1, keepdims=True)
        sd = centred.std(axis=1, keepdims=True)
        return centred / np.where(sd > 1e-12, sd, 1.0)

    def fit(self, X, y, sample_weight=None):
        self.paths_, self.y_ = self._shape(np.asarray(X, dtype=float)), np.asarray(y, dtype=float)
        self.w_ = _weights(sample_weight, len(self.y_))
        self.rate_ = float(np.average(self.y_, weights=self.w_))
        self.classes_, self.n_features_in_ = np.array([0, 1]), self.paths_.shape[1]
        return self

    def neighbours(self, x: np.ndarray) -> np.ndarray:
        """Lignes d'entraînement retenues pour une trajectoire, de la plus proche à la plus lointaine."""
        order = np.argsort(-(self.paths_ @ self._shape(x[None])[0]), kind="stable")
        blocked, kept = np.zeros(len(order), dtype=bool), []
        for i in order:
            if not blocked[i]:
                kept.append(i)
                blocked[max(0, i - self.spacing): i + self.spacing + 1] = True
                if len(kept) == self.k:
                    break
        return np.array(kept)

    def _p(self, X):
        out = np.empty(len(X))
        for i, x in enumerate(X):
            rows = self.neighbours(x)
            out[i] = (self.w_[rows] @ self.y_[rows] + self.prior * self.rate_) / (self.w_[rows].sum() + self.prior)
        return out


class DynamicLogit(_Direction):
    """ML9 : logistique dont les coefficients dérivent, filtre à oubli (McCormick et al., 2012). Chaque ligne passée compte `forgetting` fois
    moins que la suivante. `weight` : poids d'une ligne (1 / horizon quand les étiquettes se recouvrent).

    `walk(X, y, delay)` : une prévision par ligne, chaque étiquette n'étant lue que `delay` lignes plus tard, comme en réel."""

    def __init__(self, forgetting: float = 0.999, prior_var: float = 0.1, weight: float = 1.0):
        self.forgetting, self.prior_var, self.weight = forgetting, prior_var, weight

    def _start(self, d: int) -> None:
        self.coef_ = np.zeros(d + 1)
        self.cov_ = np.eye(d + 1) * self.prior_var
        self.cap_ = float(np.trace(self.cov_)) * 10

    def _update(self, row: np.ndarray, y: float, w: float) -> None:
        cov = self.cov_ / self.forgetting
        if np.trace(cov) > self.cap_:                          # directions sans information : la variance ne grandit pas sans fin
            cov = self.cov_
        p = sigmoid(row @ self.coef_)
        curve = max(p * (1 - p), 1e-4) * w
        gain = cov @ row
        self.cov_ = cov - np.outer(gain, gain) * (curve / (1 + curve * (row @ gain)))
        self.coef_ = self.coef_ + self.cov_ @ row * (w * (y - p))

    @staticmethod
    def _design(X):
        return np.column_stack([np.ones(len(X)), np.asarray(X, dtype=float)])

    def fit(self, X, y, sample_weight=None):
        rows, y = self._design(X), np.asarray(y, dtype=float)
        w = _weights(sample_weight, len(y)) * self.weight
        self._start(rows.shape[1] - 1)
        for row, target, own in zip(rows, y, w, strict=True):
            self._update(row, target, own)
        self.classes_, self.n_features_in_ = np.array([0, 1]), rows.shape[1] - 1
        return self

    def _p(self, X):
        rows = self._design(X)
        spread = np.einsum("ij,jk,ik->i", rows, self.cov_, rows)
        return sigmoid(rows @ self.coef_ / np.sqrt(1 + np.pi * spread / 8))        # incertitude des coefficients (MacKay, 1992)

    def walk(self, X, y, delay: int) -> np.ndarray:
        X, rows, y = np.asarray(X, dtype=float), self._design(X), np.asarray(y, dtype=float)
        out = np.empty(len(y))
        self._start(X.shape[1])
        for t in range(len(y)):
            if t >= delay:
                self._update(rows[t - delay], y[t - delay], self.weight)
            out[t] = self._p(X[t:t + 1])[0]
        return out


class DynamicModelAveraging(_Direction):
    """ML10 : une petite logistique à coefficients variables par groupe de variables, moyennées avec des poids qui suivent leurs prévisions
    récentes (Raftery et al., 2010). `groups` : colonnes de chaque groupe ; `averaging` : oubli des poids."""

    def __init__(self, groups: tuple[tuple[int, ...], ...] = (), forgetting: float = 0.999, averaging: float = 0.99, weight: float = 1.0):
        self.groups, self.forgetting, self.averaging, self.weight = groups, forgetting, averaging, weight

    def _probas(self, X) -> np.ndarray:
        return np.array([m.predict_proba(X[:, list(g)])[:, 1] for m, g in zip(self.models_, self.groups_, strict=True)])

    def _learn(self, x: np.ndarray, y: float, w: float) -> None:
        p = np.clip(self._probas(x[None])[:, 0], 1e-6, 1 - 1e-6)
        log_w = self.averaging * np.log(self.weights_) + w * np.log(p if y > 0.5 else 1 - p)
        self.weights_ = np.maximum(np.exp(log_w - log_w.max()), 1e-6)
        self.weights_ /= self.weights_.sum()
        for m, g in zip(self.models_, self.groups_, strict=True):
            m._update(np.r_[1.0, x[list(g)]], y, w)

    def _start(self, d: int) -> None:
        self.groups_ = [(), *(tuple(g) for g in (self.groups or [(j,) for j in range(d)]))]        # () : la fréquence seule
        self.models_ = [DynamicLogit(self.forgetting, weight=self.weight) for _ in self.groups_]
        for m, g in zip(self.models_, self.groups_, strict=True):
            m._start(len(g))
        self.weights_ = np.full(len(self.groups_), 1 / len(self.groups_))

    def fit(self, X, y, sample_weight=None):
        X, y = np.asarray(X, dtype=float), np.asarray(y, dtype=float)
        self._start(X.shape[1])
        for x, target, w in zip(X, y, _weights(sample_weight, len(y)) * self.weight, strict=True):
            self._learn(x, target, w)
        self.classes_, self.n_features_in_ = np.array([0, 1]), X.shape[1]
        return self

    def _p(self, X):
        return self.weights_ @ self._probas(X)

    def walk(self, X, y, delay: int) -> np.ndarray:
        X, y, out = np.asarray(X, dtype=float), np.asarray(y, dtype=float), np.empty(len(y))
        self._start(X.shape[1])
        for t in range(len(y)):
            if t >= delay:
                self._learn(X[t - delay], y[t - delay], self.weight)
            out[t] = self._p(X[t:t + 1])[0]
        return out


class HorseshoeLogit(_Direction):
    """ML11 : logistique bayésienne à a priori horseshoe (Carvalho et al., 2010) : la plupart des coefficients tirés vers zéro, les grands laissés
    presque intacts. Approximation variationnelle : borne de Jaakkola et Jordan (2000) pour la logistique, lois inverse-gamma emboîtées pour
    les échelles (Wand et al., 2011). `weight` : poids d'une ligne (1 / horizon quand les étiquettes se recouvrent)."""

    def __init__(self, weight: float = 1.0, max_iter: int = 200, tol: float = 1e-5):
        self.weight, self.max_iter, self.tol = weight, max_iter, tol

    def fit(self, X, y, sample_weight=None):
        X, y = np.asarray(X, dtype=float), np.asarray(y, dtype=float)
        n, d = X.shape
        A, w = np.column_stack([np.ones(n), X]), _weights(sample_weight, n) * self.weight
        local, overall = np.ones(d), 1.0                       # espérances de 1/lambda² et 1/tau²
        pull = A.T @ (w * (y - 0.5))
        coef, cov, xi = np.zeros(d + 1), np.eye(d + 1), np.ones(n)
        for _ in range(self.max_iter):
            omega = w * np.tanh(xi / 2) / (2 * np.maximum(xi, 1e-9))
            cov = np.linalg.inv((A * omega[:, None]).T @ A + np.diag(np.r_[1e-4, local * overall]))
            new = cov @ pull
            second = new[1:] ** 2 + np.diag(cov)[1:]
            xi = np.sqrt(np.maximum(np.einsum("ij,jk,ik->i", A, cov, A) + (A @ new) ** 2, 1e-12))
            for _ in range(5):
                local = 1.0 / (1.0 / (1.0 + local) + 0.5 * overall * second)
                overall = 0.5 * (d + 1) / (1.0 / (1.0 + overall) + 0.5 * float(local @ second))
            moved = float(np.abs(new - coef).max())
            coef = new
            if moved < self.tol:
                break
        self.intercept_, self.coef_, self.cov_ = float(coef[0]), coef[1:], cov
        self.classes_, self.n_features_in_ = np.array([0, 1]), d
        return self

    def _p(self, X):
        A = np.column_stack([np.ones(len(X)), X])
        spread = np.einsum("ij,jk,ik->i", A, self.cov_, A)
        return sigmoid((self.intercept_ + X @ self.coef_) / np.sqrt(1 + np.pi * spread / 8))


class SharpeLinear(_Direction):
    """ML17 : position `tanh(a + b.x)` qui maximise directement le Sharpe après frais (Moody et Saffell, 2001). `fit(X, r)` reçoit le rendement
    de la séance SUIVANTE, pas une classe ; les lignes doivent être dans l'ordre. P(hausse) affichée : (1 + position) / 2, une échelle de
    position et non une probabilité calibrée. Le Sharpe ne dépend pas de l'échelle des positions : sans le terme qui ramène leur carré moyen
    à `size`, la pénalité les réduirait à presque rien."""

    def __init__(self, cost: float = 0.05, l2: float = 0.01, size: float = 0.25, max_iter: int = 200):
        self.cost, self.l2, self.size, self.max_iter = cost, l2, size, max_iter

    def objective(self, theta, A, r, smooth: float = 1e-3) -> tuple[float, np.ndarray]:
        """(- Sharpe par séance + pénalité, gradient exact) ; la valeur absolue des échanges est lissée."""
        pos = np.tanh(A @ theta)
        move = np.diff(pos, prepend=pos[0])
        traded = np.sqrt(move ** 2 + smooth ** 2)
        pnl = pos * r - self.cost * (traded - smooth)
        m, s = pnl.mean(), pnl.std() + 1e-9
        d_pnl = (1 / s - m * (pnl - m) / s ** 3) / len(r)
        d_move = -self.cost * d_pnl * move / traded
        d_pos = d_pnl * r + d_move - np.r_[d_move[1:], 0.0]
        d_pos[0] -= d_move[0]                                  # la première séance n'échange rien
        slopes, excess = np.r_[0.0, theta[1:]], float(np.mean(pos ** 2)) - self.size
        d_pos -= 4 * excess * pos / len(r)
        return float(-m / s + self.l2 * slopes @ slopes + excess ** 2), -(A.T @ (d_pos * (1 - pos ** 2))) + 2 * self.l2 * slopes

    def fit(self, X, y, sample_weight=None):
        from scipy.optimize import minimize
        X, r = np.asarray(X, dtype=float), np.asarray(y, dtype=float)
        if sample_weight is not None:
            r = r * _weights(sample_weight, len(r))
        A = np.column_stack([np.ones(len(X)), X])
        start = np.r_[0.5 * np.sign(r.mean()), np.zeros(X.shape[1])]
        self.theta_ = minimize(self.objective, start, args=(A, r), jac=True, method="L-BFGS-B", options={"maxiter": self.max_iter}).x
        self.classes_, self.n_features_in_ = np.array([0, 1]), X.shape[1]
        return self

    def position(self, X) -> np.ndarray:
        X = np.asarray(X, dtype=float)
        return np.tanh(self.theta_[0] + X @ self.theta_[1:])

    def _p(self, X):
        return 0.5 * (1 + self.position(X))


class GroupDROLogit(_Direction):
    """ML20 : logistique qui minimise la perte du PIRE groupe (Sagawa et al., 2020). `fit(X, y, groups=...)` : régime de chaque ligne. Les poids des
    groupes montent avec leur perte (`step`), puis la logistique est réajustée ; `group_weights_` : moyenne des poids sur les tours."""

    def __init__(self, C: float = 1.0, step: float = 5.0, rounds: int = 30):
        self.C, self.step, self.rounds = C, step, rounds

    def fit(self, X, y, sample_weight=None, groups=None):
        X, y = np.asarray(X, dtype=float), np.asarray(y).astype(int)
        w = _weights(sample_weight, len(y))
        names, g = np.unique(np.zeros(len(y)) if groups is None else np.asarray(groups), return_inverse=True)
        share = np.bincount(g, weights=w) / w.sum()
        q, total = np.full(len(names), 1 / len(names)), np.zeros(len(names))
        for _ in range(self.rounds):
            total += q
            model = LogisticRegression(C=self.C, max_iter=200).fit(X, y, sample_weight=w * (q / share)[g])
            loss = -np.log(np.clip(model.predict_proba(X)[np.arange(len(y)), y], 1e-9, None))
            q = q * np.exp(self.step * np.bincount(g, weights=w * loss) / np.bincount(g, weights=w))
            q /= q.sum()
        self.groups_, self.group_weights_ = names, total / self.rounds
        self.model_ = LogisticRegression(C=self.C, max_iter=500).fit(X, y, sample_weight=w * (self.group_weights_ / share)[g])
        self.classes_, self.n_features_in_ = np.array([0, 1]), X.shape[1]
        return self

    def _p(self, X):
        return self.model_.predict_proba(X)[:, 1]


class InvariantLogit(_Direction):
    """ML21 : l'entraînement est coupé en `n_eras` époques consécutives ; seules restent les variables dont l'effet SEUL (corrélation avec la
    direction) garde le même signe dans toutes (idée de Peters et al., 2016, réduite au signe). Aucune : P(hausse) constante."""

    def __init__(self, n_eras: int = 4, C: float = 1.0):
        self.n_eras, self.C = n_eras, C

    def fit(self, X, y, sample_weight=None):
        X, y = np.asarray(X, dtype=float), np.asarray(y).astype(int)
        w = _weights(sample_weight, len(y))
        signs = np.array([np.sign((X[e] - X[e].mean(axis=0)).T @ (y[e] - y[e].mean())) for e in np.array_split(np.arange(len(y)), self.n_eras)])
        self.kept_ = np.flatnonzero((signs == signs[0]).all(axis=0) & (signs[0] != 0))
        self.rate_ = float(np.average(y, weights=w))
        self.model_ = LogisticRegression(C=self.C, max_iter=500).fit(X[:, self.kept_], y, sample_weight=w) if len(self.kept_) else None
        self.classes_, self.n_features_in_ = np.array([0, 1]), X.shape[1]
        return self

    def _p(self, X):
        return np.full(len(X), self.rate_) if self.model_ is None else self.model_.predict_proba(X[:, self.kept_])[:, 1]


class WindowLogit(_Direction):
    """ML25 : logistique ajustée sur la longueur d'historique qui prévoit le mieux la fin de l'entraînement (Pesaran et Timmermann, 2007,
    validation croisée de la fenêtre). `window_` : lignes gardées ; tout l'historique reste candidat et gagne les égalités."""

    def __init__(self, windows: tuple[int, ...] = (500, 750, 1250, 2000), C: float = 1.0, gap: int = 0, share: float = 0.2):
        self.windows, self.C, self.gap, self.share = windows, C, gap, share

    def fit(self, X, y, sample_weight=None):
        X, y = np.asarray(X, dtype=float), np.asarray(y).astype(int)
        w = _weights(sample_weight, len(y))
        head, tail = purged_tail(len(y), self.gap, self.share)
        self.losses_ = {}
        for size in (len(y), *(s for s in self.windows if s < len(head))):
            rows = head[-size:]
            if len(np.unique(y[rows])) < 2:
                continue
            p = LogisticRegression(C=self.C, max_iter=500).fit(X[rows], y[rows], sample_weight=w[rows]).predict_proba(X[tail])
            self.losses_[size] = float(np.average(-np.log(np.clip(p[np.arange(len(tail)), y[tail]], 1e-9, None)), weights=w[tail]))
        self.window_ = min(self.losses_, key=lambda s: (self.losses_[s], -s)) if self.losses_ else len(y)
        if len(np.unique(y[-self.window_:])) < 2:
            self.window_ = len(y)
        self.model_ = LogisticRegression(C=self.C, max_iter=500).fit(X[-self.window_:], y[-self.window_:], sample_weight=w[-self.window_:])
        self.classes_, self.n_features_in_ = np.array([0, 1]), X.shape[1]
        return self

    def _p(self, X):
        return self.model_.predict_proba(X)[:, 1]
