"""Lot 3 des 200 idées quant : absence de fuite, profondeur déclarée et valeurs calculées à la main de chaque famille."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from patrick.features import (
    cycle_timing,
    daily_liquidity,
    market_link,
    market_network,
    neutralize,
    path_signature,
    path_topology,
    vol_texture,
)

N = 1500


def _world(n: int = N, freq: str = "B") -> dict:
    rng = np.random.default_rng(11)
    idx = pd.date_range("2012-01-02", periods=n, freq=freq)
    market = rng.normal(0, 0.01, n)
    panel = pd.DataFrame({f"a{i}": 0.5 * market + rng.normal(0, 0.01, n) for i in range(8)}, index=idx)
    r = 0.8 * market + rng.normal(0, 0.01, n)
    x = pd.Series(np.cumsum(r), index=idx)
    wick = np.abs(rng.normal(0, 0.004, (2, n))) + 1e-4
    close = np.exp(x)
    bars = pd.DataFrame({"High": close * np.exp(wick[0]), "Low": close * np.exp(-wick[1]), "Close": close,
                         "Volume": np.exp(rng.normal(10, 0.5, n))}, index=idx)
    return {"x": x, "r": pd.Series(r, index=idx), "m": pd.Series(market, index=idx), "panel": panel, "bars": bars}


FAMILIES = {
    "residual_momentum": (market_link, lambda d: market_link.residual_momentum(d["r"], d["m"], d["panel"]["a0"])),
    "split_beta": (market_link, lambda d: market_link.split_beta(d["r"], d["m"])),
    "coskewness": (market_link, lambda d: market_link.coskewness(d["r"], d["m"])),
    "tail_dependence": (market_link, lambda d: market_link.tail_dependence(d["r"], d["m"])),
    "effective_spread": (daily_liquidity, lambda d: daily_liquidity.effective_spread(d["bars"])),
    "kyle_lambda": (daily_liquidity, lambda d: daily_liquidity.kyle_lambda(d["bars"])),
    "abnormal_volume": (daily_liquidity, lambda d: daily_liquidity.abnormal_volume(d["bars"])),
    "volume_agreement": (daily_liquidity, lambda d: daily_liquidity.volume_agreement(d["bars"])),
    "expiry_cycle": (cycle_timing, lambda d: cycle_timing.expiry_cycle(d["x"])),
    "since_event": (cycle_timing, lambda d: cycle_timing.since_event(d["x"])),
    "transfer_entropy": (market_network, lambda d: market_network.transfer_entropy(d["r"], {"a": d["panel"]["a0"], "b": d["panel"]["a1"]})),
    "centrality": (market_network, lambda d: market_network.centrality(d["panel"], "a2")),
    "absorption": (market_network, lambda d: market_network.absorption(d["panel"])),
    "turbulence": (market_network, lambda d: market_network.turbulence(d["panel"])),
    "roughness": (vol_texture, lambda d: vol_texture.roughness(d["bars"]["High"], d["bars"]["Low"])),
    "vol_dynamics": (vol_texture, lambda d: vol_texture.vol_dynamics(d["x"])),
    "signature": (path_signature, lambda d: path_signature.path_signature(d["x"], d["bars"]["Volume"])),
    "persistence": (path_topology, lambda d: path_topology.persistence(d["panel"].iloc[:, :4])),
    "neutralize": (neutralize, lambda d: {"n": neutralize.neutralize(d["r"], d["panel"].iloc[:, :3])}),
}


def _cut(d: dict, a: int, b: int) -> dict:
    return {k: v.iloc[a:b] for k, v in d.items()}


@pytest.fixture(scope="module")
def world() -> dict:
    return _world()


@pytest.mark.parametrize("family", list(FAMILIES))
def test_aucune_fuite_et_profondeur_declaree(world, family):
    """La valeur en t est la même quand tout ce qui suit t disparaît, et quand on ne garde que la profondeur déclarée avant t."""
    module, build = FAMILIES[family]
    if family == "persistence":                                                 # 30 ms par nuage : une histoire plus courte suffit
        world = _cut(world, 980, N)
    n = len(world["x"])
    full = build(world)
    depth = module.WINDOWS[family] + 1
    for t in (n - 190, n - 72, n - 1):
        past, window = build(_cut(world, 0, t + 1)), build(_cut(world, t + 1 - depth, t + 1))
        for name, series in full.items():
            assert np.isfinite(series.iloc[t]), name
            assert past[name].iloc[-1] == pytest.approx(series.iloc[t], rel=1e-6, abs=1e-8), name
            assert window[name].iloc[-1] == pytest.approx(series.iloc[t], rel=1e-6, abs=1e-8), name


def test_meme_mois_sans_fuite_et_valeur_connue():
    idx = pd.date_range("2008-01-01", "2020-12-31", freq="D")
    x = pd.Series(np.where(idx.month == 3, 0.01, 0.0).cumsum(), index=idx)      # ne monte qu'en mars, de 31 x 1 %
    got = cycle_timing.same_month(x)["samemonth_mean"]
    assert got[pd.Timestamp("2020-02-29")] == pytest.approx(0.30)               # 28 ou 29 février + 30 jours = 30 mars, chaque année
    assert got[pd.Timestamp("2020-06-15")] == pytest.approx(0.0, abs=1e-12)
    walk = pd.Series(np.random.default_rng(1).normal(0, 0.01, len(idx)).cumsum(), index=idx)
    full, cut = cycle_timing.same_month(walk), cycle_timing.same_month(walk.iloc[:4500])
    for name, series in full.items():
        assert cut[name].iloc[-1] == pytest.approx(series.iloc[4499])


def test_betas_separes_retrouves(world):
    m = world["m"]
    y = 1.5 * m.clip(upper=0) + 0.5 * m.clip(lower=0)
    got = market_link.split_beta(y, m)
    assert got["beta_down"].iloc[-1] == pytest.approx(1.5)
    assert got["beta_up"].iloc[-1] == pytest.approx(0.5)


def test_coasymetrie_egale_a_la_definition(world):
    y, m = world["r"].iloc[-252:], world["m"].iloc[-252:]
    beta = np.cov(y, m)[0, 1] / m.var()
    d = m - m.mean()
    e = y - y.mean() - beta * d
    expected = (e * d ** 2).mean() / (math.sqrt((e ** 2).mean()) * (d ** 2).mean())
    assert market_link.coskewness(world["r"], world["m"])["coskew_252d"].iloc[-1] == pytest.approx(expected)


def test_dependance_de_queue_aux_bornes(world):
    m = world["m"]
    assert market_link.tail_dependence(m, m)["taildep_low"].iloc[-1] == pytest.approx(1.0)
    assert market_link.tail_dependence(-m, m)["taildep_low"].iloc[-1] == 0.0


def test_momentum_residuel_oublie_le_marche(world):
    noise = pd.Series(np.random.default_rng(5).normal(0, 1e-3, N), index=world["m"].index)
    a = market_link.residual_momentum(noise + world["m"], world["m"])["resmom_12_1"]
    b = market_link.residual_momentum(noise + 3 * world["m"], world["m"])["resmom_12_1"]
    assert a.iloc[-1] == pytest.approx(b.iloc[-1])


def test_ecart_achat_vente_retrouve():
    """Cours efficient en marche au hasard de 390 pas par jour, transactions à ± la moitié d'un écart de 2 %."""
    rng, days = np.random.default_rng(2), 1000
    efficient = np.cumsum(rng.normal(0, 0.01 / math.sqrt(390), days * 390)).reshape(days, 390)
    seen = efficient + 0.01 * rng.choice([-1.0, 1.0], (days, 390))
    bars = pd.DataFrame({"High": np.exp(seen.max(axis=1)), "Low": np.exp(seen.min(axis=1)), "Close": np.exp(seen[:, -1])},
                        index=pd.bdate_range("2015-01-01", periods=days))
    got = daily_liquidity.effective_spread(bars)
    assert got["abdi_ranaldo_63d"].mean() == pytest.approx(0.02, abs=0.003)
    assert got["roll_63d"].mean() == pytest.approx(0.02, abs=0.004)


def test_volume_anormal_enleve_le_jour_de_semaine(world):
    bars = world["bars"].copy()
    base = daily_liquidity.abnormal_volume(bars)["abvol_1d"]
    bars["Volume"] *= np.where(bars.index.dayofweek == 0, 5.0, 1.0)             # lundis cinq fois plus actifs
    seasonal = daily_liquidity.abnormal_volume(bars)["abvol_1d"]
    monday = bars.index.dayofweek == 0
    assert abs(seasonal[monday].mean() - base[monday].mean()) < 0.15


def test_accord_prix_volume_connu():
    """Hausses de 2 % à fort volume et de 1 % à volume ordinaire, baisses à volume ordinaire : 2/3 de la hausse, rien de la baisse."""
    idx = pd.bdate_range("2020-01-01", periods=60)
    bars = pd.DataFrame({"Close": np.exp(np.cumsum(np.tile([0.02, 0.01, -0.01], 20))), "Volume": np.tile([300.0, 100.0, 100.0], 20)}, index=idx)
    got = daily_liquidity.volume_agreement(bars)
    assert got["upvol_21d"].iloc[-1] == pytest.approx(2 / 3)
    assert got["volagree_21d"].iloc[-1] == pytest.approx(2 / 3)


def test_lambda_de_kyle_connu():
    """Montant échangé constant, clôture au plus haut les jours de +1 % et au plus bas les jours de -1 % : le flux vaut ±1 et la pente 1 %."""
    side = np.random.default_rng(7).choice([-1.0, 1.0], 400)
    close = np.exp(np.cumsum(0.01 * side))
    bars = pd.DataFrame({"High": np.where(side > 0, close, close * 1.01), "Low": np.where(side > 0, close / 1.01, close),
                         "Close": close, "Volume": 1e6 / close}, index=pd.bdate_range("2020-01-01", periods=400))
    got = daily_liquidity.kyle_lambda(bars)
    assert got["flow_5d"].iloc[-1] == pytest.approx(side[-5:].mean())
    assert got["kyle_63d"].iloc[-1] == pytest.approx(1 / side[-63:].std(ddof=1))


def test_cycle_des_echeances_connu():
    x = pd.Series(0.0, index=pd.bdate_range("2024-02-01", "2024-03-29"))
    x.loc["2024-03-01":] = 0.05
    got = cycle_timing.expiry_cycle(x)
    assert got["opex_dist"]["2024-03-15"] == 0 and got["opex_dist"]["2024-03-14"] == -1
    assert got["opex_quarterly"]["2024-03-15"] == 1 and got["opex_quarterly"]["2024-02-16"] == 0
    assert got["bd_to_quarter_end"]["2024-03-29"] == 0
    assert got["rebalance_push"]["2024-03-28"] == pytest.approx(0.05) and got["rebalance_push"]["2024-03-12"] == 0


def test_age_du_dernier_choc_connu():
    r = np.tile([0.01, -0.01], 300).astype(float)
    r[500] = -0.2
    got = cycle_timing.since_event(pd.Series(np.cumsum(r), index=pd.bdate_range("2020-01-01", periods=600)))
    assert got["since_shock"].iloc[500] == 0 and got["last_shock_side"].iloc[500] == -1
    assert got["since_shock"].iloc[510] == pytest.approx(math.log1p(10) / math.log1p(252))


def test_meneur_retrouve_et_choix_sur_l_entrainement_seul(world):
    panel = world["panel"].copy()
    panel["cible"] = panel["a3"].rolling(5).sum().shift(1) + np.random.default_rng(0).normal(0, 0.01, N)
    end = panel.index[1000]
    leaders = market_network.select_leaders(panel, "cible", end, 5)
    assert leaders[0].name == "a3" and leaders[0].sign == 1.0
    spoiled = panel.copy()
    spoiled.loc[panel.index[1001]:] = 9.0
    assert market_network.select_leaders(spoiled, "cible", end, 5) == leaders
    signal = market_network.lead_lag(panel, leaders)["leader1_5d"]
    assert signal.iloc[-1] == pytest.approx(panel["a3"].iloc[-5:].sum())


def test_entropie_de_transfert_connue():
    rng = np.random.default_rng(4)
    s = pd.Series(rng.choice([-1.0, 1.0], 600))
    got = market_network.transfer_entropy(s.shift(1).fillna(1.0), {"mene": s, "bruit": pd.Series(rng.choice([-1.0, 1.0], 600))})
    assert got["te_mene"].iloc[-1] == pytest.approx(math.log(2), abs=0.03)       # copie retardée d'un signe : un bit
    assert got["te_bruit"].iloc[-1] < 0.03


def test_reseau_absorption_et_turbulence_connus():
    rng = np.random.default_rng(6)
    idx = pd.bdate_range("2018-01-01", periods=800)
    common = rng.normal(0, 0.01, 800)
    panel = pd.DataFrame({f"b{i}": common * (i > 0) + rng.normal(0, 1e-4 if i else 0.01, 800) for i in range(10)}, index=idx)
    central = market_network.centrality(panel, "b1")["central_eig"].iloc[-1]
    assert central > 1.0 > market_network.centrality(panel, "b0")["central_eig"].iloc[-1]
    assert market_network.absorption(panel)["absorb"].iloc[-1] == pytest.approx(1.0, abs=0.01)
    calm = pd.DataFrame(rng.normal(0, 0.01, (800, 10)), index=idx)
    calm.iloc[700] = 0.1
    turb = market_network.turbulence(calm)["turb"]
    assert np.exp(turb.drop(idx[700])).mean() == pytest.approx(1.0, abs=0.15) and np.exp(turb.iloc[700]) > 50


def test_rugosite_d_une_marche_et_d_un_bruit():
    rng = np.random.default_rng(8)
    walk, noise = np.cumsum(rng.normal(0, 0.05, 1200)), rng.normal(0, 0.3, 1200)
    low = pd.Series(1.0, index=range(1200))
    for v, expected in ((walk * 0.3, 0.5), (noise, 0.0)):
        got = vol_texture.roughness(pd.Series(np.exp(0.01 * np.exp(v))), low)["volhurst_252d"]
        assert got.mean() == pytest.approx(expected, abs=0.05)


def test_effet_de_levier_de_signe_connu():
    rng = np.random.default_rng(9)
    r = np.zeros(1500)
    for t in range(1, 1500):
        r[t] = rng.normal() * (0.03 if r[t - 1] < 0 else 0.01)
    assert vol_texture.vol_dynamics(pd.Series(np.cumsum(r)))["leverage_252d"].mean() < -0.03


def test_signature_connue():
    """Chemin en L : un pas en x puis un pas en y. S(x,y) = 1, S(y,x) = 0, aire 1/2 ; niveau 3 : S(x,x,y) = 1/2."""
    one, two, three = path_signature.signature(np.array([[[1.0, 0.0], [0.0, 1.0]]]))
    assert one[0].tolist() == [1, 1] and two[0, 0, 1] == 1 and two[0, 1, 0] == 0
    assert three[0, 0, 0, 1] == pytest.approx(0.5) and three[0, 1, 0, 0] == 0
    path = np.random.default_rng(0).normal(size=(1, 9, 3))                       # produit de mélange : S(i) S(j) = S(i,j) + S(j,i)
    one, two, _ = path_signature.signature(path)
    assert np.allclose(np.einsum("ni,nj->nij", one, one), two + two.transpose(0, 2, 1))


def test_homologie_du_carre_et_du_cercle():
    square = np.array([[0.0, 0], [1, 0], [1, 1], [0, 1]])
    assert path_topology.loops(square) == pytest.approx(np.array([[1.0, math.sqrt(2)]]))
    angle = np.linspace(0, 2 * math.pi, 30, endpoint=False)
    circle = path_topology.loops(np.c_[np.cos(angle), np.sin(angle)])
    life = circle[:, 1] - circle[:, 0]
    assert (life > 0.5).sum() == 1                                              # une seule vraie boucle
    assert circle[life.argmax()] == pytest.approx([2 * math.sin(math.pi / 30), math.sqrt(3)], abs=0.01)
    assert path_topology.landscape_norms(np.array([[0.0, 2.0]])) == pytest.approx((1.0, math.sqrt(2 / 3)))


def test_neutralisation_retire_le_facteur(world):
    factors = world["panel"].iloc[:, :2]
    noise = pd.Series(np.random.default_rng(12).normal(0, 0.01, N), index=factors.index)
    got = neutralize.neutralize(noise + 5 * factors["a0"], factors)
    assert abs(got.corr(factors["a0"])) < 0.08 and got.corr(noise) > 0.98
