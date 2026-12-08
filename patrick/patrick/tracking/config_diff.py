"""D11 (200 idées, 2026-12-08) : ce qui diffère entre les configurations de runs comparés, clé par clé, en YAML.

`differences(configs)` aplatit chaque configuration en chemins pointés (`validation.n_wf_folds`) et garde ceux dont la valeur n'est pas
la même partout (une clé absente d'un run compte comme une différence, affichée « — ») ; `unified(a, b)` donne le diff unifié des deux
YAML complets, pour deux runs."""
from __future__ import annotations

import difflib

import yaml

MISSING = object()


def _flatten(obj, prefix: str = "") -> dict[str, object]:
    if isinstance(obj, dict) and obj:
        out: dict[str, object] = {}
        for k in sorted(obj, key=str):
            out.update(_flatten(obj[k], f"{prefix}.{k}" if prefix else str(k)))
        return out
    return {prefix: obj}


def _scalar(value) -> str:
    if value is MISSING:
        return "—"
    return yaml.safe_dump(value, default_flow_style=True, allow_unicode=True, sort_keys=True, width=10_000).strip().removesuffix("...").strip()


def differences(configs: list[dict]) -> list[dict]:
    """`[{"path", "cells": [YAML d'une ligne, un par run]}]`, dans l'ordre des chemins ; vide si tout est identique ou moins de 2 runs."""
    if len(configs) < 2:
        return []
    flat = [_flatten(c or {}) for c in configs]
    paths = sorted(set().union(*flat))
    out = []
    for path in paths:
        vals = [f.get(path, MISSING) for f in flat]
        if any(v is MISSING for v in vals) or any(v != vals[0] for v in vals[1:]):
            out.append({"path": path, "cells": [_scalar(v) for v in vals]})
    return out


def unified(a: dict, b: dict, name_a: str = "a", name_b: str = "b") -> str:
    """Diff unifié des deux configurations en YAML (clés triées) ; chaîne vide si elles sont identiques."""
    ya = yaml.safe_dump(a or {}, allow_unicode=True, sort_keys=True).splitlines()
    yb = yaml.safe_dump(b or {}, allow_unicode=True, sort_keys=True).splitlines()
    return "\n".join(difflib.unified_diff(ya, yb, fromfile=name_a, tofile=name_b, lineterm="", n=2))
