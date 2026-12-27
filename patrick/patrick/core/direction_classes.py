"""Ce que « hausse » veut dire pour une classe de rendement (PR3 du 25/12) : une seule définition, sans import lourd.

Classes : 0 forte baisse, 1 baisse, 2 hausse, 3 forte hausse. `models/calibration.py`, `simulate/engine.py`, `tracking/side_hits.py` et
`validation/meta_labeling.py` redéfinissaient chacun le couple (2, 3).
"""
from __future__ import annotations

UP_CLASSES = (2, 3)


def is_up(y_class) -> bool:
    """La classe annoncée ou réalisée est une hausse. La base range les classes en réels (`REAL`) : l'arrondi rend 1,9999 et 2 équivalents."""
    return round(float(y_class)) in UP_CLASSES
