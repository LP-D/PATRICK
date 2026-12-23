"""Chaînes FR/EN des boutons « Acheter » / « Vendre » d'une position (`templates/_wealth_trade.html`)."""
from __future__ import annotations


def _s(fr: str, en: str) -> dict[str, str]:
    return {"fr": fr, "en": en}


WEALTH_TRADE_STRINGS: dict[str, dict[str, str]] = {
    "wt_buy": _s("Acheter", "Buy"),
    "wt_sell": _s("Vendre", "Sell"),
    "wt_actions": _s("Opération", "Trade"),
    "wt_account": _s("Compte", "Account"),
    "wt_mode": _s("Saisir par", "Enter by"),
    "wt_by_quantity": _s("Quantité", "Quantity"),
    "wt_by_amount": _s("Montant", "Amount"),
    "wt_quantity": _s("Quantité", "Quantity"),
    "wt_nominal": _s("Nominal", "Nominal"),
    "wt_all": _s("Tout vendre", "Sell all"),
    "wt_price": _s("Prix unitaire (€)", "Unit price (€)"),
    "wt_price_bond": _s("Cours (% du nominal)", "Price (% of nominal)"),
    "wt_total": _s("Montant total hors frais (€)", "Total amount before fees (€)"),
    "wt_fees": _s("Frais (€)", "Fees (€)"),
    "wt_date": _s("Date", "Date"),
    "wt_save_buy": _s("Enregistrer l'achat", "Record the purchase"),
    "wt_save_sell": _s("Enregistrer la vente", "Record the sale"),
    "wt_note": _s("Enregistré dans PATRICK seulement : aucun ordre n'est envoyé.", "Recorded in PATRICK only: no order is sent."),
    "wt_r_quantity": _s("Quantité", "Quantity"),
    "wt_r_price": _s("Prix unitaire", "Unit price"),
    "wt_r_debit": _s("Total débité, frais compris", "Total debited, fees included"),
    "wt_r_credit": _s("Total crédité, frais déduits", "Total credited, net of fees"),
    "wt_r_held": _s("Quantité détenue après", "Quantity held after"),
    "wt_r_cash": _s("Liquidités du compte après", "Account cash after"),
}
