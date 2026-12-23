"""Dérive après annonce selon la surprise ET la liquidité, coûts compris (QT46).

Question : la dérive documentée après une surprise de BPA survit-elle aux coûts, et vit-elle surtout dans les titres peu échangés, là où elle
est la plus chère à capter ? Protocole fixé avant de regarder un seul résultat, sans grille ni choix de configuration :
- signal : le signe de la surprise de BPA, connu à la publication ;
- entrée à l'OUVERTURE de J0+1, sortie à la clôture de J0+h (h = 20 et 60 séances), moins l'indice de référence sur les mêmes instants ;
- seules les annonces dont l'heure de publication est sûre comptent : une heure fausse décale J0 et ferait entrer avant ou après coup ;
- liquidité : volume en valeur moyen de la fenêtre d'estimation (terminée avant l'annonce), comparé au DERNIER volume connu à cette date des
  autres titres de la même devise. Aucun niveau futur n'entre dans la classe ;
- coûts par côté : commission, demi-écart achat-vente estimé (Corwin-Schultz, avant l'annonce), couverture par l'indice, et une part du gap
  d'entrée.
Les p-values groupent par trimestre : des positions tenues trois mois se chevauchent d'une semaine à l'autre.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.earnings.studies.base import (
    Ctx,
    Param,
    cluster_ols,
    insufficient,
    note,
    ok,
    study,
    table,
)

HOLDS = (20, 60)
HEDGE_BPS = 2.0             # par côté, sur la jambe indice
MIN_PEERS = 6               # titres de même devise déjà vus pour situer un volume
MIN_EVENTS = 60
CLASSES = ("peu échangés", "très échangés")


def liquidity_class(df: pd.DataFrame) -> pd.Series:
    """0 = moins échangé que la médiane des titres de même devise, 1 = plus ; manquant tant que `MIN_PEERS` titres n'ont pas été vus.
    Chaque titre compte pour son dernier volume connu à la date de l'annonce."""
    out = pd.Series(np.nan, index=df.index)
    for _, g in df.sort_values("day0", kind="stable").groupby("currency"):
        last: dict[str, float] = {}
        for _, same_day in g.groupby("day0"):
            last.update({r.symbol: r.dollar_vol for r in same_day.itertuples() if np.isfinite(r.dollar_vol)})
            if len(last) < MIN_PEERS:
                continue
            mid = float(np.median(list(last.values())))
            for r in same_day.itertuples():
                if np.isfinite(r.dollar_vol):
                    out[r.Index] = float(r.dollar_vol >= mid)
    return out


def hedged_trade(px: pd.DataFrame, bench: pd.DataFrame, day0: pd.Timestamp, hold: int, sign: float, half_spread: float, cost_bps: float,
                 slip_gap: float) -> tuple[float, float] | None:
    """(rendement brut couvert, coûts) d'une position ouverte à l'ouverture de J0+1 et fermée à la clôture de J0+`hold`."""
    if day0 not in px.index:
        return None
    i = int(px.index.get_loc(day0))
    if i + hold >= len(px.index):
        return None
    t_in, t_out = px.index[i + 1], px.index[i + hold]
    if t_in not in bench.index or t_out not in bench.index:
        return None
    p_in, p_out, prev = float(px["Open"].iloc[i + 1]), float(px["Close"].iloc[i + hold]), float(px["Close"].iloc[i])
    b_in, b_out = float(bench.at[t_in, "Open"]), float(bench.at[t_out, "Close"])
    if not all(np.isfinite(v) and v > 0 for v in (p_in, p_out, prev, b_in, b_out)):
        return None
    gross = sign * ((p_out / p_in - 1) - (b_out / b_in - 1))
    spread = half_spread if np.isfinite(half_spread) and half_spread > 0 else 0.0
    return gross, 2 * (cost_bps + HEDGE_BPS) / 1e4 + 2 * spread + slip_gap * abs(p_in / prev - 1)


def trades(ctx: Ctx, df: pd.DataFrame, cost_bps: float, slip_gap: float) -> pd.DataFrame:
    rows = []
    for symbol, g in df.groupby("symbol"):
        px = ctx.prices.raw(symbol)
        _, bench = ctx.prices.benchmark(symbol)
        if px is None or bench is None:
            continue
        for r in g.itertuples():
            for hold in HOLDS:
                got = hedged_trade(px, bench, r.day0, hold, float(np.sign(r.surprise_pct)), r.cs_est / 2, cost_bps, slip_gap)
                if got is not None:
                    rows.append({"hold": hold, "liquid": r.liquid, "day0": r.day0, "gross": got[0], "cost": got[1], "net": got[0] - got[1]})
    return pd.DataFrame(rows, columns=["hold", "liquid", "day0", "gross", "cost", "net"])


@study("d_drift_liquidity", "D", "Dérive selon la surprise et la liquidité, coûts compris",
       "Suivre le sens de la surprise dès l'ouverture suivante, couvert par l'indice : que reste-t-il après coûts, titres peu ou très échangés ?",
       needs=("prices",), heavy=True,
       params=(Param("cost_bps", "float", 5.0, "Commission par côté (points de base)", lo=0, hi=100),
               Param("slip_gap", "float", 0.10, "Slippage (part du gap d'entrée)", lo=0, hi=1)))
def d_drift_liquidity(ctx: Ctx, p: dict) -> dict:
    base = ctx.full.frame
    if len(base) < MIN_EVENTS:
        return insufficient(len(base), MIN_EVENTS)
    base = base.assign(liquid=liquidity_class(base))
    df = base[np.isfinite(base["surprise_pct"].astype(float)) & (base["surprise_pct"] != 0)]
    n_surprise = len(df)
    df = df[~df["uncertain"] & ~df["timing_suspect"]]
    n_timed = len(df)
    df = df.dropna(subset=["liquid"])
    if len(df) < MIN_EVENTS:
        return insufficient(len(df), MIN_EVENTS, "annonces avec surprise, heure sûre et liquidité situable")
    tr = trades(ctx, df, p["cost_bps"], p["slip_gap"])
    if tr.empty:
        return insufficient(0, MIN_EVENTS, "transactions complètes")
    tr["quarter"] = tr["day0"].dt.to_period("Q").astype(str)
    rows, pv = [], {}
    for hold in HOLDS:
        part = tr[tr["hold"] == hold]
        for k, label in enumerate(CLASSES):
            g = part[part["liquid"] == k]
            if len(g) < 20:
                rows.append([f"{hold} séances", label, len(g), None, None, None, None, None])
                continue
            res = cluster_ols(g["net"], np.ones(len(g)), g["quarter"], ["net"])
            prob = res["p"].get("net")
            pv[f"d.drift_liq.{hold}.{'liquid' if k else 'illiquid'}"] = prob
            rows.append([f"{hold} séances", label, len(g), float(g["gross"].mean()), float(g["cost"].mean()), float(g["net"].mean()),
                         float((g["net"] > 0).mean()), prob])
        if part["liquid"].nunique() == 2 and len(part) >= 40:
            res = cluster_ols(part["net"], np.column_stack([np.ones(len(part)), 1 - part["liquid"]]), part["quarter"], ["const", "écart"])
            pv[f"d.drift_liq.{hold}.gap"] = res["p"].get("écart")
            rows.append([f"{hold} séances", "écart (peu − très)", len(part), None, None, res["coef"].get("écart"), None, res["p"].get("écart")])
    return ok([table("Suivre la surprise, position couverte par l'indice", ["Tenue", "Titres", "N", "Gain brut moyen", "Coûts moyens", "Gain net moyen",
                                                                            "Taux de gain net", "p (gain net ≠ 0)"], rows,
                     ["str", "str", "int", "pct", "pct", "pct", "pct0", "p"], n_col=2,
                     note=f"{n_surprise} annonces avec surprise ; {n_surprise - n_timed} écartées (heure de publication incertaine), "
                          f"{n_timed - len(df)} écartées (moins de {MIN_PEERS} titres de même devise pour situer le volume)."),
               note("Un p faible avec un gain net négatif dit que la règle PERD de façon régulière. Une surprise négative suppose une vente à découvert : "
                    "le coût d'emprunt du titre n'est pas compté, le gain réel serait donc plus bas. L'univers est celui des titres suivis "
                    "aujourd'hui : ceux qui ont disparu depuis manquent, ce qui flatte le passé.")],
              len(df), pvalues=pv)
