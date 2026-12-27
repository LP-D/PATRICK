"""Habitudes d'investissement lues dans les mouvements : gagnants vendus plus vite que les perdants, suite des titres vendus et achetés, durée de
détention, rotation et frais.

- Effet de disposition (Odean 1998) : chaque jour de vente, les titres du compte se rangent en gains ou pertes réalisés (vendus) ou possibles
  (gardés). `gains_share` = gains réalisés / (réalisés + possibles), `losses_share` de même. Un écart positif : les gagnants partent plus facilement.
- Suite des opérations (Odean 1999) : variation du cours un an après chaque vente et chaque achat. Si les titres achetés font moins bien que les
  titres vendus, les échanges ont coûté, avant même les frais.
- Rotation : le plus petit total (achats ou ventes) rapporté à la valeur moyenne des titres, par an (sur un an au moins).

Constat sur le passé, jamais un conseil. Les ventes d'un même jour ou d'un même mois ne sont pas indépendantes : les intervalles rejouent des jours
de vente (disposition) ou des mois (suite des opérations) entiers. Obligations et comptes à terme exclus."""
from __future__ import annotations

from collections import defaultdict

import numpy as np
import pandas as pd

from patrick.core.clock import utc_today
from patrick.wealth import corporate
from patrick.wealth.ledger import LedgerState, Position, apply_movement
from patrick.wealth.performance import PriceProvider, position_value, valuation_series

MIN_SALES = 10            # jours de vente : en deçà, les parts sont affichées sans intervalle ni lecture
AFTER_DAYS = 365
DRAWS = 2000
_EPS = 1e-9


def _security(pos: Position) -> bool:
    return not (pos.is_term_deposit or pos.is_bond) and pos.quantity > _EPS


def _sale_days(movements: list[dict], prices: PriceProvider) -> list[tuple[int, int, int, int]]:
    """Par jour de vente : (gains réalisés, gains possibles, pertes réalisées, pertes possibles), en nombre de titres différents."""
    prices, state, out = corporate.unadjusted(prices, movements), LedgerState(), []
    by_day: dict[str, list[dict]] = defaultdict(list)
    for mv in movements:
        by_day[mv["ts"]].append(mv)
    for day in sorted(by_day):
        sold: dict[str, float] = {}
        for mv in by_day[day]:
            pos = state.positions.get(mv["symbol"])
            if mv["kind"] == "sell" and pos is not None and _security(pos):
                sold[mv["symbol"]] = float(mv["price"]) - pos.pru
            apply_movement(state, mv)
        if not sold:
            continue
        kept = [position_value(p, prices(s), day)["price"] - p.pru for s, p in state.positions.items() if s not in sold and _security(p)]
        out.append((sum(g > 0 for g in sold.values()), sum(g > 0 for g in kept), sum(g < 0 for g in sold.values()), sum(g < 0 for g in kept)))
    return out


def _shares(counts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(part des gains réalisés, part des pertes réalisées) ; NaN sans aucun gain (ou aucune perte) à réaliser."""
    with np.errstate(divide="ignore", invalid="ignore"):
        return counts[..., 0] / (counts[..., 0] + counts[..., 1]), counts[..., 2] / (counts[..., 2] + counts[..., 3])


def disposition(days: list[tuple[int, int, int, int]], seed: int = 0) -> dict:
    counts = np.array(days, dtype=float).reshape(-1, 4)
    gains, losses = (float(x) for x in _shares(counts.sum(axis=0)))
    out = {"n_days": len(counts), "gains_share": _clean(gains), "losses_share": _clean(losses), "gap": _clean(gains - losses), "ci95": None,
           "n_gains": int(counts[:, 0].sum()), "n_losses": int(counts[:, 2].sum())}
    if len(counts) >= MIN_SALES and out["gap"] is not None:
        draws = counts[np.random.default_rng(seed).integers(0, len(counts), (DRAWS, len(counts)))].sum(axis=1)
        g, p = _shares(draws)
        out["ci95"] = [float(v) for v in np.nanpercentile(g - p, [2.5, 97.5])]
    return out


def _clean(x: float) -> float | None:
    return float(x) if np.isfinite(x) else None


def _after(series: pd.Series | None, day: str, today: pd.Timestamp) -> float | None:
    """Variation du cours sur `AFTER_DAYS` jours après `day`, d'une clôture à l'autre ; None si l'année n'est pas écoulée."""
    start, end = pd.Timestamp(day), pd.Timestamp(day) + pd.Timedelta(days=AFTER_DAYS)
    if series is None or end > today:
        return None
    s = series.dropna()
    s = s[(s.index >= start) & (s.index <= end)]
    if len(s) < 2 or (s.index[0] - start).days > 7 or (end - s.index[-1]).days > 7:
        return None
    return float(s.iloc[-1] / s.iloc[0] - 1)


def aftermath(trades: list[dict], seed: int = 0) -> dict:
    """`trades` : `{month, side, won, after}`. Moyennes un an après, et écart achetés - vendus avec son intervalle à 95 %."""
    def group(rows: list[dict]) -> dict:
        return {"n": len(rows), "mean": float(np.mean([r["after"] for r in rows])) if rows else None}

    known = [t for t in trades if t["after"] is not None]
    sold, bought = [t for t in known if t["side"] == "sell"], [t for t in known if t["side"] == "buy"]
    out = {"winners": group([t for t in sold if t["won"]]), "losers": group([t for t in sold if not t["won"]]), "sold": group(sold), "bought": group(bought),
           "gap": None, "ci95": None}
    if len(sold) >= MIN_SALES and len(bought) >= MIN_SALES:
        months = sorted({t["month"] for t in known})
        table = np.zeros((len(months), 4))                                    # somme et nombre, achats puis ventes
        for t in known:
            table[months.index(t["month"]), [0, 1] if t["side"] == "buy" else [2, 3]] += (t["after"], 1)
        draws = table[np.random.default_rng(seed).integers(0, len(months), (DRAWS, len(months)))].sum(axis=1)
        with np.errstate(divide="ignore", invalid="ignore"):
            gaps = draws[:, 0] / draws[:, 1] - draws[:, 2] / draws[:, 3]
        out.update(gap=out["bought"]["mean"] - out["sold"]["mean"], ci95=[float(v) for v in np.nanpercentile(gaps, [2.5, 97.5])])
    return out


def _holding_periods(movements: list[dict]) -> list[tuple[bool, float, float]]:
    """(vente gagnante, jours de détention, montant) de chaque lot vendu, premier entré premier sorti."""
    lots: dict[str, list[list]] = defaultdict(list)                           # [jour, quantité, prix payé]
    out = []
    for mv in movements:
        symbol, kind = mv["symbol"], mv["kind"]
        if kind == "buy" and not mv.get("maturity"):
            lots[symbol].append([mv["ts"], float(mv["quantity"]), float(mv["price"])])
        elif kind == "sell":
            left = float(mv["quantity"])
            while left > _EPS and lots[symbol]:
                lot = lots[symbol][0]
                taken = min(left, lot[1])
                out.append((float(mv["price"]) > lot[2], float((pd.Timestamp(mv["ts"]) - pd.Timestamp(lot[0])).days), taken * float(mv["price"])))
                lot[1], left = lot[1] - taken, left - taken
                if lot[1] <= _EPS:
                    lots[symbol].pop(0)
        elif kind in corporate.KINDS and kind != "spinoff":
            ratio = float(mv["ratio"])
            moved = [[day, quantity * ratio, price / ratio] for day, quantity, price in lots.pop(symbol, [])]
            lots[mv["new_symbol"] or symbol] += moved
    return out


def _mean_days(periods: list[tuple[bool, float, float]]) -> float | None:
    total = sum(w for _, _, w in periods)
    return sum(d * w for _, d, w in periods) / total if total else None


def habits(accounts: list[tuple[dict, list[dict]]], prices: PriceProvider, today=None) -> dict | None:
    """Bilan de tous les comptes `[(compte, mouvements)]` ensemble ; None sans aucun achat ni vente de titres."""
    day = pd.Timestamp(today or utc_today())
    days, trades, periods, invested, bought, sold, fees = [], [], [], [], 0.0, 0.0, 0.0
    for _, movements in accounts:
        mvs = sorted((m for m in movements if pd.Timestamp(m["ts"]) <= day), key=lambda m: (m["ts"], m.get("movement_id") or 0))
        dated = {m["symbol"] for m in mvs if m.get("maturity")}               # obligations et comptes à terme
        orders = [m for m in mvs if m["kind"] in ("buy", "sell") and m["symbol"] not in dated]
        if not orders:
            continue
        days += _sale_days(mvs, prices)
        periods += _holding_periods([m for m in mvs if m["symbol"] not in dated])
        cost: LedgerState = LedgerState()
        for mv in mvs:
            pos = cost.positions.get(mv["symbol"])
            if mv["kind"] in ("buy", "sell") and mv["symbol"] not in dated:
                trades.append({"month": mv["ts"][:7], "side": mv["kind"], "won": bool(pos and pos.pru and float(mv["price"]) > pos.pru),
                               "after": _after(prices(mv["symbol"]), mv["ts"], day)})
            apply_movement(cost, mv)
        bought += sum(-float(m["amount"]) for m in orders if m["kind"] == "buy")
        sold += sum(float(m["amount"]) for m in orders if m["kind"] == "sell")
        fees += sum(float(m.get("fees") or 0.0) for m in orders)
        invested.append(valuation_series([m for m in mvs if m["symbol"] not in dated], prices, start=orders[0]["ts"], end=day)["holdings"])
    if not trades:
        return None
    held = pd.concat(invested, axis=1).fillna(0.0).sum(axis=1)
    years, mean_value = max((held.index[-1] - held.index[0]).days / 365.25, 1.0), float(held.mean())
    return {"disposition": disposition(days), "aftermath": aftermath(trades), "min_sales": MIN_SALES,
            "holding": {"n": len(periods), "winners": _mean_days([p for p in periods if p[0]]), "losers": _mean_days([p for p in periods if not p[0]])},
            "turnover": min(bought, sold) / mean_value / years if mean_value > 0 else None,
            "fees_rate": fees / mean_value / years if mean_value > 0 else None, "fees": fees, "since": held.index[0].date().isoformat()}
