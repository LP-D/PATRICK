"""État et historique de la page Exploration (`static/exploration_state.js`) : exécutés sous Node (`tests/js/exploration_state.test.js`)."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

JS_DIR = Path(__file__).resolve().parents[1] / "js"


@pytest.mark.skipif(shutil.which("node") is None, reason="node absent")
def test_the_exploration_state_and_history():
    done = subprocess.run(["node", str(JS_DIR / "exploration_state.test.js")], capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0, done.stderr
