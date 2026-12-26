"""Mesure du lot 8 des 200 idées quant (SX1 à SX25). PROTOCOLE FIGÉ avant toute lecture d'un résultat (commit antérieur aux mesures).

    python -m patrick.strategylab.quant8 <dossier de sortie> <partie> [<partie> ...]      # parties : voir PARTS ; `report` en dernier

- Cours : copies du cache (Yahoo, ajustés des dividendes), lues sans rien télécharger ni écrire. Étude du 03/01/2005 au 23/12/2026, chauffe depuis 2000.
- Décision à la clôture, exécution à la clôture SUIVANTE. Frais par ordre : 0,10 % sur ETF (commission et glissement), 0,15 % sur actions ;
  emprunt 1 % par an, liquidités 2 % par an.
- Référence : le panier équipondéré du même univers, sans frais, ramené à l'exposition nette moyenne de la stratégie.
- Un seul réglage par stratégie, pris dans l'article d'origine ; toute variante simulée compte dans le Sharpe déflaté.
- Règle : « gardé » si Sharpe déflaté >= 0,95 ET t de l'alpha contre le panier >= 2 ET Sharpe net positif depuis 2016 ; « écarté » si Sharpe net <= 0 ;
  « sans avantage » sinon. Une amélioration (volatilité constante, Kalman, zone...) se juge en duel contre sa version simple : écart de Sharpe de
  Ledoit et Wolf, Benjamini-Hochberg sur tous les duels du lot, seuil de 5 %.
- Écarts au protocole, décidés sans résultat à choisir : (1) le cache n'a pas de volumes, donc l'illiquidité d'Amihud (SX4) ne prenait aucune position ;
  remplacée par l'écart de Corwin et Schultz, et SX20 exprimé en part du volume ; (2) SX13 calculé avec `combine.equal_risk_weights`, le solveur
  existant ne convergeant pas avec des corrélations négatives ; (3) `dsr_null` ajouté : dispersion des essais SANS talent (1 / racine du nombre de
  séances), car des variantes ruinées par les frais gonflent la dispersion observée et donc le seuil de `dsr`. Le verdict garde `dsr`.
- Les actions et ETF sont ceux cotés AUJOURD'HUI (biais du survivant) : les Sharpe des actions en achat seul sont surestimés, panier compris."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from patrick.strategylab import (
    backtest,
    combine,
    control,
    data,
    execution,
    metrics,
    relative_value,
    robustness,
    seasonal,
    templates,
    weight_path,
)
from patrick.strategylab import trend_factors as tf

START, END, SINCE = "2005-01-03", "2026-12-23", "2016-01-01"
TD = 252
MULTI = ["EWJ", "EWG", "EWU", "EWQ", "EWC", "EWA", "EEM", "EWZ", "XLK", "XLF", "XLE", "XLV", "TLT", "IEF", "LQD", "GLD", "SLV", "DBC", "USO", "VNQ",
         "UUP", "FXE", "FXY"]
SECTORS = ["XLK", "XLF", "XLE", "XLV", "XLI", "XLY", "XLP", "XLU", "XLB"]
PAIRS = [("KO", "PEP"), ("XOM", "CVX"), ("JPM", "BAC"), ("HD", "LOW"), ("VZ", "T"), ("GS", "MS"), ("EWA", "EWC"), ("GLD", "SLV")]
N_US = 40                                                     # les 40 premières actions américaines de la configuration cotées avant 2000
ETF = backtest.Costs(commission=0.0005, slippage=0.0005, borrow=0.01, cash_rate=0.02, financing_spread=0.01)
STOCK = backtest.Costs(commission=0.0010, slippage=0.0005, borrow=0.01, cash_rate=0.02, financing_spread=0.01)
GRID = (21, 42, 63, 126, 189, 252, 378, 504)
COST_TO_RISK = 100.0
COMPONENTS = ["SX1 long/court", "SX2 volatilité constante", "SX3 résiduel", "SX5 Kalman", "SX9 États-Unis", "SX12 ETF"]
PUBLISHED = {"SX1 long/court": "2012-05-01", "SX2 volatilité constante": "2015-04-01", "SX3 résiduel": "2011-06-01", "SX7 ACP": "2010-08-01",
             "SX9 États-Unis": "2014-01-01", "SX12 ETF": "2016-08-01"}
STOPS = {**{f"stop {x} %": {"stop_loss": x / 100} for x in (5, 10, 20)}, **{f"suiveur {x} %": {"trailing": x / 100} for x in (5, 10, 20)},
         **{f"durée {x}": {"max_days": x} for x in (21, 63, 126)}}
DUELS = [("SX1 long/court", "SX1 signe seul"), ("SX2 volatilité constante", "SX2 momentum brut"), ("SX3 résiduel", "SX2 momentum brut"),
         ("SX3 résiduel achat seul", "SX3 brut achat seul"), ("SX4 peu liquides", "SX4 toutes"), ("SX5 Kalman", "SX5 moindres carrés"),
         ("SX6 seuils OU", "SX5 moindres carrés"), ("SX13 risque et pertes", "SX13 parts égales"), ("SX13 risque", "SX13 parts égales"),
         ("SX14 chronologie", "SX13 parts égales"), ("SX21 zone", "SX21 mensuel"), ("SX22 partielle", "SX22 complète")]


def us_names() -> list[str]:
    from patrick.config.universe_extension import EXTENDED_TARGET_GROUPS as G
    names = [s for g in ("Actions US (méga-capitalisations)", "Actions US (grandes capitalisations)") for s, _, first in G[g] if first < "2000-01-01"]
    return names[:N_US]


def pea_names() -> list[str]:
    from patrick.config.universe_extension import EXTENDED_TARGET_GROUPS as G
    return [s for s, _, _ in G["Actions France (CAC 40)"]]


def cached(symbol: str) -> pd.DataFrame | None:
    from patrick.core import paths
    from patrick.data.sources.yfinance_source import _clean_col
    path = paths.data_root() / "cache" / f"ohlc_{_clean_col(symbol)}_2000-01-01.parquet"
    return data.normalise(pd.read_parquet(path)) if path.is_file() else None


def market(symbols: list[str]):
    m, missing, _ = data.build_market(symbols, [], data.PriceBook(allow_yahoo=True, fetch=cached), end=pd.Timestamp(END))
    if missing:
        raise data.DataError(f"Cours absents du cache : {missing}")
    return m


def basket(m, start=START) -> pd.Series:
    """Panier équipondéré des instruments cotés, remis à parts égales chaque mois, sans frais."""
    alive = m.close[m.traded].notna().astype(float)
    w = weight_path.on_schedule(alive.div(alive.sum(axis=1), axis=0), "monthly")
    return weight_path.simulate(m, w, backtest.Costs(0, 0, 0, 0, 0, 0.02, 0), start, END)["ret"]


def judge(name: str, journal: pd.DataFrame, ref: pd.Series | None, rf: float = 0.02) -> dict:
    ret = journal["ret"]
    ex = ret - rf / TD
    eq = pd.concat([pd.Series([1.0], index=[ret.index[0] - pd.Timedelta(days=1)]), (1 + ret).cumprod()])
    c = metrics.core(ret, eq, rf)
    years = len(ret) / TD
    out = {"name": name, "sharpe": c["sharpe"], "cagr": c["cagr"], "vol": c["vol"], "max_dd": c["max_dd"], "turnover": float(journal["turnover"].sum() / years),
           "cost": float(journal["cost"].sum() / years), "exposure": float(journal["net"].mean()),
           "sharpe_gross": float((ex + journal["cost"]).mean() / ret.std() * np.sqrt(TD)), "sharpe_2x": float((ex - journal["cost"]).mean() / ret.std() * np.sqrt(TD)),
           "since": float(ex[ex.index >= SINCE].mean() / ret[ret.index >= SINCE].std() * np.sqrt(TD)), "start": str(ret.index[0].date())}
    if ref is not None:
        import statsmodels.api as sm
        b = (ref.reindex(ret.index).fillna(0.0) - rf / TD)
        fit = sm.OLS(ex.to_numpy(), sm.add_constant(b.to_numpy())).fit(cov_type="HAC", cov_kwds={"maxlags": 10})
        same = rf / TD + out["exposure"] * b
        out |= {"alpha": float(fit.params[0] * TD), "alpha_t": float(fit.tvalues[0]), "beta": float(fit.params[1]),
                "ref_sharpe": float(b.mean() / b.std() * np.sqrt(TD)), "gap_return": float((ret - same).mean() * TD)}
    return out


class Store:
    def __init__(self, folder: Path):
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)

    def add(self, name: str, journal: pd.DataFrame, ref: pd.Series | None) -> None:
        key = name.replace("/", "-").replace(" ", "_")
        journal.assign(ref=ref.reindex(journal.index) if ref is not None else np.nan).to_pickle(self.folder / f"{key}.pkl")
        (self.folder / f"{key}.json").write_text(json.dumps(judge(name, journal, ref)), encoding="utf-8")
        print(name, "fait", flush=True)

    def ret(self, name: str) -> pd.Series:
        return pd.read_pickle(self.folder / f"{name.replace('/', '-').replace(' ', '_')}.pkl")["ret"]

    def note(self, name: str, value) -> None:
        (self.folder / f"note_{name}.json").write_text(json.dumps(value, default=float, ensure_ascii=False), encoding="utf-8")
        print("note", name, flush=True)


def part_trend(s: Store) -> None:
    m = market(MULTI)
    c, ref = m.close[m.traded], basket(m)
    for name, w in (("SX1 long/court", tf.time_series_momentum(c)), ("SX1 achat seul", tf.time_series_momentum(c, long_only=True)),
                    ("SX1 signe seul", tf.time_series_momentum(c, binary=True))):
        s.add(name, weight_path.simulate(m, w, ETF, START, END), ref)


def part_factors(s: Store) -> None:
    m = market(us_names())
    c, ref = m.close[m.traded], basket(m)
    mk = c.pct_change(fill_method=None).mean(axis=1)
    spread = relative_value.corwin_schultz(m.high[m.traded], m.low[m.traded], c)
    raw, res = tf.momentum_score(c), tf.residual_momentum_score(c, mk)
    wml = tf.sorted_portfolio(raw)
    for name, w in (("SX2 momentum brut", wml), ("SX2 volatilité constante", tf.constant_volatility(wml, c)), ("SX3 résiduel", tf.sorted_portfolio(res)),
                    ("SX3 brut achat seul", tf.sorted_portfolio(raw, long_only=True)), ("SX3 résiduel achat seul", tf.sorted_portfolio(res, long_only=True)),
                    ("SX9 États-Unis", tf.low_beta_weights(c, mk)), ("SX12 actions", seasonal.same_month_weights(c)),
                    ("SX4 toutes", relative_value.reversal_weights(c)),
                    ("SX4 peu liquides", relative_value.reversal_weights(c, spread=spread))):
        s.add(name, weight_path.simulate(m, w, STOCK, START, END), ref)


def part_other(s: Store) -> None:
    m = market(pea_names())
    c = m.close[m.traded]
    s.add("SX9 PEA", weight_path.simulate(m, tf.low_beta_weights(c, c.pct_change(fill_method=None).mean(axis=1)), STOCK, START, END), basket(m))
    m = market(MULTI)
    s.add("SX12 ETF", weight_path.simulate(m, seasonal.same_month_weights(m.close[m.traded]), ETF, START, END), basket(m))
    m = market(SECTORS)
    ref = basket(m)
    strat = _compiled("xs_momentum", {"absolute": True})
    s.add("SX8 rotation sectorielle", _engine(m, strat, ETF), ref)
    night, day = seasonal.night_and_day(m.open[m.traded], m.close[m.traded])
    for name, part in (("SX10 nuit", night), ("SX10 séance", day)):
        r = seasonal.half_day_strategy(part, ETF.commission + ETF.slippage).loc[START:END] + 0.01 / TD          # liquidités la moitié du temps
        s.add(name, pd.DataFrame({"ret": r, "cost": 0.002, "turnover": 2.0, "net": 0.5}), ref)
    pea = market(pea_names())
    pn, pd_ = seasonal.night_and_day(pea.open[pea.traded], pea.close[pea.traded])
    s.note("SX10", {k: {"mean_bp": float(v.loc[START:].mean(axis=1).mean() * 1e4), "breakeven_bp": seasonal.breakeven_fee(v.loc[START:]) * 1e4}
                    for k, v in (("nuit secteurs", night), ("séance secteurs", day), ("nuit PEA", pn), ("séance PEA", pd_))})


def _compiled(key: str, params: dict) -> backtest.Strategy:
    spec = templates.compile_template(key, params)
    return backtest.Strategy(**{k: v for k, v in spec.items() if k not in ("template", "params")})


def _engine(m, strat: backtest.Strategy, costs: backtest.Costs) -> pd.DataFrame:
    d = backtest.run(m, strat, costs, pd.Timestamp(START), pd.Timestamp(END), capital=1.0).daily
    return pd.DataFrame({"ret": d["ret"], "cost": d["costs"] / d["equity"].shift(1).fillna(1.0), "turnover": d["turnover"], "net": d["net"]})


def part_events(s: Store) -> None:
    table = {}
    for name, sym, days, start in (("SX11 Fed", "^GSPC", seasonal.fed_decisions(), "2018-01-02"), ("SX11 BCE", "^STOXX50E", seasonal.ECB_DECISIONS, "2011-01-03")):
        m = market([sym])
        table[name] = seasonal.announcement_table(m.returns()[sym], days).to_dict("records")
        s.add(name, weight_path.simulate(m, seasonal.announcement_weights(m.index, [sym], days), ETF, start, END), basket(m, start))
    s.note("SX11", table)


def part_pairs(s: Store) -> None:
    m = market(sorted({x for p in PAIRS for x in p}))
    c, ref = m.close[m.traded], basket(m)
    active = {}
    for name, build in (("SX5 Kalman", relative_value.kalman_pair), ("SX5 moindres carrés", relative_value.rolling_pair), ("SX6 seuils OU", relative_value.ou_pair)):
        pos = {p: build(c, *p) for p in PAIRS}
        active[name] = {f"{a}-{b}": float((v.side.loc[START:] != 0).mean()) for (a, b), v in pos.items()}
        s.add(name, weight_path.simulate(m, relative_value.pairs_weights(c, pos), STOCK, START, END), ref)
    s.note("SX5", active)


def part_turnover(s: Store) -> None:
    m = market(MULTI)
    c, ref = m.close[m.traded], basket(m)
    alive = c.notna().astype(float)
    equal = alive.div(alive.sum(axis=1), axis=0)
    s.add("SX21 mensuel", weight_path.simulate(m, weight_path.on_schedule(equal, "monthly"), ETF, START, END), ref)
    s.add("SX21 zone", weight_path.simulate(m, equal, ETF, START, END, band=execution.no_trade_half_width(equal, 0.001, 3.0)), ref)
    signals = [tf.trend_signal(c, h) for h in (63, 126, 252)]
    targets = [tf.vol_scaled(x, c) for x in signals]
    decays = [execution.signal_decay(x, START) for x in signals]
    s.note("SX22", {"decay": decays, "rate": execution.trading_rate(COST_TO_RISK), "shrink": [execution.aim_shrinkage(d, COST_TO_RISK) for d in decays]})
    s.add("SX22 complète", weight_path.simulate(m, sum(targets[1:], targets[0]) / 3, ETF, START, END), ref)
    s.add("SX22 partielle", weight_path.simulate(m, execution.partial_trading(targets, decays, COST_TO_RISK), ETF, START, END), ref)


def part_pca(s: Store) -> None:
    m = market(us_names())
    s.add("SX7 ACP", weight_path.simulate(m, relative_value.pca_residual_weights(m.close[m.traded]), STOCK, START, END), basket(m))


def part_grid(s: Store) -> None:
    m = market(MULTI)
    c, ref = m.close[m.traded], basket(m)
    out = {}
    for h in GRID:
        j = weight_path.simulate(m, tf.time_series_momentum(c, (h,)), ETF, START, END)
        s.add(f"SX16 tendance {h}", j, ref)
        out[f"{h}"] = j["ret"] - 0.02 / TD
    cv = control.purged_combinatorial(pd.DataFrame(out), embargo=504)
    s.note("SX16", {**cv, "paths": cv["paths"].tolist()})


def part_synthetic(s: Store) -> None:
    c = market(MULTI).close[MULTI]
    rows = {}
    for name, long_only in (("SX1 long/court", False), ("SX1 achat seul", True)):
        t = control.synthetic_distribution(c, lambda x, lo=long_only: weight_path.quick_returns(tf.time_series_momentum(x, long_only=lo), tf.returns(x), 0.001).iloc[300:],
                                           lambda x: tf.returns(x).mean(axis=1).iloc[300:], n=100)
        rows[name] = {"q": t.quantile([0.05, 0.5, 0.95]).to_dict(), "beats": float((t["sharpe"] > t["reference"]).mean()), "positive": float((t["sharpe"] > 0).mean())}
    real = c.dropna()
    rows["réel, même calcul"] = {str(lo): float(control.sharpe(weight_path.quick_returns(tf.time_series_momentum(real, long_only=lo), tf.returns(real), 0.001).iloc[300:].to_numpy()))
                                 for lo in (False, True)}
    s.note("SX17", rows)


def part_stops(s: Store, which=None) -> None:
    m = market(MULTI)
    ref = basket(m)
    base = _compiled("ts_momentum", {})
    for name, risk in {"sans stop": {}, **STOPS}.items():
        base.risk = risk
        s.add(f"SX25 {name}", _engine(m, base, ETF), ref)
    table = control.best_of_many(pd.DataFrame({k: s.ret(f"SX25 {k}") for k in STOPS}) - 0.02 / TD, s.ret("SX25 sans stop") - 0.02 / TD, n=1000)
    s.note("SX25", table.reset_index(names="stop").to_dict("records"))


def part_combine(s: Store) -> None:
    rets = pd.DataFrame({k: s.ret(k) for k in COMPONENTS}).fillna(0.0)
    held = pd.DataFrame({k: pd.read_pickle(s.folder / f"{k.replace('/', '-').replace(' ', '_')}.pkl")["net"] for k in COMPONENTS}).fillna(0.0)
    ref = basket(market(MULTI))
    for name, w in (("SX13 parts égales", combine.risk_budget_weights(rets, "equal")), ("SX13 risque", combine.risk_budget_weights(rets, "erc")),
                    ("SX13 risque et pertes", combine.risk_budget_weights(rets, "erc_loss")), ("SX14 chronologie", combine.own_trend_weights(rets))):
        first = rets.index[507]                                                     # toutes les méthodes sur les mêmes dates
        h = w.ffill().fillna(0.0).shift(1).fillna(0.0)
        turn = h.diff().abs().sum(axis=1)
        ret = combine.combine_returns(rets, w, 0.001) + (1 - h.shift(1).fillna(0.0).sum(axis=1)) * 0.02 / TD    # une part coupée rapporte les liquidités
        s.add(name, pd.DataFrame({"ret": ret, "cost": turn * 0.001, "turnover": turn, "net": (h * held).sum(axis=1)}).loc[first:], ref)


def part_publication(s: Store) -> None:
    s.note("SX18", {k: {"published": d, **combine.decay_after(s.ret(k) - 0.02 / TD, d)} for k, d in PUBLISHED.items()})


def part_monitor(s: Store) -> None:
    r = s.ret("SX1 achat seul").to_numpy()
    s.note("SX19", [control.calibrate_cusum(r, years=y, lost_sharpe=x) for y in (1.0, 3.0) for x in (0.5, 1.0, 2.0)])
    vol = float(tf.returns(market(pea_names()).close).loc["2025-12-01":].std().median())         # le cache n'a pas de volumes : tailles relatives
    s.note("SX20", [{"vol": vol, **execution.optimal_days(share, 1.0, vol)} for share in (1e-5, 1e-3, 1e-2, 0.1)])


def part_signals(s: Store) -> None:
    us, multi = market(us_names()), market(MULTI)
    c, e = us.close[us.traded], multi.close[multi.traded]
    mk = c.pct_change(fill_method=None).mean(axis=1)
    out = {}
    for name, sc, px in (("momentum 12-1", tf.momentum_score(c), c), ("momentum résiduel", tf.residual_momentum_score(c, mk), c), ("retour 5 séances", -(c / c.shift(5) - 1), c),
                         ("tendance 63 (ETF)", tf.trend_signal(e, 63), e), ("tendance 252 (ETF)", tf.trend_signal(e, 252), e)):
        t = control.information_by_age(sc, px, start=START)
        out[name] = {"half_life": control.half_life(t), "ic": t["ic"].to_dict(), "t1": float(t["ic"].iloc[0] / t["se"].iloc[0])}
    s.note("SX23", out)
    rows = {}
    for name, w, m in (("tendance hebdomadaire (ETF)", tf.time_series_momentum(e), multi), ("momentum mensuel (actions)", tf.sorted_portfolio(tf.momentum_score(c)), us),
                       ("retour à la moyenne hebdomadaire (actions)", relative_value.reversal_weights(c), us)):
        t = execution.shortfall(w, m.open[m.traded], m.close[m.traded]).loc[START:]
        rows[name] = {k: dict(zip(("mean_bp", "t"), combine._hac_t(t[k].to_numpy(), 4), strict=True)) for k in t} | {"n": len(t)}
    s.note("SX24", rows)


def model_panel(horizon: int) -> pd.DataFrame:
    """Probabilités de hausse des champions (actions américaines, plis `test` et `holdout`), lues en LECTURE SEULE, avec contrôles et rendement futur
    exécutable (clôture t + 1 à clôture t + 1 + horizon), une date sur `horizon`."""
    import sqlite3

    from patrick.config.universe_extension import EXTENDED_TARGET_GROUPS as G
    from patrick.core import paths
    names = [x for g in ("Actions US (méga-capitalisations)", "Actions US (grandes capitalisations)") for x, _, _ in G[g]]
    conn = sqlite3.connect(f"file:{(paths.data_root() / 'patrick.db').as_posix()}?mode=ro", uri=True, timeout=30)
    try:
        conn.execute("PRAGMA query_only = 1")
        ids = dict(conn.execute("SELECT target, trial_id FROM champion WHERE horizon = ?", (horizon,)).fetchall())
        frames = []
        for sym in names:
            px = cached(sym) if sym in ids else None
            if px is None:
                continue
            rows = conn.execute("SELECT substr(ts, 1, 10), split, p_up FROM prediction WHERE trial_id = ? AND split IN ('test', 'holdout') AND p_up IS NOT NULL",
                                (ids[sym],)).fetchall()
            if not rows:
                continue
            p = pd.DataFrame(rows, columns=["date", "split", "model"])
            p.index = pd.DatetimeIndex(p["date"])
            p = p[~p.index.duplicated(keep="last")]
            c = px["close"]
            f = pd.DataFrame({"momentum": c.shift(21) / c.shift(252) - 1, "volatility": c.pct_change().rolling(60).std(), "reversal": -(c / c.shift(5) - 1),
                              "future": c.shift(-1 - horizon) / c.shift(-1) - 1})
            frames.append(f.join(p[["split", "model"]], how="inner").assign(symbol=sym))
    finally:
        conn.close()
    out = pd.concat(frames).rename_axis("date").reset_index()
    days = np.sort(out["date"].unique())[::horizon]
    return out[out["date"].isin(days)]


def part_double_sort(s: Store) -> None:
    out = {}
    for h in (5, 10):
        panel = model_panel(h)
        for split, g in panel.groupby("split"):
            row = {"names": int(g["symbol"].nunique()), "dates": int(g["date"].nunique())}
            fm = combine.fama_macbeth(g, ["model", "momentum", "volatility", "reversal"], "future")
            alone = combine.fama_macbeth(g, ["model"], "future")
            row["regression"] = fm.to_dict("index")
            row["alone"] = alone.to_dict("index")["model"]
            for ctl in ("momentum", "volatility"):
                d = combine.double_sort(g, ctl, "model", "future")
                row[ctl] = {k: dict(zip(("mean", "t"), combine._hac_t(d[k].to_numpy(), 4), strict=True)) for k in ("raw", "all")}
            out[f"{h} séances, {split}"] = row
    s.note("SX15", out)


def part_report(s: Store) -> None:
    rows = pd.DataFrame([json.loads(p.read_text(encoding="utf-8")) for p in sorted(s.folder.glob("SX*.json"))]).set_index("name")
    trials = rows["sharpe"].to_numpy() / np.sqrt(TD)
    rows["dsr"] = [(robustness.deflated((s.ret(n) - 0.02 / TD).to_numpy(), trials) or {}).get("dsr") for n in rows.index]
    from patrick.validation.dsr import expected_max_sharpe
    null = [(s.ret(n) - 0.02 / TD).to_numpy() for n in rows.index]
    rows["dsr_null"] = [robustness.psr(r, expected_max_sharpe(len(rows), 1 / np.sqrt(len(r)))) for r in null]
    rows["verdict"] = np.where(rows["sharpe"] <= 0, "écarté", np.where((rows["dsr"] >= 0.95) & (rows["alpha_t"] >= 2) & (rows["since"] > 0), "gardé", "sans avantage"))
    rows.to_csv(s.folder / "resultats.csv", encoding="utf-8")
    duels = []
    for a, b in DUELS:
        g = robustness.sharpe_gap(s.ret(a), s.ret(b), 0.02, n=1999)
        duels.append({"a": a, "b": b, **{k: g.get(k) for k in ("gap", "low", "high", "p_value")}})
    d = pd.DataFrame(duels)
    order = d["p_value"].rank(method="first")
    q = (d["p_value"] * len(d) / order).iloc[np.argsort(-order.to_numpy())].cummin()
    d["q"] = q.clip(upper=1.0)
    d.to_csv(s.folder / "duels.csv", index=False, encoding="utf-8")
    pd.set_option("display.width", 250, "display.max_columns", 30, "display.max_rows", 100)
    print(f"{len(rows)} variantes")
    print(rows[["sharpe", "sharpe_gross", "sharpe_2x", "since", "cagr", "vol", "max_dd", "turnover", "exposure", "alpha", "alpha_t", "ref_sharpe", "gap_return", "dsr", "dsr_null", "verdict"]].round(3))
    print(d.round(4))


PARTS = {k.removeprefix("part_"): v for k, v in list(globals().items()) if k.startswith("part_")}


def main(argv: list[str]) -> int:
    store = Store(Path(argv[0]))
    for name in argv[1:]:
        PARTS[name](store)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
