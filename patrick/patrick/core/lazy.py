"""Import à la demande (A48 des 200 idées, 2026-12-09) : un module lourd n'est chargé qu'au premier attribut lu.

Mesure du démarrage de l'application web (`python -X importtime -c "import patrick.webapp.app"`, 2026-12-09) : ~6,6 s, dont scipy
~1,2 s, yfinance ~0,6 s, statsmodels ~0,3 s, sklearn ~0,3 s, chargés à l'import par des modules dont l'application ne se sert qu'à la
demande (téléchargement Yahoo, études économétriques, test de Diebold-Mariano). `lazy_module("yfinance")` remplace `import yfinance`
là où le module n'est lu que dans des fonctions : même nom, mêmes attributs, chargement au premier usage. Les tests qui remplacent un
attribut (`monkeypatch.setattr(source.yf, "download", faux)`) gardent leur forme : l'attribut posé sur le mandataire est lu avant le
module réel.
"""
from __future__ import annotations

import importlib
import threading
from types import ModuleType
from typing import Any


class LazyModule:
    """Mandataire d'un module : `importlib.import_module(name)` au premier attribut lu (une fois, protégé par un verrou)."""

    def __init__(self, name: str):
        object.__setattr__(self, "_lazy_name", name)
        object.__setattr__(self, "_lazy_module", None)
        object.__setattr__(self, "_lazy_lock", threading.Lock())

    def _load(self) -> ModuleType:
        module = object.__getattribute__(self, "_lazy_module")
        if module is None:
            with object.__getattribute__(self, "_lazy_lock"):
                module = object.__getattribute__(self, "_lazy_module")
                if module is None:
                    module = importlib.import_module(object.__getattribute__(self, "_lazy_name"))
                    object.__setattr__(self, "_lazy_module", module)
        return module

    def __getattr__(self, attr: str) -> Any:
        return getattr(self._load(), attr)

    def __repr__(self) -> str:
        name = object.__getattribute__(self, "_lazy_name")
        state = "chargé" if object.__getattribute__(self, "_lazy_module") is not None else "pas encore chargé"
        return f"<module {name!r} à la demande, {state}>"


def lazy_module(name: str) -> Any:
    """Le module `name`, chargé au premier attribut lu (typé `Any` : les vérificateurs de types lisent le vrai module à l'usage)."""
    return LazyModule(name)


def is_loaded(proxy: Any) -> bool:
    return isinstance(proxy, LazyModule) and object.__getattribute__(proxy, "_lazy_module") is not None
