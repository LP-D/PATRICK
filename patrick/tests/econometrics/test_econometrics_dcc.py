"""DCC-GARCH en deux étapes (`econometrics/dcc.py`) : la récurrence vectorisée est comparée à une boucle écrite naïvement, les matrices de
corrélation sont valides à chaque date, et on retrouve (a, b) et le chemin des corrélations d'un processus simulé aux paramètres connus."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.econometrics import dcc as D
from patrick.econometrics import simulate as SIM


def _naive(z: np.ndarray, a: float, b: float) -> tuple[np.ndarray, float]:
    """Q_t et vraisemblance de corrélation par une boucle date par date, sans rien partager avec le module."""
    t = z.shape[0]
    qbar = z.T @ z / t
    q = qbar.copy()
    rs, ll = [], 0.0
    for i in range(t):
        if i:
            q = (1 - a - b) * qbar + a * np.outer(z[i - 1], z[i - 1]) + b * q
        d = np.sqrt(np.diag(q))
        r = q / np.outer(d, d)
        rs.append(r)
        ll += -0.5 * (np.log(np.linalg.det(r)) + z[i] @ np.linalg.inv(r) @ z[i] - z[i] @ z[i])
    return np.array(rs), ll


def test_vectorised_recursion_and_likelihood_match_a_naive_loop():
    z = np.random.default_rng(0).standard_normal((300, 3))
    _, r = D.correlation_path(z, 0.07, 0.85)
    r_ref, ll_ref = _naive(z, 0.07, 0.85)
    np.testing.assert_allclose(r, r_ref, atol=1e-12)
    assert float(np.sum(D.correlation_loglik(z, 0.07, 0.85))) == pytest.approx(ll_ref, rel=1e-10)


def test_same_likelihood_as_the_portfolio_dcc_estimator():
    # `tracking/dcc.py` (covariance des fonds, écrit à part) cible Q̄ = covariance empirique des z : même vraisemblance avec la même cible.
    from patrick.tracking import dcc as TD
    z = np.random.default_rng(4).standard_normal((400, 2)) @ np.array([[1.0, 0.4], [0.0, 1.0]])
    qbar = np.cov(z, rowvar=False)
    for a, b in [(0.05, 0.90), (0.02, 0.95), (0.0, 0.0)]:
        assert float(np.sum(D.correlation_loglik(z, a, b, qbar))) == pytest.approx(TD._dcc_path(z, a, b)[0], rel=1e-10)


def test_a_b_zero_gives_the_constant_sample_correlation():
    z = np.random.default_rng(1).standard_normal((400, 3)) @ np.array([[1, 0.5, 0.2], [0, 1, 0.3], [0, 0, 1]])
    _, r = D.correlation_path(z, 0.0, 0.0)
    qbar = z.T @ z / len(z)
    d = np.sqrt(np.diag(qbar))
    np.testing.assert_allclose(r, np.broadcast_to(qbar / np.outer(d, d), r.shape), atol=1e-12)


def test_correlation_matrices_are_valid_at_every_date():
    z = np.random.default_rng(2).standard_normal((500, 4))
    _, r = D.correlation_path(z, 0.1, 0.88)
    np.testing.assert_allclose(np.diagonal(r, axis1=1, axis2=2), 1.0, atol=1e-12)
    np.testing.assert_allclose(r, np.transpose(r, (0, 2, 1)), atol=1e-14)
    assert np.all(np.linalg.eigvalsh(r) > 0)


def test_recovers_a_b_and_the_correlation_path_of_a_simulated_dcc():
    rets, true_r = SIM.dcc(3000, 0.05, 0.92, [[1, 0.5], [0.5, 1]], seed=5)
    out = D.fit_dcc(rets / 100)
    a, b = out["params"]["a"], out["params"]["b"]
    assert out["converged"] is True and out["verdict"] == "dynamic"
    assert abs(a["value"] - 0.05) < 3 * a["se"] and abs(b["value"] - 0.92) < 3 * b["se"]
    est = np.array(out["pairs"][0]["values"])
    assert np.corrcoef(est, true_r[:, 0, 1])[0, 1] > 0.9
    assert out["half_life"] == pytest.approx(np.log(0.5) / np.log(a["value"] + b["value"]))


def test_constant_correlation_is_recognised_and_b_is_not_reported_as_identified():
    rbar = [[1, 0.5, 0.2], [0.5, 1, 0.3], [0.2, 0.3, 1]]
    rets, _ = SIM.dcc(3000, 0.0, 0.0, rbar, seed=6)
    out = D.fit_dcc(rets / 100)
    assert out["verdict"] == "constant" and out["params"]["a"]["value"] < 0.01
    if out["b_unidentified"]:
        assert out["params"]["b"]["se"] is None
    np.testing.assert_allclose(np.array(out["matrix_unconditional"]["matrix"]), rbar, atol=0.06)


def test_output_has_every_pair_and_matrices_for_the_heatmaps():
    rets, _ = SIM.dcc(600, 0.04, 0.9, np.eye(3) * 0.6 + 0.4, seed=7)
    out = D.fit_dcc(rets / 100, model="gjr", dist="t", rolling=40)
    assert [(p["a"], p["b"]) for p in out["pairs"]] == [("s0", "s1"), ("s0", "s2"), ("s1", "s2")]
    pair = out["pairs"][0]
    assert len(pair["values"]) == len(pair["rolling"]) == len(out["dates"]) == 600
    assert pair["rolling"][38] is None and pair["rolling"][39] is not None        # fenêtre glissante de 40 : premières valeurs absentes
    assert all(-1 <= v <= 1 for v in pair["values"])
    for key in ("matrix_last", "matrix_next", "matrix_unconditional"):
        m = np.array(out[key]["matrix"])
        assert m.shape == (3, 3) and np.allclose(np.diag(m), 1.0)
    assert [u["name"] for u in out["univariate"]] == ["s0", "s1", "s2"] and "gamma[1]" in out["univariate"][0]["params"]


def test_input_errors_are_explained():
    rets, _ = SIM.dcc(400, 0.04, 0.9, [[1, 0.3], [0.3, 1]], seed=8)
    with pytest.raises(ValueError, match="au moins 2"):
        D.fit_dcc(rets[["s0"]] / 100)
    with pytest.raises(ValueError, match="minimum"):
        D.fit_dcc(rets.iloc[:100] / 100)
    with pytest.raises(ValueError, match="Au plus"):
        D.fit_dcc(pd.DataFrame(np.random.default_rng(0).standard_normal((400, 7)) / 100, index=rets.index))
    with pytest.raises(ValueError, match="modèle"):
        D.fit_dcc(rets / 100, model="egarch")
