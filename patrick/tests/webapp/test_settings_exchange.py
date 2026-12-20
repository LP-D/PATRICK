"""Réglages > Partage, bloc « Échange avec les autres PC » (ADR 0047) : chargé après l'affichage, traduit, sans lecture lourde ni accès au
dossier partagé, données échappées. Base, réglages et partage sous `tmp_path`."""
from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from patrick.sync import core as sync
from patrick.sync import packets
from patrick.tracking import db as trackdb
from patrick.webapp.app import app
from patrick.webapp.i18n import core as i18n

URL = "/fragments/reglages/echange"


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_SETTINGS_PATH", str(tmp_path / "pc" / ".patrick" / "settings.json"))
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    monkeypatch.setenv("PATRICK_STORE_ROOT", str(tmp_path / "store"))
    for name in ("fingerprint", "remote_stamp"):                      # la page ne compte pas les lignes de la base et ne lit pas le partage
        monkeypatch.setattr(sync, name, lambda *a, **k: pytest.fail("lecture lourde depuis Réglages"))
    monkeypatch.setattr(packets, "_read_shared", lambda *a, **k: pytest.fail("lecture du partage depuis Réglages"))


@pytest.fixture
def client():
    return TestClient(app, base_url="http://127.0.0.1:8000")


def _share(tmp_path: Path, *, exists: bool = True, packets_on: bool = True) -> Path:
    folder = tmp_path / "share"
    if exists:
        folder.mkdir()
    sync.settings_mod.save({sync.KEY_SYNC_FOLDER: str(folder), packets.KEY_SYNC_PACKETS: packets_on, sync.KEY_PC_NAME: "pc1"})
    return folder


def _received(tmp_path: Path, *rows: tuple) -> None:
    conn = trackdb.connect(str(tmp_path / "patrick.db"))
    with conn:
        conn.executemany("INSERT INTO sync_received (pc, number, sha256, created_at, received_at, runs, champions) "
                         "VALUES (?, ?, 'x', '2026-12-18T10:00:00+00:00', ?, ?, ?)", rows)
    conn.close()


def test_the_page_loads_the_block_after_showing(client):
    page = client.get("/reglages")
    assert page.status_code == 200 and f'data-lazy-url="{URL}"' in page.text


def test_nothing_without_a_shared_folder(client):
    assert client.get(URL).text.strip() == ""


def test_a_missing_drive_is_said_in_both_languages(client, tmp_path):
    folder = _share(tmp_path, exists=False)
    sync.record_pass("push", actions=[], skipped=[f"dossier de partage introuvable ({folder}) : le client Google Drive est-il lancé ?"],
                     now=datetime.now(UTC) - timedelta(days=3))
    fr = client.get(URL)
    assert fr.status_code == 200
    assert "Dossier partagé introuvable : Google Drive est-il lancé ?" in fr.text and "depuis le " in fr.text
    assert "Échange avec les autres PC" in fr.text and "Runs en attente" in fr.text and "il y a 3 jours" in fr.text
    en = client.get(URL, cookies={i18n.LANG_COOKIE: "en"})
    assert "Shared folder not found: is Google Drive running?" in en.text and "Runs waiting" in en.text and "3 days ago" in en.text
    assert "Dossier" not in en.text and "&amp;#39;" not in fr.text


def test_the_latest_lots_received_and_a_hostile_pc_name(client, tmp_path):
    _share(tmp_path)
    now = datetime.now(UTC)
    _received(tmp_path, ("<script>alert(1)</script>", 7, (now - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S"), 12, 1),
              ("pc2", 6, (now - timedelta(hours=5)).strftime("%Y-%m-%d %H:%M:%S"), 50, 0))
    text = client.get(URL).text
    assert "Derniers lots reçus" in text and "Lots reçus" in text
    assert "<script>alert(1)" not in text and "&lt;script&gt;alert(1)&lt;/script&gt;" in text
    assert text.index("&lt;script&gt;") < text.index(">pc2<")                # le plus récent d'abord
    assert "il y a 2 h" in text


def test_light_mode_shows_the_next_full_publication(client, tmp_path):
    _share(tmp_path)
    sync.settings_mod.save({sync.KEY_SYNC_LIGHT: True})
    sync.save_state(wealth_mode="merge", pushed_at=(datetime.now(UTC) - timedelta(days=2)).isoformat(timespec="seconds"))
    text = client.get(URL).text
    assert "allègement : une par mois, prochaine le " in text and "il y a 2 jours" in text
    sync.settings_mod.save({packets.KEY_SYNC_PACKETS: False})
    text = client.get(URL).text
    assert "allègement demandé, sans effet : échange par lots coupé" in text and "coupé" in text


def test_daily_rhythm_is_not_a_report(client, tmp_path):
    _share(tmp_path)
    sync.record_pass("push", actions=[], skipped=["publication reportée : dernière publication il y a 3.0 h (au moins 24 h ...)"])
    text = client.get(URL).text.replace("&#39;", "'")
    assert "banner" not in text and "au plus une par jour" in text and "Dernier passage : à l'instant" in text


def test_an_engine_message_is_shown_and_translated(client, tmp_path):
    _share(tmp_path)
    sync.record_pass("push", actions=[], skipped=["réception des runs de pc2 : lot n° 4 : pas encore entièrement recopié par le dossier partagé"])
    assert "Réception des runs de pc2 : lot n° 4 : pas encore entièrement recopié" in client.get(URL).text   # majuscule en tête
    en = client.get(URL, cookies={i18n.LANG_COOKIE: "en"}).text
    assert "Receiving runs from pc2: batch #4: not fully copied by the shared folder yet" in en


def test_runs_waiting_come_from_the_local_cache(client, tmp_path):
    folder = _share(tmp_path)
    conn = trackdb.connect(str(tmp_path / "patrick.db"))
    with conn:
        trackdb.upsert_snapshot(conn, "s", "h", None, None, None)
        for run_id in ("a", "b", "c"):
            trackdb.create_run(conn, run_id, "T", 5, "s", json.dumps({}), "cfg", "sha", 1)
        conn.execute("UPDATE run SET status = 'done', finished_at = datetime('now', '-3 days')")
    conn.close()
    packets._cache_path().parent.mkdir(parents=True, exist_ok=True)
    packets._cache_path().write_text(json.dumps({"folder": str(folder), "share": {"sha": "x", "runs": ["a"], "jobs": [], "champions": []},
                                                 "packets": {"pc1/000003.json": {"runs": ["b"], "jobs": [], "marks": {}, "champions": [],
                                                                                 "created_at": "2026-12-18T10:00:00+00:00"}}}),
                                     encoding="utf-8")
    text = client.get(URL).text
    assert "lot n° 3 · 1 run · 2026-12-18" in text
    metric = text.split("Runs en attente", 1)[1]
    assert ">1<" in metric.replace(" ", "").replace("\n", "")[:200] and "le plus ancien fini le" in metric


def test_an_unreadable_database_still_opens_the_page(client, tmp_path):
    _share(tmp_path)
    (tmp_path / "patrick.db").write_bytes(b"pas une base sqlite" * 100)
    response = client.get(URL)
    assert response.status_code == 200 and "Base illisible pour l'instant" in response.text.replace("&#39;", "'")


def test_the_status_line_says_the_share_is_away(client, tmp_path, monkeypatch):
    _share(tmp_path, exists=False)
    monkeypatch.setattr(sync, "fingerprint", lambda *a, **k: "fp")         # l'ancien état (JS) la calcule encore
    data = client.get("/api/app/share/status").json()
    assert data["folder_found"] is False and data["remote"] is None
    assert "app_status_remote_missing" in i18n.js_strings("fr")


def test_the_database_is_opened_read_only(tmp_path):
    """La lecture ne migre jamais la base (une migration d'une branche non fusionnée l'abîmerait) : version de schéma inchangée."""
    from patrick.sync import exchange_view

    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE schema_version (version INTEGER)")
    conn.execute("INSERT INTO schema_version VALUES (1)")
    conn.commit()
    conn.close()
    view = exchange_view.overview(str(tmp_path), str(db))
    assert view["received"]["total"] == 0
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == 1
    conn.close()
