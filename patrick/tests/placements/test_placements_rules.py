"""Règles fiscales datées et sourcées (AM35), frais face au rendement attendu (CO35), coût des frais mois par mois (AF39)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.placements import envelopes, projection, tax_rules
from patrick.wealth import ledger

CONTRACT_FIELDS = {"entry_fee", "mgmt_fee", "abond_rate", "tmi_in", "tmi_out"}      # propres au contrat ou à la personne, pas des règles


def test_every_default_tax_value_has_a_dated_rule_with_the_same_value():
    for kind, env in envelopes.ENVELOPES.items():
        rules = {r["field"]: r for r in tax_rules.RULES.get(kind, [])}
        for field, value in env.items():
            if kind == "none" or field in CONTRACT_FIELDS or not value:
                continue
            assert field in rules, f"{kind}.{field} sans source"
        for field, r in rules.items():
            if field in env:
                assert r["value"] == env[field], f"{kind}.{field}"
            assert r["url"].startswith("https://www.") and any(d in r["url"] for d in ("service-public.gouv.fr", "impots.gouv.fr", "legifrance.gouv.fr", "urssaf.fr"))
            assert r["checked"] is None or r["checked"] >= "2026-12-23"


def test_a_rule_is_only_confirmed_for_2027_when_its_official_page_says_so():
    """RP18 : plafonds d'abondement 2027 (8 % et 16 % du plafond de la sécurité sociale, 48 900 €), ancienne valeur gardée ; page de 2026 : « non vérifiée »."""
    assert (tax_rules.rule("pee", "abond_cap")["value"], tax_rules.rule("pee", "abond_cap")["before"]) == (3912.0, 3844.8)
    assert (tax_rules.rule("perco", "abond_cap")["value"], tax_rules.rule("perco", "abond_cap")["before"]) == (7824.0, 7689.6)
    for kind, rules in tax_rules.RULES.items():
        for r in rules:
            assert r["confirmed"] == (r["page"] is not None and r["page"] >= "2027-01-01" and r["checked"] is not None), (kind, r["field"])
    assert not tax_rules.rule("pea", "deposit_cap")["confirmed"] and not tax_rules.rule("pea", "ir_before")["confirmed"] and tax_rules.rule("av", "ps_exit")["confirmed"]


def test_the_pea_rules_of_the_ledger_are_the_sourced_ones():
    rules = {r["field"]: r["value"] for r in tax_rules.RULES["pea"]}
    assert rules["deposit_cap"] == ledger.PEA_DEPOSIT_CAP_EUR and rules["years_threshold"] == 5


@pytest.fixture
def panel():
    rng = np.random.default_rng(3)
    idx = pd.date_range("2010-01-31", periods=120, freq="ME")
    return pd.DataFrame({"a": rng.normal(0.001, 0.02, 120), "b": rng.normal(0.0008, 0.01, 120), "m": 0.0005}, index=idx)


W = pd.Series({"a": 0.5, "b": 0.3, "m": 0.2})


def test_fees_above_the_expected_return_are_reported(panel):
    contrib = envelopes.contributions({"initial": 10_000})
    dear = projection.project(panel, W, [], envelopes.normalise("av", {"mgmt_fee": 2.0, "entry_fee": 3.0}), contrib, 10, target_annual=0.02, n=200)["fee_check"]
    assert dear["annual_fee"] == pytest.approx(0.02 + 0.03 / 10) and dear["expected"] == 0.02 and dear["exceeds"] is True
    cheap = projection.project(panel, W, [], envelopes.normalise("av"), contrib, 10, target_annual=0.02, n=200)["fee_check"]
    assert cheap["annual_fee"] == pytest.approx(0.006) and cheap["exceeds"] is False
    # le fonds en euros ne supporte pas les frais de gestion de l'enveloppe ; des versements étalés amortissent les frais d'entrée moins longtemps
    euro = projection.project(panel, W, ["m"], envelopes.normalise("av"), contrib, 10, target_annual=0.02, n=200)["fee_check"]
    assert euro["annual_fee"] == pytest.approx(0.006 * 0.8)
    spread = projection.fee_check(envelopes.normalise("av", {"mgmt_fee": 0.0, "entry_fee": 1.0}), envelopes.contributions({"initial": 0, "monthly": 100}), 10, 0.0, 0.02)
    assert 0.01 / 5.1 < spread["annual_fee"] < 0.01 / 4.9


def test_the_cost_of_fees_builds_up_month_by_month_to_the_final_shortfall(panel):
    contrib = envelopes.contributions({"initial": 10_000, "monthly": 100})
    out = projection.project(panel, W, [], envelopes.normalise("av"), contrib, 5, n=300)
    cost = out["fee_cost"]
    assert len(cost) == len(out["fan"]["p50"]) == 61 and cost[0] == 0
    assert cost[-1] == pytest.approx(out["fee_drag_median"], abs=0.02) and cost[-1] > cost[24] > cost[6] > 0
    free = projection.project(panel, W, [], envelopes.normalise("cto"), contrib, 5, n=300)
    assert free["fee_cost"] is None and free["fee_check"]["annual_fee"] == 0


def test_shared_paths_give_the_same_projection_in_every_wrapper(panel):
    """OP36 : tirer les trajectoires une fois pour toutes les enveloppes ne change aucun chiffre."""
    contrib = envelopes.contributions({"initial": 5_000, "monthly": 150, "goal": 30_000})
    shared = projection.draw_paths(panel, W, ["m"], 10, 0.03, n=400)
    for kind in envelopes.ENVELOPES:
        env = envelopes.normalise(kind)
        assert projection.project(panel, W, ["m"], env, contrib, 10, 0.03, n=400, paths=shared) == projection.project(panel, W, ["m"], env, contrib, 10, 0.03, n=400)


def test_exit_tax_on_all_paths_matches_the_path_by_path_rule():
    rng = np.random.default_rng(0)
    gains, taxed = rng.normal(5_000, 9_000, 300), np.abs(rng.normal(0, 800, 300))
    for kind in envelopes.ENVELOPES:
        env = envelopes.normalise(kind)
        for years, couple in ((3, False), (9, True)):
            one = [envelopes.exit_tax(g, 20_000.0, years, env, t, couple)["total"] for g, t in zip(gains, taxed, strict=True)]
            assert envelopes.exit_tax_paths(gains, 20_000.0, years, env, taxed, couple).tolist() == one


def test_life_insurance_above_150_000_euros_of_premiums_is_taxed_pro_rata():
    """Suite 4 de la vague 4 : au-delà de 150 000 € de primes, la part des gains au prorata passe de 7,5 % à 12,8 %."""
    av = envelopes.normalise("av")
    assert envelopes.exit_tax(50_000, 150_000, 9, av)["ir"] == pytest.approx((50_000 - 4_600) * 0.075)              # au seuil : inchangé
    # 300 000 € versés, 100 000 € de gains : la moitié à 7,5 % (abattement déduit), l'autre à 12,8 %
    assert envelopes.exit_tax(100_000, 300_000, 9, av)["ir"] == pytest.approx((50_000 - 4_600) * 0.075 + 50_000 * 0.128)
    assert envelopes.exit_tax(100_000, 300_000, 5, av)["ir"] == pytest.approx(100_000 * 0.128)                      # avant 8 ans : 12,8 % sur tout
    # primes des autres contrats : le seuil est déjà consommé, l'abattement s'impute alors sur les gains à 12,8 %
    other = envelopes.normalise("av", {"other_premiums": 150_000})
    assert envelopes.exit_tax(10_000, 50_000, 9, other)["ir"] == pytest.approx((10_000 - 4_600) * 0.128)
    half = envelopes.normalise("av", {"other_premiums": 125_000})
    assert envelopes.exit_tax(6_000, 50_000, 9, half)["ir"] == pytest.approx((3_000 - 1_600) * 0.128)               # 3 000 € effacés, reste 1 600 €
    rng = np.random.default_rng(1)
    gains = rng.normal(40_000, 60_000, 200)
    one = [envelopes.exit_tax(g, 400_000.0, 9, av, 0.0, True)["total"] for g in gains]
    assert envelopes.exit_tax_paths(gains, 400_000.0, 9, av, np.zeros(200), True).tolist() == one
