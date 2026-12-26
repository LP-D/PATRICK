"""Mesures du lot 6 (RM1 à RM25, ADR 0066) : les nouveaux modèles de risque contre la VaR historique filtrée, hors échantillon.

    python scripts/risk_study.py prix.parquet dossier forecasts [portefeuille]   # prévisions de chaque portefeuille, à lancer d'abord
    python scripts/risk_study.py prix.parquet dossier tails|scenarios|drawdowns|covariance

`prix.parquet` : clôtures quotidiennes, une colonne par symbole (sans lui, `python scripts/risk_study.py prix.parquet . freeze` le crée depuis
les cours stockés, en lecture seule). Portefeuilles d'exemple fixés avant toute mesure, faits d'actifs publics : ce ne sont les positions de personne.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

END = "2026-12-24"
LEVELS = (0.95, 0.99)
US = ("AAPL", "MSFT", "JPM", "XOM", "JNJ", "KO", "CAT", "BA")
EU = ("MC.PA", "SAN.PA", "TTE.PA", "SIE.DE", "BNP.PA", "ASML.AS", "SAP.DE", "AIR.PA")
STOCKS = (*US, "PG", "WMT", "PFE", "GE", *EU)
PORTFOLIOS = {
    "indices": {"^GSPC": 0.5, "^GDAXI": 0.2, "^FTSE": 0.15, "^N225": 0.15},
    "equilibre": {"^GSPC": 0.4, "IEF": 0.4, "GC=F": 0.1, "EEM": 0.1},
    "actions_us": dict.fromkeys(US, 0.125),
    "actions_eu": dict.fromkeys(EU, 0.125),
    "diversifie": {"^GSPC": 0.4, "GC=F": 0.2, "HG=F": 0.2, "BTC-USD": 0.2},
}
FACTORS = ("^GSPC", "^TNX", "DX-Y.NYB")
SYMBOLS = sorted({s for w in PORTFOLIOS.values() for s in w} | set(STOCKS) | set(FACTORS) | {"EURUSD=X", "USDJPY=X", "TLT", "LQD", "^HSI", "^FCHI", "CL=F"})
REFERENCE = "fhs_ewma"


def freeze(path: str) -> None:
    from patrick.data.store import DataStore
    store, out = DataStore(), {}
    for s in SYMBOLS:
        p = store.load_price(s)
        p.index = pd.DatetimeIndex(p.index).tz_localize(None).normalize()
        out[s] = p[~p.index.duplicated(keep="last")]
    pd.DataFrame(out).sort_index().to_parquet(path)


def frame(prices: pd.DataFrame, symbols) -> pd.DataFrame:
    """Rendements entre dates communes à tous les symboles."""
    p = prices.loc[:END, list(symbols)].dropna()
    return p[(p > 0).all(axis=1)].pct_change(fill_method=None).dropna()


# ----------------------------------------------------------------------------------------------------------- prévisions
def forecasts(prices: pd.DataFrame, name: str, folder: Path) -> None:
    from patrick.analysis import risk_covariance as rc
    from patrick.analysis import risk_measures as rm
    from patrick.analysis import risk_models as rmod
    from patrick.analysis import risk_scenarios as rs
    from patrick.analysis import risk_tails as rt
    from patrick.analysis import risk_vine as rv

    w = PORTFOLIOS[name]
    df = frame(prices, w)
    port = pd.Series(df.to_numpy() @ np.array(list(w.values())), index=df.index)
    r, n = port.to_numpy(), len(port)
    ewma, garch = rm.ewma_vol(r), rmod.garch_vol(port)
    fx = prices.loc[:END, list(FACTORS)].ffill().reindex(df.index)
    f = np.column_stack([fx["^GSPC"].pct_change(fill_method=None), fx["^TNX"].diff(), fx["DX-Y.NYB"].pct_change(fill_method=None)])
    f = np.nan_to_num(f)
    line_vol = np.column_stack([rm.ewma_vol(df[c].to_numpy()) for c in df.columns])
    weights = np.array(list(w.values()))
    out: dict[str, np.ndarray] = {"returns": r, "dates": df.index.to_numpy()}
    share = {}
    z = -r / ewma[:n]
    for lvl in LEVELS:
        shares = [s for s in rt.SCAN if s > 1 - lvl + 1e-9]
        fc = {REFERENCE: rm.filtered_var(r, ewma, lvl), "hist": rm.filtered_var(r, np.ones(n + 1), lvl), "fhs_garch": rm.filtered_var(r, garch, lvl),
              "fhs_ewma_1000": rm.filtered_var(r, ewma, lvl, 1000), "fhs_garch_1000": rm.filtered_var(r, garch, lvl, 1000), "evt_ewma": rt.evt_forecasts(r, ewma, lvl), "evt_garch": rt.evt_forecasts(r, garch, lvl),
              "factor": rc.factor_var(r, f, lvl), "pooled": rs.pooled_var(r, ewma, lvl), "caviar_sav": rt.caviar_forecasts(r, lvl, "sav"),
              "caviar_asym": rt.caviar_forecasts(r, lvl, "asymmetric"), "garch_fz": rt.fz_forecasts(r, lvl, "garch_fz"), "gas_1f": rt.fz_forecasts(r, lvl, "gas_1f"),
              "vine": rv.scenario_forecasts(df.to_numpy(), line_vol, weights, lvl), "fhs_lines": rv.scenario_forecasts(df.to_numpy(), line_vol, weights, lvl, vine=False)}
        if not share:
            for t in range(1030, n + 1, 60):
                share[t] = rt.threshold_scan(z[t - 1000:t])["share"]
        each = {s: rt.evt_forecasts(r, ewma, lvl, threshold=s) for s in shares}
        auto = {k: np.full(n + 1, np.nan) for k in ("var", "es")}
        for t, s in share.items():
            pick = s if s in shares else min(shares)
            for k, v in auto.items():
                v[t:t + 60] = each[pick][k][t:t + 60]
        fc["evt_auto"] = auto
        for m, v in fc.items():
            out[f"{m}|{lvl}|var"], out[f"{m}|{lvl}|es"] = v["var"], v["es"]
        out["common_share"] = fc["factor"]["common"]
    for lvl in (0.975, 0.98125, 0.9875, 0.99375):
        for m, v in ((REFERENCE, rm.filtered_var(r, ewma, lvl)), ("hist", rm.filtered_var(r, np.ones(n + 1), lvl)), ("evt_ewma", rt.evt_forecasts(r, ewma, lvl))):
            out[f"{m}|{lvl}|var"] = v["var"]
    out["expectile_ewma"], out["expectile_hist"] = rt.filtered_expectile(r, ewma), rt.filtered_expectile(r, np.ones(n + 1))
    out["shares"] = np.array([np.nan if s is None else s for s in share.values()])
    np.savez(folder / f"{name}.npz", **out)
    print(name, n, "jours")


def holm(ps: dict[str, float]) -> dict[str, float]:
    out, worst = {}, 0.0
    for i, (k, p) in enumerate(sorted(ps.items(), key=lambda e: e[1])):
        worst = max(worst, min(1.0, p * (len(ps) - i)))
        out[k] = worst
    return out


def tails(folder: Path) -> dict:
    """Chaque modèle contre la référence : par portefeuille, puis tous ensemble (écart moyen des portefeuilles de chaque jour)."""
    from patrick.analysis import risk_backtests as rb
    from patrick.analysis import risk_tails as rt
    from patrick.econometrics.forecast_eval import christoffersen
    from patrick.validation.diebold_mariano import diebold_mariano

    res: dict = {"levels": {}, "multi": {}, "expectile": {}, "range": {}, "threshold": {}, "common_share": {}}
    data = {p: dict(np.load(folder / f"{p}.npz", allow_pickle=False)) for p in PORTFOLIOS if (folder / f"{p}.npz").exists()}
    for lvl in LEVELS:
        models = [k.split("|")[0] for k in next(iter(data.values())) if k.endswith(f"|{lvl}|es")]
        gaps, rows, ranges = {m: [] for m in [*models, "median_kept"]}, {}, []
        for p, d in data.items():
            r, idx, n = d["returns"], pd.DatetimeIndex(d["dates"]), len(d["returns"])
            V, E = {m: d[f"{m}|{lvl}|var"][:n] for m in models}, {m: d[f"{m}|{lvl}|es"][:n] for m in models}
            ok = np.all([np.isfinite(V[m]) & np.isfinite(E[m]) & (E[m] > 0) for m in models], axis=0)
            base = rb.fz_loss(r, V[REFERENCE], E[REFERENCE], lvl)
            for m in models:
                hits = r[ok] < -V[m][ok]
                loss = rb.fz_loss(r, V[m], E[m], lvl)
                c = rb.compare_fz(r[ok], (V[m][ok], E[m][ok]), (V[REFERENCE][ok], E[REFERENCE][ok]), lvl)
                chr_ = christoffersen(hits, 1 - lvl)
                rows.setdefault(m, {})[p] = {"n": int(ok.sum()), "rate": float(hits.mean()), "p_kupiec": chr_["unconditional"]["pvalue"], "p_christoffersen": chr_["conditional"]["pvalue"],
                                             "p_dq": rb.dynamic_quantile(r[ok], V[m][ok], lvl)["p"], "score": c["score"], "gap": c["gap"], "p": c["p"]}
                gaps[m].append(pd.Series((loss - base)[ok], index=idx[ok]))
            # RM25 : tous les 250 jours, modèles non rejetés sur les 1 000 précédents, jugés sur les 250 suivants
            days, lo_, hi_, mid, mid_e = np.flatnonzero(ok), [], [], [], []
            used = []
            for s in range(1000, len(days), 250):
                past, nxt = days[s - 1000:s], days[s:s + 250]
                fc = {m: {"var": np.append(V[m][past], V[m][nxt[0]])} for m in models}
                rg = rb.model_range(r[past], fc, lvl)
                kept = [x["model"] for x in rg["models"] if x["kept"]] or [REFERENCE]
                vs = np.array([V[m][nxt] for m in kept])
                lo_.append(vs.min(axis=0))
                hi_.append(vs.max(axis=0))
                mid.append(np.median(vs, axis=0))
                mid_e.append(np.median([E[m][nxt] for m in kept], axis=0))
                used.append((nxt, len(kept)))
            if used:
                at = np.concatenate([u[0] for u in used])
                lo, hi, md, me = map(np.concatenate, (lo_, hi_, mid, mid_e))
                ranges.append({"portfolio": p, "n": len(at), "kept": float(np.mean([u[1] for u in used])), "spread": float(np.median(hi / lo - 1)), "rate_low": float(np.mean(r[at] < -lo)),
                               "rate_median": float(np.mean(r[at] < -md)), "rate_high": float(np.mean(r[at] < -hi))})
                gaps["median_kept"].append(pd.Series(rb.fz_loss(r[at], md, me, lvl) - base[at], index=idx[at]))
        pooled = {}
        for m, g in gaps.items():
            if m == REFERENCE:
                continue
            day = pd.concat(g, axis=1).mean(axis=1)
            dm = diebold_mariano(day.to_numpy(), np.zeros(len(day)), h=1)
            pooled[m] = {"gap": float(day.mean()), "p": dm["p_value"], "n_days": len(day)}
        adj = holm({m: v["p"] for m, v in pooled.items()})
        for m, v in pooled.items():
            v["p_holm"] = adj[m]
        extra = {}                                                                                    # contrôles : même volatilité, même fenêtre
        for a, b in (("evt_ewma", "fhs_ewma_1000"), ("evt_auto", "evt_ewma"), ("evt_garch", "fhs_garch"), ("vine", "fhs_lines"), ("factor", "fhs_ewma"), ("gas_1f", "garch_fz"), *((m, "fhs_garch_1000") for m in ("evt_garch", "caviar_asym", "garch_fz", "median_kept", "fhs_garch"))):
            day = pd.concat([x - y for x, y in zip(gaps[a], gaps[b], strict=True)], axis=1).dropna(how="all").mean(axis=1)
            extra[f"{a} - {b}"] = {"gap": float(day.mean()), "p": diebold_mariano(day.to_numpy(), np.zeros(len(day)), h=1)["p_value"]}
        res["levels"][str(lvl)] = {"by_portfolio": rows, "pooled": pooled, "controls": extra}
        res["range"][str(lvl)] = ranges
    for p, d in data.items():
        r, n = d["returns"], len(d["returns"])
        lv = (0.975, 0.98125, 0.9875, 0.99375)
        fin = np.isfinite(d[f"evt_ewma|{lv[0]}|var"][:n])
        res["multi"][p] = {}
        for m in ("hist", REFERENCE, "evt_ewma"):
            out = rb.multi_quantile(r[fin], {x: d[f"{m}|{x}|var"][:n][fin] for x in lv})
            res["multi"][p][m] = {"p": out["p"], "observed": out["observed"], "expected": out["expected"]}
        tau, a, b = rt.NORMAL_TAU[0.99], d["expectile_ewma"][:n], d["expectile_hist"][:n]
        ok = np.isfinite(a) & np.isfinite(b)
        la, lb = rt.expectile_loss(r[ok], a[ok], tau), rt.expectile_loss(r[ok], b[ok], tau)
        res["expectile"][p] = {"gain": float(1 - la.mean() / lb.mean()), "p": diebold_mariano(la / lb.mean(), lb / lb.mean(), h=1)["p_value"], "n": int(ok.sum())}
        s = d["shares"]
        res["threshold"][p] = {"scans": len(s), "all_rejected": int(np.isnan(s).sum()), "lowest_kept": int((s == rt.SCAN[0]).sum())}
        res["common_share"][p] = [float(v) for v in np.nanquantile(d["common_share"], [0.1, 0.5, 0.9])]
    return res


# ------------------------------------------------------------------------------------------------ scénarios, replis, covariances
def _p(loss_a, loss_b, h: int = 1) -> float:
    """p bilatéral de Diebold et Mariano : l'écart de perte moyenne entre a et b est-il nul ?"""
    from patrick.validation.diebold_mariano import diebold_mariano
    return float(diebold_mariano(np.asarray(loss_a, dtype=float), np.asarray(loss_b, dtype=float), h=h)["p_value"])


def _by_date(rows: pd.DataFrame, a: str, b: str) -> dict:
    """Moyenne de deux pertes et test sur leur écart moyen de chaque date (les séries d'une même date ne sont pas indépendantes)."""
    day = rows.groupby("date")[[a, b]].mean()
    return {a: float(rows[a].mean()), b: float(rows[b].mean()), "p": _p(day[a], day[b]), "n": len(rows), "dates": len(day)}


def scenarios(prices: pd.DataFrame) -> dict:
    from scipy import stats
    from sklearn.covariance import LedoitWolf

    from patrick.analysis import risk_scenarios as rs
    from patrick.analysis.portfolio_risk import STRESS_WINDOWS
    from patrick.analysis.risk_factors import weekly
    res: dict = {}
    # RM9 : quantile du portefeuille les jours où une ligne passe sous sa propre VaR
    rows, level, p = [], 0.95, 0.05
    for name, w in PORTFOLIOS.items():
        df = frame(prices, w)
        X = df.to_numpy()
        port = X @ np.array(list(w.values()))
        for t in range(1000, len(X), 250):
            past, nxt = slice(t - 1000, t), slice(t, t + 250)
            uncond = np.quantile(port[past], p)
            for j, c in enumerate(df.columns):
                a, b = rs.quantile_line(X[past, j], port[past], p)
                slope, icpt = np.polyfit(X[past, j], port[past], 1)
                shift = np.quantile(port[past] - icpt - slope * X[past, j], p)
                for i in np.flatnonzero(X[nxt, j] <= np.quantile(X[past, j], p)) + t:
                    q = {"covar": a + b * X[i, j], "regression": icpt + shift + slope * X[i, j], "var": uncond}
                    rows.append({"date": df.index[i], "portfolio": name, "line": c, **{k: (p - (port[i] < v)) * (port[i] - v) for k, v in q.items()},
                                 **{f"hit_{k}": port[i] < v for k, v in q.items()}})
    d = pd.DataFrame(rows)
    res["RM9"] = {"n": len(d), "level": level, "rate": {k: float(d[f"hit_{k}"].mean()) for k in ("covar", "regression", "var")},
                  "vs_var": _by_date(d, "covar", "var"), "vs_regression": _by_date(d, "covar", "regression")}
    # RM10 : perte moyenne des 1 000 jours suivants quand le marché perd plus de 2 %
    rows = []
    for symbols, market in ((STOCKS[:12], "^GSPC"), (EU, "^GDAXI")):
        df = frame(prices, [*symbols, market])
        for t in range(1000, len(df) - 500, 1000):
            past, nxt = df.iloc[t - 1000:t], df.iloc[t:t + 1000]
            out = rs.marginal_losses(past[list(symbols)], dict.fromkeys(symbols, 1 / len(symbols)), past[market])
            crash = nxt[nxt[market] <= -0.02]
            if not out["available"] or len(crash) < 10:
                continue
            for row in out["rows"]:
                beta = float(np.polyfit(past[market], past[row["symbol"]], 1)[0])
                real = -float(crash[row["symbol"]].mean())
                rows.append({"date": df.index[t], "real": real, "mes": abs(row["loss"] - real), "beta": abs(beta * out["market_loss"] - real),
                             "flat": abs(out["market_loss"] - real), "inside": row["lo"] <= real <= row["hi"], "pred": row["loss"], "pred_beta": beta * out["market_loss"], "m": market})
    d = pd.DataFrame(rows)
    rank = d.groupby(["m", "date"])[["pred", "pred_beta", "real"]].corr("spearman")["real"].unstack()
    res["RM10"] = {"n": len(d), "windows": int(d.groupby(["m", "date"]).ngroups), "mae": {k: float(d[k].mean()) for k in ("mes", "beta", "flat")}, "coverage": float(d["inside"].mean()),
                   "rank": {k: float(rank[k].mean()) for k in ("pred", "pred_beta")}}
    # RM13 : semaines où le taux à 10 ans, ou les actions américaines, bougent beaucoup (10 % des plus grands mouvements passés)
    F = pd.DataFrame({"rates": weekly(prices["^TNX"].loc[:END], "diff"), "equities": weekly(prices["^GSPC"].loc[:END]), "dollar": weekly(prices["DX-Y.NYB"].loc[:END]),
                      "oil": weekly(prices["CL=F"].loc[:END]) if "CL=F" in prices else np.nan}).dropna(axis=1, how="all")
    for shock in ("rates", "equities"):
        rows = []
        for name, w in PORTFOLIOS.items():
            L = pd.DataFrame({c: weekly(prices[c].loc[:END]) for c in w})
            both = pd.concat([F, L], axis=1).dropna()
            y = both[list(w)].to_numpy() @ np.array(list(w.values()))
            for t in range(260, len(both)):
                past = both.iloc[t - 260:t]
                s = float(both[shock].iloc[t])
                if abs(s) < past[shock].abs().quantile(0.9):
                    continue
                move = rs.conditional_scenario(past.cov(), {shock: s}, w)
                X = np.column_stack([np.ones(260), past[list(F)].to_numpy()])
                fixed = float(np.linalg.lstsq(X, y[t - 260:t], rcond=None)[0][1 + list(F).index(shock)]) * s
                rows.append({"date": both.index[t], "conditional": (y[t] - move["portfolio"]) ** 2, "fixed": (y[t] - fixed) ** 2, "zero": y[t] ** 2,
                             "inside": abs(y[t] - move["portfolio"]) <= 1.645 * move["sd"]})
        d = pd.DataFrame(rows)
        res[f"RM13_{shock}"] = {"r2_conditional": float(1 - d["conditional"].sum() / d["zero"].sum()), "r2_fixed": float(1 - d["fixed"].sum() / d["zero"].sum()),
                                "vs_fixed": _by_date(d, "conditional", "fixed"), "vs_zero": _by_date(d, "conditional", "zero"), "coverage_90": float(d["inside"].mean())}
    # RM14 : la pire période de 21 jours de l'année suivante ressemble-t-elle au choc calculé ?
    rows, freq = [], []
    for name, w in PORTFOLIOS.items():
        df = frame(prices, w)
        ww = np.array(list(w.values()))
        for t in range(1000, len(df) - 60, 252):
            past, nxt = df.iloc[t - 1000:t], df.iloc[t:t + 252]
            cov = pd.DataFrame(LedoitWolf().fit(past.to_numpy()).covariance_, index=df.columns, columns=df.columns)
            out = rs.reverse_stress(cov * 21, w, 0.10)
            x = np.array([next(r["move"] for r in out["rows"] if r["symbol"] == c) for c in df.columns])
            sums = (1 + nxt).rolling(21).apply(np.prod, raw=True).dropna() - 1
            worst = sums.iloc[int(np.argmin(sums.to_numpy() @ ww))].to_numpy()

            def cos(v, worst=worst):
                return float(v @ worst / np.linalg.norm(v) / np.linalg.norm(worst))
            rows.append({"date": df.index[t], "reverse": -cos(x), "uniform": -cos(-np.ones(len(w))), "vol": -cos(-np.sqrt(np.diag(cov)))})
            blocks = sums.iloc[::21].to_numpy() @ ww
            freq.append({"n": len(blocks), "seen": int((blocks <= -0.10).sum()), "normal": out["probability"] * len(blocks),
                         "student": rs.reverse_stress(cov * 21, w, 0.10, dof=4)["probability"] * len(blocks)})
    d, f = pd.DataFrame(rows), pd.DataFrame(freq).sum()
    res["RM14"] = {"cosine": {k: float(-d[k].mean()) for k in ("reverse", "uniform", "vol")}, "vs_uniform": _by_date(d, "reverse", "uniform"), "vs_vol": _by_date(d, "reverse", "vol"),
                   "months": int(f["n"]), "seen": int(f["seen"]), "expected_normal": float(f["normal"]), "expected_student4": float(f["student"])}
    # RM15 : six crises, titres traités comme s'ils n'existaient pas encore
    f3 = F[["equities", "rates", "dollar"]]
    rows = []
    W = {c: weekly(prices[c].loc[:END]) for c in STOCKS}
    for key, start, end in STRESS_WINDOWS:
        crisis = f3.loc[(f3.index > pd.Timestamp(start)) & (f3.index <= pd.Timestamp(end) + pd.Timedelta(days=4))].dropna()
        real = {c: float((1 + W[c].reindex(crisis.index).fillna(0)).prod() - 1) for c in STOCKS if W[c].first_valid_index() < crisis.index[0]}
        index = float((1 + crisis["equities"]).prod() - 1)
        for c, y in real.items():
            out = rs.transpose_crisis(W[c].iloc[-260:], f3.iloc[-260:], crisis)
            others = float(np.mean([v for k, v in real.items() if k != c]))
            rows.append({"date": key, "factors": abs(out["return"] - y), "index": abs(index - y), "others": abs(others - y), "inside": out["lo"] <= y <= out["hi"]})
    d = pd.DataFrame(rows)
    res["RM15"] = {"n": len(d), "p_by_crisis": float(stats.ttest_rel(*d.groupby("date")[["factors", "others"]].mean().to_numpy().T).pvalue), "mae": {k: float(d[k].mean()) for k in ("factors", "index", "others")}, "coverage_90": float(d["inside"].mean()),
                   "by_crisis": {str(k): {c: float(v) for c, v in g.items()} for k, g in d.groupby("date")[["factors", "index", "others"]].mean().iterrows()}}
    return res


def drawdowns(prices: pd.DataFrame) -> dict:
    from patrick.analysis import risk_drawdowns as rd
    from patrick.strategylab.robustness import stationary_bootstrap
    series = {n: (frame(prices, w) @ pd.Series(w)) for n, w in PORTFOLIOS.items()} | {c: frame(prices, [c])[c] for c in STOCKS}
    cond, check, water = [], [], []
    horizons = np.array([126, 252, 504])
    for name, s in series.items():
        r = s.to_numpy()
        for year in range(2005, 2026):                                                       # mêmes dates pour toutes les séries
            t = int(s.index.searchsorted(pd.Timestamp(f"{year}-01-01")))
            if t < 1000 or t + 252 > len(r):
                continue
            past, obs = r[max(0, t - 2000):t], float(rd.max_drawdown(r[t:t + 252]))
            draws = {"garch": rd.simulate_drawdown(past, n_paths=800)["draws"], "garch_mean": rd.simulate_drawdown(past, n_paths=800, conditional=False)["draws"],
                     "blocks": rd.max_drawdown(past[stationary_bootstrap(past, 800, 20, 0, length=252)])}
            row: dict = {"date": year, "series": name}
            for k, v in draws.items():
                v = np.sort(v)
                m = len(v)
                row[k] = float(np.abs(v - obs).mean() - (2 * np.arange(1, m + 1) - m - 1) @ v / m ** 2)             # CRPS
                row[f"in50_{k}"], row[f"over95_{k}"] = bool(np.quantile(v, 0.25) <= obs <= np.quantile(v, 0.75)), bool(obs > np.quantile(v, 0.95))
            cond.append(row)
            if t + 504 <= len(r) and year % 2:
                out = rd.drawdown_check(r[t:t + 504], r[t - 1000:t], n_boot=300)
                check.append({"date": year, "theory": out["p_theory"] < 0.05, "blocks": out["p_blocks"] < 0.05})
        x = np.concatenate([[0.0], np.cumsum(np.log1p(r))])
        for t in range(1000, len(r) - 504, 63):
            peak = x[:t + 1].max()
            depth = -np.expm1(x[t] - peak)
            if depth < 0.05:
                continue
            past = np.log1p(r[max(0, t - 2000):t])
            back = np.array([x[t + 1:t + h + 1].max() < peak for h in horizons], dtype=float)
            row = {"date": s.index[t], "depth": depth}
            for k, q in (("drift", rd.not_recovered(depth, horizons, past.mean(), past.std(), len(past))), ("no_drift", rd.not_recovered(depth, horizons, 0.0, past.std()))):
                row |= {f"{k}_{h}": v for h, v in zip(horizons, q, strict=True)}
            water.append(row | {f"real_{h}": v for h, v in zip(horizons, back, strict=True)})
    c, k, d = pd.DataFrame(cond), pd.DataFrame(check), pd.DataFrame(water).sort_values("date").reset_index(drop=True)
    res: dict = {"RM17": {"n": len(c), "years": int(c["date"].nunique()), "crps": {m: float(c[m].mean()) for m in ("garch", "garch_mean", "blocks")},
                          "in50": {m: float(c[f"in50_{m}"].mean()) for m in ("garch", "garch_mean", "blocks")}, "over95": {m: float(c[f"over95_{m}"].mean()) for m in ("garch", "garch_mean", "blocks")},
                          "vs_mean": _by_date(c, "garch", "garch_mean"), "vs_blocks": _by_date(c, "garch", "blocks")},
                 "RM18": {"n": len(k), "alarms_theory": float(k["theory"].mean()), "alarms_blocks": float(k["blocks"].mean()),
                          "alarms_by_year": {str(y): [float(g["theory"].mean()), float(g["blocks"].mean())] for y, g in k.groupby("date")}}, "RM19": {}}
    for h in horizons:                                                                       # référence : fréquence déjà connue à cette date, toutes séries
        known = [d.loc[d["date"] <= t - pd.Timedelta(days=int(h * 1.5)), f"real_{h}"].mean() for t in d["date"]]
        band = np.digitize(d["depth"], [0.10, 0.20])                                         # même chose parmi les replis de même ampleur
        like = [d.loc[(d["date"] <= t - pd.Timedelta(days=int(h * 1.5))) & (band == b), f"real_{h}"].mean() for t, b in zip(d["date"], band, strict=True)]
        e = d.assign(base=known, similar=like).dropna(subset=["base", "similar"])
        for m in ("drift", "no_drift", "base", "similar"):
            e[f"b_{m}"] = ((e[m] if m in ("base", "similar") else e[f"{m}_{h}"]) - e[f"real_{h}"]) ** 2
        quarter = e.groupby(e["date"].dt.to_period("Q"))[["b_drift", "b_no_drift", "b_base", "b_similar"]].mean()
        lag = int(np.ceil(h / 63))
        res["RM19"][str(h)] = {"n": len(e), "quarters": len(quarter), "seen": float(e[f"real_{h}"].mean()), "said_drift": float(e[f"drift_{h}"].mean()), "said_no_drift": float(e[f"no_drift_{h}"].mean()),
                               "brier": {m: float(e[f"b_{m}"].mean()) for m in ("drift", "no_drift", "base", "similar")}, "p_vs_base": _p(quarter["b_drift"], quarter["b_base"], h=lag),
                               "p_vs_similar": _p(quarter["b_drift"], quarter["b_similar"], h=lag)}
    return res


def covariance(prices: pd.DataFrame) -> dict:
    from sklearn.covariance import LedoitWolf
    from sklearn.metrics import adjusted_rand_score

    from patrick.analysis import risk_covariance as rc
    from patrick.analysis.risk_measures import effective_bets
    from patrick.econometrics.forecast_eval import qlike
    res: dict = {}
    df = frame(prices, STOCKS)
    X, N = df.to_numpy(), len(STOCKS)
    w = np.full(N, 1 / N)

    def denoised(past):
        sd = past.std(axis=0, ddof=1)
        return rc.denoised_correlation(pd.DataFrame(past)).to_numpy() * np.outer(sd, sd)
    makers = {"ledoit_wolf": lambda past: LedoitWolf().fit(past).covariance_, "sample": lambda past: np.cov(past.T), "denoised": denoised, "nonlinear": rc.nonlinear_shrinkage}
    rows, minvar, last = [], {k: [] for k in makers}, {}
    for t in range(252, len(X) - 252, 21):
        past, nxt, year = X[t - 252:t], X[t:t + 21], X[t:t + 252]
        future = w * (np.cov(year.T) @ w) / (w @ np.cov(year.T) @ w)
        for k, make in makers.items():
            C = make(past)
            share = w * (C @ w) / (w @ C @ w)
            inv = np.linalg.solve(C, np.ones(N))
            minvar[k].append(nxt @ (inv / inv.sum()))
            rows.append({"date": df.index[t], "model": k, "score": float((np.linalg.slogdet(C)[1] + (nxt * np.linalg.solve(C, nxt.T).T).sum(axis=1)).mean() / N),
                         "accuracy": float(np.abs(share - future).sum()), "moves": float(np.abs(share - last[k]).sum()) if k in last else np.nan})
            last[k] = share
    d = pd.DataFrame(rows)
    piv = {c: d.pivot(index="date", columns="model", values=c).dropna() for c in ("score", "accuracy", "moves")}
    mv = {k: np.concatenate(v) for k, v in minvar.items()}
    res["RM20_RM21"] = {"n_assets": N, "windows": len(piv["score"]), "rows": {k: {"score": float(piv["score"][k].mean()), "p_score": _p(piv["score"][k], piv["score"]["ledoit_wolf"]) if k != "ledoit_wolf" else None,
        "contribution_error": float(piv["accuracy"][k].mean()), "p_contribution": _p(piv["accuracy"][k], piv["accuracy"]["ledoit_wolf"], h=12) if k != "ledoit_wolf" else None,
        "contribution_moves": float(piv["moves"][k].mean()), "minvar_vol": float(mv[k].std() * np.sqrt(252)), "p_minvar": _p(mv[k] ** 2, mv["ledoit_wolf"] ** 2) if k != "ledoit_wolf" else None} for k in makers}}
    # RM22 : corrélations entre places, jugées sur les corrélations hebdomadaires de l'année suivante (fenêtres sans recouvrement)
    names = ["^GSPC", "^GDAXI", "^FTSE", "^FCHI", "^N225", "^HSI"]
    df = frame(prices, names)
    wk = (1 + df).resample("W-FRI").prod() - 1
    up, rows, var = np.triu_indices(len(names), 1), [], []
    wt = np.full(len(names), 1 / len(names))
    for t in range(500, len(df) - 260, 260):
        past, day = df.iloc[t - 500:t], df.index[t]
        after, before = wk[wk.index > day + pd.Timedelta(days=6)].iloc[:52], wk[wk.index < day].iloc[-104:]
        S = rc.synchronized_covariance(past)
        sd = np.sqrt(np.diag(S))
        est = {"daily": past.corr().to_numpy(), "synchronized": S.to_numpy() / np.outer(sd, sd), "weekly": before.corr().to_numpy()}
        true = after.corr().to_numpy()
        rows.append({"date": day, **{k: float(np.abs(v[up] - true[up]).mean()) for k, v in est.items()}, "mean_true": float(true[up].mean()), **{f"mean_{k}": float(v[up].mean()) for k, v in est.items()}})
        real = float(np.mean((after.to_numpy() @ wt) ** 2))
        var.append({"date": day, **{k: float(np.asarray(qlike(real, 5 * wt @ C @ wt))) for k, C in (("daily", past.cov().to_numpy()), ("synchronized", S.to_numpy()))},
                    "ratio_daily": real / (5 * wt @ past.cov().to_numpy() @ wt), "ratio_sync": real / (5 * wt @ S.to_numpy() @ wt)})
    d, v = pd.DataFrame(rows), pd.DataFrame(var)
    res["RM22"] = {"windows": len(d), "error": {k: float(d[k].mean()) for k in ("daily", "synchronized", "weekly")}, "mean": {k: float(d[f"mean_{k}"].mean()) for k in ("daily", "synchronized", "weekly", "true")},
                   "p_vs_daily": _p(d["synchronized"], d["daily"]), "p_vs_weekly": _p(d["synchronized"], d["weekly"]), "qlike": {k: float(v[k].mean()) for k in ("daily", "synchronized")},
                   "p_qlike": _p(v["synchronized"], v["daily"]), "variance_ratio": {k: float(v[f"ratio_{k}"].mean()) for k in ("daily", "sync")}}
    # RM23 : investisseur en euros, moitié actions américaines, moitié européennes ; la part et l'effet mesurés tiennent-ils l'année suivante ?
    loc = frame(prices, [*US, *EU, "EURUSD=X"])
    fx, loc = pd.DataFrame({"USD": 1 / (1 + loc["EURUSD=X"]) - 1}), loc[[*US, *EU]]
    cur, weights = {**dict.fromkeys(US, "USD"), **dict.fromkeys(EU, "EUR")}, dict.fromkeys([*US, *EU], 1 / 16)
    out = [rc.currency_risk(loc.iloc[t:t + 252], fx.iloc[t:t + 252], cur, weights) for t in range(0, len(loc) - 251, 252)]
    share, effect = np.array([o["share"] for o in out]), np.array([o["vol_hedged"] / o["vol"] - 1 for o in out])
    res["RM23"] = {"years": len(out), "share": [float(v) for v in np.quantile(share, [0, 0.5, 1])], "hedge_effect": [float(v) for v in np.quantile(effect, [0, 0.5, 1])],
                   "years_hedge_raises_risk": int((effect > 0).sum()), "mae_last_year": float(np.abs(np.diff(effect)).mean()), "mae_past_mean": float(np.mean([abs(effect[i] - effect[:i].mean()) for i in range(1, len(effect))])),
                   "mae_zero": float(np.abs(effect[1:]).mean())}
    # RM24 : les groupes trouvés tiennent-ils l'année suivante ?
    every = [*STOCKS, "GC=F", "IEF", "LQD", "TLT", "EEM"]
    df = frame(prices, every)
    keep, rows = None, []
    ew = dict.fromkeys(every, 1 / len(every))
    for t in range(504, len(df) - 252, 252):
        g = rc.exposure_groups(df.iloc[t - 504:t].cov(), ew, 0.5)
        lab = np.array(list(g["labels"].values()))
        corr = df.iloc[t:t + 252].corr().to_numpy()
        i, j = np.triu_indices(len(every), 1)
        same = lab[i] == lab[j]
        bets = effective_bets(list(ew.values()), df.iloc[t - 504:t].cov().to_numpy())
        nxt = rc.exposure_groups(df.iloc[t:t + 252].cov(), ew, 0.5)["labels"]
        rows.append({"groups": g["n_groups"], "effective": g["effective"], "bets": bets["entropy"] if bets else np.nan, "within": float(corr[i, j][same].mean()) if same.any() else np.nan,
                     "between": float(corr[i, j][~same].mean()), "rand": adjusted_rand_score(lab, list(nxt.values())), "top_share": g["groups"][0]["risk_share"], "top_weight": g["groups"][0]["weight"]})
        keep = g
    res["RM24"] = {"windows": len(rows), "within_above_between": sum(x["within"] > x["between"] for x in rows), "lines": len(every), **{k: float(v) for k, v in pd.DataFrame(rows).mean().items()}, "last": [x["symbols"] for x in keep["groups"]] if keep else []}
    return res


PARTS: dict = {"scenarios": scenarios, "drawdowns": drawdowns, "covariance": covariance}


def main() -> None:
    path, folder, part = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
    if part == "freeze":
        return freeze(path)
    prices = pd.read_parquet(path)
    if part == "forecasts":
        for name in sys.argv[4:] or PORTFOLIOS:
            forecasts(prices, name, folder)
        return None
    res = tails(folder) if part == "tails" else PARTS[part](prices)
    (folder / f"{part}.json").write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
    return print(json.dumps(res, indent=1, ensure_ascii=False)[:6000])


if __name__ == "__main__":
    main()
