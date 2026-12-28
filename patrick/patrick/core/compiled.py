"""Boucles de calcul compilées avec numba, au premier appel.

`@compiled.loop` au-dessus d'une boucle sur des nombres et des tableaux numpy : le premier appel la compile (~1 s, puis gardée sur le disque à
côté du module), les suivants vont à la vitesse du C. numba n'est importé qu'à ce moment-là : l'importer prend ~0,5 s, trop pour le faire à
chaque démarrage de l'application. Quoi compiler, et ce qui a été laissé en Python : `docs/audits/boucles-compilees-2026-12-28.md`.

Si numba manque ou ne sait pas compiler (dossier de cache interdit, version incompatible), la même fonction tourne en Python : même résultat,
plus lentement. `available()` permet à un appelant de garder plutôt son calcul numpy, quand la boucle en Python serait bien trop lente.

Une boucle compilée ne lève pas d'erreur elle-même (elle rend un drapeau) et n'en appelle pas une autre. Les constantes de module y sont figées à la
compilation : une valeur qu'un appelant ou un test peut changer se passe en argument. Aucune option `fastmath` : les
opérations restent dans l'ordre écrit, donc une boucle sans exponentielle ni logarithme rend les mêmes valeurs au bit près.
"""
from __future__ import annotations

import functools
import logging
from collections.abc import Callable
from typing import Any

logger = logging.getLogger("patrick.compiled")


class Loop:
    """Une fonction compilée au premier appel ; l'original reste lisible dans `__wrapped__`."""

    def __init__(self, function: Callable):
        functools.update_wrapper(self, function)
        self._python = function
        self._kernel: Callable | None = None

    def __call__(self, *args: Any) -> Any:
        if self._kernel is not None:
            return self._kernel(*args)
        kernel = _compile(self._python)
        try:
            result = kernel(*args)
        except Exception as e:
            if kernel is self._python:
                raise
            logger.warning("Boucle %s non compilée, calcul en Python : %s", self.__qualname__, str(e)[:300])
            kernel = self._python
            result = kernel(*args)
        self._kernel = kernel
        return result


def loop(function: Callable) -> Loop:
    return Loop(function)


@functools.lru_cache(maxsize=1)
def available() -> bool:
    """numba s'importe-t-il ici ?"""
    try:
        import numba  # noqa: F401
    except Exception as e:  # noqa: BLE001 -- absent, ou incompatible avec le numpy installé
        logger.warning("numba indisponible, calculs d'origine : %s", e)
        return False
    return True


def _compile(function: Callable) -> Callable:
    if not available():
        return function
    import numba

    try:
        # error_model numpy : une division par zéro donne inf ou nan, comme dans numpy, au lieu d'une erreur
        return numba.njit(cache=True, error_model="numpy")(function)
    except Exception as e:  # noqa: BLE001 -- aucun dossier où garder le code compilé
        logger.warning("Boucle %s non compilée, calcul en Python : %s", function.__qualname__, e)
        return function
