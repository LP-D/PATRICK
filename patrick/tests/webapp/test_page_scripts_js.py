"""Scripts de page sans test jusqu'ici (EF9 des 70 idées) : économétrie, historique, outils de tableau. Le vrai script tourne sous Node dans un
DOM minimal (`tests/js/dom.js`) ; pour l'économétrie, sur la page rendue par le serveur, donc avec ses vrais identifiants."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

JS_DIR = Path(__file__).resolve().parents[1] / "js"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js absent")


def _run(script: str, *args: str) -> None:
    done = subprocess.run(["node", str(JS_DIR / script), *args], capture_output=True, text=True, encoding="utf-8", timeout=60, check=False)
    assert done.returncode == 0 and done.stdout.strip() == "ok", f"{done.stdout}\n{done.stderr}"


def test_table_tools_sort_filter_and_export():
    _run("table_tools.test.js")


def test_runs_panel_dialogs_searches_columns_and_comparison():
    _run("runs_panel.test.js")


def test_econometrics_page_script(tmp_path):
    from patrick.webapp.app import app

    response = TestClient(app).get("/econometrie")
    assert response.status_code == 200
    html = tmp_path / "econometrie.html"
    html.write_text(response.text, encoding="utf-8")
    _run("econometrics.test.js", str(html))


def test_risk_page_pure_functions():
    _run("risque.test.js")


def test_trade_dialog_script(tmp_path):
    from patrick.webapp.app import templates

    source = """{% from "_wealth_trade.html" import trade_buttons, trade_dialog %}<html><body>
      {{ trade_buttons({'symbol': 'MC.PA'}, [{'id': 'a1', 'name': 'PEA', 'quantity': 3.123456789, 'price': 700}], t) }}
      {{ trade_buttons({'symbol': 'FR0000000001', 'is_bond': True}, [{'id': 'a1', 'name': 'CTO', 'quantity': 2000, 'price': 0.9}], t) }}
      {{ trade_dialog(t) }}</body></html>"""
    html = tmp_path / "ordre.html"
    html.write_text(templates.env.from_string(source).render(t=lambda key, **_: key), encoding="utf-8")
    _run("wealth_trade.test.js", str(html))
