"""Suite lente coupée en tranches parallèles (EF3 des 70 idées, docs/ops/integration-continue.md), et preuve que leur réunion est la suite entière.

    python .github/scripts/slow_slices.py args 1             # arguments de pytest de la tranche 1 (ou 2, reste, inventaire)
    python .github/scripts/slow_slices.py check <dossier>    # compare les relevés des tranches à l'inventaire

Les tranches nommées listent leurs fichiers ; `reste` prend tout le dossier SAUF ces fichiers : un nouveau test lent y tombe sans rien
déclarer. `inventaire` ne fait que lister les tests de la suite entière, dans le même environnement figé. Chaque tâche charge ce fichier
comme greffon de pytest (`-p slow_slices`), qui écrit dans `$SLOW_REPORT` les tests vus et leur résultat. `check` refuse un test absent,
lancé deux fois, en trop, non terminé ou en échec, et une tranche absente.

Rééquilibrer : déplacer des fichiers entre les listes (durées dans le journal de chaque tranche, `--durations`). Durées du 26/12/2026 en
commentaire, 1 159 s au total. Bibliothèque standard seulement.
"""
from __future__ import annotations

import json
import os
import sys
from collections import Counter
from pathlib import Path

TESTS = "patrick/tests"
SLICES: dict[str, tuple[str, ...]] = {
    "1": (                                                    # 383 s
        "pipeline/test_pipeline_smoke.py",                    # 199 s
        "models/test_uniqueness.py",                          # 92 s
        "features/test_guida_scan_cost.py",                   # 59 s
        "validation/test_cpcv_interaction_leak.py",           # 32 s
    ),
    "2": (                                                    # 389 s
        "pipeline/test_benchmark_sprint1.py",                 # 75 s
        "pipeline/test_champion_duel_pipeline.py",            # 68 s
        "pipeline/test_run_pipeline_golden.py",               # 60 s
        "pipeline/test_scan_parallel.py",                     # 56 s
        "webapp/test_webapp_smoke.py",                        # 51 s
        "validation/test_fdr_integration.py",                 # 49 s
        "system/test_worker.py",                              # 31 s
    ),
}
REST, INVENTORY = "reste", "inventaire"                       # reste : 387 s
NAMES = (*SLICES, REST)


def arguments(name: str) -> list[str]:
    if name in SLICES:
        return [f"{TESTS}/{f}" for f in SLICES[name]]
    if name == REST:
        return [f"{TESTS}/", *(f"--ignore={TESTS}/{f}" for files in SLICES.values() for f in files)]
    if name == INVENTORY:
        return [f"{TESTS}/", "--collect-only"]
    raise SystemExit(f"tranche inconnue : {name}")


def problems(reports: dict[str, dict]) -> list[str]:
    """Ce qui empêche de dire « la suite lente entière est passée » ; vide = tout est prouvé."""
    absent = [n for n in (*NAMES, INVENTORY) if n not in reports]
    if absent:
        return [f"relevé absent : {n}" for n in absent]
    found = [f"tranche {n} : pytest a fini avec le code {reports[n]['exit']}" for n in (*NAMES, INVENTORY) if reports[n]["exit"] != 0]
    expected = set(reports[INVENTORY]["tests"])
    if not expected:
        found.append("inventaire vide")
    ran = Counter(t for n in NAMES for t in reports[n]["tests"])
    found += [f"jamais lancé : {t}" for t in sorted(expected - set(ran))]
    found += [f"absent de l'inventaire : {t}" for t in sorted(set(ran) - expected)]
    found += [f"lancé {k} fois : {t}" for t, k in sorted(ran.items()) if k > 1]
    found += [f"{outcome} : {t}" for n in NAMES for t, outcome in sorted(reports[n]["tests"].items()) if outcome not in ("passed", "skipped")]
    return found


def check(folder: Path) -> int:
    reports = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in folder.rglob("*.json")}
    found = problems(reports)
    for line in found:
        print(f"::error title=suite lente incomplète::{line}")
    if found:
        return 1
    outcomes = Counter(o for n in NAMES for o in reports[n]["tests"].values())
    print(f"::notice title=suite lente entière::{sum(outcomes.values())} tests en {len(NAMES)} tranches, les mêmes que l'inventaire : "
          f"{outcomes['passed']} réussis, {outcomes['skipped']} ignorés")
    return 0


# --- greffon pytest --------------------------------------------------------------------------------------------------------------------

_seen: dict[str, str] = {}


def pytest_collectreport(report):
    if report.skipped:                                        # fichier ignoré en entier (dépendance facultative absente)
        _seen[report.nodeid] = "skipped"


def pytest_collection_finish(session):
    _seen.update({item.nodeid: "non terminé" for item in session.items})


def pytest_runtest_logreport(report):
    if report.failed:
        _seen[report.nodeid] = "failed"
    elif report.skipped and _seen.get(report.nodeid) != "failed":
        _seen[report.nodeid] = "skipped"
    elif report.when == "teardown" and _seen.get(report.nodeid) == "non terminé":
        _seen[report.nodeid] = "passed"


def pytest_sessionfinish(session, exitstatus):
    if path := os.environ.get("SLOW_REPORT"):
        Path(path).write_text(json.dumps({"exit": int(exitstatus), "tests": _seen}, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("args", "check"):
        raise SystemExit(__doc__)
    if sys.argv[1] == "check":
        raise SystemExit(check(Path(sys.argv[2])))
    print(" ".join(arguments(sys.argv[2])))
