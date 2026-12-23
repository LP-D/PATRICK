"""Évolution empilée du patrimoine : fonctions pures de `static/wealth_charts.js`, exécutées sous Node (`tests/js/wealth_charts.test.js`)."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js absent")
def test_the_stacked_history_is_drawn_from_the_values():
    done = subprocess.run(["node", str(TESTS / "js" / "wealth_charts.test.js")], capture_output=True, text=True, encoding="utf-8", timeout=60, check=False)
    assert done.returncode == 0, f"{done.stdout}\n{done.stderr}"
