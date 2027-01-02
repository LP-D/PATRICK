"""Une seule aide d'écriture (`core/atomic.py`) : jamais de fichier à moitié écrit, jamais de fichier provisoire oublié."""
from __future__ import annotations

import os
import threading

import pytest

from patrick.core import atomic


def test_a_failed_write_leaves_the_old_file_and_no_leftover(tmp_path):
    path = tmp_path / "sous" / "état.json"
    atomic.write_json(path, {"clé": "é"}, ensure_ascii=False)
    assert path.read_bytes() == '{"clé": "é"}'.encode()

    def cut(tmp):
        tmp.write_text("moit", encoding="utf-8")
        raise OSError("disque plein")
    with pytest.raises(OSError, match="disque plein"):
        atomic.write(path, cut)
    assert path.read_bytes() == '{"clé": "é"}'.encode() and [p.name for p in path.parent.iterdir()] == [path.name]


def test_a_file_read_elsewhere_is_retried(tmp_path, monkeypatch):
    real, refused = os.replace, []

    def busy(src, dst):
        if len(refused) < 3:
            refused.append(dst)
            raise PermissionError("ouvert ailleurs")
        real(src, dst)
    monkeypatch.setattr(atomic.os, "replace", busy)
    monkeypatch.setattr(atomic.time, "sleep", lambda s: None)
    atomic.write_text(tmp_path / "a.txt", "ligne\n")
    assert (tmp_path / "a.txt").read_bytes() == b"ligne\n" and len(refused) == 3

    def never(src, dst):
        raise PermissionError("ouvert ailleurs")
    monkeypatch.setattr(atomic.os, "replace", never)
    with pytest.raises(PermissionError):
        atomic.write_text(tmp_path / "a.txt", "autre")
    assert (tmp_path / "a.txt").read_bytes() == b"ligne\n" and len(list(tmp_path.iterdir())) == 1


def test_two_writers_never_mix(tmp_path):
    path, errors = tmp_path / "a.txt", []

    def many(letter):
        try:
            for _ in range(30):
                atomic.write_text(path, letter * 5000)
        except OSError as exc:
            errors.append(exc)
    threads = [threading.Thread(target=many, args=(c,)) for c in "ab"]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors and path.read_text(encoding="utf-8") in ("a" * 5000, "b" * 5000)
