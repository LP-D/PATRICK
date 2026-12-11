"""I27 (200 idées, 2026-12-11) : objectif « valeur exacte », probabilités de classe tirées de quantiles conditionnels (LightGBM)."""
from __future__ import annotations

import numpy as np

from patrick.models import value as value_lib


def _hetero(n=1500, seed=0):
    rng = np.random.default_rng(seed)
    X = rng.normal(size=(n, 3))
    scale = np.where(X[:, 1] > 0, 0.05, 0.005)                  # la 2e variable fixe l'AMPLEUR, pas le sens
    r = 0.002 + scale * rng.standard_normal(n)
    return X, r


def test_quantile_classes_follow_the_conditional_spread_of_each_row():
    X, r = _hetero()
    y = np.digitize(r, [-0.01, 0.0, 0.01])
    quant = value_lib.ValueModel("LightGBM", seed=0, distribution="quantile").fit(X, y, r, gap=0)
    resid = value_lib.ValueModel("LightGBM", seed=0).fit(X, y, r, gap=0)
    assert quant.quantile_models_ is not None and resid.quantile_models_ is None
    calm, wild = np.array([[0.0, -1.5, 0.0]]), np.array([[0.0, 1.5, 0.0]])
    bounds = (-0.01, 0.01)
    p_calm, p_wild = quant.predict_proba(calm, bounds=bounds)[0], quant.predict_proba(wild, bounds=bounds)[0]
    assert np.isclose(p_calm.sum(), 1.0) and np.isclose(p_wild.sum(), 1.0)
    assert p_wild[0] + p_wild[3] > p_calm[0] + p_calm[3] + 0.4      # extrêmes : bien plus probables là où l'ampleur est grande
    _, lo_c, hi_c = quant.interval(calm)
    _, lo_w, hi_w = quant.interval(wild)
    assert (hi_w - lo_w)[0] > 4 * (hi_c - lo_c)[0]                   # intervalle propre à chaque ligne
    q = quant.predict_quantiles(X[:50])
    assert q.shape == (50, len(value_lib.QUANTILE_TAUS)) and (np.diff(q, axis=1) >= 0).all()


def test_quantile_class_proba_matches_the_sign_first_rule():
    taus = np.asarray(value_lib.QUANTILE_TAUS)
    row = (taus - 0.5) * 0.04                                         # médiane 0, symétrique
    p = value_lib.quantile_class_proba(row[None, :], -0.01, 0.01, sign_first=True)[0]
    assert np.isclose(p[0] + p[1], p[2] + p[3], atol=0.01) and p[1] > 0.1


def test_the_value_distribution_stays_out_of_the_hash_by_default():
    from patrick.config.schema import RunConfig
    from patrick.pipeline.identity import _config_hash

    base = {"objective": {"target_symbol": "^GSPC", "task": "value"}, "sampler": {"candidates": ["none"]}}
    legacy = RunConfig.model_validate(base)
    quant = RunConfig.model_validate({**base, "models": {"value_distribution": "quantile"}})
    explicit = RunConfig.model_validate({**base, "models": {"value_distribution": "residuals"}})
    assert _config_hash(legacy) == _config_hash(explicit) != _config_hash(quant)
