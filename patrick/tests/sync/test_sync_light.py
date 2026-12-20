"""Étape 3 de l'envoi par run (ADR 0047) : publication complète une fois par mois quand les runs partent par lots (réglage `sync_light`,
coupé par défaut), passage de `sync auto` noté pour Réglages > Partage, et lecture de l'état de l'échange sans toucher au dossier partagé.
Bases et partages sous `tmp_path`, jamais les vrais."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from test_sync_packets import (  # noqa: F401 -- `pc1`, `pc2`, `share` : fixtures
    PC,
    _finish,
    _sent,
    pc1,
    pc2,
    share,
)
from typer.testing import CliRunner

from patrick.cli import app as cli_app
from patrick.sync import core as sync
from patrick.sync import exchange_view, packets
from patrick.sync import merge as sync_merge
from patrick.tracking import db as trackdb


@pytest.fixture(autouse=True)
def _no_pause(monkeypatch):
    monkeypatch.setattr(sync_merge, "PAUSE_S", 0)


def _light(pc: PC, on: bool = True, *, packets_on: bool = True, merged: bool = True) -> PC:
    pc.packets_on = packets_on
    pc.use()
    sync.settings_mod.save({sync.KEY_SYNC_LIGHT: on, sync.KEY_MIN_PUSH_HOURS: None})      # pas de délai imposé par le test : le réglage décide
    if merged:
        sync.save_state(wealth_mode="merge")
    return pc


def _auto(pc: PC, share: Path, **kw) -> dict:  # noqa: F811
    """Un passage complet comme la tâche horaire, sans le réglage `sync_min_push_hours: 0` que pose `PC.use`."""
    return sync.auto(str(share), only="push", db_path=str(pc.db), store_root=str(pc.dir / "store"), models_roots=[],
                     models_dir=str(pc.dir / "models"), backup_dir=str(pc.dir / "backups"), **kw)


def _new_run(pc: PC, run_id: str) -> None:
    conn = trackdb.connect(str(pc.db))
    trackdb.create_run(conn, run_id, f"T_{run_id}", 5, f"snap_{pc.name}", json.dumps({}), "cfg", "sha", 1)
    conn.close()
    _finish(pc.db, [run_id])


def _actions(out: dict) -> list[str]:
    return [a.split(" :")[0] for a in out["actions"]]


# --------------------------------------------------------------------------
# Allègement : la publication complète une fois par mois
# --------------------------------------------------------------------------

def test_light_is_off_by_default(pc1):  # noqa: F811
    pc1.use()
    sync.settings_mod.save({sync.KEY_MIN_PUSH_HOURS: None})
    assert sync.light_mode() == {"requested": False, "active": False, "blocker": None, "days": 30}
    assert sync._min_push_hours(None) == 24


def test_light_has_no_effect_without_the_packets_or_before_the_wealth_merge(pc1):  # noqa: F811
    _light(pc1, packets_on=False)
    assert sync.light_mode()["blocker"] == "packets_off" and sync._min_push_hours(None) == 24
    _light(pc1, merged=False)
    sync.save_state(wealth_mode=None)
    assert sync.light_mode()["blocker"] == "wealth_not_merged" and sync._min_push_hours(None) == 24
    _light(pc1)
    assert sync.light_mode()["active"] and sync._min_push_hours(None) == 30 * 24


def test_explicit_hours_still_win_over_light(pc1):  # noqa: F811
    _light(pc1)
    assert sync._min_push_hours(0) == 0 and sync._min_push_hours(6) == 6


def test_light_waits_a_month_quietly_while_runs_leave_by_batches(pc1, share, monkeypatch):  # noqa: F811
    pc1.seed(["a"])
    _light(pc1)
    assert "publication" in _actions(_auto(pc1, share))                    # la première publication d'un PC n'attend jamais
    pushed = datetime.fromisoformat(sync.load_state()["pushed_at"])
    _new_run(pc1, "b")
    monkeypatch.setattr(sync, "fingerprint", lambda *a, **k: pytest.fail("l'empreinte relit toute la base : inutile avant le jour dû"))

    out = _auto(pc1, share)

    assert "publication" not in _actions(out) and out["skipped"] == []    # le rythme prévu n'est pas un report
    assert "envoi au fil de l'eau" in _actions(out)                       # le run part quand même, par lot
    assert any("b" in m["runs"] for m in _sent(share).values())
    assert datetime.fromisoformat(out["next_full_push"]) == pushed + timedelta(days=30)
    assert json.loads((share / "manifest.json").read_text(encoding="utf-8"))["runs"] == 1


def test_light_publishes_once_the_month_is_over_or_when_asked(pc1, share):  # noqa: F811
    pc1.seed(["a"])
    _light(pc1)
    _auto(pc1, share)
    _new_run(pc1, "b")
    assert "publication" in _actions(_auto(pc1, share, min_push_hours=0))  # `sync auto --min-push-hours 0` : tout de suite
    _new_run(pc1, "c")
    sync.save_state(pushed_at=(datetime.now(UTC) - timedelta(days=31)).isoformat(timespec="seconds"))

    assert "publication" in _actions(_auto(pc1, share))
    assert json.loads((share / "manifest.json").read_text(encoding="utf-8"))["runs"] == 3


def test_status_does_not_ask_to_publish_before_the_light_month_is_over(pc1, share, monkeypatch):  # noqa: F811
    pc1.seed(["a"])
    _light(pc1)
    _auto(pc1, share)
    _new_run(pc1, "b")
    real_fingerprint = sync.fingerprint
    monkeypatch.setattr(sync, "fingerprint", lambda *a, **k: pytest.fail("pas d'empreinte avant le jour dû, comme `auto`"))

    st = sync.status(str(share), db_path=str(pc1.db))
    assert st["need_push"] is False and st["local_changed"] is False and st["next_full_push"]
    assert "À faire : rien, tout est à jour" in CliRunner().invoke(cli_app, ["sync", "status", "--folder", str(share)]).output

    monkeypatch.setattr(sync, "fingerprint", real_fingerprint)
    sync.save_state(pushed_at=(datetime.now(UTC) - timedelta(days=31)).isoformat(timespec="seconds"))
    assert sync.status(str(share), db_path=str(pc1.db))["need_push"] is True            # le mois passé : publier de nouveau


def test_without_light_the_daily_rhythm_is_unchanged(pc1, share):  # noqa: F811
    pc1.seed(["a"])
    _light(pc1, on=False)
    _auto(pc1, share)
    _new_run(pc1, "b")
    out = _auto(pc1, share)
    assert "publication" not in _actions(out) and "dernière publication il y a" in out["skipped"][0] and "next_full_push" not in out


def test_setup_switches_light_and_says_why_it_waits(pc1, share, monkeypatch):  # noqa: F811
    pc1.use()
    runner = CliRunner()
    out = runner.invoke(cli_app, ["sync", "setup", "--folder", str(share), "--no-packets", "--light"])
    assert out.exit_code == 0, out.output
    assert sync.settings_mod.load()[sync.KEY_SYNC_LIGHT] is True and "sans effet" in out.output and "--packets" in out.output
    out = runner.invoke(cli_app, ["sync", "setup", "--folder", str(share), "--no-light"])
    assert sync.settings_mod.load()[sync.KEY_SYNC_LIGHT] is False and "Allègement coupé" in out.output


# --------------------------------------------------------------------------
# Dernier passage noté
# --------------------------------------------------------------------------

def test_a_pass_is_recorded_with_its_code_and_since_when(pc1):  # noqa: F811
    pc1.use()
    t0 = datetime(2026, 12, 15, 9, tzinfo=UTC)
    missing = "dossier de partage introuvable (F:\\PATRICK) : le client Google Drive est-il lancé ?"
    first = sync.record_pass("push", actions=[], skipped=[missing], now=t0)
    again = sync.record_pass("push", actions=[], skipped=[missing], now=t0 + timedelta(hours=5))
    assert first["code"] == again["code"] == "share_missing" and again["since"] == t0.isoformat(timespec="seconds")
    ok = sync.record_pass("push", actions=["envoi au fil de l'eau : 2 run(s) en 1 lot(s), 0,6 Mo"], skipped=[], now=t0 + timedelta(hours=6))
    assert ok["code"] == "ok" and ok["since"] == ok["at"]
    sync.record_pass("pull", actions=[], skipped=[], refused="base verrouillée", now=t0)
    passes = sync.load_passes()
    assert set(passes) == {"push", "pull"} and passes["pull"]["code"] == "refused"


@pytest.mark.parametrize("line, code", [
    ("dossier de partage introuvable (F:\\x) : le client Google Drive est-il lancé ?", "share_missing"),
    ("fusion reportée : un entraînement est en cours", "training"),
    ("publication reportée : le partage contient des données pas encore fusionnées (lance la synchronisation avec PATRICK fermé)",
     "not_merged"),
    ("publication reportée : dernière publication il y a 2.0 h (au moins 24 h entre deux publications)", "too_soon"),
    ("réception des runs de pc2 : lot n° 4 : 3.0 Go à copier pour 2.0 Go libres : il faut en garder 9.0", "disk_low"),
    ("réception des runs de pc2 : lot n° 4 : pas encore entièrement recopié par le dossier partagé", "share_copying"),
    ("envoi des runs : quelque chose d'imprévu", "send"),
    ("synchronisation reportée : Le disque de données D:\\ est introuvable.", "data_missing"),
])
def test_report_codes(line, code):
    assert sync.report_code(line) == code


def test_the_command_records_a_missing_share_drive(tmp_path, pc1):  # noqa: F811
    pc1.use()
    missing = tmp_path / "F" / "PATRICK"
    result = CliRunner().invoke(cli_app, ["sync", "auto", "--folder", str(missing)])
    assert result.exit_code == 0, result.output
    record = sync.load_passes()["all"]
    assert record["code"] == "share_missing" and record["folder"] == str(missing) and record["skipped"][0]["code"] == "share_missing"


# --------------------------------------------------------------------------
# Lecture pour Réglages > Partage
# --------------------------------------------------------------------------

def test_a_missing_share_folder_no_longer_wipes_what_was_already_sent(pc1, share):  # noqa: F811
    pc1.seed(["a", "b"]).use()
    pc1.auto(share)
    cache = packets._cache_path().read_text(encoding="utf-8")
    gone = share.with_name("share-ailleurs")
    share.rename(gone)                                                    # Google Drive arrêté : plus de lecteur F:

    with pytest.raises(sync.SyncError, match="introuvable"):
        packets.read_shared(str(share))
    assert packets._cache_path().read_text(encoding="utf-8") == cache    # les runs déjà partis restent connus


def test_overview_while_the_share_drive_is_away(pc1, share, monkeypatch):  # noqa: F811
    pc1.seed(["a", "b"]).use()
    pc1.auto(share)
    _new_run(pc1, "c")
    sync.record_pass("push", actions=[], skipped=["dossier de partage introuvable (F:) : le client Google Drive est-il lancé ?"],
                     now=datetime.now(UTC) - timedelta(days=2))
    share.rename(share.with_name("share-ailleurs"))
    for name in ("fingerprint", "remote_stamp"):                          # ni l'empreinte de la base, ni le partage
        monkeypatch.setattr(sync, name, lambda *a, **k: pytest.fail("lecture lourde"))
    monkeypatch.setattr(packets, "_read_shared", lambda *a, **k: pytest.fail("lecture du partage"))

    view = exchange_view.overview(str(share), str(pc1.db))

    assert view["folder_found"] is False and view["packets_on"] is True
    assert view["waiting"]["runs"] == 1 and view["waiting"]["oldest"]["at"]
    assert view["sent"]["number"] == 1 and view["sent"]["runs"] == 2 and view["sent_lots"] == 1
    assert [r["code"] for r in view["reports"]] == ["share_missing"]
    assert view["reports"][0]["since"]["age_min"] >= 2 * 24 * 60 - 1
    assert view["last_pass"]["kind"] == "push"


def test_overview_lists_the_lots_received_from_the_other_pc(pc1, pc2, share):  # noqa: F811
    pc1.seed(["a", "b"])
    pc1.auto(share)
    pc2.seed(["z"])
    pc2.auto(share)

    view = exchange_view.overview(str(share), str(pc2.db))

    assert view["received"]["total"] == 1 and view["received"]["runs"] == 2
    assert [(r["pc"], r["number"], r["runs"]) for r in view["received"]["recent"]] == [("pc1", 1, 2)]
    assert view["waiting"]["runs"] == 0 and view["sent"]["number"] == 1


def test_overview_without_cache_database_or_folder_does_not_fail(pc1, tmp_path):  # noqa: F811
    pc1.use()
    assert exchange_view.overview(None, str(pc1.db)) == {"folder": None}
    view = exchange_view.overview(str(tmp_path / "jamais"), str(tmp_path / "absente.db"))
    assert view["waiting"] is None and view["sent"] is None and view["received"]["total"] == 0
    assert [r["code"] for r in view["reports"]] == ["share_missing"] and view["last_pass"] is None


def test_overview_writes_nothing(pc1, share):  # noqa: F811
    def files() -> dict:
        # `-shm` : index de mémoire partagée que SQLite tient pour tout lecteur d'une base en WAL, lecture seule comprise
        return {p: p.stat().st_mtime_ns for p in pc1.dir.rglob("*") if p.is_file() and not p.name.endswith("-shm")}

    pc1.seed(["a"]).use()
    pc1.auto(share)
    before = files()
    shared_before = {p: p.stat().st_mtime_ns for p in share.rglob("*")}
    exchange_view.overview(str(share), str(pc1.db))
    assert files() == before
    assert {p: p.stat().st_mtime_ns for p in share.rglob("*")} == shared_before


def test_status_says_the_share_is_away_not_empty(pc1, share):  # noqa: F811
    pc1.seed(["a"]).use()
    st = sync.status(str(share.with_name("ailleurs")), db_path=str(pc1.db))
    assert st["folder_found"] is False and st["remote"] is None
