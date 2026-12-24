"""Analyse d'un run de reinforcement learning (table `job`, `kind: rl`) : lecture du run (verdict, croissance au-delà d'acheter-garder,
part de l'agent, frais : `rl.reading`), plis (validation et repli du moteur 2), courbes d'équité hors échantillon contre les références,
drawdowns, positions, rendements, Sharpe glissant, statistiques de comparaison, graines, variables.

Source : le résultat du job (`result_json`) et, pour le détail quotidien, `rl_oos.csv` (une ligne par date hors échantillon : position,
rendement net, coût, rendements d'acheter-garder, de momentum et -- moteur 2 -- de la tendance 200 j, de l'agent sans repli et qui avait
la main). Sans le CSV (supprimé, autre poste), les courbes amincies du résultat servent de repli. Tout est en lecture seule."""
from __future__ import annotations

import contextlib
import json
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

from patrick.analysis import stats_core as sc
from patrick.analysis.context import iso

APP_ROOT = Path(__file__).resolve().parents[2]
SECTIONS = ("overview", "folds", "equity", "returns", "stats", "features", "notes")
MAX_POINTS = 1500
MAX_MOVES = 60


class RLRun:
    def __init__(self, row: dict, result: dict | None, config: dict):
        self.row, self.result, self.config = row, result, config
        self._daily: pd.DataFrame | None = None
        self.notes: list[str] = []

    @property
    def job_id(self) -> str:
        return self.row["job_id"]

    @property
    def ready(self) -> bool:
        return bool(self.result)

    def _find_csv(self) -> Path | None:
        art = ((self.result or {}).get("artifacts") or {}).get("oos_csv")
        out_dir = ((self.config.get("output") or {}).get("dir")) or ""
        cands = []
        if art:
            p = Path(art)
            cands += [p, APP_ROOT / p, Path(out_dir) / p.name, APP_ROOT / out_dir / p.name]
        for c in cands:
            if c.is_file():
                return c
        return None

    def daily(self) -> pd.DataFrame | None:
        """Une ligne par date hors échantillon : position, net, cost, buy_hold, momentum ; repli sur les courbes du résultat."""
        if self._daily is not None:
            return self._daily
        path = self._find_csv()
        if path is not None:
            with contextlib.suppress(OSError, ValueError, pd.errors.ParserError):
                df = pd.read_csv(path, parse_dates=["date"]).rename(columns={
                    "net_return": "net", "buy_hold_return": "buy_hold", "momentum_return": "momentum", "trend_return": "trend",
                    "agent_net_return": "agent_raw"})
                if len(df):
                    self._daily = df.set_index("date").sort_index()
                    return self._daily
        cur = (self.result or {}).get("curves") or {}
        if cur.get("dates"):
            eq = pd.DataFrame({k: cur[k] for k in ("strategy", "buy_hold", "momentum", "trend", "position") if k in cur},
                              index=pd.to_datetime(cur["dates"]))
            out = pd.DataFrame(index=eq.index)
            for name, col in (("net", "strategy"), ("buy_hold", "buy_hold"), ("momentum", "momentum"), ("trend", "trend")):
                if col in eq:
                    out[name] = eq[col].pct_change().fillna(eq[col].iloc[0] - 1.0)
            out["position"] = eq.get("position", 0.0)
            out["cost"] = 0.0
            self.notes.append("thinned_curves")
            self._daily = out
            return out
        return None


def load_run(conn: sqlite3.Connection, job_id: str) -> RLRun | None:
    row = conn.execute(
        "SELECT job_id, status, phase, created_at, started_at, finished_at, error, result_json, config_json FROM job "
        "WHERE job_id = ? AND config_json LIKE '%\"kind\":\"rl\"%'", (job_id,)).fetchone()
    if row is None:
        return None
    keys = ("job_id", "status", "phase", "created_at", "started_at", "finished_at", "error", "result_json", "config_json")
    r = dict(zip(keys, row, strict=True))
    result = None
    with contextlib.suppress(TypeError, ValueError):
        result = json.loads(r["result_json"]) if r["result_json"] else None
    config: dict = {}
    with contextlib.suppress(TypeError, ValueError):
        config = json.loads(r["config_json"]) or {}
    if result is None and r["status"] == "error":           # run arrêté : ses plis terminés, annoncés comme partiels (CO36)
        from patrick.rl import partial
        result = partial.load(config, job_id)
    return RLRun(r, result, config)


def _summ(net, pos, cost, dates) -> dict:
    from patrick.rl import metrics as rlm
    return rlm.summarize(np.asarray(net, dtype=float), np.asarray(pos, dtype=float), np.asarray(cost, dtype=float), pd.DatetimeIndex(dates))


# ----------------------------------------------------------------------------------------------------------- sections
def overview(run: RLRun) -> dict:
    from patrick.rl import reading as rl_reading
    from patrick.rl.history import display_warnings

    res, cfg = run.result or {}, run.config
    rl = cfg.get("rl") or {}
    obj = cfg.get("objective") or {}
    target = res.get("target") or obj.get("target_symbol")
    warnings = display_warnings({**res, "kind": "rl"}).get("warnings") if res else []
    return {"available": run.ready, "reason": None if run.ready else "not_ready",
            "reading": rl_reading.of_result(res, target) if res else None, "agent_ungated": res.get("agent_ungated"),
            "run": {"job_id": run.job_id, "name": res.get("name") or cfg.get("name"), "target": res.get("target") or obj.get("target_symbol"),
                    "algo": res.get("algo") or rl.get("algo"), "status": run.row["status"], "phase": run.row["phase"],
                    "started_at": run.row["started_at"], "finished_at": run.row["finished_at"], "error": run.row["error"]},
            "period": [res.get("start"), res.get("end")], "n_rows": res.get("n_rows"), "n_pool": res.get("n_features_pool"),
            "n_folds": res.get("n_folds"), "elapsed_s": res.get("elapsed_s"), "warnings": warnings or [],
            "strategy": res.get("strategy"), "baselines": res.get("baselines"), "seeds": res.get("seeds") or [],
            "stats": res.get("stats"),
            "settings": {k: rl.get(k) for k in ("algo", "action_space", "n_levels", "allow_short", "max_leverage", "cost_bps", "slippage_bps",
                                                "reward", "risk_aversion", "obs_lookback", "episode_length", "max_features",
                                                "feature_selection", "total_timesteps", "learning_rate", "gamma", "rebalance_every",
                                                "train_cost_mult", "val_frac", "gate", "engine_version")}}


def folds(run: RLRun) -> dict:
    res = run.result or {}
    items = []
    for f in res.get("folds") or []:
        s, b = f.get("strategy") or {}, f.get("buy_hold") or {}
        items.append({"fold": f.get("fold"), "train_start": f.get("train_start"), "train_end": f.get("train_end"),
                      "test_start": f.get("test_start"), "test_end": f.get("test_end"), "n_train": f.get("n_train"),
                      "n_test": f.get("n_test"), "strategy": s, "buy_hold": b, "momentum": f.get("momentum"),
                      "agent": f.get("agent"), "fit_end": f.get("fit_end"), "val_start": f.get("val_start"), "n_fit": f.get("n_fit"),
                      "n_val": f.get("n_val"), "val_score": f.get("val_score"), "gated": f.get("gated"),
                      "n_features": len(f.get("features") or []), "features": f.get("features") or []})
    if not items:
        return {"available": False, "reason": "no_folds"}
    wins = sum(1 for i in items if (i["strategy"].get("sharpe") or -9) > (i["buy_hold"].get("sharpe") or -9))
    has_gate = any(i["gated"] is not None for i in items)
    return {"available": True, "folds": items, "wins_vs_buy_hold": wins, "n": len(items),
            "n_gated": sum(1 for i in items if i["gated"]) if has_gate else None,
            "range": [min(i["train_start"] or i["test_start"] for i in items), max(i["test_end"] for i in items)]}


def _moves(dates, pos, net, cost, asset) -> list[dict]:
    """Journal lisible : un changement de position par ligne, et ce qui a suivi jusqu'au changement suivant."""
    at = np.flatnonzero(np.abs(np.diff(np.r_[0.0, pos])) > 1e-9)
    out = []
    for i, j in zip(at, [*at[1:], len(pos)], strict=True):
        out.append({"date": iso(dates[i]), "from": float(pos[i - 1]) if i else 0.0, "to": float(pos[i]), "bars": int(j - i), "cost": float(cost[i]),
                    "net": float(np.prod(1 + net[i:j]) - 1), "asset": float(np.prod(1 + asset[i:j]) - 1)})
    return out


def equity(run: RLRun) -> dict:
    """Courbes d'équité (départ 1) de l'agent, d'acheter-garder, de momentum et de « à plat », drawdowns, Sharpe glissant (252 jours),
    positions, rendements mensuels. Les coûts de transaction sont déjà déduits du rendement net de l'agent."""
    d = run.daily()
    if d is None or d.empty:
        return {"available": False, "reason": "no_daily"}
    from patrick.rl import metrics as rlm
    dates = d.index
    net = d["net"].to_numpy(dtype=float)
    pos = d["position"].to_numpy(dtype=float) if "position" in d else np.zeros(len(d))
    cost = d["cost"].to_numpy(dtype=float) if "cost" in d else np.zeros(len(d))
    series = {"agent": net}
    controls = d["agent_controls"].to_numpy(dtype=float) if "agent_controls" in d else None
    if "agent_raw" in d and controls is not None and (controls < 0.5).any():      # l'agent sans repli, seulement si le repli a joué
        series["agent_raw"] = d["agent_raw"].to_numpy(dtype=float)
    for k in ("buy_hold", "trend", "momentum"):
        if k in d:
            series[k] = d[k].to_numpy(dtype=float)
    series["flat"] = np.zeros(len(d))
    curves = {k: rlm.equity_curve(v) for k, v in series.items()}
    dd = {k: sc.drawdown_series(v) for k, v in curves.items()}
    roll = {}
    for k in ("agent", "buy_hold"):
        if k in series:
            r = pd.Series(series[k])
            sd = r.rolling(252, min_periods=126).std()
            roll[k] = (r.rolling(252, min_periods=126).mean() / sd.where(sd > 1e-12) * np.sqrt(252)).to_numpy()
    idx = sc.thin_indices(len(d), MAX_POINTS)
    folds_ = (run.result or {}).get("folds") or []
    stats = {"agent": _summ(net, pos, cost, dates)}
    if "agent_raw" in series:
        raw_pos = d["agent_position"].to_numpy(dtype=float) if "agent_position" in d else np.zeros(len(d))
        stats["agent_raw"] = _summ(series["agent_raw"], raw_pos, np.zeros(len(d)), dates)
    for k in ("buy_hold", "trend", "momentum"):
        if k in series:
            stats[k] = _summ(series[k], np.ones(len(d)) if k == "buy_hold" else np.sign(pos) * 0.0, np.zeros(len(d)), dates)
    r_a = pd.Series(net, index=dates)
    monthly = (1.0 + r_a).groupby([dates.year, dates.month]).prod() - 1.0
    changes = np.abs(np.diff(np.r_[0.0, pos]))
    asset = d["buy_hold"].to_numpy(dtype=float) if "buy_hold" in d else np.full(len(d), np.nan)
    moves = [] if run.notes else _moves(dates, pos, net, cost, asset)      # courbes amincies : les changements n'y sont pas tous
    holding = []
    start = 0
    for i in range(1, len(pos) + 1):
        if i == len(pos) or pos[i] != pos[start]:
            if pos[start] != 0:
                holding.append(i - start)
            start = i
    return {"available": True, "dates": [iso(t) for t in dates[idx]], "idx": idx.tolist(), "n": len(d), "notes": run.notes,
            "moves": moves[-MAX_MOVES:][::-1], "n_moves": len(moves),
            "curves": {k: v[idx] for k, v in curves.items()}, "drawdown": {k: v[idx] for k, v in dd.items()},
            "rolling_sharpe": {k: v[idx] for k, v in roll.items()}, "position": pos[idx], "stats": stats,
            "controls": controls[idx] if controls is not None else None,
            "agent_share": float(controls.mean()) if controls is not None and len(controls) else None,
            "months": [{"y": int(y), "m": int(m), "r": float(v)} for (y, m), v in monthly.items()],
            "folds": [{"fold": f.get("fold"), "start": f.get("test_start"), "end": f.get("test_end")} for f in folds_],
            "exposure": {"mean_abs": float(np.abs(pos).mean()), "share_long": float((pos > 0.05).mean()), "share_short": float((pos < -0.05).mean()),
                         "share_flat": float((np.abs(pos) <= 0.05).mean()), "turnover_per_year": float(changes.sum() / max(len(pos) / 252, 1e-9)),
                         "n_changes": int((changes > 1e-9).sum()), "mean_holding": float(np.mean(holding)) if holding else None,
                         "cost_total": float(cost.sum())}}


def returns(run: RLRun) -> dict:
    """Distribution des rendements quotidiens nets (histogramme, asymétrie, kurtosis, pire jour) et position moyenne selon le signe
    du rendement de la veille de l'actif (l'agent suit-il la tendance ou la contre-t-il ?)."""
    d = run.daily()
    if d is None or d.empty:
        return {"available": False, "reason": "no_daily"}
    net = d["net"].to_numpy(dtype=float)
    lim = float(np.quantile(np.abs(net), 0.995)) or 0.01
    h = sc.histogram(np.clip(net, -lim, lim), 41, -lim, lim)
    out = {"available": True, "hist": h, "mean": float(net.mean()), "std": float(net.std(ddof=1)) if len(net) > 1 else None,
           "skew": float(pd.Series(net).skew()), "kurtosis": float(pd.Series(net).kurt()), "worst": float(net.min()),
           "best": float(net.max()), "p_win": float((net > 0).mean()), "n": len(net), "clip": lim}
    if "buy_hold" in d and "position" in d:
        bh = d["buy_hold"].to_numpy(dtype=float)
        pos = d["position"].to_numpy(dtype=float)
        prev = np.r_[np.nan, bh[:-1]]
        out["position_after"] = {"up_day": float(np.nanmean(pos[prev > 0])) if (prev > 0).any() else None,
                                 "down_day": float(np.nanmean(pos[prev < 0])) if (prev < 0).any() else None}
        out["corr_position_asset"] = sc.clean(np.corrcoef(pos, bh)[0, 1]) if np.std(pos) > 0 and np.std(bh) > 0 else None
    return out


def stats(run: RLRun) -> dict:
    res = run.result or {}
    from patrick.rl import reading as rl_reading
    return {"available": run.ready, "stats": res.get("stats"), "seeds": res.get("seeds") or [], "baselines": res.get("baselines"),
            "strategy": res.get("strategy"), "n_trials": (res.get("stats") or {}).get("n_trials"),
            "reading": rl_reading.of_result(res) if res else None}


def features(run: RLRun) -> dict:
    res = run.result or {}
    usage = res.get("feature_usage") or []
    n_folds = res.get("n_folds") or max((u[1] for u in usage), default=0)
    from patrick.analysis.sec_meta import feature_family
    items = [{"feature": u[0], "folds": u[1], "family": feature_family(u[0])} for u in usage]
    fam: dict[str, int] = {}
    for it in items:
        fam[it["family"]] = fam.get(it["family"], 0) + it["folds"]
    tot = sum(fam.values()) or 1
    return {"available": bool(items), "usage": items[:60], "n": len(items), "n_folds": n_folds,
            "families": sorted(({"family": k, "share": v / tot} for k, v in fam.items()), key=lambda r: -r["share"]),
            "pool": res.get("n_features_pool")}


_BUILDERS = {"overview": overview, "folds": folds, "equity": equity, "returns": returns, "stats": stats, "features": features, "notes": None}


def build(conn: sqlite3.Connection, job_id: str, section: str) -> dict | None:
    if section not in _BUILDERS:
        raise KeyError(section)
    run = load_run(conn, job_id)
    if run is None:
        return None
    if section == "notes":
        from patrick.tracking import research_notes
        obj = run.config.get("objective") or {}
        target, horizon = obj.get("target_symbol"), (obj.get("horizons") or [1])[0]
        mine = research_notes.list_notes(conn, run_id=job_id, include_archived=True)
        ids = {n["note_id"] for n in mine}
        related = [n for n in research_notes.list_notes(conn, target=target, horizon=horizon) if n["note_id"] not in ids]
        return sc.jsonable({"available": True, "run_id": job_id, "target": target, "horizon": horizon, "notes": mine, "related": related[:50]})
    out = _BUILDERS[section](run)
    if run.result and run.result.get("partial"):
        out["partial"] = {"k": run.result.get("folds_done"), "n": run.result.get("n_folds")}
    return sc.jsonable(out)


def is_rl_job(conn: sqlite3.Connection, job_id: str) -> bool:
    return conn.execute("SELECT 1 FROM job WHERE job_id = ? AND config_json LIKE '%\"kind\":\"rl\"%'", (job_id,)).fetchone() is not None

