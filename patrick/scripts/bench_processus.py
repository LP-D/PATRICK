"""Combien de processus par défaut ? Banc à lancer machine au repos (OP7, OP5). Ne change aucun réglage.

    python scripts/bench_processus.py                  # OP7 : 1, 2 et 4 processus, données synthétiques, 3 répétitions
    python scripts/bench_processus.py --quoi variables # les processus des variables paramétriques au lieu de ceux de la grille
    python scripts/bench_processus.py --nuits          # OP5 : cadence des dernières nuits, lue dans leurs journaux, sans rien calculer

OP7 : chaque nombre de processus est mesuré autant de fois, dans un ordre qui tourne, après un run de chauffe. Le banc refuse de partir si la
machine est occupée (une durée y serait fausse), le redit si elle l'est devenue en route, et vérifie que les résultats ne changent pas.
OP5 : régler deux passes sur la page Santé pour une nuit, une seule pour la suivante, puis comparer les deux lignes de `--nuits`.
"""
from __future__ import annotations

import argparse
import statistics
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

BUSY_PCT = 20.0
VARIABLES = {"grille": "PATRICK_SCAN_JOBS", "variables": "PATRICK_PARAMETRIC_JOBS"}


def machine_load(seconds: float = 5.0) -> float:
    return psutil.cpu_percent(seconds)


def orders(jobs: list[int], repeats: int) -> list[list[int]]:
    """L'ordre tourne d'une répétition à l'autre : une machine qui chauffe ne pénalise pas toujours le même réglage."""
    return [jobs[i % len(jobs):] + jobs[:i % len(jobs)] for i in range(repeats)]


def summary(walls: dict[int, list[float]]) -> list[str]:
    base = statistics.median(walls[min(walls)])
    return [f"{n:>2} processus : médiane {statistics.median(w):7.1f} s  ({min(w):.1f} à {max(w):.1f})  x{base / statistics.median(w):.2f}" for n, w in sorted(walls.items())]


def bench(what: str, profile: str, scheme: str, jobs: list[int], repeats: int) -> int:
    from patrick.benchmark import artifacts, reference, runner

    walls: dict[int, list[float]] = {n: [] for n in jobs}
    with tempfile.TemporaryDirectory(prefix="patrick_bench_", ignore_cleanup_errors=True) as tmp:
        root = Path(tmp)

        def run(label: str, n: int) -> float:
            others = {name: "1" for name in VARIABLES.values()}
            return runner.run_scenario(reference.PROFILES[profile], scheme, root / label, instrument=False, baseline_dir=root / label / "resultats",
                                       label=label, extra_env={**others, VARIABLES[what]: str(n)})["wall_s"]

        print(f"chauffe : {run('chauffe', 1):.1f} s", flush=True)
        for i, order in enumerate(orders(jobs, repeats)):
            for n in order:
                wall = run(f"r{i}_{n}", n)
                walls[n].append(wall)
                same = artifacts.compare_baselines(str(root / "chauffe" / "resultats"), str(root / f"r{i}_{n}" / "resultats"))["identical"]
                load = machine_load(2.0)
                print(f"répétition {i + 1}, {n} processus : {wall:.1f} s, résultats {'identiques' if same else 'DIFFÉRENTS'}"
                      + (f"  -- machine occupée après coup ({load:.0f} %) : durée douteuse" if load > BUSY_PCT else ""), flush=True)
                if not same:
                    return 1
    print("\n".join(summary(walls)))
    return 0


def nights(runs_dir: Path | None, last: int = 8) -> list[str]:
    """Une ligne par passe : modèles calculés, durée, secondes par modèle. La seconde passe a son journal (`daily_predict-2.log`), à additionner."""
    from patrick.system import night_report

    out = []
    for s in [s for s in night_report.sessions(runs_dir) if s["first_start"] and s["ok"] + s["failed"]][-last:]:
        done = s["ok"] + s["failed"]
        spent = (datetime.fromisoformat(s["last"]) - datetime.fromisoformat(s["first_start"])).total_seconds()
        out.append(f"{s['first_start'][:16]} : {done} modèle(s) calculé(s), {s['skipped']} déjà à jour, {spent / 60:.0f} min, {spent / done:.1f} s par modèle")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--quoi", choices=sorted(VARIABLES), default="grille")
    parser.add_argument("--profil", choices=("reference", "tiny"), default="reference")
    parser.add_argument("--schema", choices=("walkforward", "cpcv"), default="walkforward")
    parser.add_argument("--processus", default="1,2,4")
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--forcer", action="store_true", help="mesure même sur une machine occupée (durées fausses, utile pour vérifier l'identité)")
    parser.add_argument("--nuits", action="store_true", help="cadence des dernières nuits, sans rien calculer")
    parser.add_argument("--journaux", type=Path, default=None, help="dossier runs/ de l'application (défaut : celui de ce code)")
    args = parser.parse_args(argv)
    if args.nuits:
        lines = nights(args.journaux)
        print("\n".join(lines) if lines else "Aucune nuit lisible dans ce dossier.")
        return 0
    load = machine_load()
    if load > BUSY_PCT and not args.forcer:
        print(f"Machine occupée ({load:.0f} % du processeur) : ferme PATRICK et les autres programmes, puis relance.", file=sys.stderr)
        return 2
    return bench(args.quoi, args.profil, args.schema, [int(n) for n in args.processus.split(",")], args.repetitions)


if __name__ == "__main__":
    sys.exit(main())
