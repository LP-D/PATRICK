"""CI (docs/ops/integration-continue.md) : quand elle part, quand elle s'annule, ce que lance chaque tranche de la suite lente, et ce qui laisse avancer `stable`."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = yaml.safe_load((ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8"))
JOBS = WORKFLOW["jobs"]


def _script(name: str):
    spec = importlib.util.spec_from_file_location(f"ci_{name}", ROOT / ".github" / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


slices, perimetre = _script("slow_slices"), _script("perimetre")


def test_one_run_per_push_and_only_a_pull_request_is_ever_cancelled():
    assert WORKFLOW[True] == {"push": {"branches": ["main"]}, "pull_request": None}          # YAML 1.1 lit `on` comme True
    concurrency = WORKFLOW["concurrency"]
    assert concurrency["cancel-in-progress"] == "${{ github.event_name == 'pull_request' }}"
    assert concurrency["group"].endswith("github.event.pull_request.number || github.run_id }}")     # `main` : un groupe par passage


def test_stable_only_moves_on_the_whole_suite():
    promote = JOBS["promote"]
    assert set(promote["needs"]) == {"perimetre", "fast-suite", "slow-suite"}
    for wanted in ("github.ref == 'refs/heads/main'", "needs.fast-suite.result == 'success'", "needs.slow-suite.result == 'success'",
                   "needs.perimetre.outputs.documents == 'false'"):
        assert wanted in promote["if"]
    # aucune de ces fonctions : elles lèveraient la règle « une tâche requise sautée ou en échec saute la suivante »
    for name in ("promote", "slow-suite", "slow-slices", "fast-suite"):
        assert not any(f in str(JOBS[name].get("if", "")) for f in ("always()", "cancelled()", "failure()"))
        assert "continue-on-error" not in JOBS[name]
    assert JOBS["slow-suite"]["needs"] == "slow-slices"
    assert set(JOBS["slow-slices"]["strategy"]["matrix"]["tranche"]) == {*slices.NAMES, slices.INVENTORY}


def test_the_slices_keep_the_frozen_numeric_environment_of_the_golden():
    frozen = {"OPENBLAS_CORETYPE": "Haswell", "NPY_ENABLE_CPU_FEATURES": "X86_V3"}
    for name in ("slow-slices", "pr-pinned-golden"):
        assert frozen.items() <= JOBS[name]["env"].items()
        assert any("-c .github/constraints-py311.txt" in step.get("run", "") for step in JOBS[name]["steps"])


def test_the_named_files_exist_once_and_the_rest_takes_everything_else():
    named = [f for files in slices.SLICES.values() for f in files]
    assert len(named) == len(set(named))
    assert [f for f in named if not (ROOT / slices.TESTS / f).is_file()] == []
    rest = slices.arguments("reste")
    assert rest[0] == "patrick/tests/" and {a.removeprefix("--ignore=patrick/tests/") for a in rest[1:]} == set(named)


def _reports() -> dict:
    tests = {"1": {"a::x": "passed"}, "2": {"b::y": "skipped"}, "reste": {"c::z[1]": "passed"}}
    return {**{n: {"exit": 0, "tests": t} for n, t in tests.items()},
            "inventaire": {"exit": 0, "tests": {t: "non terminé" for group in tests.values() for t in group}}}


def test_the_union_must_be_the_inventory_each_test_once():
    assert slices.problems(_reports()) == []

    def broken(change) -> str:
        reports = _reports()
        change(reports)
        return " ; ".join(slices.problems(reports))
    assert "relevé absent : 2" in broken(lambda r: r.pop("2"))
    assert "relevé absent : inventaire" in broken(lambda r: r.pop("inventaire"))
    assert "jamais lancé : b::y" in broken(lambda r: r["2"]["tests"].clear())
    assert "lancé 2 fois : a::x" in broken(lambda r: r["2"]["tests"].update({"a::x": "passed"}))
    assert "absent de l'inventaire : d::w" in broken(lambda r: r["reste"]["tests"].update({"d::w": "passed"}))
    assert "failed : a::x" in broken(lambda r: r["1"]["tests"].update({"a::x": "failed"}))
    assert "non terminé : a::x" in broken(lambda r: r["1"]["tests"].update({"a::x": "non terminé"}))
    assert "code 1" in broken(lambda r: r["1"].update(exit=1))
    assert "inventaire vide" in broken(lambda r: r["inventaire"]["tests"].clear())


def test_the_plugin_records_what_pytest_really_ran(tmp_path):
    (tmp_path / "test_m.py").write_text("import pytest\ndef test_ok(): pass\ndef test_ko(): assert 0\n@pytest.mark.skip\ndef test_skip(): pass\n"
                                        "@pytest.fixture\ndef bad():\n    yield\n    assert 0\ndef test_teardown(bad): pass\n", encoding="utf-8")
    (tmp_path / "test_absent.py").write_text("import pytest\npytest.importorskip('module_absent_ici')\n", encoding="utf-8")
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    code = ("import sys, os; sys.path.insert(0, sys.argv[1]); os.environ['SLOW_REPORT'] = 'r.json'; import pytest; "
            "sys.exit(pytest.main(['-q', '-p', 'slow_slices', '-p', 'no:cacheprovider']))")
    done = subprocess.run([sys.executable, "-c", code, str(ROOT / ".github" / "scripts")], cwd=tmp_path, capture_output=True, text=True, timeout=120, check=False)
    assert done.returncode == 1, done.stdout + done.stderr
    assert json.loads((tmp_path / "r.json").read_text(encoding="utf-8")) == {"exit": 1, "tests": {
        "test_absent.py": "skipped", "test_m.py::test_ok": "passed", "test_m.py::test_ko": "failed", "test_m.py::test_skip": "skipped",
        "test_m.py::test_teardown": "failed"}}


@pytest.mark.parametrize("changed", [
    [], ["docs/index.md", "patrick/patrick/cli.py"], [".github/workflows/tests.yml"], ["patrick/README.md"], ["app/LISEZMOI.txt"], ["notebooks/README.md"]])
def test_anything_but_documents_gets_the_whole_ci(changed):
    assert perimetre.short_ci(changed, "pull_request") is None


def test_documents_get_the_tests_that_read_them_and_never_on_main():
    short = perimetre.short_ci(["docs/index.md", "README.md", "idees/x.md"], "pull_request")
    assert "patrick/tests/repo/test_docs_links.py" in short and "patrick/tests/repo/test_adr_index.py" in short
    assert not any("/webapp/" in t for t in short)
    course = perimetre.short_ci(["docs/cours/lire-un-run.md"], "pull_request")
    assert {"patrick/tests/webapp/test_knowledge_markdown.py", "patrick/tests/webapp/test_knowledge_latex.py"} <= set(course)
    assert perimetre.short_ci(["docs/index.md"], "push") is None
