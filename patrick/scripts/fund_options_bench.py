"""Options des fonds de l'ADR 0054, avec et sans, sur le même historique : exposition en stress (QT7), zone sans ordre (QT8), parité signée (QT9).

Usage : python scripts/fund_options_bench.py [--out rapport.md]   (environ deux minutes ; base ouverte en `mode=ro`)

Rejeu des signaux du HOLDOUT des champions avec le code des fonds : `systematic.decide_directional`, `autopilot._weights`, `regime.daily`,
`combo.round_trip_cost`, `signal_score`. Un signal du jour t s'exécute à la clôture de la première séance suivante ; volatilités, covariances et
régime ne lisent que les cours jusqu'à t. Simplifications, communes à tous les bras : pas de change ni de dividende, frais au tarif médian.
Biais commun à tous les bras : les champions ont été promus en partie sur ce holdout, les niveaux sont flattés ; seuls les ÉCARTS se lisent.
Fonds PEA : le classement (score, une position par actif) se fait sur le holdout d'avant `CUT`, le rejeu commence à `CUT`.
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from dataclasses import replace

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

from patrick.config import universe_extension as UX
from patrick.core.perf import TRADING_DAYS
from patrick.data.session_calendar import classify_asset_class
from patrick.fund import (
    asset_classes,
    autopilot,
    combo,
    envelopes,
    regime,
    signal_score,
    systematic,
)
from patrick.simulate import metrics as simmetrics
from patrick.tracking import db as trackdb

START, CUT = pd.Timestamp("2025-09-01"), pd.Timestamp("2026-02-02")
BASE = autopilot.Settings()
ARMS = {
    "référence": BASE,
    "QT7 exposition x0,5": replace(BASE, stress_exposure=0.5),
    "QT7 exposition x0,25": replace(BASE, stress_exposure=0.25),
    "QT8 zone 0,5 aller-retour": replace(BASE, no_trade_multiple=0.5),
    "QT8 zone 1 aller-retour": replace(BASE, no_trade_multiple=1.0),
    "QT8 zone 2 allers-retours": replace(BASE, no_trade_multiple=2.0),
    "parité de risque (A30)": replace(BASE, weighting="risk_parity"),
    "QT9 parité signée": replace(BASE, weighting="risk_parity_signed"),
}
VERSUS = {"QT9 parité signée": "parité de risque (A30)"}          # les autres bras se comparent à la référence
QUANT = ("Actions US", "Actions France", "Actions Europe", "Actions Asie", "Indices",
         "ETF", "Devises", "Future")


def read_cells(conn: sqlite3.Connection) -> list[dict]:
    group = {s: g for g, items in UX.all_target_groups().items() for s, _ in items}
    priced = {s for s, in conn.execute("SELECT symbol FROM fund_price_meta")}
    out = []
    for target, horizon, trial in conn.execute("SELECT target, horizon, trial_id FROM champion WHERE horizon <= 30 ORDER BY trial_id").fetchall():
        if target not in priced or (horizon != 1 and group.get(target) not in envelopes.PEA_GROUPS):
            continue
        rows = conn.execute("SELECT ts, y_pred, y_proba, p_up, y_true FROM prediction INDEXED BY sqlite_autoindex_prediction_1 "
                            "WHERE trial_id = ? AND split = 'holdout' AND path_id = -1 ORDER BY ts", (trial,)).fetchall()
        if len(rows) < 100:
            continue
        df = pd.DataFrame(rows, columns=["ts", "y_pred", "y_proba", "p_up", "y_true"]).astype({"p_up": float})
        df["ts"] = pd.to_datetime(df["ts"])
        out.append({"target": target, "horizon": horizon, "group": group.get(target), "df": df.drop_duplicates("ts")})
    return out


def pea_selection(cells: list[dict], closes: pd.DataFrame) -> list[dict]:
    """Les 25 modèles d'un PEA de 5 000 € (200 € au moins par position), classés sur le holdout d'avant `CUT`."""
    scored = []
    for cell in cells:
        if envelopes.pea_eligibility(cell["target"], {cell["target"]: cell["group"]}) is not None:
            continue
        past = cell["df"][cell["df"]["ts"] < CUT - pd.offsets.BDay(cell["horizon"])].dropna(subset=["y_true"])
        up = past["y_true"].round().isin(signal_score.UP_CLASSES)
        if len(past) < 60 or up.nunique() < 2:
            continue
        auc = roc_auc_score(up, combo._p_up(past).to_numpy())
        scored.append((cell, auc, signal_score.profile_of(past["y_pred"].tolist())))
    tau2 = signal_score.prior_variance([(auc, p, c["horizon"]) for c, auc, p in scored])
    cost = signal_score.trade_cost(1.0, envelopes.REAL_MIN_POSITION)
    ranked = sorted(((signal_score.score(auc, c["horizon"], p, tau2, cost)["score"], i, c) for i, (c, auc, p) in enumerate(scored)
                     if auc > 0.5 and not signal_score.flat(p) and closes[c["target"]].loc[:CUT].iloc[-1] < envelopes.REAL_MIN_POSITION),
                    key=lambda x: (-x[0], x[1]))
    best: dict[str, dict] = {}
    for _, _, cell in ranked:
        best.setdefault(cell["target"], cell)
    return list(best.values())[:25]


def make_weights(cells: list[dict], s: autopilot.Settings, days: pd.DatetimeIndex, vols: pd.DataFrame, rets: pd.DataFrame, short: bool,
                 signs: pd.DataFrame) -> pd.DataFrame:
    """Poids de chaque modèle, chaque jour : le vrai `autopilot._weights` sur ce qui est connu ce jour-là."""
    targets = [c["target"] for c in cells]
    out = {}
    for day in days:
        vol = vols.loc[day, targets]
        priced = [{"target": t, "vol": float(v), "allow_short": short, "last_signal": {"direction": "DOWN" if signs.at[day, t] < 0 else "UP"}}
                  for t, v in zip(targets, vol, strict=True) if np.isfinite(v) and v > 0]
        known = rets.loc[:day, [m["target"] for m in priced]].iloc[-autopilot.RISK_PARITY_WINDOW:] if s.weighting in autopilot.RISK_PARITIES else None
        w = autopilot._weights(priced, s, known)
        out[day] = {m["target"]: w[id(m)] for m in priced}
    return pd.DataFrame(out).T.reindex(columns=targets)


def replay(cells: list[dict], s: autopilot.Settings, weights: pd.DataFrame, closes: pd.DataFrame, vols: pd.DataFrame, stressed: pd.Series,
           *, start: pd.Timestamp, end: pd.Timestamp, capital: float, short: bool, flat_fee: float | None) -> dict:
    grid = closes.index[(closes.index >= start) & (closes.index <= end)]
    pnl, held, fees, orders = np.zeros(len(grid)), np.zeros(len(grid)), 0.0, 0
    known_stress = stressed.reindex(weights.index, method="ffill").fillna(False).astype(bool)
    for cell in cells:
        target, horizon, df = cell["target"], cell["horizon"], cell["df"]
        df = df[(df["ts"] >= start) & (df["ts"] <= end)]
        px = closes[target].loc[start:end].dropna()
        if df.empty or len(px) < 3:
            continue
        kind = "equity" if flat_fee is not None else "cfd"
        first = weights.index[weights.index.searchsorted(df["ts"].iloc[0], side="right") - 1]
        w0 = weights.at[first, target]
        if not np.isfinite(w0):
            continue
        signal = pd.Series(np.where(df["y_pred"].isin(signal_score.UP_CLASSES), 1.0, -1.0), index=pd.DatetimeIndex(df["ts"]))
        strong = None
        if s.no_trade_multiple:                                   # seuil figé au premier jour, comme à la création d'une règle
            cost = combo.round_trip_cost(kind, target, capital * w0, "EUR", flat_fee, horizon)
            bar = signal_score.min_conviction(cost, float(vols.at[first, target]), horizon, s.no_trade_multiple)
            strong = {ts: abs(2.0 * p - 1.0) >= bar for ts, p in combo._p_up(df).items()}
        opened, values, at = None, px.to_numpy(), grid.get_indexer(px.index)      # `at` : place de chaque séance du titre sur la grille commune
        if strong is not None:
            events = systematic.decide_directional(signal, short, horizon, strong=strong, hold_on_weak=True)
        else:                                                     # mêmes ordres dans tous les bras sans zone : calculés une fois
            events = cell.get("events") or systematic.decide_directional(signal, short, horizon)
            cell["events"] = events
        for ev in events:
            i = px.index.searchsorted(pd.Timestamp(ev["requested"]))
            if ev["action"] == "open":
                opened = None
                if i >= len(px) - 1:
                    continue
                day = weights.index[weights.index.searchsorted(pd.Timestamp(ev["signal"]), side="right") - 1]
                size = capital * weights.at[day, target] * (s.stress_exposure if known_stress[day] else 1.0)
                quantity = size / values[i] if flat_fee is None else np.floor(size / values[i])
                if not np.isfinite(quantity) or quantity <= 0:
                    continue
                opened = (i, quantity * (1 if ev["side"] == "long" else -1))
            elif opened is not None:
                j, q = opened
                i = min(max(i, j + (horizon if ev["reason"] == "horizon" else 1)), len(px) - 1)
                notional = abs(q) * values[j]
                cost = combo.round_trip_cost(kind, target, notional, "EUR", flat_fee, horizon) * notional
                pnl[at[j + 1:i + 1]] += q * np.diff(values[j:i + 1])
                pnl[at[j]] -= cost / 2
                pnl[at[i]] -= cost / 2
                held[at[j] + 1:at[i] + 1] += notional
                fees, orders, opened = fees + cost, orders + 2, None
    nav = pd.Series(capital + pnl.cumsum(), index=grid)
    returns = nav.pct_change().fillna(pnl[0] / capital)
    return {"returns": returns, "sharpe": simmetrics.sharpe_ratio(returns), "dd": simmetrics.max_drawdown(nav)[0], "ret": nav.iloc[-1] / capital - 1,
            "fees": fees / capital, "orders": orders, "gross": held.mean() / capital}


def paired_interval(a: pd.Series, b: pd.Series, draws: int = 1000, block: int = 10) -> tuple[float, float]:
    """Intervalle à 95 % de l'écart de Sharpe (b - a) : blocs de 10 séances, tirés aux mêmes dates pour les deux bras."""
    x = np.column_stack([a.to_numpy(), b.reindex(a.index).fillna(0.0).to_numpy()])
    rng, n = np.random.default_rng(0), len(x)
    starts = rng.integers(0, n, (draws, int(np.ceil(n / block))))
    idx = ((starts[:, :, None] + np.arange(block)) % n).reshape(draws, -1)[:, :n]
    sample = x[idx]
    std = sample.std(axis=1, ddof=1)
    sharpe = np.where(std > 0, sample.mean(axis=1) / np.where(std > 0, std, 1.0), 0.0) * np.sqrt(TRADING_DAYS)
    low, high = np.percentile(sharpe[:, 1] - sharpe[:, 0], [2.5, 97.5])
    return float(low), float(high)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=None)
    parser.add_argument("--only", nargs="*", help="débuts de noms de fonds à rejouer (tous par défaut ; à lancer à deux processus au plus)")
    args = parser.parse_args()
    t0 = time.time()
    conn = sqlite3.connect(f"file:{trackdb.default_db_path()}?mode=ro", uri=True, timeout=60)
    cells = read_cells(conn)
    symbols = sorted({c["target"] for c in cells})
    wanted = [*symbols, regime.VIX, regime.MARKET, regime.EUROPE]
    rows = []
    for symbol in dict.fromkeys(wanted):
        rows += conn.execute("SELECT symbol, day, close FROM fund_price WHERE symbol = ? AND day >= '2023-06-01' AND close IS NOT NULL", (symbol,)).fetchall()
    conn.close()
    prices = pd.DataFrame(rows, columns=["symbol", "day", "close"])
    closes = prices.pivot(index="day", columns="symbol", values="close")
    closes.index = pd.to_datetime(closes.index)
    closes = closes[closes.index.dayofweek < 5]
    print(f"{len(cells)} modèles, {len(symbols)} cibles ({time.time() - t0:.0f} s)", flush=True)
    own = {s: closes[s].dropna().pct_change() for s in symbols}
    vols = pd.DataFrame({s: r.rolling(autopilot.VOL_WINDOW).std() for s, r in own.items()}).reindex(closes.index).ffill(limit=5)
    rets = pd.DataFrame(own).reindex(closes.index)
    labels = {"PEA": regime.daily(None, closes[regime.EUROPE].dropna()), "CTO": regime.daily(closes[regime.VIX].dropna(), closes[regime.MARKET].dropna())}
    stressed = {k: v["label"].isin(regime.STRESSED) for k, v in labels.items()}
    end = pd.Timestamp("2026-10-08")

    groups = {name: set(asset_classes.CLASSES[name]) for name in QUANT}
    funds = [("PEA (achat seul, 5 000 €, 1 € par ordre)", pea_selection(cells, closes), "PEA", CUT, 5000.0, False, 1.0)]
    one_day = [c for c in cells if c["horizon"] == 1 and classify_asset_class(c["target"]) != "crypto"]
    funds += [(f"{name} (achat et vente, 1 j)", [c for c in one_day if c["group"] in g], "CTO", START, 1e7, True, None)
              for name, g in groups.items()]
    lines = [f"Rejeu du {pd.Timestamp.now():%d/%m/%Y}, jusqu'au {end:%d/%m/%Y}.", ""]
    for zone, flag in stressed.items():
        inside = flag.loc[START:end]
        lines.append(f"Séances en tension ou extrême ({'Europe' if zone == 'PEA' else 'VIX et S&P 500'}) depuis le {START:%d/%m/%Y} : "
                     f"{inside.mean():.0%} de {len(inside)}.")
    for title, members, zone, start, capital, short, flat_fee in funds:
        if len(members) < 5 or (args.only and not title.startswith(tuple(args.only))):
            continue
        days = closes.index[(closes.index >= start - pd.Timedelta(days=5)) & (closes.index <= end) & (closes.index.dayofweek < 5)]
        signs = pd.DataFrame({c["target"]: pd.Series(np.where(c["df"]["y_pred"].isin(signal_score.UP_CLASSES), 1.0, -1.0), index=c["df"]["ts"])
                              for c in members}).reindex(closes.index).ffill().reindex(days).fillna(1.0)
        weights = {w: make_weights(members, replace(BASE, weighting=w), days, vols, rets, short, signs)
                   for w in autopilot.WEIGHTINGS if short or w != "risk_parity_signed"}
        done: dict[str, dict] = {}
        for arm, settings in ARMS.items():
            if settings.weighting in weights:
                done[arm] = replay(members, settings, weights[settings.weighting], closes, vols, stressed[zone], start=start, end=end, capital=capital,
                                   short=short, flat_fee=flat_fee)
        lines += ["", f"### {title} : {len(members)} modèles, depuis le {start:%d/%m/%Y}", "",
                  "| Bras | Rendement | Sharpe | Écart de Sharpe (IC 95 %) | Repli maximal | Frais / capital | Ordres | Exposition moyenne |",
                  "|---|---|---|---|---|---|---|---|"]
        for arm, r in done.items():
            gap = "référence"
            if arm != "référence":
                ref = done[VERSUS.get(arm, "référence")]
                low, high = paired_interval(ref["returns"], r["returns"])
                gap = f"{r['sharpe'] - ref['sharpe']:+.2f} [{low:+.2f} ; {high:+.2f}]" + (" contre A30" if arm in VERSUS else "")
            lines.append(f"| {arm} | {r['ret']:+.1%} | {r['sharpe']:.2f} | {gap} | {r['dd']:.1%} | {r['fees']:.2%} | {r['orders']} | {r['gross']:.0%} |")
        print(f"{title} ({time.time() - t0:.0f} s)", flush=True)
    text = "\n".join(lines)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    sys.stdout.reconfigure(encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
