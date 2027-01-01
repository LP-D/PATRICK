"""Études longues de /exploration, calculées au clic : bulle, retour au-delà d'un seuil, réponse après un choc, causalité dans le temps, contagion.

Les calculs sont dans `patrick/econometrics/` ; ce module choisit les séries, corrige la p-value et rend une forme commune à la page :
`verdict`, `p`, `p_adj`, `n_tests`, `facts` (clé, valeur, format), `chart` (dates ou pas, séries), `episodes`, `net`.

`p_adj` = p x nombre d'actifs, de paires ou de couples ordonnés de la SÉLECTION (Bonferroni) : la page permet de les essayer tous, et une étude lancée sur la
paire la plus prometteuse de vingt n'est pas une étude unique. La page ne connaît pas les sélections essayées avant celle-ci : `p_adj` reste donc un minimum.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

LEVEL = 0.05
BUBBLE_MAX_POINTS = 600                                              # au-delà : dernière clôture de chaque semaine (le GSADF coûte le carré de la longueur)
CONTAGION_WINDOW = {"D": 250, "W": 104, "M": 60}
STUDIES = ("bubble", "threshold", "response", "granger_time", "contagion")
ALONE = ("bubble",)                                                 # un seul actif
GROUP = ("contagion",)                                              # toute la sélection


def _tests(kind: str, n: int) -> int:
    return {"bubble": n, "threshold": n * (n - 1) // 2}.get(kind, n * (n - 1))


def _day(d) -> str | None:
    return None if d is None else pd.Timestamp(d).strftime("%Y-%m-%d")


def _logs(levels: pd.Series) -> pd.Series:
    s = levels.dropna()
    return np.log(s) if bool((s > 0).all()) else s


def _with_p(kind: str, n_assets: int, p: float, out: dict) -> dict:
    n = _tests(kind, n_assets)
    return {**out, "p": p, "n_tests": n, "p_adj": min(1.0, p * n)}


def bubble(levels: pd.DataFrame, a: str) -> dict:
    from patrick.econometrics.bubbles import gsadf_test

    s = _logs(levels[a])
    weekly = len(s) > BUBBLE_MAX_POINTS
    if weekly:
        s = s.resample("W-FRI").last().dropna()
    res = gsadf_test(s)
    out = _with_p("bubble", levels.shape[1], res["pvalue"], {
        "facts": [("gsadf", res["gsadf"], "n2"), ("critical", res["critical_value"], "n2"), ("n", res["n_obs"], "int")], "weekly": weekly,
        "chart": {"x": [_day(d) for d in s.index], "series": [("stat", res["bsadf"].tolist()), ("threshold", res["bsadf_critical"].tolist())]},
        "episodes": [{"start": _day(e["start"]), "end": _day(e["end"]), "change": float(np.expm1(e["change"]))} for e in res["episodes"]]})
    return {**out, "verdict": "bubble_yes" if out["p_adj"] < LEVEL else "bubble_no"}


def threshold(levels: pd.DataFrame, a: str, b: str) -> dict:
    from patrick.econometrics.threshold_coint import threshold_cointegration

    res = threshold_cointegration(levels[a], levels[b])
    out = _with_p("threshold", levels.shape[1], res["pvalue"], {
        "facts": [("coint_p", res["coint_pvalue"], "p"), ("band", float(np.expm1(res["threshold"])), "pct"), ("half_in", res["half_life_inside"], "n1"),
                  ("half_out", res["half_life_outside"], "n1"), ("outside", res["share_outside"], "pct"), ("n", res["n_obs"], "int")],
        "chart": {"x": [_day(d) for d in res["gap"].index], "series": [("gap", res["gap"].tolist())], "hlines": [res["threshold"], -res["threshold"], 0.0]}})
    linked = min(1.0, res["coint_pvalue"] * out["n_tests"]) < LEVEL
    returns = res["speed_outside"] < min(0.0, res["speed_inside"])
    return {**out, "verdict": "threshold_unlinked" if not linked else "threshold_yes" if out["p_adj"] < LEVEL and returns else "threshold_no"}


def response(returns: pd.DataFrame, a: str, b: str) -> dict:
    from patrick.econometrics.local_projections import local_projection

    res = local_projection(returns[b], returns[a])
    rows = res["rows"]
    out = _with_p("response", returns.shape[1], res["joint_p"], {
        "facts": [("shock", res["shock_unit"], "pct"), ("last", rows[-1]["response"], "pct"), ("n", rows[0]["n"], "int")],
        "chart": {"x": [f"h{r['horizon']}" for r in rows], "series": [(k, [r[k] for r in rows]) for k in ("response", "lower", "upper")], "hlines": [0.0]}})
    # Dès h = 0 deux marchés bougent ensemble : seule une réponse qui s'ajoute APRÈS le jour du choc dirait quelque chose de l'avenir.
    later = local_projection(returns[b].shift(-1), returns[a], horizons=11)["joint_p"]
    out["facts"].insert(2, ("later_p", min(1.0, later * out["n_tests"]), "p"))
    same_day = out["p_adj"] < LEVEL
    return {**out, "verdict": "response_after" if later * out["n_tests"] < LEVEL else "response_same_day" if same_day else "response_none"}


def granger_time(returns: pd.DataFrame, a: str, b: str) -> dict:
    from patrick.econometrics.spillovers import time_varying_granger

    res = time_varying_granger(returns[b], returns[a])
    out = _with_p("granger_time", returns.shape[1], res["pvalue"], {
        "facts": [("window", res["window"], "int"), ("n", res["n_obs"], "int")],
        "chart": {"x": [_day(d) for d in res["stat"].index], "series": [("stat", res["stat"].tolist()), ("threshold", res["critical"].tolist())]},
        "episodes": [{"start": _day(e["start"]), "end": _day(e["end"])} for e in res["episodes"]]})
    return {**out, "verdict": "granger_yes" if out["p_adj"] < LEVEL else "granger_no"}


def contagion(returns: pd.DataFrame, freq: str) -> dict:
    from patrick.econometrics.spillovers import connectedness

    window = CONTAGION_WINDOW.get(freq, 60)
    res = connectedness(returns, window=window if len(returns) >= 2 * window else None)
    rolling = res["rolling"]
    names = list(returns.columns)
    return {"p": None, "p_adj": None, "n_tests": None, "verdict": "contagion_yes" if res["total"] > res["noise_floor"] else "contagion_no",
            "facts": [("total", res["total"] / 100, "pct"), ("floor", res["noise_floor"] / 100, "pct"), ("n", res["n_obs"], "int")],
            "chart": None if rolling is None else {"x": [_day(d) for d in rolling.index], "series": [("index", (rolling / 100).tolist())], "hlines": [res["noise_floor"] / 100]},
            "net": [{"symbol": s, "to": res["to"][s] / 100, "from": res["from"][s] / 100, "net": res["net"][s] / 100} for s in sorted(names, key=lambda s: -res["net"][s])]}


def run(kind: str, levels: pd.DataFrame, returns: pd.DataFrame, freq: str, a: str | None, b: str | None) -> dict:
    if kind == "bubble":
        return bubble(levels, a)
    if kind == "threshold":
        return threshold(levels, a, b)
    if kind == "response":
        return response(returns, a, b)
    if kind == "granger_time":
        return granger_time(returns, a, b)
    return contagion(returns, freq)
