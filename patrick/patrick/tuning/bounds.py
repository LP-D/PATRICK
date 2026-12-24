"""CO32 : un réglage retenu au bord de l'espace de recherche. L'optimum est peut-être plus loin ; élargir la borne le dira."""
from __future__ import annotations

import math

from patrick.config import defaults as D

EDGE = 0.02      # à moins de 2 % de l'étendue (en échelle logarithmique pour un paramètre cherché ainsi)


def search_space(algo: str, bounds: dict | None = None) -> dict[str, tuple[float, float, dict]]:
    """`{paramètre: (bas, haut, spécification)}` réellement cherché, mêmes règles que `optuna_runner.suggest_params`."""
    specs = D.OPTUNA_PARAM_SPECS.get(algo) or D.DL_OPTUNA_PARAM_SPECS.get(algo) or D.LINEAR_OPTUNA_PARAM_SPECS.get(algo) or {}
    default = D.DEFAULT_OPTUNA_BOUNDS.get(algo) or D.DL_DEFAULT_OPTUNA_BOUNDS.get(algo) or D.LINEAR_DEFAULT_OPTUNA_BOUNDS.get(algo) or {}
    chosen = (bounds or {}).get(algo) or {}
    space = {}
    for name, spec in specs.items():
        lo, hi = chosen.get(name) or default[name]
        space[name] = (float(lo), float(hi), spec)
    return space


def params_at_bounds(algo: str, params: dict, bounds: dict | None = None) -> list[dict]:
    """`[{"param", "value", "bound", "side"}]` des paramètres au bord. Un intervalle réduit à un point n'a pas de bord ; une borne qui est
    aussi la limite permise du paramètre (`min_allowed`, `max_allowed`) ne peut pas être élargie : elle n'est pas signalée."""
    out = []
    for name, (lo, hi, spec) in search_space(algo, bounds).items():
        value = params.get(name)
        if value is None or isinstance(value, bool) or not isinstance(value, int | float) or hi <= lo:
            continue
        if spec["type"] == "int":
            low, high = value <= lo, value >= hi
        else:
            scale = math.log if spec.get("log") and lo > 0 and value > 0 else float
            position = (scale(value) - scale(lo)) / (scale(hi) - scale(lo))
            low, high = position <= EDGE, position >= 1 - EDGE
        if low and lo > float(spec.get("min_allowed", -math.inf)):
            out.append({"param": name, "value": value, "bound": lo, "side": "low"})
        elif high and hi < float(spec.get("max_allowed", math.inf)):
            out.append({"param": name, "value": value, "bound": hi, "side": "high"})
    return out


def bounds_note(algo: str, params: dict, bounds: dict | None = None) -> str:
    """La phrase du journal, vide quand aucun paramètre n'est au bord."""
    edges = params_at_bounds(algo, params, bounds)
    if not edges:
        return ""
    listed = ", ".join(f"{e['param']} = {e['value']:.4g} (borne {'basse' if e['side'] == 'low' else 'haute'} {e['bound']:.4g})" for e in edges)
    return f"  [WARN] réglage {algo} au bord de l'espace de recherche : {listed}. Le meilleur réglage est peut-être au-delà."
