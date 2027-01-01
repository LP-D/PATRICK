"""Modules chargés à la demande (`core/lazy.py`) par plusieurs fils à la fois."""
from __future__ import annotations

import sys
import threading

from patrick.core.lazy import lazy_module


def test_two_modules_never_load_at_the_same_time(tmp_path, monkeypatch):
    """01/01/2027, `/volatilite` : deux sections lisaient chacune un module qui charge scipy. Chaque module avait son verrou, Python voyait un blocage croisé
    dans scipy (`_DeadlockError`) et une section répondait 500."""
    (tmp_path / "pat_journal.py").write_text("lines = []\n", encoding="utf-8")
    for name in ("pat_a", "pat_b"):
        (tmp_path / f"{name}.py").write_text("import time, pat_journal\npat_journal.lines.append('début')\ntime.sleep(0.2)\npat_journal.lines.append('fin')\nx = 1\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    threads = [threading.Thread(target=getattr, args=(lazy_module(name), "x")) for name in ("pat_a", "pat_b")]
    [t.start() for t in threads]
    [t.join() for t in threads]
    try:
        assert sys.modules["pat_journal"].lines == ["début", "fin", "début", "fin"]
    finally:
        for name in ("pat_journal", "pat_a", "pat_b"):
            sys.modules.pop(name, None)


def test_a_lazy_module_may_load_another(tmp_path, monkeypatch):
    (tmp_path / "pat_in.py").write_text("x = 2\n", encoding="utf-8")
    (tmp_path / "pat_out.py").write_text("from patrick.core.lazy import lazy_module\ny = lazy_module('pat_in').x\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    try:
        assert lazy_module("pat_out").y == 2
    finally:
        for name in ("pat_in", "pat_out"):
            sys.modules.pop(name, None)
