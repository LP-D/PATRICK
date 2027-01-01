"""Sensibilité du portefeuille à quatre facteurs de marché (IM8), chocs combinés, choc du VIX, stress inversé, et temps nécessaire pour solder chaque ligne (IM10). Page `/risque`."""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.analysis.risk_scenarios import reverse_stress

# clé, symbole, nature du mouvement (`ret` : rendement ; `diff` : variation du taux, en points), choc affiché
FACTORS = (("equities", "^GSPC", "ret", -0.20), ("rates", "^TNX", "diff", 1.0), ("dollar", "DX-Y.NYB", "ret", -0.10), ("oil", "CL=F", "ret", 0.30))
# Plusieurs facteurs à la fois : tailles choisies, dans les unités de `FACTORS`, pas mesurées sur une crise précise.
SCENARIOS = (("crash", {"equities": -0.30, "rates": -1.0, "dollar": 0.08, "oil": -0.35}),
             ("inflation", {"equities": -0.15, "rates": 2.0, "dollar": 0.05, "oil": 0.40}),
             ("dollar_down", {"equities": -0.10, "rates": 0.5, "dollar": -0.12, "oil": 0.10}))
VIX, VIX_SHOCK = "^VIX", 20.0
SYMBOLS = (*(symbol for _, symbol, _, _ in FACTORS), VIX)
REVERSE_LOSS, WEEKS_PER_MONTH = 0.10, 4
REVERSE_DOF = 4                     # loi de Student : la loi normale rend ces pertes bien trop rares (docs/research/quant-6-risque-2026-12-26.md)
MAX_WEEKS, MIN_WEEKS = 260, 104
HAC_LAGS = 4


def weekly(series: pd.Series, kind: str = "ret") -> pd.Series:
    """Mouvement d'un vendredi à l'autre. Hebdomadaire parce que les places ne ferment pas à la même heure : au jour le jour, une action
    européenne réagit au lendemain d'une séance américaine et son bêta paraît trop faible. Un prix nul ou négatif (pétrole, 20 avril 2020)
    n'a pas de rendement : les deux semaines touchées sont laissées vides."""
    s = series.dropna()
    w = s.resample("W-FRI").last()
    if kind == "diff":
        return w.diff()
    w = w.where(w > 0)
    return w / w.shift(1) - 1.0


def factor_shocks(series: dict[str, pd.Series], weights: dict[str, float], factor_prices: dict[str, pd.Series | None]) -> dict:
    """Bêtas du portefeuille aux facteurs (régression multiple, erreurs de Newey-West) et effet d'un choc sur chacun, les autres restant fixes.

    Les bêtas des lignes, multipliés par leurs poids, s'additionnent exactement au bêta du portefeuille : même échantillon, mêmes facteurs."""
    import statsmodels.api as sm

    found = [(k, s, kind, shock) for k, s, kind, shock in FACTORS if factor_prices.get(s) is not None and len(factor_prices[s])]
    missing = [k for k, s, _, _ in FACTORS if k not in {f[0] for f in found}]
    X = pd.DataFrame({k: weekly(factor_prices[s], kind) for k, s, kind, _ in found})
    Y = pd.DataFrame({s: weekly(v) for s, v in series.items()})
    both = pd.concat([X, Y], axis=1, join="inner").dropna().iloc[-MAX_WEEKS:] if found and series else pd.DataFrame()
    out: dict = {"available": False, "n": len(both), "needed": MIN_WEEKS, "missing": missing}
    if len(both) < MIN_WEEKS:
        return out
    X, Y = both[list(X.columns)], both[list(Y.columns)]
    design = sm.add_constant(X)
    w = np.array([weights[c] for c in Y.columns])
    fit = sm.OLS(Y.to_numpy() @ w, design).fit(cov_type="HAC", cov_kwds={"maxlags": HAC_LAGS})
    lines = np.linalg.lstsq(design.to_numpy(), Y.to_numpy(), rcond=None)[0][1:]                      # facteurs × lignes
    ci = fit.conf_int()
    rows = []
    for i, (key, symbol, kind, shock) in enumerate(found):
        lo, hi = sorted(shock * float(v) for v in ci.loc[key])
        rows.append({"key": key, "symbol": symbol, "kind": kind, "shock": shock, "beta": float(fit.params[key]), "beta_lo": float(ci.loc[key, 0]), "beta_hi": float(ci.loc[key, 1]),
                     "p": float(fit.pvalues[key]), "effect": shock * float(fit.params[key]), "effect_lo": lo, "effect_hi": hi,
                     "lines": sorted(({"symbol": s, "effect": float(shock * lines[i, j] * w[j])} for j, s in enumerate(Y.columns)), key=lambda e: e["effect"])})
    return {**out, "available": True, "r2": float(fit.rsquared), "start": str(both.index[0].date()), "end": str(both.index[-1].date()),
            "covered": float(w.sum()), "factors": rows, "scenarios": _scenarios(fit, list(X.columns)), "vix": _vix(Y @ w, factor_prices.get(VIX)),
            "reverse": reverse_stress(WEEKS_PER_MONTH * Y.cov(), dict(zip(Y.columns, w, strict=True)), REVERSE_LOSS, REVERSE_DOF) if float((Y @ w).std()) > 0 else None}


def _scenarios(fit, known: list[str]) -> list[dict]:
    """Effet de chaque scénario : somme des bêtas par les chocs, avec l'intervalle de cette somme (les bêtas sont corrélés entre eux).
    Un scénario dont un facteur manque n'est pas rendu : sans lui, ce ne serait plus le même."""
    out = []
    for key, moves in SCENARIOS:
        if not set(moves) <= set(known):
            continue
        test = fit.t_test(np.array([0.0, *(moves[k] for k in known)]))
        lo, hi = (float(v) for v in np.ravel(test.conf_int()))
        out.append({"key": key, "moves": moves, "effect": float(np.ravel(test.effect)[0]), "effect_lo": lo, "effect_hi": hi})
    return out


def _vix(portfolio: pd.Series, prices: pd.Series | None) -> dict | None:
    """Mouvement du portefeuille quand le VIX prend `VIX_SHOCK` points, seul dans la régression : le VIX monte parce que les actions baissent, cet
    effet recoupe donc le choc sur les actions et ne s'y ajoute pas."""
    import statsmodels.api as sm

    if prices is None or not len(prices):
        return None
    both = pd.concat([portfolio.rename("y"), weekly(prices, "diff").rename("x")], axis=1, join="inner").dropna()
    if len(both) < MIN_WEEKS:
        return None
    fit = sm.OLS(both["y"], sm.add_constant(both["x"])).fit(cov_type="HAC", cov_kwds={"maxlags": HAC_LAGS})
    lo, hi = sorted(VIX_SHOCK * float(v) for v in fit.conf_int().loc["x"])
    return {"shock": VIX_SHOCK, "effect": VIX_SHOCK * float(fit.params["x"]), "effect_lo": lo, "effect_hi": hi, "p": float(fit.pvalues["x"])}


# -------------------------------------------------------------------------------------------------------- liquidité (IM10)
PARTICIPATION = 0.10
VOLUME_DAYS = 20
HORIZONS = (1, 5, 20)


def average_volume(bars: pd.DataFrame | None, symbol: str) -> float | None:
    """Titres échangés par séance, moyenne des `VOLUME_DAYS` dernières. None si le volume manque ou est nul plus d'une séance sur deux
    (indices, devises, fonds sans cotation continue). Yahoo donne le volume des cryptomonnaies en monnaie : il est ramené en unités."""
    if bars is None or "volume" not in bars or not len(bars):
        return None
    last = bars.iloc[-VOLUME_DAYS:]
    vol = last["volume"].astype(float)
    if len(vol) < VOLUME_DAYS or (vol > 0).mean() <= 0.5:
        return None
    if "-" in symbol and symbol.rsplit("-", 1)[1] in ("USD", "EUR", "GBP", "USDT"):
        vol = vol / last["close"].astype(float)
    mean = float(vol.fillna(0.0).mean())
    return mean if np.isfinite(mean) and mean > 0 else None


def liquidity(rows: list[dict], prices, bars_of, participation: float = PARTICIPATION) -> dict:
    """Nombre de séances pour vendre chaque ligne sans dépasser `participation` du volume moyen, et part du portefeuille coté vendable en
    1, 5 et 20 séances. Le volume est celui de la place cotée seulement : une ligne traitée ailleurs aussi est plus liquide que cela."""
    out, total = [], 0.0
    for row in rows:
        value = float(row["value"])
        total += value
        price = prices(row["symbol"])
        adv = average_volume(bars_of(row["symbol"]), row["symbol"])
        last = float(price.iloc[-1]) if price is not None and len(price) else 0.0
        days = value / last / (adv * participation) if adv and last > 0 else None
        out.append({"symbol": row["symbol"], "value": value, "volume": adv, "volume_value": adv * last if adv else None, "days": days})
    out.sort(key=lambda r: (r["days"] is None, -(r["days"] or 0.0)))
    known = sum(r["value"] for r in out if r["days"] is not None)
    sold = {str(h): sum(r["value"] * min(1.0, h / r["days"]) if r["days"] else 0.0 for r in out) / total if total else None for h in HORIZONS}
    return {"available": bool(out), "participation": participation, "window": VOLUME_DAYS, "rows": out, "measured_share": known / total if total else None, "sold": sold}

