"""Résultat partiel d'un run RL interrompu (CO36). Avant, un run arrêté ne laissait rien : ses plis déjà jugés étaient perdus.

Après chaque pli, le run écrit ce qu'il a mesuré jusque-là dans `rl_partial_<job>.json` (dossier de sortie), effacé quand le résultat complet
existe. Ces chiffres portent sur une période plus courte et n'ont ni test ni verdict : tout écran qui les montre dit combien de plis manquent.
Les avoir vus compte comme un essai dans le Sharpe déflaté des runs suivants (`rl.run.count_prior_rl_runs`), même après suppression."""
from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[2]


def file_name(job_id: str | None) -> str:
    return f"rl_partial_{job_id or 'local'}.json"


def save(out_dir: str, job_id: str | None, payload: dict) -> None:
    """Écriture atomique : un arrêt en plein milieu laisse le fichier du pli précédent, jamais un fichier coupé."""
    path = os.path.join(out_dir, file_name(job_id))
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({**payload, "partial": True}, fh, ensure_ascii=False, allow_nan=False)
    os.replace(tmp, path)


def find(config: dict, job_id: str) -> Path | None:
    output = config.get("output") if isinstance(config, dict) else None
    out_dir = output.get("dir") if isinstance(output, dict) else None
    if not isinstance(out_dir, str) or not out_dir:
        return None
    for folder in (Path(out_dir), APP_ROOT / out_dir):
        path = folder / file_name(job_id)
        if path.is_file():
            return path
    return None


def load(config: dict, job_id: str) -> dict | None:
    path = find(config, job_id)
    if path is None:
        return None
    try:
        out = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return out if isinstance(out, dict) and out.get("strategy") else None


def discard(out_dir: str, job_id: str | None) -> None:
    with contextlib.suppress(FileNotFoundError):
        os.remove(os.path.join(out_dir, file_name(job_id)))
