"""Longueur minimale de chaque étude : une seule table, et un seul message quand la série est trop courte (CO40).

Une étude refusée pour cette raison dit toujours trois choses : ce qui manque, combien d'observations il faut, combien il y en a. `MINIMUM`
sert aussi à l'assistant de choix du test (`advisor`), qui annonce la condition avant le calcul. Les études dont le minimum dépend d'un
réglage (segments d'une recherche de ruptures, nombre d'actifs, apprentissage initial d'une prévision) le calculent et passent par `require`.

Module sans dépendance : `exploration` comme `econometrics` l'importent.
"""
from __future__ import annotations

MINIMUM: dict[str, int] = {
    "unit_root": 30, "zivot_andrews": 50, "variance_ratio": 60, "local_whittle": 128, "gph": 100, "autocorrelation": 30, "bds": 100,
    "arma": 40, "arfima": 200, "variance": 200, "garch_m": 250, "har": 120, "regimes": 100, "multivariate": 60, "dcc": 250,
    "seasonality": 60, "nonlinear_dependence": 60, "copulas": 250, "online_breaks": 120, "tail_index": 250,
}


class SeriesTooShort(ValueError):
    """Série trop courte pour l'étude demandée ; `minimum` et `received` sont lisibles par l'appelant."""

    def __init__(self, what: str, minimum: int, received: int, advice: str = "") -> None:
        self.what, self.minimum, self.received = what, int(minimum), int(received)
        super().__init__(f"Série trop courte pour {what} (minimum {self.minimum} observations, reçu {self.received})."
                         + (f" {advice}" if advice else ""))


def require(n: int, minimum: int, what: str, advice: str = "") -> None:
    """Lève `SeriesTooShort` si `n` < `minimum`. `what` : « le test BDS », « un ARFIMA exact »... (complément de « trop courte pour »)."""
    if n < minimum:
        raise SeriesTooShort(what, minimum, n, advice)
