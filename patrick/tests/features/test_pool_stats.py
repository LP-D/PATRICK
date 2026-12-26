"""OP3 : taux de réussite du cache de variables, cumulé sur 30 jours."""
from __future__ import annotations

import os
import time
from datetime import timedelta

import pandas as pd
import pytest

from patrick.core.clock import utc_now
from patrick.features import pool_cache, pool_stats

COUNTS = {"base": {"hits": 1, "misses": 3, "compute_s": 60.0, "late_hits": 0}}


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    pool_cache.take_stats()


def test_counters_add_up_over_thirty_days_only():
    now = utc_now()
    assert pool_stats.record("worker", COUNTS, now - timedelta(days=31))
    assert pool_stats.record("worker", COUNTS, now - timedelta(days=2))
    assert pool_stats.record("passe", COUNTS, now)
    assert pool_stats.summary(now=now) == {"base": {"hits": 2, "misses": 6, "late_hits": 0, "compute_s": 120.0, "rate": 0.25}}


def test_nothing_measured_writes_nothing_and_says_so():
    assert pool_stats.take_and_record("worker") == "" and not pool_stats.stats_file().exists()
    assert "pas encore mesurée" in pool_stats.report_lines()[0]


def test_a_cut_line_is_skipped():
    pool_stats.record("worker", COUNTS)
    with open(pool_stats.stats_file(), "a", encoding="utf-8") as f:
        f.write('{"at": "2026-12-2\n[]\n')
    assert pool_stats.summary()["base"]["hits"] == 1


def test_an_unwritable_file_never_raises(monkeypatch):
    def refuse(*a, **k):
        raise pool_stats.interprocess_lock.LockTimeout("occupé")

    monkeypatch.setattr(pool_stats.interprocess_lock, "file_lock", refuse)
    assert pool_stats.record("worker", COUNTS) is False


def test_a_long_file_is_trimmed(monkeypatch):
    monkeypatch.setattr(pool_stats, "_TRIM_BYTES", 10)
    pool_stats.record("worker", COUNTS, utc_now() - timedelta(days=200))
    pool_stats.record("worker", COUNTS)
    assert len(pool_stats.stats_file().read_text(encoding="utf-8").splitlines()) == 1


def test_a_pool_read_after_more_than_a_day_is_counted_apart():
    raw = pd.DataFrame({"A": [1.0, 2.0]}, index=pd.bdate_range("2020-01-01", periods=2))

    def ask():
        return pool_cache.cached("base", raw, {}, lambda: raw * 2)

    ask()
    ask()
    old = time.time() - 2 * 86400
    os.utime(pool_cache._path(pool_cache.cache_key("base", raw, {})), (old, old))
    ask()
    line = pool_stats.take_and_record("passe")
    assert line.startswith("pools de variables, base : 2 lus / 1 calculés")
    total = pool_stats.summary()["base"]
    assert (total["hits"], total["misses"], total["late_hits"]) == (2, 1, 1)
    assert "67% (2 lus, dont 1 après plus d'un jour" in pool_stats.report_lines()[0].replace(" %", "%")
