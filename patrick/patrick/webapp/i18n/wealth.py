"""Chaînes FR/EN des pages Patrimoine ajoutées par le lot L (23/12). Les clés `wj_*` sont lues par `static/wealth.js` et
`static/wealth_charts.js` dans le bloc JSON `#wealth-i18n` de la page (gabarit `_wealth_i18n.html`), jamais par `i18n.js_strings`."""
from __future__ import annotations


def _s(fr: str, en: str) -> dict[str, str]:
    return {"fr": fr, "en": en}


WEALTH_STRINGS: dict[str, dict[str, str]] = {
    # ---- rendements (AM34, CO34)
    "pat_under_year": _s("moins d'un an d'historique : rendement de la période, non annualisé", "less than a year of history: return over the period, not annualised"),
    "pat_mwr_l": _s("Rendement pondéré par les capitaux", "Money-weighted return"),
    "pat_xirr_short": _s("Sur la période, pas par an : moins d'un an d'historique.", "Over the period, not per year: less than a year of history."),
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
    # ---- deux rendements (QT39)
    "pat_gap_h": _s("Deux façons de mesurer le rendement", "Two ways to measure the return"),
    "pat_gap_twr": _s("Pondéré par le temps (TWR)", "Time-weighted (TWR)"),
    "pat_gap_mwr": _s("Pondéré par les capitaux", "Money-weighted"),
    "pat_gap_diff": _s("Écart", "Gap"),
    "pat_gap_twr_rel": _s("Le rendement des placements, quels que soient les versements.", "What the investments returned, whatever the contributions."),
    "pat_gap_mwr_rel": _s("Le rendement de l'argent réellement investi, dates de versement comprises. Sur la même période, sans annualiser.",
                          "What the money actually invested returned, contribution dates included. Same period, not annualised."),
    "pat_gap_small": _s("Les deux mesures coïncident presque : les dates des versements ont peu joué.", "Both measures nearly match: the contribution dates mattered little."),
    "pat_gap_neg": _s("Les versements ont pesé : plus de capital était investi pendant les périodes les moins favorables.", "Contributions weighed on the result: more capital was invested during the weaker periods."),
    "pat_gap_pos": _s("Les dates des versements ont aidé : plus de capital était investi pendant les périodes les plus favorables.", "The contribution dates helped: more capital was invested during the stronger periods."),
    "pat_gap_flow": _s("Plus gros flux après l'ouverture : {a} le {d}. Placements avant : {b} ; après : {c}.", "Largest flow after opening: {a} on {d}. Investments before: {b}; after: {c}."),
    # ---- plus-values par année (IM31)
    "pat_gain_h": _s("Plus-values par année et par enveloppe", "Gains by year and account type"),
    "pat_gain_year": _s("Année", "Year"),
    "pat_gain_partial": _s("en cours", "to date"),
    "pat_gain_realized": _s("Réalisées", "Realised"),
    "pat_gain_income": _s("Revenus encaissés", "Income received"),
    "pat_gain_latent": _s("Latentes en fin d'année", "Unrealised at year end"),
    "pat_gain_foot": _s("Réalisées : ventes au prix de revient moyen, frais compris. Latentes : un niveau à date, à ne pas additionner d'une année à l'autre. Avant tout impôt.",
                        "Realised: sales against the average cost, fees included. Unrealised: a level at a date, not to be added across years. Before any tax."),
    # ---- échéancier (IM32)
    "pat_sched_h": _s("Échéancier des 12 prochains mois", "Next 12 months' schedule"),
    "pat_sched_none": _s("Rien d'attendu : ni coupon, ni échéance, ni dividende encaissé depuis un an.", "Nothing expected: no coupon, no maturity, no dividend received over the past year."),
    "pat_sched_coupon": _s("Coupon", "Coupon"),
    "pat_sched_redemption": _s("Remboursement", "Redemption"),
    "pat_sched_term_deposit": _s("Dépôt à terme : capital et intérêts", "Term deposit: principal and interest"),
    "pat_sched_recorded": _s("Mouvement déjà saisi", "Already recorded"),
    "pat_sched_dividend": _s("Dividende", "Dividend"),
    "pat_sched_estimated": _s("estimé", "estimated"),
    "pat_sched_foot": _s("Certain : {c}. Estimé : {e}, soit les dividendes des 12 derniers mois reconduits pour la quantité détenue ; aucun n'est annoncé.",
                         "Certain: {c}. Estimated: {e}, i.e. the past 12 months' dividends repeated for the quantity held; none is announced."),
    # ---- taux (QT40)
    "pat_rate_h": _s("Sensibilité aux taux", "Interest-rate sensitivity"),
    "pat_rate_dur": _s("Duration modifiée", "Modified duration"),
    "pat_rate_years": _s("{n} ans", "{n} years"),
    "pat_rate_dur_rel": _s("Baisse en % du prix des obligations pour un point de hausse des taux ; {w} rapportée à tout le patrimoine.", "Percentage fall in bond prices for a one-point rise in rates; {w} over the whole wealth."),
    "pat_rate_cvx": _s("Convexité", "Convexity"),
    "pat_rate_cvx_rel": _s("Corrige la duration quand le mouvement est grand : elle réduit la perte et augmente le gain.", "Corrects the duration for large moves: it reduces the loss and increases the gain."),
    "pat_rate_up": _s("Si les taux montent d'un point", "If rates rise by one point"),
    "pat_rate_down": _s("Si les taux baissent d'un point", "If rates fall by one point"),
    "pat_rate_shock_rel": _s("Variation estimée de la valeur des obligations, toutes échéances déplacées ensemble.", "Estimated change in bond value, all maturities moving together."),
    "pat_rate_cover": _s("Obligations détenues en direct : {v}, {s} du total. Les fonds obligataires ne sont pas comptés, faute d'échéance connue.", "Bonds held directly: {v}, {s} of the total. Bond funds are not counted: their maturity is unknown."),
    "pat_rate_unknown": _s("Sans coupon connu, donc hors calcul : {v}.", "Without a known coupon, hence left out: {v}."),
    "pat_rate_dat": _s("Dépôts à terme : {v}, valeur contractuelle qui ne bouge pas avec les taux.", "Term deposits: {v}, a contractual value that does not move with rates."),
    # ---- derniers cours connus puis actualisation (RA30)
    "pat_known": _s("Derniers cours connus, le plus ancien du {d}. Actualisation en cours…", "Last known prices, the oldest from {d}. Refreshing…"),
    "pat_known_none": _s("Cours pas encore téléchargés : prix des transactions en attendant. Actualisation en cours…", "Prices not downloaded yet: transaction prices meanwhile. Refreshing…"),
    "pat_known_failed": _s("Certains cours n'ont pas pu être actualisés : le dernier connu, ou à défaut le prix de la transaction, est utilisé.",
                           "Some prices could not be refreshed: the last known one, or failing that the transaction price, is used."),
    "pat_known_link": _s("Actualiser les cours", "Refresh the prices"),
    "wj_fresh_done": _s("Cours actualisés.", "Prices refreshed."),
    "wj_fresh_error": _s("Actualisation impossible : la page garde les derniers cours connus.", "Refresh failed: the page keeps the last known prices."),
    # ---- évolution par enveloppe (AF36)
    "pat_prec_h": _s("Épargne de précaution", "Emergency savings"),
    "pat_prec_available": _s("Épargne disponible (€)", "Available savings (€)"), "pat_prec_monthly": _s("Dépenses par mois (€)", "Monthly spending (€)"),
    "pat_prec_note": _s("Le premier montant reprend vos livrets réels ; modifiez-le pour compter autre chose. Ni intérêts ni hausse des prix ne sont ajoutés. Les dépenses saisies restent dans ce navigateur.",
                        "The first amount is your real savings accounts; change it to count something else. Neither interest nor price rises are added. The spending you enter stays in this browser."),
    "wj_prec_empty": _s("Saisissez vos dépenses mensuelles pour voir la durée couverte.", "Enter your monthly spending to see how long it lasts."),
    "wj_prec_months": _s("{m} mois de dépenses couverts", "{m} months of spending covered"),
    "wj_prec_years": _s("{m} mois de dépenses couverts, soit {y} ans", "{m} months of spending covered, or {y} years"),
    "pat_stack_h": _s("Évolution par enveloppe", "History by account type"),
    "pat_stack_aria": _s("Valeur des comptes réels empilée par enveloppe", "Value of the real accounts stacked by account type"),
    "pat_stack_none": _s("Pas encore assez de jours pour tracer une évolution.", "Not enough days yet to draw a history."),
    "wj_stack_total": _s("Total", "Total"),
    # ---- versements et gains (AF37)
    "pat_leg_gains": _s("Gains (valeur moins apports)", "Gains (value minus contributions)"),
    # ---- rapprochement d'un relevé (IM29)
    "wj_rec_h": _s("Rapprochement avec les mouvements saisis", "Reconciliation with recorded transactions"),
    "wj_rec_period": _s("Relevé du {a} au {b} : {n} mouvement(s) identique(s).", "Statement from {a} to {b}: {n} identical transaction(s)."),
    "wj_rec_ok": _s("Aucun écart.", "No difference."),
    "wj_rec_missing": _s("Dans le relevé, pas dans le compte", "In the statement, not in the account"),
    "wj_rec_extra": _s("Dans le compte, pas dans le relevé", "In the account, not in the statement"),
    "wj_rec_duplicates": _s("Saisi plusieurs fois", "Recorded more than once"),
    "wj_rec_date_gaps": _s("Même mouvement, date différente", "Same transaction, different date"),
    "wj_rec_gaps": _s("Quantité, montant ou titre différent", "Different quantity, amount or asset"),
    "wj_rec_versus": _s("relevé : {a} · compte : {b}", "statement: {a} · account: {b}"),
    "wj_rec_note": _s("Lecture seule : rien n'est corrigé ni supprimé.", "Read only: nothing is corrected or deleted."),
    # ---- opérations sur titres (IM30)
    "pat_ca_h": _s("Opérations sur titres", "Corporate actions"),
    "pat_ca_hint": _s("Changement de symbole, fusion, scission ou division d'un titre détenu. Le coût d'achat est conservé et seules les espèces reçues comptent comme un gain. Ratio, part du coût et fiscalité : à vérifier sur l'avis d'opéré.",
                      "Symbol change, merger, spin-off or split of a holding. The purchase cost is kept and only cash received counts as a gain. Check the ratio, cost share and tax treatment on your broker's notice."),
    "pat_ca_rename": _s("Changement de symbole", "Symbol change"), "pat_ca_merger": _s("Fusion", "Merger"),
    "pat_ca_spinoff": _s("Scission", "Spin-off"), "pat_ca_split": _s("Division ou regroupement", "Split or reverse split"),
    "pat_ca_date": _s("Date d'effet", "Effective date"), "pat_ca_new": _s("Nouveau symbole", "New symbol"),
    "pat_ca_ratio": _s("Titres reçus pour un détenu", "Shares received per share held"),
    "pat_ca_share": _s("Part du coût transférée (%)", "Share of cost transferred (%)"),
    "pat_ca_cash": _s("Espèces par titre (€)", "Cash per share (€)"), "pat_ca_save": _s("Enregistrer l'opération", "Save the action"),
    "pat_ca_none": _s("Aucune opération enregistrée.", "No corporate action recorded."),
    "pat_ca_del": _s("Supprimer cette opération ? Les positions seront recalculées sans elle.", "Delete this action? Positions will be recomputed without it."),
    "wj_ca_line": _s("{q} {s} (coût {c})", "{q} {s} (cost {c})"),
    "wj_ca_preview": _s("Avant : {b}. Après : {a}.", "Before: {b}. After: {a}."),
    "wj_ca_cash": _s("Espèces reçues : {c}.", "Cash received: {c}."),
    "wj_last_use": _s("Reprendre dans les champs vides", "Fill the empty fields"),
}

WEALTH_JS_KEYS: tuple[str, ...] = tuple(k for k in WEALTH_STRINGS if k.startswith("wj_"))
