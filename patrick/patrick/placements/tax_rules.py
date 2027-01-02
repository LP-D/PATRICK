"""D'où vient chaque valeur fiscale par défaut des enveloppes : date d'effet, page officielle, date de relecture (AM35).

RP18 : valeurs de `YEAR`. `page` : date que la page officielle affiche elle-même (« Vérifié le… »). Une règle n'est donnée comme confirmée pour
`YEAR` que si cette date est de l'année ou après ; sinon la dernière valeur connue reste appliquée et l'interface dit « non vérifiée pour YEAR ».
`before` : valeur de l'année précédente, quand elle a changé.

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
PER_PAGE = SP + "vosdroits/F34982"
IMPOTS_PAGE = "https://www.impots.gouv.fr/particulier/lassurance-vie-et-le-pea-0"
URSSAF_CSG = "https://www.urssaf.fr/accueil/employeur/beneficier-exonerations/epargne-salariale/plans-epargne.html"
YEAR = 2027
CHECKED = "2027-01-01"
LAST_READ = "2026-12-23"                       # dernière relecture réussie d'IMPOTS_PAGE
# Date affichée par chaque page le jour de la relecture. `IMPOTS_PAGE` n'a pas pu être relue ce jour-là : aucune date.
PAGE_DATES = {PS_PAGE: "2027-01-01", AV_PAGE: "2027-01-01", CTO_PAGE: "2027-01-01", PEE_PAGE: "2027-01-01", PERCO_PAGE: "2027-01-01",
              PER_PAGE: "2027-01-01", PEA_PAGE: "2026-05-22"}


def _r(field: str, value, url: str, since: str | None = None, note: str | None = None, checked: str | None = CHECKED, before=None) -> dict:
    """`note` : clé de traduction d'une limite connue de la règle telle que l'outil l'applique."""
    page = PAGE_DATES.get(url)
    return {"field": field, "value": value, "url": url, "since": since, "note": note, "checked": checked, "page": page, "before": before,
            "confirmed": bool(checked and page and page >= f"{YEAR}-01-01")}


RULES: dict[str, list[dict]] = {
    "pee": [
        _r("abond_cap", 3912.0, PEE_PAGE, "2027-01-01", "pl_rule_note_match", before=3844.80),
        _r("abond_csg", 9.7, URSSAF_CSG, None, None, checked=None),
        _r("ps_exit", 18.6, PS_PAGE, "2026-01-01", "pl_rule_note_2018"),
        _r("years_threshold", 5, PEE_PAGE), _r("lock_years", 5, PEE_PAGE, None, "pl_rule_note_unlock"),
    ],
    "perco": [
        _r("abond_cap", 7824.0, PERCO_PAGE, "2027-01-01", "pl_rule_note_match", before=7689.60),
        _r("abond_csg", 9.7, URSSAF_CSG, None, None, checked=None),
        _r("ps_exit", 18.6, PERCO_PAGE, "2026-01-01"),
    ],
    "av": [
        _r("euro_ps", 17.2, PS_PAGE), _r("ps_exit", 17.2, PS_PAGE),
        _r("ir_before", 12.8, AV_PAGE, "2017-09-27", "pl_rule_note_av_old"),
        _r("ir_after", 7.5, AV_PAGE, "2017-09-27", "pl_rule_note_av_150"),
        _r("premium_cap", 150_000.0, AV_PAGE, "2017-09-27"), _r("ir_above", 12.8, AV_PAGE, "2017-09-27"),
        _r("years_threshold", 8, AV_PAGE), _r("allowance", 4600.0, AV_PAGE, None, "pl_rule_note_av_all"),
    ],
    "per": [
        _r("ps_exit", 18.6, PER_PAGE, "2026-01-01"), _r("ir_before", 12.8, PER_PAGE), _r("ir_after", 12.8, PER_PAGE),
        _r("deductible", True, PER_PAGE, None, "pl_rule_note_per_70"),
    ],
    "pea": [
        _r("ps_exit", 18.6, PS_PAGE, "2026-01-01", "pl_rule_note_2018"), _r("ir_before", 12.8, IMPOTS_PAGE, checked=LAST_READ), _r("ir_after", 0.0, PEA_PAGE),
        _r("years_threshold", 5, PEA_PAGE),
        _r("deposit_cap", 150_000.0, PEA_PAGE, None, "pl_rule_note_pea_cap"),
    ],
    "cto": [
        _r("ps_exit", 18.6, CTO_PAGE, "2026-01-01"), _r("ir_before", 12.8, CTO_PAGE), _r("ir_after", 12.8, CTO_PAGE),
    ],
    "none": [],
}


def rule(kind: str, field: str) -> dict | None:
    return next((r for r in RULES.get(kind, []) if r["field"] == field), None)
