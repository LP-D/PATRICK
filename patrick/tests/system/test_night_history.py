"""Frise des dernières nuits (VI10 du 26/11)."""
from __future__ import annotations

from patrick.system import night_history

LOG = """2026-11-23 23:00:03 ===== passage de nuit (fin : hibernate, inactivite requise : 10 min)
2026-11-23 23:00:10 == mise a jour : python -m patrick.desktop update
\x00   termine (code 0) en 12 s
predictions : 3 000 lignes de sortie
2026-11-24 00:00:00 == predictions utiles aux fonds et pilote automatique : python daily_predict.py
2026-11-24 03:00:00    termine (code 1) en 10 800 s
2026-11-24 03:23:33 == synchronisation : python -m patrick.cli sync auto
2026-11-24 03:30:48    termine (code 1) en 434 s
2026-11-24 23:00:03 ===== passage de nuit (fin : hibernate, inactivite requise : 10 min)
2026-11-24 23:00:10 == mise a jour : python -m patrick.desktop update
2026-11-24 23:00:20    termine (code 0) en 10 s
"""


def test_nights_and_their_steps_are_read_from_the_useful_lines_only(tmp_path):
    (tmp_path / "nightly.log").write_text(LOG, encoding="utf-8")
    nights = night_history.history(tmp_path)
    assert [n["started"][:10] for n in nights] == ["2026-11-23", "2026-11-24"]
    first = nights[0]["steps"]
    assert [s["name"] for s in first] == ["mise a jour", "predictions utiles aux fonds et pilote automatique", "synchronisation"]
    assert first[1]["hours"] == 3.0 and first[1]["offset_h"] > 0.9 and first[2]["failed"] is True
    assert nights[0]["total_h"] > 4.4


def test_no_log_gives_an_empty_history_and_the_fragment_says_so(tmp_path):
    from fastapi.testclient import TestClient

    from patrick.webapp.app import app
    assert night_history.history(tmp_path) == []
    assert TestClient(app).get("/fragments/night-history").status_code == 200


def _nights(tmp_path, durations, extra=""):
    text = ""
    for i, seconds in enumerate(durations):
        day = f"2026-11-{i + 1:02d}"
        text += (f"{day} 01:00:00 ===== passage de nuit (fin : none)\n{day} 01:00:00 == sauvegarde : python b.py\n"
                 f"{day} 03:00:00    termine (code 0) en {seconds} s\n")
    (tmp_path / "nightly.log").write_text(text + extra, encoding="utf-8")


def test_the_last_night_is_compared_with_the_median_of_the_others(tmp_path):
    _nights(tmp_path, [100, 200, 300, 900])
    row = night_history.phase_medians(night_history.history(tmp_path))[0]
    assert row == {"name": "sauvegarde", "seconds": 900, "median": 200, "n": 3, "ratio": 4.5, "slow": True, "cut": False}


def test_a_median_needs_three_finished_nights(tmp_path):
    _nights(tmp_path, [100, 200, 900])
    row = night_history.phase_medians(night_history.history(tmp_path))[0]
    assert row["n"] == 2 and row["median"] is None and row["ratio"] is None and row["slow"] is False


def test_an_interrupted_step_lasts_until_the_last_prediction_and_never_enters_a_median(tmp_path):
    _nights(tmp_path, [100, 200, 300], extra="2026-11-10 01:00:00 ===== passage de nuit (fin : none)\n"
                                             "2026-11-10 01:00:00 == sauvegarde : python b.py\n"
                                             "2026-11-11 01:00:00 ===== passage de nuit (fin : none)\n"
                                             "2026-11-11 01:00:00 == sauvegarde : python b.py\n2026-11-11 01:03:20    termine (code 0) en 200 s\n")
    (tmp_path / "daily_predict.log").write_text("2026-11-10 01:00:01,000 [INFO] début (pid 1) : --funds-only\n"
                                                "2026-11-10 04:00:00,000 [INFO] START target=A horizon=1 run_id=a\n", encoding="utf-8")
    nights = night_history.history(tmp_path)
    assert nights[-2]["steps"][0]["cut"] is True and nights[-2]["steps"][0]["seconds"] == 3 * 3600 and nights[-2]["total_h"] == 3.0
    assert night_history.phase_medians(nights)[0]["n"] == 3


def test_nights_survive_the_rotation_of_the_log_and_old_archives_are_read_once(tmp_path):
    import gzip

    _nights(tmp_path, [100, 200])
    with gzip.open(tmp_path / "nightly-20261130-2300.log.gz", "wt", encoding="utf-8") as f:
        f.write(LOG)
    assert [n["started"][:10] for n in night_history.history(tmp_path)] == ["2026-11-01", "2026-11-02", "2026-11-23", "2026-11-24"]
    (tmp_path / "nightly-20261130-2300.log.gz").unlink()
    (tmp_path / "nightly.log").write_text("2026-12-01 01:00:00 ===== passage de nuit (fin : none)\n", encoding="utf-8")
    assert [n["started"][:10] for n in night_history.history(tmp_path)][-3:] == ["2026-11-23", "2026-11-24", "2026-12-01"]


def test_a_step_that_overran_the_next_night_stops_where_that_night_begins(tmp_path):
    (tmp_path / "nightly.log").write_text(
        "2026-12-13 23:00:00 ===== passage de nuit (fin : none)\n2026-12-14 09:00:00 == autres predictions : python d.py\n"
        "2026-12-14 23:00:00 ===== passage de nuit (fin : none)\n2026-12-14 23:00:00 == sauvegarde : python b.py\n", encoding="utf-8")
    (tmp_path / "daily_predict.log").write_text(
        "2026-12-14 09:00:05,000 [INFO] début (pid 1) : --skip-funds\n2026-12-14 23:00:40,000 [INFO] START target=A horizon=1 run_id=a\n"
        "2026-12-14 23:00:51,000 [INFO] début (pid 2) : --funds-only\n", encoding="utf-8")
    step = night_history.history(tmp_path)[0]["steps"][0]
    assert step["cut"] is True and step["seconds"] == 14 * 3600
