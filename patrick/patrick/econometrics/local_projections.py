"""Projections locales de Jordà (2005) (VO17) : réponse cumulée d'un actif, h périodes après un choc.

    y_{t+h} - y_{t-1} = a_h + b_h choc_t + contrôles retardés + u_{t+h}

Une régression par horizon, sans supposer que le système est un VAR. Le choc est l'innovation de la variable d'impulsion : ses retards et ceux de tous les
contrôles sont dans la régression. Erreurs de Newey-West à h + 1 retards : les fenêtres se recouvrent. Un coefficient décrit une association datée, pas une
cause : un choc de pétrole n'est pas séparé ici de la nouvelle qui l'a produit.
"""
from __future__ import annotations

import warnings

import numpy as np
import pandas as pd

from patrick.econometrics.sample_size import require

MIN_OBS = 120


def local_projection(response: pd.Series, impulse: pd.Series, *, controls: pd.DataFrame | None = None, horizons: int = 12, lags: int = 4,
                     cumulative: bool = True, level: float = 0.90) -> dict:
    """`response`, `impulse`, `controls` : variations stationnaires (rendements, différences). `cumulative` : réponse du NIVEAU (somme des variations de t à
    t+h). Le choc est ramené à un écart-type de son innovation. `joint_p` : aucune réponse à aucun horizon (Bonferroni, prudent)."""
    import statsmodels.api as sm
    from scipy.stats import norm

    frame = pd.concat([pd.Series(response).rename("__y__"), pd.Series(impulse).rename("__x__"), *([controls] if controls is not None else [])], axis=1)
    frame = frame.replace([np.inf, -np.inf], np.nan).dropna()
    require(len(frame), MIN_OBS + horizons, "des projections locales")
    if float(frame["__x__"].std()) == 0 or float(frame["__y__"].std()) == 0:
        raise ValueError("Réponse ou impulsion constante : rien à projeter.")
    W = pd.concat({f"l{k}": frame.shift(k) for k in range(1, lags + 1)}, axis=1)
    W.columns = [f"{a}_{b}" for a, b in W.columns]
    W = sm.add_constant(W)
    ok = W.notna().all(axis=1)
    x = frame.loc[ok, "__x__"]
    beta = np.linalg.lstsq(W[ok].to_numpy(), x.to_numpy(), rcond=None)[0]
    unit = float(np.std(x.to_numpy() - W[ok].to_numpy() @ beta, ddof=W.shape[1]))
    z = float(norm.ppf(0.5 + level / 2))
    rows = []
    for h in range(horizons + 1):
        target = frame["__y__"].rolling(h + 1).sum().shift(-h) if cumulative else frame["__y__"].shift(-h)
        data = pd.concat([target.rename("t"), frame["__x__"].rename("x") / unit, W], axis=1).dropna()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            fit = sm.OLS(data["t"], data.drop(columns="t")).fit(cov_type="HAC", cov_kwds={"maxlags": h + 1, "use_correction": True})
        b, se = float(fit.params["x"]), float(fit.bse["x"])
        rows.append({"horizon": h, "response": b, "se": se, "lower": b - z * se, "upper": b + z * se, "p": float(fit.pvalues["x"]), "n": int(fit.nobs)})
    return {"rows": rows, "shock_unit": unit, "joint_p": min(1.0, (horizons + 1) * min(r["p"] for r in rows)), "level": level, "lags": lags,
            "cumulative": cumulative}
