"""Frais du RL comparés à ceux des fonds (AM37). Les constantes viennent de `fund/fees.py`, lu et jamais recopié : si un tarif y change,
la référence d'ici change avec lui et le test d'alignement le signale.

La référence est le coût médian par côté d'un ordre de taille ordinaire, en points de base du montant : action = commission proportionnelle
+ écart d'une grande capitalisation (le cas le moins cher) ; tout le reste = écart du CFD de sa classe. Les minimums en euros, la taille de
l'ordre et le change ne dépendent pas du signal et restent au fonds : le coût réel ne peut qu'être supérieur."""
from __future__ import annotations

from patrick.fund import fees, instruments


def reference_bps(symbol: str) -> tuple[str, float]:
    """(classe de frais, points de base par côté) de `symbol` dans les fonds."""
    fee_class = instruments.CFD_FEE_CLASS[instruments.classify_cfd_underlying(symbol)]
    if fee_class == "cfd_equity":
        return "equity", fees.EQUITY_COMMISSION_RATE * 1e4 + fees.SPREAD_MEDIAN_BPS["equity_large"]
    return fee_class, fees.SPREAD_MEDIAN_BPS[fee_class]


def cost_warning(symbol: str, cost_bps: float, slippage_bps: float) -> str | None:
    """Avertissement quand un run suppose des frais plus bas que les fonds : son gain ne se retrouverait pas une fois joué."""
    _, reference = reference_bps(symbol)
    assumed = float(cost_bps) + float(slippage_bps)
    if assumed >= reference - 1e-9:
        return None
    return (f"Frais supposés trop bas : {assumed:g} points de base par côté (centièmes de pour cent), contre {reference:g} au moins dans les fonds "
            "pour ce type d'instrument. Le résultat serait moins bon joué dans un fonds.")
