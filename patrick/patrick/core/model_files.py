"""Où est le fichier de modèle d'un essai (`trial.artifact_path`) : la seule fonction qui le sait.

Un run lancé depuis `patrick/` enregistre un chemin relatif (`runs/...`), à dessein (ADR 0049 : la base passe d'un PC à l'autre). Ouvert tel
quel, il dépendait du dossier de lancement : sur la base réelle du 26/12/2026, 3 949 des 5 601 champions ne se retrouvaient que depuis le bon
dossier, et une passe lancée d'ailleurs les sautait sans rien dire. La base n'est jamais réécrite : seule la lecture cherche.
"""
from __future__ import annotations

import os
from pathlib import Path

from patrick.core import paths

ARTIFACT_BASE_ENV = "PATRICK_ARTIFACT_BASE"


def artifact_roots() -> list[Path]:
    """Dossiers où chercher un chemin relatif. Le dossier de lancement garde sa priorité (l'ancien comportement), puis viennent le dossier du
    code, le dossier maison et la racine de données."""
    roots = []
    env = os.environ.get(ARTIFACT_BASE_ENV)
    if env:
        roots.append(Path(env))
    here = Path(__file__).resolve()
    roots += [Path.cwd(), here.parents[2], here.parents[3] / "patrick", paths.home_dir()]
    try:
        roots += [paths.data_root(), paths.models_dir()]
    except paths.DataRootUnavailable:               # disque de données absent : le modèle « n'est pas sur ce PC »
        pass
    return list(dict.fromkeys(roots))


def find_file(path: str | None, roots: list[Path] | None = None) -> Path | None:
    """`path` sur ce PC (modèle ou fiche voisine), ou None. `roots` : `artifact_roots()`, à calculer une fois pour toute une liste."""
    if not path:
        return None
    rel = Path(path.replace("\\", "/"))
    if rel.is_absolute():
        return rel if rel.is_file() else None
    return next((root / rel for root in (artifact_roots() if roots is None else roots) if (root / rel).is_file()), None)


def require_model(artifact_path: str) -> str:
    """Le fichier à charger. Un chemin absolu est rendu tel quel (son chargement dit s'il manque) ; un chemin relatif introuvable lève
    `FileNotFoundError` avec les dossiers fouillés."""
    if Path(artifact_path).is_absolute():
        return artifact_path
    roots = artifact_roots()
    found = find_file(artifact_path, roots)
    if found is None:
        raise FileNotFoundError(f"Modèle introuvable sur ce PC : {artifact_path} (cherché dans {', '.join(map(str, roots))})")
    return str(found)
