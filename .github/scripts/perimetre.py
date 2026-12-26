"""Une PR qui ne touche que des documents reçoit une CI courte (EF4 des 70 idées, docs/ops/integration-continue.md).

    python3 .github/scripts/perimetre.py            # écrit `documents=true|false` et `tests=...` dans $GITHUB_OUTPUT

Sur une PR, GitHub extrait la fusion de la branche dans sa cible : `HEAD^1` est la cible. Hors PR (push sur `main`), la réponse est
toujours « non » : `stable` n'avance que sur la suite entière. Au moindre doute aussi. Les tests gardés sont ceux de
`patrick/scripts/tests_concernes.py` : le dépôt (liens, index, ADR) et, pour un cours, les pages Connaissances.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "patrick" / "scripts"))

import tests_concernes  # noqa: E402 -- après l'ajout du dossier au chemin

DOCUMENTS = re.compile(r"^(docs|idees)/|^README\.md$")


def short_ci(changed: list[str], event: str) -> list[str] | None:
    """Fichiers de test de la CI courte, relatifs à la racine ; `None` = CI entière."""
    if event != "pull_request" or not changed or not all(DOCUMENTS.search(c) for c in changed):
        return None
    tests, _why = tests_concernes.select(changed)
    return [t.relative_to(ROOT).as_posix() for t in tests] if tests else None


def main() -> int:
    event = os.environ.get("GITHUB_EVENT_NAME", "")
    changed: list[str] = []
    if event == "pull_request":                               # sans détection de renommage : un fichier déplacé vers docs/ compte aussi comme retiré
        changed = subprocess.run(["git", "-c", "core.quotepath=off", "diff", "--name-only", "--no-renames", "HEAD^1", "HEAD"], cwd=ROOT,
                                 capture_output=True, text=True, encoding="utf-8", check=True).stdout.splitlines()
    tests = short_ci(changed, event)
    print(f"{len(changed)} fichier(s) modifié(s) : " + ("CI entière" if tests is None else f"documents seuls, {len(tests)} fichiers de test"))
    with open(os.environ.get("GITHUB_OUTPUT", os.devnull), "a", encoding="utf-8") as out:
        out.write(f"documents={'false' if tests is None else 'true'}\ntests={' '.join(tests or [])}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
