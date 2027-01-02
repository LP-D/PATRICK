"""Risque et simulation de portefeuille (page `/risque`) : lecture seule, aucune écriture dans le registre patrimoine.

Trois blocs, tous calculés à partir des cours que le fournisseur de prix du patrimoine sait lire (`wealth.prices`) :

* `risk_report`   : VaR / ES (historique, gaussienne, Cornish-Fisher), test de la VaR hors échantillon, baisse maximale, contributions au risque, corrélations,
                    scénarios historiques (fenêtres de crise) et chocs uniformes sur la part risquée ;
* `backtest`      : simulation « marche avant » de règles d'allocation (poids égaux, inverse de la volatilité, HRP, poids actuels)
                    avec coûts de transaction sur la rotation, attribution par ligne, intervalle de confiance du Sharpe ;
* `rebalance_gaps`: écarts arithmétiques entre les poids actuels et une allocation cible (montants, bande de tolérance, coût estimé).

Hypothèses assumées et affichées : poids constants entre deux dates (rééquilibrage quotidien) pour le risque historique ; cours de
clôture non ajustés des dividendes (comme le registre) ; espèces et dépôts à terme sans variance. Rien ici n'est un conseil :
les écarts à la cible sont de l'arithmétique, pas une recommandation d'opération.
"""
from __future__ import annotations

import math
from collections.abc import Callable

import numpy as np
import pandas as pd

from patrick.analysis import risk_measures as rm
from patrick.analysis import stats_core as sc
from patrick.analysis.risk_measures import loss_quantile as _loss_quantile
from patrick.core.perf import TRADING_DAYS
from patrick.features._utils import safe_pct_change
from patrick.tracking.hrp import hrp_weights
from patrick.wealth import ledger, performance

MAX_POINTS = 700
LEVELS = (0.95, 0.99)
METHODS = ("equal", "inv_vol", "hrp", "current")
VAR_WINDOW = 250                            # rendements passés qui servent à estimer la VaR de chaque jour testé (un an de bourse)
CF_Z_RANGE = 5.0                            # domaine de Cornish-Fisher : quantile croissant exigé sur ±5 écarts-types (6e-7 de probabilité au-delà)
MIN_INDEPENDENT_WINDOWS = 20                # sous ce nombre de fenêtres sans recouvrement, la VaR à plusieurs jours n'est pas mesurée
MIN_COVERAGE = 0.5                          # part minimale du poids risqué qui doit exister sur une fenêtre de crise

# Fenêtres de crise : date de sommet → date de creux de l'indice S&P 500 (cours de clôture historiques).
STRESS_WINDOWS = (
    ("dotcom", "2000-03-24", "2002-10-09"),
    ("gfc", "2007-10-09", "2009-03-09"),
    ("euro_debt", "2011-07-22", "2011-10-03"),
    ("q4_2018", "2018-09-20", "2018-12-24"),
    ("covid", "2020-02-19", "2020-03-23"),
    ("bear_2022", "2022-01-03", "2022-10-12"),
)
SHOCKS = (-0.10, -0.20, -0.30)

PriceFn = Callable[[str], pd.Series | None]


# ------------------------------------------------------------------------------------------------------------ positions
def resolve_holdings(conn, prices: PriceFn, source: str = "real") -> dict:
    """Positions à analyser : `real` (tout le patrimoine réel consolidé), `fictive` ou l'identifiant d'un compte.

    Renvoie `{label, total, cash, rows: [{symbol, value, weight, is_term_deposit}], accounts}` ; les poids sont rapportés au total
    (espèces et dépôts à terme inclus)."""
    accounts = ledger.list_accounts(conn)
    if source in ("real", "fictive"):
        chosen = [a for a in accounts if a["mode"] == source]
    else:
        chosen = [a for a in accounts if a["account_id"] == source]
    rows: dict[str, dict] = {}
    cash = 0.0
    for acc in chosen:
        h = performance.holdings_table(ledger.list_movements(conn, acc["account_id"]), prices, account=acc)
        cash += h["cash"]
        for r in h["rows"]:
            c = rows.setdefault(r["symbol"], {"symbol": r["symbol"], "value": 0.0, "is_term_deposit": r["is_term_deposit"]})
            c["value"] += float(r["value"] or 0.0)
    invested = sum(r["value"] for r in rows.values())
    total = cash + invested
    warnings: list[str] = []
    if cash < -1e-6:                                    # solde négatif (mouvements incomplets) : les poids sont rapportés aux positions seules
        warnings.append("negative_cash")
        total = invested
    for r in rows.values():
        r["weight"] = r["value"] / total if total > 0 else None
    out = sorted(rows.values(), key=lambda r: -r["value"])
    return {"source": source, "total": total, "cash": cash, "rows": out, "warnings": warnings,
            "accounts": [{"account_id": a["account_id"], "name": a["name"], "mode": a["mode"], "kind": a["kind"]} for a in accounts]}


def risky_weights(holdings: dict) -> dict[str, float]:
    """Poids (sur le total) des lignes cotées ; espèces et dépôts à terme sont exclus (variance nulle)."""
    return {r["symbol"]: r["weight"] for r in holdings["rows"] if not r["is_term_deposit"] and r["weight"] and r["weight"] > 0}


def load_prices(symbols, prices: PriceFn, min_obs: int = 60) -> tuple[dict[str, pd.Series], list[dict]]:
    """Séries exploitables (au moins `min_obs` rendements) et liste des exclusions motivées."""
    usable: dict[str, pd.Series] = {}
    excluded: list[dict] = []
    for s in symbols:
        ser = prices(s)
        if ser is None or len(ser.dropna()) <= min_obs:
            excluded.append({"symbol": s, "reason": "no_data" if ser is None else "short_history", "n": 0 if ser is None else len(ser.dropna())})
        else:
            usable[s] = ser.dropna()
    return usable, excluded


def returns_frame(series: dict[str, pd.Series], lookback: int | None = None) -> pd.DataFrame:
    """Rendements journaliers alignés sur les dates communes (jointure interne, comme la covariance du dépôt)."""
    df = pd.DataFrame({s: safe_pct_change(v) for s, v in series.items()}).dropna(how="any")
    return df.iloc[-lookback:] if lookback else df


def common_window(series: dict[str, pd.Series], weights: dict[str, float], wanted: int | None = None, max_steps: int = 3) -> dict:
    """CO12 : quelle ligne raccourcit la fenêtre commune, et combien de jours son retrait rendrait.

    La plus récente n'est pas toujours la coupable : une ligne dont les cours s'arrêtent, ou qui cote sur un autre calendrier, coupe aussi.
    On retire donc à chaque étape la ligne qui rend le plus de jours (à égalité, la plus récente), tant que la fenêtre reste plus courte que
    `wanted` et au plus `max_steps` fois : deux lignes récentes ensemble ne rendent rien si une seule part."""
    present = pd.DataFrame({s: safe_pct_change(v) for s, v in series.items()}).notna()
    n = int(present.all(axis=1).sum())
    out: dict = {"n": n, "short": wanted is None or n < wanted, "steps": []}
    left, current = list(series), n
    while out["short"] and len(left) > 1 and len(out["steps"]) < max_steps and (wanted is None or current < wanted):
        missing = ~present[left]
        alone = missing.sum(axis=1) == 1                                    # jours perdus par la faute d'une seule ligne
        gain = {s: int((missing[s] & alone).sum()) for s in left}
        worst = max(left, key=lambda s: (gain[s], series[s].index[0]))
        if gain[worst] == 0 and all(series[s].index[0] == series[worst].index[0] and series[s].index[-1] == series[worst].index[-1] for s in left):
            break                                                           # même période pour toutes : aucune n'est en cause
        current += gain[worst]
        left.remove(worst)
        out["steps"].append({"symbol": worst, "weight": float(weights.get(worst, 0.0)), "first": str(series[worst].index[0].date()),
                             "last": str(series[worst].index[-1].date()), "n": current, "gain": gain[worst]})
    while out["steps"] and out["steps"][-1]["gain"] == 0:                   # retirer cette ligne ne rend rien : inutile de la citer
        out["steps"].pop()
    return out


# ------------------------------------------------------------------------------------------------------------- VaR / ES
def _z(level: float) -> float:
    from scipy.stats import norm
    return float(norm.ppf(1.0 - level))


def cornish_fisher_valid(skew: float, kurt: float) -> bool:
    """Le quantile de Cornish-Fisher est-il croissant sur ±`CF_Z_RANGE` ? Hors de ce domaine, il peut baisser quand la confiance monte.

    Sa dérivée en z est le trinôme a·z² + b·z + c ci-dessous. L'exiger positive pour tout z réel écarterait un échantillon presque
    gaussien dont l'aplatissement est à peine négatif, pour un défaut situé à 20 écarts-types : on borne donc z."""
    if not (math.isfinite(skew) and math.isfinite(kurt)):
        return False
    a, b, c = kurt / 8 - skew * skew / 6, skew / 3, 1 - kurt / 8 + 5 * skew * skew / 36
    points = [-CF_Z_RANGE, CF_Z_RANGE]
    if a > 0 and abs(b / (2 * a)) < CF_Z_RANGE:
        points.append(-b / (2 * a))
    return all(a * z * z + b * z + c > 0 for z in points)


def var_es(returns, level: float = 0.95, horizon: int = 1) -> dict:
    """Perte (valeur positive) non dépassée avec la probabilité `level`, et perte moyenne au-delà (ES).

    Trois estimations : historique (percentile des rendements réels), gaussienne (moyenne et écart-type) et Cornish-Fisher
    (gaussienne corrigée de l'asymétrie et de l'aplatissement).

    Horizon h, rendements supposés indépendants : la moyenne est multipliée par h et l'écart à la moyenne par racine(h).
    * gaussienne : formule exacte pour une somme de h rendements gaussiens ;
    * Cornish-Fisher : même règle, avec l'asymétrie divisée par racine(h) et l'excès d'aplatissement par h (cumulants d'une somme) ;
    * historique : l'écart entre le percentile et la moyenne est multiplié par racine(h), pour rester comparable aux deux autres. C'est une
      approximation, car elle garde la forme de la distribution à un jour ; `var_overlapping` donne la mesure directe.

    `cf_status` : `ok`, `out_of_domain` (pas de chiffre, voir `cornish_fisher_valid`) ou None (non mesurable)."""
    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    n = len(r)
    if n < 30:
        return {"n": n, "level": level, "horizon": horizon, "skew": None, "kurt": None, "hist": None, "es_hist": None, "gauss": None,
                "es_gauss": None, "cf": None, "cf_status": None}
    root = math.sqrt(horizon)
    mu, sd = float(r.mean()), float(r.std(ddof=1))

    def loss(deviation: float) -> float:
        return max(0.0, -(mu * horizon + deviation * root))

    q = float(_loss_quantile(r, level))
    tail = r[r <= q]
    z = _z(level)
    from scipy.stats import kurtosis, norm, skew
    s = k = cf = status = None
    if sd > 1e-12:
        s, k = float(skew(r)), float(kurtosis(r))        # k : excès d'aplatissement
        sh, kh = s / root, k / horizon
        status = "ok" if cornish_fisher_valid(sh, kh) else "out_of_domain"
        if status == "ok":
            zcf = z + (z * z - 1) * sh / 6 + (z ** 3 - 3 * z) * kh / 24 - (2 * z ** 3 - 5 * z) * sh * sh / 36
            cf = loss(zcf * sd)
    return {"n": n, "level": level, "horizon": horizon, "skew": s, "kurt": k,
            "hist": loss(q - mu), "es_hist": loss(float(tail.mean()) - mu) if len(tail) else None,
            "gauss": loss(z * sd), "es_gauss": loss(-sd * float(norm.pdf(z)) / (1.0 - level)), "cf": cf, "cf_status": status}


def var_overlapping(returns, level: float = 0.95, horizon: int = 10) -> dict:
    """VaR à `horizon` jours mesurée directement : percentile des sommes glissantes de `horizon` rendements, sans hypothèse d'indépendance.

    Deux fenêtres voisines partagent presque tous leurs jours : l'information vient de `independent` = n // horizon fenêtres sans
    recouvrement. `thin_tail` : moins d'une fenêtre indépendante attendue au-delà de la VaR, le chiffre tient alors à un seul épisode."""
    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    windows, independent = max(0, len(r) - horizon + 1), len(r) // horizon
    out = {"value": None, "windows": windows, "independent": independent, "thin_tail": bool(round(independent * (1.0 - level), 9) < 1.0)}
    if independent >= MIN_INDEPENDENT_WINDOWS:
        sums = np.lib.stride_tricks.sliding_window_view(r, horizon).sum(axis=1)
        out["value"] = max(0.0, -float(_loss_quantile(sums, level)))
    return out


# ------------------------------------------------------------------------------------------------ test hors échantillon
def rolling_var(returns, level: float = 0.95, window: int = VAR_WINDOW) -> np.ndarray:
    """VaR historique de chaque jour t, estimée sur les rendements t - window … t - 1 seulement (NaN tant que l'historique manque)."""
    r = np.asarray(returns, dtype=float)
    out = np.full(len(r), np.nan)
    past = np.lib.stride_tricks.sliding_window_view(r, window)[:-1] if len(r) > window else np.empty((0, window))   # ligne i : passé du jour i + window
    for i in range(0, len(past), 4096):                                                             # par blocs : la vue entière serait recopiée en mémoire
        block = past[i:i + 4096]
        out[window + i:window + i + len(block)] = np.maximum(0.0, -_loss_quantile(block, level, axis=1))
    return out


def var_backtest(returns: pd.Series, level: float = 0.95, tested: int = 504, window: int = VAR_WINDOW) -> dict:
    """La VaR historique annoncée la veille a-t-elle été dépassée aussi souvent que prévu ? Jugée sur les `tested` derniers jours de `returns`.

    Chaque jour est comparé à une VaR qui ne connaît que son passé (`rolling_var`), puis Kupiec (fréquence) et Christoffersen (dépassements
    groupés) jugent la suite de dépassements. Il faut au moins 100 jours testés et 2,5 dépassements attendus, sinon `measurable` est faux."""
    from patrick.econometrics.forecast_eval import christoffersen
    p = 1.0 - level
    var = rolling_var(returns.to_numpy(), level, window)
    first = max(window, len(returns) - tested)
    r, var = returns.iloc[first:], var[first:]
    n, min_days = len(r), max(100, round(2.5 / p))
    out = {"level": level, "window": window, "n": n, "min_days": min_days, "measurable": n >= min_days, "expected": n * p,
           "breaches": None, "p_kupiec": None, "p_independence": None, "p_joint": None, "days": [], "start": None, "end": None}
    if n < min_days:
        return out
    hits = r.to_numpy() < -var
    day = [str(d.date()) if hasattr(d, "date") else str(d) for d in r.index]
    test = christoffersen(hits, p)
    out.update({"breaches": int(hits.sum()), "p_kupiec": test["unconditional"]["pvalue"], "start": day[0], "end": day[-1],
                "days": [{"date": day[i], "return": float(r.iloc[i]), "var": float(var[i])} for i in np.flatnonzero(hits)]})
    if out["breaches"] >= 2:                                                                         # sous deux dépassements, rien à dire de leur regroupement
        out["p_independence"], out["p_joint"] = test["independence"]["pvalue"], test["conditional"]["pvalue"]
    return out


def _returns_curve(port_full: pd.Series, n_shown: int, backtests: list[dict]) -> dict:
    """Rendements journaliers affichés et VaR hors échantillon ; la courbe allégée garde toujours les jours de dépassement."""
    shown = port_full.iloc[-n_shown:]
    dates = [str(d.date()) for d in shown.index]
    keep = {d["date"] for bt in backtests for d in bt["days"]}
    idx = sorted(set(sc.thin_indices(len(shown), MAX_POINTS).tolist()) | {i for i, d in enumerate(dates) if d in keep})
    var = {f"{lvl:g}": rolling_var(port_full.to_numpy(), lvl)[-n_shown:] for lvl in LEVELS}
    return {"dates": [dates[i] for i in idx], "returns": [float(shown.iloc[i]) for i in idx],
            "var": {k: [float(v[i]) if np.isfinite(v[i]) else None for i in idx] for k, v in var.items()}}


# ----------------------------------------------------------------------------------------------------- contributions
def risk_contributions(weights: dict[str, float], cov: pd.DataFrame) -> list[dict]:
    """Contribution de chaque ligne à la volatilité du portefeuille (théorème d'Euler) : w_i·(Σw)_i / σ_p.

    Les poids sont ceux sur le total ; la somme des contributions vaut la volatilité du portefeuille (annualisée)."""
    syms = list(cov.index)
    w = np.array([weights.get(s, 0.0) for s in syms], dtype=float)
    C = cov.to_numpy(dtype=float)
    var = float(w @ C @ w)
    if var <= 0:
        return []
    vol = math.sqrt(var)
    marginal = C @ w / vol
    comp = w * marginal
    ann = math.sqrt(TRADING_DAYS)
    out = []
    for i, s in enumerate(syms):
        out.append({"symbol": s, "weight": float(w[i]), "vol": float(math.sqrt(C[i, i]) * ann), "marginal": float(marginal[i] * ann),
                    "contribution": float(comp[i] * ann), "share": float(comp[i] / vol)})
    out.sort(key=lambda r: -r["share"])
    return out


def _ledoit_wolf(df: pd.DataFrame) -> pd.DataFrame:
    from sklearn.covariance import LedoitWolf
    lw = LedoitWolf().fit(df.to_numpy())
    cov = pd.DataFrame(lw.covariance_, index=df.columns, columns=df.columns)
    cov.attrs["shrinkage"] = float(lw.shrinkage_)
    return cov


# --------------------------------------------------------------------------------------------------------------- crises
def stress_windows(series: dict[str, pd.Series], weights: dict[str, float], windows=STRESS_WINDOWS) -> list[dict]:
    """Rendement qu'aurait eu la part risquée actuelle sur chaque fenêtre de crise historique.

    Seules les lignes cotées sur toute la fenêtre comptent ; les poids sont renormalisés sur elles et la couverture est affichée.
    Sous `MIN_COVERAGE` de couverture le résultat est marqué insuffisant plutôt que présenté comme une mesure.
    `missing` (AM7) : les lignes qui manquent, leur poids et pourquoi (`no_data`, `late` : cotée après le début, `stopped` : arrêtée avant la fin,
    `no_fx` : cotée, mais aucun taux de change connu si tôt)."""
    risky_total = sum(weights.values())
    out = []
    for key, start, end in windows:
        t0, t1 = pd.Timestamp(start), pd.Timestamp(end)
        legs, missing, covered = [], [], 0.0
        for s, w in weights.items():
            ser = series.get(s)
            if ser is None or not len(ser):
                missing.append({"symbol": s, "weight": w, "reason": "no_data", "date": None})
                continue
            if ser.index.min() > t0 or ser.index.max() < t1:
                late = ser.index.min() > t0
                missing.append({"symbol": s, "weight": w, "reason": ("no_fx" if (ser.attrs.get("fx") or {}).get("dropped") else "late") if late else "stopped", "date": str((ser.index.min() if late else ser.index.max()).date())})
                continue
            a = ser[ser.index <= t0]
            b = ser[ser.index <= t1]
            if a.empty or b.empty or float(a.iloc[-1]) <= 0:
                continue
            ret = float(b.iloc[-1]) / float(a.iloc[-1]) - 1.0
            legs.append({"symbol": s, "weight": w, "return": ret, "contribution": w * ret})
            covered += w
        cov_share = covered / risky_total if risky_total > 0 else 0.0
        ok = cov_share >= MIN_COVERAGE and covered > 0
        ret = sum(l["weight"] * l["return"] for l in legs) / covered if ok else None
        out.append({"key": key, "start": start, "end": end, "coverage": cov_share, "sufficient": ok,
                    "return_risky": ret, "return_total": ret * risky_total if ret is not None else None,
                    "legs": sorted(legs, key=lambda l: l["return"]), "missing": sorted(missing, key=lambda l: -abs(l["weight"]))})
    return out


def shock_scenarios(weights: dict[str, float], total_cash_share: float) -> list[dict]:
    """Effet d'un choc uniforme sur toutes les lignes cotées (sensibilité, pas une prévision)."""
    risky = sum(weights.values())
    return [{"shock": s, "loss_total": s * risky, "risky_share": risky, "protected_share": total_cash_share} for s in SHOCKS]


def common_returns(holdings: dict, prices: PriceFn, min_obs: int = 60) -> tuple[pd.DataFrame, dict[str, float], dict[str, pd.Series]]:
    """Rendements communs de tout l'historique, poids et cours des lignes cotées exploitables (vides s'il n'y en a pas)."""
    weights = risky_weights(holdings) if holdings["total"] > 0 else {}
    series, _ = load_prices(list(weights), prices, min_obs)
    return (returns_frame(series) if series else pd.DataFrame()), {s: weights[s] for s in series}, series


# ------------------------------------------------------------------------------------------------------------------ rapport
def risk_report(holdings: dict, prices: PriceFn, lookback: int = 504, min_obs: int = 60) -> dict:
    weights = risky_weights(holdings)
    out: dict = {"label": holdings["source"], "total": holdings["total"], "cash": holdings["cash"], "holdings": holdings["rows"],
                 "accounts": holdings["accounts"], "lookback": lookback, "weights_risky": weights,
                 "warnings": holdings.get("warnings", []), "risky_share": float(sum(weights.values())), "excluded": [], "dates": [], "available": False}
    if not weights or holdings["total"] <= 0:
        return out
    series, excluded = load_prices(list(weights), prices, min_obs)
    out["excluded"] = excluded
    if not series:
        return out
    full = returns_frame(series)                                            # l'historique d'avant la fenêtre sert d'amorce au test de la VaR
    df = full.iloc[-lookback:]
    out["common"] = common_window(series, weights, lookback)
    if len(df) < min_obs:
        out["excluded"] += [{"symbol": "*", "reason": "common_window", "n": len(df)}]
        return out
    w = {s: weights[s] for s in df.columns}
    covered = sum(w.values())
    wv = np.array([w[s] for s in df.columns])
    port_full = pd.Series(full.to_numpy() @ wv, index=full.index)          # rendement total (la part non cotée contribue 0)
    port = port_full.iloc[-len(df):]
    eq = sc.equity_from_returns(port.to_numpy())
    dd = sc.drawdown_series(eq)
    cov = _ledoit_wolf(df)
    es_part = rm.es_contributions(df, w)
    contrib = [{**c, **es_part.get(c["symbol"], {"es": None, "es_share": None})} for c in risk_contributions(w, cov)]
    pvol = float(sum(c["contribution"] for c in contrib)) if contrib else None
    risk_rows = []
    for lvl in LEVELS:
        for hz in (1, 10):
            v = var_es(port.to_numpy(), lvl, hz)
            risk_rows.append({**v, "overlap": var_overlapping(port.to_numpy(), lvl, hz) if hz > 1 else None,
                              "ci": rm.var_es_intervals(port.to_numpy(), lvl) if hz == 1 else None})
    backtests = [var_backtest(port_full, lvl, tested=len(df)) for lvl in LEVELS]
    quoted = {s: v.dropna() for s in weights if (v := series[s] if s in series else prices(s)) is not None}      # AM7 : les lignes exclues comptent aussi
    idx = sc.thin_indices(len(port), MAX_POINTS)
    corr = df.corr()
    order = [c["symbol"] for c in contrib]
    out.update({
        "available": True, "start": str(df.index[0].date()), "end": str(df.index[-1].date()), "n_days": len(df),
        "covered_weight": float(covered), "shrinkage": cov.attrs.get("shrinkage"), "volatility": pvol,
        "bets": rm.effective_bets(wv, cov.to_numpy()), "perf": sc.performance_summary(port.to_numpy()), "var": risk_rows, "contributions": contrib,
        "var_backtest": backtests, "returns_curve": _returns_curve(port_full, len(df), backtests),
        "dates": [str(df.index[i].date()) for i in idx], "equity": [float(eq[i]) for i in idx], "drawdown": [float(dd[i]) for i in idx],
        "worst_days": [{"date": str(d.date()), "return": float(v)} for d, v in port.nsmallest(8).items()],
        "correlation": {"symbols": order, "values": [[float(corr.loc[a, b]) for b in order] for a in order],
                        "ci": rm.correlation_intervals(df[order]) if len(order) > 1 else None},
        "regimes": rm.correlation_regimes(full[order], w), "stress": stress_windows(quoted, weights), "shocks": shock_scenarios(w, 1.0 - float(sum(weights.values()))),
    })
    return sc.jsonable(out)


# ------------------------------------------------------------------------------------------------------------ allocation
def target_weights(method: str, window: pd.DataFrame, current: dict[str, float] | None = None) -> pd.Series:
    """Poids cibles (somme 1, long seulement) d'une règle d'allocation calculés sur une fenêtre de rendements passés."""
    cols = list(window.columns)
    n = len(cols)
    if method == "equal" or n == 1:
        return pd.Series(1.0 / n, index=cols)
    if method == "current":
        w = pd.Series({c: max((current or {}).get(c, 0.0), 0.0) for c in cols})
        return w / w.sum() if w.sum() > 0 else pd.Series(1.0 / n, index=cols)
    vol = window.std(ddof=1).replace(0, np.nan)
    if method == "inv_vol":
        iv = (1.0 / vol).fillna(0.0)
        return iv / iv.sum() if iv.sum() > 0 else pd.Series(1.0 / n, index=cols)
    if method == "hrp":
        return hrp_weights(_ledoit_wolf(window))
    raise ValueError(f"méthode inconnue : {method!r} ({METHODS})")


def backtest_method(df: pd.DataFrame, method: str, lookback: int = 252, rebalance_days: int = 21, cost_bps: float = 10.0,
                    current: dict[str, float] | None = None) -> dict:
    """Simulation marche avant : à chaque date de rééquilibrage, poids calculés avec les `lookback` rendements passés seulement,
    appliqués à partir du jour suivant ; entre deux dates les poids dérivent avec les cours. Coût = rotation × `cost_bps` (un sens)."""
    R = df.to_numpy()
    n, m = R.shape
    cols = list(df.columns)
    if n <= lookback + 1:
        raise ValueError("historique commun trop court pour cette fenêtre d'estimation")
    cost = cost_bps / 1e4
    w = np.zeros(m)
    net = np.full(n - lookback, np.nan)
    gross = np.full(n - lookback, np.nan)
    turnover = np.zeros(n - lookback)
    contrib = np.zeros(m)
    weights_log: list[tuple[int, np.ndarray]] = []
    since = rebalance_days
    for k, t in enumerate(range(lookback, n)):
        if since >= rebalance_days or k == 0:
            target = target_weights(method, df.iloc[t - lookback:t], current).reindex(cols).to_numpy()
            turnover[k] = float(np.abs(target - w).sum())
            w = target
            weights_log.append((t, w.copy()))
            since = 0
        r = R[t]
        g = float(w @ r)
        gross[k] = g
        net[k] = g - cost * turnover[k]
        contrib += w * r
        denom = 1.0 + g
        w = w * (1.0 + r) / denom if denom > 0 else w
        since += 1
    eq = sc.equity_from_returns(net)
    return {"net": net, "gross": gross, "equity": eq, "turnover": turnover, "contrib": contrib, "weights_log": weights_log,
            "dates": df.index[lookback:]}


def _sharpe_stat(r):
    return sc.sharpe(r, TRADING_DAYS)


def backtest(holdings: dict, prices: PriceFn, methods=METHODS, lookback: int = 252, rebalance_days: int = 21, cost_bps: float = 10.0,
             min_obs: int = 60, n_boot: int = 200) -> dict:
    weights = risky_weights(holdings)
    out: dict = {"label": holdings["source"], "lookback": lookback, "rebalance_days": rebalance_days, "cost_bps": cost_bps,
                 "available": False, "excluded": [], "methods": []}
    if len(weights) < 2:
        out["reason"] = "need_two_assets"
        return out
    series, excluded = load_prices(list(weights), prices, min_obs)
    out["excluded"] = excluded
    if len(series) < 2:
        out["reason"] = "need_two_assets"
        return out
    df = returns_frame(series)
    out["common"] = common_window(series, weights, lookback + 61)
    limiting = out["common"]["steps"][0]["symbol"] if out["common"]["steps"] else max(series, key=lambda s: series[s].index.min())
    out["common_start"] = str(df.index[0].date()) if len(df) else None
    out["limiting_asset"] = limiting
    if len(df) <= lookback + 60:
        out["reason"] = "short_common_window"
        out["n_common"] = len(df)
        return out
    cur = {s: weights[s] for s in df.columns}
    results = {}
    for m in methods:
        if m not in METHODS:
            continue
        results[m] = backtest_method(df, m, lookback, rebalance_days, cost_bps, cur)
    dates = results[next(iter(results))]["dates"]
    idx = sc.thin_indices(len(dates), MAX_POINTS)
    out.update({"available": True, "assets": list(df.columns), "start": str(dates[0].date()), "end": str(dates[-1].date()),
                "n_days": len(dates), "dates": [str(dates[i].date()) for i in idx]})
    for m, res in results.items():
        net, gross = res["net"], res["gross"]
        perf = sc.performance_summary(net)
        ci = sc.block_bootstrap(_sharpe_stat, (net,), block=20, n_boot=n_boot)
        years = len(net) / TRADING_DAYS
        total_cost = float(np.nansum(gross - net))
        dd = sc.drawdown_series(res["equity"])
        wl = res["weights_log"]
        step = max(1, len(wl) // 60)
        out["methods"].append({
            "method": m, "perf": perf, "sharpe_ci": ci, "turnover_annual": float(res["turnover"].sum() / years) if years > 0 else None,
            "cost_total": total_cost, "cost_annual": total_cost / years if years > 0 else None,
            "equity": [float(res["equity"][i]) for i in idx], "drawdown": [float(dd[i]) for i in idx],
            "attribution": sorted([{"symbol": s, "contribution": float(c)} for s, c in zip(df.columns, res["contrib"], strict=True)],
                                  key=lambda r: -r["contribution"]),
            "weights": {"dates": [str(df.index[t].date()) for t, _ in wl[::step]], "symbols": list(df.columns),
                        "values": [[float(x) for x in w] for _, w in wl[::step]]},
            "last_weights": {s: float(x) for s, x in zip(df.columns, wl[-1][1], strict=True)},
        })
    return sc.jsonable(out)


# ---------------------------------------------------------------------------------------------------------------- écarts
def rebalance_gaps(holdings: dict, prices: PriceFn, method: str = "hrp", tolerance: float = 0.05, cost_bps: float = 10.0,
                   lookback: int = 252, min_obs: int = 60) -> dict:
    """Écarts entre poids actuels et allocation cible, sur la part risquée cotée.

    La cible est calculée sur la part risquée (somme des poids risqués conservée) ; les espèces et dépôts à terme ne bougent pas.
    Montants signés : positif = la ligne serait en dessous de la cible, négatif = au-dessus. Arithmétique uniquement."""
    weights = risky_weights(holdings)
    out: dict = {"method": method, "tolerance": tolerance, "cost_bps": cost_bps, "available": False, "rows": [], "excluded": []}
    if len(weights) < 2 or holdings["total"] <= 0:
        out["reason"] = "need_two_assets"
        return out
    series, excluded = load_prices(list(weights), prices, min_obs)
    out["excluded"] = excluded
    if len(series) < 2:
        out["reason"] = "need_two_assets"
        return out
    df = returns_frame(series, lookback)
    if len(df) < min_obs:
        out["reason"] = "short_common_window"
        return out
    risky_total = sum(weights[s] for s in df.columns)
    cur = {s: weights[s] / risky_total for s in df.columns}
    tgt = target_weights(method, df, cur)
    total = holdings["total"]
    rows = []
    for s in df.columns:
        gap = float(tgt[s] - cur[s]) * risky_total
        rows.append({"symbol": s, "current": float(cur[s] * risky_total), "target": float(tgt[s] * risky_total), "gap": gap,
                     "amount": gap * total, "outside_band": abs(gap) > tolerance})
    rows.sort(key=lambda r: -abs(r["gap"]))
    turnover = float(sum(abs(r["amount"]) for r in rows))
    out.update({"available": True, "rows": rows, "total": total, "risky_share": risky_total, "turnover_amount": turnover,
                "cost_estimate": turnover * cost_bps / 1e4, "n_outside": int(sum(r["outside_band"] for r in rows)),
                "as_of": str(df.index[-1].date())})
    return sc.jsonable(out)
