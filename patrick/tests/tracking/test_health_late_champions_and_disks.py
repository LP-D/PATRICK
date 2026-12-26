"""`/sante` (CO5, CO6, CO7, AF7) : un champion à jour ne cache plus les autres, le disque des données est mesuré, les défauts sont en tête."""
from __future__ import annotations

import re
import shutil
from collections import namedtuple
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_fund_selection import World

from patrick.data.store import DataStore
from patrick.tracking import health
from patrick.webapp.app import app

MONDAY = datetime(2026, 11, 16, 9, 0, tzinfo=UTC)          # lundi, avant toute clôture américaine : la dernière séance due est le vendredi 13
Usage = namedtuple("Usage", "total used free")


@pytest.fixture
def world(conn, monkeypatch):
    return World(conn, monkeypatch)


def _promoted(conn, target: str, stamp: str) -> None:
    conn.execute("UPDATE champion SET promoted_at = ? WHERE target = ?", (stamp, target))
    conn.commit()


# --------------------------------------------------------------------------------------------- signaux (CO5)

def test_one_up_to_date_champion_does_not_hide_the_late_ones(conn, world):
    world.cell("AAPL", 1, live=("2026-11-13", 3, 0.6))
    for horizon in (1, 3, 5):
        world.cell("MSFT", horizon, live=("2026-11-03", 3, 0.6))

    check = health._signals(conn, MONDAY)

    assert check["status"] == "error" and check["value"] == "2026-11-13"            # la date la plus récente reste une information
    assert (check["detail"]["total"], check["detail"]["late"], check["detail"]["never"]) == (4, 3, 0)
    assert check["detail"]["examples"][0] == {"series": "MSFT", "horizon": 1, "day": "2026-11-03"}


def test_the_status_follows_the_share_of_late_champions(conn, world):
    for horizon in range(1, 10):
        world.cell("AAPL", horizon, live=("2026-11-13", 3, 0.6))
    assert health._signals(conn, MONDAY)["status"] == "ok"
    world.cell("MSFT", 1, live=("2026-11-03", 3, 0.6))
    assert health._signals(conn, MONDAY)["status"] == "warning"                      # 1 sur 10
    for horizon in (2, 3, 4):
        world.cell("MSFT", horizon, live=("2026-11-03", 3, 0.6))
    assert health._signals(conn, MONDAY)["status"] == "error"                        # 4 sur 13


@pytest.mark.parametrize("target, day, late", [
    ("AAPL", "2026-11-13", 0),            # vendredi, lu un lundi matin : le week-end ne compte pas
    ("AAPL", "2026-11-11", 0),            # deux séances : la passe du jour et un jour férié peuvent les expliquer
    ("AAPL", "2026-11-10", 1),            # trois séances
    ("BTC-USD", "2026-11-13", 0),         # crypto : samedi et dimanche sont des séances, dernière due le 15
    ("BTC-USD", "2026-11-12", 1),
    ("EURUSD=X", "2026-11-16", 0),        # la barre d'une paire se lit dès minuit : signal daté du jour, jamais « en avance »
])
def test_lateness_is_counted_in_sessions_of_the_market(conn, world, target, day, late):
    world.cell(target, 1, live=(day, 3, 0.6))
    assert health._signals(conn, MONDAY)["detail"]["late"] == late


def test_days_without_quotes_seen_by_the_last_download_are_not_late(conn, world, monkeypatch):
    """Semaine dorée : Tokyo ferme du lundi 3 au mercredi 5 mai 2027."""
    world.cell("7203.T", 1, live=("2027-04-30", 3, 0.6))
    now = datetime(2027, 5, 6, 1, 0, tzinfo=UTC)
    observed = {"7203.T": {"source": "yfinance", "date_max": "2027-04-30", "checked_at": "2027-05-05T22:00:00+00:00"}}
    assert health._signals(conn, now)["detail"]["late"] == 1                         # rien de téléchargé : le calendrier seul fait foi

    monkeypatch.setattr(DataStore, "_read_series_index", lambda self: observed)
    assert health._signals(conn, now)["detail"]["late"] == 0

    observed["7203.T"]["date_max"] = "2027-05-05"                                      # les cours sont là, le modèle ne les a pas lus
    assert health._signals(conn, now)["detail"]["late"] == 1


def test_a_series_that_stopped_quoting_is_not_excused_for_ever(conn, world, monkeypatch):
    world.cell("AAPL", 1, live=("2026-10-01", 3, 0.6))
    monkeypatch.setattr(DataStore, "_read_series_index", lambda self: {
        "AAPL": {"source": "yfinance", "date_max": "2026-10-01", "checked_at": "2026-11-15T22:00:00+00:00"}})
    assert health._signals(conn, MONDAY)["detail"]["late"] == 1


def test_a_champion_without_any_signal_is_counted_apart(conn, world):
    world.cell("AAPL", 1, live=("2026-11-13", 3, 0.6))
    world.cell("MSFT", 1, live=None)
    _promoted(conn, "MSFT", "2026-11-13 23:00:00")
    fresh = health._signals(conn, MONDAY)
    assert fresh["status"] == "ok" and (fresh["detail"]["new"], fresh["detail"]["never"]) == (1, 0)      # vient d'être promu

    _promoted(conn, "MSFT", "2026-10-20 10:00:00")
    old = health._signals(conn, MONDAY)
    assert old["status"] == "error" and (old["detail"]["never"], old["detail"]["late"]) == (1, 0)        # 1 champion sur 2


def test_signals_are_still_counted_when_the_data_disk_is_away(conn, world, monkeypatch, tmp_path):
    world.cell("AAPL", 1, live=("2026-11-13", 3, 0.6))
    monkeypatch.delenv("PATRICK_STORE_ROOT", raising=False)
    monkeypatch.setenv("PATRICK_DATA_ROOT", str(tmp_path / "debranche"))
    assert health._signals(conn, MONDAY)["status"] == "ok"


def test_counting_signals_never_reads_the_whole_prediction_table(conn, world):
    """OP5 : 58 millions de lignes, dont 160 000 signaux réels ; la lecture passe toujours par un index."""
    for horizon in range(1, health.live_rows.FULL_READ_FROM + 2):
        world.cell("AAPL", horizon, live=("2026-11-13", 3, 0.6), dm_p=None)
    asked = []
    conn.set_trace_callback(asked.append)
    health._signals(conn, MONDAY)
    conn.set_trace_callback(None)
    reads = [sql for sql in asked if "FROM prediction" in sql]
    assert len(reads) == 1
    plan = " ".join(row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + reads[0]))
    assert "SEARCH prediction USING" in plan and "SCAN prediction" not in plan, plan


# --------------------------------------------------------------------------------------------- disques (CO6, CO7)

def _keys(conn, tmp_path):
    items = health.checks(conn, MONDAY, lambda *a, **k: (_ for _ in ()).throw(OSError("schtasks")), db_file=str(tmp_path / "patrick.db"))
    return {c["key"]: c for c in items}


def test_the_same_disk_gives_a_single_line(conn, tmp_path):
    assert "data_disk" not in _keys(conn, tmp_path)


def test_the_data_disk_is_measured_when_it_is_another_one(conn, tmp_path, monkeypatch):
    root = tmp_path / "donnees"
    root.mkdir()
    monkeypatch.setenv("PATRICK_DATA_ROOT", str(root))
    monkeypatch.setattr(health, "_volume", lambda path: 2 if Path(path) == root else 1)
    monkeypatch.setattr(health.shutil, "disk_usage", lambda p: Usage(0, 0, 10e9 if Path(p) == root else 400e9))

    items = _keys(conn, tmp_path)

    assert (items["disk"]["status"], items["disk"]["value"]) == ("ok", 400.0)
    assert (items["data_disk"]["status"], items["data_disk"]["value"], items["data_disk"]["detail"]) == ("error", 10.0, str(root))


def test_an_unplugged_data_disk_is_absent_never_another_disks_space(conn, tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DATA_ROOT", str(tmp_path / "debranche"))
    away = _keys(conn, tmp_path)["data_disk"]
    assert (away["status"], away["value"], away["detail"]) == ("error", None, str(tmp_path / "debranche"))


def test_a_disk_that_restarts_during_the_reading_is_absent(conn, tmp_path, monkeypatch):
    root = tmp_path / "donnees"
    root.mkdir()
    monkeypatch.setenv("PATRICK_DATA_ROOT", str(root))
    real = shutil.disk_usage

    def restarting(path):
        if Path(path) == root:
            raise OSError(21, "Le périphérique n'est pas prêt")
        return real(path)
    monkeypatch.setattr(health, "_volume", lambda path: 2 if Path(path) == root else 1)
    monkeypatch.setattr(health.shutil, "disk_usage", restarting)
    away = _keys(conn, tmp_path)["data_disk"]
    assert (away["status"], away["value"]) == ("error", None)


def test_a_missing_database_folder_does_not_show_the_home_disk(tmp_path):
    check = health._disk(str(tmp_path / "absent" / "patrick.db"))
    assert (check["status"], check["value"]) == ("error", None)


# --------------------------------------------------------------------------------------------- page (AF7)

def _page(monkeypatch, items, lang="fr") -> str:
    monkeypatch.setattr(health, "checks", lambda conn: items)
    client = TestClient(app)
    client.cookies.set("patrick_lang", lang)
    response = client.get("/fragments/health-checks")
    assert response.status_code == 200
    return response.text


ITEMS = [health._check("job_errors", "ok", 0), health._check("live_failures", "warning", 2, []), health._check("backup", "unknown", None, "panne"),
         health._check("disk", "ok", 200.0, 12.0), health._check("data_disk", "error", None, "D:\\DONNEES"),
         health._check("signals", "error", "2026-11-13", {"total": 40, "late": 12, "never": 3, "new": 1,
                                                          "examples": [{"series": "MSFT", "horizon": 5, "day": "2026-11-03"}]})]


def test_defects_come_first_and_only_correct_checks_are_folded(monkeypatch):
    text = _page(monkeypatch, ITEMS)
    shown, folded = text.split('<details class="fold-more"', 1)
    order = [shown.index(label) for label in ("Disque des données", "Signaux du jour", "Prédictions en échec", "Sauvegarde de la base")]
    assert order == sorted(order)                                      # à corriger, à surveiller, inconnu
    assert "2 contrôles corrects" in folded and "Entraînements en erreur" in folded and "Disque de la base" in folded
    assert not re.search(r"status-(error|warning|pending)", folded)
    assert "absent" in shown and "D:\\DONNEES" in shown
    assert "12 champions sur 40 en retard" in shown and "3 champions sans aucun signal" in shown and "MSFT h5" in shown


def test_nothing_is_folded_without_a_correct_check_and_no_empty_table_when_all_is_well(monkeypatch):
    assert "fold-more" not in _page(monkeypatch, [ITEMS[1]])
    well = _page(monkeypatch, [ITEMS[0], ITEMS[3]])
    assert well.count("<table") == 1 and "<table" not in well.split("fold-more")[0]


def test_a_defect_is_one_sentence_and_one_button_with_the_rest_folded(monkeypatch):
    """VI7 : le constat et le bouton d'abord ; la marche à suivre et les exemples derrière « Détail »."""
    text = _page(monkeypatch, [ITEMS[5]])
    shown, folded = text.split('<details class="hl-more">', 1)
    assert "12 champions sur 40 en retard" in shown and shown.count("btn-secondary") == 1
    assert "MSFT h5" not in shown and "MSFT h5" in folded and 'class="hl-fix"' in folded


def test_the_fragment_is_translated(monkeypatch):
    text = _page(monkeypatch, ITEMS, "en")
    assert "2 correct checks" in text and "12 champions out of 40 late" in text and "Data disk" in text and "missing" in text
    assert not re.search(r"\bhl_\w+", text)


def test_the_unplugged_disk_message_is_translated_too(monkeypatch, tmp_path):
    monkeypatch.setenv("PATRICK_DATA_ROOT", str(tmp_path / "debranche"))
    message = health.paths.data_root_problem()
    text = _page(monkeypatch, [health._check("champion_models", "unknown", None, message)], "en")
    assert "est introuvable" not in text and "debranche" in text
