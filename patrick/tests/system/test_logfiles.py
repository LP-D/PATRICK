"""Rotation des journaux à l'ouverture (`patrick.system.logfiles`) : au 30/11/2026, `serve-stable.log` pesait 272 Mo,
`serve-stable.log.err` 93 Mo et `backups/backup.log` 710 Mo, jamais tournés."""
from __future__ import annotations

from patrick.system import logfiles


def test_a_large_log_becomes_dot_one_and_a_small_one_is_left_alone(tmp_path):
    log = tmp_path / "x.log"
    log.write_bytes(b"a" * 100)
    assert logfiles.rotate_if_large(log, max_bytes=1000) is False and log.exists()
    log.write_bytes(b"b" * 2000)
    (tmp_path / "x.log.1").write_bytes(b"ancien")
    assert logfiles.rotate_if_large(log, max_bytes=1000) is True
    assert not log.exists() and (tmp_path / "x.log.1").read_bytes() == b"b" * 2000      # l'ancien `.1` est remplacé


def test_a_missing_log_is_not_an_error(tmp_path):
    assert logfiles.rotate_if_large(tmp_path / "absent.log") is False


def test_tail_reads_only_the_end(tmp_path):
    log = tmp_path / "err.log"
    log.write_text("".join(f"ligne {i}\n" for i in range(100_000)), encoding="utf-8")
    assert logfiles.tail_text(log, lines=2, max_bytes=200) == "ligne 99998\nligne 99999"
    assert logfiles.tail_text(tmp_path / "absent.log") == ""
