"""Chaînes FR/EN des pages Patrimoine ajoutées par le lot L (23/12). Les clés `wj_*` sont lues par `static/wealth.js` et
`static/wealth_charts.js` dans le bloc JSON `#wealth-i18n` de la page (gabarit `_wealth_i18n.html`), jamais par `i18n.js_strings`."""
from __future__ import annotations


def _s(fr: str, en: str) -> dict[str, str]:
    return {"fr": fr, "en": en}


WEALTH_STRINGS: dict[str, dict[str, str]] = {
    # ---- rendements (AM34, CO34)
    "pat_under_year": _s("moins d'un an d'historique : rendement de la période, non annualisé", "less than a year of history: return over the period, not annualised"),
    "pat_xirr_short": _s("Rendement de la période, pondéré par les capitaux : inclut le calendrier de tes apports. Moins d'un an d'historique, donc pas de taux annuel.",
                         "Return over the period, money-weighted: includes the timing of your contributions. Less than a year of history, so no annual rate."),
    "pat_xirr_why_too_few": _s("Pas de taux : aucun versement ni retrait daté sur ce compte.", "No rate: this account has no dated contribution or withdrawal."),
    "pat_xirr_why_no_outflow": _s("Pas de taux : aucun versement enregistré, seulement des retraits et une valeur finale.", "No rate: no contribution recorded, only withdrawals and a final value."),
    "pat_xirr_why_no_inflow": _s("Pas de taux : des versements, mais ni retrait ni valeur restante.", "No rate: contributions, but no withdrawal and no remaining value."),
    "pat_xirr_why_same_day": _s("Pas de taux : tous les flux sont du même jour, il faut au moins un jour écoulé.", "No rate: every flow is on the same day; at least one day must pass."),
    "pat_xirr_why_too_high": _s("Pas de taux : il dépasserait 1 000 % par an, ce qui arrive sur un compte de quelques jours.", "No rate: it would exceed 1,000% a year, which happens on an account a few days old."),
    "pat_xirr_why_too_low": _s("Pas de taux : la perte annualisée dépasserait 99,99 %, ce qui arrive sur un compte de quelques jours.", "No rate: the annualised loss would exceed 99.99%, which happens on an account a few days old."),
    "pat_xirr_why_several_signs": _s("Pas de taux unique : versements et retraits alternent, l'équation a zéro ou plusieurs solutions.", "No single rate: contributions and withdrawals alternate, so the equation has no solution or several."),
    # ---- taux de change (CO33)
    "pat_fx_tag": _s("change J-{n}", "FX D-{n}"),
    "pat_fx_tip": _s("Cours converti avec le taux de change du {d}, plus ancien de {n} jour(s) que le cours.", "Price converted at the exchange rate of {d}, {n} day(s) older than the price."),
    "pat_fx_tag_later": _s("change postérieur", "later FX"),
    "pat_fx_tip_later": _s("Aucun taux de change connu à la date du cours : conversion au premier taux suivant, celui du {d}.", "No exchange rate known on the price date: converted at the next one, from {d}."),
    # ---- doublons et saisie (AM33, AM32)
    "pat_dup_tag": _s("doublon possible", "possible duplicate"),
    "pat_dup_tip": _s("Même jour, même type, même titre, même quantité et même montant qu'un autre mouvement de ce compte.", "Same day, type, asset, quantity and amount as another transaction of this account."),
    "wj_dup_confirm": _s("Un mouvement identique existe déjà le {d} ({what}). Enregistrer quand même ?", "An identical transaction already exists on {d} ({what}). Save anyway?"),
    "wj_dup_save": _s("Enregistrer quand même", "Save anyway"),
    "wj_last_trade": _s("Dernier mouvement de ce type sur ce titre, le {d} : {what}.", "Last transaction of this type on this asset, on {d}: {what}."),
    "wj_last_use": _s("Reprendre dans les champs vides", "Fill the empty fields"),
}

WEALTH_JS_KEYS: tuple[str, ...] = tuple(k for k in WEALTH_STRINGS if k.startswith("wj_"))
