"""`patrick doctor` (IM21) : dit si une clé est présente, jamais sa valeur ; un contrôle en panne n'arrête pas les autres."""
from __future__ import annotations

import pytest
from typer.testing import CliRunner

from patrick.cli import app
from patrick.system import doctor
from patrick.tracking import db as trackdb

SENTINEL = "zz-secret-sentinelle-93411"


@pytest.fixture(autouse=True)
def quiet_tasks(monkeypatch):
    from patrick.tracking import health

    monkeypatch.setattr(health, "scheduled_tasks", lambda run=None: [])


def _all_keys(monkeypatch, value):
    for name, _ in doctor.KEYS:
        monkeypatch.setenv(name, value)


def test_keys_are_present_or_absent_and_never_shown(monkeypatch):
    _all_keys(monkeypatch, SENTINEL)
    monkeypatch.setenv("UNE_AUTRE_CLE", SENTINEL)
    out = CliRunner().invoke(app, ["doctor"]).output
    assert SENTINEL not in out and SENTINEL[:6] not in out and str(len(SENTINEL)) + " car" not in out
    assert all(f"{name} : présente" in out for name, _ in doctor.KEYS)
    _all_keys(monkeypatch, "  ")
    assert all(i["label"].endswith("absente") for i in doctor.key_items())


def test_a_broken_check_hides_neither_the_others_nor_leaks_its_message():
    def broken():
        raise RuntimeError(f"https://exemple/?api_key={SENTINEL}")

    found = doctor.report((("A", broken), ("Python", doctor.python_items)))
    text = "\n".join(doctor.lines(found))
    assert "RuntimeError" in text and SENTINEL not in text and "Python 3." in text
    assert doctor.worst(found) == "warning"


def test_missing_dependency_is_an_error(monkeypatch):
    real = doctor._version
    monkeypatch.setattr(doctor, "_version", lambda name: None if name == "numpy" else real(name))
    first = doctor.dependency_items()[0]
    assert first["status"] == "error" and first["detail"] == "manquantes : numpy"


def test_declared_dependencies_come_from_the_project_file():
    required, extras = doctor._declared()
    assert {"numpy", "pydantic", "shap"} <= set(required) and "uvicorn" in extras["web"]
    assert set(doctor.EXTRAS) <= set(extras)


def test_database_is_read_without_being_migrated(tmp_path, monkeypatch):
    db = tmp_path / "p.db"
    monkeypatch.setenv("PATRICK_DB_PATH", str(db))
    assert "n'existe pas encore" in doctor.database_items()[0]["detail"] and not db.exists()
    conn = trackdb.connect(str(db))
    latest = trackdb._latest_migration_version()
    conn.execute("DELETE FROM schema_version WHERE version = ?", (latest,))
    conn.commit()
    before = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]          # pas toujours `latest - 1` : un numéro peut être réservé ailleurs
    assert any(f"Schéma {before}" in i["label"] and i["status"] == "info" for i in doctor.database_items())
    assert conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == before
    conn.execute("INSERT INTO schema_version (version) VALUES (?)", (latest + 1,))
    conn.commit()
    conn.close()
    assert any(i["status"] == "error" and "plus récent" in i["label"] for i in doctor.database_items())


def test_unplugged_data_disk_is_an_error(monkeypatch, tmp_path):
    monkeypatch.setenv("PATRICK_DATA_ROOT", str(tmp_path / "absent"))
    assert doctor.disk_items()[0]["status"] == "error"


def test_a_late_local_main_is_announced(tmp_path, monkeypatch):
    """EF7 : `main` local en retard de 350 commits, une session raisonnait sur du vieux code."""
    import subprocess

    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", "-C", str(tmp_path), *args],
                       check=True, capture_output=True)

    monkeypatch.setattr(doctor, "_project_dir", lambda: tmp_path)
    monkeypatch.setattr(doctor, "STALE_MAIN", 2)
    git("init", "-q", "-b", "main")
    git("commit", "-q", "--allow-empty", "-m", "a")
    assert doctor.repository_items()[0]["status"] == "info"                     # pas d'origin/main : rien à comparer
    git("update-ref", "refs/remotes/origin/main", "main")
    assert [i["status"] for i in doctor.repository_items()] == ["ok"]
    git("checkout", "-q", "-b", "suite")
    for name in "bc":
        git("commit", "-q", "--allow-empty", "-m", name)
    git("update-ref", "refs/remotes/origin/main", "suite")
    items = doctor.repository_items()
    assert [i["status"] for i in items] == ["warning"] and "2 commit(s)" in items[0]["label"] and "origin main:main" in items[0]["detail"]
    git("checkout", "-q", "main")
    items = doctor.repository_items()
    assert len(items) == 2 and "pull --ff-only" in items[0]["detail"] and "code ouvert" in items[1]["label"]
