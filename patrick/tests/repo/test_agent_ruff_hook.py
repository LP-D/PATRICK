"""Hook Ruff des agents (`scripts/agent_ruff_hook.py`) : muet sur un fichier propre, code 2 sur une violation, jamais bloquant sinon."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "agent_ruff_hook.py"


def _run(hook: Path, stdin: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(hook)], input=stdin, capture_output=True, text=True, encoding="utf-8", check=False)


def _event(path: Path) -> str:
    return json.dumps({"tool_name": "Edit", "tool_input": {"file_path": str(path)}})


@pytest.fixture
def hook(tmp_path):
    """Copie du script dans un dépôt factice : les fichiers d'essai ne sont jamais écrits dans le vrai."""
    target = tmp_path / "repo" / "patrick" / "scripts" / SCRIPT.name
    target.parent.mkdir(parents=True)
    shutil.copy(SCRIPT, target)
    return target


@pytest.mark.skipif(shutil.which("ruff") is None, reason="ruff absent du PATH")
@pytest.mark.parametrize(("source", "code"), [
    ("x = 1\n", 0),
    ("import os\n", 0),              # import pas encore utilisé : laissé à `ruff check .`
    ("print(inconnu)\n", 2),
])
def test_only_real_violations_are_reported(hook, source, code):
    edited = hook.parents[1] / "module.py"
    edited.write_text(source, encoding="utf-8")
    out = _run(hook, _event(edited))
    assert out.returncode == code, out.stderr
    assert ("F821" in out.stderr) == (code == 2)


def test_never_blocks_on_other_files_or_bad_input(hook, tmp_path):
    outside = tmp_path / "ailleurs.py"
    outside.write_text("print(inconnu)\n", encoding="utf-8")
    note = hook.parents[1] / "note.md"
    note.write_text("print(inconnu)\n", encoding="utf-8")
    for stdin in (_event(outside), _event(note), _event(hook.parents[1] / "absent.py"), "", "[]", "{}"):
        assert _run(hook, stdin).returncode == 0, stdin
