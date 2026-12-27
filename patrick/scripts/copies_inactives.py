"""Copies de travail Git (« worktrees ») inactives : âge, fusionnées ou non, travail non enregistré ou non envoyé (AM43).

LECTURE SEULE : le script signale, il ne supprime rien.

    python scripts/copies_inactives.py              # inactives depuis 7 jours ou plus
    python scripts/copies_inactives.py --jours 0    # toutes
    python scripts/copies_inactives.py --nettoyage  # en plus, les commandes à lancer soi-même pour ce qui est fusionné (EF6)

`--nettoyage` n'écrit une commande que pour une copie ou une branche dont chaque commit est dans `origin/main` ou dans une PR fusionnée, sans
fichier non enregistré. Une copie qui contient des résultats de run (`runs/`, ignoré par Git : des modèles en titre peuvent s'y trouver) est
seulement signalée.

« Fusionnée » se dit d'une copie dont les commits propres sont tous dans `origin/main`. Une branche créée sur `main` et jamais avancée n'a rien
à fusionner : elle est dite « sans commit propre ». Une PR fusionnée en un seul commit (squash) ne se voit pas dans Git : si `gh` est installé et
connecté, GitHub est interrogé (lecture) ; sinon elle reste « non fusionnée » et le script le précise.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

DAY = 86_400
REFERENCE = "origin/main"


def git(folder: Path, *args: str) -> str | None:
    """Sortie de la commande, None si elle échoue. `GIT_OPTIONAL_LOCKS=0` : `git status` ne réécrit pas l'index de la copie."""
    done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
                          env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"})
    return done.stdout.rstrip("\n") if done.returncode == 0 else None


def worktrees(repo: Path) -> list[dict]:
    out = []
    for block in (git(repo, "worktree", "list", "--porcelain") or "").split("\n\n"):
        fields = dict(line.partition(" ")[::2] for line in block.splitlines() if line)
        if "worktree" in fields and "bare" not in fields:
            out.append({"path": Path(fields["worktree"]), "head": fields.get("HEAD", ""), "branch": fields.get("branch", "").removeprefix("refs/heads/") or None,
                        "locked": "locked" in fields})
    return out


def merged_pull_requests(repo: Path) -> list[dict] | None:
    """PR fusionnées, vues par `gh` ; None s'il est absent, déconnecté ou sans réseau."""
    try:
        done = subprocess.run(["gh", "pr", "list", "--state", "merged", "--limit", "500", "--json", "number,headRefName,headRefOid"], cwd=repo,
                              capture_output=True, text=True, encoding="utf-8", timeout=60, check=False)
        return json.loads(done.stdout) if done.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None


def with_pull_request(state: str, tree: dict, merged: list[dict] | None) -> str:
    """Complète un état « non fusionnée » par ce que dit GitHub : même commit de tête, ou branche avancée depuis la fusion."""
    if not state.startswith("non fusionnée") or not merged:
        return state
    same = next((pr for pr in merged if pr["headRefOid"] == tree["head"]), None)
    if same:
        return f"fusionnée par la PR {same['number']}"
    named = next((pr for pr in merged if tree["branch"] and pr["headRefName"] == tree["branch"]), None)
    return f"PR {named['number']} fusionnée, mais la copie contient d'autres commits" if named else state


def merge_state(repo: Path, head: str, reference: str = REFERENCE) -> str:
    if git(repo, "merge-base", "--is-ancestor", head, reference) is None:
        ahead = git(repo, "rev-list", "--count", f"{reference}..{head}")
        return f"non fusionnée ({ahead} commit(s) à elle)" if ahead else "état inconnu"
    # Ancêtre de main : soit fusionnée, soit restée sur un commit de main lui-même (chaîne des premiers parents).
    chain = set((git(repo, "rev-list", "--first-parent", reference) or "").split())
    return "sans commit propre" if head in chain else "fusionnée"


def last_activity(folder: Path, dirty: list[str]) -> float:
    """Le plus récent du dernier déplacement de HEAD (commit, changement de branche) et des fichiers modifiés non enregistrés."""
    times = [float(git(folder, "log", "-1", "--format=%ct") or 0)]
    head_log = git(folder, "rev-parse", "--git-path", "logs/HEAD")
    names = [folder / head_log] if head_log else []
    for path in names + [folder / line[3:].split(" -> ")[-1].strip('"') for line in dirty]:
        try:
            times.append(path.stat().st_mtime)
        except OSError:
            continue
    return max(times)


def inspect(repo: Path, tree: dict, now: float, reference: str = REFERENCE) -> dict:
    folder = tree["path"]
    if not folder.is_dir():
        return {**tree, "missing": True, "days": None, "merged": merge_state(repo, tree["head"], reference)}
    if Path(git(folder, "rev-parse", "--show-toplevel") or "").resolve() != folder.resolve():      # dossier vidé, ou lien vers le dépôt rompu
        return {**tree, "missing": True, "days": None, "broken": True, "merged": merge_state(repo, tree["head"], reference)}
    dirty = [line for line in (git(folder, "status", "--porcelain") or "").splitlines() if line]
    # Commits présents sur aucune branche distante : perdus si la copie et sa branche disparaissaient.
    unpushed = int(git(folder, "rev-list", "--count", "HEAD", "--not", "--remotes") or 0)
    return {**tree, "missing": False, "days": max(0.0, now - last_activity(folder, dirty)) / DAY, "dirty": len(dirty), "unpushed": unpushed,
            "merged": merge_state(repo, tree["head"], reference)}


def holds_runs(folder: Path) -> bool:
    """Des sorties de run dans la copie ? Git les ignore et `git worktree remove` les effacerait sans rien dire."""
    return any((folder / name).is_dir() and any((folder / name).iterdir()) for name in ("runs", "patrick/runs"))


def branches(repo: Path) -> list[dict]:
    rows = (git(repo, "for-each-ref", "refs/heads", "--format=%(refname:short) %(objectname)") or "").splitlines()
    return [{"branch": name, "head": head} for name, head in (line.rsplit(" ", 1) for line in rows)]


def cleanup(repo: Path, rows: list[dict], merged: list[dict] | None, reference: str = REFERENCE) -> tuple[list[str], list[str]]:
    """`(commandes, copies fusionnées à regarder d'abord)`. `rows` : les copies inactives déjà inspectées (`inspect`, `with_pull_request`)."""
    commands, look, freed = [], [], set()
    for row in rows:
        if row["missing"] or row["locked"] or row["dirty"] or not row["merged"].startswith("fusionnée"):
            continue
        if holds_runs(row["path"]):
            look.append(f"{row['path']} : contient des résultats de run (runs/), à déplacer avant de retirer la copie")
            continue
        commands.append(f'git -C "{repo}" worktree remove "{row["path"]}"')
        freed.add(row["branch"])
    busy = {tree["branch"] for tree in worktrees(repo)} - freed
    for row in branches(repo):
        if row["branch"] in busy or row["branch"] == reference.split("/", 1)[-1]:
            continue
        state = with_pull_request(merge_state(repo, row["head"], reference), row, merged)
        if state.startswith("fusionnée"):          # -D : `-d` compare à la branche ouverte, qui peut être en retard ; l'état vient d'être vérifié
            commands.append(f'git -C "{repo}" branch -D "{row["branch"]}"   # {state}, était à {row["head"][:10]}')
    return commands, look


def describe(row: dict) -> str:
    name = row["branch"] or f"(sans branche, {row['head'][:8]})"
    if row["missing"]:
        what = "le dossier n'est plus relié à Git" if row.get("broken") else "dossier absent"
        return f"  {what} : {name}, {row['merged']}\n    {row['path']}"
    notes = [row["merged"]]
    if row["dirty"]:
        notes.append(f"{row['dirty']} fichier(s) non enregistré(s)")
    if row["unpushed"]:
        notes.append(f"{row['unpushed']} commit(s) jamais envoyé(s)")
    if row["locked"]:
        notes.append("verrouillée")
    return f"  {row['days']:5.0f} jour(s)   {name} : {', '.join(notes)}\n    {row['path']}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Copies de travail Git inactives (lecture seule)")
    parser.add_argument("--jours", type=float, default=7, help="inactives depuis au moins ce nombre de jours (défaut : 7)")
    parser.add_argument("--nettoyage", action="store_true", help="écrit aussi les commandes de rangement de ce qui est fusionné, sans rien lancer")
    parser.add_argument("--depot", type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args(argv)
    trees = worktrees(args.depot)
    if not trees:
        print("Aucune copie de travail trouvée.")
        return 1
    now = time.time()
    merged = merged_pull_requests(args.depot)
    rows = [inspect(args.depot, tree, now) for tree in trees[1:]]          # la première est le dossier principal
    for row in rows:
        row["merged"] = with_pull_request(row["merged"], row, merged)
        if row["merged"].startswith("fusionnée") and not row["missing"]:
            row["unpushed"] = 0                                            # GitHub garde les commits de la PR
    shown = sorted((r for r in rows if r["missing"] or r["days"] >= args.jours), key=lambda r: -(r["days"] if r["days"] is not None else 1e9))
    print(f"{len(shown)} copie(s) inactive(s) depuis {args.jours:g} jour(s) ou plus, sur {len(rows)} (dossier principal non compté).")
    for row in shown:
        print(describe(row))
    if merged is None:
        print("GitHub n'a pas répondu (gh absent ou déconnecté) : une PR fusionnée en un seul commit apparaît « non fusionnée ».")
    risky = sum(1 for r in shown if not r["missing"] and (r["dirty"] or r["unpushed"]))
    if risky:
        print(f"Avec du travail qui n'existe que sur ce PC : {risky}. À regarder avant tout rangement.")
    if args.nettoyage:
        commands, look = cleanup(trees[0]["path"], shown, merged)
        print(f"\nRangement : {len(commands)} commande(s) à lancer toi-même." if commands else "\nRangement : rien à proposer.")
        for line in commands:
            print(f"  {line}")
        for line in look:
            print(f"  à regarder : {line}")
    print("Rien n'a été modifié ni supprimé.")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
