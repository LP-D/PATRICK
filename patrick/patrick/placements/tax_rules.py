"""D'où vient chaque valeur fiscale par défaut des enveloppes : date d'effet, page officielle, date de relecture (AM35).

`checked` : jour où la valeur a été relue sur la page `url`. `None` : la règle est appliquée mais la valeur n'a pas pu être relue sur une page
officielle, l'interface l'affiche alors comme non vérifiée. `since` : date d'effet quand la page la donne, sinon `None`. Les frais, le taux
d'abondement et le taux marginal d'imposition n'y sont pas : ils dépendent du contrat et de la personne, pas d'une règle.

Une loi de finances change ces valeurs presque chaque année : relire les pages, puis mettre à jour `envelopes.ENVELOPES` ET cette table
(`tests/placements/test_placements_rules.py` vérifie qu'elles disent la même chose).
"""
from __future__ import annotations

SP = "https://www.service-public.gouv.fr/particuliers/"
PS_PAGE = SP + "vosdroits/F2329"
AV_PAGE = SP + "vosdroits/F35006/0_4?idFicheParent=F22414"
CTO_PAGE = SP + "vosdroits/F21618"
PEE_PAGE = SP + "vosdroits/F2142"
PERCO_PAGE = SP + "vosdroits/F10260"
PEA_PAGE = SP + "vosdroits/F2385"
PER_NEWS = SP + "actualites/A18841"
PER_PAGE = SP + "vosdroits/F34982"
IMPOTS_PAGE = "https://www.impots.gouv.fr/particulier/lassurance-vie-et-le-pea-0"
URSSAF_CSG = "https://www.urssaf.fr/accueil/employeur/beneficier-exonerations/epargne-salariale/plans-epargne.html"
CHECKED = "2026-12-23"


def _r(field: str, value, url: str, since: str | None = None, note: str | None = None, checked: str | None = CHECKED) -> dict:
    """`note` : clé de traduction d'une limite connue de la règle telle que l'outil l'applique."""
    return {"field": field, "value": value, "url": url, "since": since, "note": note, "checked": checked}


RULES: dict[str, list[dict]] = {
    "pee": [
        _r("abond_cap", 3844.80, PEE_PAGE, "2026-01-01", "pl_rule_note_match"),
        _r("abond_csg", 9.7, URSSAF_CSG, None, None, checked=None),
        _r("ps_exit", 18.6, PS_PAGE, "2026-01-01", "pl_rule_note_2018"),
        _r("years_threshold", 5, PEE_PAGE), _r("lock_years", 5, PEE_PAGE, None, "pl_rule_note_unlock"),
    ],
    "perco": [
        _r("abond_cap", 7689.60, PERCO_PAGE, "2026-01-01", "pl_rule_note_match"),
        _r("abond_csg", 9.7, URSSAF_CSG, None, None, checked=None),
        _r("ps_exit", 18.6, PERCO_PAGE, "2026-01-01"),
    ],
    "av": [
        _r("euro_ps", 17.2, IMPOTS_PAGE), _r("ps_exit", 17.2, IMPOTS_PAGE),
        _r("ir_before", 12.8, AV_PAGE, "2017-09-27", "pl_rule_note_av_old"),
        _r("ir_after", 7.5, AV_PAGE, "2017-09-27", "pl_rule_note_av_150"),
        _r("premium_cap", 150_000.0, AV_PAGE, "2017-09-27"), _r("ir_above", 12.8, AV_PAGE, "2017-09-27"),
        _r("years_threshold", 8, AV_PAGE), _r("allowance", 4600.0, AV_PAGE, None, "pl_rule_note_av_all"),
    ],
    "per": [
        _r("ps_exit", 18.6, PER_NEWS, "2026-01-01"), _r("ir_before", 12.8, PER_PAGE), _r("ir_after", 12.8, PER_PAGE),
        _r("deductible", True, PER_NEWS, None, "pl_rule_note_per_70"),
    ],
    "pea": [
        _r("ps_exit", 18.6, IMPOTS_PAGE, "2026-01-01"), _r("ir_before", 12.8, IMPOTS_PAGE), _r("ir_after", 0.0, IMPOTS_PAGE),
        _r("years_threshold", 5, IMPOTS_PAGE),
        _r("deposit_cap", 150_000.0, PEA_PAGE, None, "pl_rule_note_pea_cap"),
    ],
    "cto": [
        _r("ps_exit", 18.6, CTO_PAGE, "2026-01-01"), _r("ir_before", 12.8, CTO_PAGE), _r("ir_after", 12.8, CTO_PAGE),
    ],
    "none": [],
}


def rule(kind: str, field: str) -> dict | None:
    return next((r for r in RULES.get(kind, []) if r["field"] == field), None)
