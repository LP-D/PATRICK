"""Documentation centralisée dans `docs/` : aucun lien relatif mort, et chaque document atteignable depuis `docs/index.md`."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from urllib.parse import unquote

import pytest

ROOT = Path(__file__).resolve().parents[3]
DOCS = ROOT / "docs"
_LINK = re.compile(r"\]\(([^)\s]+)\)")
_CODE = re.compile(r"```.*?```|`[^`\n]*`", re.DOTALL)

pytestmark = pytest.mark.skipif(not (DOCS / "index.md").exists(), reason="installation sans le dépôt")


def _markdown() -> list[Path]:
    out = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "*.md"], cwd=ROOT, capture_output=True, check=True)
    return [p for name in out.stdout.decode("utf-8").split("\0") if name and (p := ROOT / name).exists()]


def _targets(path: Path) -> list[tuple[str, Path]]:
    text = _CODE.sub("", path.read_text(encoding="utf-8-sig"))
    links = [u for u in _LINK.findall(text) if not re.match(r"(https?:|mailto:|#|/)", u)]
    return [(u, (path.parent / unquote(u.split("#")[0])).resolve()) for u in links]


def test_no_dead_relative_link():
    dead = [f"{p.relative_to(ROOT).as_posix()} -> {u}" for p in _markdown() for u, target in _targets(p) if not target.exists()]
    assert dead == []


def test_every_document_is_listed_in_an_index():
    """L'index général, ou celui des ADR vers lequel il renvoie (vérifié par `test_adr_index.py`)."""
    listed = {t for index in (DOCS / "index.md", DOCS / "adr" / "README.md") for _, t in _targets(index)}
    missing = [p.relative_to(ROOT).as_posix() for p in _markdown()
               if DOCS in p.parents and p != DOCS / "index.md" and p.resolve() not in listed]
    assert missing == []
