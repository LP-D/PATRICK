"""AM37 : les frais du RL ne sont pas plus doux que ceux des fonds, et un écart se voit."""
from __future__ import annotations

import pytest

from patrick.config import defaults as D
from patrick.fund import fees
from patrick.rl import costs


@pytest.mark.parametrize("symbol", ["AAPL", "^GSPC", "EURUSD=X", "GC=F"])
def test_the_default_costs_cover_what_a_fund_would_pay(symbol):
    default = D.DEFAULT_RL["cost_bps"] + D.DEFAULT_RL["slippage_bps"]
    assert default >= costs.reference_bps(symbol)[1] - 1e-9
    assert costs.cost_warning(symbol, D.DEFAULT_RL["cost_bps"], D.DEFAULT_RL["slippage_bps"]) is None


def test_the_reference_matches_the_fund_estimate_of_an_ordinary_order():
    """Médiane des frais tirés par le fonds, sans minimum ni change, pour un ordre petit devant le volume."""
    notional, n = 20_000.0, 801
    draws = sorted(fees.estimate_fees(fees.FeeContext("equity", notional, 1, "EUR", adv_notional_base=1e12), seed).total for seed in range(n))
    assert draws[n // 2] / notional * 1e4 == pytest.approx(costs.reference_bps("MC.PA")[1], rel=0.05)
    crypto = sorted(fees.estimate_fees(fees.FeeContext("cfd", 100.0, 1, "EUR", fee_class="cfd_crypto"), seed).total for seed in range(n))
    assert crypto[n // 2] / 100.0 * 1e4 == pytest.approx(costs.reference_bps("BTC-USD")[1], rel=0.08)


def test_a_fund_tariff_change_moves_the_reference(monkeypatch):
    monkeypatch.setitem(fees.SPREAD_MEDIAN_BPS, "cfd_index", 9.0)
    assert costs.reference_bps("^GSPC")[1] == 9.0 and "9" in costs.cost_warning("^GSPC", 5.0, 2.0)


def test_a_crypto_run_at_the_default_costs_is_flagged():
    text = costs.cost_warning("BTC-USD", 5.0, 2.0)
    assert "7 points" in text and "30" in text and costs.cost_warning("BTC-USD", 25.0, 5.0) is None
