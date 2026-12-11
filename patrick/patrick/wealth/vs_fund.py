"""Compte réel contre fonds simulé (FO19 du 25/11) : ce que le fonds aurait fait sur la même période que ce que l'on a vraiment fait.

Le rendement du compte est pondéré dans le temps (TWR : les versements et retraits ne comptent pas comme de la performance), celui du fonds
est sa valeur nette ; les deux partent de 100 à la première date qu'ils ont en commun. L'écart se lit avec prudence : le fonds est simulé
(frais estimés, aucune fiscalité), le compte est réel.
"""
from __future__ import annotations

import pandas as pd


def compare(twr_index: pd.Series | None, fund_points: list[dict]) -> dict | None:
    """`{start, end, account, fund, gap}` (rendements sur la période commune) ; None sans période commune d'au moins 5 séances."""
    if twr_index is None or not len(twr_index) or not fund_points:
        return None
    fund = pd.Series({pd.Timestamp(p["t"]): float(p["nav"]) for p in fund_points if p.get("nav")}).sort_index()
    acc = pd.Series(twr_index).dropna().sort_index()
    acc.index = pd.to_datetime(acc.index)
    start = max(acc.index.min(), fund.index.min())
    acc, fund = acc[acc.index >= start], fund[fund.index >= start]
    common = acc.index.intersection(fund.index)
    if len(common) < 5:
        return None
    a, f = acc.loc[common], fund.loc[common]
    ra, rf = float(a.iloc[-1] / a.iloc[0] - 1), float(f.iloc[-1] / f.iloc[0] - 1)
    return {"start": common[0].date().isoformat(), "end": common[-1].date().isoformat(), "account": ra, "fund": rf, "gap": ra - rf,
            "n": len(common), **monthly_gap(a, f)}


def monthly_gap(account: pd.Series, fund: pd.Series) -> dict:
    """D49 (200 idées, 2026-12-08) : l'écart mois par mois (rendement du compte moins celui du fonds, chacun de la dernière valeur du mois
    précédent -- ou du premier jour commun -- à la dernière du mois) et l'erreur de suivi annualisée (écart-type des écarts mensuels × √12,
    à partir de 3 mois). `{"months": [{month, account, fund, gap}], "tracking_error"}`."""
    a = account.groupby(account.index.to_period("M")).last()
    f = fund.groupby(fund.index.to_period("M")).last()
    a_prev = pd.concat([pd.Series([account.iloc[0]], index=[a.index[0] - 1]), a]).shift(1).iloc[1:]
    f_prev = pd.concat([pd.Series([fund.iloc[0]], index=[f.index[0] - 1]), f]).shift(1).iloc[1:]
    ra, rf = a / a_prev - 1, f / f_prev - 1
    months = [{"month": str(p), "account": float(ra[p]), "fund": float(rf[p]), "gap": float(ra[p] - rf[p])} for p in a.index]
    gaps = pd.Series([m["gap"] for m in months])
    te = float(gaps.std(ddof=1) * 12 ** 0.5) if len(gaps) >= 3 else None
    return {"months": months, "tracking_error": te}
