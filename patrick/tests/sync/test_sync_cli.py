"""`patrick sync push|pull` : la restauration est refusée tant qu'un run tourne
(le remplacement de la base ne doit pas concurrencer un worker)."""
from __future__ import annotations

import json
import sqlite3

from typer.testing import CliRunner

from patrick.cli import app
from patrick.core import settings
from patrick.tracking import db as trackdb


def _seed(path: str, *, personal: bool) -> None:
    conn = trackdb.connect(path)
    trackdb.upsert_snapshot(conn, "snap1", "hash1", None, None, None)
    trackdb.create_run(conn, "run_1", "^TEST", 5, "snap1", json.dumps({}), "h", "sha", 42)
    if personal:
        conn.execute("INSERT INTO wealth_account (account_id, name, kind, mode) VALUES ('a1', 'PEA', 'PEA', 'real')")
    conn.commit()
    conn.close()


def test_push_then_pull_through_the_cli_keeps_local_wealth(tmp_path, monkeypatch):
    pc1, pc2, share = str(tmp_path / "pc1.db"), str(tmp_path / "pc2.db"), str(tmp_path / "share")
    monkeypatch.setenv("PATRICK_STORE_ROOT", str(tmp_path / "store"))
    _seed(pc1, personal=True)
    runner = CliRunner()

    monkeypatch.setenv("PATRICK_DB_PATH", pc1)
    pushed = runner.invoke(app, ["sync", "push", "--to", share])
    assert pushed.exit_code == 0, pushed.output
    assert "wealth_account" in pushed.output                 # annoncée comme vidée dans l'export

    monkeypatch.setenv("PATRICK_DB_PATH", pc2)
    _seed(pc2, personal=False)
    conn = sqlite3.connect(pc2)
    conn.execute("INSERT INTO wealth_account (account_id, name, kind, mode) VALUES ('b1', 'CTO', 'CTO', 'real')")
    conn.commit()
    conn.close()
    pulled = runner.invoke(app, ["sync", "pull", "--from", share])
    assert pulled.exit_code == 0, pulled.output
    conn = sqlite3.connect(pc2)
    assert [r[0] for r in conn.execute("SELECT account_id FROM wealth_account")] == ["b1"]
    conn.close()


def test_pull_is_refused_while_a_job_is_running(tmp_path, monkeypatch):
    pc1, pc2, share = str(tmp_path / "pc1.db"), str(tmp_path / "pc2.db"), str(tmp_path / "share")
    monkeypatch.setenv("PATRICK_STORE_ROOT", str(tmp_path / "store"))
    _seed(pc1, personal=False)
    runner = CliRunner()
    monkeypatch.setenv("PATRICK_DB_PATH", pc1)
    assert runner.invoke(app, ["sync", "push", "--to", share]).exit_code == 0

    monkeypatch.setenv("PATRICK_DB_PATH", pc2)
    _seed(pc2, personal=False)
    conn = sqlite3.connect(pc2)
    conn.execute("INSERT INTO job (job_id, config_json, status) VALUES ('j1', '{}', 'running')")
    conn.commit()
    conn.close()

    result = runner.invoke(app, ["sync", "pull", "--from", share])

    assert result.exit_code == 1
    assert "run est en cours" in result.output


def test_push_include_personal_to_github_is_refused(tmp_path, monkeypatch):
    pc1 = str(tmp_path / "pc1.db")
    _seed(pc1, personal=True)
    monkeypatch.setenv("PATRICK_DB_PATH", pc1)

    result = CliRunner().invoke(app, ["sync", "push", "--to", "github", "--include-personal"])

    assert result.exit_code == 1
    assert "Refusé" in result.output


# --- sync setup / status / auto / merge -----------------------------------------------------------------

def _pc_env(tmp_path, monkeypatch, name: str) -> str:
    """Environnement d'un « PC » : base, état/réglages et magasin propres, sauvegardes dans tmp_path."""
    (tmp_path / name).mkdir(exist_ok=True)               # réglages ET état de synchro propres à chaque PC
    (tmp_path / f"{name}_data").mkdir(exist_ok=True)     # racine de données du PC : sauvegardes, modèles
    db = str(tmp_path / f"{name}.db")
    monkeypatch.setenv("PATRICK_DB_PATH", db)
    monkeypatch.setenv("PATRICK_SETTINGS_PATH", str(tmp_path / name / "settings.json"))
    monkeypatch.setenv("PATRICK_STORE_ROOT", str(tmp_path / f"{name}_store"))
    monkeypatch.setenv("PATRICK_DATA_ROOT", str(tmp_path / f"{name}_data"))
    return db


def _add_run(path: str, run_id: str) -> None:
    conn = trackdb.connect(path)
    trackdb.upsert_snapshot(conn, "snap_" + run_id, "h" + run_id, None, None, None)
    trackdb.create_run(conn, run_id, "^TEST", 5, "snap_" + run_id, json.dumps({}), "h", "sha", 42)
    conn.close()


def test_auto_without_setup_explains_what_to_do(tmp_path, monkeypatch):
    _pc_env(tmp_path, monkeypatch, "pc1")

    result = CliRunner().invoke(app, ["sync", "auto"])

    assert result.exit_code == 1 and "sync setup" in result.output


def test_setup_rejects_a_missing_folder(tmp_path, monkeypatch):
    _pc_env(tmp_path, monkeypatch, "pc1")

    result = CliRunner().invoke(app, ["sync", "setup", "--folder", str(tmp_path / "nope")])

    assert result.exit_code == 1 and "introuvable" in result.output


def test_two_pcs_sync_through_the_cli(tmp_path, monkeypatch):
    share = tmp_path / "share"
    share.mkdir()
    runner = CliRunner()

    pc1 = _pc_env(tmp_path, monkeypatch, "pc1")
    _add_run(pc1, "run_a")
    assert runner.invoke(app, ["sync", "setup", "--folder", str(share)]).exit_code == 0
    status = runner.invoke(app, ["sync", "status"])
    assert "vide" in status.output and "publier ce PC" in status.output
    auto1 = runner.invoke(app, ["sync", "auto"])
    assert auto1.exit_code == 0 and "publication" in auto1.output

    pc2 = _pc_env(tmp_path, monkeypatch, "pc2")
    _add_run(pc2, "run_b")
    assert runner.invoke(app, ["sync", "setup", "--folder", str(share)]).exit_code == 0
    assert "fusionner le partage puis publier ce PC" in runner.invoke(app, ["sync", "status"]).output
    auto2 = runner.invoke(app, ["sync", "auto"])
    assert auto2.exit_code == 0 and "fusion" in auto2.output and "publication" in auto2.output
    conn = sqlite3.connect(pc2)
    assert {r[0] for r in conn.execute("SELECT run_id FROM run")} == {"run_a", "run_b"}
    conn.close()

    monkeypatch.setenv("PATRICK_DB_PATH", pc1)
    monkeypatch.setenv("PATRICK_SETTINGS_PATH", str(tmp_path / "pc1" / "settings.json"))
    assert "fusion" in runner.invoke(app, ["sync", "auto"]).output
    assert "tout est à jour" in runner.invoke(app, ["sync", "status"]).output
    assert "Rien à faire" in runner.invoke(app, ["sync", "auto"]).output


def test_setup_turns_the_packets_on_and_status_counts_the_waiting_runs(tmp_path, monkeypatch):
    share = tmp_path / "share"
    share.mkdir()
    runner = CliRunner()
    db = _pc_env(tmp_path, monkeypatch, "pc1")
    _add_run(db, "run_a")
    conn = trackdb.connect(db)
    with conn:
        conn.execute("UPDATE run SET status = 'done', finished_at = datetime('now', '-2 hours')")
    conn.close()
    assert runner.invoke(app, ["sync", "setup", "--folder", str(share)]).exit_code == 0
    assert "au fil de l'eau : coupés" in runner.invoke(app, ["sync", "status"]).output

    setup = runner.invoke(app, ["sync", "setup", "--folder", str(share), "--packets"])
    assert setup.exit_code == 0 and "activé" in setup.output
    assert "1 run(s) en attente; dernier lot : aucun" in runner.invoke(app, ["sync", "status"]).output
    auto = runner.invoke(app, ["sync", "auto", "--only", "push"])
    assert auto.exit_code == 0 and "envoi au fil de l'eau : 1 run(s) en 1 lot(s)" in auto.output
    assert "0 run(s) en attente; dernier lot : n° 1" in runner.invoke(app, ["sync", "status"]).output

    other = _pc_env(tmp_path, monkeypatch, "pc2")
    trackdb.connect(other).close()
    settings.save({"sync_pc_name": "pc2"})                       # les deux « PC » de ce test ont le même nom d'ordinateur
    assert runner.invoke(app, ["sync", "setup", "--folder", str(share), "--packets"]).exit_code == 0
    assert "Réception au fil de l'eau : 1 lot(s) en attente, 0 reçu(s)" in runner.invoke(app, ["sync", "status"]).output
    assert "réception au fil de l'eau : 1 run(s)" in runner.invoke(app, ["sync", "auto", "--only", "push"]).output
    assert "Réception au fil de l'eau : 0 lot(s) en attente, 1 reçu(s); dernier le 20" in runner.invoke(app, ["sync", "status"]).output
    _pc_env(tmp_path, monkeypatch, "pc1")

    assert runner.invoke(app, ["sync", "setup", "--folder", str(share)]).exit_code == 0         # sans l'option : réglage inchangé
    assert "n° 1" in runner.invoke(app, ["sync", "status"]).output
    assert runner.invoke(app, ["sync", "setup", "--folder", str(share), "--no-packets"]).exit_code == 0
    assert "au fil de l'eau : coupés" in runner.invoke(app, ["sync", "status"]).output


def test_manual_push_refuses_to_overwrite_an_unmerged_share(tmp_path, monkeypatch):
    share = tmp_path / "share"
    runner = CliRunner()
    pc1 = _pc_env(tmp_path, monkeypatch, "pc1")
    _add_run(pc1, "run_a")
    assert runner.invoke(app, ["sync", "push", "--to", str(share)]).exit_code == 0

    pc2 = _pc_env(tmp_path, monkeypatch, "pc2")
    _add_run(pc2, "run_b")
    refused = runner.invoke(app, ["sync", "push", "--to", str(share)])
    assert refused.exit_code == 1 and "pas fusionnées" in refused.output

    forced = runner.invoke(app, ["sync", "push", "--to", str(share), "--force"])
    assert forced.exit_code == 0


def test_merge_dry_run_leaves_the_local_database_alone(tmp_path, monkeypatch):
    share = tmp_path / "share"
    runner = CliRunner()
    pc1 = _pc_env(tmp_path, monkeypatch, "pc1")
    _add_run(pc1, "run_a")
    assert runner.invoke(app, ["sync", "push", "--to", str(share)]).exit_code == 0

    pc2 = _pc_env(tmp_path, monkeypatch, "pc2")
    _add_run(pc2, "run_b")
    preview = tmp_path / "preview.db"
    result = runner.invoke(app, ["sync", "merge", "--from", str(share), "--dry-run-to", str(preview)])

    assert result.exit_code == 0 and "1 run(s) importé(s)" in result.output and "à blanc" in result.output
    conn = sqlite3.connect(pc2)
    assert {r[0] for r in conn.execute("SELECT run_id FROM run")} == {"run_b"}
    conn.close()
    conn = sqlite3.connect(preview)
    assert {r[0] for r in conn.execute("SELECT run_id FROM run")} == {"run_a", "run_b"}
    conn.close()


def test_setup_marks_this_pc_as_the_former_wealth_reference(tmp_path, monkeypatch):
    share = tmp_path / "share"
    share.mkdir()
    _pc_env(tmp_path, monkeypatch, "pc1")
    runner = CliRunner()

    plain = runner.invoke(app, ["sync", "setup", "--folder", str(share)])
    assert plain.exit_code == 0 and "référence" not in plain.output          # défaut : inchangé
    status = runner.invoke(app, ["sync", "status"]).output
    assert "passage à la fusion entre PC au prochain échange." in status

    marked = runner.invoke(app, ["sync", "setup", "--folder", str(share), "--wealth-reference"])
    assert "sa copie fait foi" in marked.output
    assert "ce PC était la référence" in runner.invoke(app, ["sync", "status"]).output

    runner.invoke(app, ["sync", "setup", "--folder", str(share), "--no-wealth-reference"])
    assert "ce PC était la référence" not in runner.invoke(app, ["sync", "status"]).output


def test_push_reports_what_was_written_and_the_old_format_files_left_behind(tmp_path, monkeypatch):
    from patrick.sync import core as sync

    share = tmp_path / "share"
    pc1 = _pc_env(tmp_path, monkeypatch, "pc1")
    _add_run(pc1, "run_a")
    sync.push(str(share), db_path=pc1, store_root=str(tmp_path / "store"), models_roots=[], layout="zip")   # un ancien partage

    pushed = CliRunner().invoke(app, ["sync", "push", "--to", str(share), "--force"])     # --force : ce PC n'a pas « fusionné » ce partage

    assert pushed.exit_code == 0, pushed.output
    assert "écrits" in pushed.output
    assert "patrick.db.gz" in pushed.output and "supprimer" in pushed.output


def test_auto_logs_an_os_error_from_the_shared_folder_instead_of_losing_it(tmp_path, monkeypatch):
    """Le 10/11/2026 le lecteur de Google Drive a répondu `Errno 22` : rien n'en restait dans le journal de la tâche planifiée."""
    from patrick.sync import core as sync

    share, log = tmp_path / "share", tmp_path / "logs" / "sync.log"
    share.mkdir()

    def broken(folder, **kw):
        raise OSError(22, "Invalid argument", "F:\\Mon Drive\\x.part")

    monkeypatch.setattr(sync, "auto", broken)

    result = CliRunner().invoke(app, ["sync", "auto", "--folder", str(share), "--log-file", str(log)])

    assert result.exit_code == 1 and "Refusé" in result.output
    assert "Invalid argument" in log.read_text(encoding="utf-8")


def test_auto_passes_the_minimum_push_interval_to_the_sync(tmp_path, monkeypatch):
    from patrick.sync import core as sync

    share = tmp_path / "share"
    share.mkdir()
    seen: dict = {}
    monkeypatch.setattr(sync, "auto", lambda folder, **kw: seen.update(kw) or {"actions": [], "skipped": []})
    runner = CliRunner()

    assert runner.invoke(app, ["sync", "auto", "--folder", str(share), "--min-push-hours", "6"]).exit_code == 0
    assert seen["min_push_hours"] == 6
    assert runner.invoke(app, ["sync", "auto", "--folder", str(share)]).exit_code == 0
    assert seen["min_push_hours"] is None                                # rien de demandé : le réglage décide
