"""IM11 : deux portefeuilles (comptes ou fonds) mesurés sur les mêmes jours. Page `/risque`, lecture seule."""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

from patrick.analysis import portfolio_risk as pr
from patrick.analysis import risk_measures as rm
from patrick.analysis import stats_core as sc


def exposure(position: dict) -> float:
    """Ce que la ligne gagne ou perd pour 100 % de mouvement du sous-jacent, en valeur absolue (RP11).

    Un contrat à terme et un CFD suivent leur sous-jacent un pour un (delta de 1) : l'exposition est le notionnel, multiplicateur du contrat compris.
    La valeur portée n'en dit rien : 0 pour un contrat à terme, réglé chaque jour, et le seul gain latent pour un CFD. Le registre des fonds ne
    connaît ni option ni turbo : aucun delta partiel à estimer."""
    from patrick.fund.instruments import FUTURES_CATALOG

    value = abs(float(position.get("value_base") or 0.0))
    if position.get("kind") not in ("cfd", "future") and value >= 1e-9:
        return value
    contract = re.match(r"([A-Z0-9]+?)(?:[FGHJKMNQUVXZ]\d{2}\.[A-Z]+|=F)$", position["symbol"]) if position.get("kind") == "future" else None
    spec = FUTURES_CATALOG.get(contract.group(1)) if contract else None
    return abs(float(position.get("quantity") or 0.0)) * (spec.multiplier if spec else 1.0) * float(position.get("last_price") or 0.0) * float(position.get("fx_now") or 1.0)


def fund_weights(snapshot: dict) -> dict[str, float]:
    """Exposition signée de chaque ligne ouverte d'un fonds, rapportée à sa valeur nette (négative : position vendeuse)."""
    nav = float((snapshot.get("kpis") or {}).get("nav") or 0.0)
    out: dict[str, float] = {}
    for p in snapshot.get("positions") or []:
        if nav <= 0 or p.get("status") != "open" or not p.get("symbol"):
            continue
        sign = -1.0 if p.get("side") in ("short", "sell") else 1.0
        out[p["symbol"]] = out.get(p["symbol"], 0.0) + sign * exposure(p) / nav
    return {s: w for s, w in out.items() if abs(w) > 1e-12}


def _stress(series: dict[str, pd.Series], weights: dict[str, float]) -> dict[str, float | None]:
    gross = sum(abs(w) for w in weights.values())
    out = {}
    for row in pr.stress_windows(series, {s: abs(w) for s, w in weights.items()}):
        covered = sum(abs(weights[leg["symbol"]]) for leg in row["legs"])
        out[row["key"]] = sum(weights[leg["symbol"]] * leg["return"] for leg in row["legs"]) / covered * gross if row["sufficient"] else None
    return out


def compare(a: dict, b: dict, prices, lookback: int = 504, min_obs: int = 60) -> dict:
    """`a` et `b` : `{label, weights}`, poids signés sur la valeur totale de chacun. Les mesures portent sur les dates communes aux lignes des DEUX
    portefeuilles : comparer des fenêtres différentes attribuerait à un portefeuille ce qui vient de l'époque."""
    symbols = sorted(set(a["weights"]) | set(b["weights"]))
    series, excluded = pr.load_prices(symbols, prices, min_obs)
    out: dict = {"available": False, "excluded": excluded, "n": 0, "reason": None}
    if not a["weights"] or not b["weights"] or not (set(a["weights"]) & set(series)) or not (set(b["weights"]) & set(series)):
        return {**out, "reason": "empty"}
    df = pr.returns_frame(series, lookback)
    if len(df) < min_obs:
        return {**out, "reason": "short", "n": len(df), "common": pr.common_window(series, {s: 0.0 for s in series}, lookback)}
    cov = df.cov().to_numpy()
    sides, streams = [], []
    for side in (a, b):
        w = np.array([side["weights"].get(s, 0.0) for s in df.columns])
        r = df.to_numpy() @ w
        v = pr.var_es(r, 0.95)
        gross, used = sum(abs(x) for x in side["weights"].values()), float(np.abs(w).sum())
        held = {s: x for s, x in side["weights"].items() if s in series}
        sides.append({"label": side["label"], "gross": gross, "net": float(sum(side["weights"].values())), "n_lines": len(side["weights"]), "coverage": used / gross if gross else None,
                      "vol": float(np.std(r, ddof=1) * np.sqrt(pr.TRADING_DAYS)), "var": v["hist"], "es": v["es_hist"], "max_dd": sc.performance_summary(r)["max_dd"],
                      "worst_day": float(r.min()), "bets": rm.effective_bets(w, cov) if (w >= 0).all() else None, "stress": _stress(series, held)})
        streams.append(r)
    wa, wb = ({s: side["weights"].get(s, 0.0) for s in symbols} for side in (a, b))
    flat = min(np.std(streams[0]), np.std(streams[1])) < 1e-12
    out.update({"available": True, "n": len(df), "start": str(df.index[0].date()), "end": str(df.index[-1].date()), "sides": sides,
                "correlation": None if flat else float(np.corrcoef(streams)[0, 1]), "gap_vol": float(np.std(streams[0] - streams[1], ddof=1) * np.sqrt(pr.TRADING_DAYS)),
                "lines": sorted(({"symbol": s, "a": wa[s], "b": wb[s]} for s in symbols), key=lambda r: -abs(r["a"] - r["b"]))})
    return sc.jsonable(out)
