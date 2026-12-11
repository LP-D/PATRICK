"""C49 / D38 (200 idées) : chaque terme du glossaire est rattaché à au moins un appel de note de l'interface. Un terme que rien ne
pointe vieillit sans relecture : on le rattache ou on le retire (les 33 orphelins du 2026-12-04 : 31 rattachés, 2 retirés)."""
from __future__ import annotations

import pathlib
import re

from patrick.config import defaults as D
from patrick.webapp.glossary.core import GLOSSARY

ROOT = pathlib.Path(__file__).resolve().parents[2] / "patrick" / "webapp"


def _sources() -> str:
    files = [f for f in ROOT.rglob("*") if f.suffix in (".html", ".js", ".py") and "glossary" not in f.parts and "i18n" not in f.parts]
    return "\n".join(f.read_text(encoding="utf-8", errors="ignore") for f in files)


def _dynamic(term: str) -> bool:
    """Termes rattachés par une boucle (`info('dl_' ~ f.key)`, une icône par algorithme ou par classe d'actifs : `config/asset_classes.py`,
    `info(flag)` des variables sur option du formulaire de lancement)."""
    return term.startswith(("dl_", "asset_")) or term in (*D.ALL_ML_ALGOS, *D.LINEAR_ALGOS, *D.ALL_DL_ALGOS, *D.RL_ALGOS,
                                                          *D.OPTIONAL_FEATURE_FLAGS)


def test_every_glossary_term_is_pointed_at_by_the_interface():
    blob = _sources()
    orphans = [k for k in GLOSSARY if not _dynamic(k) and not re.search(r"[\"'\s\[(]" + re.escape(k) + r"[\"'\s\])]", blob)]
    assert orphans == []
