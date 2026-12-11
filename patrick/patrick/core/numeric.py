"""Small numeric helpers shared across the package."""
from __future__ import annotations

import math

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
