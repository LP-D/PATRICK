"""Mise à jour depuis GitHub (`patrick.desktop.update`) sur de vrais dépôts git locaux : dépôt « GitHub » nu,
copie de l'auteur, copie installée. Aucun réseau.

La copie installée suit la branche `stable`, que la CI avance sur un commit de `main` seulement quand toutes ses
vérifications sont vertes (audit externe du 2026-10-19, point 9) : un `main` cassé ne casse plus les deux PC.
`World.publish` pousse sur `main` ET fait avancer `stable` (commit validé) ; `release=False` : poussé mais pas encore validé."""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

from patrick.desktop import update

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git indisponible")

_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0"}


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True,
                          env=_ENV).stdout.strip()


def commit(repo: Path, name: str, content: str, message: str) -> None:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)


class World:
    def __init__(self, tmp_path: Path):
        self.remote = tmp_path / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], check=True, env=_ENV)
        self.author = tmp_path / "author"
        subprocess.run(["git", "clone", "-q", str(self.remote), str(self.author)], check=True, env=_ENV)
        git(self.author, "checkout", "-q", "-B", "main")
        commit(self.author, "patrick/pyproject.toml", "deps = 1\n", "initial")
        git(self.author, "push", "-q", "origin", "main")
        git(self.author, "push", "-q", "origin", "main:refs/heads/stable")
        self.stable = tmp_path / "stable"
        subprocess.run(["git", "clone", "-q", str(self.remote), str(self.stable)], check=True, env=_ENV)

    def publish(self, name: str, content: str, message: str, release: bool = True) -> None:
        commit(self.author, name, content, message)
        git(self.author, "push", "-q", "origin", "main")
        if release:
            self.release()

    def release(self, ref: str = "main") -> None:
        """Ce que fait la CI : `stable` avance sur un commit dont tout est vert."""
        git(self.author, "push", "-q", "origin", f"{ref}:refs/heads/stable")


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def _apply(world, **kw):
    calls = {"pip": 0, "backup": 0, "stop": 0}

    def pip(_project):
        calls["pip"] += 1
        return 0, ""

    def backup(_project):
        calls["backup"] += 1
        return 0, ""

    def stop():
        calls["stop"] += 1

    options = {"repo": world.stable, "worker_running": lambda: False, "backup": backup, "pip_install": pip,
               "stop_server": stop}
    options.update(kw)
    return update.apply(**options), calls


def test_up_to_date_does_nothing(world):
    result, calls = _apply(world)
    assert result["status"] == "uptodate" and calls == {"pip": 0, "backup": 0, "stop": 0}


def test_check_reports_news_without_touching_the_checkout(world):
    world.publish("a.txt", "1", "feat: première nouveauté")
    world.publish("b.txt", "2", "fix: deuxième")
    before = git(world.stable, "rev-parse", "HEAD")
    info = update.check(world.stable)
    assert info["state"] == "available" and info["behind"] == 2
    assert info["news"] == ["fix: deuxième", "feat: première nouveauté"]
    assert git(world.stable, "rev-parse", "HEAD") == before


def test_check_announces_news_still_being_validated(world):
    # 22/12 : neuf fusions attendaient la CI, le bouton répondait « à jour » sans rien dire.
    assert update.check(world.stable)["validating"] == 0
    world.publish("a.txt", "1", "feat: pas encore validée", release=False)
    world.publish("b.txt", "2", "fix: non plus", release=False)
    info = update.check(world.stable)
    assert info["state"] == "uptodate" and info["validating"] == 2
    assert "2 nouveauté(s) en cours de validation" in info["message"]
    result, calls = _apply(world)                       # le raccourci du menu Démarrer affiche ce message ; rien n'est installé
    assert result["status"] == "uptodate" and result["message"] == info["message"] and calls["stop"] == 0
    world.release()
    assert update.check(world.stable)["state"] == "available"


def test_a_copy_ahead_of_stable_does_not_count_its_own_commits(world):
    world.publish("a.txt", "1", "feat: tirée à la main", release=False)
    git(world.stable, "pull", "-q", "origin", "main")
    assert update.check(world.stable)["validating"] == 0
    world.publish("b.txt", "2", "fix: suivante", release=False)
    assert update.check(world.stable)["validating"] == 1


MIGRATION = "patrick/patrick/tracking/migrations/0999_test.sql"


def test_update_backs_up_first_stops_the_server_and_fast_forwards(world):
    world.publish(MIGRATION, "SELECT 1;", "feat: nouvelle migration")
    result, calls = _apply(world)
    assert result["status"] == "updated" and result["deps"] is False
    assert calls == {"pip": 0, "backup": 1, "stop": 1}
    assert (world.stable / MIGRATION).read_text(encoding="utf-8") == "SELECT 1;"
    assert update.load_state()["last_update"]["to"] == git(world.author, "rev-parse", "HEAD")


def test_an_update_without_migration_does_not_copy_the_database(world):
    # 26/11 et 30/11 : une copie de 71 Go tuée au bout de 15 min bloquait une mise à jour qui ne touchait pas la base.
    world.publish("a.txt", "1", "feat: code seulement")
    result, calls = _apply(world, backup=lambda _p: (1, "ne doit pas être appelée"))
    assert result["status"] == "updated" and calls["stop"] == 1
    assert (world.stable / "a.txt").read_text(encoding="utf-8") == "1"


def test_the_pre_update_backup_never_starts_a_second_copy_or_one_it_cannot_finish(monkeypatch, tmp_path):
    from patrick.tracking import backup as trackbackup
    from patrick.tracking import db as trackdb

    db = tmp_path / "patrick.db"
    db.write_bytes(b"x" * 1000)
    monkeypatch.setattr(trackdb, "default_db_path", lambda: str(db))
    monkeypatch.setattr(trackbackup, "latest_backup_age", lambda *a, **k: None)
    launched = []
    monkeypatch.setattr(update.runtime, "run_hidden", lambda *a, **k: launched.append(a) or type("P", (), {
        "returncode": 0, "stdout": "", "stderr": ""})())

    monkeypatch.setattr(update.runtime, "backup_running", lambda: True)
    code, detail = update._backup_database(tmp_path)
    assert code == 1 and "déjà en cours" in detail and launched == []

    monkeypatch.setattr(update.runtime, "backup_running", lambda: False)
    monkeypatch.setattr(update, "BACKUP_BYTES_PER_S", 1)            # 1 000 octets à 1 o/s : plus que les 900 s permises
    code, detail = update._backup_database(tmp_path)
    assert code == 1 and "trop grosse" in detail and launched == []

    monkeypatch.setattr(update, "BACKUP_BYTES_PER_S", 15_000_000)
    assert update._backup_database(tmp_path)[0] == 0 and len(launched) == 1


def test_components_are_reinstalled_when_pyproject_changed(world):
    world.publish("patrick/pyproject.toml", "deps = 2\n", "chore: nouvelle dépendance")
    result, calls = _apply(world)
    assert result["status"] == "updated" and result["deps"] is True and calls["pip"] == 1


@pytest.mark.parametrize("applies", [True, False])
def test_components_follow_the_lock_where_it_applies(world, monkeypatch, applies):
    monkeypatch.setattr(update, "_lock_applies", lambda *_: applies)
    world.publish(f"patrick/{update.WINDOWS_LOCK}", "scikit-learn==1.9.1\n", "build(deps): verrou")
    result, calls = _apply(world)
    assert result["status"] == "updated" and result["deps"] is applies and calls["pip"] == int(applies)


def test_failed_pip_rolls_back_to_the_previous_version(world):
    before = git(world.stable, "rev-parse", "HEAD")
    world.publish("patrick/pyproject.toml", "deps = 2\n", "chore: nouvelle dépendance")
    result, _ = _apply(world, pip_install=lambda _p: (1, "boom"))
    assert result["status"] == "failed" and "version précédente" in result["message"]
    assert git(world.stable, "rev-parse", "HEAD") == before
    assert (world.stable / "patrick/pyproject.toml").read_text(encoding="utf-8") == "deps = 1\n"


def test_failed_backup_cancels_the_update(world):
    before = git(world.stable, "rev-parse", "HEAD")
    world.publish(MIGRATION, "SELECT 1;", "feat: x")
    result, _ = _apply(world, backup=lambda _p: (1, "disque plein"))
    assert result["status"] == "skipped" and "sauvegarde" in result["message"]
    assert git(world.stable, "rev-parse", "HEAD") == before


def test_update_is_postponed_while_a_training_runs(world):
    world.publish("a.txt", "1", "feat: x")
    result, calls = _apply(world, worker_running=lambda: True)
    assert result["status"] == "skipped" and "entraînement" in result["message"] and calls["backup"] == 0


def test_local_modifications_block_the_update(world):
    world.publish("a.txt", "1", "feat: x")
    (world.stable / "patrick/pyproject.toml").write_text("modifié à la main\n", encoding="utf-8")
    result, calls = _apply(world)
    assert result["status"] == "skipped" and "locales" in result["message"] and calls["backup"] == 0


def test_a_development_branch_is_never_updated(world):
    git(world.stable, "checkout", "-q", "-b", "feature/x")
    world.publish("a.txt", "1", "feat: x")
    result, _ = _apply(world)
    assert result["status"] == "skipped" and "feature/x" in result["message"]


def test_diverged_local_history_is_left_alone(world):
    commit(world.stable, "local.txt", "x", "local only")
    world.publish("a.txt", "1", "feat: x")
    result, _ = _apply(world)
    assert result["status"] == "skipped" and "ancêtre" in result["message"]


def test_unreachable_remote_is_reported_not_raised(world, tmp_path):
    shutil.move(str(world.remote), str(tmp_path / "gone.git"))
    info = update.check(world.stable)
    assert info["state"] == "unavailable"
    result, _ = _apply(world)
    assert result["status"] == "skipped"


def test_not_a_git_checkout(tmp_path):
    assert update.check(tmp_path)["state"] == "unavailable"
    assert update.describe(tmp_path)["git"] is False


def test_describe_reads_the_installed_version(world):
    info = update.describe(world.stable)
    assert info["git"] and info["branch"] == "main" and len(info["commit"]) >= 7


# --- la copie installée ne suit que les versions validées par la CI ---------------------------------------------------

def test_a_commit_pushed_to_main_but_not_yet_validated_is_not_installed(world):
    world.publish("a.txt", "1", "feat: poussé, CI pas encore verte", release=False)
    before = git(world.stable, "rev-parse", "HEAD")
    assert update.check(world.stable)["state"] == "uptodate"
    result, calls = _apply(world)
    assert result["status"] == "uptodate" and calls["backup"] == 0
    assert git(world.stable, "rev-parse", "HEAD") == before


def test_the_update_stops_at_the_last_validated_commit(world):
    world.publish("a.txt", "1", "feat: validé")
    validated = git(world.author, "rev-parse", "HEAD")
    world.publish("b.txt", "2", "feat: cassé, jamais validé", release=False)
    result, _ = _apply(world)
    assert result["status"] == "updated" and result["to"] == validated
    assert git(world.stable, "rev-parse", "HEAD") == validated
    assert not (world.stable / "b.txt").exists()


def test_without_any_validated_version_nothing_is_installed(tmp_path):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True, env=_ENV)
    author, installed = tmp_path / "author", tmp_path / "installed"
    subprocess.run(["git", "clone", "-q", str(remote), str(author)], check=True, env=_ENV)
    git(author, "checkout", "-q", "-B", "main")
    commit(author, "patrick/pyproject.toml", "deps = 1\n", "initial")
    git(author, "push", "-q", "origin", "main")                      # pas de `stable`
    subprocess.run(["git", "clone", "-q", str(remote), str(installed)], check=True, env=_ENV)
    commit(author, "a.txt", "1", "feat: x")
    git(author, "push", "-q", "origin", "main")

    info = update.check(installed)
    assert info["state"] == "skipped" and "stable" in info["message"]
    result, calls = _apply(type("W", (), {"stable": installed})())
    assert result["status"] == "skipped" and calls["backup"] == 0


def test_being_offline_is_not_mistaken_for_a_missing_validated_version(world):
    git(world.stable, "remote", "set-url", "origin", str(world.remote.parent / "nulle-part.git"))
    info = update.check(world.stable)
    assert info["state"] == "unavailable" and "stable" not in info["message"].split("injoignable")[0]


# --------------------------------------------------------------------------- mise à jour pendant un entraînement (25/11)

def test_during_training_the_update_waits_unless_asked_to_stop_the_worker(world):
    world.publish("a.txt", "1", "feat: x")
    result, calls = _apply(world, worker_running=lambda: True)
    assert result["status"] == "skipped" and calls["backup"] == 0


def test_now_stops_the_worker_updates_and_says_the_run_resumes(world):
    world.publish(MIGRATION, "SELECT 1;", "feat: x")
    state = {"running": True, "stopped": 0}

    def stop_workers():
        state["running"] = False
        state["stopped"] += 1
        return 1

    result, calls = _apply(world, worker_running=lambda: state["running"], stop_worker=True, stop=stop_workers)
    assert result["status"] == "updated" and result["interrupted"] is True and state["stopped"] == 1
    assert "reprend où il en était" in result["message"] and calls["backup"] == 1
    assert (world.stable / MIGRATION).exists()


def test_now_gives_up_if_the_worker_cannot_be_stopped(world):
    world.publish("a.txt", "1", "feat: x")
    result, calls = _apply(world, worker_running=lambda: True, stop_worker=True, stop=lambda: 0)
    assert result["status"] == "skipped" and calls["backup"] == 0


def test_after_run_request_is_stored_then_cleared():
    update.clear_pending()
    assert update.pending() is None
    update.request_after_run()
    assert update.pending()["requested_at"]
    update.clear_pending()
    assert update.pending() is None


# --------------------------------------------------------------------------- worker en pause ou sans travail (13/12/2026)

@pytest.mark.parametrize("what", [update.training.PAUSED, update.training.WAITING])
def test_a_worker_that_computes_nothing_never_blocks_the_update(world, what):
    """Avant : un run en pause faisait refuser la mise à jour aussi longtemps que son worker vivait."""
    world.publish("a.txt", "1", "feat: x")
    order, alive = [], [True]

    def stop():
        order.append("worker")
        alive[0] = False

    result, _ = _apply(world, worker_running=lambda: alive[0], training_state=lambda: what, stop=stop, stop_server=lambda: order.append("server"))
    assert result["status"] == "updated" and result["interrupted"] is True
    assert order == ["server", "worker"]                             # le serveur d'abord : vivant, il relancerait un worker


def test_no_worker_can_start_in_the_middle_of_an_installation(world):
    """Mise à jour de nuit, PATRICK ouvert : le serveur surveille les workers disparus et en relancerait un."""
    world.publish("patrick/pyproject.toml", "deps = 2\n", "chore: x")
    held = []
    result, _ = _apply(world, stop_server=lambda: held.append(update.handover_running()),
                       pip_install=lambda _p: (held.append(update.handover_running()) or 0, ""))
    assert result["status"] == "updated" and held == [True, True] and update.handover_running() is False


def test_a_computing_run_is_left_alone_and_the_refusal_says_why(world):
    world.publish("a.txt", "1", "feat: x")
    result, calls = _apply(world, worker_running=lambda: True, training_state=lambda: update.training.RUNNING, stop=lambda: 1 / 0)
    assert result["status"] == "skipped" and result["reason"] == "training" and calls["stop"] == 0
    assert update.load_state().get("failed_to") is None              # simple report : la version sera reproposée


def test_a_backup_that_cannot_run_interrupts_nothing(world):
    world.publish(MIGRATION, "SELECT 1;", "feat: x")
    result, calls = _apply(world, worker_running=lambda: True, training_state=lambda: update.training.PAUSED, stop=lambda: 1 / 0,
                           backup_blocked=lambda: "une sauvegarde est déjà en cours")
    assert result["status"] == "skipped" and result["reason"] == "postponed" and calls == {"pip": 0, "backup": 0, "stop": 0}


def test_a_local_copy_ahead_of_the_validated_version_is_up_to_date(world):
    """24 lancements du journal finissaient par « pas un ancêtre » parce que `main` avait été tiré avant la fin de la CI."""
    commit(world.stable, "b.txt", "2", "feat: tiré avant la CI")
    info = update.check(world.stable)
    assert info["state"] == "uptodate" and info["ahead"] == 1 and "en avance" in info["message"]


def test_components_left_uninstalled_are_installed_the_next_time(world):
    """PC éteint entre l'avance du code et l'installation des composants."""
    update._save_state(deps_pending="abc")
    result, calls = _apply(world)
    assert result["status"] == "uptodate" and calls["pip"] == 1 and update.load_state()["deps_pending"] is None
    assert _apply(world)[1]["pip"] == 0


def test_two_updates_at_once_install_it_once(world):
    """Fenêtre fermée puis rouverte aussitôt : le lancement attend la mise à jour de la fermeture, et sait qu'il a l'ancien code."""
    world.publish("patrick/pyproject.toml", "deps = 2\n", "chore: nouvelle dépendance")
    installing, go_on = threading.Event(), threading.Event()
    results, installs = [], []

    def slow_pip(_project):
        installs.append(1)
        installing.set()
        go_on.wait(20)
        return 0, ""

    first = threading.Thread(target=lambda: results.append(_apply(world, pip_install=slow_pip)[0]))
    first.start()
    assert installing.wait(20)
    second = threading.Thread(target=lambda: results.append(_apply(world, pip_install=slow_pip)[0]))
    second.start()
    time.sleep(0.3)
    assert len(results) == 0
    go_on.set()
    first.join(20)
    second.join(20)
    assert [r["status"] for r in results] == ["updated", "updated"] and len(installs) == 1


def test_an_update_that_never_ends_does_not_hold_the_launch_forever(world):
    world.publish("a.txt", "1", "feat: x")
    with update.interprocess_lock.file_lock(update.runtime.data_dir() / update.LOCK_NAME):
        result, _ = _apply(world, lock_wait_s=0.1)
    assert result["status"] == "skipped" and "déjà en cours" in result["message"]


# --------------------------------------------------------------------------- redémarrage automatique (13/12/2026)

def _head(repo) -> str:
    return git(repo, "rev-parse", "HEAD")


def test_a_validated_version_asks_for_a_restart(world):
    since = _head(world.stable)
    assert update.restart_wanted(since, world.stable) is None
    world.publish("a.txt", "1", "feat: poussé, pas validé", release=False)
    assert update.restart_wanted(since, world.stable) is None
    world.release()
    assert update.restart_wanted(since, world.stable)["to"] == _head(world.author)


def test_a_version_that_failed_to_install_is_not_retried_in_a_loop(world):
    world.publish("patrick/pyproject.toml", "deps = 2\n", "chore: composant introuvable")
    _apply(world, pip_install=lambda _p: (1, "boom"))
    assert update.restart_wanted(_head(world.stable), world.stable) is None
    world.publish("patrick/pyproject.toml", "deps = 3\n", "fix: composant corrigé")                # la suivante est proposée
    assert update.restart_wanted(_head(world.stable), world.stable) is not None


def test_a_version_installed_meanwhile_asks_for_a_restart_only_if_the_code_changed(world):
    """Mise à jour de nuit pendant que PATRICK est ouvert : le serveur tourne encore avec l'ancien code."""
    since = _head(world.stable)
    world.publish("docs/lisez-moi.md", "x", "docs: rien à relancer")
    _apply(world)
    assert update.restart_wanted(since, world.stable) is None
    world.publish("patrick/patrick/cli.py", "x = 1\n", "feat: code")
    _apply(world)
    assert update.restart_wanted(since, world.stable)["to"] == _head(world.stable)


def test_a_copy_ahead_of_the_validated_version_never_restarts_by_itself(world):
    since = _head(world.stable)
    commit(world.stable, "patrick/patrick/cli.py", "x = 2\n", "wip: pas encore validé")
    assert update.restart_wanted(since, world.stable) is None


def test_a_migration_waits_for_a_possible_backup(world, monkeypatch):
    world.publish(MIGRATION, "SELECT 1;", "feat: x")
    monkeypatch.setattr(update, "backup_blocker", lambda: "une sauvegarde est déjà en cours")
    assert update.restart_wanted(_head(world.stable), world.stable) is None
    monkeypatch.setattr(update, "backup_blocker", lambda: None)
    assert update.restart_wanted(_head(world.stable), world.stable) is not None


def test_the_watch_asks_github_once_per_quarter_of_an_hour(world, monkeypatch):
    monkeypatch.setenv("PATRICK_AUTO_UPDATE", "1")
    asked = []
    monkeypatch.setattr(update, "restart_wanted", lambda since, repo: asked.append(since) or {"to": "x"})
    clock = [1000.0]
    monkeypatch.setattr(update.time, "monotonic", lambda: clock[0])
    watch = update.RestartWatch(repo=world.stable)
    assert watch.due() == {"to": "x"} and watch.due() == {"to": "x"} and asked == [_head(world.stable)]
    clock[0] += update.WATCH_EVERY_S
    watch.due()
    assert len(asked) == 2


def test_automatic_restarts_follow_the_setting_and_never_touch_an_isolated_copy(monkeypatch):
    for name in ("PATRICK_AUTO_UPDATE", "PATRICK_DB_PATH", "PATRICK_SETTINGS_PATH"):
        monkeypatch.delenv(name, raising=False)
    preference = [True]
    monkeypatch.setattr(update.prefs, "get_bool", lambda key: preference[0])
    assert update.auto_enabled() is True
    monkeypatch.setenv("PATRICK_DB_PATH", "ailleurs.db")             # aperçu : même code, autres données
    assert update.auto_enabled() is False
    monkeypatch.setenv("PATRICK_AUTO_UPDATE", "1")
    assert update.auto_enabled() is True
    preference[0] = False
    assert update.auto_enabled() is False and update.RestartWatch().due() is None


def test_a_version_needing_a_newer_python_is_refused_before_anything_changes(world):
    """A45 (200 idées, 2026-12-11) : contrôle préalable au lieu du retour en arrière après l'échec de l'installation."""
    before = git(world.stable, "rev-parse", "HEAD")
    world.publish("patrick/pyproject.toml", 'requires-python = ">=99.0"\n', "chore: Python 99")
    result, calls = _apply(world, worker_running=lambda: True, stop_worker=True, stop=lambda: 1 / 0)
    assert result["status"] == "skipped" and "Python >=99.0" in result["message"]
    assert calls == {"pip": 0, "backup": 0, "stop": 0} and git(world.stable, "rev-parse", "HEAD") == before   # rien d'arrêté ni changé


def test_the_python_check_accepts_this_interpreter_and_ignores_what_it_cannot_read():
    assert update.requires_python('[project]\nrequires-python = ">=3.11"\n') == ">=3.11"
    assert update.requires_python("deps = 1\n") is None
    assert update.python_mismatch(">=3.11", (3, 12, 4)) is None
    assert "3.10.2" in update.python_mismatch(">=3.11", (3, 10, 2))
    assert update.python_mismatch("pas une contrainte", (3, 10, 2)) is None and update.python_mismatch(None) is None
