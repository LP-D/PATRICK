"""Scripts des pages Connaissances (`course.js`, `dictionary.js`), exécutés sous Node (`tests/js/course.test.js`)."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js absent")
def test_reading_progress_resume_and_dictionary_search():
    done = subprocess.run(["node", str(TESTS / "js" / "course.test.js")], capture_output=True, text=True, encoding="utf-8", timeout=60, check=False)
    assert done.returncode == 0, f"{done.stdout}\n{done.stderr}"
