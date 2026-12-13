"""L'entraînement vu de l'application de bureau : que fait le worker, et comment l'arrêter sans rien perdre.

Un processus `patrick.cli worker` vivant ne veut pas dire qu'un calcul tourne : il reste là pendant une pause (des jours s'il le faut), en
attendant l'heure d'une file retenue, et dix minutes après son dernier run. Jusqu'au 13/12/2026 sa seule présence faisait refuser les mises
à jour. `status` fait la différence ; `stop` l'arrête et remet le run en file, avec sa pause, pour qu'il reprenne où il en était.

Lecture directe de la base (`sqlite3`, lecture seule) : ni migration ni pandas, le lanceur reste léger.
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from patrick.core import paths
from patrick.desktop import runtime

NONE = "none"                # aucun worker
WAITING = "waiting"          # un worker sans run en cours : file vide, file retenue, ou job pas encore pris
PAUSED = "paused"            # run en pause : rien ne se calcule
RUNNING = "running"          # un run se calcule


def _read_jobs() -> tuple[list[tuple], int]:
    """(`(nom, worker_pid, en pause)` des runs en cours, nombre de runs en file). Base absente : rien."""
    path = paths.db_path()
    if not os.path.exists(path):
        return [], 0
    conn = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
    try:
        running = conn.execute("SELECT COALESCE(json_extract(config_json, '$.name'), job_id), worker_pid, pause_requested "
                               "FROM job WHERE status = 'running'").fetchall()
        return running, conn.execute("SELECT COUNT(*) FROM job WHERE status = 'queued'").fetchone()[0]
    finally:
        conn.close()


def status() -> dict:
    """`{"state", "runs": [noms], "queued": n}`. Un run « en cours » dont le worker a disparu ne compte pas : rien ne le calcule. Base
    illisible alors qu'un worker vit : `running`, par prudence."""
    pids = {p.pid for p in runtime.worker_processes()}
    try:
        rows, queued = _read_jobs()
    except sqlite3.Error:
        return {"state": RUNNING if pids else NONE, "runs": [], "queued": 0}
    live = [(name, paused) for name, pid, paused in rows if pids and (pid is None or pid in pids)]
    computing = [name for name, paused in live if not paused]
    if not pids:
        state = NONE
    elif computing:
        state = RUNNING
    else:
        state = PAUSED if live else WAITING
    return {"state": state, "runs": computing or [name for name, _ in live], "queued": queued}


def state() -> str:
    return status()["state"]


def stop(wait_s: float = 30.0) -> list[str]:
    """Arrête tous les workers et leurs processus de calcul, puis remet leurs runs en file, pause comprise. Renvoie le nom de ces runs.

    À appeler serveur arrêté : sinon l'interface, qui surveille les workers disparus, en relancerait un aussitôt."""
    import psutil

    runs = status()["runs"]
    victims: dict[int, psutil.Process] = {}
    for proc in runtime.worker_processes():
        victims[proc.pid] = proc
        try:
            victims.update({child.pid: child for child in proc.children(recursive=True)})
        except psutil.Error:
            continue
    runtime.stop_processes(list(victims.values()), wait_s=wait_s)
    release()
    return runs


def release() -> None:
    """Remet en file les runs dont le worker vient d'être arrêté exprès (`jobs.recover_interrupted_jobs(voluntary=True)`). Une base
    occupée ne fait pas échouer l'arrêt : le run sera alors repris comme après un plantage, au prochain démarrage."""
    path = paths.db_path()
    if not os.path.exists(path):
        return
    from patrick.tracking import jobs as jobs_db

    try:
        conn = sqlite3.connect(path, timeout=30)
        try:
            jobs_db.recover_interrupted_jobs(conn, voluntary=True)
        finally:
            conn.close()
    except sqlite3.Error as exc:
        from patrick.desktop import launcher

        launcher.log(f"runs interrompus non remis en file ({exc}) : ils le seront au prochain démarrage")
