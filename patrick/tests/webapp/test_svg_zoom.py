"""Tous les graphiques se zooment (ADR 0052) : calculs de `static/svg_zoom.js` sous Node, et aucun graphique qui coupe son zoom."""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parents[1]
WEBAPP = TESTS.parent / "patrick" / "webapp"


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js absent")
def test_zoom_maths():
    done = subprocess.run(["node", str(TESTS / "js" / "svg_zoom.test.js")], capture_output=True, text=True, encoding="utf-8", timeout=60, check=False)
    assert done.returncode == 0, f"{done.stdout}\n{done.stderr}"


def test_no_chart_turns_its_zoom_off():
    off = [p.name for p in (WEBAPP / "static").glob("*.js") if re.search(r"zoomable:\s*false|\bzoom:\s*false", p.read_text(encoding="utf-8"))]
    assert off == []


def test_server_drawn_charts_are_known_to_the_zoom():
    """Un grand SVG `role="img"` rendu par le serveur doit figurer dans la liste `CHARTS`, sinon il reste figé."""
    known = re.search(r'var CHARTS = "([^"]+)"', (WEBAPP / "static" / "svg_zoom.js").read_text(encoding="utf-8")).group(1)
    sources = [*(WEBAPP / "templates").rglob("*.html"), *WEBAPP.glob("*.py")]
    missing = set()
    for path in sources:
        for cls in re.findall(r'<svg class="([\w-]+)"[^>]*role="img"', path.read_text(encoding="utf-8")):
            if f".{cls}" not in known and "spark" not in cls:
                missing.add(f"{path.name} : {cls}")
    assert missing == set()
