"""AL1 à AL7 et AL10 : solutions connues sur des cas simples. Données inventées."""
from __future__ import annotations

from itertools import pairwise

import numpy as np
import pandas as pd
import pytest

from patrick.placements import clustered_alloc as cl
from patrick.placements import cvar_alloc as cv
from patrick.placements import factor_budget as fb
from patrick.placements import oos_judge as J
from patrick.placements import three_fund as kz
from patrick.placements import turnover_penalty as tp
from patrick.placements.composition_bands import bagged, composition_bands
from patrick.placements.convex import min_variance


def _blocks(sizes=(3, 2), rho=0.8, sd=0.04):
    n = sum(sizes)
    C = np.zeros((n, n))
    at = 0
    for s in sizes:
        C[at:at + s, at:at + s] = rho
        at += s
    np.fill_diagonal(C, 1.0)
    names = [f"f{i}" for i in range(n)]
    return pd.DataFrame(C * sd ** 2, index=names, columns=names)


def _panel(seed=0, months=120, n=5):
    rng = np.random.default_rng(seed)
    f = rng.normal(0, 0.02, months)
    data = {f"f{i}": 0.003 + 0.001 * i + f * (0.3 + 0.25 * i) + rng.normal(0, 0.01, months) for i in range(n)}
    return pd.DataFrame({**data, "cash": 0.001}, index=pd.date_range("2005-01-31", periods=months, freq="ME"))


def test_clusters_find_the_blocks():
    labels = cl.cluster_labels(_blocks((3, 3, 2)))
    assert len(set(labels)) == 3 and len(set(labels[:3])) == 1 and len(set(labels[3:6])) == 1


def test_nco_is_the_exact_minimum_variance_when_blocks_are_independent():
    C = _blocks()
    assert cl.nco_weights(C).to_numpy() == pytest.approx(min_variance(C.to_numpy()), abs=1e-6)


def test_nco_with_means_is_the_exact_tangent_when_blocks_are_independent():
    from patrick.placements.convex import tangent
    C = _blocks()
    m = pd.Series([0.05, 0.06, 0.055, 0.04, 0.045], index=C.index)
    assert cl.nco_weights(C, m).to_numpy() == pytest.approx(tangent(C.to_numpy(), m.to_numpy()), abs=1e-5)


def test_herc_gives_each_branch_the_same_risk():
    C = _blocks()
    w = cl.herc_weights(C).to_numpy()
    rc = w * (C.to_numpy() @ w)
    assert w.sum() == pytest.approx(1) and rc[:3].sum() == pytest.approx(rc[3:].sum()) and w[:3] == pytest.approx(w[0])


def test_factor_shares_add_up_and_the_budget_is_met_when_it_can_be():
    C = np.diag([0.04, 0.01, 0.0025])
    w, reached = fb.factor_budget_weights(C, np.full(3, 1 / 3))
    assert reached == pytest.approx([1 / 3] * 3, abs=1e-4) and w == pytest.approx(np.array([5, 10, 20]) / 35, abs=1e-3)
    A = np.cov(np.random.default_rng(0).normal(size=(50, 4)), rowvar=False)
    assert fb.factor_shares(np.full(4, 0.25), A).sum() == pytest.approx(1)


def test_the_number_of_factors_ignores_noise():
    rng = np.random.default_rng(1)
    X = rng.normal(size=(400, 10))
    assert fb.count_factors(np.cov(X, rowvar=False), 400) == 2                       # plancher : aucun facteur dans du bruit
    F = rng.normal(size=(400, 3))
    assert fb.count_factors(np.cov(X + 2 * F @ rng.normal(size=(3, 10)), rowvar=False), 400) == 3


def test_the_linear_program_reaches_the_smallest_cvar():
    X = np.random.default_rng(2).normal(0.004, [0.02, 0.04, 0.03], (100, 3))
    best = cv.cvar(X @ cv.min_cvar_weights(X))
    others = [cv.cvar(X @ w) for w in np.random.default_rng(3).dirichlet(np.ones(3), 500)]
    assert best <= min(others) + 1e-9
    assert cv.cvar(np.array([-0.3, -0.1, 0.0, 0.2]), 0.5) == pytest.approx(0.2)
    assert cv.cvar(np.array([-0.3, -0.1, 0.0, 0.2]), 0.375) == pytest.approx((0.3 + 0.05) / 1.5)


def test_the_wasserstein_ball_goes_from_the_plain_optimum_to_equal_weights():
    X = np.random.default_rng(4).normal(0.004, [0.01, 0.04, 0.03, 0.05], (100, 4))
    assert cv.min_cvar_weights(X, radius=5.0) == pytest.approx([0.25] * 4, abs=1e-6)
    top = [cv.min_cvar_weights(X, radius=r).max() for r in cv.RADII]
    assert all(b <= a + 1e-9 for a, b in pairwise(top)) and cv.choose_radius(X) in cv.RADII


def test_the_worst_case_formula_bounds_a_shifted_history():
    """Déplacer chaque mois de `r` au plus en norme L1 (distance de Wasserstein <= r) ne dépasse jamais CVaR + r/tail · plus gros poids."""
    rng = np.random.default_rng(5)
    X, r = rng.normal(0.004, 0.03, (60, 4)), 0.004
    w = cv.min_cvar_weights(X, radius=r)
    bound = cv.cvar(X @ w) + r / cv.TAIL * w.max()
    worst = X.copy()
    k = int(cv.TAIL * len(X))
    hit = np.argsort(X @ w)[:k]
    worst[hit, w.argmax()] -= r * len(X) / k                                            # tout le budget sur les pires mois : borne atteinte
    assert cv.cvar(worst @ w) == pytest.approx(bound)
    for _ in range(50):
        d = rng.normal(size=X.shape)
        assert cv.cvar((X + d / np.abs(d).sum(axis=1, keepdims=True) * r) @ w) <= bound + 1e-12


def test_bands_shrink_on_a_certain_choice_and_widen_on_a_coin_flip():
    rng = np.random.default_rng(6)
    idx = pd.date_range("2005-01-31", periods=120, freq="ME")
    sure = pd.DataFrame({"a": rng.normal(0, 0.002, 120), "b": rng.normal(0, 0.05, 120), "cash": 0.0}, index=idx)
    fn = lambda tr, cash, held: pd.Series(min_variance(tr.drop(columns=cash).cov().to_numpy()), index=tr.columns.drop(cash))
    got = composition_bands(sure, "cash", fn, draws=60)
    assert got.loc["a", "stable"] > 0.98 and got.loc["b", "stable"] < 0.02
    best = lambda tr, cash, held: pd.Series(1.0, index=[tr.drop(columns=cash).mean().idxmax()])          # parie sur le meilleur du passé
    flip = pd.DataFrame(rng.normal(0.005, 0.04, (120, 4)), columns=list("abcd"), index=idx).assign(cash=0.0)
    bands = composition_bands(flip, "cash", best, draws=100)
    assert bands["weight"].max() == 1 and bands["stable"].sum() < 0.5 and bands["mean"].sum() == pytest.approx(1)
    assert bagged(best, draws=20)(flip, "cash", None).sum() == pytest.approx(1)


def test_kan_zhou_leans_on_minimum_variance_when_the_means_are_equal():
    rng = np.random.default_rng(7)
    same = rng.normal(0.005, 0.04, (200, 120, 6))
    apart = same + np.array([0, 0, 0, 0.03, 0.03, 0.03])
    share = lambda X: np.median([kz.kan_zhou_weights(x)[1] for x in X])
    assert share(same) < 0.4 and share(apart) > 0.85
    # très long historique : plus d'erreur d'estimation, on retrouve le portefeuille tangent exact C⁻¹μ/γ
    long = rng.normal([0.005, 0.01], 0.05, (400_000, 2))
    assert kz.kan_zhou_weights(long)[0] == pytest.approx(np.array([0.005, 0.01]) / 0.05 ** 2 / 3, rel=0.06)
    with pytest.raises(ValueError):
        kz.kan_zhou_weights(same[0, :9])


def test_the_adjusted_slope_removes_the_bias_of_the_sample_value():
    rng = np.random.default_rng(11)
    mu = np.array([0.0, 0.0, 0.02, 0.03])
    true = float(((mu - mu.mean()) ** 2).sum() / 0.04 ** 2)
    raw = []
    for _ in range(400):
        X = rng.normal(mu, 0.04, (120, 4))
        C, m = np.cov(X, rowvar=False, bias=True), X.mean(axis=0)
        g = np.linalg.solve(C, np.ones(4))
        d = m - g @ m / g.sum()
        raw.append(float(d @ np.linalg.solve(C, d)))
    fixed = np.mean([kz.adjusted_slope(v, 4, 120) for v in raw])
    assert abs(fixed - true) < 0.02 * true < np.mean(raw) - true


def test_kan_zhou_beats_the_plain_plug_in_when_means_are_noisy():
    """Utilité espérée connue (paramètres vrais) : la combinaison perd moins que le tangent estimé."""
    rng = np.random.default_rng(8)
    mu, sd = np.linspace(0.003, 0.007, 8), 0.045
    utility = lambda w: w @ mu - 1.5 * sd ** 2 * w @ w
    ours, plain = [], []
    for _ in range(60):
        X = rng.normal(mu, sd, (120, 8))
        ours.append(utility(kz.kan_zhou_weights(X)[0]))
        plain.append(utility(np.linalg.solve(np.cov(X, rowvar=False), X.mean(axis=0)) / 3))
    assert np.mean(ours) > np.mean(plain)


def test_the_l1_penalty_creates_a_no_trade_zone():
    C = np.diag([0.04, 0.04])
    held = np.array([0.55, 0.45])
    # gradient de l'écart : γ·0,04·(0,55 - 0,45) = 0,02 ; pas d'échange tant que 2λ >= 0,02
    assert tp.penalised_weights(C, held, 0.0101) == pytest.approx(held, abs=1e-6)
    assert tp.penalised_weights(C, held, 0.0) == pytest.approx([0.5, 0.5], abs=1e-5)
    assert tp.penalised_weights(C, held, 0.005) == pytest.approx([0.525, 0.475], abs=1e-5)


def test_the_penalty_is_chosen_on_the_past_and_lowers_turnover():
    R = _panel(9, 300)
    full, picks = tp.tuned(R, "cash", window=60)
    cut, _ = tp.tuned(R.iloc[:200], "cash", window=60)
    assert all(np.allclose(full[t], cut[t]) for t in cut if t + 12 <= 200) and set(picks.values()) <= set(tp.GRID)
    plain = J.schedule(R, lambda tr, c, h: pd.Series(tp.penalised_weights(tr.drop(columns=c).cov().to_numpy() * 12, None, 0), index=tr.columns.drop(c)), "cash", 60)
    assert J.simulate(R, full, "cash", 60).turnover < J.simulate(R, plain, "cash", 60).turnover


@pytest.mark.parametrize("fn", [cl.nco, cl.nco_sharpe, cl.herc, fb.factor_budget, cv.min_cvar, cv.robust_cvar, kz.three_fund])
def test_every_method_returns_positive_weights_that_sum_to_one(fn):
    w = fn(_panel(10), "cash", None)
    assert (w >= -1e-12).all() and w.sum() == pytest.approx(1)
