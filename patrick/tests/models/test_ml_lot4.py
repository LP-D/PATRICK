"""Modèles ML1 à ML25 du lot 4 (26/12/2026) : signal retrouvé sur données simulées, graine reproductible, probabilités valides."""
from __future__ import annotations

import numpy as np
import pytest
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score

from patrick.models import ml_labels, ml_linear, ml_panel, ml_trees


def _data(n=900, seed=0, kind="linear"):
    rng = np.random.default_rng(seed)
    X = rng.normal(size=(n, 6))
    signal = {"linear": X[:, 0] - 0.5 * X[:, 1], "curved": 1.5 * (np.abs(X[:, 0]) - 0.8)}[kind]
    r = signal + rng.normal(scale=0.7, size=n)
    return X, r, np.digitize(r, [np.quantile(r[r < 0], 0.5), 0.0, np.quantile(r[r > 0], 0.5)])


def _auc(model, X, up):
    proba = model.predict_proba(X)
    assert np.allclose(proba.sum(axis=1), 1.0) and proba.min() >= 0
    return roc_auc_score(up, proba[:, proba.shape[1] // 2:].sum(axis=1))


@pytest.mark.parametrize("factory", [
    lambda: ml_trees.build_extra_trees(n_estimators=60), lambda: ml_trees.HonestForest(n_estimators=60, block=20),
    lambda: ml_trees.build_dart(n_estimators=60), lambda: ml_trees.build_linear_tree(n_estimators=40),
    lambda: ml_trees.FocalBoosting(n_estimators=60)], ids=["ML1", "ML2", "ML3", "ML4", "ML12"])
def test_four_class_trees_find_the_signal_and_repeat(factory):
    X, r, y = _data()
    a, b = (factory().fit(X[:600], y[:600]) for _ in range(2))
    assert _auc(a, X[600:], r[600:] > 0) > 0.78
    assert np.array_equal(a.predict_proba(X[600:]), b.predict_proba(X[600:]))
    assert a.fit(X[:600], y[:600], sample_weight=np.ones(600)).predict(X[600:]).shape == (300,)


@pytest.mark.parametrize(("factory", "kind", "floor"), [
    (lambda: ml_linear.NystromSVM(C=1.0), "curved", 0.75), (lambda: ml_linear.RandomFeatureRidge(1500, window=600, gamma=1.0), "curved", 0.75),
    (lambda: ml_linear.DynamicLogit(), "linear", 0.78), (lambda: ml_linear.DynamicModelAveraging(), "linear", 0.70),
    (lambda: ml_linear.HorseshoeLogit(), "linear", 0.78), (lambda: ml_linear.GroupDROLogit(), "linear", 0.78),
    (lambda: ml_linear.InvariantLogit(), "linear", 0.78), (lambda: ml_linear.WindowLogit(windows=(200,)), "linear", 0.78),
    (lambda: ml_panel.MultiHorizonNet(alpha=0.01), "linear", 0.78)],
    ids=["ML6", "ML7", "ML9", "ML10", "ML11", "ML20", "ML21", "ML25", "ML18"])
def test_direction_models_find_the_signal_and_repeat(factory, kind, floor):
    X, r, _ = _data(kind=kind)
    up = (r > 0).astype(int)
    a, b = (factory().fit(X[:600], up[:600]) for _ in range(2))
    assert _auc(a, X[600:], up[600:]) > floor
    assert np.array_equal(a.predict_proba(X[600:]), b.predict_proba(X[600:]))
    assert set(a.fit(X[:600], up[:600], sample_weight=np.ones(600)).predict(X[600:])) <= {0, 1}


def test_ml2_leaf_values_ignore_the_half_that_chose_the_splits():
    rng = np.random.default_rng(1)
    X, y = rng.normal(size=(800, 5)), rng.integers(0, 2, 800)                 # aucun signal
    p = ml_trees.HonestForest(n_estimators=40, max_depth=8, block=10).fit(X, y).predict_proba(X)[:, 1]
    greedy = ml_trees.build_extra_trees(n_estimators=40, max_depth=8, max_features=None).fit(X, y).predict_proba(X)[:, 1]
    assert np.std(p) < np.std(greedy)


def test_ml5_recovers_a_mean_and_a_spread_that_both_move():
    rng = np.random.default_rng(3)
    X = rng.uniform(-1, 1, size=(3000, 3))
    mu, sd = X[:, 0], np.exp(0.7 * X[:, 1])
    y = mu + sd * rng.normal(size=3000)
    model = ml_trees.NaturalBoosting(n_estimators=250, learning_rate=0.05).fit(X[:2000], y[:2000])
    got_mu, got_sd = model.predict_dist(X[2000:])
    assert np.corrcoef(got_mu, mu[2000:])[0, 1] > 0.85 and np.corrcoef(got_sd, sd[2000:])[0, 1] > 0.85
    assert np.mean(np.abs(y[2000:] - got_mu) < 1.96 * got_sd) == pytest.approx(0.95, abs=0.03)       # couverture
    p = model.probability_up(X[2000:])
    assert p.min() >= 0 and p.max() <= 1


def test_ml7_the_dual_and_primal_ridge_solutions_agree():
    X, r, _ = _data(400)
    up = (r > 0).astype(int)
    model = ml_linear.RandomFeatureRidge(500, window=400)
    model._fit_score(X, up, np.ones(400))
    F = model._map(X) - model.mean_
    direct = np.linalg.solve(F.T @ F + np.eye(500), F.T @ (2.0 * up - 1 - model.offset_))
    assert np.allclose(model.coef_, direct)


def test_ml8_finds_the_repeated_shape_and_spaces_its_neighbours():
    rng = np.random.default_rng(4)
    grid = np.linspace(0, 1, 30)
    kind = rng.integers(0, 2, 600)
    paths = np.where(kind[:, None] == 1, grid, 1 - grid) * rng.uniform(0.5, 3, (600, 1)) + rng.normal(scale=0.05, size=(600, 30))
    up = (rng.random(600) < np.where(kind == 1, 0.8, 0.2)).astype(int)
    model = ml_linear.TrajectoryNeighbours(k=20, spacing=2).fit(paths[:500], up[:500])
    assert roc_auc_score(kind[500:], model.predict_proba(paths[500:])[:, 1]) > 0.95
    assert np.diff(np.sort(model.neighbours(paths[550]))).min() > 2


def test_ml9_tracks_a_coefficient_that_flips_and_never_reads_a_label_early():
    rng = np.random.default_rng(5)
    X = rng.normal(size=(3000, 2))
    beta = np.where(np.arange(3000) < 1500, 1.5, -1.5)
    up = (rng.random(3000) < ml_linear.sigmoid(beta * X[:, 0])).astype(int)
    model = ml_linear.DynamicLogit(forgetting=0.99)
    p = model.walk(X, up, delay=5)
    fixed = LogisticRegression().fit(X[:2000], up[:2000]).predict_proba(X[2000:])[:, 1]
    assert roc_auc_score(up[2000:], p[2000:]) > 0.75 > roc_auc_score(up[2000:], fixed)
    changed = up.copy()
    changed[1000:] = 1 - changed[1000:]
    assert np.array_equal(ml_linear.DynamicLogit(forgetting=0.99).walk(X, changed, delay=5)[:1005], p[:1005])


def test_ml10_puts_its_weight_on_the_group_that_predicts():
    X, r, _ = _data(1200)
    model = ml_linear.DynamicModelAveraging(((0, 1), (2, 3), (4, 5))).fit(X, (r > 0).astype(int))
    assert model.weights_.argmax() == 1 and model.weights_[1] > 0.9            # 0 : la fréquence seule
    assert ml_linear.DynamicModelAveraging().walk(X[:50], (r[:50] > 0).astype(int), 5).shape == (50,)


def test_ml11_shrinks_noise_and_leaves_the_real_effects():
    rng = np.random.default_rng(6)
    X = rng.normal(size=(1500, 30))
    up = (rng.random(1500) < ml_linear.sigmoid(1.2 * X[:, 0] - 0.8 * X[:, 1])).astype(int)
    coef = ml_linear.HorseshoeLogit().fit(X, up).coef_
    plain = LogisticRegression(C=1e6).fit(X, up).coef_[0]
    assert coef[0] == pytest.approx(1.2, abs=0.2) and coef[1] == pytest.approx(-0.8, abs=0.2)
    assert np.abs(coef[2:]).mean() < 0.4 * np.abs(plain[2:]).mean()


def test_ml12_the_focal_gradient_matches_the_loss_and_gamma_zero_is_cross_entropy():
    rng = np.random.default_rng(7)
    raw, codes = rng.normal(size=(20, 4)), rng.integers(0, 4, 20)

    def loss(gamma, scores):
        p = ml_trees.softmax(scores)[np.arange(20), codes]
        return -((1 - p) ** gamma) * np.log(p)
    for gamma in (0.0, 2.0):
        grad = ml_trees.FocalBoosting(gamma=gamma).gradient(raw, codes)[0]
        for k in range(4):
            step = np.zeros((20, 4))
            step[:, k] = 1e-5
            assert np.allclose(grad[:, k], (loss(gamma, raw + step) - loss(gamma, raw - step)) / 2e-5, atol=1e-6)


def test_ml13_shares_a_label_only_near_a_threshold():
    soft = ml_labels.smooth_labels(np.array([-5.0, -1.0, 0.0, 1.0, 5.0]), -1.0, 1.0, 0.05)
    assert np.allclose(soft.sum(axis=1), 1.0)
    assert np.allclose(soft[0], [1, 0, 0, 0], atol=1e-6) and np.allclose(soft[4], [0, 0, 0, 1], atol=1e-6)
    assert np.allclose(soft[2], [0, 0.5, 0.5, 0], atol=1e-6) and np.allclose(soft[1], [0.5, 0.5, 0, 0], atol=1e-6)
    X, r, _ = _data()
    model = ml_labels.fit_soft(lambda: LogisticRegression(max_iter=500), X, ml_labels.smooth_labels(r, -0.7, 0.7, 0.2))
    assert _auc(model, X, r > 0) > 0.8


def test_ml14_weights_are_bounded_and_grow_with_the_move():
    z = np.random.default_rng(8).standard_t(3, 2000)
    w = ml_labels.magnitude_weights(z)
    assert w.mean() == pytest.approx(1.0) and w.max() / w.min() == pytest.approx(16.0)
    assert (np.diff(w[np.argsort(np.abs(z))]) >= -1e-12).all()


def test_ml15_drops_the_smallest_moves_only():
    z = np.random.default_rng(9).normal(size=1000)
    keep = ml_labels.clear_moves(z, 0.3)
    assert keep.mean() == pytest.approx(0.7, abs=0.01) and np.abs(z[~keep]).max() <= np.abs(z[keep]).min()


def test_ml16_ranks_the_assets_of_a_date():
    rng = np.random.default_rng(10)
    dates = np.repeat(np.arange(300), 8)
    X = rng.normal(size=(2400, 4))
    z = X[:, 0] + rng.normal(scale=0.5, size=2400) + np.repeat(rng.normal(scale=5, size=300), 8)     # choc commun : sans effet sur l'ordre
    shuffle = rng.permutation(1600)
    model = ml_panel.DateRanker().fit(X[:1600][shuffle], z[:1600][shuffle], dates[:1600][shuffle])
    score = model.predict(X[1600:]).reshape(100, 8)
    ic = [np.corrcoef(s, t)[0, 1] for s, t in zip(score, z[1600:].reshape(100, 8), strict=True)]
    assert np.mean(ic) > 0.7


def test_ml17_gradient_is_exact_and_costs_reduce_trading():
    rng = np.random.default_rng(11)
    X = rng.normal(size=(1500, 3))
    r = 0.3 * X[:, 0] + rng.normal(size=1500)
    A, theta = np.column_stack([np.ones(1500), X]), rng.normal(size=4) * 0.3
    model = ml_linear.SharpeLinear(cost=0.1)
    _, grad = model.objective(theta, A, r)
    numeric = [(model.objective(theta + s, A, r)[0] - model.objective(theta - s, A, r)[0]) / 2e-5 for s in np.eye(4) * 1e-5]
    assert np.allclose(grad, numeric, atol=1e-6)
    slow = np.zeros(4000)                                                      # signal lent et signal rapide de même force
    for t in range(1, 4000):
        slow[t] = 0.98 * slow[t - 1] + 0.2 * rng.normal()
    X = np.column_stack([slow / slow.std(), rng.normal(size=4000)])
    r = 0.3 * X.sum(axis=1) + rng.normal(size=4000)
    free, dear = (ml_linear.SharpeLinear(cost=c, l2=0.001).fit(X, r).theta_ for c in (0.0, 0.3))
    assert free[2] / free[1] == pytest.approx(1.0, abs=0.35) and dear[2] / dear[1] < 0.7 * free[2] / free[1]


def test_ml18_the_shared_layer_reads_the_other_horizons():
    X, r, _ = _data()
    up = (r > 0).astype(int)
    net = ml_panel.MultiHorizonNet(main=1, alpha=0.01).fit(X[:600], np.column_stack([1 - up, up, up])[:600])
    assert roc_auc_score(up[600:], net.predict_proba(X[600:])[:, 1]) > 0.78


def test_ml19_starts_from_the_class_and_needs_the_same_labels():
    X, _, y = _data(3000)
    source = ml_trees.build_dart(boosting_type="gbdt", n_estimators=80).fit(X[:2500], y[:2500])
    few = ml_panel.TransferBoosting(source, n_estimators=10).fit(X[2500:2600], y[2500:2600])
    alone = ml_trees.build_dart(boosting_type="gbdt").fit(X[2500:2600], y[2500:2600])
    assert _auc(few, X[2600:], y[2600:] >= 2) > _auc(alone, X[2600:], y[2600:] >= 2)
    with pytest.raises(ValueError, match="mêmes étiquettes"):
        ml_panel.TransferBoosting(source).fit(X[:50], np.zeros(50, dtype=int))


def test_ml20_improves_the_worst_group():
    rng = np.random.default_rng(12)
    X, g = rng.normal(size=(3000, 2)), (np.arange(3000) % 10 == 0).astype(int)          # groupe 1 : 10 % des lignes, effet inverse
    up = (rng.random(3000) < ml_linear.sigmoid(np.where(g == 1, -1.0, 1.0) * X[:, 0] + 0.5 * X[:, 1])).astype(int)

    def worst(p):
        loss = -np.log(np.where(up == 1, p, 1 - p))
        return max(loss[g == 0].mean(), loss[g == 1].mean())
    robust = ml_linear.GroupDROLogit().fit(X, up, groups=g)
    assert worst(robust.predict_proba(X)[:, 1]) < worst(LogisticRegression().fit(X, up).predict_proba(X)[:, 1]) - 0.05
    assert robust.group_weights_[1] > 0.3


def test_ml21_drops_the_variable_whose_effect_changes_sign():
    rng = np.random.default_rng(13)
    X = rng.normal(size=(4000, 2))
    flip = np.where(np.arange(4000) < 2000, 1.0, -1.0)
    up = (rng.random(4000) < ml_linear.sigmoid(X[:, 0] + flip * X[:, 1])).astype(int)
    assert ml_linear.InvariantLogit().fit(X, up).kept_.tolist() == [0]


def test_ml22_flags_the_labels_that_were_flipped():
    rng = np.random.default_rng(14)
    X = rng.normal(size=(1500, 3))
    clean = (X[:, 0] > 0).astype(int)
    flipped = rng.random(1500) < 0.1
    y = np.where(flipped, 1 - clean, clean)
    proba = ml_labels.out_of_fold(LogisticRegression, X, y, gap=5)
    keep = ml_labels.confident_mask(proba, y)
    assert (~keep)[flipped].mean() > 0.5 and (~keep)[~flipped].mean() < 0.05      # près de la frontière, rien ne les distingue


def test_ml23_mixes_only_close_rows():
    X = np.arange(500, dtype=float)[:, None]
    y = (np.arange(500) // 100) % 4
    mixed, soft = ml_labels.temporal_mixup(X, y, 4, reach=10, seed=1)
    assert mixed.shape == (1000, 1) and np.allclose(soft.sum(axis=1), 1.0)
    assert np.abs(mixed[500:, 0] - X[:, 0]).max() <= 10 and np.array_equal(soft[:500].argmax(axis=1), y)
    assert np.array_equal(ml_labels.temporal_mixup(X, y, 4, reach=10, seed=1)[0], mixed)


def test_ml24_the_small_tree_reads_like_a_rule():
    X, _, _ = _data(2000)
    teacher = ml_linear.sigmoid(3 * (X[:, 2] > 0.5) - 1.0)
    tree = ml_trees.DistilledTree().fit(X, teacher)
    assert tree.fidelity_ > 0.99 and "v2" in tree.rules([f"v{i}" for i in range(6)])


def test_ml25_forgets_the_history_before_a_break_and_keeps_it_all_without_one():
    rng = np.random.default_rng(15)
    X = rng.normal(size=(3000, 2))
    beta = np.where(np.arange(3000) < 1800, -1.5, 1.5)
    broken = (rng.random(3000) < ml_linear.sigmoid(beta * X[:, 0])).astype(int)
    assert ml_linear.WindowLogit(gap=5).fit(X, broken).window_ == 500
    stable = (rng.random(3000) < ml_linear.sigmoid(1.5 * X[:, 0])).astype(int)
    assert ml_linear.WindowLogit(gap=5).fit(X, stable).window_ >= 1250
