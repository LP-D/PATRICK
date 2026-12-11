import numpy as np
import pandas as pd

from patrick.features.target import build_target, classify_return


def _synthetic_series(n=1000, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2015-01-01", periods=n)
    walk = np.cumsum(rng.normal(0, 0.5, n))
    return pd.Series(15 + walk.clip(min=-10), index=idx, name="px")


def test_build_target_returns_four_classes():
    s = _synthetic_series()
    split_idx = int(len(s) * 0.5)
    target, reg_r, thr = build_target(s, horizon=5, split_idx=split_idx)
    assert set(target.unique()).issubset({0, 1, 2, 3})
    assert set(reg_r.unique()).issubset({"CALM", "NORMAL", "STRESS"})
    assert set(thr.keys()) == {"CALM", "NORMAL", "STRESS", "GLOBAL"}


def test_build_target_thresholds_are_causal_away_from_the_boundary():
    """Les seuils ne doivent dépendre que de la portion train (< split_idx) — à
    l'exception attendue des tout derniers points avant split_idx, dont la fenêtre
    de label (shift(-horizon)) déborde légitimement sur le test : c'est exactement
    la fuite marginale que VIX_PURGED_CV mesure et chiffre à delta F1_dir≈-0.002
    (négligeable), pas un bug de ce port. On altère donc la série suffisamment
    loin après split_idx (split_idx + horizon + marge) pour isoler la propriété
    causale du gros de l'historique, sans se heurter à cette fuite connue."""
    s = _synthetic_series()
    horizon = 5
    split_idx = int(len(s) * 0.5)
    _, _, thr_full = build_target(s, horizon=horizon, split_idx=split_idx)

    s_altered = s.copy()
    safe_cut_date = s.index[split_idx + horizon + 20]
    s_altered.loc[s_altered.index >= safe_cut_date] *= 100
    _, _, thr_altered = build_target(s_altered, horizon=horizon, split_idx=split_idx)

    for reg in ["CALM", "NORMAL", "STRESS", "GLOBAL"]:
        assert np.isclose(thr_full[reg][0], thr_altered[reg][0], equal_nan=True)
        assert np.isclose(thr_full[reg][1], thr_altered[reg][1], equal_nan=True)


def test_classify_return_matches_build_target_boundaries():
    thr = {"GLOBAL": (-0.01, 0.01)}
    assert classify_return(-0.02, "GLOBAL", thr) == 0
    assert classify_return(-0.005, "GLOBAL", thr) == 1
    assert classify_return(0.005, "GLOBAL", thr) == 2
    assert classify_return(0.02, "GLOBAL", thr) == 3


def test_a_frozen_price_is_not_evaluated_when_the_spec_drops_stale_returns():
    """Rendement EXACTEMENT nul (cours figé) : le réel ne le juge pas (`live/predict._realised_outcome`) ; avec `drop_stale`, l'évaluation
    de la méthode 2 ne le compte plus « hausse faible ». Sans, il reste (runs d'avant le champ)."""
    from dataclasses import replace

    from patrick.features.target import METHOD_2

    rng = np.random.default_rng(4)
    prices = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.01, 400))), index=pd.bdate_range("2024-01-01", periods=400))
    prices.iloc[200:203] = prices.iloc[199]                       # trois jours figés : deux rendements à 1 jour exactement nuls
    frozen = [prices.index[199], prices.index[200], prices.index[201]]

    kept, _, _ = build_target(prices, 1, 300, spec=METHOD_2)
    dropped, _, _ = build_target(prices, 1, 300, spec=replace(METHOD_2, drop_stale=True))

    assert all(d in kept.index for d in frozen)
    assert not any(d in dropped.index for d in frozen)
    assert len(kept) - len(dropped) == 3
    assert dropped.attrs["flat"].index.equals(dropped.index)


def test_spec_for_follows_the_stored_flag():
    from patrick.config.schema import RunConfig
    from patrick.features.target import spec_for

    base = {"name": "t", "objective": {"target_symbol": "AAPL"}, "validation": {"method_version": 2}}
    assert spec_for(RunConfig.model_validate(base)).drop_stale is False
    base["validation"]["drop_stale_returns"] = True
    assert spec_for(RunConfig.model_validate(base)).drop_stale is True


def test_thresholds_and_regimes_can_be_fitted_on_scattered_training_dates():
    """CPCV : l'entraînement d'une combinaison est le complément de groupes de test dispersés. Les seuils de classe et les terciles de régime
    se calent alors sur ces seules dates, jamais sur un groupe qui sera son test (avant le 24/11 : groupe 0 pour toutes)."""
    from patrick.features.target import METHOD_2, regime_series

    rng = np.random.default_rng(9)
    n = 600
    calm, wild = rng.normal(0, 0.005, n // 2), rng.normal(0, 0.03, n // 2)
    prices = pd.Series(100 * np.exp(np.cumsum(np.concatenate([calm, wild]))), index=pd.bdate_range("2023-01-02", periods=n))
    fit_dates = prices.index[: n // 2 - 5]                           # entraînement = moitié calme seulement

    _, _, thr_fit = build_target(prices, 1, 10, spec=METHOD_2, fit_dates=fit_dates)
    _, _, thr_all = build_target(prices, 1, n, spec=METHOD_2)
    assert abs(thr_fit["GLOBAL"][1]) < abs(thr_all["GLOBAL"][1]) / 2   # les seuils ignorent la moitié agitée, hors entraînement

    regimes = regime_series(prices, 10, METHOD_2, fit_dates=fit_dates)
    assert (regimes.iloc[n // 2 + 70:] == "STRESS").mean() > 0.9        # calé sur le calme : l'agitation qui suit est « STRESS »


# --- Classes : le signe d'abord (2026-12-06) -----------------------------------------------------------------------------

def test_sign_first_never_labels_a_rise_as_a_fall():
    from patrick.features.target import classify_return

    thr = {"NORMAL": (0.02, 0.10), "GLOBAL": (-0.01, 0.01)}
    assert classify_return(0.01, "NORMAL", thr) == 2
    assert classify_return(0.01, "NORMAL", thr, sign_first=False) == 0
    assert classify_return(-0.01, "NORMAL", thr) == 0
    assert classify_return(0.12, "NORMAL", thr) == 3
    assert classify_return(-0.005, "CALM", thr) == 1 and classify_return(-0.005, "CALM", thr, sign_first=False) == 0
    assert classify_return(-0.02, "CALM", thr) == 0 and classify_return(0.005, "CALM", thr, sign_first=False) == 3
    thr_neg = {"STRESS": (-0.10, -0.02)}
    assert classify_return(-0.01, "STRESS", thr_neg) == 1 and classify_return(0.0, "STRESS", thr_neg) == 3


def test_value_class_proba_follows_the_same_rules():
    import numpy as np

    from patrick.features.target import classify_return
    from patrick.models.value import PSEUDO_COUNT, class_proba

    residuals = np.random.default_rng(0).normal(0, 0.03, 400)
    for lo, hi in ((0.02, 0.10), (-0.10, -0.02), (-0.01, 0.01)):
        for sign_first in (True, False):
            p = class_proba(np.array([0.015]), residuals, lo, hi, sign_first=sign_first)[0]
            counts = np.bincount([classify_return(0.015 + e, "R", {"R": (lo, hi)}, sign_first) for e in residuals],
                                 minlength=4) + PSEUDO_COUNT
            assert np.allclose(p, counts / counts.sum())


def test_hmm_regimes_are_filtered_and_follow_the_volatility_states():
    """I21 (200 idées, 2026-12-11) : régimes = état le plus probable d'un HMM à 3 états, filtré (causal), ajusté sur l'entraînement."""
    import numpy as np
    import pandas as pd

    from patrick.features import target as target_module

    rng = np.random.default_rng(4)
    idx = pd.bdate_range("2010-01-01", periods=1500)
    vol = np.where((np.arange(1500) // 250) % 3 == 2, 0.04, np.where((np.arange(1500) // 250) % 3 == 1, 0.012, 0.004))
    s = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, vol))), index=idx)
    spec = target_module.TargetSpec(regime_basis="hmm")
    reg = target_module.regime_series(s, 1000, spec)
    assert set(reg.unique()) <= {"CALM", "NORMAL", "STRESS"} and not reg.isna().any()
    calm, stress = (vol == 0.004), (vol == 0.04)
    assert (reg[stress] == "STRESS").mean() > 0.7 and (reg[calm] != "STRESS").mean() > 0.9
    assert (reg[calm] == "CALM").mean() > (reg[stress] == "CALM").mean() + 0.3
    future = s.copy()
    future.iloc[1100:] = future.iloc[1100:] * np.exp(rng.normal(0, 0.05, 400).cumsum())
    assert target_module.regime_series(future, 1000, spec).iloc[:1100].equals(reg.iloc[:1100])   # rien après la date


def test_regime_method_hmm_only_for_runs_that_ask_for_it():
    from patrick.config.schema import RunConfig
    from patrick.features import target as target_module

    cfg = RunConfig.model_validate({"objective": {"target_symbol": "^GSPC"}, "validation": {"method_version": 2}})
    assert target_module.spec_for(cfg).regime_basis == "volatility"
    cfg.validation.regime_method = "hmm"
    assert target_module.spec_for(cfg).regime_basis == "hmm"


def test_triple_barrier_labels_map_to_the_four_classes_behind_a_flag():
    """I8 (200 idées, 2026-12-11) : haute -> 3, basse -> 0, échéance -> 2 ou 1 selon le signe ; sans le drapeau, rien ne change."""
    import numpy as np
    import pandas as pd

    from patrick.config.schema import RunConfig
    from patrick.features import target as target_module

    rng = np.random.default_rng(2)
    idx = pd.bdate_range("2012-01-01", periods=900)
    s = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.01, 900))), index=idx)
    plain = target_module.replace(target_module.METHOD_2, sign_first=True)
    barrier = target_module.replace(plain, barrier=True)
    y0, _, _ = target_module.build_target(s, 10, 600, spec=plain)
    y1, _, _ = target_module.build_target(s, 10, 600, spec=barrier)
    hits = y1.attrs["barrier"]
    assert set(hits.dropna().unique()) == {"upper", "lower", "vertical"}
    assert (y1[hits == "upper"] == 3).all() and (y1[hits == "lower"] == 0).all()
    assert set(y1[hits == "vertical"].unique()) <= {1, 2}
    assert (y1 != y0).any() and "barrier" not in y0.attrs
    cfg = RunConfig.model_validate({"objective": {"target_symbol": "^GSPC"}, "validation": {"method_version": 2}})
    assert not target_module.spec_for(cfg).barrier
    cfg.validation.label_method = "triple_barrier"
    assert target_module.spec_for(cfg).barrier
