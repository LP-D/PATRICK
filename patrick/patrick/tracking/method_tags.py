"""Balises de méthode d'un run (C34, D47 des 200 idées, 2026-12-07).

Un run enregistré est relu avec les règles de son époque (`RunConfig.from_stored_json`, champs « faux pour tout run enregistré ») :
`patrick resume` reprend ainsi un vieux run sans règle 1-SE, classé par F1, et un run relancé suit les règles d'aujourd'hui. Les deux
n'ont pas la même méthode et leurs métriques ne se comparent pas directement ; rien ne le disait. Ce module lit la configuration
ENREGISTRÉE (dictionnaire JSON, sans validation) et renvoie :

- `tags(config)` : les écarts à la méthode d'un run neuf (clés de `RULES`), pour la page d'un run ;
- `mismatched(configs)` : les clés sur lesquelles des runs comparés divergent, pour l'alerte des tableaux qui les mélangent.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable

from patrick.config import defaults as D


def _section(config: dict, name: str) -> dict:
    value = config.get(name) if isinstance(config, dict) else None
    return value if isinstance(value, dict) else {}


def _method_version(config: dict) -> int:
    try:
        return int(_section(config, "validation").get("method_version", 1) or 1)
    except (TypeError, ValueError):
        return 1


def _kalman(config: dict) -> str | None:
    models = _section(config, "features").get("vol_models") or []
    if not isinstance(models, list):
        return None
    if "kalman" in models:
        return "kalman"
    return next((m for m in models if isinstance(m, str) and m.startswith("kalman_")), None)


# clé -> (lecture de la valeur ENREGISTRÉE, valeur d'un run neuf). Un champ absent prend la valeur qui reproduit le run d'alors.
RULES: dict[str, tuple[Callable[[dict], object], object]] = {
    "method_version": (_method_version, D.CURRENT_METHOD_VERSION),
    "one_se_rule": (lambda c: bool(_section(c, "selection").get("one_se_rule", False)), True),
    "criterion": (lambda c: _section(c, "selection").get("criterion", "F1_dir"), "AUC_dir"),
    "sign_first_classes": (lambda c: bool(_section(c, "validation").get("sign_first_classes", False)), True),
    "drop_stale_returns": (lambda c: bool(_section(c, "validation").get("drop_stale_returns", False)), True),
    "holdout_boundary_purge": (lambda c: bool(_section(c, "validation").get("holdout_boundary_purge", False)), True),   # ADR 0045
    "kalman": (_kalman, "kalman_mm"),
    "metric_digits": (lambda c: _section(c, "validation").get("metric_digits", 4), None),     # A11 : mesures arrondies à 4 décimales
}
# Le critère d'une valeur exacte (IC, R2_oos) n'est pas un écart : c'est sa règle d'aujourd'hui.
_NOT_LEGACY = {"criterion": {"IC", "R2_oos"}, "kalman": {None, "kalman_mm", "kalman_em"}}


def signature(config: dict) -> dict[str, object]:
    """Valeur de chaque règle de méthode pour cette configuration enregistrée."""
    return {key: read(config if isinstance(config, dict) else {}) for key, (read, _current) in RULES.items()}


def tags(config: dict) -> list[str]:
    """Clés des règles où ce run s'écarte de la méthode d'un run neuf (ordre de `RULES`)."""
    out = []
    for key, value in signature(config).items():
        current = RULES[key][1]
        if value != current and value not in _NOT_LEGACY.get(key, set()):
            out.append(key)
    return out


def mismatched(configs: Iterable[dict]) -> list[str]:
    """Clés des règles sur lesquelles au moins deux des runs donnés divergent (ordre de `RULES`)."""
    sigs = [signature(c) for c in configs]
    if len(sigs) < 2:
        return []
    return [key for key in RULES if len({repr(s[key]) for s in sigs}) > 1]
