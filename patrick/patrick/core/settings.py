"""Réglages globaux de la machine (pas d'un run) : `~/.patrick/settings.json`
(`PATRICK_SETTINGS_PATH` pour l'isoler). Relu à CHAQUE appel : un worker déjà
lancé prend en compte un changement fait depuis l'interface sans redémarrage.

Volontairement hors `RunConfig` : ces réglages ne changent pas le résultat d'un
run (optimisations exactes), donc ni le `config_hash` ni l'identité des runs.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

KEY_PARAMETRIC_JOBS = "parametric_jobs"
KEY_SCAN_JOBS = "scan_jobs"
# Ce PC fait-il le cycle du pilote automatique des fonds ? Un seul PC doit piloter un fonds : deux PC qui font chacun le cycle des mêmes
# fonds (avec leurs propres champions) se défont mutuellement à chaque fusion (incident de décembre 2026, ADR 0048). Absent = oui.
KEY_FUND_PILOT = "fund_pilot"


def settings_path() -> Path:
    return Path(os.environ.get("PATRICK_SETTINGS_PATH") or Path.home() / ".patrick" / "settings.json")


def load() -> dict:
    try:
        data = json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def fund_pilot() -> bool:
    """Vrai si ce PC fait le cycle des fonds (réglage absent : oui). Un PC qui ne pilote pas reçoit les fonds de l'autre sans les rejouer."""
    return load().get(KEY_FUND_PILOT, True) is not False


def save(updates: dict) -> dict:
    """Fusionne `updates` dans le fichier (écriture atomique). Une valeur `None` SUPPRIME la clé."""
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {k: v for k, v in {**load(), **updates}.items() if v is not None}
    fd, tmp = tempfile.mkstemp(prefix=".settings.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1, sort_keys=True)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return data


# A4 (200 idées, 2026-12-09) : sans réglage explicite, le pool paramétrique prend 2 workers (−14 % de durée mesurés au Sprint 2,
# résultat identique, pic de mémoire 525 → 1 002 Mo) -- seulement si la mémoire libre le permet (`resource_budget.default_jobs`).
DEFAULT_PARAMETRIC_JOBS = 2


def parametric_jobs_explicit() -> bool:
    """Vrai si l'utilisateur a réglé le nombre de workers du pool paramétrique (page « Lancer »)."""
    return KEY_PARAMETRIC_JOBS in load()


def get_parametric_jobs() -> int:
    """Nombre de workers du pool paramétrique : le réglage de l'interface, sinon `DEFAULT_PARAMETRIC_JOBS` ; 1 si le fichier est illisible."""
    data = load()
    if KEY_PARAMETRIC_JOBS not in data:
        return DEFAULT_PARAMETRIC_JOBS
    try:
        return max(1, int(data[KEY_PARAMETRIC_JOBS]))
    except (TypeError, ValueError):
        return 1


def get_scan_jobs() -> int:
    """Workers de calcul des modèles (sélection SHAP + fits du scan) réglés depuis l'interface (1 = séquentiel)."""
    try:
        return max(1, int(load().get(KEY_SCAN_JOBS, 1)))
    except (TypeError, ValueError):
        return 1
