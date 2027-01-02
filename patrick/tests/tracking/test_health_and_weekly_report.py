"""Page « Santé » (`tracking/health.py`) et rapport hebdomadaire (`tracking/weekly_report.py`)."""
from __future__ import annotations

import datetime as dt
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from test_fund_selection import World

from patrick.live import refresh as live_refresh
from patrick.tracking import champions, health, relaunch_stats, weekly_report
from patrick.tracking import db as trackdb
from patrick.webapp.app import app

NOW = datetime(2026, 11, 16, 9, 0, tzinfo=UTC)          # un lundi
SCHTASKS = (
    '"PC","\\Patrick-DailyPredict","16/11/2026 21:05:00","Prêt","Interactif","15/11/2026 21:05:01","0","Léon"\r\n'
    '"PC","\\PATRICK-SauvegardeBase","16/11/2026 22:30:00","Prêt","Interactif","15/11/2026 22:30:01","267014","Léon"\r\n'
    '"PC","\\Microsoft\\Windows\\Autre","N/A","Prêt","Interactif","N/A","0","SYSTEM"\r\n')


@pytest.fixture(autouse=True)
def _no_remembered_tasks(monkeypatch):
    """La liste des tâches est gardée dix minutes par le processus : un test ne doit pas hériter de celles du vrai planificateur."""
    monkeypatch.setattr(health, "_task_paths", None)
    monkeypatch.setattr(health, "_discovery", None)


def _fake_run(stdout, calls=None):
    """`schtasks` : la liste sans détail (nom, prochaine exécution, état), puis le détail de la seule tâche demandée par `/TN`."""
    text = stdout.decode("cp850") if isinstance(stdout, bytes) else stdout

    def run(command, **_kwargs):
        if calls is not None:
            calls.append(command)
        lines = text.splitlines(keepends=True)
        if "/TN" in command:
            wanted = command[command.index("/TN") + 1]
            lines = [line for line in lines if line.split('","')[1] == wanted]
        else:
            assert "/V" not in command, "le détail de toutes les tâches de Windows prend 6 à 14 s"
            lines = ['"' + '","'.join(line.split('","')[1:4]) + '"\r\n' for line in lines]
        out = "".join(lines)
        return SimpleNamespace(returncode=0, stdout=out.encode("cp850") if isinstance(stdout, bytes) else out)
    return run


def _by_key(items):
    return {c["key"]: c for c in items}


def test_scheduled_tasks_keep_only_the_platforms_and_flag_a_failed_one():
    tasks = health.scheduled_tasks(_fake_run(SCHTASKS.encode("cp850")))
    assert [(t["name"], t["last_result"]) for t in tasks] == [("Patrick-DailyPredict", "0"), ("PATRICK-SauvegardeBase", "267014")]
    assert health._tasks(_fake_run(SCHTASKS))["status"] == "warning"                       # la sauvegarde a été interrompue
    assert health._tasks(_fake_run(SCHTASKS.replace("267014", "0")))["status"] == "ok"

    def missing(*args, **kwargs):
        raise OSError("schtasks absent")
    assert health.scheduled_tasks(missing) == [] and health._tasks(missing)["status"] == "unknown"


def test_known_tasks_are_asked_by_name_and_the_others_found_in_the_background(monkeypatch):
    calls = []
    monkeypatch.setattr(health.subprocess, "run", _fake_run(SCHTASKS, calls))

    assert [t["name"] for t in health.scheduled_tasks()] == ["Patrick-DailyPredict"]          # sans attendre la liste de Windows
    health._discovery.join(10)
    assert [t["name"] for t in health.scheduled_tasks()] == ["Patrick-DailyPredict", "PATRICK-SauvegardeBase"]
    assert len([c for c in calls if "/TN" not in c]) == 1                                  # la liste n'est relue qu'après dix minutes
    assert not any("Microsoft" in part for c in calls for part in c)


def test_an_empty_platform_reports_facts_without_crashing(conn, tmp_path):
    items = _by_key(health.checks(conn, NOW, _fake_run(""), db_file=str(tmp_path / "patrick.db")))

    assert set(items) == {"tasks", "backup", "providers", "growth", "signals", "champion_models", "live_failures", "job_errors", "worker", "pooled", "drift",
                          "disk", "canary", "options", "holidays"}
    assert items["signals"]["status"] == "unknown" and items["live_failures"]["status"] == "ok" and items["job_errors"]["status"] == "ok"
    assert items["worker"]["status"] == "ok" and items["pooled"]["status"] == "warning" and items["drift"]["status"] == "unknown"
    assert items["disk"]["value"] > 0 and items["champion_models"]["status"] == "unknown"


def _crown(conn, target: str, horizon: int, artifact: str) -> None:
    run_id = f"{target}_{horizon}"
    trackdb.upsert_snapshot(conn, "snap", "h", 0, 0, "api")
    trackdb.create_run(conn, run_id, target=target, horizon=horizon, snapshot_id="snap", config_json="{}", config_hash="h", git_sha="s", seed=1)
    trial = trackdb.create_trial(conn, run_id, "GLOBAL", "XGBoost", "none", 3, "shap")
    trackdb.mark_best_trial(conn, trial, artifact_path=artifact)
    champions.promote(conn, target, horizon, run_id, trial, reason="won_duel")


def test_champions_without_their_model_file_are_shown(conn, tmp_path, monkeypatch):
    """22/12/2026 : 432 champions sur 5 601 n'avaient plus de fichier ; ils ne prédisaient plus, sans compter comme des échecs."""
    monkeypatch.setenv("PATRICK_ARTIFACT_BASE", str(tmp_path))
    (tmp_path / "runs").mkdir()
    for horizon in range(1, 121):
        (tmp_path / "runs" / f"h{horizon}.joblib").write_bytes(b"modele")
        _crown(conn, "AAPL", horizon, f"runs\\h{horizon}.joblib")
    complete = health._champion_models(conn)
    assert (complete["status"], complete["value"], complete["detail"]["total"]) == ("ok", 0, 120)

    conn.execute("INSERT INTO sync_champion_pending (target, horizon, run_id, promoted_at, reason) VALUES ('AAPL', 3, 'recu', '2026-12-18', 'duel')")
    conn.commit()
    assert health._champion_models(conn)["status"] == "ok"                           # son run n'est pas encore ici : rien à chercher
    trackdb.create_run(conn, "recu", target="AAPL", horizon=3, snapshot_id="snap", config_json="{}", config_hash="h", git_sha="s", seed=1)
    trackdb.mark_best_trial(conn, trackdb.create_trial(conn, "recu", "GLOBAL", "XGBoost", "none", 3, "shap"), artifact_path="runs/recu.joblib")
    waits = health._champion_models(conn)
    assert (waits["status"], waits["value"], waits["detail"]["waiting"]) == ("warning", 0, 1)

    (tmp_path / "runs" / "h7.joblib").unlink()
    one = health._champion_models(conn)
    assert (one["status"], one["value"], one["detail"]["examples"]) == ("warning", 1, [{"series": "AAPL", "horizon": 7}])
    (tmp_path / "runs" / "h8.joblib").unlink()
    assert health._champion_models(conn)["status"] == "error"                        # plus d'un champion sur cent


def test_an_unplugged_data_disk_is_not_a_loss_of_models(conn, monkeypatch):
    _crown(conn, "AAPL", 1, "D:/absent/x.joblib")
    monkeypatch.setattr(health.paths, "data_root_problem", lambda: "Disque D: absent")
    check = health._champion_models(conn)
    assert (check["status"], check["detail"]) == ("unknown", "Disque D: absent")


def test_checks_see_stale_signals_lost_series_and_a_dead_worker(conn, monkeypatch, tmp_path):
    world = World(conn, monkeypatch)
    world.cell("AAPL", 1, live=("2026-11-13", 3, 0.6))                     # vendredi : normal un lundi matin
    trackdb.upsert_snapshot(conn, "snap_r1", "h", 0, 0, "api")
    trackdb.create_run(conn, "r1", target="OJ=F", horizon=1, snapshot_id="snap_r1", config_json="{}", config_hash="h", git_sha="s", seed=1)
    relaunch_stats.record_live_failure(conn, "r1", "Training pool columns missing from the fresh data: ['OJ=F_vol_10d'] -- x")
    relaunch_stats.record_live_failure(conn, "r_gone", "Run not found: r_gone")          # modèle supprimé depuis : ne compte pas
    conn.execute("INSERT INTO job (job_id, config_json, status) VALUES ('j1', '{}', 'queued')")
    conn.commit()

    items = _by_key(health.checks(conn, NOW, _fake_run(""), db_file=str(tmp_path / "patrick.db")))

    assert items["signals"]["status"] == "ok" and items["signals"]["value"] == "2026-11-13"
    assert items["live_failures"]["status"] == "error" and items["live_failures"]["detail"] == [{"series": "OJ=F", "n_models": 1}]
    assert items["live_failures"]["value"] == 1
    assert items["worker"]["status"] == "error" and items["worker"]["detail"] == 1          # un job en file, aucun worker vivant
    assert health.overall(list(items.values())) == "error"
    late = _by_key(health.checks(conn, datetime(2026, 11, 25, tzinfo=UTC), _fake_run(""), db_file=str(tmp_path / "patrick.db")))
    assert late["signals"]["status"] == "error"                                              # douze jours sans signal


def test_health_does_not_treat_an_expired_worker_reservation_as_a_live_worker(conn):
    conn.execute("INSERT INTO job (job_id, config_json, status) VALUES ('j1', '{}', 'queued')")
    conn.execute("INSERT INTO worker_heartbeat (id, pid, updated_at) "
                 "VALUES (1, 0, datetime('now', '-60 seconds'))")
    conn.commit()

    check = health._worker(conn, datetime.now(UTC))

    assert check["status"] == "error" and check["detail"] == 1


def test_health_is_unknown_when_no_check_produced_a_reliable_status():
    assert health.overall([]) == "unknown"
    assert health.overall([{"status": "unknown"}] * 9) == "unknown"


def test_a_failing_check_never_hides_the_others(conn, monkeypatch, tmp_path):
    monkeypatch.setattr(health, "_backup", lambda now: 1 / 0)

    items = _by_key(health.checks(conn, NOW, _fake_run(""), db_file=str(tmp_path / "patrick.db")))

    assert items["backup"]["status"] == "unknown" and "ZeroDivisionError" in items["backup"]["detail"] and len(items) == 15


# --------------------------------------------------------------------------- rapport hebdomadaire

def test_the_weekly_report_covers_the_past_week_and_is_written_once(conn, monkeypatch, tmp_path):
    world = World(conn, monkeypatch)
    tid = world.cell("AAPL", 1, live=None)
    days = [dt.date(2026, 11, 9) + dt.timedelta(days=i) for i in range(5)]             # la semaine écoulée
    conn.executemany("INSERT INTO prediction (trial_id, ts, split, y_true, y_pred, y_proba, p_up) VALUES (?, ?, 'live', ?, 3, 0.6, 0.6)",
                     [(tid, d.isoformat(), 1.0 if i < 4 else 0.0) for i, d in enumerate(days)])
    relaunch_stats.record_duel(conn, job_id="j", run_id="r", target="AAPL", horizon=1, decision={"decision": "challenger_wins"})
    conn.execute("UPDATE duel_outcome SET decided_at = '2026-11-10 10:00:00'")
    conn.commit()
    today = dt.date(2026, 11, 16)

    report = weekly_report.build(conn, today)
    assert (report["start"], report["end"]) == ("2026-11-09", "2026-11-15") and weekly_report.week_start(dt.date(2026, 11, 18)) == dt.date(2026, 11, 9)
    assert report["live_week"]["n"] == 5 and report["live_week"]["rate"] == 0.8 and report["duels"] == {"challenger_wins": 1}

    path = weekly_report.write_if_due(conn, today, tmp_path)
    text = path.read_text(encoding="utf-8")
    assert path.name == "hebdo-2026-11-09.md" and "semaine du 2026-11-09 au 2026-11-15" in text
    assert "80,0 % de bonnes directions sur 5 prédictions jugées" in text and "1 gagnés par le challenger" in text
    assert report["new_champions"][0]["target"] == "AAPL" and "## Nouveaux champions" in text and "AAPL à 1 j : challenger vainqueur" in text
    assert "## Dérive" in text and report["drift"]["n_psi_over"] == 0                       # D22 (200 idées, 2026-12-08)
    assert weekly_report.write_if_due(conn, today, tmp_path) is None                         # déjà écrit : jamais réécrit
    assert weekly_report.list_reports(tmp_path) == ["hebdo-2026-11-09.md"]
    assert weekly_report.read("hebdo-2026-11-09.md", tmp_path) == text
    assert weekly_report.read("../patrick.db", tmp_path) is None                             # jamais un chemin fourni par l'appelant


def test_reports_of_an_explicit_database_stay_next_to_it(tmp_path, monkeypatch):
    db_path = str(tmp_path / "base" / "patrick.db")
    (tmp_path / "base").mkdir()
    trackdb.connect(db_path).close()

    written = live_refresh.write_weekly_report(db_path)

    assert written and written.startswith(str(tmp_path / "base" / "reports"))
    assert live_refresh.write_weekly_report(db_path) is None
    monkeypatch.setattr(weekly_report, "write_if_due", lambda *a, **k: 1 / 0)
    assert live_refresh.write_weekly_report(db_path) is None                                 # une panne n'arrête jamais l'actualisation


def test_the_health_page_renders_with_its_reports(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    monkeypatch.setattr(health.subprocess, "run", _fake_run(SCHTASKS))
    client = TestClient(app)

    page = client.get("/sante")
    # le cadre s'affiche sans attendre les contrôles (planificateur Windows, base) : ils arrivent par leur fragment
    assert page.status_code == 200 and "Santé de la plateforme" in page.text and "/fragments/health-checks" in page.text
    checks = client.get("/fragments/health-checks")
    assert checks.status_code == 200 and "Patrick-DailyPredict" in checks.text
    assert "Aucun rapport pour" in page.text and 'href="/sante"' in page.text

    conn = trackdb.connect(str(tmp_path / "patrick.db"))
    weekly_report.write_if_due(conn, dt.date(2026, 11, 16))
    conn.close()
    assert "hebdo-2026-11-09.md" in client.get("/sante").text
    assert "aucun champion" in checks.text
    conn = trackdb.connect(str(tmp_path / "patrick.db"))
    _crown(conn, "AAPL", 5, "runs/perdu.joblib")
    conn.close()
    shown = client.get("/fragments/health-checks").text
    assert "1 champion sur 1 sans fichier de modèle" in shown and "AAPL h5" in shown and "patrick champions restore-models" in shown
    shown = client.get("/sante/rapport/hebdo-2026-11-09.md")
    assert shown.status_code == 200 and "Rapport hebdomadaire" in shown.text
    assert client.get("/sante/rapport/inconnu.md").status_code == 404
    assert client.get("/sante", headers={"Accept-Language": "en"}).status_code == 200


@pytest.mark.parametrize("hours, expected", [(None, "error"), (10, "ok"), (40, "warning"), (200, "error")])
def test_grading_by_age(hours, expected):
    assert health._graded(hours, health.BACKUP_WARN_HOURS, health.BACKUP_ERROR_HOURS) == expected
