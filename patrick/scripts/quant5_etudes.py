"""Taille, puissance et exemples réels des tests et études du lot 5 (VO12 à VO23). Lecture seule des caches locaux.

    python scripts/quant5_etudes.py ETUDE     (une des clés de `STUDIES`)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))

from quant5_mesures import (
    PANEL,
    cache_dir,
    fred,
    ohlc,
)

from patrick.core import paths
from patrick.econometrics import har_extended as HX
from patrick.econometrics import realized_measures as RM
from patrick.econometrics import simulate as SIM
from patrick.validation.fdr import benjamini_hochberg


def index_close(symbol: str) -> pd.Series:
    """Clôture d'un indice dans le magasin local (lecture directe du dernier instantané, sans passer par l'ingestion)."""
    root = paths.data_root() / "store"
    entries = json.loads((root / "_index.json").read_text(encoding="utf-8"))[f"raw_{symbol}"]["snapshots"]
    longest = max(entries, key=lambda e: (str(e.get("date_max", "")), e.get("rows", 0)))
    df = pd.read_parquet(longest["path"])
    column = next((c for c in (symbol, symbol.replace("^", "IDX_"), symbol.replace("^", "_"), "Close") if c in df.columns), df.columns[0])
    s = df[column].astype(float).dropna()
    s.index = pd.DatetimeIndex(s.index).normalize()
    s = s[(s > 0) & (s.index.dayofweek < 5)]
    return s[s.diff() != 0].rename(symbol)                      # le magasin prolonge les jours fériés : une valeur strictement répétée n'est pas une séance


def close(symbol: str) -> pd.Series:
    p = cache_dir() / f"ohlc_{symbol}_2000-01-01.parquet"
    return pd.read_parquet(p)["Close"].dropna().astype(float).rename(symbol) if p.exists() else index_close(symbol)


def weekly(s: pd.Series) -> pd.Series:
    return s.resample("W-FRI").last().dropna()


def rate(pvalues, level: float = 0.05) -> str:
    p = np.asarray(pvalues)
    return f"{np.mean(p <= level):.1%} de rejets à {level:.0%} (n = {len(p)})"


# ---------------------------------------------------------------- VO12
def calendar() -> None:
    """Emploi, IPC, ventes au détail : dates de publication ALFRED."""
    events = {k: pd.DatetimeIndex(fred(s)[1].dropna().unique()) for k, s in (("emploi", "PAYEMS"), ("ipc", "CPIAUCSL"), ("ventes", "RSAFS"))}
    for a in PANEL:
        m = RM.daily_measures(ohlc(a))
        eff = HX.event_effect(m, {k: d[(d >= m.index[0]) & (d <= m.index[-1])] for k, d in events.items()})
        print(f"{a:9s} " + " ".join(f"{k} x{eff[k]['multiplier']:.2f} (p {eff[k]['p']:.3f})" for k in events))


# ---------------------------------------------------------------- VO13
def premium() -> None:
    from patrick.econometrics.variance_premium import (
        premium_summary,
        variance_swap_returns,
    )

    for px, iv in (("^GSPC", "^VIX"), ("^NDX", "^VXN"), ("^DJI", "^VXD"), ("GC=F", "^GVZ"), ("CL=F", "^OVX")):
        for cost in (0.0, 1.0):
            c = variance_swap_returns(close(px), index_close(iv), cost_vol_points=cost)
            s = premium_summary(c)
            means = [variance_swap_returns(close(px), index_close(iv), cost_vol_points=cost, offset=o)["short_return"].mean() for o in range(21)]
            print(f"{px} / {iv} coût {cost:.0f} pt : moyenne {s['mean']:+.2f} IC95 [{s['ci95'][0]:+.2f} ; {s['ci95'][1]:+.2f}] médiane {s['median']:+.2f} gagnants {s['win_rate']:.0%} "
                  f"Sharpe {s['sharpe']:.2f} asymétrie {s['skew']:.1f} pire {s['worst']:+.1f} ({s['worst_date'].date()}) n {s['n']} depuis {c.index[0].date()} | "
                  f"moyenne selon le jour de départ (21 choix) : {min(means):+.2f} à {max(means):+.2f}, milieu {np.median(means):+.2f}")


# ---------------------------------------------------------------- VO17
def _macro_weekly() -> pd.DataFrame:
    return pd.concat([np.log(weekly(close(s))).diff().rename(n) * 100 for s, n in (("CL=F", "pétrole"), ("DX-Y.NYB", "dollar"))]
                     + [weekly(fred("DGS10")[0]).diff().rename("taux10") * 100], axis=1).dropna()


def projections() -> None:
    from patrick.econometrics.local_projections import local_projection

    cover, joint = [], []
    for i in range(200):                                                        # couverture à 90 % d'une réponse connue, et taille sans réponse
        rng = np.random.default_rng(i)
        e, x = SIM.garch11(700, 0.05, 0.1, 0.85, seed=i).to_numpy(), np.zeros(700)
        for t in range(1, 700):
            x[t] = 0.3 * x[t - 1] + e[t]
        res = local_projection(pd.Series(0.4 * x + rng.standard_normal(700)), pd.Series(x), horizons=8)
        true = 0.4 * res["shock_unit"] * np.cumsum(0.3 ** np.arange(9))
        cover.append([r["lower"] <= v <= r["upper"] for r, v in zip(res["rows"], true, strict=True)])
        joint.append(local_projection(pd.Series(rng.standard_normal(700)), pd.Series(x), horizons=8)["joint_p"])
    print("couverture 90 % par horizon 0..8 :", np.mean(cover, axis=0).round(2), "| taille du test joint :", rate(joint))
    shocks = _macro_weekly()
    rows, p = {}, {}
    for a in ("^GSPC", "TLT", "GC=F", "EURUSD=X", "XOM", "EEM", "BTC_USD"):
        y = np.log(weekly(close(a))).diff().rename(a) * 100
        for s in shocks:
            res = local_projection(y, shocks[s], controls=shocks.drop(columns=s), horizons=8)
            r = res["rows"]
            rows[f"{a} <- {s}"] = [f"{r[h]['response']:+.2f} ({r[h]['p']:.3f})" for h in (0, 1, 4, 8)]
            later = local_projection(y, shocks[s], controls=shocks.drop(columns=s), horizons=8, cumulative=False)["rows"][1:]
            p[f"{a} <- {s}"] = min(1.0, 8 * min(v["p"] for v in later))
    print(pd.DataFrame(rows, index=["h0", "h1", "h4", "h8"]).T.to_string())
    adj = benjamini_hochberg(p)["results"]
    print("réponse APRÈS la semaine du choc (h1 à h8), p corrigée :", {k: round(v["adjusted_p_value"], 3) for k, v in adj.items()})


# ---------------------------------------------------------------- VO19
def contagion() -> None:
    from patrick.econometrics.spillovers import connectedness

    names = ("XLF", "EEM", "CL=F", "HG=F", "EURUSD=X", "TLT", "LQD")
    ret = pd.concat([np.log(weekly(close(a))).diff().rename(a) for a in names], axis=1).dropna()
    vol = pd.concat([np.log(RM.daily_measures(ohlc(a))["total"]).resample("W-FRI").mean().rename(a) for a in names], axis=1).dropna()
    for label, d in (("rendements", ret), ("log-variance", vol)):
        c = connectedness(d, window=104, step=2)
        roll = c["rolling"]
        print(f"{label} : total {c['total']:.1f} ; plancher de bruit (104 semaines) {c['noise_floor']:.1f} ; glissant {roll.min():.1f} à {roll.max():.1f}, sommet {roll.idxmax().date()}, "
              f"au-dessus du plancher {np.mean(roll > c['noise_floor']):.0%} du temps ; net " + ", ".join(f"{k} {v:+.1f}" for k, v in c["net"].items()))
        spx = np.log(weekly(close("^GSPC")))
        future = (spx.shift(-13) - spx).reindex(roll.index)
        ok = future.notna()
        print("   corrélation avec le rendement du S&P 500 des 13 semaines suivantes :", round(float(np.corrcoef(roll[ok], future[ok])[0, 1]), 2), "blocs indépendants", ok.sum() * 2 // 13)


# ---------------------------------------------------------------- VO20
def granger() -> None:
    from patrick.econometrics.spillovers import time_varying_granger

    null, power = [], []
    for i in range(80):
        x, y = SIM.garch11(500, 0.05, 0.1, 0.85, seed=2 * i).to_numpy(), SIM.garch11(500, 0.05, 0.1, 0.85, seed=2 * i + 1).to_numpy()
        kw = {"lags": 1, "window": 100, "step": 10, "reps": 79, "seed": i}
        null.append(time_varying_granger(pd.Series(y), pd.Series(x), **kw)["pvalue"])
        z = y.copy()
        z[201:350] += 0.4 * x[200:349]
        power.append(time_varying_granger(pd.Series(z), pd.Series(x), **kw)["pvalue"])
    print("taille :", rate(null), "| puissance (effet 0,4 pendant 30 % du temps) :", rate(power))
    shocks = _macro_weekly()
    p, runs = {}, {}
    for a in ("^GSPC", "TLT", "GC=F", "XOM"):
        y = np.log(weekly(close(a))).diff() * 100
        for s in shocks:
            r = time_varying_granger(y, shocks[s], lags=1, window=156, step=10, reps=199)
            p[f"{a} <- {s}"] = r["pvalue"]
            runs[f"{a} <- {s}"] = [(str(e["start"].date()), str(e["end"].date())) for e in r["episodes"]]
    adj = benjamini_hochberg(p)["results"]
    for k, value in p.items():
        print(f"{k:18s} p {value:.3f} corrigée {adj[k]['adjusted_p_value']:.3f} épisodes {runs[k]}")


# ---------------------------------------------------------------- VO21
def bubbles() -> None:
    from patrick.econometrics.bubbles import gsadf_test

    size: dict = {m: {"gaussien": [], "garch": []} for m in ("gaussian", "wild")}
    power = {"gaussian": [], "wild": []}
    for i in range(150):
        rng = np.random.default_rng(i)
        plain, garch = np.cumsum(rng.standard_normal(200)), SIM.garch11(200, 0.02, 0.15, 0.84, seed=i).cumsum().to_numpy()
        b = np.empty(200)
        b[0] = 100.0
        for t in range(1, 200):
            b[t] = (1.04 if 80 <= t < 120 else 1.0) * b[t - 1] + 2 * rng.standard_normal()
            if t == 120:
                b[t] = b[79]
        for m in size:
            size[m]["gaussien"].append(gsadf_test(pd.Series(plain), reps=99, method=m, seed=i)["pvalue"])
            size[m]["garch"].append(gsadf_test(pd.Series(garch), reps=99, method=m, seed=i)["pvalue"])
            power[m].append(gsadf_test(pd.Series(b), reps=99, method=m, seed=i)["pvalue"])
    for m, by_world in size.items():
        print(m, "| taille", {k: rate(v) for k, v in by_world.items()}, "| puissance", rate(power[m]))
    p = {}
    for a in ("^NDX", "^GSPC", "^N225", "GC=F", "CL=F", "BTC_USD", "HG=F", "NVDA"):
        s = np.log(close(a).resample("ME").last().dropna())
        r = gsadf_test(s, reps=499)
        p[a] = r["pvalue"]
        print(f"{a:8s} {len(s)} mois depuis {s.index[0].date()} GSADF {r['gsadf']:.2f} (seuil {r['critical_value']:.2f}) p {r['pvalue']:.3f}",
              [(str(e["start"].date()), None if e["end"] is None else str(e["end"].date())) for e in r["episodes"]])
    print("corrigées :", {k: round(v["adjusted_p_value"], 3) for k, v in benjamini_hochberg(p)["results"].items()})


# ---------------------------------------------------------------- VO23
def threshold() -> None:
    from patrick.econometrics.threshold_coint import (
        simulate_threshold_pair,
        threshold_cointegration,
    )

    null, power = [], []
    for i in range(100):
        d = simulate_threshold_pair(800, 0.0, -0.08, seed=i)
        null.append(threshold_cointegration(d["a"], d["b"], reps=79, seed=i)["pvalue"])
        d = simulate_threshold_pair(800, 0.03, -0.2, seed=i)
        power.append(threshold_cointegration(d["a"], d["b"], reps=79, seed=i)["pvalue"])
    print("taille :", rate(null), "| puissance (bande 3 %, retour 0,2 par jour) :", rate(power))
    p = {}
    for a, b in (("BZ=F", "CL=F"), ("GC=F", "SI=F"), ("TLT", "LQD"), ("HO=F", "CL=F"), ("RB=F", "CL=F"), ("ZC=F", "ZW=F")):
        x, y = close(a), close(b)
        ok = (x > 0) & (y.reindex(x.index) > 0)
        r = threshold_cointegration(x[ok], y.reindex(x.index)[ok], reps=199)
        p[f"{a}/{b}"] = r["pvalue"]
        print(f"{a}/{b} n {r['n_obs']} cointégration p {r['coint_pvalue']:.3f} seuil {r['threshold']:.3f} vitesse dedans {r['speed_inside']:+.4f} dehors {r['speed_outside']:+.4f} p seuil {r['pvalue']:.3f} hors bande {r['share_outside']:.0%}")
    print("corrigées :", {k: round(v["adjusted_p_value"], 3) for k, v in benjamini_hochberg(p)["results"].items()})


# ---------------------------------------------------------------- VO15, VO16
def options() -> None:
    """Prix simulés seulement : sourire SVI bruité au centime, et densité d'un mélange de lognormales, jamais vue par le modèle."""
    from scipy.optimize import brentq
    from scipy.stats import norm

    from patrick.econometrics import option_smile as O

    rng, true = np.random.default_rng(0), O.SviParams(a=0.005, b=0.08, rho=-0.6, m=0.02, s=0.12)
    strikes = np.arange(70.0, 135.0, 2.5)
    k = np.log(strikes / 100)
    clean = O.black_call(k, O.svi(k, true)) * 100
    err, free = [], 0
    for _ in range(40):
        w = O.total_variance(k, (clean + rng.uniform(-0.01, 0.01, len(k))) / 100)
        ok = np.isfinite(w) & (np.abs(k) < 0.3)
        fit = O.fit_svi(k[ok], w[ok])
        free += fit["arbitrage_free"]
        err.append(np.sqrt(O.svi(k[ok], fit["params"]) / 0.25) - np.sqrt(O.svi(k[ok], true) / 0.25))
    print(f"SVI : écart de volatilité implicite (racine de l'erreur quadratique) {100 * np.sqrt(np.mean(np.concatenate(err) ** 2)):.2f} point ; sans arbitrage {free}/40")
    parts = ((0.8, 104.0, 0.08), (0.2, 84.0, 0.2))
    call = sum(p * f * O.black_call(np.log(strikes / f), np.full(len(strikes), s * s)) for p, f, s in parts)
    w = O.total_variance(k, call / 100)
    ok = np.isfinite(w)
    d = O.risk_neutral_density(k[ok], w[ok], 100.0)
    for q in (0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99):
        t = brentq(lambda x, q=q: sum(p * norm.cdf(np.log(x / f) / s + s / 2) for p, f, s in parts) - q, 20, 300)
        print(f"   quantile {q:.0%} : vrai {t:.1f}, retrouvé {d['quantiles'][q]:.1f}")
    print("   masse", round(d["mass"], 4), "moyenne", round(d["mean"], 2), "part cotée", round(d["quoted_mass"], 3), "densité minimale", d["min_density"])


STUDIES = {f.__name__: f for f in (calendar, premium, projections, contagion, granger, bubbles, threshold, options)}

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("etude", choices=sorted(STUDIES))
    STUDIES[ap.parse_args().etude]()
