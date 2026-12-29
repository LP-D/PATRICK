"""Boucles compilées (`patrick.core.compiled`) : chacune contre le calcul d'origine, recopié ici, puis sans numba."""
import math

import numpy as np
import pandas as pd
import pytest

from patrick.core import compiled
from patrick.econometrics import (
    breaks,
    garch_m,
    multivariate,
    online_breaks,
    spillovers,
    threshold_coint,
)
from patrick.features import particle_fast, spike, triple_barrier
from patrick.placements import scenarios
from patrick.strategylab import backtest, robustness
from patrick.tracking import dcc

needs_numba = pytest.mark.skipif(not compiled.available(), reason="numba absent")


def _returns(n, seed=0):
    return np.random.default_rng(seed).standard_t(5, n) * 0.01


# ------------------------------------------------------------------ l'utilitaire
def test_a_loop_compiles_at_the_first_call_only():
    @compiled.loop
    def total(a):
        out = 0.0
        for v in a:
            out += v
        return out

    assert total._kernel is None
    assert total(np.arange(4.0)) == 6.0
    assert (total._kernel is not total._python) == compiled.available()


def test_a_loop_numba_refuses_runs_in_python(caplog):
    @compiled.loop
    def odd(a):
        return {str(v): v for v in a.tolist()}.get("1.0", object)

    assert odd(np.array([1.0])) == 1.0
    assert odd._kernel is odd._python and "non compilée" in caplog.text


def test_a_real_error_still_comes_out():
    @compiled.loop
    def broken(a):
        raise ValueError("vraie erreur")

    with pytest.raises(ValueError, match="vraie erreur"):
        broken(np.zeros(1))


def test_without_numba_the_loops_run_in_python(monkeypatch):
    monkeypatch.setattr(compiled, "available", lambda: False)
    loop = compiled.loop(scenarios._garch_variance.__wrapped__)
    eps = _returns(50)
    np.testing.assert_array_equal(loop(eps, 1e-4, 1e-6, 0.05, 0.9), scenarios._garch_variance(eps, 1e-4, 1e-6, 0.05, 0.9))
    assert loop._kernel is loop._python


# ------------------------------------------------------------------ identiques au bit près
@needs_numba
@pytest.mark.parametrize("particles, cut", [(200, None), (200, 400), (9, None), (256, 300)])
def test_the_particle_filter_equals_the_original(particles, cut):
    assert particle_fast.INSTALLED, "spike.particle_filter_vol a changé : revérifier la version rapide"
    prices = pd.Series(np.exp(np.cumsum(_returns(700, 3))))
    prices.iloc[[5, 300]] = np.nan
    pd.testing.assert_series_equal(spike.particle_filter_vol(prices, particles, 7, cut), particle_fast._reference(prices, particles, 7, cut),
                                   check_exact=True)


def test_the_particle_filter_falls_back_to_the_original(monkeypatch):
    prices = pd.Series(np.exp(np.cumsum(_returns(120))))
    expected = particle_fast._reference(prices)
    monkeypatch.setattr(particle_fast, "_kernels", lambda: None)
    pd.testing.assert_series_equal(particle_fast.particle_filter_vol(prices), expected, check_exact=True)
    pd.testing.assert_series_equal(particle_fast.particle_filter_vol(prices.iloc[:20]), particle_fast._reference(prices.iloc[:20]))


def _risk_reference(sel, close, stop, tp, trail, max_days):
    """`apply_risk` d'avant, séance par séance sur tous les instruments."""
    T, K = sel.shape
    final, reason = sel.copy(), np.zeros((T, K), dtype=np.int8)
    pos, entry, extreme = np.zeros(K, dtype=np.int8), np.full(K, np.nan), np.full(K, np.nan)
    days, blocked = np.zeros(K), np.zeros(K, dtype=bool)
    for t in range(T):
        want, px = sel[t], close[t]
        blocked &= want != 0
        target = np.where(blocked, 0, want).astype(np.int8)
        if stop or tp or trail or max_days:
            same = (pos != 0) & (target == pos)
            ret = np.where(same, (px / entry - 1) * pos, 0.0)
            extreme = np.where(same, np.where(pos > 0, np.fmax(extreme, px), np.fmin(extreme, px)), extreme)
            days = np.where(same, days + 1, days)
            hit = np.zeros(K, dtype=np.int8)
            if stop:
                hit = np.where(same & (hit == 0) & (ret <= -stop), backtest.R_STOP, hit)
            if tp:
                hit = np.where(same & (hit == 0) & (ret >= tp), backtest.R_TP, hit)
            if trail:
                fall = np.where(pos > 0, px / extreme - 1, extreme / px - 1)
                hit = np.where(same & (hit == 0) & (fall <= -trail), backtest.R_TRAIL, hit)
            if max_days:
                hit = np.where(same & (hit == 0) & (days >= max_days), backtest.R_DAYS, hit)
            cut = hit > 0
            target = np.where(cut, 0, target).astype(np.int8)
            blocked |= cut
            reason[t] = np.where(cut, hit, reason[t])
        new = (target != 0) & (target != pos)
        entry = np.where(new, px, np.where(target == 0, np.nan, entry))
        extreme = np.where(new, px, np.where(target == 0, np.nan, extreme))
        days = np.where(new | (target == 0), 0, days)
        reason[t] = np.where((pos != 0) & (target != pos) & (reason[t] == 0), backtest.R_SIGNAL, reason[t])
        pos = target
        final[t] = target
    return final, reason


@pytest.mark.filterwarnings("ignore::RuntimeWarning")
@pytest.mark.parametrize("risk", [{}, {"stop_loss": 0.03}, {"take_profit": 0.03}, {"trailing": 0.02}, {"max_days": 12},
                                  {"stop_loss": 0.04, "take_profit": 0.05, "trailing": 0.03, "max_days": 12}])
def test_risk_exits_equal_the_original(risk):
    rng = np.random.default_rng(5)
    sel = np.repeat(rng.integers(-1, 2, (120, 12)), 8, axis=0).astype(np.int8)
    close = np.exp(np.cumsum(rng.normal(0, 0.012, sel.shape), axis=0))
    close[rng.random(sel.shape) < 0.03] = np.nan
    final, reason = backtest.apply_risk(sel, close, risk)
    expected = _risk_reference(sel, close, *(risk.get(k) for k in ("stop_loss", "take_profit", "trailing", "max_days")))
    np.testing.assert_array_equal(final, expected[0])
    np.testing.assert_array_equal(reason, expected[1])
    assert final.dtype == reason.dtype == np.int8
    assert len(np.unique(reason)) == 2 + len(risk)             # chaque règle a vraiment joué


@pytest.mark.parametrize("pt, sl, vertical", [(1.0, 1.0, "sign"), (2.0, 0.0, "zero"), (0.0, 1.5, "sign")])
def test_barriers_equal_the_original(pt, sl, vertical):
    horizon = 10
    close = pd.Series(np.exp(np.cumsum(_returns(400, 2))), index=pd.bdate_range("2020-01-01", periods=400))
    vol = triple_barrier.daily_volatility(close, 20)
    rows = []
    for i in range(len(close) - horizon):
        s = vol.iloc[i]
        if not np.isfinite(s) or s < 1e-6:
            continue
        path = close.to_numpy()[i + 1:i + horizon + 1] / close.iloc[i] - 1.0
        up = [k for k in range(horizon) if pt and path[k] >= pt * s]
        down = [k for k in range(horizon) if sl and path[k] <= -sl * s]
        k = min(up[:1] + down[:1] + [horizon - 1])
        barrier, label = ("upper", 1) if k in up else ("lower", -1) if k in down else ("vertical", int(np.sign(path[-1])) if vertical == "sign" else 0)
        rows.append((close.index[i], label, path[k], close.index[i + 1 + k], barrier, s, k + 1))
    expected = pd.DataFrame(rows, columns=["t0", "label", "ret", "t1", "barrier", "vol", "bars"]).set_index("t0")
    got = triple_barrier.triple_barrier_labels(close, horizon, pt=pt, sl=sl, vertical_label=vertical)
    pd.testing.assert_frame_equal(got, expected, check_exact=True, check_freq=False)
    assert triple_barrier.triple_barrier_labels(close.iloc[:5], horizon).empty


def test_break_dates_equal_the_original():
    y = np.concatenate([_returns(60, 1), _returns(50, 2) + 0.02, _returns(70, 3)])
    n, h, m_max = len(y), 15, 3
    cum, cum2 = np.concatenate([[0.0], np.cumsum(y)]), np.concatenate([[0.0], np.cumsum(y ** 2)])
    best, arg = np.full((m_max + 1, n + 1), np.inf), np.zeros((m_max + 1, n + 1), dtype=int)
    for j in range(h, n + 1):
        best[0, j] = cum2[j] - cum[j] ** 2 / j
    got_best, got_arg = best.copy(), arg.copy()
    for m in range(1, m_max + 1):
        for j in range((m + 1) * h, n + 1):
            i = np.arange(m * h, j - h + 1)
            total = best[m - 1, i] + (cum2[j] - cum2[i] - (cum[j] - cum[i]) ** 2 / (j - i))
            best[m, j], arg[m, j] = total.min(), i[np.argmin(total)]
    breaks._split_costs(cum, cum2, got_best, got_arg, h)
    np.testing.assert_array_equal(got_best, best)
    np.testing.assert_array_equal(got_arg, arg)


def test_simulated_paths_equal_the_original():
    start, coef, shocks = np.array([0.1, 0.3, -0.2]), np.array([-0.1, 0.2, 0.05]), _returns(80)
    level, past, expected = start[-1], [start[2] - start[1], start[1] - start[0]], start.tolist()
    for u in shocks:
        step = coef[0] * level + (coef[1] * past[0] + coef[2] * past[1]) + u
        level += step
        past = [step, past[0]]
        expected.append(level)
    np.testing.assert_array_equal(threshold_coint._linear_path(start, coef, shocks), expected)
    assert len(threshold_coint._linear_path(start[:1], coef[:1], shocks)) == 81      # aucun retard

    by, bx, uy, ux = np.array([0.01, 0.4, -0.1]), np.array([0.02, 0.1, 0.3, -0.2, 0.1]), _returns(60, 1), _returns(60, 2)
    ys, xs = [0.1, 0.2], [0.3, -0.1]
    for a, b in zip(uy, ux, strict=True):
        ny = by[0] + (by[1] * ys[-1] + by[2] * ys[-2]) + a
        nx = bx[0] + ((bx[1] * ys[-1] + bx[2] * xs[-1]) + (bx[3] * ys[-2] + bx[4] * xs[-2])) + b
        ys.append(ny)
        xs.append(nx)
    got = spillovers._causeless_path(np.array(ys[:2]), np.array(xs[:2]), by, bx, uy, ux)
    np.testing.assert_allclose(got[0], ys, rtol=1e-12)
    np.testing.assert_allclose(got[1], xs, rtol=1e-12)


def test_block_dates_equal_the_original():
    got = robustness.stationary_bootstrap(_returns(90), 40, 10, 3)
    rng = np.random.default_rng(3)
    starts, new = rng.integers(0, 90, size=(40, 90)), rng.random((40, 90)) < 0.1
    expected = starts.copy()
    for t in range(1, 90):
        expected[:, t] = np.where(new[:, t], starts[:, t], (expected[:, t - 1] + 1) % 90)
    np.testing.assert_array_equal(got, expected)


@pytest.mark.parametrize("risk", ["vol", "var", "log"])
def test_the_garch_in_mean_path_equals_the_original(risk):
    r, (mu, lam, omega, alpha, gamma, beta) = _returns(300) * 100, (0.0, 0.05, 0.02, 0.05, 0.05, 0.9)
    s2, eps, ok = garch_m._garch_m_path(r, mu, lam, omega, alpha, gamma, beta, 1.0, {"vol": 0, "var": 1, "log": 2}[risk])
    h, prev, expected = omega + (alpha + 0.5 * gamma + beta), 0.0, []
    for t, value in enumerate(r.tolist()):
        if t:
            h = omega + (alpha + (gamma if prev < 0 else 0.0)) * prev * prev + beta * h
        prev = value - mu - lam * {"vol": math.sqrt, "var": float, "log": math.log}[risk](h)
        expected.append((h, prev))
    assert ok
    np.testing.assert_allclose(np.column_stack([s2, eps]), expected, rtol=1e-12)
    assert not garch_m._garch_m_path(r, mu, lam, -1.0, alpha, gamma, beta, 1.0, 0)[2]


# ------------------------------------------------------------------ égales à l'arrondi près
def _run_length_reference(y, mu0, var0, mean_run, max_run):
    """`run_length_filter` d'avant : un tableau par grandeur, rallongé à chaque date."""
    from scipy import special
    k0, a0 = online_breaks.PRIOR_STRENGTH, online_breaks.PRIOR_SHAPE
    log_p, mu, kappa, alpha, beta = np.zeros(1), np.array([mu0]), np.array([k0]), np.array([a0]), np.array([var0 * (a0 - 1.0)])
    out = []
    for v in y:
        scale2 = beta * (kappa + 1) / (alpha * kappa)
        z2 = (v - mu) ** 2 / scale2
        joint = log_p + (special.gammaln(alpha + 0.5) - special.gammaln(alpha) - 0.5 * np.log(2 * np.pi * alpha * scale2)
                         - (alpha + 0.5) * np.log1p(z2 / (2 * alpha)))
        log_p = np.concatenate([[special.logsumexp(joint) - math.log(mean_run)], joint + math.log1p(-1.0 / mean_run)])
        beta = np.concatenate([[var0 * (a0 - 1.0)], beta + kappa * (v - mu) ** 2 / (2 * (kappa + 1))])
        mu = np.concatenate([[mu0], (kappa * mu + v) / (kappa + 1)])
        kappa, alpha = np.concatenate([[k0], kappa + 1]), np.concatenate([[a0], alpha + 0.5])
        if len(log_p) > max_run:
            log_p[max_run - 1] = np.logaddexp(log_p[max_run - 1], log_p[max_run])
            keep = [*range(max_run - 1), max_run]
            log_p, mu, kappa, alpha, beta = log_p[:max_run], mu[keep], kappa[keep], alpha[keep], beta[keep]
        log_p = log_p - special.logsumexp(log_p)
        recent = np.exp(log_p[:online_breaks.RECENT + 1])
        out.append((recent.sum(), np.argmax(log_p), 1 + np.argmax(recent[1:]) if len(recent) > 1 else 1))
    return np.array(out)


@pytest.mark.parametrize("max_run", [40, 500])
def test_run_lengths_equal_the_original(max_run):
    y = np.concatenate([_returns(120, 1), _returns(80, 2) * 3 + 0.02])
    got = online_breaks.run_length_filter(y, 100.0, 0.0, 1e-4, max_run)
    expected = _run_length_reference(y, 0.0, 1e-4, 100.0, max_run)
    np.testing.assert_allclose(got[0], expected[:, 0], rtol=1e-9)
    np.testing.assert_array_equal(got[1], expected[:, 1])
    np.testing.assert_array_equal(got[2], expected[:, 2])


def test_simulated_var_equals_the_original():
    rng = np.random.default_rng(2)
    coefs, intercept, shocks = rng.normal(0, 0.15, (2, 3, 3)), rng.normal(0, 0.01, 3), rng.normal(0, 0.01, (150, 3))
    expected = np.zeros((152, 3))
    for t in range(2, 152):
        expected[t] = intercept + shocks[t - 2] + sum(coefs[lag] @ expected[t - 1 - lag] for lag in range(2))
    np.testing.assert_allclose(multivariate._var_path(coefs, intercept, shocks), expected, rtol=1e-10, atol=1e-16)


@needs_numba
def test_dcc_equals_the_numpy_version(monkeypatch):
    z = np.random.default_rng(1).standard_normal((300, 5))
    ll, q = dcc._dcc_path(z, 0.05, 0.9)
    flat = dcc._dcc_path(np.ones((50, 2)), 0.05, 0.9)[0]         # corrélation impossible à inverser
    monkeypatch.setattr(compiled, "available", lambda: False)
    expected = dcc._dcc_path(z, 0.05, 0.9)
    assert ll == pytest.approx(expected[0], rel=1e-12)
    np.testing.assert_allclose(q, expected[1], rtol=1e-12)
    assert flat == dcc._dcc_path(np.ones((50, 2)), 0.05, 0.9)[0]


@needs_numba
def test_granger_statistics_equal_the_numpy_version(monkeypatch):
    y, x = _returns(260, 1), _returns(260, 2)
    y[1:] += 0.3 * x[:-1]
    ends, stat = spillovers._evolving_wald(y, x, 2, 60, 5)
    monkeypatch.setattr(compiled, "available", lambda: False)
    expected = spillovers._evolving_wald(y, x, 2, 60, 5)
    np.testing.assert_array_equal(ends, expected[0])
    np.testing.assert_allclose(stat, expected[1], rtol=1e-9)
