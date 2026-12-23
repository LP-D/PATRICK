"""Small numeric helpers shared across the package."""
from __future__ import annotations

import math
from collections.abc import Iterable

# A44 (200 idées, 2026-12-11) : erreurs qu'un ajustement numérique (arch, statsmodels, hmmlearn, scipy) lève sur une série dégénérée
# (trop courte, constante, mal conditionnée). Une variable ou un modèle qui échoue ainsi devient manquant ; une autre erreur (TypeError,
# AttributeError, KeyError...) est un défaut du code, qui doit se voir au lieu de vider une variable de tous les runs sans bruit.
# `numpy.linalg.LinAlgError` et les erreurs de statsmodels (MissingDataError...) dérivent de ValueError ; RuntimeError couvre les
# optimiseurs de scipy qui ne convergent pas.
NUMERICAL_ERRORS: tuple[type[BaseException], ...] = (ValueError, ArithmeticError, RuntimeError)


def is_nan(value) -> bool:
    """True only for a floating-point NaN (Python or numpy float). False for
    None, integers, strings -- exactly the semantics of the `v != v` idiom it
    replaces (ruff PLR0124), without comparing a value with itself."""
    try:
        return math.isnan(value)
    except TypeError:
        return False


def finite_or_none(value) -> float | None:
    """`float(value)`, ou None si la valeur n'est pas un nombre fini (texte, None, NaN, infini)."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def median_or_none(values: Iterable[float | None]) -> float | None:
    """Médiane des valeurs présentes (les None sont ignorés), None s'il n'y en a aucune."""
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    mid = len(vals) // 2
    return vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2
