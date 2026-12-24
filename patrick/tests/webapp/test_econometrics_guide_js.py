"""Assistant, adresse partageable et conclusions de la page Économétrie (`static/econometrics_guide.js`), exécutés sous Node."""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from patrick.econometrics.sample_size import MINIMUM
from patrick.webapp.i18n.econometrics import ECONOMETRICS_STRINGS
from patrick.webapp.routes import econometrics as R

TESTS = Path(__file__).resolve().parents[1]
SOURCE = (TESTS.parent / "patrick" / "webapp" / "static" / "econometrics_guide.js").read_text(encoding="utf-8")


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js absent")
def test_state_conclusions_and_assistant():
    done = subprocess.run(["node", str(TESTS / "js" / "econometrics_guide.test.js")], capture_output=True, text=True, encoding="utf-8", timeout=60, check=False)
    assert done.returncode == 0, f"{done.stdout}\n{done.stderr}"


def test_every_question_and_conclusion_has_its_texts_and_its_minimum():
    ids = re.findall(r'\{ id: "(\w+)", tests', SOURCE)
    assert len(ids) == 12
    wanted = [f"eco_q_{i}" for i in ids] + [f"eco_q_{i}_c" for i in ids] + re.findall(r'"(eco_c_\w+[a-z])"', SOURCE)
    wanted += [f"eco_qt_{s}" for s in re.findall(r'(?:study|key): "(\w+)", min', SOURCE)]
    assert [k for k in wanted if k not in ECONOMETRICS_STRINGS] == []
    assert {m for m in re.findall(r'min: "(\w+)"', SOURCE)} <= set(MINIMUM) | {"forecast"}


def test_the_studies_of_the_page_are_those_of_the_server():
    assert set(re.findall(r'^        (\w+): \{ panel', SOURCE, re.MULTILINE)) == set(R.STUDIES) - {"series"}
