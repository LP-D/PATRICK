"""Partage rendu visible : contrôle croisé des champions des deux PC (IM43), contenu du prochain lot avant l'envoi (AM44), schéma des échanges (AF44).
Bases fictives et dossier partagé fictif sous `tmp_path`."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from test_sync_packets import _base, _exec

from patrick.sync import champion_check, core, exchange_view, packets
from patrick.tracking import db as trackdb
from patrick.webapp.app import app

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


@pytest.fixture
def share(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "state_path", lambda: tmp_path / "etat" / "sync_state.json")
    monkeypatch.setattr(core, "pc_name", lambda: "pc1")
    folder = tmp_path / "partage"
    folder.mkdir()
    return folder


# ------------------------------------------------------------------------------------------------------------- IM43

def test_each_kind_of_difference_is_counted_apart():
    mine = {"A|1": ["r1", "2026-12-22", 1, "aa"], "B|1": ["r2", "2026-12-22", 1, "bb"], "C|1": ["r3", "2026-12-22", 1, "cc"], "D|1": ["r4", "2026-12-22", 1, "dd"],
            "E|1": ["r5", "2026-12-22", 1, None], "F|5": ["r6", None, None, "ff"], "G|1": ["r7", "2026-12-22", 1, "gg"]}
    theirs = {**mine, "B|1": ["autre", "2026-12-20", 0, "zz"], "C|1": ["r3", "2026-12-22", 0, "cc"], "D|1": ["r4", "2026-12-21", 0, "xx"], "H|1": ["r8", None, None, None]}
    del theirs["G|1"]
    out = champion_check.compare(mine, theirs)
    assert (out["n"], out["same"], out["only_here"], out["only_there"]) == (6, 3, 1, 1)
    assert (out["other_champion"], out["other_signal"], out["other_model"], out["older_signal"], out["unknown_model"]) == (1, 1, 1, 1, 1)
    assert out["examples"] == {"other_champion": ["B h1"], "other_signal": ["C h1"], "other_model": ["D h1"]}


def _champion(tmp_path):
    path, model = _base(tmp_path, ["a"]), tmp_path / "m.joblib"
    model.write_bytes(b"modele")
    trial = trackdb.connect(str(path)).execute("SELECT trial_id FROM trial WHERE run_id = 'a' LIMIT 1").fetchone()[0]
    _exec(path, "UPDATE trial SET artifact_path = ? WHERE trial_id = ?", str(model), trial)
    _exec(path, "DELETE FROM champion")
    _exec(path, "INSERT INTO champion (target, horizon, run_id, trial_id, reason, promoted_at) VALUES ('AAA', 1, 'a', ?, 'first', '2026-12-01')", trial)
    _exec(path, "INSERT INTO prediction (trial_id, ts, split, y_pred) VALUES (?, '2030-01-02', 'live', 1)", trial)
    return path, model


def test_two_pcs_compare_their_champions_through_one_small_file(tmp_path, share):
    path, model = _champion(tmp_path)
    out = {"actions": [], "skipped": []}
    champion_check.run(str(share), str(path), out, NOW)
    published = json.loads((share / "champions-pc1.json").read_text(encoding="utf-8"))
    run, day, side, fingerprint = published["champions"]["AAA|1"]
    assert (run, day, side) == ("a", "2030-01-02", 1) and len(fingerprint) == 16 and out["skipped"] == []
    assert champion_check.last_result()["peers"] == []

    (share / "champions-pc2.json").write_text(json.dumps({**published, "pc": "pc2"}), encoding="utf-8")
    (share / "champions-pc2 (1).json").write_text(json.dumps({**published, "pc": "pc2"}), encoding="utf-8")          # copie en conflit
    champion_check.run(str(share), str(path), out, NOW + timedelta(hours=1))
    assert champion_check.last_result()["peers"] == [], "pas plus d'une fois toutes les six heures"
    model.write_bytes(b"autre modele")
    champion_check.run(str(share), str(path), out, NOW + timedelta(hours=7))
    peers = champion_check.last_result()["peers"]
    assert [(p["pc"], p["same"], p["other_model"]) for p in peers] == [("pc2", 0, 1)]


def test_an_unreadable_share_is_reported_never_raised(tmp_path, share):
    path, _ = _champion(tmp_path)
    out = {"actions": [], "skipped": []}
    champion_check.run(str(share / "absent" / "\0"), str(path), out, NOW)
    assert len(out["skipped"]) == 1 and core.report_code(out["skipped"][0]) == "champion_check"


# ------------------------------------------------------------------------------------------------------------- AM44

def test_the_preview_announces_exactly_what_the_next_lot_holds(tmp_path, share):
    path, model = _champion(tmp_path)
    conn = trackdb.connect(str(path))
    try:
        seen = packets.preview(conn, packets.Shared(), models_roots=[str(tmp_path)], store_root=str(tmp_path / "store"))
    finally:
        conn.close()
    packet = packets.build(str(path), tmp_path / "w.db", packets.Shared(), models_roots=[str(tmp_path)], store_root=str(tmp_path / "store"))
    assert [r["run_id"] for r in seen["runs"]] == packet.selection.runs and seen["jobs"] == len(packet.selection.jobs)
    assert seen["champions"] == len(packet.selection.champions) and set(seen["registers"]) == set(packet.selection.registers)
    assert seen["models"] == packet.meta["models"]["included"] == 1 and seen["bytes"] == model.stat().st_size
    assert (seen["waiting"], seen["lots"]) == (1, 1)


def test_the_page_shows_the_next_lot_the_map_and_the_check(tmp_path, share, monkeypatch):
    path, _ = _champion(tmp_path)
    _exec(path, "INSERT INTO sync_received (pc, number, sha256, created_at, runs, champions, received_at) VALUES ('pc2', 1, 'x', '2026-12-22', 3, 1, '2026-12-22 08:00:00')")
    assert exchange_view.next_lot(str(share), str(path)) is None                     # rien d'appris du partage : inconnu, pas « rien à envoyer »
    packets._save_cache({"folder": str(share), "share": {}, "packets": {}})
    champion_check._write(champion_check._local("champion_check.json"), {"at": NOW.isoformat(), "peers": [
        {"pc": "pc2", "created_at": NOW.isoformat(), **champion_check.compare({"A|1": ["r1", None, None, None]}, {"A|1": ["r2", None, None, None]})}]})
    from patrick.webapp.routes import settings
    monkeypatch.setattr(settings, "_db_path", lambda: str(path))
    monkeypatch.setattr(settings.sync, "configured_folder", lambda: str(share))
    monkeypatch.setattr(packets, "enabled", lambda: True)
    for lang, words in (("fr", ("ce PC", "Un autre champion", "Contenu du prochain lot")), ("en", ("this PC", "Another champion", "Content of the next batch"))):
        client = TestClient(app)
        client.cookies.set("patrick_lang", lang)
        page = client.get("/fragments/reglages/echange").text
        assert all(w in page for w in words) and "A h1" in page and "app_xchg" not in page
        lot = client.get("/fragments/reglages/prochain-lot").text
        assert "/runs/a/detail" in lot and "app_xchg" not in lot
