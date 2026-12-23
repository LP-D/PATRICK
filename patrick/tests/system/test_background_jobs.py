"""`core/background.py` : une tâche par clé à la fois, avancement, erreurs, purge des anciennes."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from patrick.core import background


@dataclass
class KeyedJob(background.Job):
    key: str = ""


def _wait(job: background.Job) -> None:
    deadline = time.time() + 10
    while job.finished is None and time.time() < deadline:
        time.sleep(0.005)
    assert job.finished is not None


def _board(keep: int = 20) -> background.JobBoard[KeyedJob]:
    return background.JobBoard("essai", KeyedJob, user_errors=(LookupError,), keep=keep)


def test_a_running_job_is_returned_for_its_own_key_only():
    board, gate = _board(), threading.Event()
    first = board.start(lambda job: gate.wait(10), key="a")
    assert board.start(lambda job: None, key="a") is first
    other = board.start(lambda job: job.progress(0.5, "à moitié"), key="b")
    assert other is not first
    _wait(other)
    gate.set()
    _wait(first)
    assert (first.status, first.fraction, first.message) == ("done", 1.0, "")
    assert board.start(lambda job: None, key="a") is not first


def test_user_errors_keep_their_message_and_others_are_summarised():
    def fail(exc):
        def work(job):
            raise exc
        return work

    board = _board()
    expected, bug = board.start(fail(LookupError("fichier absent")), key="a"), board.start(fail(ZeroDivisionError("x")), key="b")
    _wait(expected)
    _wait(bug)
    assert (expected.status, expected.error) == ("error", "fichier absent")
    assert (bug.status, bug.error) == ("error", "Erreur de calcul : ZeroDivisionError: x")


def test_only_the_last_finished_jobs_are_kept_and_the_snapshot_gives_the_elapsed_time():
    board, jobs = _board(keep=2), []
    for i in range(5):
        jobs.append(board.start(lambda job: None, key=str(i)))
        _wait(jobs[-1])
    assert board.get(jobs[0].id) is None and board.get(jobs[-1].id) is jobs[-1]
    snap = background.snapshot(jobs[-1])
    assert snap["key"] == "4" and snap["status"] == "done" and snap["elapsed"] >= 0
