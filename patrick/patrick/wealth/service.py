"""Page-level aggregation for /patrimoine and /mouvements: one call per
page, pure functions of (connection, price provider) so the web layer
stays thin and tests can pass a dict provider."""
from __future__ import annotations

import sqlite3

import numpy as np
import pandas as pd

from patrick.core.clock import utc_today
from patrick.wealth import bonds, gains, ledger, performance, schedule


def account_detail(conn: sqlite3.Connection, account_id: str, prices) -> dict | None:
    account = ledger.get_account(conn, account_id)
    if account is None:
        return None
    history = ledger.list_movements(conn, account_id)               # opérations sur titres comprises : ce que l'on rejoue
    holdings = performance.holdings_table(history, prices, account=account)
    perf = performance.performance_summary(history, prices, benchmark=account["benchmark"])
    risk = performance.ex_ante_risk(holdings, prices)
    return {"account": account, "history": history, "movements": [m for m in history if m["movement_id"] is not None],
            "actions": [m for m in history if m["movement_id"] is None], "holdings": holdings, "performance": perf, "risk": risk}


def insights(accounts: list[tuple[dict, list[dict]]], rows: list[dict], total: float, prices) -> dict:
    """Blocs communs à la vue d'ensemble et à la page d'un compte : plus-values par année (IM31), échéancier (IM32), taux (QT40).
    `rows` : lignes de `holdings_table`, compte par compte (la consolidation perd coupon, échéance et rendement)."""
    events = schedule.upcoming(accounts)
    return {"gains": gains.by_year(accounts, prices), "schedule": events,
            "schedule_certain": sum(e["amount"] for e in events if e["certain"]),
            "schedule_estimated": sum(e["amount"] for e in events if not e["certain"]),
            "rates": bonds.rate_exposure(rows, total, utc_today())}


def _series_points(s: pd.Series | None) -> list[dict]:
    if s is None or len(s) == 0:
        return []
    s = s.dropna()
    return [{"t": d.date().isoformat(), "v": round(float(v), 4)} for d, v in s.items() if np.isfinite(v)]


def stacked_history(parts: list[tuple[str, pd.Series]], max_points: int = 400) -> dict | None:
    """Value of the accounts through time, summed by account type (AF36):
    {kinds, dates, values[kind]}; an account counts for 0 before its first
    movement. Thinned to about `max_points` dates, first and last kept.
    None below two dates."""
    parts = [(kind, s) for kind, s in parts if s is not None and len(s)]
    if not parts:
        return None
    dates = pd.DatetimeIndex([])
    for _, s in parts:
        dates = dates.union(s.index)
    if len(dates) < 2:
        return None
    by_kind: dict[str, pd.Series] = {}
    for kind, s in parts:
        aligned = s.reindex(dates).ffill().fillna(0.0)
        by_kind[kind] = by_kind[kind] + aligned if kind in by_kind else aligned
    step = max(1, -(-len(dates) // max_points))
    keep = sorted({*range(0, len(dates), step), len(dates) - 1})
    return {"kinds": list(by_kind), "dates": [dates[i].date().isoformat() for i in keep],
            "values": {k: [round(float(v.iat[i]), 2) for i in keep] for k, v in by_kind.items()}}


def chart_payload(detail: dict) -> dict:
    perf = detail["performance"]
    val = perf.get("valuation")
    invested = val["flow"].cumsum() if val is not None and len(val) else None
    return {
        "value": _series_points(val["value"]) if val is not None and len(val) else [],
        "net_invested": _series_points(invested),
        "gains": _series_points(val["value"] - invested) if invested is not None else [],
        "benchmark_replica": _series_points(perf.get("benchmark_replica")),
        "benchmark": perf.get("benchmark"),
    }


def overview(conn: sqlite3.Connection, prices) -> dict:
    """Every account (real and fictive), totals per mode, consolidated real
    holdings (weights over the real patrimoine) and ex-ante risk of the
    real patrimoine as a whole."""
    accounts = []
    totals = {"real": 0.0, "fictive": 0.0}
    consolidated: dict[str, dict] = {}
    real: list[tuple[dict, list[dict]]] = []
    real_rows: list[dict] = []
    histories: list[tuple[str, pd.Series]] = []
    all_warnings: list[str] = []
    for acc in ledger.list_accounts(conn):
        detail = account_detail(conn, acc["account_id"], prices)
        h, perf = detail["holdings"], detail["performance"]
        totals[acc["mode"]] += h["total"]
        all_warnings.extend(f"{acc['name']} — {w}" for w in h["warnings"])
        accounts.append({**acc, "value": h["total"], "cash": h["cash"], "twr": perf.get("twr"),
                         "xirr": perf.get("xirr"), "benchmark_return": perf.get("benchmark_return"),
                         "excess": perf.get("excess_vs_benchmark"), "n_movements": len(detail["movements"]),
                         "volatility": detail["risk"]["volatility"]})
        if acc["mode"] == "real":
            real.append((acc, detail["history"]))
            real_rows.extend(h["rows"])
            if len(perf["valuation"]):
                histories.append((acc["kind"], perf["valuation"]["value"]))
            for r in h["rows"]:
                c = consolidated.setdefault(r["symbol"], {"symbol": r["symbol"], "quantity": 0.0, "value": 0.0,
                                                          "cost": 0.0, "latent_pnl": 0.0,
                                                          "is_term_deposit": r["is_term_deposit"],
                                                          "is_bond": r.get("is_bond", False), "accounts": []})
                c["accounts"].append({"id": acc["account_id"], "name": acc["name"], "quantity": r["quantity"], "price": r["price"]})
                c["quantity"] += r["quantity"]
                c["value"] += r["value"]
                c["cost"] += r["cost"]
                c["latent_pnl"] += r["latent_pnl"]
    real_total = totals["real"]
    rows = sorted(consolidated.values(), key=lambda r: -r["value"])
    for r in rows:
        r["weight"] = r["value"] / real_total if real_total else None
        r["latent_pnl_pct"] = r["latent_pnl"] / r["cost"] if r["cost"] > 0 else None
    real_cash = sum(a["cash"] for a in accounts if a["mode"] == "real")
    risk = performance.ex_ante_risk({"total": real_total, "rows": rows}, prices) if rows else \
        {"volatility": None, "covered_weight": 0.0, "excluded": [], "shrinkage": None}
    from patrick.wealth.currency_exposure import exposure
    return {"accounts": accounts, "totals": totals, "holdings": rows, "real_cash": real_cash, "risk": risk,
            "warnings": all_warnings, "currencies": exposure(rows, real_cash),
            "insights": insights(real, real_rows, real_total, prices), "stacked": stacked_history(histories)}
