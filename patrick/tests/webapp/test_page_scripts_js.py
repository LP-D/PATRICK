"""Scripts de page (EF9 des 70 idées, IV23 à IV25) : le vrai script tourne sous Node dans un DOM minimal (`tests/js/dom.js`), le plus souvent
sur la page rendue par le serveur, donc avec ses vrais identifiants."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from patrick import webapp

JS_DIR = Path(__file__).resolve().parents[1] / "js"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js absent")


def _run(script: str, *args: str) -> None:
    done = subprocess.run(["node", str(JS_DIR / script), *args], capture_output=True, text=True, encoding="utf-8", timeout=60, check=False)
    assert done.returncode == 0 and done.stdout.strip() == "ok", f"{done.stdout}\n{done.stderr}"


def test_table_tools_sort_filter_and_export():
    _run("table_tools.test.js")


def test_runs_panel_dialogs_searches_columns_and_comparison():
    _run("runs_panel.test.js")


def _pages(tmp_path, *urls: str) -> list[str]:
    """Les pages rendues par le serveur, enregistrées pour Node : le script y trouve ses vrais identifiants."""
    from patrick.webapp.app import app

    files = []
    for number, url in enumerate(urls):
        response = TestClient(app).get(url)
        assert response.status_code == 200, url
        files.append(tmp_path / f"page{number}.html")
        files[-1].write_text(response.text, encoding="utf-8")
    return [str(f) for f in files]


@pytest.mark.parametrize("script", ["run_notify", "predictions_pop"])
def test_scripts_of_every_page(script):
    _run(f"{script}.test.js")


@pytest.mark.parametrize(("script", "urls"), [
    ("shell", ["/reglages"]), ("reglages", ["/reglages"]), ("journal_carnet", ["/journal", "/carnet"]),
    ("donnees_modeles", ["/donnees", "/modeles", "/modeles/fiche?target=AAPL&horizon=5"]), ("econometrics", ["/econometrie"])])
def test_scripts_in_their_rendered_pages(tmp_path, script, urls):
    _run(f"{script}.test.js", *_pages(tmp_path, *urls))


def test_every_script_and_template_is_used():
    """Une page retirée part avec son script : `vocabulary.html` et `vocabulary.js` sont restés orphelins six jours."""
    package = Path(webapp.__file__).parent
    sources = {p: p.read_text(encoding="utf-8") for p in package.rglob("*") if p.suffix in (".py", ".js", ".html")}
    families = {"ml.html", "dl.html"}                                         # nommés par famille : `f"{family}.html"`
    unused = [p.name for p in (*package.glob("templates/*.html"), *package.glob("static/*.js"))
              if p.name not in families and not any(p.name in text for q, text in sources.items() if q != p)]
    assert not unused


def test_since_last_visit_dates():
    _run("since_visit.test.js")


def test_launch_levels_send_the_same_settings():
    _run("launch_levels.test.js")
