"""Calculs de quelques secondes à une minute lancés dans un fil du serveur, avec un avancement lisible par la page.

Trop longs pour la requête qui les lance, trop courts pour la file de jobs des entraînements (qui survit au serveur). L'état vit en mémoire ;
c'est à la fonction exécutée d'écrire son résultat sur disque. Utilisé par `placements/jobs.py` et `strategylab/jobs.py`.
"""
from __future__ import annotations

import logging
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Generic, TypeVar

log = logging.getLogger(__name__)


@dataclass
class Job:
    id: str
    status: str = "running"          # running | done | error
    fraction: float = 0.0
    message: str = ""
    error: str | None = None
    started: float = 0.0
    finished: float | None = None

    def progress(self, fraction: float, message: str) -> None:
        self.fraction, self.message = float(fraction), message


J = TypeVar("J", bound=Job)


class JobBoard(Generic[J]):
    """Tâches d'un laboratoire : lance un fil par tâche, garde les `keep` dernières terminées.

    `user_errors` : les exceptions dont le message s'adresse à l'utilisateur ; toute autre est journalisée et résumée."""

    def __init__(self, name: str, job_type: type[J], *, user_errors: tuple[type[Exception], ...], keep: int = 20) -> None:
        self.name = name
        self._job_type = job_type
        self._user_errors = user_errors
        self._keep = keep
        self._jobs: dict[str, J] = {}
        self._lock = threading.Lock()

    def start(self, work: Callable[[J], None], **fields) -> J:
        """Lance `work(job)`, ou renvoie la tâche en cours qui a déjà ces `fields` (sans `fields` : n'importe quelle tâche en cours)."""
        with self._lock:
            for job in self._jobs.values():
                if job.status == "running" and all(getattr(job, k) == v for k, v in fields.items()):
                    return job
            job = self._job_type(id=secrets.token_hex(6), started=time.time(), **fields)
            self._jobs[job.id] = job
            finished = sorted((j for j in self._jobs.values() if j.status != "running"), key=lambda j: j.started)
            for old in finished[:-self._keep]:
                del self._jobs[old.id]
        threading.Thread(target=self._run, args=(job, work), name=f"{self.name}-{job.id}", daemon=True).start()
        return job

    def get(self, job_id: str) -> J | None:
        return self._jobs.get(job_id)

    def _run(self, job: J, work: Callable[[J], None]) -> None:
        try:
            work(job)
            job.status, job.fraction, job.message = "done", 1.0, ""
        except self._user_errors as exc:
            job.status, job.error = "error", str(exc)
        except Exception as exc:
            log.exception("tâche %s en échec", self.name)
            job.status, job.error = "error", f"Erreur de calcul : {type(exc).__name__}: {exc}"
        finally:
            job.finished = time.time()


def snapshot(job: Job) -> dict:
    """État d'une tâche pour la page, avec le temps écoulé en secondes."""
    return {**asdict(job), "elapsed": round((job.finished or time.time()) - job.started, 1)}
