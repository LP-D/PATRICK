"""PATRICK ouvert sans run à finir : redémarrage automatique sur la nouvelle version, quand personne ne s'en sert.

Entre deux runs, c'est le worker qui s'en charge (`system/worker.py`) ; à la fermeture de la fenêtre, le lanceur (`desktop/launcher.py`).
Reste le serveur ouvert toute la journée, file vide ou run en pause : un fil le vérifie chaque minute et lance l'assistant de relance si
une version validée attend (`desktop.update.RestartWatch`), après dix minutes sans page ouverte ni action. Un run en pause est remis en
file avec sa pause : il attend toujours « Reprendre » après le redémarrage.

Ne fait rien sur une installation isolée, ni si ce serveur n'est pas celui de l'application (autre port, `uvicorn` lancé à la main) :
l'assistant rouvrirait l'application à sa place. Attend aussi la fin de la passe de prédictions de ce serveur : la couper ferait refaire
des heures de calcul pour une mise à jour qui n'est pas pressée.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import threading

from patrick.desktop import prefs, runtime, training, update
from patrick.system import priority

logger = logging.getLogger(__name__)

POLL_S = 60.0
IDLE_S = 10 * 60.0

_stop = threading.Event()


def _predictions_running() -> bool:
    from patrick.live import refresh

    state = refresh.read_pass_state()
    return bool(state.get("running")) and state.get("pid") == os.getpid()


def restart_now(watch: update.RestartWatch) -> bool:
    """Le moment est-il venu de redémarrer ? Les questions gratuites d'abord, GitHub ensuite, les processus du PC en dernier."""
    if priority.unused_for() < IDLE_S or watch.due() is None or _predictions_running():
        return False
    work = training.status()
    if work["state"] == training.RUNNING or (work["state"] != training.PAUSED and work["queued"]):
        return False                                   # un run se calcule ou va partir : le worker mettra à jour entre deux runs
    return update.auto_blocker() is None


def _watch_loop() -> None:
    from patrick.webapp.routes.settings import spawn_relaunch

    watch = update.RestartWatch()                      # maintenant : la version chargée par ce serveur
    if _stop.wait(POLL_S):                             # le port ne s'ouvre qu'une fois le démarrage fini
        return
    if os.getpid() not in runtime.listening_pids(prefs.get_port()):
        logger.info("mise à jour automatique inactive : ce serveur n'est pas celui de l'application")
        return
    while not _stop.wait(POLL_S):
        try:
            if restart_now(watch):
                logger.info("nouvelle version prête et PATRICK inutilisé : redémarrage")
                spawn_relaunch(do_update=True)
                return
        except (OSError, sqlite3.Error):
            logger.warning("vérification des mises à jour impossible", exc_info=True)


def start() -> bool:
    """Lance le fil de surveillance ; False s'il n'a pas lieu d'être."""
    if not update.auto_enabled():
        return False
    threading.Thread(target=_watch_loop, name="patrick-auto-update", daemon=True).start()
    return True
