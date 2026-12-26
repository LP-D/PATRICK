"""Mesures du lot 5 (VO1 à VO25), en lecture seule sur les caches locaux de cours et de séries FRED. Aucun réseau, aucune écriture hors de `--out`.

    python scripts/quant5_mesures.py forecasts --out DOSSIER [--assets AAPL,TLT]     prévisions de variance du panel (long : le lancer en arrière-plan)
    python scripts/quant5_mesures.py compare   --out DOSSIER                         QLIKE, Diebold-Mariano, combinaison, MCS par classe
    python scripts/quant5_mesures.py confirm                                         confirmation sur des actifs jamais regardés (LHAR, nuit, combinaison)

Protocole fixé avant la première mesure : `docs/research/quant-5-volatilite-2026-12-26.md`.
"""
from __future__ import annotations

import argparse
import json
import time
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

from patrick.core import paths
from patrick.econometrics import forecast_eval as FE
from patrick.econometrics import har_extended as HX
from patrick.econometrics import realized_measures as RM
from patrick.econometrics import vol_combination as VC
from patrick.validation.diebold_mariano import diebold_mariano
from patrick.validation.fdr import benjamini_hochberg

PANEL = {"AAPL": "actions", "JPM": "actions", "XOM": "actions", "MC.PA": "actions", "XLF": "ETF", "EEM": "ETF", "CL=F": "matières", "HG=F": "matières",
         "EURUSD=X": "devises", "USDJPY=X": "devises", "TLT": "obligations", "LQD": "obligations", "BTC_USD": "crypto", "ETH_USD": "crypto"}
START, MIN_TRAIN, REFIT, REFIT_SLOW = "2005-01-01", 1000, 250, 500
REFERENCE = "har"
CONTINUOUS = ("devises", "crypto")                  # cotés en continu : pas de variance de nuit
NIGHT = ("overnight", "nuit_1eq")                   # `nuit_1eq` : mêmes régresseurs, une seule équation (témoin de VO11)
FROM_RETURNS = ("garch", "garch_t", "rgarch", "gas_t", "sv", "garch_midas", "ms_garch")
SEED = 0


def cache_dir() -> Path:
    return paths.data_root() / "cache"


def ohlc(symbol: str) -> pd.DataFrame:
    return pd.read_parquet(cache_dir() / f"ohlc_{symbol}_2000-01-01.parquet").loc[START:]


def fred(series: str) -> tuple[pd.Series, pd.Series]:
    """Valeurs actuelles par date de référence, et date de première publication (ALFRED, sinon le délai de `publication_lag`)."""
    from patrick.data.publication_lag import availability_dates

    raw = json.loads((cache_dir() / f"alfred_{series}.json").read_text(encoding="utf-8"))
    s = pd.Series({pd.Timestamp(d): float(v) for d, v in raw["current"]}).sort_index()
    out = pd.Series(availability_dates(pd.DatetimeIndex(s.index), series), index=s.index)
    first = {pd.Timestamp(d): pd.Timestamp(r) for d, r, _ in raw.get("releases", [])}
    known = [d for d in s.index if d in first]
    out.loc[known] = [first[d] for d in known]
    return s, out


def macro_growth(series: str = "INDPRO") -> pd.Series:
    s, dates = fred(series)
    g = np.log(s).diff().dropna() * 100
    g.index = pd.DatetimeIndex(dates.loc[g.index])
    return g[~g.index.duplicated(keep="last")].sort_index()


# ---------------------------------------------------------------- volatilité
def _models(m: pd.DataFrame, night: bool) -> dict:
    from patrick.econometrics.realized_garch import realized_garch_forecasts
    from patrick.econometrics.regime_vol import (
        garch_midas_forecasts,
        ms_garch_forecasts,
    )
    from patrick.econometrics.rough_vol import rough_forecasts
    from patrick.econometrics.score_driven import gas_t_forecasts
    from patrick.econometrics.stochastic_vol import sv_forecasts

    r = m["ret"]
    out = {v: (lambda v=v: HX.har_variant_forecasts(m, v, MIN_TRAIN, REFIT)) for v in HX.VARIANTS}
    out |= {"har_niveau": lambda: FE.har_forecasts(m["total"], MIN_TRAIN, REFIT)["var"],
            "garch": lambda: FE.variance_forecasts(r, "garch", "normal", min_train=MIN_TRAIN, refit_every=REFIT)["var"],
            "garch_t": lambda: FE.variance_forecasts(r, "garch", "t", min_train=MIN_TRAIN, refit_every=REFIT)["var"],
            "rgarch": lambda: realized_garch_forecasts(r, m["total"], MIN_TRAIN, REFIT)["var"],
            "gas_t": lambda: gas_t_forecasts(r, MIN_TRAIN, REFIT)["var"],
            "rough": lambda: rough_forecasts(m["total"], MIN_TRAIN, REFIT)["var"],
            "overnight": lambda: HX.overnight_session_forecasts(m, MIN_TRAIN, REFIT)["var"],
            "garch_midas": lambda: garch_midas_forecasts(r, macro_growth(), MIN_TRAIN, REFIT)["var"],
            "sv": lambda: sv_forecasts(r, MIN_TRAIN, REFIT_SLOW)["var"],
            "ms_garch": lambda: ms_garch_forecasts(r, MIN_TRAIN, REFIT_SLOW)["var"]}
    if night:
        out["nuit_1eq"] = lambda: RM.ols_log_forecasts(m["total"], HX.overnight_design(m)[1], MIN_TRAIN, REFIT)
    else:
        del out["overnight"]
    return out


def forecasts(out: Path, assets: list[str]) -> None:
    for symbol in assets:
        target = out / f"prev_{symbol}.parquet"
        done = pd.read_parquet(target) if target.exists() else None
        m = RM.daily_measures(ohlc(symbol))
        cols = {"__v__": m["total"]} if done is None else {c: done[c] for c in done.columns}
        for name, run in _models(m, PANEL[symbol] not in CONTINUOUS).items():
            if name in cols:
                continue
            t0 = time.time()
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    f = run()
                cols[name] = RM.rescale_to_target(f, m["ret"] ** 2, m["total"], REFIT) if name in FROM_RETURNS else f
                print(f"{symbol:9s} {name:12s} {time.time() - t0:6.1f} s", flush=True)
            except ValueError as exc:
                print(f"{symbol:9s} {name:12s} refusé : {exc}", flush=True)
            pd.DataFrame(cols).to_parquet(target)


def _dm(a: pd.Series, b: pd.Series, h: int = 10) -> tuple[float, float]:
    d = diebold_mariano(a.to_numpy(), b.to_numpy(), h=h)
    return float(d["dm_stat"]), float(d["p_value"])


def compare(out: Path) -> dict:
    """Pertes par actif sur les dates communes à tous ses modèles, puis moyenne par date sur le panel ; DM à 10 retards contre la référence."""
    losses, combos = {}, {}
    for symbol, cls in PANEL.items():
        d = pd.read_parquet(out / f"prev_{symbol}.parquet")
        d = d[d["har"].notna()].drop(columns=[c for c in NIGHT if cls in CONTINUOUS and c in d]).dropna(axis=1, how="all").dropna()
        proxy, f = d.pop("__v__"), d
        losses[symbol] = VC.qlike_table(proxy, {c: f[c] for c in f})
        pool = [c for c in f if c not in ("har_niveau", "garch_t", *NIGHT)]
        comb = VC.combine_forecasts(proxy, f[pool])
        t = VC.qlike_table(proxy, {"har": f["har"], "lhar": f["lhar"], "combinaison": comb["combined"], "moyenne": comb["equal"]})
        combos[symbol] = t
    table = pd.DataFrame({s: v.mean() for s, v in losses.items()}).T
    combo = pd.DataFrame({s: v.mean() for s, v in combos.items()}).T
    res: dict = {"qlike": table, "combo": combo, "pooled": {}}
    for label, group in (("modeles", losses), ("combinaisons", combos)):
        names = sorted({c for v in group.values() for c in v} - {REFERENCE})
        for ref in ("har", "garch", "lhar", "nuit_1eq") if label == "modeles" else ("har", "lhar"):
            for name in names:
                if name == ref:
                    continue
                have = [s for s in group if name in group[s] and ref in group[s]]
                diff = pd.concat([(group[s][name] - group[s][ref]).rename(s) for s in have], axis=1).mean(axis=1)
                stat, p = _dm(diff, diff * 0)
                per = {s: _dm(group[s][name], group[s][ref]) for s in have}
                key = (name, ref) if label == "modeles" else (name, ref + " ")
                res["pooled"][key] = {
                    "n_actifs": len(have), "ecart_%": 100 * float(np.mean([group[s][name].mean() / group[s][ref].mean() - 1 for s in have])),
                    "mieux": sum(group[s][name].mean() < group[s][ref].mean() for s in have), "dm": stat, "p": p,
                    "gagne_5%": sum(a < 0 and b < 0.05 for a, b in per.values()), "perd_5%": sum(a > 0 and b < 0.05 for a, b in per.values())}
    pooled = pd.DataFrame(res["pooled"]).T
    vs_har = [i for i in pooled.index if i[1].strip() == "har"]
    adj = benjamini_hochberg({"|".join(i): float(pooled.loc[i, "p"]) for i in vs_har}, alpha=0.05)["results"]
    pooled["p_bh"] = [adj["|".join(i)]["adjusted_p_value"] if i in vs_har else np.nan for i in pooled.index]
    res["pooled"] = pooled
    res["mcs"] = VC.mcs_by_class(losses, PANEL, reps=1000, seed=SEED)
    return res


def show_compare(out: Path) -> None:
    r = compare(out)
    pd.set_option("display.width", 220, "display.max_columns", 30, "display.max_rows", 100, "display.float_format", "{:.4f}".format)
    print(r["qlike"].T.to_string(), "\n\n", r["combo"].to_string(), "\n\n", r["pooled"].to_string(), "\n")
    for cls, m in r["mcs"].items():
        print(cls, m["n_dates"], "dates ; gardés :", ", ".join(f"{k} ({m['pvalues'][k]:.2f})" for k in sorted(m["included"], key=lambda k: m["mean_loss"][k])))


def confirmation_panel(n: int = 30, min_rows: int = 5000) -> list[str]:
    """Tirage au sort (graine 0) parmi les marchés à séance du cache, hors panel : ni devises, ni crypto, ni indices."""
    symbols = sorted(p.name[len("ohlc_"):-len("_2000-01-01.parquet")] for p in cache_dir().glob("ohlc_*_2000-01-01.parquet"))
    closed = [s for s in symbols if s not in PANEL and not s.startswith("IDX_") and not s.endswith(("=X", "_USD", ".NYB"))]
    long = [s for s in closed if len(ohlc(s)) >= min_rows]
    return sorted(np.random.default_rng(SEED).choice(long, size=n, replace=False))


def confirm() -> None:
    """Les trois candidats du panel contre le HAR, plus la combinaison contre le LHAR. Même règle de jugement que `compare`."""
    losses, refused = {}, []
    for symbol in confirmation_panel():
        m = RM.daily_measures(ohlc(symbol))
        f = {v: HX.har_variant_forecasts(m, v, MIN_TRAIN, REFIT) for v in ("har", "lhar")}
        g = FE.variance_forecasts(m["ret"], "garch", "normal", min_train=MIN_TRAIN, refit_every=REFIT)["var"]
        f["garch"] = RM.rescale_to_target(g, m["ret"] ** 2, m["total"], REFIT)
        try:
            f["nuit_1eq"] = RM.ols_log_forecasts(m["total"], HX.overnight_design(m)[1], MIN_TRAIN, REFIT)
            f["overnight"] = HX.overnight_session_forecasts(m, MIN_TRAIN, REFIT)["var"]
        except ValueError:
            refused.append(symbol)
        d = pd.DataFrame(f).dropna()
        f["combinaison"] = VC.combine_forecasts(m["total"], d[[c for c in d if c != "overnight"]])["combined"]
        losses[symbol] = VC.qlike_table(m["total"], f)
    print(len(losses), "actifs :", ", ".join(losses), "| sans nuit exploitable :", ", ".join(refused) or "aucun")
    rows = {}
    for name, ref in (("lhar", "har"), ("nuit_1eq", "har"), ("overnight", "har"), ("combinaison", "har"), ("combinaison", "lhar"), ("overnight", "nuit_1eq")):
        have = [t for t in losses.values() if name in t]
        diff = pd.concat([t[name] - t[ref] for t in have], axis=1).mean(axis=1)
        stat, p = _dm(diff, diff * 0)
        rows[f"{name}|{ref}"] = {"n": len(have), "ecart_%": 100 * float(np.mean([t[name].mean() / t[ref].mean() - 1 for t in have])),
                                 "mieux": sum(t[name].mean() < t[ref].mean() for t in have), "dm": stat, "p": p}
    adj = benjamini_hochberg({k: v["p"] for k, v in rows.items()}, alpha=0.05)["results"]
    print(pd.DataFrame(rows).T.assign(p_bh=[adj[k]["adjusted_p_value"] for k in rows]).to_string(float_format="{:.4f}".format))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=("forecasts", "compare", "confirm"))
    ap.add_argument("--out", type=Path, default=Path("quant5"))
    ap.add_argument("--assets", default=",".join(PANEL))
    a = ap.parse_args()
    if a.action == "confirm":
        return confirm()
    a.out.mkdir(parents=True, exist_ok=True)
    if a.action == "forecasts":
        forecasts(a.out, a.assets.split(","))
    else:
        show_compare(a.out)


if __name__ == "__main__":
    main()
