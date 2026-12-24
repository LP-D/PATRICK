"""Suivi d'un run dans le navigateur : flux tenu par le seul onglet visible (RA25), interrogation de secours qui s'espace (RA26), arrêt confirmé
tout de suite puis vérifié (RA27), avancement de /rl annoncé seulement quand il change. `tests/js/run_tracking.test.js`, dans un DOM simulé."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = ROOT / "patrick" / "webapp" / "templates"


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js absent")
def test_run_tracking_under_node():
    done = subprocess.run(["node", str(ROOT / "tests" / "js" / "run_tracking.test.js")], capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0, f"{done.stdout}\n{done.stderr}"


def test_the_rl_status_line_is_not_a_live_region_rewritten_every_two_seconds():
    page = (TEMPLATES / "rl.html").read_text(encoding="utf-8")
    line = next(row for row in page.splitlines() if 'id="rl-status-line"' in row)
    assert "aria-live" not in line and "role=" not in line
    assert '<p id="rl-voice" class="visually-hidden" role="status"></p>' in page


def test_an_evidence_verdict_gives_its_figure_to_a_screen_reader():
    from patrick.webapp.app import templates

    html = str(templates.env.get_template("_evidence_verdict.html").module.verdict("Signal net", "ok", "Sharpe déflaté <0,97>"))
    assert '<span class="visually-hidden"> (Sharpe déflaté &lt;0,97&gt;)</span>' in html
