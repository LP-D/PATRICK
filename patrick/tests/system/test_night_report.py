"""Bilan d'une nuit (IM23, AM22), compte à rebours vers l'heure limite (AF32) et changement d'heure (CO27)."""
from __future__ import annotations

import datetime as dt
import json
import os
from zoneinfo import ZoneInfo

import pytest

from patrick.system import night_history, night_report
from patrick.system import night_status as ns

PARIS = ZoneInfo("Europe/Paris")
STOP = "--stop-at 2026-12-22T21:30:00+01:00"

NIGHTLY = """2026-12-20 23:00:03 ===== passage de nuit (fin : hibernate, inactivite requise : 10 min)
2026-12-20 23:00:10 == mise a jour : python -m patrick.desktop update
2026-12-20 23:00:20    termine (code 0) en 10 s
2026-12-20 23:00:20 == predictions utiles aux fonds et pilote automatique : python daily_predict.py --funds-only --funds-stamp x.json
2026-12-21 05:00:20    termine (code 1) en 21 600 s
2026-12-21 05:00:20 == synchronisation : python -m patrick.cli sync auto
2026-12-21 05:01:20    termine (code 0) en 60 s
2026-12-21 05:01:20 == autres predictions : python daily_predict.py --skip-funds --stop-at 2026-12-21T21:30:00+01:00
2026-12-21 21:33:20    termine (code 1) en 59 520 s
2026-12-21 21:33:21 == fin : le PC reste allume
2026-12-21 23:00:03 ===== passage de nuit (fin : hibernate, inactivite requise : 10 min)
2026-12-21 23:00:10 == mise a jour : python -m patrick.desktop update
2026-12-21 23:00:20    termine (code 0) en 10 s
2026-12-21 23:00:20 == predictions utiles aux fonds et pilote automatique : python daily_predict.py --funds-only --funds-stamp x.json
2026-12-22 05:00:20    termine (code 1) en 21 600 s
2026-12-22 05:00:20 == synchronisation : python -m patrick.cli sync auto
2026-12-22 05:01:20    termine (code {sync}) en 60 s
2026-12-22 05:01:20 == autres predictions : python daily_predict.py --skip-funds """ + STOP + "\n"
END = "2026-12-22 21:33:20    termine (code 1) en 59 520 s\n2026-12-22 21:33:21 == fin : le PC reste allume\n"

FUNDS = """2026-12-21 23:00:25,000 [INFO] début (pid 1) : --funds-only --funds-stamp x.json
2026-12-21 23:00:26,000 [INFO] 7 (ticker, horizon) exploitable(s) trouvé(s)
2026-12-21 23:09:00,000 [INFO] 2 prédiction(s) utiles aux fonds d'abord, 5 ensuite
2026-12-21 23:10:00,000 [INFO] START target=AAA horizon=1 run_id=a1
2026-12-21 23:11:00,000 [INFO] OK    target=AAA horizon=1 run_id=a1 y_pred=1
2026-12-21 23:11:00,000 [INFO] START target=BBB horizon=1 run_id=b1
2026-12-21 23:12:00,000 [ERROR] FAIL  target=BBB horizon=1 run_id=b1
"""
REST = """2026-12-22 05:01:25,000 [INFO] début (pid 2) : --skip-funds """ + STOP + """
2026-12-22 05:02:00,000 [INFO] 2 prédiction(s) utiles aux fonds d'abord, 5 ensuite
2026-12-22 05:30:00,000 [INFO] START target=CCC horizon=1 run_id=c1
2026-12-22 05:31:00,000 [INFO] OK    target=CCC horizon=1 run_id=c1 y_pred=1
2026-12-22 05:31:00,000 [INFO] START target=CT=F horizon=1 run_id=ct
2026-12-22 05:31:30,000 [WARNING] SKIP  target=CT=F horizon=1 run_id=ct : historique tronqué
"""
STOPPED = """2026-12-22 21:30:20,000 [WARNING] Heure limite atteinte (22/12 21:30) : 3 prédiction(s) reportée(s) à la prochaine passe, où les plus en retard passent en premier.
2026-12-22 21:33:10,000 [WARNING] Heure limite atteinte : 124 challenger(s) en ombre reporté(s) à la prochaine passe
2026-12-22 21:33:10,000 [INFO] Challengers en ombre : 0 signal(aux), 0 échec(s), 124 reporté(s)
"""


@pytest.fixture(autouse=True)
def _paris(monkeypatch):
    monkeypatch.setattr(ns, "TZ", PARIS)


def _at(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text).replace(tzinfo=PARIS)


def _night(tmp_path, *, end=END, predict=FUNDS + REST + STOPPED, sync=0, stamp="2026-12-22", written="2026-12-22T21:33:21"):
    log = tmp_path / "nightly.log"
    log.write_text(NIGHTLY.format(sync=sync) + end, encoding="utf-8")
    (tmp_path / "daily_predict.log").write_text(predict, encoding="utf-8")
    if stamp:
        (tmp_path / "funds-cycle.json").write_text(json.dumps({"day": stamp}), encoding="utf-8")
    for path in tmp_path.iterdir():
        os.utime(path, (_at(written).timestamp(),) * 2)
    return tmp_path


def _kinds(report):
    return [i["kind"] for i in report["issues"]]


def test_the_report_counts_what_was_done_skipped_and_deferred(tmp_path):
    report = night_report.build(_night(tmp_path), _at("2026-12-22T22:00"))

    assert report["funds"] == {"total": 2, "ok": 1, "failed": 1, "skipped": 0, "paused": 0, "up_to_date": 0, "done": 2, "deferred": 0}
    assert report["rest"] == {"total": 5, "ok": 1, "failed": 0, "skipped": 1, "paused": 0, "up_to_date": 0, "done": 2, "deferred": 3}
    assert report["shadows"] == {"ok": 0, "failed": 0, "deferred": 124, "up_to_date": 0, "paused": 0}
    assert _kinds(report) == ["models_failed", "models_deferred", "shadows_deferred"]
    assert report["next_at"] == "2026-12-22T23:00" and report["running"] is False


def test_an_interrupted_night_says_where_it_stopped_what_was_missed_and_when_it_resumes(tmp_path):
    cut = NIGHTLY.format(sync=0).split("2026-12-22 05:00:20    termine")[0]
    _night(tmp_path, stamp=None, written="2026-12-21T23:12:00")
    (tmp_path / "nightly.log").write_text(cut, encoding="utf-8")
    (tmp_path / "daily_predict.log").write_text(FUNDS, encoding="utf-8")
    os.utime(tmp_path / "nightly.log", (_at("2026-12-21T23:12:00").timestamp(),) * 2)

    report = night_report.build(tmp_path, _at("2026-12-22T09:00"))

    assert report["status"] == "failed"
    cut_issue = report["issues"][0]
    assert cut_issue["kind"] == "cut" and cut_issue["step"].startswith("predictions utiles") and cut_issue["at"] == "2026-12-21T23:12"
    assert "funds_missed" in _kinds(report)
    missed = next(i for i in report["issues"] if i["kind"] == "steps_missed")
    assert missed["steps"] == ["synchronisation", "autres predictions"]
    assert report["next_at"] == "2026-12-22T23:00"


def test_a_failed_side_step_is_listed_with_its_code(tmp_path):
    report = night_report.build(_night(tmp_path, sync=3), _at("2026-12-22T22:00"))
    assert report["status"] == "partial"
    assert {"kind": "step_failed", "step": "synchronisation", "code": 3} in report["issues"]


def test_the_countdown_gives_the_time_left_the_share_left_and_what_will_not_fit(tmp_path):
    folder = _night(tmp_path, end="", predict=FUNDS + REST, written="2026-12-22T05:31:30")
    report = night_report.build(folder, _at("2026-12-22T05:32"))
    left = night_report.countdown(report, _at("2026-12-22T05:32"))

    assert report["running"] is True and left["deadline"] == "2026-12-22T21:30"
    assert left["seconds_left"] == 57480 and left["total"] == 5 and left["left"] == 3 and left["share_left"] == 0.6
    assert left["will_defer"] == 0                                       # une minute par modèle : les trois tiennent largement
    late = night_report.countdown(report, _at("2026-12-22T21:29"))
    assert late["will_defer"] == 3


def test_no_countdown_when_no_night_is_running(tmp_path):
    report = night_report.build(_night(tmp_path), _at("2026-12-22T22:00"))
    assert night_report.countdown(report, _at("2026-12-22T22:00")) is None


def test_no_log_gives_an_unknown_report(tmp_path):
    report = night_report.build(tmp_path, _at("2026-12-22T22:00"))
    assert report["status"] == "unknown" and report["issues"] == [] and night_report.lines(report) == ["Aucun journal de nuit sur ce PC."]


def test_the_text_says_what_why_and_when(tmp_path):
    text = "\n".join(night_report.lines(night_report.build(_night(tmp_path, sync=3), _at("2026-12-22T22:00"))))
    assert "3 modèle(s) reporté(s)" in text and "heure limite" in text and "22/12 à 23:00" in text and "synchronisation" in text


def test_the_command_prints_the_report(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from patrick.cli import app
    result = CliRunner().invoke(app, ["explain-night", "--runs-dir", str(_night(tmp_path))])
    assert result.exit_code == 0 and "Modèles des fonds : 2 sur 2" in result.output and "synchronisation : 1 min" in result.output


# --- CO27 : changement d'heure pendant la nuit --------------------------------------------------------------------------

@pytest.mark.parametrize(("started", "expected", "hours"), [
    ("2026-10-24T23:00", "2026-10-25T21:30:00+01:00", 23.5),             # heure d'hiver : une heure de plus
    ("2027-03-27T23:00", "2027-03-28T21:30:00+02:00", 21.5),             # heure d'été : une heure de moins
    ("2026-12-22T23:00", "2026-12-23T21:30:00+01:00", 22.5),
    ("2026-12-23T02:00", "2026-12-23T21:30:00+01:00", 19.5),             # lancée à la main dans la nuit : le jour même
    ("2026-12-23T10:00", "2026-12-24T21:30:00+01:00", 35.5),             # moins de 12 h avant 21 h 30 : le lendemain
])
def test_the_deadline_stays_at_half_past_nine_local_time_across_a_clock_change(started, expected, hours):
    limit = ns.deadline(_at(started))
    assert limit.isoformat() == expected
    assert (limit.astimezone(dt.UTC) - _at(started).astimezone(dt.UTC)).total_seconds() / 3600 == hours


def test_a_step_that_crosses_a_clock_change_keeps_its_real_duration(tmp_path):
    (tmp_path / "nightly.log").write_text(
        "2026-10-24 23:00:00 ===== passage de nuit (fin : none)\n"
        "2026-10-24 23:00:00 == autres predictions : python d.py\n"
        "2026-10-25 05:00:00    termine (code 0) en 21 600 s\n", encoding="utf-8")           # sept heures réelles, six à la montre
    step = night_history.history(tmp_path)[0]["steps"][0]
    assert step["seconds"] == 7 * 3600


# --- état de la nuit --------------------------------------------------------------------------------------------------

def test_a_fund_phase_that_died_without_its_stamp_is_a_failure(tmp_path):
    """Le script efface le marqueur au début de chaque nuit : code 1 sans marqueur = arrêt avant le cycle, pas « des prédictions en échec »."""
    assert ns.night_status(_night(tmp_path, stamp=None), _at("2026-12-22T22:00"))["status"] == "failed"


def test_a_night_cut_after_the_fund_cycle_is_partial(tmp_path):
    folder = _night(tmp_path, end="", written="2026-12-22T08:00:00")
    out = ns.night_status(folder, _at("2026-12-22T12:00"))
    assert out["status"] == "partial" and out["interrupted_step"] == "autres predictions" and out["failed_steps"] == ["autres predictions"]


def test_the_end_of_night_summary_is_not_told_that_the_night_is_still_running(tmp_path):
    """`notify-night` s'exécute après la dernière étape et avant la ligne « == fin » : la nuit paraissait en cours, rien n'était signalé."""
    end = END.splitlines(keepends=True)[0]
    folder = _night(tmp_path, end=end, sync=3)
    assert ns.night_status(folder, _at("2026-12-22T21:33:25"))["status"] == "partial"


# --- groupe 4 : modèles en pause, étapes annexes en échec, durée d'un modèle ---------------------------------------------

EXTRA = """2026-12-22 05:32:00,000 [INFO] EN PAUSE target=DDD horizon=1 run_id=d1 : 5 jours d'échec ou plus, un essai tous les 3 jours
2026-12-22 05:33:00,000 [INFO] À JOUR target=EEE n=1
2026-12-22 05:40:00,000 [INFO] Challengers en ombre : 1 signal(aux), 2 échec(s), 0 reporté(s), 7 déjà à jour, 3 en pause
2026-12-22 05:41:00,000 [ERROR] ÉTAPE EN ÉCHEC step=signal regroupé : OperationalError: database is locked
"""


def test_paused_models_and_failed_annex_steps_are_part_of_the_report(tmp_path):
    report = night_report.build(_night(tmp_path, predict=FUNDS + REST + EXTRA), _at("2026-12-22T22:00"))
    assert (report["rest"]["paused"], report["rest"]["up_to_date"], report["rest"]["done"]) == (1, 1, 4)
    assert report["shadows"] == {"ok": 1, "failed": 2, "deferred": 0, "up_to_date": 7, "paused": 3}
    assert {"kind": "annex_failed", "steps": ["signal regroupé"]} in report["issues"]
    text = "\n".join(night_report.lines(report))
    assert "signal regroupé" in text and "1 en pause" in text


def test_the_duration_of_a_model_comes_from_the_log(tmp_path):
    from patrick.live import plan
    begun = dt.datetime.fromisoformat("2026-12-22T05:30")
    lines = ["2026-12-22 05:01:25,000 [INFO] début (pid 2) : --skip-funds\n"]
    for i in range(30):
        lines.append(f"{begun + dt.timedelta(seconds=40 * i)},000 [INFO] START target=A horizon=1 run_id=r{i}\n")
        lines.append(f"{begun + dt.timedelta(seconds=40 * (i + 1))},000 [INFO] OK    target=A horizon=1 run_id=r{i} y_pred=1\n")
    (tmp_path / "daily_predict.log").write_text("".join(lines), encoding="utf-8")
    assert plan.seconds_per_model(tmp_path) == 40.0
    assert plan.seconds_per_model(tmp_path / "vide") is None


def test_the_simulation_command_prints_the_plan_and_computes_nothing(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from patrick.cli import app
    from patrick.live import plan
    seen = {}
    part = {"total": 3, "models": [{"run_id": "a1", "target": "AAA", "horizon": 1, "late": True}], "up_to_date": 1, "paused": 1, "deferred": 0}
    monkeypatch.setattr(plan, "simulate", lambda db_path=None, **kw: seen.update(kw) or {
        "funds": part, "rest": {**part, "deferred": 4}, "shadows": {"n": 2, "deferred": 1}, "seconds": 7200.0, "ends_at": _at("2026-12-23T01:00")})
    result = CliRunner().invoke(app, ["simulate-night", "--start", "2026-12-22T23:00", "--seconds", "30", "--list"])
    assert result.exit_code == 0, result.output
    assert seen["seconds_per_model"] == 30.0 and seen["stop_at"] == ns.deadline(seen["now"])
    assert "Modèles des fonds : 1 à calculer sur 3" in result.output and "4 reporté(s)" in result.output and "2,0 h" in result.output
    assert "AAA h1" in result.output
