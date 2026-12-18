"""Réparation des champions revenus par la synchronisation (18/12/2026).

Avant la PR 167, un run élagué ici (champion détrôné en duel) semblait nouveau à la fusion : il revenait avec ses lignes et, encore en titre
sur l'autre PC avec une date de promotion rafraîchie (`champions.promote` la remet à jour quand un titulaire regagne un duel), reprenait son
titre. La fusion ne le fait plus (`sync.merge.discarded_here`) ; ce module répare ce qui était déjà arrivé :

- une cellule dont le champion est un run écarté ici rend le titre à son héritier : le run qui l'avait détrôné ici ou, si celui-ci a
  lui-même perdu son titre puis été élagué, son successeur, en suivant les fiches `model_archive` (`duel_json`, challenger vainqueur). Sur
  la vraie base le 18/12/2026, cet héritier était, pour les 86 cellules touchées, le champion que la synchronisation avait remplacé
  (instantanés `sync_undo`). Il est promu à la date du jour : l'autre PC l'adopte au prochain échange s'il a son run. Le run revenu est
  ensuite élagué, sans nouvelle fiche (il a déjà la sienne : une seconde compterait un remplacement de plus dans l'historique des règnes).
- les autres runs écartés revenus (hors titre, hors ombre) sont élagués à nouveau (`champions.prune_run`) : le registre des essais, le
  journal des prédictions et les accès au holdout restent intacts.

Une cellule dont l'héritier manque, n'est pas un run terminé de la même cellule, est déjà en titre ailleurs ou n'a pas son modèle sur ce
PC n'est pas touchée : elle est listée. Les références de dérive ne sont pas touchées : la fusion complète ne les remplaçait pas, elles
décrivent en général encore l'héritier ; celles qui manquent sont comptées. `plan` ne fait que lire ; `apply` recalcule le plan au moment
d'écrire (la passe de nuit a pu remplacer un champion entre-temps).
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

from patrick.sync.merge import discarded_here
from patrick.tracking import champions, usage
from patrick.tracking.db import SHADOW_ERROR

REASON = "restored_after_sync"
_MAX_CHAIN = 20


def _successor(conn: sqlite3.Connection, run_id: str) -> tuple[str, float | None] | None:
    """Le run qui a détrôné `run_id` ici, et son F1_dir sur le holdout de ce duel ; None si `run_id` n'a jamais été détrôné ici."""
    row = conn.execute("SELECT duel_json FROM model_archive WHERE run_id = ? AND role = 'replaced_champion' AND duel_json IS NOT NULL "
                       "ORDER BY decided_at DESC, archive_id DESC LIMIT 1", (run_id,)).fetchone()
    if row is None:
        return None
    try:
        challenger = (json.loads(row[0]) or {}).get("challenger") or {}
    except (TypeError, ValueError, AttributeError):
        return None
    heir = challenger.get("run_id")
    return (str(heir), challenger.get("f1_dir")) if heir else None


def model_here(artifact_path: str | None) -> bool:
    """Le modèle est-il sur ce PC ? Un chemin relatif l'est au dossier de travail du worker (`usage.artifact_roots`)."""
    if not artifact_path:
        return False
    rel = Path(artifact_path.replace("\\", "/"))
    if rel.is_absolute():
        return rel.is_file()
    return any((root / rel).is_file() for root in usage.artifact_roots())


def _heir(conn: sqlite3.Connection, zombie: str, present: set[str], discarded: set[str]) -> tuple[str | None, float | None, int]:
    """Héritier de la cellule (premier run encore là et non écarté en suivant les remplacements), son F1_dir, et le nombre de
    remplacements remontés au-delà du premier."""
    chain: list[str] = []
    link = _successor(conn, zombie)
    while link is not None and len(chain) < _MAX_CHAIN:
        run_id, f1 = link
        if run_id in chain or run_id == zombie:
            break
        chain.append(run_id)
        if run_id in present and run_id not in discarded:
            return run_id, f1, len(chain) - 1
        link = _successor(conn, run_id)
    return None, None, len(chain)


def _problem(conn: sqlite3.Connection, heir: str | None, cell: tuple[str, int], in_title: dict[str, tuple]) -> tuple[str | None, int | None]:
    """Ce qui empêche de rendre le titre à `heir` (None si rien), et son meilleur essai."""
    if heir is None:
        return "aucun héritier encore sur ce PC", None
    row = conn.execute("SELECT target, horizon, status, error FROM run WHERE run_id = ?", (heir,)).fetchone()
    if (row[0], int(row[1])) != cell:
        return f"héritier {heir} d'une autre cellule ({row[0]} h{row[1]})", None
    if row[2] != "done" or row[3] == SHADOW_ERROR:
        return f"héritier {heir} pas terminé ({row[2]})", None
    if heir in in_title:
        return f"héritier {heir} déjà en titre ({in_title[heir][0]} h{in_title[heir][1]})", None
    best = champions.best_trial(conn, heir)
    if best is None or not model_here(best.get("artifact_path")):
        return f"modèle de l'héritier {heir} introuvable sur ce PC", None
    return None, best["trial_id"]


def plan(conn: sqlite3.Connection) -> dict:
    """Ce que ferait `apply`, sans rien écrire : `cells` (titre rendu : target, horizon, zombie, heir, trial_id, holdout_f1_dir, depth,
    drift_reference), `kept` (cellules laissées telles quelles, avec leur `problem`), `returned` (runs écartés revenus à élaguer, hors titre
    et hors ombre)."""
    discarded = discarded_here(conn)
    present = {r for (r,) in conn.execute("SELECT run_id FROM run")}
    in_title = {r: (t, int(h)) for t, h, r in conn.execute("SELECT target, horizon, run_id FROM champion")}
    shadows = {r for (r,) in conn.execute("SELECT run_id FROM shadow_challenger")}
    cells, kept = [], []
    for target, horizon, zombie in conn.execute("SELECT target, horizon, run_id FROM champion ORDER BY target, horizon").fetchall():
        if zombie not in discarded:
            continue
        cell = (target, int(horizon))
        heir, f1, depth = _heir(conn, zombie, present, discarded)
        problem, trial_id = _problem(conn, heir, cell, in_title)
        item = {"target": target, "horizon": int(horizon), "zombie": zombie, "heir": heir, "trial_id": trial_id,
                "holdout_f1_dir": f1, "depth": depth}
        if problem:
            kept.append({**item, "problem": problem})
            continue
        symbol = champions.target_symbol(conn, heir)
        item["drift_reference"] = bool(symbol and conn.execute("SELECT 1 FROM drift_feature_reference WHERE symbol = ? AND horizon = ? LIMIT 1",
                                                               (symbol, int(horizon))).fetchone())
        cells.append(item)
    returned = sorted((discarded & present) - set(in_title) - shadows)
    return {"cells": cells, "kept": kept, "returned": returned}


def count_predictions(conn: sqlite3.Connection, run_ids: list[str]) -> int:
    """Lignes de prédiction que l'élagage de `run_ids` supprimerait (pour la simulation)."""
    total = 0
    for i in range(0, len(run_ids), 500):
        chunk = run_ids[i:i + 500]
        total += conn.execute(f"SELECT COUNT(*) FROM prediction WHERE trial_id IN (SELECT trial_id FROM trial WHERE run_id IN "
                              f"({','.join('?' * len(chunk))}))", chunk).fetchone()[0]
    return total


def save_champions(conn: sqlite3.Connection, db_path: str) -> str:
    """Table des champions avant réparation, à côté de la base (`sync_undo`, comme avant une fusion) : le seul retour en arrière possible."""
    cur = conn.execute("SELECT * FROM champion")
    cols = [d[0] for d in cur.description]
    rows = [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]
    dest = Path(db_path).parent / "sync_undo"
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / f"champion-avant-reparation-{datetime.now():%Y%m%d_%H%M%S}.json"  # noqa: DTZ005 -- heure locale lue par l'utilisateur
    path.write_text(json.dumps(rows, indent=1, default=str), encoding="utf-8")
    return str(path)


def apply(conn: sqlite3.Connection) -> dict:
    """Rend les titres puis élague les runs revenus, d'après un plan recalculé maintenant. Une panne sur une cellule ou un run n'arrête pas
    les autres : elle est rendue dans `failed`. Relancer ne refait que ce qui reste."""
    restored, failed = [], []
    for item in plan(conn)["cells"]:
        try:
            champions.promote(conn, item["target"], item["horizon"], item["heir"], item["trial_id"], reason=REASON,
                              holdout_f1_dir=item["holdout_f1_dir"])
            champions.prune_run(conn, item["zombie"])
            restored.append(item)
        except (sqlite3.Error, ValueError, OSError) as exc:
            failed.append({"run_id": item["zombie"], "error": f"{type(exc).__name__} : {exc}"})
    pruned = []
    for run_id in plan(conn)["returned"]:
        try:
            champions.prune_run(conn, run_id)
            pruned.append(run_id)
        except (sqlite3.Error, ValueError, OSError) as exc:
            failed.append({"run_id": run_id, "error": f"{type(exc).__name__} : {exc}"})
    return {"restored": restored, "pruned": pruned, "failed": failed}
