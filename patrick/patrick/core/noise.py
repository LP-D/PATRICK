"""Avertissements de bibliothèques sans action possible, tus dans les processus de l'application (serveur, worker, prédictions du jour).

Constat du 01/12/2026 : `serve-stable.log.err` pesait 633 Mo en un jour et demi, dont 577 000 lignes pour un seul avertissement de joblib
(« Setting the shape on a NumPy array has been deprecated », émis à chaque chargement d'un modèle avec NumPy 2.4), 4 200 pour `arch`
(« y is poorly scaled ») et autant de lignes de statsmodels / hmmlearn de la même famille. Ces lignes noyaient les vraies erreurs du journal
technique (base verrouillée, index du magasin refusé, modèles introuvables).

Ce qui reste visible : tout le reste, et l'avertissement de scikit-learn sur un modèle enregistré par une autre version (`InconsistentVersionWarning`)
une seule fois par classe de modèle -- il signale un vrai écart d'environnement entre PC.

`install()` règle aussi `PYTHONWARNINGS` : les processus enfants (workers loky de joblib, worker d'entraînement lancé par le serveur) en héritent.
"""
from __future__ import annotations

import os
import warnings

# (action, début du message, catégorie) : la forme de `-W` / `PYTHONWARNINGS` (le message est comparé au DÉBUT du texte, sans casse).
_RULES: tuple[tuple[str, str, str], ...] = (
    ("ignore", "Setting the shape on a NumPy array has been deprecated", "DeprecationWarning"),
    ("ignore", "y is poorly scaled", "Warning"),
)
_REGEX_RULES: tuple[tuple[str, str], ...] = (
    ("ignore", r"Setting the shape on a NumPy array has been deprecated"),
    ("ignore", r"y is poorly scaled"),
)
_installed = False


def _env_rules() -> list[str]:
    return [f"{action}:{message}:{category}" for action, message, category in _RULES]


def install() -> None:
    """Pose les filtres une fois par processus (sans effet au second appel)."""
    global _installed
    if _installed:
        return
    _installed = True
    for action, pattern in _REGEX_RULES:
        warnings.filterwarnings(action, message=pattern)
    try:
        from sklearn.exceptions import InconsistentVersionWarning
    except ImportError:              # scikit-learn absent (lanceur de bureau) ou trop ancien : rien à régler
        pass
    else:
        warnings.filterwarnings("once", category=InconsistentVersionWarning)
    current = [r for r in os.environ.get("PYTHONWARNINGS", "").split(",") if r]
    os.environ["PYTHONWARNINGS"] = ",".join(current + [r for r in _env_rules() if r not in current])
