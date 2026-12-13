"""Les derniers lancements terminés, lus en une phrase : le cadre « Derniers résultats » des pages de lancement.

Remplace (2026-12-13, demande de Léon) le rapport qui s'ouvrait à la fin d'un run : 100 lignes x 34 colonnes aux noms internes, pour un
seul horizon, effacé dès que la file passait au run suivant.

Un lancement = un `job`, jamais ses lignes `run` : à la fin, le modèle de chaque horizon affronte celui en service et le perdant est élagué
(`champion_duel`), run, essais et prédictions compris. Un lancement dont tous les modèles perdent, le cas le plus fréquent, n'a donc plus un
seul run en base. Les chiffres viennent, dans l'ordre :

1. du résumé du lancement (`job.result_json`, `champions[h]["tested"]`), noté avant le duel ; il vaut aussi pour les lancements de l'autre PC ;
2. pour ceux d'avant cette note, du run s'il a survécu, sinon de l'archive du modèle battu (sans la réussite par sens : ses prédictions
   n'existent plus), sinon de l'AUC de `final_best` pour l'horizon retenu.

L'« horizon retenu » (`final_best`) est le seul que le pipeline compare à une règle simple sur le contrôle final.
"""
from __future__ import annotations

import json
import os
import sqlite3

from patrick.tracking import db as trackdb
from patrick.tracking import side_hits
from patrick.tracking.run_queries import batch_best_metrics, dm_reading
from patrick.validation import metric_panel

SIGNIFICANCE = 0.05                      # p unilatérale du contrôle final ; même seuil que la page d'un run (`history.DM_SIGNIFICANCE_ALPHA`)
IN_SERVICE = ("promoted_first", "challenger_wins")
_SCAN = 300                              # derniers jobs relus : les runs RL, dans la même file, sont passés
_FILES = ("leaderboard_xlsx", "leaderboard_csv")


def _load(raw: str | None) -> dict:
    try:
        value = json.loads(raw or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _jobs(conn: sqlite3.Connection, limit: int) -> list[dict]:
    """Les `limit` derniers jobs ML ou DL finis, du plus récent au plus ancien ; `result_json` (~70 Ko) n'est lu que pour eux."""
    out = []
    for (job_id,) in conn.execute("SELECT job_id FROM job WHERE status IN ('done', 'error') ORDER BY finished_at DESC, rowid DESC LIMIT ?",
                                  (_SCAN,)).fetchall():
        config = _load(conn.execute("SELECT config_json FROM job WHERE job_id = ?", (job_id,)).fetchone()[0])
        if config.get("kind") == "rl":
            continue
        status, finished_at, error, result = conn.execute(
            "SELECT status, finished_at, error, result_json FROM job WHERE job_id = ?", (job_id,)).fetchone()
        out.append({"job_id": job_id, "config": config, "result": _load(result), "finished_at": finished_at or "",
                    "status": "done" if status == "done" else trackdb.status_label("failed", error)})
        if len(out) == limit:
            break
    return out


def _runs(conn: sqlite3.Connection, job_ids: list[str]) -> dict[str, dict[int, dict]]:
    """`{job: {horizon: run}}` des runs terminés qui ont survécu au duel (le dernier : une reprise après coupure en recrée un jeu) ;
    `champion` : le run est le modèle en service. Une seule requête : `run` n'a pas d'index sur `job_id`, chaque lecture la balaie."""
    out: dict[str, dict[int, dict]] = {}
    for job_id, horizon, run_id, n_trials, champion in conn.execute(
            "SELECT run.job_id, run.horizon, run.run_id, run.n_trials, champion.run_id IS NOT NULL FROM run LEFT JOIN champion USING (run_id) "
            f"WHERE run.job_id IN ({','.join('?' for _ in job_ids)}) AND run.status = 'done' ORDER BY run.started_at, run.rowid", job_ids):
        out.setdefault(job_id, {})[horizon] = {"run_id": run_id, "n_trials": n_trials, "champion": bool(champion)}
    return out


def _archived_panels(conn: sqlite3.Connection, job_ids: list[str]) -> dict[tuple[str, int], dict]:
    """`{(job, horizon): panneau de test}` des modèles battus, gardés par `champions.archive`."""
    rows = conn.execute("SELECT d.job_id, d.horizon, a.wf_metrics_json FROM duel_outcome d JOIN model_archive a ON a.run_id = d.run_id "
                        f"WHERE d.job_id IN ({','.join('?' for _ in job_ids)}) ORDER BY a.archive_id", job_ids).fetchall()
    return {(job_id, h): metric_panel.panel(_load(raw)) for job_id, h, raw in rows if raw}


def _final(result: dict) -> dict | None:
    """Contrôle final de l'horizon retenu : `panel`, `baseline` (la règle simple comparée) et `beats` ; None s'il n'a pas été calculé."""
    dm = result.get("diebold_mariano") or {}
    test = dm.get("class_specific") or {}
    if dm.get("sample") != "holdout" or test.get("p_value") is None:
        return None
    p = dm_reading(dm_stat=test.get("dm_stat"), p_value=test["p_value"])["p_value"]
    return {"panel": metric_panel.panel(result.get("holdout")), "baseline": (test.get("baseline") or "").removeprefix("BASELINE_"),
            "beats": p is not None and p < SIGNIFICANCE}


def kept_run_id(conn: sqlite3.Connection, job_id: str) -> str | None:
    """Le run à ouvrir pour un lancement terminé : celui de l'horizon retenu, sinon un autre horizon encore en base ; None s'il n'en reste aucun."""
    runs = _runs(conn, [job_id]).get(job_id, {})
    row = conn.execute("SELECT result_json FROM job WHERE job_id = ?", (job_id,)).fetchone()
    kept = ((_load(row[0]).get("final_best") if row else None) or {}).get("horizon")
    run = runs.get(kept) or next((runs[h] for h in sorted(runs)), None)
    return run["run_id"] if run else None


def recent(conn: sqlite3.Connection, limit: int = 6, *, cached_only: bool = False) -> tuple[list[dict], bool]:
    """`(lancements, prêts)`. Par lancement : `job_id`, `name`, `target`, `finished_at`, `status`, `n_trials` (par horizon, si connu), `files`
    (classements encore sur le disque), `final` (voir `_final`), `beaten` (au moins un modèle battu par celui en service), `horizons` (une
    ligne par horizon : `run_id` s'il est encore en base, `panel` et `sides` sur les plis de test, `in_service`) et `kept`, la ligne de
    l'horizon retenu. Seuls l'horizon retenu et le premier lancement entier sont chiffrés par sens : c'est ce que la page montre.

    `cached_only` : il faudrait relire des prédictions (lancements d'avant la note du duel) -> `prêts = False`, sans le faire."""
    jobs = _jobs(conn, limit)
    ids = [job["job_id"] for job in jobs]
    all_runs = _runs(conn, ids)
    metrics = batch_best_metrics(conn, [r["run_id"] for runs in all_runs.values() for r in runs.values()])
    archived = _archived_panels(conn, ids)
    launches, wanted = [], []
    for i, job in enumerate(jobs):
        result, runs = job["result"], all_runs.get(job["job_id"], {})
        duels = {int(h): d for h, d in (result.get("champions") or {}).items()}
        best = result.get("final_best") or {}
        horizons = []
        for h in sorted(set(duels) | set(runs)) if job["status"] == "done" else ():
            duel, run = duels.get(h, {}), runs.get(h, {})
            tested = duel.get("tested") or {}
            panels = (tested.get("panel"), metric_panel.panel((metrics.get(run.get("run_id")) or {}).get("test")), archived.get((job["job_id"], h)),
                      {"AUC_dir": best.get("AUC_dir")} if h == best.get("horizon") else None)
            horizons.append({"horizon": h, "run_id": run.get("run_id"), "panel": next((x for x in panels if metric_panel.has_any(x)), {}),
                             "sides": tested.get("sides"), "noted": bool(tested),
                             # Un lancement repris après coupure peut perdre contre ses propres modèles, déjà en service : la table tranche aussi.
                             "in_service": duel.get("decision") in IN_SERVICE or run.get("champion", False)})
        kept = next((x for x in horizons if x["horizon"] == best.get("horizon")), horizons[0] if horizons else None)
        wanted += [x for x in (horizons if i == 0 else [kept] if kept else []) if x["run_id"] and not x["noted"]]
        artifacts = result.get("artifacts") or {}
        launches.append({
            "job_id": job["job_id"], "name": job["config"].get("name") or job["job_id"],
            "target": (job["config"].get("objective") or {}).get("target_symbol") or "", "finished_at": job["finished_at"], "status": job["status"],
            "n_trials": max((r["n_trials"] or 0 for r in runs.values()), default=0), "final": _final(result), "horizons": horizons, "kept": kept,
            "beaten": any(d.get("decision") == "champion_wins" for d in duels.values()),
            "files": [k for k in _FILES if os.path.exists(artifacts.get(k) or "")],
        })
    sides = side_hits.batch_side_hits(conn, [x["run_id"] for x in wanted], cached_only=cached_only)
    for x in wanted:
        x["sides"] = sides.get(x["run_id"])
    return launches, sides is not side_hits.NOT_READY
