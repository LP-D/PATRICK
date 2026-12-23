"""Ticket d'ordre : comportement de `static/simulate.js` (ordre des réponses, annulations, envoi), exécuté sous Node (`tests/js/simulate.test.js`)."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js absent")
def test_the_ticket_only_trusts_the_answer_to_the_current_input():
    done = subprocess.run(["node", str(TESTS / "js" / "simulate.test.js")], capture_output=True, text=True, encoding="utf-8", timeout=60, check=False)
    assert done.returncode == 0, f"{done.stdout}\n{done.stderr}"
