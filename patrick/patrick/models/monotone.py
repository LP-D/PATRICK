"""AM30 : signes imposés aux arbres de l'objectif « valeur exacte », pour les seules variables dont le sens économique est documenté.

Un arbre contraint ne peut plus apprendre qu'une prime de terme élevée annonce un rendement plus FAIBLE : sur peu de données, cela retire
une façon de surapprendre. La table est volontairement courte. Une variable absente reste libre, une interaction aussi. Les objectifs de
classes ne sont pas concernés : contraindre quatre classes ordonnées demanderait une contrainte par classe que les bibliothèques n'offrent pas.

`RobustScaler` divise par une échelle positive : le signe survit à la mise à l'échelle."""
from __future__ import annotations

import re

from patrick.data.session_calendar import classify_asset_class
from patrick.data.sources.yfinance_source import clean_symbol

# (motif, variable de la cible elle-même ?, actions seulement ?, signe, source)
SIGNS: tuple[tuple[str, bool, bool, int, str], ...] = (
    (r"_lc_mom_12_1", True, False, 1, "Jegadeesh et Titman (1993) ; Moskowitz, Ooi et Pedersen (2012) : tendance sur 12 mois sans le dernier"),
    (r"_xmkt_vrp\w*", True, True, 1, "Bollerslev, Tauchen et Zhou (2009) : prime de variance"),
    (r"_mx_varprem(_log|_z)?", True, True, 1, "Bollerslev, Tauchen et Zhou (2009) : prime de variance"),
    (r"_mx_amihud_\d+d", True, True, 1, "Amihud (2002) : prime d'illiquidité"),
    (r"T10Y2Y_Spread|T10Y3M_Spread", False, True, 1, "Fama et French (1989) : prime de terme"),
    (r"HY_OAS|IG_OAS|Baa_10Y_Spread|Aaa_10Y_Spread", False, True, 1, "Fama et French (1989) : prime de défaut"),
)


def signs_for(names: list[str], target_symbol: str, target_source: str = "yfinance") -> list[int]:
    """Signe imposé à chaque variable (0 = libre), dans l'ordre de `names`."""
    if target_source == "fred":
        return [0] * len(names)
    target = clean_symbol(target_symbol)
    equity = classify_asset_class(target_symbol, target_source).startswith("equities_")
    rules = [(re.compile((re.escape(target) if own else "") + f"(?:{pattern})"), sign)
             for pattern, own, equity_only, sign, _source in SIGNS if equity or not equity_only]
    return [next((sign for rule, sign in rules if rule.fullmatch(name)), 0) for name in names]


def constraint_params(algo: str, signs: list[int] | None) -> dict:
    """Arguments du régresseur `algo` ; `{}` quand aucun signe n'est imposé ou que l'algorithme ne sait pas les tenir (`GradientBoosting`)."""
    if not signs or not any(signs):
        return {}
    if algo == "XGBoost":
        return {"monotone_constraints": tuple(signs)}
    if algo in ("LightGBM", "CatBoost"):
        return {"monotone_constraints": list(signs)}
    return {"monotonic_cst": list(signs)} if algo == "RandomForest" else {}
