"""PR8 : les lignes des calculs passent par le journal, avec un niveau, et sortent sur la sortie standard au caractère près."""
from __future__ import annotations

import logging

import pytest

from patrick.core import run_log


@pytest.fixture
def log(monkeypatch):
    log = run_log.run_logger()
    level = log.level
    yield log
    log.setLevel(level)


def test_the_text_comes_out_unchanged_and_only_once(log, capsys):
    root = logging.StreamHandler()                       # un journal général déjà réglé, comme dans la passe de nuit
    logging.getLogger().addHandler(root)
    try:
        log.info("[SCAN] 100 % des plis, réglage {a} %s")
        run_log.run_logger().warning("  [WARN] é")
    finally:
        logging.getLogger().removeHandler(root)
    seen = capsys.readouterr()
    assert seen.out == "[SCAN] 100 % des plis, réglage {a} %s\n  [WARN] é\n" and seen.err == ""


def test_a_level_keeps_only_the_warnings(log, capsys):
    log.setLevel(logging.WARNING)
    log.info("détail")
    log.warning("à voir")
    assert capsys.readouterr().out == "à voir\n"
