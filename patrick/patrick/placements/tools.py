"""Outils rapides sur une allocation déjà calculée : versement unique ou étalé (IM34), phase de retrait (IM35), réglage de l'épargne (RA31).

Ils réutilisent le panel mensuel et les poids du dernier résultat, sans relancer l'optimisation. Chacun décrit ce qui s'est passé ou ce que
donnent des tirages dans l'historique ; aucun ne dit quoi faire.
"""
from __future__ import annotations

import math
import threading
from collections import OrderedDict
from dataclasses import dataclass

import numpy as np
import pandas as pd

from patrick.placements import (
    jobs,
    optimize,
    projection,
    service,
    stats,
    store,
    turnover_penalty,
)
from patrick.placements.asset_location import Asset, annual_gain, locate
from patrick.placements.composition_bands import composition_bands
from patrick.placements.rebalance_rules import contribution_split
from patrick.placements.stats import FREQ
from patrick.placements.withdrawal_rules import withdraw

EXACT_PATHS = 3000
APPROX_PATHS = 300
SEQUENCE_YEARS = 5          # premières années qui servent à classer les trajectoires (risque de séquence)
FRONTIER_DRAWS, FRONTIER_RANKS = 60, 8
RUIN_LEVELS = (0.05, 0.25, 0.50)
BAND_DRAWS, BAND_STARTS = 100, 4
LOW_SPENDING = 0.8          # seuil affiché : années où le retrait tombe sous 80 % du premier, en pouvoir d'achat


@dataclass(frozen=True)
class Context:
    panel: pd.DataFrame
    weights: pd.Series
    cash: str
    expected: float
    params: service.Params
    objective: str = "min_vol"
    cap: float = 1.0

    @property
    def returns(self) -> pd.Series:
        return self.panel @ self.weights


_cache: OrderedDict[tuple, Context] = OrderedDict()
_lock = threading.Lock()


def context(dataset_id: str, portfolio_id: str) -> Context:
    """Panel et poids d'une allocation du dernier résultat. Le profil d'épargne est relu à chaque appel : il change sans nouvelle analyse."""
    result = store.load_result(dataset_id)
    pf = next((p for p in (result or {}).get("portfolios", []) if p["id"] == portfolio_id), None)
    if pf is None:
        raise service.AnalysisError("Allocation introuvable : relancez l'analyse.")
    meta = store.get_meta(dataset_id)
    params = jobs.apply_profile(service.Params(horizon_years=result["params"]["horizon_years"]), meta)
    key = (dataset_id, result.get("generated_at"), portfolio_id, meta.get("cash"), params.rf_annual)
    with _lock:
        hit = _cache.get(key)
    if hit is None:
        navs, _meta = store.load_navs(dataset_id)
        navs, cash = service.with_cash(navs.sort_index(), meta.get("cash"), params.rf_annual)
        r_all = stats.monthly_navs(navs, pd.Timestamp(result["last_common"])).pct_change(fill_method=None)
        panel = service._panel(r_all, pd.Timestamp(pf["window"]), cash, params.min_months)
        if panel is None or any(w["key"] not in panel.columns for w in pf["weights"]):
            raise service.AnalysisError("Les supports ont changé depuis la dernière analyse : relancez-la.")
        hit = Context(panel, service._weights_series(pf, panel), cash, float(pf["expected"]), params, pf["objective"], float(pf["cap"] or 1.0))
        with _lock:
            _cache[key] = hit
            while len(_cache) > 8:
                _cache.popitem(last=False)
    return Context(hit.panel, hit.weights, hit.cash, hit.expected, params, hit.objective, hit.cap)


def _q(values: np.ndarray, levels=(5, 25, 50, 75, 95)) -> dict:
    return {f"p{q:02d}": float(v) for q, v in zip(levels, np.percentile(values, levels), strict=True)}


# ---- IM34 : versement unique ou étalé, rejoué à chaque date de départ possible
def lump_vs_spread(p: pd.Series, cash: pd.Series, amount: float, spread_months: int, hold_months: int) -> dict:
    """Pour chaque mois de départ de l'historique : tout investir tout de suite, ou en `spread_months` parts égales (la première tout de suite,
    une par mois ensuite), l'argent en attente étant placé au monétaire. Les deux sont comparés à la même date, `hold_months` mois après.

    Deux départs voisins partagent presque tous leurs mois : `independent` compte les périodes qui ne se chevauchent pas."""
    n = len(p) - hold_months + 1
    if spread_months < 2 or hold_months < spread_months:
        raise service.AnalysisError("L'étalement doit durer au moins 2 mois et ne pas dépasser la durée de détention.")
    if n < 12:
        raise service.AnalysisError(f"Historique trop court : {len(p)} mois pour une détention de {hold_months} mois (il en faut au moins 12 de plus).")
    growth = np.concatenate([[1.0], np.cumprod(1 + p.to_numpy(dtype=float))])
    safe = np.concatenate([[1.0], np.cumprod(1 + cash.to_numpy(dtype=float))])
    start = np.arange(n)
    lump = amount * growth[start + hold_months] / growth[start]
    part, spread = amount / spread_months, np.zeros(n)
    for k in range(spread_months):          # la part k attend k mois au monétaire puis suit l'allocation
        spread += part * safe[start + k] / safe[start] * growth[start + hold_months] / growth[start + k]
    gap = spread - lump
    dates = [d.date().isoformat() for d in p.index[:n]]
    low, high = int(np.argmin(gap)), int(np.argmax(gap))
    return {"windows": n, "independent": len(p) // hold_months, "hold_months": hold_months, "spread_months": spread_months, "amount": amount,
            "share_lump_ahead": float((lump > spread).mean()), "lump": _q(lump), "spread": _q(spread), "gap": _q(gap),
            "loss_lump": float((lump < amount).mean()), "loss_spread": float((spread < amount).mean()),
            "best_for_lump": {"start": dates[low], "gap": float(gap[low])}, "best_for_spread": {"start": dates[high], "gap": float(gap[high])},
            "dates": dates, "gaps": [round(float(g), 2) for g in gap]}


# ---- IM35 : phase de retrait
def withdrawal(paths: projection.Paths, capital: float, monthly: float, inflation: float, annual_fee: float = 0.0) -> dict:
    """Rente mensuelle retirée au début de chaque mois et relevée chaque mois de l'inflation (%/an), avant impôts.

    `rent` : rente de départ que chaque trajectoire supporte exactement jusqu'au terme, `capital / Σ(prix_m / croissance_m)` ; le quantile 5 %
    est donc celle qui aurait tenu dans 95 trajectoires sur 100. `sequence` : les mêmes tirages, classés selon le rendement des premières années."""
    n, months = paths.port_paths.shape
    net = (1 + paths.port_paths) * (1 - annual_fee / 100 / FREQ * (1 - paths.euro_share))
    growth = np.cumprod(net, axis=1)
    price = (1 + inflation / 100) ** (np.arange(months) / FREQ)
    before = np.concatenate([np.ones((n, 1)), growth[:, :-1]], axis=1)          # croissance acquise au moment de chaque retrait
    needed = np.cumsum(price / before, axis=1)                                    # capital de départ consommé par 1 € de rente
    rent = capital / needed[:, -1]
    left = np.maximum(capital - monthly * needed, 0.0) * growth                    # capital à la fin de chaque mois
    unpaid = monthly * needed > capital * (1 + 1e-12)                              # une rente au moins n'a pas pu être versée en entier
    ruined = unpaid[:, -1]
    lasts = np.where(ruined, unpaid.argmax(axis=1), months)                        # mois entièrement payés
    by_year = [float(unpaid[:, m].mean()) for m in range(FREQ - 1, months, FREQ)]
    first = growth[:, min(SEQUENCE_YEARS * FREQ, months) - 1]
    order = np.argsort(first, kind="stable")
    third = n // 3
    groups = []
    for name, rows in (("bad", order[:third]), ("middle", order[third:n - third]), ("good", order[n - third:])):
        years = min(SEQUENCE_YEARS * FREQ, months) / FREQ
        groups.append({"group": name, "first_years_return": float(np.median(first[rows]) ** (1 / years) - 1), "ruin": float(ruined[rows].mean()),
                       "rent": float(np.median(rent[rows])), "final": float(np.median(left[rows, -1]))})
    qs = np.percentile(left, (5, 25, 50, 75, 95), axis=0)
    ordered = np.sort(lasts)
    return {"years": months // FREQ, "n": n, "capital": capital, "monthly": monthly, "inflation": inflation, "annual_fee": annual_fee,
            "ruin": float(ruined.mean()), "ruin_by_year": by_year,
            # durée tenue par 95, 75 et 50 trajectoires sur 100 ; `None` : au moins jusqu'au terme étudié
            "lasts": {f"p{int(q * 100):02d}": (None if (m := int(ordered[min(n - 1, math.floor(q * n))])) >= months else m) for q in RUIN_LEVELS},
            "rent": _q(rent), "final": _q(left[:, -1]), "sequence": groups, "sequence_years": min(SEQUENCE_YEARS, months // FREQ),
            "fan": {f"p{q:02d}": [capital, *(round(float(v), 2) for v in qs[i])] for i, q in enumerate((5, 25, 50, 75, 95))}}


# ---- RP17 : la même rente, fixe ou à garde-fous
def guarded(paths: projection.Paths, capital: float, monthly: float, inflation: float, annual_fee: float = 0.0) -> dict | None:
    """Retrait fixe et retrait à garde-fous (Guyton et Klinger) sur les mêmes trajectoires, en années pleines et en pouvoir d'achat.

    Une rente annuelle versée en début d'année : les chiffres diffèrent donc un peu de ceux de `withdrawal`, qui retire chaque mois. Les
    garde-fous ne créent pas de rendement : moins d'épuisement, mais des retraits qui baissent. Les deux se lisent ensemble."""
    n, months = paths.port_paths.shape
    years, rate = months // FREQ, monthly * FREQ / capital
    if years < 2 or not 0 < rate < 1:
        return None
    net = (1 + paths.port_paths) * (1 - annual_fee / 100 / FREQ * (1 - paths.euro_share))
    pi = inflation / 100
    real = net[:, :years * FREQ].reshape(n, years, FREQ).prod(axis=2) / (1 + pi) - 1
    rows = []
    for name, guard in (("fixed", False), ("guard", True)):
        got = withdraw(real, real, rate, share=1.0, guard=guard, inflation=np.full_like(real, pi))
        paid = got["spending"] / rate                                                  # 1 = premier retrait, en pouvoir d'achat
        rows.append({"rule": name, "ruin": float(got["ruined"].mean()), "mean_spending": float(np.median(paid.mean(axis=1)) * monthly),
                     "lowest": _q(paid.min(axis=1) * monthly, (5, 50)), "cut_paths": float((paid < 1 - 1e-9).any(axis=1).mean()),
                     "low_years": float((paid < LOW_SPENDING).mean()), "final": float(np.median(got["final"]) * capital)})
    return {"years": years, "low": LOW_SPENDING, "rows": rows}


# ---- appels de la page
def _held(ctx: Context) -> pd.Series:
    """Avoirs saisis dans le profil, en euros, sur les supports de la fenêtre ; vide si rien n'est saisi."""
    held = pd.Series({k: float(v) for k, v in ctx.params.holdings.items() if k in ctx.panel.columns and v and v > 0}, dtype=float)
    return held.reindex(ctx.panel.columns).fillna(0.0) if len(held) else held


def run_bands(ctx: Context) -> dict:
    """RP13 : l'allocation recalculée sur des historiques retirés par blocs de 6 mois, sous les bornes et le plafond du résultat."""
    bounds, groups = service._constraints_for(ctx.panel, ctx.params)
    fn = optimize.OPTIMIZERS[ctx.objective]
    try:
        rows = composition_bands(ctx.panel, ctx.cash, lambda R, cash, _held: fn(R, cash, ctx.cap, k=BAND_STARTS, bounds=bounds, groups=groups), draws=BAND_DRAWS)
    except ValueError as exc:
        raise service.AnalysisError(str(exc)) from exc
    rows["weight"] = ctx.weights                                                       # celle affichée, pas une seconde optimisation
    rows = rows[(rows["weight"] > 0.005) | (rows["high"] > 0.005)].sort_values("weight", ascending=False)
    return {"draws": BAND_DRAWS, "months": len(ctx.panel), "rows": [{"key": str(k), **{c: float(v) for c, v in r.items()}} for k, r in rows.iterrows()]}


def run_turnover(ctx: Context, penalty: float) -> dict:
    """RP14 : volatilité minimale qui compte le coût de bouger. Sans avoirs saisis, rien à calculer. `penalty` nul : la volatilité minimale ordinaire."""
    risky = ctx.panel.drop(columns=ctx.cash)
    held = _held(ctx).reindex(risky.columns).fillna(0.0) if len(ctx.params.holdings) else pd.Series(0.0, index=risky.columns)
    if held.sum() <= 0 or risky.shape[1] < 2:
        return {"available": False}
    cov, now = optimize.shrunk_cov(risky), (held / held.sum()).to_numpy()
    vol = lambda w: float(math.sqrt(max(w @ cov @ w, 0.0) * FREQ))
    plans = {"held": now, "free": turnover_penalty.penalised_weights(cov, now, 0.0), "penalised": turnover_penalty.penalised_weights(cov, now, penalty)}
    return {"available": True, "penalty": penalty, "total": float(held.sum()),
            "plans": {k: {"vol": vol(w), "moved": float(np.abs(w - now).sum() / 2)} for k, w in plans.items()},
            "rows": [{"key": str(c), **{k: float(w[i]) for k, w in plans.items()}} for i, c in enumerate(risky.columns) if max(w[i] for w in plans.values()) > 0.0005]}


def run_contribution(ctx: Context, amount: float) -> dict:
    """RP15 : un versement réparti sans rien vendre. Un simple calcul : il ramène les avoirs saisis vers l'allocation affichée, qu'elle convienne ou non."""
    held = _held(ctx)
    if not len(held):
        return {"available": False}
    target = ctx.weights.reindex(ctx.panel.columns).fillna(0.0)
    part = contribution_split(held.to_numpy(), target.to_numpy(), amount)
    after, total = held.to_numpy() + part, held.sum()
    gap = lambda v: float(np.abs(v / v.sum() - target.to_numpy()).sum() / 2)
    return {"available": True, "amount": amount, "total": float(total), "gap_before": gap(held.to_numpy()), "gap_after": gap(after),
            "rows": [{"key": str(c), "value": float(held[c]), "target": float(target[c]), "before": float(held[c] / total), "part": float(part[i]),
                      "after": float(after[i] / after.sum())} for i, c in enumerate(ctx.panel.columns) if held[c] > 0 or target[c] > 0.0005]}


def run_location(ctx: Context, total: float, years: int, rooms: dict[str, float], assets: dict[str, dict]) -> dict:
    """RP16 : dans quelle enveloppe chaque support rapporterait le plus APRÈS impôts, si les rendements saisis se réalisaient. Rien n'est estimé ici."""
    target = {k: float(w) * total for k, w in ctx.weights.items() if w > 0.0005}
    missing = [k for k in target if k not in assets]
    if missing:
        return {"available": False, "missing": missing}
    euro = set(ctx.params.euro_keys)
    known = {k: Asset(assets[k]["growth"] / 100, assets[k]["income"] / 100, assets[k]["pea"], k in euro) for k in target}
    try:
        got = locate(known, target, years, {k: v for k, v in rooms.items() if v > 0})
    except ValueError as exc:
        raise service.AnalysisError(str(exc)) from exc
    return {"available": True, "years": years, "total": total, "kinds": list(got["placement"].columns), "net": got["net"], "net_worst": got["net_worst"],
            "annual_gain": annual_gain(got["net"], got["net_worst"], years) if got["net_worst"] > 0 else None,
            "rows": [{"key": str(k), "amount": target[k], "placed": [float(v) for v in row]} for k, row in got["placement"].iterrows()]}


def _target(ctx: Context, centering: str) -> float | None:
    return None if centering == "historique" else ctx.expected


def run_frontier(ctx: Context) -> dict:
    """Frontière rééchantillonnée de la fenêtre de l'allocation, sous les contraintes du profil (QT42)."""
    bounds, groups = service._constraints_for(ctx.panel, ctx.params)
    try:
        got = optimize.resampled_frontier(ctx.panel, ctx.cash, 1.0, bounds, groups, draws=FRONTIER_DRAWS, ranks=FRONTIER_RANKS)
    except ValueError as exc:
        raise service.AnalysisError(str(exc)) from exc
    mean, cov = ctx.panel.mean().to_numpy() * FREQ, ctx.panel.cov().to_numpy() * FREQ
    place = lambda W: [{"vol": float(math.sqrt(max(w @ cov @ w, 0.0))), "ret": float(w @ mean)} for w in W]
    return {"keys": got["columns"], "draws": len(got["cloud"]), "ranks": FRONTIER_RANKS, "classic": place(got["classic"]), "resampled": place(got["weights"]),
            "weights": got["weights"].round(4).tolist(), "classic_weights": got["classic"].round(4).tolist(),
            "cloud": got["cloud"].round(3).tolist()}


def run_lump(ctx: Context, amount: float, spread_months: int, hold_months: int) -> dict:
    return lump_vs_spread(ctx.returns, ctx.panel[ctx.cash], amount, spread_months, hold_months)


def run_withdrawal(ctx: Context, capital: float, monthly: float, inflation: float, years: int, centering: str, approx: bool) -> dict:
    n = APPROX_PATHS if approx else EXACT_PATHS
    paths = projection.draw_paths(ctx.panel, ctx.weights, list(ctx.params.euro_keys), years, _target(ctx, centering), n=n)
    fee = ctx.params.envelope["mgmt_fee"]
    return {**withdrawal(paths, capital, monthly, inflation, fee), "rules": guarded(paths, capital, monthly, inflation, fee), "approx": approx}


def run_saving(ctx: Context, initial: float, monthly: float, years: int, centering: str, approx: bool) -> dict:
    """La projection de l'épargne avec un autre versement ou une autre durée ; exacte, elle redonne le résultat de l'analyse au même réglage."""
    contrib = {**service._contrib(ctx.params), "initial": initial, "monthly": monthly}
    out = projection.project(ctx.panel, ctx.weights, list(ctx.params.euro_keys), ctx.params.envelope, contrib, years, _target(ctx, centering),
                             n=APPROX_PATHS if approx else EXACT_PATHS, couple=ctx.params.couple, with_needed=False)
    keep = ("years", "invested", "net", "gross", "taxes_median", "prob_goal", "prob_loss", "net_irr_median", "fan", "fan_step")
    return {**{k: out[k] for k in keep}, "goal": contrib.get("goal") or None, "approx": approx}
