"""EF5 : `patrick demo` choisit un port libre et n'hérite d'aucun emplacement du vrai PATRICK."""
from __future__ import annotations

import socket
import sqlite3

import pytest

from patrick.system import demo


def test_a_taken_port_is_refused_when_asked_and_avoided_otherwise(monkeypatch):
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        taken = busy.getsockname()[1]
        with pytest.raises(demo.DemoRefused, match=str(taken)):
            demo.free_port(taken)
        monkeypatch.setattr(demo, "DEFAULT_PORT", taken)
        assert demo.free_port() != taken


def test_every_location_is_inside_the_demo_folder(tmp_path):
    env = demo.environment(tmp_path)
    assert {"PATRICK_DB_PATH", "PATRICK_DATA_ROOT", "PATRICK_STORE_ROOT", "PATRICK_CACHE_ROOT", "PATRICK_FEATURE_CACHE_ROOT",
            "PATRICK_FEATURE_CACHE_SHARED_ROOT", "PATRICK_SETTINGS_PATH", "PATRICK_ARTIFACT_BASE"} <= {k for k, v in env.items() if str(tmp_path) in v}
    assert env["PATRICK_LIVE_REFRESH"] == "0" and env["PATRICK_NO_AUTO_WORKER"] == "1" and env["PATRICK_AUTO_UPDATE"] == "0"


def test_a_real_database_is_never_opened(tmp_path, monkeypatch):
    real = tmp_path / "vrai"
    real.mkdir()
    conn = sqlite3.connect(real / "patrick.db")
    conn.execute("CREATE TABLE snapshot (snapshot_id TEXT)")
    conn.commit()
    conn.close()
    before = (real / "patrick.db").read_bytes()
    with pytest.raises(demo.DemoRefused, match="vraies données"):
        demo.prepare(real)
    assert (real / "patrick.db").read_bytes() == before and [p.name for p in real.iterdir()] == ["patrick.db"]
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "maison" / "patrick.db"))
    with pytest.raises(demo.DemoRefused):
        demo.prepare(tmp_path / "maison")


def test_the_real_home_is_refused_even_when_the_environment_points_elsewhere(tmp_path, monkeypatch):
    monkeypatch.setattr(demo.paths, "default_home_dir", lambda: tmp_path / "vraie-maison")
    with pytest.raises(demo.DemoRefused):
        demo.prepare(tmp_path / "vraie-maison")
    assert not (tmp_path / "vraie-maison").exists()
