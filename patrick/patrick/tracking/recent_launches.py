"""Les derniers lancements terminés, lus en une phrase : le cadre « Derniers résultats » des pages de lancement.

Remplace (2026-12-13, demande de Léon) le rapport qui s'ouvrait à la fin d'un run : 100 lignes x 34 colonnes aux noms internes, pour un
seul horizon, effacé dès que la file passait au run suivant. Un lancement = un job ; il produit un run PAR HORIZON, et une reprise après
coupure en recrée un jeu (l'ancien reste « failed ») : on ne garde que le dernier run de chaque horizon.

L'« horizon retenu » est celui que le pipeline a comparé à sa référence sur le contrôle final (`dm_result`, échantillon `holdout`) : il n'y
en a qu'un par lancement. Les modèles des AUTRES horizons sont tout de même mis en service s'ils gagnent leur duel (`champion`).
"""
from __future__ import annotations

import json
import sqlite3

from patrick.tracking import db as trackdb
from patrick.tracking import side_hits
from patrick.tracking.run_queries import batch_best_metrics, dm_reading
from patrick.validation import metric_panel

SIGNIFICANCE = 0.05                      # p unilatérale du contrôle final ; même seuil que la page d'un run (`history.DM_SIGNIFICANCE_ALPHA`)
_SCAN = 200                              # lignes de `run` relues : 6 lancements de 6 horizons, repris plusieurs fois
_OPEN = ("queued", "running")
_COLUMNS = "run_id, job_id, target, horizon, status, error, started_at, finished_at, n_trials"


def _name(config_json: str | None) -> str | None:
    try:
        name = json.loads(config_json or "{}").get("name")
    except (ValueError, AttributeError):
        return None
    return name if isinstance(name, str) else None


def _groups(conn: sqlite3.Connection, limit: int) -> list[list[dict]]:
    """Runs des `limit` derniers lancements terminés, du plus récent au plus ancien ; un lancement encore en cours n'en fait pas partie."""
    keys = _COLUMNS.split(", ")
    rows = [dict(zip(keys, row, strict=True)) for row in conn.execute(
        f"SELECT {_COLUMNS} FROM run ORDER BY started_at DESC, rowid DESC LIMIT ?", (_SCAN,))]
    jobs: dict[str, dict[int, dict]] = {}
    active = {r["job_id"] for r in rows if r["job_id"] and r["status"] in _OPEN}
    for r in rows:
        if r["status"] in _OPEN or r["job_id"] in active:
            continue
        jobs.setdefault(r["job_id"] or r["run_id"], {}).setdefault(r["horizon"], r)       # la plus récente de chaque horizon
    return [sorted(by_horizon.values(), key=lambda r: r["horizon"]) for by_horizon in list(jobs.values())[:limit]]


def kept_run_id(conn: sqlite3.Connection, job_id: str) -> str | None:
    """Le run de l'horizon retenu d'un lancement terminé (à défaut de contrôle final, son dernier run terminé) ; None s'il n'en a aucun."""
    row = conn.execute(
        "SELECT run.run_id FROM run LEFT JOIN dm_result dm ON dm.run_id = run.run_id AND dm.kind = 'class_specific' AND dm.sample = 'holdout' "
        "WHERE run.job_id = ? AND run.status = 'done' ORDER BY dm.run_id IS NULL, run.started_at DESC, run.rowid DESC LIMIT 1", (job_id,)).fetchone()
    return row[0] if row else None


def recent(conn: sqlite3.Connection, limit: int = 6, *, cached_only: bool = False) -> tuple[list[dict], bool]:
    """`(lancements, prêts)`. Par lancement : `name`, `target`, `finished_at`, `status`, `n_trials`, `horizons` (une ligne par horizon :
    `panel` et `sides` sur les plis de test, `champion` = ce run est le modèle en service), `kept` (l'horizon retenu) et `final` (son
    contrôle final : `panel`, `beats`), ou None s'il n'a pas été calculé. Le premier lancement porte tous ses horizons chiffrés, les
    suivants l'horizon retenu seulement : c'est ce que la page montre.

    `cached_only` : `sides` manquants -> `prêts = False`, sans lire les prédictions (voir `side_hits`)."""
    groups = _groups(conn, limit)
    ids = [r["run_id"] for g in groups for r in g]
    if not ids:
        return [], True
    marks = ",".join("?" for _ in ids)
    names = {run_id: _name(cfg) for run_id, cfg in conn.execute(f"SELECT run_id, config_json FROM run WHERE run_id IN ({marks})", ids)}
    metrics = batch_best_metrics(conn, ids)
    champions = {r[0] for r in conn.execute(f"SELECT run_id FROM champion WHERE run_id IN ({marks})", ids)}
    finals = {run_id: dm_reading(dm_stat=stat, p_value=p)["p_value"] for run_id, stat, p in conn.execute(
        f"SELECT run_id, dm_stat, p_value FROM dm_result WHERE run_id IN ({marks}) AND kind = 'class_specific' AND sample = 'holdout'", ids)}

    launches = []
    for g in groups:
        horizons = [{**r, "status": trackdb.status_label(r["status"], r["error"]), "champion": r["run_id"] in champions,
                     "panel": metric_panel.panel((metrics.get(r["run_id"]) or {}).get("test"))} for r in g]
        done = [h for h in horizons if h["status"] == "done"]
        # Sans contrôle final (historique trop court, run arrêté), l'horizon montré est celui de la meilleure AUC de test.
        kept = next((h for h in done if h["run_id"] in finals), None)
        shown = kept or max(done, key=lambda h: (h["panel"] or {}).get("AUC_dir") or 0.0, default=None) or horizons[0]
        p = finals.get(kept["run_id"]) if kept else None
        launches.append({
            "name": names.get(shown["run_id"]) or shown["run_id"], "target": shown["target"],
            "finished_at": max((h["finished_at"] or h["started_at"] or "" for h in horizons), default=""),
            "status": "done" if done else horizons[0]["status"], "n_trials": max((h["n_trials"] or 0 for h in horizons), default=0),
            "horizons": horizons, "kept": shown,
            "final": {"panel": metric_panel.panel((metrics.get(kept["run_id"]) or {}).get("holdout")),
                      "beats": p is not None and p < SIGNIFICANCE} if kept else None,
        })
    wanted = [h["run_id"] for h in launches[0]["horizons"]] + [launch["kept"]["run_id"] for launch in launches[1:]]
    sides = side_hits.batch_side_hits(conn, wanted, cached_only=cached_only)
    for launch in launches:
        for h in launch["horizons"]:
            h["sides"] = sides.get(h["run_id"])
    return launches, sides is not side_hits.NOT_READY
