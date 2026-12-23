"""Deux passes de nuit en même temps (OP15, 23/12/2026). DÉSACTIVÉ tant que ce n'est pas réglé.

Mesure sur données figées (3 modèles de KO, PC occupé à 73-94 %) : une passe seule met 47 à 70 s quel que soit le nombre de processus internes
(1, 2 ou 4), parce que l'essentiel du calcul se fait sur un cœur ; deux passes ensemble en font deux fois plus en 51 s. Sur une même base, 6 modèles
de KO et MC.PA : 74 s à deux contre 118 s seule, sans doublon, lignes identiques au bit près. Il fallait donc une seconde PASSE, pas plus de processus dans la première.

Réglage de ce PC `night_passes` (page Santé) : 1 (défaut) ou 2. La seconde reçoit la même liste, dans le même ordre ; les verrous par actif de
l'ADR 0050 (`refresh._reserved`) les empêchent de calculer deux fois la même chose, comme entre la nuit et l'application. Elle ne fait que des
prédictions : ni fonds, ni ombres, ni promotions, ni vues. Son journal est à part (`daily_predict-2.log`) ; la première compte ses modèles
comme « déjà à jour ».

La mémoire décide : une passe occupe jusqu'à 1,8 Go (mesuré). Sous `START_FREE` libres, la seconde ne part pas ; sous `KEEP_FREE` en cours de
route, elle finit son modèle et s'en va."""
from __future__ import annotations

import contextlib
import datetime as dt
import logging
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from subprocess import DEVNULL, Popen, TimeoutExpired

import psutil

from patrick.core import settings

logger = logging.getLogger(__name__)

KEY = "night_passes"
START_FREE = 5 * 1024**3                 # deux passes au plus haut (3,6 Go) et une réserve
KEEP_FREE = int(1.5 * 1024**3)
END_WAIT = dt.timedelta(minutes=30)      # le dernier modèle de la seconde, une fois la première finie
FAR = dt.timedelta(days=365)


def passes() -> int:
    return 2 if str(settings.load().get(KEY) or "") == "2" else 1


def set_passes(value) -> int:
    settings.save({KEY: 2 if str(value) == "2" else None})
    return passes()


def free_bytes() -> int:
    return psutil.virtual_memory().available


def memory_clock(stop_at: dt.datetime) -> Callable[[], dt.datetime]:
    """L'heure pour `run_daily_predictions(stop_at=…, clock=…)`, qui la lit entre deux modèles : l'heure limite, définitivement, dès que la
    mémoire libre passe sous `KEEP_FREE`."""
    leaving = False

    def clock() -> dt.datetime:
        nonlocal leaving
        if not leaving and free_bytes() < KEEP_FREE:
            leaving = True
            logger.warning("Seconde passe arrêtée : il reste moins de %.1f Go de mémoire libre.", KEEP_FREE / 1024**3)
        return stop_at if leaving else dt.datetime.now(dt.UTC)
    return clock


@contextlib.contextmanager
def beside(script: str, arguments: list[str], log_file: str | None) -> Iterator[None]:
    """Lance `script … --helper` pendant le bloc et attend sa fin. Rien si le réglage ou la mémoire ne le permettent pas ; un échec de
    lancement laisse la passe seule."""
    process = _start(script, arguments, log_file) if passes() == 2 else None
    try:
        yield
    finally:
        if process is not None:
            try:
                code = process.wait(timeout=END_WAIT.total_seconds())
                if code:
                    logger.warning("ÉTAPE EN ÉCHEC step=seconde passe : code %s, détail dans son journal (suffixe -2)", code)
            except TimeoutExpired:
                logger.warning("ÉTAPE EN ÉCHEC step=seconde passe : pid %d encore en cours après %s, arrêtée.", process.pid, END_WAIT)
                process.kill()


def _start(script: str, arguments: list[str], log_file: str | None):
    free = free_bytes()
    if free < START_FREE:
        logger.info("Une seule passe : %.1f Go de mémoire libre, il en faut %.0f pour deux.", free / 1024**3, START_FREE / 1024**3)
        return None
    command = [sys.executable, script, "--helper", *arguments]
    if log_file:
        path = Path(log_file)
        command += ["--log-file", str(path.with_name(f"{path.stem}-2{path.suffix}"))]
    try:
        process = Popen(command, stdout=DEVNULL, stderr=DEVNULL)
    except OSError as exc:
        logger.warning("ÉTAPE EN ÉCHEC step=seconde passe : %s", exc)
        return None
    logger.info("Seconde passe lancée (pid %d), %.1f Go de mémoire libre.", process.pid, free / 1024**3)
    return process
