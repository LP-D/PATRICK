"""Une étude complète du laboratoire de stratégies : de la description JSON envoyée par la page au résultat JSON affiché.

`normalise(spec)` valide et complète la description (dates, frais en %, exécution, modèle ou règles libres, robustesse) ;
`run(spec, book, progress)` charge les cours, compile la stratégie, lance le backtest, l'indice de référence, les métriques, les épreuves de
robustesse et la grille de sensibilité. Tout est déterministe (graines fixes) : relancer la même étude donne le même résultat.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from patrick.strategylab import (
    backtest,
    data,
    diagnostics,
    indicators,
    metrics,
    robustness,
    rules,
    templates,
    trials,
    universe,
)

VERSION = 7                 # 3 (23/12/2026) : le P&L de chaque opération compte ses frais d'entrée;
                            # 4 : référence qui commence tard comparée aux dates communes ; 5 : de même si elle s'arrête avant la fin;
                            # 6 (24/12/2026) : décomposition, régimes, facteurs, excursions, instruments au hasard, empreinte;
                            # 7 (26/12/2026) : les frais du premier jour comptent dans la pire baisse et le rendement annualisé
BENCH_GAP = 5               # séances sans cours tolérées pour la référence, comme pour les instruments (`data.build_market`)
MAX_GRID = 144
MAX_TRADES_SHOWN = 4000
SIZING_KEYS = ("method", "n", "target", "max_weight", "leverage", "allocation")
COST_DEFAULTS = {"commission": 0.10, "min_fee": 0.0, "fixed": 0.0, "slippage": 5.0, "borrow": 1.0, "cash_rate": 2.0, "financing_spread": 1.0}
COST_BOUNDS = {"commission": (0, 5), "min_fee": (0, 100), "fixed": (0, 100), "slippage": (0, 500), "borrow": (0, 50), "cash_rate": (-5, 20),
               "financing_spread": (0, 20)}


class StudyError(ValueError):
    """Description d'étude invalide : message en français."""


def _num(x: Any) -> Any:
    if isinstance(x, dict):
        return {str(k): _num(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_num(v) for v in x]
    if isinstance(x, (np.bool_, bool)):
        return bool(x)
    if isinstance(x, (np.integer, int)):
        return int(x)
    if isinstance(x, (np.floating, float)):
        f = float(x)
        return f if math.isfinite(f) else None
    if isinstance(x, (pd.Timestamp, datetime)):
        return x.date().isoformat()
    return x


def _date(value, name: str, default: str | None = None) -> pd.Timestamp | None:
    if value in (None, ""):
        return pd.Timestamp(default) if default else None
    try:
        ts = pd.Timestamp(value)
    except (ValueError, TypeError) as exc:
        raise StudyError(f"Date invalide pour {name}.") from exc
    if not 1950 <= ts.year <= 2100:
        raise StudyError(f"Date hors limites pour {name}.")
    return ts.normalize()


def _pct(value, name: str, lo: float, hi: float) -> float | None:
    if value in (None, "", 0, "0"):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError) as exc:
        raise StudyError(f"{name} : nombre attendu.") from exc
    if not lo <= v <= hi:
        raise StudyError(f"{name} doit être compris entre {lo} et {hi}.")
    return v


def normalise(spec: dict) -> dict:
    """Description complète et validée (copie)."""
    s = copy.deepcopy(spec or {})
    s["name"] = str(s.get("name") or "Étude").strip()[:80]
    s["symbols"] = data.parse_symbols(s.get("symbols") or [])
    if not s["symbols"]:
        raise StudyError("Choisissez au moins un instrument.")
    if len(s["symbols"]) > data.MAX_TRADED:
        raise StudyError(f"Au plus {data.MAX_TRADED} instruments.")
    start = _date(s.get("start"), "le début", "2005-01-01")
    end = _date(s.get("end"), "la fin") or pd.Timestamp(datetime.now(UTC).date())
    if end <= start:
        raise StudyError("La fin doit être postérieure au début.")
    oos = _date(s.get("oos_start"), "la coupure hors échantillon")
    if oos is not None and not start < oos < end:
        raise StudyError("La coupure hors échantillon doit tomber entre le début et la fin.")
    s.update({"start": start.date().isoformat(), "end": end.date().isoformat(), "oos_start": oos.date().isoformat() if oos is not None else None})
    try:
        s["capital"] = float(s.get("capital") or 10_000)
    except (TypeError, ValueError) as exc:
        raise StudyError("Capital invalide.") from exc
    if not 100 <= s["capital"] <= 1e10:
        raise StudyError("Le capital doit être compris entre 100 et 10 milliards.")
    costs = {**COST_DEFAULTS, **{k: v for k, v in (s.get("costs") or {}).items() if v not in (None, "")}}
    for k, (lo, hi) in COST_BOUNDS.items():
        try:
            costs[k] = float(costs[k])
        except (TypeError, ValueError) as exc:
            raise StudyError(f"Frais : {k} invalide.") from exc
        if not lo <= costs[k] <= hi:
            raise StudyError(f"Frais : {k} doit être compris entre {lo} et {hi}.")
    s["costs"] = {k: costs[k] for k in COST_DEFAULTS}
    ex = s.get("execution") or {}
    s["execution"] = {"lag": int(ex.get("lag", 1)), "at": ex.get("at", "close") if ex.get("at") in ("close", "open") else "close"}
    s["template"] = s.get("template") or "custom"
    if s["template"] not in templates.TEMPLATES:
        raise StudyError("Modèle inconnu.")
    try:
        s["params"] = templates.resolve(s["template"], s.get("params") or {})
    except templates.TemplateError as exc:
        raise StudyError(str(exc)) from exc
    risk = s.get("risk") or {}
    s["risk"] = {"stop_loss": _pct(risk.get("stop_loss"), "Stop de perte (%)", 0.1, 95), "take_profit": _pct(risk.get("take_profit"), "Objectif de gain (%)", 0.1, 1000),
                 "trailing": _pct(risk.get("trailing"), "Stop suiveur (%)", 0.1, 95), "max_days": _pct(risk.get("max_days"), "Durée maximale (séances)", 1, 2520)}
    bench = str(s.get("benchmark") or "").strip().upper()
    s["benchmark"] = bench or ("__EQUAL__" if len(s["symbols"]) > 1 else s["symbols"][0])
    if s["benchmark"] not in ("__EQUAL__", "__CASH__") and not data.SYMBOL_RE.match(s["benchmark"]):
        raise StudyError("Indice de référence invalide.")
    ev = s.get("events") or {}
    s["events"] = {"source": ev.get("source") or "earnings", "dates": str(ev.get("dates") or "")[:20_000], "quarters": int(ev.get("quarters") or 40)}
    rob = s.get("robustness") or {}
    s["robustness"] = {"random": bool(rob.get("random", True)), "bootstrap": bool(rob.get("bootstrap", True)), "grid": rob.get("grid") or None,
                       "neighbourhood": bool(rob.get("neighbourhood", False)), "factors": bool(rob.get("factors", False))}
    s["membership"] = universe.clean(s.get("membership"))
    s["allow_yahoo"] = bool(s.get("allow_yahoo", True))
    return s


def compile_strategy(s: dict) -> tuple[backtest.Strategy, dict]:
    """La stratégie du moteur et sa forme lisible (règles affichées par la page). Les règles libres (`rules`) remplacent celles du modèle."""
    built = templates.compile_template(s["template"], s["params"])
    custom = s.get("rules") or None
    if custom:
        for key in ("long_entry", "long_exit", "short_entry", "short_exit", "selection", "overlay"):
            if key in custom:
                built[key] = custom[key] or None
        for key in ("decision", "rebalance"):
            if custom.get(key):
                built[key] = custom[key]
        if custom.get("sizing"):
            built["sizing"] = {**(built.get("sizing") or {}), **custom["sizing"]}
    sizing = {"method": "equal", "allocation": "sleeves", **(built.get("sizing") or {})}
    for k in SIZING_KEYS:
        if (s.get("sizing") or {}).get(k) not in (None, ""):
            sizing[k] = s["sizing"][k]
    if sizing.get("method") == "fixed":
        sizing["weights"] = {str(k).upper(): v for k, v in (s.get("weights") or {}).items()}
    if s.get("decision"):
        built["decision"] = s["decision"]
    if s.get("rebalance"):
        built["rebalance"] = s["rebalance"]
    risk = {k: v for k, v in s["risk"].items() if v}
    risk = {k: (v / 100 if k != "max_days" else v) for k, v in risk.items()}
    strat = backtest.Strategy(long_entry=built.get("long_entry"), long_exit=built.get("long_exit"), short_entry=built.get("short_entry"),
                              short_exit=built.get("short_exit"), selection=built.get("selection"), sizing=sizing, overlay=built.get("overlay"),
                              risk=risk, decision=built.get("decision", "daily"), rebalance=built.get("rebalance", "monthly"))
    readable = {k: v for k, v in {"long_entry": strat.long_entry, "long_exit": strat.long_exit, "short_entry": strat.short_entry, "short_exit": strat.short_exit,
                                   "selection": strat.selection, "sizing": {k: v for k, v in sizing.items() if not k.startswith("_")}, "overlay": strat.overlay,
                                   "risk": risk, "decision": strat.decision, "rebalance": strat.rebalance}.items()}
    return strat, {**readable, "pair": bool(built.get("pair")), "events": bool(built.get("events"))}


def costs_of(s: dict) -> backtest.Costs:
    c = s["costs"]
    return backtest.Costs(commission=c["commission"] / 100, min_fee=c["min_fee"], fixed=c["fixed"], slippage=c["slippage"] / 10_000,
                          borrow=c["borrow"] / 100, cash_rate=c["cash_rate"] / 100, financing_spread=c["financing_spread"] / 100)


def aux_symbols(strat: backtest.Strategy, benchmark: str) -> list[str]:
    out = []
    for grp in (strat.long_entry, strat.long_exit, strat.short_entry, strat.short_exit):
        for op in rules.operands(grp):
            if op.get("symbol"):
                out.append(str(op["symbol"]).upper())
    if strat.selection and isinstance(strat.selection.get("rank_by"), dict) and strat.selection["rank_by"].get("symbol"):
        out.append(str(strat.selection["rank_by"]["symbol"]).upper())
    if benchmark not in ("__EQUAL__", "__CASH__"):
        out.append(benchmark)
    return list(dict.fromkeys(out))


def _benchmark(m: indicators.Market, s: dict, costs: backtest.Costs, start, end, capital: float) -> tuple[pd.Series | None, str]:
    bench = s["benchmark"]
    if bench == "__CASH__":
        return None, "liquidités"
    if bench == "__EQUAL__":
        strat = backtest.Strategy(rebalance="monthly", sizing={"method": "equal", "allocation": "active"})
        res = backtest.run(m, strat, costs, start, end, capital, lag=1)
        return res.daily["equity"], "équipondéré (rééquilibré chaque mois)"
    if bench not in m.close.columns:
        return None, bench
    px = m.close[bench].ffill(limit=BENCH_GAP)
    px = px[(px.index >= pd.Timestamp(start)) & (px.index <= pd.Timestamp(end))].dropna()
    if len(px) < 20:
        return None, bench
    return capital * px / px.iloc[0], bench


def check_history(m: indicators.Market, s: dict, strat: backtest.Strategy) -> list[str]:
    """CO14 : refuse la stratégie si un de ses indicateurs n'a de valeur pour aucun instrument avant la fin de l'étude : ses conditions seraient
    toujours fausses et elle resterait en liquidités sans le dire. L'historique d'avant le début de l'étude compte, puisqu'il sert de chauffe.
    Renvoie des remarques quand l'indicateur n'est calculable qu'en cours d'étude, ou pas pour tous les instruments."""
    ops = [op for grp in (strat.long_entry, strat.long_exit, strat.short_entry, strat.short_exit) for op in rules.operands(grp)]
    if strat.selection and isinstance(strat.selection.get("rank_by"), dict) and strat.selection["rank_by"].get("ind") in indicators.INDICATORS:
        ops.append(strat.selection["rank_by"])
    if strat.sizing.get("method") in ("inverse_vol", "vol_target"):
        ops.append({"ind": "vol", "n": int(strat.sizing.get("n", 60) or 60)})
    if strat.overlay:
        ops.append({"ind": "vol", "n": int(strat.overlay.get("n", 60) or 60)})
    start, end = pd.Timestamp(s["start"]), pd.Timestamp(s["end"])
    index = m.index[m.index <= end]
    notes: list[str] = []
    seen: set[tuple] = set()
    for op in ops:
        if op.get("ind") not in indicators.INDICATORS:                      # opérande mal formé : le moteur le dit mieux
            continue
        name, need = indicators.label(op), indicators.sessions_needed(op)
        symbol = str(op["symbol"]).upper() if op.get("symbol") else None
        if (name, need, symbol) in seen or (symbol and symbol not in m.close.columns):
            continue
        seen.add((name, need, symbol))
        since = {c: index[(index >= m.close[c].first_valid_index()) & (index <= m.close[c].last_valid_index())] for c in ([symbol] if symbol else m.traded)}
        ready = {c: days[need - 1] for c, days in since.items() if len(days) >= need}
        if not ready:
            best = max(since, key=lambda c: len(since[c]))
            raise StudyError(f"L'indicateur {name} demande {need} séances de cours, et {best} n'en a que {len(since[best])} jusqu'au "
                             f"{end.date().isoformat()}. Raccourcissez l'indicateur ou choisissez une période plus longue.")
        late = sorted(set(since) - set(ready))
        if late:
            notes.append(f"{name} : historique trop court pour {', '.join(late)}, jamais calculable")
        first = min(ready.values())
        if first > max(start, index[0]) and need > 1:
            notes.append(f"{name} n'est calculable qu'à partir du {first.date().isoformat()}")
    return notes


def run_once(m: indicators.Market, s: dict, strat: backtest.Strategy, costs: backtest.Costs) -> backtest.Result:
    check_history(m, s, strat)
    return backtest.run(m, strat, costs, pd.Timestamp(s["start"]), pd.Timestamp(s["end"]), s["capital"], lag=s["execution"]["lag"], at=s["execution"]["at"])


def _grid_axes(s: dict) -> list[tuple[str, list]]:
    grid = s["robustness"].get("grid")
    if not grid:
        return []
    meta = templates.TEMPLATES[s["template"]]["params"]
    axes = []
    for axis in ("x", "y"):
        a = grid.get(axis)
        if not a or not a.get("param"):
            continue
        name = a["param"]
        if name not in meta or meta[name]["type"] not in ("int", "float"):
            raise StudyError(f"Grille : le paramètre {name} n'est pas numérique.")
        try:
            lo, hi, n = float(a["min"]), float(a["max"]), int(a.get("steps", 6))
        except (KeyError, TypeError, ValueError) as exc:
            raise StudyError("Grille : bornes invalides.") from exc
        if not 2 <= n <= 12 or hi <= lo:
            raise StudyError("Grille : entre 2 et 12 valeurs, maximum supérieur au minimum.")
        values = list(np.linspace(lo, hi, n))
        if meta[name]["type"] == "int":
            values = sorted({round(v) for v in values})
        axes.append((name, values))
    if len(axes) == 2 and axes[0][0] == axes[1][0]:
        raise StudyError("Grille : deux paramètres différents.")
    total = int(np.prod([len(v) for _, v in axes])) if axes else 0
    if total > MAX_GRID:
        raise StudyError(f"Grille : au plus {MAX_GRID} combinaisons.")
    return axes


def _daily_sharpe(ret: pd.Series) -> float:
    sd = ret.std()
    return float(ret.mean() / sd) if sd > 0 else math.nan


def run_grid(m: indicators.Market, s: dict, costs: backtest.Costs, axes: list[tuple[str, list]], say) -> dict:
    combos = [[]]
    for name, values in axes:
        combos = [c + [(name, v)] for c in combos for v in values]
    returns, cells, tried = {}, [], {}
    for i, combo in enumerate(combos):
        say(0.55 + 0.30 * i / len(combos), f"Grille {i + 1}/{len(combos)}")
        cell, res = _cell(m, s, costs, dict(combo))
        cells.append(cell)
        if res is not None:
            returns[", ".join(f"{k} = {v}" for k, v in combo)] = res.daily["ret"]
            tried[trials.key({**s, "params": templates.resolve(s["template"], {**s["params"], **dict(combo)})})] = _daily_sharpe(res.daily["ret"])
    frame = pd.DataFrame(returns).fillna(0.0) if returns else pd.DataFrame()
    wf = robustness.walk_forward(frame, list(frame.columns)) if len(frame.columns) >= 2 else None
    valid = [c for c in cells if c.get("sharpe") is not None and c["sharpe"] == c["sharpe"]]
    plateau = None
    if valid:
        best = max(c["sharpe"] for c in valid)
        plateau = float(np.mean([c["sharpe"] >= 0.5 * best for c in valid])) if best > 0 else 0.0
    pbo = robustness.pbo_of(frame) if len(frame.columns) >= 2 else None
    return {"axes": [{"param": n, "values": v} for n, v in axes], "cells": cells, "walk_forward": wf, "plateau": plateau, "pbo": pbo,
            "_tried": tried}


def _cell(m: indicators.Market, s: dict, costs: backtest.Costs, combo: dict) -> tuple[dict, backtest.Result | None]:
    """Un réglage essayé : l'étude relancée avec ces paramètres, ou l'erreur si le réglage est impossible."""
    variant = copy.deepcopy(s)
    try:
        variant["params"] = templates.resolve(s["template"], {**s["params"], **combo})
        strat, _ = compile_strategy(variant)
        res = run_once(m, variant, strat, costs)
    except (templates.TemplateError, backtest.BacktestError, rules.RuleError, StudyError) as exc:
        return {"params": combo, "error": str(exc)}, None
    core = metrics.core(res.daily["ret"], res.daily["equity"], costs.cash_rate, start=s["capital"])
    return {"params": combo, "sharpe": core["sharpe"], "cagr": core["cagr"], "max_dd": core["max_dd"], "trades": len(res.trades)}, res


NEIGHBOUR_STEPS = (-2, -1, 0, 1, 2)
NEIGHBOUR_WIDTH = 0.15


def neighbourhood_axes(s: dict) -> list[tuple[str, list]]:
    """QT9 : au plus deux paramètres et cinq valeurs chacun, centrées sur le réglage choisi (pas d'environ 15 %, au moins le pas du modèle, dans ses
    bornes). Les paramètres de la grille passent d'abord. Un paramètre qui ne change rien à la stratégie compilée (règles modifiées, pondération
    imposée) est écarté : ses voisins, tous identiques, feraient un faux plateau."""
    meta = templates.TEMPLATES[s["template"]]["params"]
    grid = s["robustness"].get("grid") or {}
    asked = [(grid.get(a) or {}).get("param") for a in ("x", "y")]
    names = list(dict.fromkeys([p for p in asked if p in meta] + list(meta)))
    base = compile_strategy(s)[1]
    axes: list[tuple[str, list]] = []
    for name in names:
        p = meta[name]
        if p["type"] not in ("int", "float") or len(axes) == 2:
            continue
        centre, step = s["params"][name], p["step"]
        width = step * max(1, round(NEIGHBOUR_WIDTH * abs(centre) / step))
        values = [centre + k * width for k in NEIGHBOUR_STEPS]
        values = [v if p["type"] == "int" or v == centre else round(v, 6) for v in values if p["min"] <= v <= p["max"]]

        def acts(v, name=name) -> bool:
            try:
                return compile_strategy({**s, "params": templates.resolve(s["template"], {**s["params"], name: v})})[1] != base
            except templates.TemplateError:
                return False
        if any(acts(v) for v in values if v != centre):
            axes.append((name, values))
    return axes


def run_neighbourhood(m: indicators.Market, s: dict, costs: backtest.Costs, core: dict, n_trades: int, say) -> dict:
    """QT9 : part des réglages voisins (centre exclu, réglages impossibles exclus) dont le Sharpe reste positif. Diagnostic d'un réglage déjà
    choisi : ces essais ne sont pas transmis au Sharpe déflaté (voir `robustness`)."""
    axes = neighbourhood_axes(s)
    if not axes:
        return {"available": False}
    combos: list[dict] = [{}]
    for name, values in axes:
        combos = [{**c, name: v} for c in combos for v in values]
    cells, around = [], []
    for i, combo in enumerate(combos):
        if all(s["params"][k] == v for k, v in combo.items()):
            cells.append({"params": combo, "sharpe": core["sharpe"], "cagr": core["cagr"], "max_dd": core["max_dd"], "trades": n_trades})
            continue
        say(0.85 + 0.05 * i / len(combos), f"Voisinage {i + 1}/{len(combos)}")
        cell, _ = _cell(m, s, costs, combo)
        cells.append(cell)
        around.append(cell)
    valid = [c for c in around if c.get("sharpe") is not None and math.isfinite(c["sharpe"])]
    positive = sum(c["sharpe"] > 0 for c in valid)
    return {"available": True, "axes": [{"param": n, "values": v} for n, v in axes], "cells": cells, "tried": len(around), "valid": len(valid),
            "invalid": len(around) - len(valid), "positive": positive, "share": positive / len(valid) if valid else None}


DELAYS = (0, 1, 2)


def run_delays(m: indicators.Market, s: dict, strat: backtest.Strategy, costs: backtest.Costs, core: dict) -> dict:
    """AM11 : la même étude exécutée une et deux séances plus tard, frais compris. Au-delà du délai maximal du moteur, la ligne reste vide."""
    rows = []
    for extra in DELAYS:
        lag, c = s["execution"]["lag"] + extra, core
        if extra:
            c = {}
            if lag <= backtest.MAX_LAG:
                res = run_once(m, {**s, "execution": {**s["execution"], "lag": lag}}, strat, costs)
                c = metrics.core(res.daily["ret"], res.daily["equity"], costs.cash_rate, start=s["capital"])
        rows.append({"extra": extra, "lag": lag, **{k: c.get(k) for k in ("cagr", "sharpe", "max_dd")}})
    return {"rows": rows}


def _code_digest() -> bytes:
    """Empreinte du code du laboratoire et des mesures qu'il emprunte : une correction du moteur invalide d'elle-même les études gardées."""
    h = hashlib.sha256()
    here = Path(__file__).parent
    for path in [*sorted(here.glob("*.py")), here.parent / "validation" / "dsr.py", here.parent / "validation" / "pbo.py"]:
        h.update(path.name.encode() + path.read_bytes().replace(b"\r\n", b"\n"))
    return h.digest()


CODE = _code_digest()       # lu au chargement : le code qui tourne, même si une mise à jour réécrit les fichiers ensuite


SIGN_CHUNK, SIGN_TOLERANCE = 32, 1e-4


def price_signature(m: indicators.Market, extra: dict[str, pd.Series]) -> list[float]:
    """Résumé des cours : somme des logarithmes par tranche de 32 séances. Deux téléchargements Yahoo du même titre diffèrent d'environ un
    millionième sur la plupart des séances (mesuré le 24/12/2026 : 1,4e-6 au plus) ; une empreinte exacte, ou arrondie, ne se répéterait donc jamais.
    On compare ces sommes à `SIGN_TOLERANCE` près : un seul cours changé de plus de 0,02 % est vu, le bruit (au plus 5e-5 par tranche) ne l'est pas."""
    blocks = [np.log(getattr(m, f).to_numpy(dtype=float)) for f in ("open", "high", "low", "close")] + [np.log1p(m.volume.to_numpy(dtype=float))]
    blocks += [np.log(px.to_numpy(dtype=float))[:, None] for _, px in sorted(extra.items())]
    return [round(float(v), 6) for b in blocks if len(b) for v in np.add.reduceat(np.nan_to_num(b), np.arange(0, len(b), SIGN_CHUNK), axis=0).ravel()]


def same_prices(a: list[float] | None, b: list[float]) -> bool:
    return a is not None and len(a) == len(b) and bool(np.allclose(a, b, rtol=0, atol=SIGN_TOLERANCE))


def fingerprint(m: indicators.Market, s: dict, extra: dict[str, pd.Series], source: dict[str, str]) -> str:
    """RA8 : empreinte de ce qui détermine le résultat, sauf le niveau des cours (`price_signature`) : séances cotées, événements, réglages (sauf
    le nom), version et code. La fin demandée est ramenée à la dernière séance connue : relancer le lendemain sans cours nouveau est la même étude."""
    h = hashlib.sha256(CODE)
    spec = {**{k: v for k, v in s.items() if k != "name"}, "end": min(s["end"], m.index[-1].date().isoformat())}
    head = {"version": VERSION, "spec": spec, "columns": list(m.close.columns), "traded": m.traded, "source": dict(sorted(source.items())),
            "events": {k: [str(d) for d in v] for k, v in sorted(m.events.items())}}
    h.update(json.dumps(head, sort_keys=True, default=str).encode())
    h.update(m.index.asi8.tobytes())
    for f in data.FIELDS:
        h.update(getattr(m, f).isna().to_numpy().tobytes())
    for sym, px in sorted(extra.items()):
        h.update(sym.encode() + px.index.asi8.tobytes() + px.isna().to_numpy().tobytes())
    return h.hexdigest()[:32]


def run(spec: dict, book: data.PriceBook, progress: Callable[[float, str], None] | None = None, file_events: pd.DataFrame | None = None,
        earnings_fetch: Callable | None = None, partial: Callable[[dict], None] | None = None, known: Callable[[str, list[float]], dict | None] | None = None,
        register: Callable[[list[str], dict[str, float]], dict[str, float]] | None = None) -> dict:
    """`partial` (RA7) reçoit les résultats sans robustesse ni verdict dès qu'ils sont prêts. `known` (RA8) reçoit l'empreinte de l'étude et le résumé
    de ses cours, et peut rendre le résultat déjà enregistré : il est alors renvoyé tel quel, sans calcul. `register` (`trials.add`) note les réglages essayés et rend tous ceux du même terrain."""
    say = progress or (lambda _f, _m: None)
    s = normalise(spec)
    strat, readable = compile_strategy(s)
    costs = costs_of(s)
    aux = aux_symbols(strat, s["benchmark"])
    extra = list(diagnostics.FACTOR_ETFS) if s["robustness"]["factors"] else []
    needed = book.downloads_needed(list(dict.fromkeys(s["symbols"] + aux + extra)))
    if len(needed) > data.MAX_DOWNLOADS:
        raise StudyError(f"{len(needed)} instruments à télécharger, au plus {data.MAX_DOWNLOADS}.")
    m, missing, notes = data.build_market(s["symbols"], aux, book, end=pd.Timestamp(s["end"]), pair=readable["pair"],
                                          benchmark=None if s["benchmark"].startswith("__") else s["benchmark"], progress=say)
    factor_closes = {}
    for sym in extra:
        say(0.31, f"Facteurs : {sym}")
        frame = book.get(sym)
        if frame is not None:
            factor_closes[sym] = frame["close"].loc[:s["end"]]
    composition = None
    if s["membership"]:
        composition, more = universe.attach(m, s["membership"], s["start"], missing)
        notes += more
    if readable["events"]:
        say(0.32, "Événements")
        notes += data.attach_events(m, s["events"]["source"], m.traded, file_events, s["events"]["dates"], s["events"]["quarters"], fetch=earnings_fetch)
    first_price = min(m.close[c].first_valid_index() for c in m.traded)
    if pd.Timestamp(s["start"]) < first_price:
        notes.append(f"premiers cours le {first_price.date().isoformat()} : l'étude commence à cette date")
        s["start"] = first_price.date().isoformat()
        if s["oos_start"] and pd.Timestamp(s["oos_start"]) <= first_price:
            s["oos_start"] = None
    mark, sign = fingerprint(m, s, factor_closes, book.source), price_signature(m, factor_closes)
    if known is not None and (stored := known(mark, sign)) is not None:
        say(1.0, "Terminé")
        return stored
    say(0.36, "Backtest")
    try:
        notes += check_history(m, s, strat)
        res = run_once(m, s, strat, costs)
    except (rules.RuleError, indicators.IndicatorError) as exc:
        raise StudyError(str(exc)) from exc
    notes += res.notes
    daily = res.daily
    cash = costs.cash_rate
    core = metrics.core(daily["ret"], daily["equity"], cash, start=s["capital"])
    trades_stats = metrics.trade_stats(res.trades)
    say(0.42, "Indice de référence")
    bench_eq, bench_label = _benchmark(m, s, costs, pd.Timestamp(s["start"]), pd.Timestamp(s["end"]), s["capital"])
    bench_core, vs, bench_known, bench_since, bench_until, common_core = None, {}, None, None, None, None
    if bench_eq is not None:
        bench_eq = bench_eq.reindex(daily.index).ffill()
        first = bench_eq.first_valid_index()
        if s["benchmark"] in m.close.columns:
            last = m.close[s["benchmark"]].last_valid_index()
            if int((daily.index > last).sum()) > BENCH_GAP:            # en deçà, le dernier cours est prolongé comme pour tout trou de cotation
                bench_until = last
                bench_eq = bench_eq.where(bench_eq.index <= last)
        known = bench_eq.loc[first:bench_until]
        bench_ret = known.pct_change().fillna(0.0)
        bench_known = bench_ret.iloc[1:]
        own_ret = daily["ret"]
        # Référence plus courte que l'étude : aucun rendement (surtout pas zéro) hors de ses cours, et la stratégie est remesurée sur ces mêmes
        # dates pour la comparaison. Si elle commence plus tard, sa courbe part de la valeur de la stratégie ce jour-là.
        if first > daily.index[0]:
            bench_since = first
        if bench_since is not None or bench_until is not None:
            own_ret = daily["ret"].loc[first:bench_until].copy()
            if bench_since is not None:
                own_ret.iloc[0] = 0.0
            common_core = metrics.core(own_ret, daily["equity"].loc[first:bench_until], cash,
                                       start=s["capital"] if bench_since is None else None)
        if bench_since is not None:
            bench_eq = bench_eq * (daily["equity"].loc[first] / known.iloc[0])
        bench_core = metrics.core(bench_ret, known, cash)
        vs = metrics.versus(own_ret, bench_ret, cash)
    returns = m.returns()[m.traded]
    cost_frac = (daily["costs"] / daily["equity"].shift(1).fillna(s["capital"]))
    diagnostics.excursions(res.trades, m, s["execution"]["at"])
    ref, ref_label = diagnostics.reference_curve(m, s["benchmark"])

    eq = daily["equity"]
    from_start = metrics.with_start(eq, s["capital"])                         # CO1 : les frais du premier jour comptent dans les baisses
    dd = metrics.drawdown(from_start).iloc[1:]
    dates, eq_s = metrics.sample(eq)
    keep = [daily.index.get_loc(pd.Timestamp(d)) for d in dates]
    # D39 (200 idées, 2026-12-08) : la même courbe sans aucun frais (mêmes ordres, rendements bruts) -- l'écart entre les deux est le coût
    eq_gross = s["capital"] * (1 + daily["ret_gross"]).cumprod()
    series = {"dates": dates, "equity": eq_s, "drawdown": [float(dd.iloc[i]) for i in keep], "gross": [float(daily["gross"].iloc[i]) for i in keep],
              "net": [float(daily["net"].iloc[i]) for i in keep], "positions": [int(daily["positions"].iloc[i]) for i in keep],
              "equity_gross": [float(eq_gross.iloc[i]) for i in keep]}
    if bench_eq is not None:
        bdd = metrics.drawdown(bench_eq)
        series["benchmark"] = [float(bench_eq.iloc[i]) for i in keep]
        series["bench_drawdown"] = [float(bdd.iloc[i]) for i in keep]
    monthly = res.weights.resample("ME").last()
    held = [c for c in monthly.columns if monthly[c].abs().max() > 1e-4]
    order = sorted(held, key=lambda c: -monthly[c].abs().mean())[:12]
    allocation = {"dates": [d.date().isoformat() for d in monthly.index], "symbols": order,
                  "weights": [[float(monthly[c].iloc[i]) for c in order] for i in range(len(monthly))],
                  "other": [float(monthly.drop(columns=order).abs().sum(axis=1).iloc[i]) if len(held) > len(order) else 0.0 for i in range(len(monthly))]}
    gain = float(eq.iloc[-1] - s["capital"])
    contrib = sorted(({"symbol": k, "pnl": v, "share": (v / gain) if gain else None} for k, v in res.contributions.items()), key=lambda x: -abs(x["pnl"]))
    by_year = daily["costs"].groupby(daily.index.year).sum()
    years = max(core["years"], 1 / metrics.TD)
    result = {
        "version": VERSION, "generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "spec": s, "strategy": readable,
        "universe": [{"symbol": c, "first": m.close[c].first_valid_index().date().isoformat(), "last": m.close[c].last_valid_index().date().isoformat(),
                      "source": book.source.get(c, "calculé")} for c in m.traded],
        "aux": m.aux, "missing": missing, "notes": notes,
        "period": {"start": daily.index[0].date().isoformat(), "end": daily.index[-1].date().isoformat(), "days": len(daily)},
        "summary": {**core, "final_equity": float(eq.iloc[-1]), "pnl": gain, "exposure": float(daily["gross"].mean()),
                    "time_invested": float((daily["gross"] > 1e-6).mean()), "turnover_annual": float(daily["turnover"].sum() / years),
                    "costs_total": res.costs_total, "costs_annual_share": float(cost_frac.sum() / years)},
        "trade_stats": trades_stats, "trade_distribution": metrics.trade_distribution(res.trades),
        "benchmark": {"label": bench_label, "metrics": bench_core, "versus": vs, "since": bench_since, "until": bench_until,
                      "strategy": common_core} if bench_core else {"label": bench_label, "metrics": None},
        "periodic": metrics.periodic(eq, s["capital"]), "bench_periodic": metrics.periodic(bench_eq.dropna()) if bench_eq is not None else None,
        "drawdowns": metrics.drawdown_periods(from_start), "series": series, "allocation": allocation,
        "rolling": metrics.rolling(daily["ret"], cash_rate=cash),
        "trades": res.trades[-MAX_TRADES_SHOWN:], "trades_total": len(res.trades), "contributions": contrib,
        "costs": {"total": res.costs_total, "by_year": {str(k): float(v) for k, v in by_year.items()}},
        "decomposition": diagnostics.decomposition(res.weights, returns, daily), "excursions": diagnostics.excursion_summary(res.trades),
        "regimes": diagnostics.by_regime(daily["ret"], bench_known, ref, ref_label, cash), "composition": composition,
        "fingerprint": mark, "price_signature": sign, "robustness": None, "verdict": None,
    }
    own = {trials.key(s): _daily_sharpe(daily["ret"])}
    if register is not None:                                                 # avant de montrer quoi que ce soit : une étude arrêtée ensuite a été vue
        register(m.traded, own)
    if partial is not None:                                                  # RA7 : l'essentiel tout de suite, sans verdict
        partial(_num({**result, "partial": True}))
    say(0.46, "Robustesse")
    split = robustness.split(daily["ret"], s["oos_start"], cash) if s["oos_start"] else None
    timed = bool(strat.long_entry or strat.short_entry or strat.selection)      # toujours investi : le calendrier n'a rien à prouver
    rand = robustness.random_timing(res.weights, returns, n=300) if s["robustness"]["random"] and timed else None
    cost_sens = robustness.cost_sensitivity(daily["ret_gross"], cost_frac, cash, bench_core["cagr"] if bench_core else None,
                                            since=bench_since, until=bench_until)
    picks = diagnostics.random_picks(res.weights, returns, m.close) if s["robustness"]["random"] and m.members is None else None
    boot = robustness.bootstrap(daily["ret"], n=500, cash_rate=cash) if s["robustness"]["bootstrap"] else None
    ruin = robustness.ruin(daily["ret"]) if s["robustness"]["bootstrap"] else None
    gap = robustness.sharpe_gap(daily["ret"], bench_known, cash)
    delay = run_delays(m, s, strat, costs, core)
    psr = robustness.psr(daily["ret"].to_numpy())
    axes = _grid_axes(s)
    grid = run_grid(m, s, costs, axes, say) if axes else None
    tried = {**own, **(grid.pop("_tried") if grid else {})}
    ground = register(m.traded, tried) if register is not None else tried
    dsr = robustness.deflated(daily["ret"].to_numpy(), np.array(list(ground.values())))
    if dsr:
        dsr["earlier"] = len(ground) - len(tried)
    around = run_neighbourhood(m, s, costs, core, len(res.trades), say) if s["robustness"]["neighbourhood"] else None
    judged = bench_core if common_core is None or len(bench_known) >= robustness.MIN_GAP_DAYS else None      # trop peu de dates communes : épreuve non jouée
    verdict = robustness.verdict(core, judged, rand, split, cost_sens, dsr, trades_stats.get("count", 0), common=common_core)
    result["factors"] = diagnostics.factor_model(daily["ret"], factor_closes, cash) if s["robustness"]["factors"] else None
    result["robustness"] = {"split": split, "random": rand, "picks": picks, "costs": cost_sens, "bootstrap": boot, "psr": psr, "grid": grid, "dsr": dsr, "sharpe_gap": gap,
                            "delay": delay, "ruin": ruin, "neighbourhood": around}
    result["verdict"] = verdict
    say(1.0, "Terminé")
    return _num(result)
