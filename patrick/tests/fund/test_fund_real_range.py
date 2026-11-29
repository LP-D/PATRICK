"""Gamme des fonds réels (ADR 0033) : niveaux de preuve, bandes d'horizons, une position par actif, classement par l'avantage net attendu
après frais (`fund/signal_score.py`). Aucun réseau."""
from __future__ import annotations

import datetime as dt
import math

import fund_support as fs
import pandas as pd
import pytest
from test_fund_selection import World

from patrick.fund import autopilot, real_funds, selection, signal_score, store

TODAY = dt.date(2026, 1, 16)
SIGNALS = [("2026-01-14", 3, 0.6), ("2026-01-15", 3, 0.6)]
HOLDOUT_DAYS = [d.date().isoformat() for d in pd.bdate_range("2025-01-02", periods=300)]


@pytest.fixture(autouse=True)
def _quotes(monkeypatch):
    fs.install(monkeypatch)


@pytest.fixture
def world(conn, monkeypatch):
    return World(conn, monkeypatch)


def _auc(conn, trial_id: int, value: float) -> int:
    conn.execute("INSERT INTO fold_metric (trial_id, fold_index, split, metric, value) VALUES (?, 0, 'holdout', 'AUC_dir', ?)", (trial_id, value))
    conn.commit()
    return trial_id


def _holdout(conn, trial_id: int, pattern: list[int]) -> None:
    """Prédictions du holdout : `pattern` (classes) répété sur `HOLDOUT_DAYS`."""
    rows = [(trial_id, day, "holdout", pattern[i % len(pattern)]) for i, day in enumerate(HOLDOUT_DAYS)]
    conn.executemany("INSERT INTO prediction (trial_id, ts, split, y_pred) VALUES (?, ?, ?, ?)", rows)
    conn.commit()


# --------------------------------------------------------------------------- le facteur

def test_a_holdout_profile_counts_one_entry_per_run_of_up_signals():
    profile = signal_score.profile_of([3, 3, 0, 2, 1, 1, 3])
    assert (profile.n, profile.up_share, profile.entries) == (7, pytest.approx(4 / 7), pytest.approx(3 / 7))
    assert signal_score.profile_of([]) is None


def test_the_score_rewards_skill_measured_on_more_independent_observations():
    profile = signal_score.Profile(n=300, up_share=0.5, entries=0.02)
    tau2 = 0.002
    short = signal_score.score(0.56, 1, profile, tau2, 0.0)            # 300 observations indépendantes
    long_ = signal_score.score(0.56, 20, profile, tau2, 0.0)           # 15 seulement : l'AUC est surtout du bruit
    assert short["shrink"] > long_["shrink"] and short["score"] > long_["score"] > 0
    noisy = signal_score.score(0.75, 20, signal_score.Profile(n=60, up_share=0.5, entries=0.02), tau2, 0.0)
    assert noisy["edge"] < short["edge"]                               # 0,75 sur 3 observations indépendantes pèse moins que 0,56 sur 300


def test_overlapping_labels_inflate_the_noise_as_much_as_the_predictions_persist():
    assert signal_score.inflation(1, 0.01) == 1.0                                    # un jour : aucun chevauchement
    assert signal_score.inflation(10, 0.0) == pytest.approx(10.0)                   # prédictions figées : 10 jours = une observation
    assert signal_score.inflation(10, 0.25) == 1.0                                  # prédictions qui changent au hasard : rien ne se répète
    assert 1.0 < signal_score.inflation(10, 0.05) < 10.0
    profile = signal_score.Profile(n=300, up_share=0.5, entries=0.0)
    assert signal_score.noise(profile, 10) == pytest.approx(10 / 900)


def test_a_signal_that_never_changes_side_brings_nothing_and_turnover_costs():
    assert signal_score.flat(signal_score.Profile(n=300, up_share=0.02, entries=0.01))
    assert signal_score.flat(signal_score.Profile(n=300, up_share=0.97, entries=0.01))
    assert not signal_score.flat(signal_score.Profile(n=300, up_share=0.5, entries=0.01))
    always_up = signal_score.score(0.6, 5, signal_score.Profile(n=300, up_share=1.0, entries=1 / 300), 0.002, 0.5)
    assert always_up["gross"] == 0.0 and always_up["score"] < 0          # toujours acheté : aucun gain de timing, seulement des frais
    calm = signal_score.score(0.6, 1, signal_score.Profile(n=300, up_share=0.5, entries=0.02), 0.002, 0.5)   # à un jour, la persistance
    busy = signal_score.score(0.6, 1, signal_score.Profile(n=300, up_share=0.5, entries=0.25), 0.002, 0.5)   # ne change pas le bruit
    assert calm["gross"] == busy["gross"] and calm["score"] > busy["score"]
    assert busy["entries_per_year"] == pytest.approx(63)


def test_the_prior_and_the_trade_cost_have_sane_bounds():
    random_daily = signal_score.Profile(n=3000, up_share=0.5, entries=0.25)        # un changement de sens par séance sur deux : au hasard
    assert signal_score.prior_variance([]) == signal_score.TAU2_FLOOR
    assert signal_score.prior_variance([(0.5, random_daily, 1)] * 10) == signal_score.TAU2_FLOOR      # aucune dispersion au-delà du bruit
    assert signal_score.prior_variance([(0.6, random_daily, 5), (0.4, random_daily, 5)]) == pytest.approx(0.01 - 1 / 9000)
    assert signal_score.trade_cost(1.0, 200.0, 0.02) == pytest.approx(0.5)                     # 2 € sur 200 € qui bougent de 4 € par jour
    assert signal_score.trade_cost(None, 200.0) == 0.0 and signal_score.trade_cost(1.0, None) == 0.0


# --------------------------------------------------------------------------- la sélection

def test_proof_levels_go_from_auc_alone_to_dm_then_to_dm_and_bh(conn, world):
    _auc(conn, world.cell("AAA", 5, dm_p=0.20, bh=(False, 0.5)), 0.6)        # AUC seule
    _auc(conn, world.cell("BBB", 5, dm_p=0.01, bh=(False, 0.5)), 0.6)        # + Diebold-Mariano
    _auc(conn, world.cell("CCC", 5, dm_p=0.01, bh=(True, 0.02)), 0.6)        # + Benjamini-Hochberg

    picked = {proof: sorted(m["target"] for m in selection.select_models(conn, selection.Policy(tier="auc", proof=proof), TODAY)["selected"])
              for proof in selection.PROOFS}

    assert picked == {"none": ["AAA", "BBB", "CCC"], "dm": ["BBB", "CCC"], "tested": ["CCC"]}
    for bad in ({"proof": "max"}, {"rank": "hasard"}, {"one_per_target": "oui"}):
        with pytest.raises(store.FundError):
            selection.Policy.from_dict(bad)


def test_one_position_per_asset_keeps_its_best_ranked_horizon(conn, world):
    for horizon, dm_p in ((1, 0.03), (5, 0.001), (20, 0.02)):
        world.cell("MC.PA", horizon, dm_p=dm_p)

    out = selection.select_models(conn, selection.Policy(tier="large", one_per_target=True), TODAY)

    assert [(m["target"], m["horizon"]) for m in out["selected"]] == [("MC.PA", 5)]
    dupes = [c for c in out["excluded_cells"] if c["code"] == "duplicate"]
    assert sorted(c["horizon"] for c in dupes) == [1, 20] and all("horizon 5" in c["detail"] for c in dupes)


def test_the_score_ranks_a_calm_signal_before_one_that_pays_fees_every_other_day(conn, world):
    busy = _auc(conn, world.cell("AAA", 5, dm_p=0.001), 0.6)                  # meilleure p : en tête du classement par les preuves
    calm = _auc(conn, world.cell("BBB", 5, dm_p=0.04), 0.6)
    _holdout(conn, busy, [3, 0])                                              # une entrée toutes les deux séances
    _holdout(conn, calm, [3] * 20 + [0] * 20)                                 # une entrée toutes les quarante séances
    by_score = selection.Policy(tier="auc", rank="score")

    ranked = selection.select_models(conn, by_score, TODAY, trade_cost=signal_score.trade_cost(1.0, 200.0))["selected"]
    legacy = selection.select_models(conn, selection.Policy(tier="auc"), TODAY)["selected"]

    assert [m["target"] for m in legacy] == ["AAA", "BBB"]
    assert [m["target"] for m in ranked] == ["BBB", "AAA"]
    assert ranked[0]["score"] > ranked[1]["score"] and ranked[1]["score_detail"]["entries_per_year"] == pytest.approx(126)
    assert all(m["score"] is None for m in legacy)


def test_a_flat_signal_is_set_aside_instead_of_winning_with_a_zero_score(conn, world):
    """Le 29/11, avant ce filtre, AIG h20 (aucune séance à la hausse sur le holdout) passait en tête du CTO avec un score nul : sans gain ni
    frais, il battait tous les signaux dont les frais dépassent le gain estimé, et n'aurait jamais rien acheté."""
    never_up = _auc(conn, world.cell("AAA", 5), 0.6)
    trading = _auc(conn, world.cell("BBB", 5), 0.6)
    _holdout(conn, never_up, [0])
    _holdout(conn, trading, [3, 0])

    out = selection.select_models(conn, selection.Policy(tier="auc", rank="score"), TODAY, trade_cost=signal_score.trade_cost(1.0, 200.0))

    assert [m["target"] for m in out["selected"]] == ["BBB"] and out["selected"][0]["score"] < 0
    flat = next(c for c in out["excluded_cells"] if c["target"] == "AAA")
    assert flat["code"] == "flat" and flat["detail"].startswith("0 % des séances")


def test_a_model_without_a_readable_holdout_is_ranked_last_by_score(conn, world):
    scored = _auc(conn, world.cell("AAA", 5, dm_p=0.04), 0.6)
    _auc(conn, world.cell("BBB", 5, dm_p=0.001), 0.6)                        # pas de holdout dans la base
    _holdout(conn, scored, [3] * 10 + [0] * 10)

    ranked = selection.select_models(conn, selection.Policy(tier="auc", rank="score"), TODAY)["selected"]

    assert [(m["target"], m["score"] is None) for m in ranked] == [("AAA", False), ("BBB", True)]
    assert math.isfinite(ranked[0]["score"])


# --------------------------------------------------------------------------- la gamme

def test_the_full_range_crosses_three_proofs_and_four_horizon_bands_in_each_envelope(conn):
    rows = real_funds.setup(conn, today=TODAY, full_range=True)

    assert len(rows) == 24 and all(r["created"] for r in rows) and len({r["strategy_id"] for r in rows}) == 24
    names = [r["name"] for r in rows if r["kind"] == "PEA"]
    assert names[:3] == ["PEA Tous signaux", "PEA Significatifs", "PEA Robustes"]
    assert names[3:6] == ["PEA Tous signaux 1-3 j", "PEA Significatifs 1-3 j", "PEA Robustes 1-3 j"]
    assert {r["name"] for r in rows} == real_funds.all_names()
    by_name = {r["name"]: r["strategy_id"] for r in rows}
    robust_long = store.get_autopilot(conn, by_name["CTO Robustes 15-30 j"])["settings"]
    assert (robust_long["proof"], robust_long["horizons"], robust_long["cash_only"], robust_long["groups"]) == ("tested", [15, 20, 30], True, None)
    pea_short = store.get_autopilot(conn, by_name["PEA Significatifs 1-3 j"])["settings"]
    assert (pea_short["proof"], pea_short["horizons"], pea_short["cash_only"], pea_short["rank"], pea_short["one_per_target"]) == (
        "dm", [1, 2, 3], False, "score", True)
    for sid in by_name.values():
        fund = store.get_strategy(conn, sid)
        assert (fund["category"], fund["fee_flat"], fund["initial_capital"]) == ("real", 1.0, 5_000)

    again = real_funds.setup(conn, today=TODAY, full_range=True)
    assert not any(r["created"] for r in again) and len(store.list_strategies(conn)) == 24


def test_the_original_funds_take_the_new_settings_when_set_up_again(conn):
    first = real_funds.setup(conn, today=TODAY)
    store.set_autopilot(conn, first[1]["strategy_id"], {"enabled": True, "settings": {"tier": "auc", "allow_short": False}})   # réglages d'avant

    rows = real_funds.setup(conn, today=TODAY)

    assert [r["name"] for r in rows] == ["PEA Tous signaux", "CTO Tous signaux"] and not any(r["created"] for r in rows)
    cto = autopilot.Settings.from_dict(store.get_autopilot(conn, rows[1]["strategy_id"])["settings"])
    assert cto.cash_only and cto.selection.rank == "score" and cto.selection.one_per_target and cto.selection.proof == "none"
