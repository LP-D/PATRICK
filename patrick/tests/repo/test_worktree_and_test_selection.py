"""AM41 (tests concernés par les fichiers modifiés) et AM43 (copies de travail inactives), sur de petits dépôts temporaires."""
from __future__ import annotations

import importlib.util
import os
import subprocess
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


COPIES, TESTS = _load("copies_inactives"), _load("tests_concernes")


def _git(folder: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", "-C", str(folder), *args],
                          capture_output=True, text=True, encoding="utf-8", check=True, env=env).stdout.strip()


def _commit(folder: Path, name: str) -> str:
    (folder / name).write_text(name, encoding="utf-8")
    _git(folder, "add", "-A")
    _git(folder, "commit", "-qm", name)
    return _git(folder, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    _commit(main, "a")
    for name in ("neuve", "fusionnee", "en-cours"):
        _git(main, "worktree", "add", "-q", "-b", name, str(tmp_path / name))
    _commit(tmp_path / "fusionnee", "b")
    _git(main, "merge", "-q", "--no-ff", "-m", "fusion", "fusionnee")
    _commit(tmp_path / "en-cours", "c")
    (tmp_path / "en-cours" / "brouillon").write_text("x", encoding="utf-8")
    _git(main, "update-ref", "refs/remotes/origin/main", "main")
    return main


def _states(repo):
    now = 4e9
    return {row["branch"]: COPIES.inspect(repo, row, now) for row in COPIES.worktrees(repo)[1:]}


def test_a_fresh_branch_is_not_called_merged(repo):
    rows = _states(repo)
    assert rows["neuve"]["merged"] == "sans commit propre"
    assert rows["fusionnee"]["merged"] == "fusionnée"
    assert rows["en-cours"]["merged"].startswith("non fusionnée (1 ")


def test_work_that_exists_only_here_is_counted_and_nothing_changes(repo):
    before = sorted(p.as_posix() for p in repo.parent.rglob("*"))
    row = _states(repo)["en-cours"]
    assert (row["dirty"], row["unpushed"]) == (1, 1) and row["days"] > 0
    assert sorted(p.as_posix() for p in repo.parent.rglob("*")) == before


def test_a_folder_cut_from_git_is_not_read_as_the_main_repository(repo, tmp_path):
    (tmp_path / "neuve" / ".git").unlink()
    assert _states(repo)["neuve"]["broken"] is True


def test_squash_merges_come_from_github():
    tree = {"head": "abc", "branch": "feat/x"}
    prs = [{"number": 7, "headRefName": "feat/x", "headRefOid": "abc"}]
    assert COPIES.with_pull_request("non fusionnée (2 commit(s) à elle)", tree, prs) == "fusionnée par la PR 7"
    assert "autres commits" in COPIES.with_pull_request("non fusionnée (3 commit(s) à elle)", {**tree, "head": "def"}, prs)
    assert COPIES.with_pull_request("non fusionnée (2 commit(s) à elle)", tree, None).startswith("non fusionnée")
    assert COPIES.with_pull_request("sans commit propre", tree, prs) == "sans commit propre"


def test_cleanup_names_only_what_is_merged_and_empty_of_results(repo, tmp_path):
    _git(repo, "branch", "seule-fusionnee", "fusionnee")
    prs = [{"number": 9, "headRefName": "ecrasee", "headRefOid": _git(repo, "rev-parse", "en-cours")}]
    _git(repo, "branch", "ecrasee", "en-cours")                     # PR fusionnée en un seul commit : visible par GitHub seulement
    rows = list(_states(repo).values())
    commands, look = COPIES.cleanup(repo, rows, prs)
    text = "\n".join(commands)
    assert "worktree remove" in commands[0] and commands[0].count("fusionnee") == 1 and not look
    assert 'branch -D "fusionnee"' in text and 'branch -D "seule-fusionnee"' in text and 'branch -D "ecrasee"' in text and "PR 9" in text
    assert "neuve" not in text and '"en-cours"' not in text and '"main"' not in text
    assert {b["branch"] for b in COPIES.branches(repo)} >= {"fusionnee", "seule-fusionnee", "ecrasee"}          # rien n'a été lancé

    (tmp_path / "fusionnee" / "patrick" / "runs" / "R1").mkdir(parents=True)
    commands, look = COPIES.cleanup(repo, rows, prs)
    assert not any("worktree remove" in c or 'branch -D "fusionnee"' in c for c in commands) and "runs/" in look[0]


@pytest.fixture
def project(tmp_path):
    files = {
        "patrick/__init__.py": "", "patrick/a.py": "X = 1", "patrick/b.py": "from patrick.a import X",
        "patrick/c.py": "def f():\n    from . import b\n    return b", "patrick/d.py": "", "patrick/e.py": "a = lazy_module('patrick.a')",
        "tests/test_a.py": "import patrick.a", "tests/test_c.py": "from patrick import c", "tests/test_d.py": "from patrick.d import x",
        "tests/test_e.py": "from patrick import e", "tests/repo/test_hygiene.py": "", "tests/webapp/test_page.py": "", "tests/test_js.py": "'split.test.js'",
    }
    root = tmp_path / "patrick"
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


def _selected(project, *changed, near=False):
    tests, _ = TESTS.select(list(changed), project, near=near)
    return None if tests is None else {t.name for t in tests}


def test_users_are_followed_through_functions_relative_and_lazy_imports(project):
    assert _selected(project, "patrick/patrick/a.py") == {"test_a.py", "test_c.py", "test_e.py", "test_hygiene.py"}
    assert _selected(project, "patrick/patrick/a.py", near=True) == {"test_a.py", "test_hygiene.py"}
    (project / "patrick" / "a.py").unlink()
    assert "test_a.py" in _selected(project, "patrick/patrick/a.py"), "un module supprimé fait tourner les tests de ses utilisateurs"


def test_other_files_select_their_own_tests_or_everything(project):
    assert _selected(project, "patrick/patrick/webapp/static/x.js") == {"test_page.py", "test_hygiene.py"}
    assert _selected(project, "patrick/tests/js/split.test.js") == {"test_js.py", "test_hygiene.py"}
    (project / "tests" / "test_knowledge.py").write_text("from patrick import d  # knowledge", encoding="utf-8")
    assert _selected(project, "docs/cours/x.md") == {"test_knowledge.py", "test_hygiene.py"}
    assert _selected(project, "docs/index.md") == {"test_hygiene.py"}
    for name in ("patrick/pyproject.toml", "patrick/tests/conftest.py", "patrick/tests/page_support.py", "patrick/patrick/tracking/migrations/0001.sql", "patrick/x.bin"):
        assert _selected(project, name) is None, name
    assert _selected(project) == set()
