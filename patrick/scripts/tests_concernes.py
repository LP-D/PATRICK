"""Les tests concernés par les fichiers modifiés, pour aller vite en local (AM41). La CI, elle, lance toujours tout.

    python scripts/tests_concernes.py             # liste les fichiers de test
    python scripts/tests_concernes.py --lancer    # les lance (un seul pytest, sans parallélisme)
    python scripts/tests_concernes.py --proches   # seulement ceux qui importent directement un module modifié

Un test est concerné s'il atteint un module modifié en suivant les `import` du code (y compris dans les fonctions, et les noms de module passés en
texte à `lazy_module` ou `monkeypatch`). Les tests du dépôt (`tests/repo`) sont toujours gardés : ils lisent les fichiers sans les importer.
Un fichier dont l'effet ne se lit pas dans les imports (configuration, `conftest.py`, migrations) demande la suite entière : le script le dit.

Limite : un test qui lit un fichier de données ou un gabarit d'une façon détournée peut manquer. Avant d'ouvrir une PR, lancer la suite entière.
"""
from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
MODULE_TEXT = re.compile(r"^patrick(\.\w+)+$")
EVERYTHING = re.compile(r"^patrick/(pyproject\.toml|constraints.*\.txt|tests/(conftest\.py|\w+_support\.py)|tests/golden/.*)$|^patrick/tests/.*/conftest\.py$|\.sql$")
WEB_FILES = re.compile(r"^patrick/patrick/webapp/(static|templates)/")
IGNORED = re.compile(r"^(docs|idees|notebooks|\.github|\.githooks)/|^[^/]+\.md$")


def changed_files(repo: Path, base: str) -> list[str]:
    """Fichiers qui diffèrent de la base commune avec `base`, enregistrés ou non, nouveaux compris."""
    def lines(*args: str) -> list[str]:
        done = subprocess.run(["git", "-c", "core.quotepath=off", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8", check=False)
        if done.returncode:
            raise SystemExit(f"git {args[0]} : {done.stderr.strip()}")
        return [x for x in done.stdout.splitlines() if x]
    start = lines("merge-base", base, "HEAD")[0]
    return sorted(set(lines("diff", "--name-only", start)) | set(lines("ls-files", "--others", "--exclude-standard", "--full-name", ":/")))


def module_name(path: Path, root: Path) -> str:
    parts = path.relative_to(root).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def imports(source: str, module: str, is_package: bool) -> set[str]:
    """Modules `patrick.*` cités par un fichier : imports, imports relatifs, et textes qui ont la forme d'un nom de module."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parent = module.split(".") if is_package else module.split(".")[:-1]
                base = ".".join(parent[:len(parent) - node.level + 1] + ([base] if base else []))
            found |= {base} | {f"{base}.{a.name}" for a in node.names}
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and MODULE_TEXT.match(node.value):
            found.add(node.value)
    return {f for f in found if f == "patrick" or f.startswith("patrick.")}


def resolve(name: str, known: set[str]) -> str | None:
    """Le module connu le plus précis derrière un nom (`patrick.a.b.fonction` -> `patrick.a.b`)."""
    while name and name not in known:
        name = name.rpartition(".")[0]
    return name or None


def graph(project: Path, removed: set[str] = frozenset()) -> tuple[dict[str, set[str]], dict[Path, set[str]]]:
    """`(module -> modules importés, fichier de test -> modules importés)`."""
    files = {module_name(p, project): p for p in (project / "patrick").rglob("*.py")}
    known = set(files) | set(removed)          # un module supprimé garde ses utilisateurs : leurs tests doivent tourner

    def edges(path: Path, name: str) -> set[str]:
        cited = imports(path.read_text(encoding="utf-8"), name, path.name == "__init__.py")
        return {r for c in cited if (r := resolve(c, known)) and r != name}
    return {n: edges(p, n) for n, p in files.items()}, {p: edges(p, "") for p in (project / "tests").rglob("test_*.py")}


def reaching(targets: set[str], modules: dict[str, set[str]]) -> set[str]:
    """Modules qui importent un des `targets`, directement ou non (les cibles comprises)."""
    users: dict[str, set[str]] = {}
    for name, cited in modules.items():
        for c in cited:
            users.setdefault(c, set()).add(name)
    seen, todo = set(targets), list(targets)
    while todo:
        for user in users.get(todo.pop(), ()):
            if user not in seen:
                seen.add(user)
                todo.append(user)
    return seen


def select(changed: list[str], project: Path = PROJECT, *, near: bool = False) -> tuple[list[Path] | None, str]:
    """`(fichiers de test, explication)` ; `None` = la suite entière."""
    whole = [c for c in changed if EVERYTHING.search(c)]
    if whole:
        return None, f"suite entière : {whole[0]} change l'environnement de tous les tests"
    targets: set[str] = set()
    tests: set[Path] = set()
    scripts: list[str] = []                        # textes à chercher dans les tests
    web = False
    for c in changed:
        path = project.parent / c
        if c.startswith("patrick/tests/"):
            if path.name.startswith("test_") and path.suffix == ".py":
                tests |= {path} if path.is_file() else set()
            elif path.suffix == ".js":
                tests |= {p for p in (project / "tests").rglob("test_*.py") if path.name in p.read_text(encoding="utf-8")}
        elif c.startswith("docs/cours/"):          # affichés par /connaissances
            scripts += ["docs/cours", "knowledge"]
        elif WEB_FILES.match(c):
            web = True
        elif c.startswith("patrick/patrick/") and path.suffix == ".py":
            targets.add(module_name(path, project))
        elif c.startswith(("patrick/scripts/", "app/")):
            scripts.append(path.stem)
        elif not IGNORED.search(c):
            return None, f"suite entière : effet de {c} inconnu"
    if targets or web:
        modules, by_test = graph(project, targets)
        hit = targets if near else reaching(targets, modules)
        tests |= {p for p, cited in by_test.items() if cited & hit}
    if web:
        tests |= set((project / "tests" / "webapp").rglob("test_*.py"))
    for p in (project / "tests").rglob("test_*.py") if scripts else ():
        if any(s in p.read_text(encoding="utf-8") for s in scripts):
            tests.add(p)
    if changed:
        tests |= set((project / "tests" / "repo").glob("test_*.py"))
    return sorted(tests), f"{len(changed)} fichier(s) modifié(s)"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Tests concernés par les fichiers modifiés")
    parser.add_argument("--base", default="origin/main", help="branche de comparaison (défaut : origin/main)")
    parser.add_argument("--lancer", action="store_true", help="lancer ces tests")
    parser.add_argument("--proches", action="store_true", help="seulement les tests qui importent directement un module modifié")
    args = parser.parse_args(argv)
    tests, why = select(changed_files(PROJECT, args.base), near=args.proches)
    total = sum(1 for _ in (PROJECT / "tests").rglob("test_*.py"))
    print(why if tests is None else f"{why} : {len(tests)} fichier(s) de test sur {total}")
    if tests is not None:
        for t in tests:
            print("  " + t.relative_to(PROJECT).as_posix())
    if not args.lancer or tests == []:
        return 0
    # Un fichier par argument : sous Windows une ligne de commande est limitée à 32 767 caractères, d'où le fichier d'arguments de pytest.
    if tests is None:
        return subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=PROJECT, check=False).returncode
    listing = PROJECT / ".pytest_cache" / "tests_concernes.txt"
    listing.parent.mkdir(exist_ok=True)
    listing.write_text("\n".join(t.relative_to(PROJECT).as_posix() for t in tests), encoding="utf-8")
    return subprocess.run([sys.executable, "-m", "pytest", "-q", f"@{listing}"], cwd=PROJECT, check=False).returncode


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
