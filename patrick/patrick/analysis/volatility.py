"""Courbe des contrats à terme sur le VIX, coût de portage, et volatilité implicite contre volatilité réalisée ensuite (page `/volatilite`).

Lecture seulement : la courbe dit ce que coûte ou rapporte le passage d'un contrat au suivant, pas ce que le VIX fera."""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd

from patrick.core.perf import TRADING_DAYS

MIN_DAYS_TO_EXPIRY = 5            # un contrat à quelques jours de l'échéance colle au VIX : il fausse la pente
CONSTANT_DAYS = 30
MONTH = 21


def _curve_on(panel: pd.DataFrame, day: pd.Timestamp) -> list[dict]:
    rows = panel[(panel["date"] == day) & (panel["expiry"] > day)].sort_values("expiry")
    return [{"expiry": e.date().isoformat(), "days": (e - day).days, "settle": float(s), "open_interest": float(oi) if np.isfinite(oi) else None}
            for e, s, oi in zip(rows["expiry"], rows["settle"], rows["open_interest"], strict=True)]


def constant_maturity(panel: pd.DataFrame, days: int = CONSTANT_DAYS) -> pd.DataFrame:
    """Par séance : contrat fictif d'échéance constante, mélange linéaire des deux contrats qui l'encadrent. Colonnes `level` (niveau),
    `slope` (deuxième contrat / premier - 1) et `ret` : rendement du mélange de la VEILLE, donc ce qu'aurait gagné son détenteur."""
    p = panel[(panel["expiry"] - panel["date"]).dt.days >= MIN_DAYS_TO_EXPIRY]
    wide = p.pivot_table(index="date", columns="expiry", values="settle").sort_index()
    rows, weights = [], None
    for i, (day, line) in enumerate(wide.iterrows()):
        ret = np.nan
        if weights is not None:
            before = wide.iloc[i - 1]
            old = sum(w * before[e] for e, w in weights.items())
            # contrat sorti de la fenêtre (moins de 5 jours) : son dernier cours vient du tableau complet
            new = [w * float(v) for e, w in weights.items() if (v := _settle(panel, day, e, line)) is not None]
            ret = sum(new) / old - 1 if len(new) == len(weights) else np.nan
        live = line.dropna()
        left = pd.Series([(e - day).days for e in live.index], index=live.index)
        near, far = left[left <= days].index, left[left > days].index
        if len(live) < 2 or not len(far):
            weights = None
            continue
        if len(near):
            a, b = near[-1], far[0]
            share = (left[b] - days) / (left[b] - left[a])
            weights = {a: share, b: 1 - share}
        else:
            weights = {far[0]: 1.0}
        rows.append((day, sum(w * live[e] for e, w in weights.items()), live.iloc[1] / live.iloc[0] - 1, ret))
    return pd.DataFrame(rows, columns=["date", "level", "slope", "ret"]).set_index("date")


def _settle(panel: pd.DataFrame, day: pd.Timestamp, expiry: pd.Timestamp, line: pd.Series) -> float | None:
    value = line.get(expiry)
    if value is not None and np.isfinite(value):
        return float(value)
    row = panel.loc[(panel["date"] == day) & (panel["expiry"] == expiry), "settle"]
    return float(row.iloc[0]) if len(row) else None


def futures_view(panel: pd.DataFrame, vix: pd.Series) -> dict | None:
    """Courbe du dernier jour et d'un mois plus tôt, base (premier contrat contre VIX), portage mensuel et part des séances en contango."""
    if panel.empty:
        return None
    days = pd.DatetimeIndex(sorted(panel["date"].unique()))
    now = _curve_on(panel, days[-1])
    usable = [p for p in now if p["days"] >= MIN_DAYS_TO_EXPIRY]
    const = constant_maturity(panel)
    if len(usable) < 2 or const.empty:
        return None
    spot = vix.dropna()
    spot = spot[spot.index <= days[-1]]
    front, second = usable[0], usable[1]
    ret = const["ret"].dropna()
    return {"date": days[-1].date().isoformat(), "curve": now, "month_ago": _curve_on(panel, days[-1 - MONTH]) if len(days) > MONTH else [],
            "spot": float(spot.iloc[-1]) if len(spot) else None, "basis": front["settle"] / float(spot.iloc[-1]) - 1 if len(spot) else None,
            "roll_month": (second["settle"] / front["settle"]) ** (30 / (second["days"] - front["days"])) - 1,
            "state": "contango" if second["settle"] > front["settle"] else "backwardation",
            "contango_share": float((const["slope"] > 0).mean()), "slope_rank": float((const["slope"] <= const["slope"].iloc[-1]).mean()),
            "first_day": const.index[0].date().isoformat(), "n_days": len(const),
            "long_total": float((1 + ret).prod() - 1), "long_best_month": float(np.expm1(np.log1p(ret).rolling(MONTH).sum().max())) if len(ret) >= MONTH else None,
            "slope": {"dates": [d.date().isoformat() for d in const.index], "values": [round(float(v), 5) for v in const["slope"]]}}


def implied_vs_realized(closes: pd.Series, implied: pd.Series, horizon: int = MONTH) -> dict | None:
    """À chaque séance, la volatilité annoncée (indice implicite) et celle réalisée sur les `horizon` séances SUIVANTES, en points annualisés.
    `above` : part des séances où l'annonce dépassait la réalité. Les fenêtres se chevauchent : `n_independent` compte celles qui ne le font pas."""
    d = pd.concat([closes.rename("p"), implied.rename("iv")], axis=1, join="inner").dropna()
    if len(d) < 12 * horizon:
        return None
    r2 = np.log(d["p"]).diff() ** 2
    realized = (r2.rolling(horizon).sum().shift(-horizon) * TRADING_DAYS / horizon) ** 0.5 * 100
    both = pd.DataFrame({"implied": d["iv"], "realized": realized}).dropna()
    gap = both["implied"] - both["realized"]
    return {"dates": [t.date().isoformat() for t in d.index], "implied": [round(float(v), 3) for v in d["iv"]],
            "realized": [None if not np.isfinite(v) else round(float(v), 3) for v in realized], "above": float((gap > 0).mean()),
            "mean_gap": float(gap.mean()), "worst_gap": float(gap.min()), "worst_day": gap.idxmin().date().isoformat(),
            "implied_now": float(d["iv"].iloc[-1]), "implied_rank": float((d["iv"] <= d["iv"].iloc[-1]).mean()),
            "n": len(both), "n_independent": len(both) // horizon}


def years_until(expiry: str, day: dt.date) -> float:
    return max((dt.date.fromisoformat(expiry) - day).days, 0) / 365.0
