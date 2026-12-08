"""D48 (200 idées, 2026-12-08) : le coût de calcul d'un run -- temps CPU consommé et mémoire de pointe du processus.

Le temps CPU compte le processus et ses enfants terminés (`children_*` de psutil : renseignés sous Linux et macOS, à zéro sous
Windows, où les processus de joblib/loky ne remontent pas). La mémoire de pointe est le maximum de mémoire résidente du processus
(`peak_wset` sous Windows, `ru_maxrss` ailleurs) : depuis son lancement, pas depuis le début du run -- un serveur qui enchaîne les
runs garde la pointe du plus gourmand, d'où la mention « du processus » à l'écran."""
from __future__ import annotations

import sys

import psutil


def cpu_seconds() -> float:
    """Temps CPU (utilisateur + système) du processus et de ses enfants terminés, en secondes."""
    t = psutil.Process().cpu_times()
    return float(t.user + t.system + getattr(t, "children_user", 0.0) + getattr(t, "children_system", 0.0))


def peak_rss_mb() -> float | None:
    """Mémoire résidente de pointe du processus, en Mo ; `None` si le système ne la donne pas."""
    info = psutil.Process().memory_info()
    peak = getattr(info, "peak_wset", None)                       # Windows : octets
    if peak is not None:
        return round(peak / 2**20, 1)
    try:
        import resource
    except ImportError:
        return None
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(rss / 2**20 if sys.platform == "darwin" else rss / 2**10, 1)   # macOS : octets ; Linux : kio
