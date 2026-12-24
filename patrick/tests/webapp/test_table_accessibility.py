"""Garde-fou des tableaux (idées CO19 et CO20) : chaque en-tête dit s'il nomme une colonne ou une ligne (`scope`), et chaque tableau a un
titre que lit un lecteur d'écran (`aria-label`, `<caption>`, ou `title=` pour la macro `data_table`)."""
from __future__ import annotations

import re
from fnmatch import fnmatch
from pathlib import Path

import pytest

_TEMPLATES = Path(__file__).parents[2] / "patrick" / "webapp" / "templates"

# Gabarits modifiés par d'autres branches le 2026-12-23 : à retirer d'ici une fois ces branches fusionnées et les tableaux complétés.
_TEMPORARY = ("simulate.html", "_health_checks.html", "data_quality.html", "donnees.html", "_night_*.html", "_run_evidence.html")

_ALL = sorted(p for p in _TEMPLATES.rglob("*.html"))
_CHECKED = [p for p in _ALL if not any(fnmatch(p.name, pattern) for pattern in _TEMPORARY)]


def _source(path: Path) -> str:
    return re.sub(r"\{#.*?#\}", "", path.read_text(encoding="utf-8"), flags=re.DOTALL)


def _markup(path: Path) -> str:
    """Le gabarit sans ses blocs `{% ... %}` : un `>` de comparaison y couperait les balises."""
    return re.sub(r"\{%.*?%\}", "", _source(path), flags=re.DOTALL)


def _calls(source: str, name: str) -> list[str]:
    """Le texte entre parenthèses de chaque appel `{{ name(...) }}`, parenthèses imbriquées comprises."""
    found = []
    for match in re.finditer(r"\{\{-?\s*" + name + r"\(", source):
        depth, end = 1, match.end()
        while depth and end < len(source):
            depth += {"(": 1, ")": -1}.get(source[end], 0)
            end += 1
        found.append(source[match.end():end - 1])
    return found


@pytest.mark.parametrize("path", _CHECKED, ids=lambda p: p.name)
def test_every_header_cell_has_a_scope(path):
    missing = [tag for tag in re.findall(r"<th\b[^>]*>", _markup(path)) if "scope=" not in tag]
    assert not missing, f"{path.name} : en-têtes sans scope : {missing[:3]}"


@pytest.mark.parametrize("path", _CHECKED, ids=lambda p: p.name)
def test_every_table_has_a_readable_title(path):
    unnamed = [tag + after[:40] for tag, after in re.findall(r"(<table\b[^>]*>)(.{0,60})", _markup(path), flags=re.DOTALL)
               if not re.search(r"aria-label(ledby)?=", tag) and not after.lstrip().startswith("<caption")]
    assert not unnamed, f"{path.name} : tableaux sans titre : {unnamed}"
    if path.name != "_components.html":
        calls = [call for call in _calls(_source(path), "data_table") if not re.search(r"\btitle=", call)]
        assert not calls, f"{path.name} : data_table sans title= : {[c[:60] for c in calls]}"


def test_temporary_exceptions_still_exist():
    """Une exception dont le fichier a disparu ne protège plus rien : elle doit être retirée."""
    for pattern in _TEMPORARY:
        if "*" not in pattern:
            assert any(p.name == pattern for p in _ALL), pattern


@pytest.mark.parametrize("script", ["feature_drift.js", "market_state.js", "wealth.js", "risque.js", "strategies.js"])
def test_tables_built_by_scripts_follow_the_same_rule(script):
    source = (_TEMPLATES.parent / "static" / script).read_text(encoding="utf-8")
    assert "scope" in source and "aria-label" in source
