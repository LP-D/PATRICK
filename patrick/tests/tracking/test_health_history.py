"""Page Santé : historique par contrôle (AM6), croissance inhabituelle (IM6), jours restants et seuils (AM4), fournisseurs (IM5), export (IM7),
âge des signaux par marché (AF6), contrôles servis un par un (RA4), remèdes (AM5)."""
from __future__ import annotations

import json
import os
from collections import namedtuple
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from patrick.data.store import DataStore
from patrick.tracking import db as trackdb
from patrick.tracking import health, health_history, weekly_report
from patrick.webapp.app import app

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
Usage = namedtuple("Usage", "total used free")


@pytest.fixture
def base(tmp_path):
    return str(tmp_path / "p.db")


def _past(base, group, name, values):
    """`values` : une mesure par jour, la dernière hier."""
    for ago, value in zip(range(len(values), 0, -1), values, strict=True):
        with health_history.update_json(str(health_history.path(base))) as data:
            day = (NOW - timedelta(days=ago)).date().isoformat()
            data.setdefault("days", {}).setdefault(day, {}).setdefault(group, {})[name] = value


# ------------------------------------------------------------------------------------------------------------- AM6

def test_a_day_keeps_its_worst_state_and_the_strip_covers_thirty_days(base):
    for status in ("unknown", "ok", "error", "ok"):
        health_history.record([health._check("backup", status)], base, NOW)
    health_history.record([health._check("backup", "ok")], base, NOW - timedelta(days=3))
    strip = health_history.strips(base, NOW)["backup"]
    assert len(strip) == 30 and strip[-1] == {"day": "2026-12-23", "status": "error"} and strip[-4]["status"] == "ok" and strip[0]["status"] is None


def test_nothing_is_written_when_nothing_changed_and_old_days_are_dropped(base):
    health_history.record([health._check("backup", "ok")], base, NOW - timedelta(days=100))
    health_history.record([health._check("backup", "ok")], base, NOW)
    stamp = os.stat(health_history.path(base)).st_mtime_ns
    health_history.record([health._check("backup", "ok")], base, NOW)
    assert os.stat(health_history.path(base)).st_mtime_ns == stamp and set(health_history.load(base)["days"]) == {"2026-12-23"}


def test_a_damaged_file_is_set_aside_and_the_history_starts_again(base):
    health_history.path(base).write_text("{coupé", encoding="utf-8")
    assert health_history.strips(base, NOW) == {}
    health_history.record([health._check("backup", "ok")], base, NOW)
    assert health_history.strips(base, NOW)["backup"][-1]["status"] == "ok" and list(health_history.path(base).parent.glob("*.abime"))


# ------------------------------------------------------------------------------------------------------------- AM4

def test_days_left_follow_the_recent_pace(base):
    assert health_history.days_left("disk", 100.0, base, NOW) is None                       # aucune mesure : pas de chiffre inventé
    _past(base, "free", "disk", [140.0, 130.0, 120.0, 110.0])
    assert health_history.days_left("disk", 100.0, base, NOW) == 10.0
    assert health_history.days_left("disk", 160.0, base, NOW) == 16.0                       # un seul grand ménage ne change pas la médiane
    _past(base, "free", "disk", [100.0, 101.0, 102.0, 103.0])
    assert health_history.days_left("disk", 104.0, base, NOW) is None                       # la place ne baisse pas


def test_a_disk_filling_fast_is_watched_before_the_gb_threshold(base, tmp_path, monkeypatch):
    monkeypatch.setattr(health.shutil, "disk_usage", lambda p: Usage(1000e9, 900e9, 100e9))
    assert health._free_space("disk", tmp_path, 0, ("db",), base)["status"] == "ok"
    monkeypatch.setattr(health.health_history, "days_left", lambda *a, **k: 9.0)
    item = health._free_space("disk", tmp_path, 0, ("db",), base)
    assert item["status"] == "warning" and item["gauge"] == {"free": 100.0, "total": 1000.0, "days": 9.0, "holds": ["db"]}


def test_thresholds_are_adjustable_and_checked(monkeypatch, tmp_path):
    monkeypatch.setenv("PATRICK_SETTINGS_PATH", str(tmp_path / "s.json"))
    client = TestClient(app)
    saved = client.post("/api/app/health-limits", json={"health_disk_warn_gb": "200", "health_disk_error_gb": "150"})
    assert saved.status_code == 200 and health_history.thresholds()["health_disk_warn_gb"] == 200
    monkeypatch.setattr(health.shutil, "disk_usage", lambda p: Usage(1000e9, 900e9, 100e9))
    assert health._free_space("disk", tmp_path, 0, ("db",), str(tmp_path / "x.db"))["status"] == "error"
    for bad in ({"health_disk_error_gb": "300"}, {"health_disk_warn_gb": "abc"}, {"health_disk_warn_days": "-1"}):
        assert client.post("/api/app/health-limits", json=bad).status_code == 400
    health_history.set_thresholds({"health_disk_warn_gb": "", "health_disk_error_gb": ""})
    assert health_history.thresholds() == health_history.DEFAULTS


# ------------------------------------------------------------------------------------------------------------- IM6

def test_growth_is_judged_against_the_usual_change(base):
    _past(base, "sizes", "db", [10e9, 10.5e9, 11e9, 11.5e9, 12e9, 12.5e9])
    usual = health_history.growth({"db": int(13e9)}, base, NOW)[0]
    assert usual["usual"] == pytest.approx(0.5e9) and not usual["abnormal"]
    assert health_history.growth({"db": int(16e9)}, base, NOW)[0]["abnormal"]
    assert not health_history.growth({"db": int(9e9)}, base, NOW)[0]["abnormal"]             # une base qui maigrit n'est pas une alerte


def test_growth_says_nothing_before_enough_days_and_a_pc_switched_off_is_not_a_jump(base):
    _past(base, "sizes", "db", [10e9, 10.1e9])
    assert health_history.growth({"db": int(50e9)}, base, NOW)[0]["usual"] is None
    with health_history.update_json(str(health_history.path(base))) as data:
        data["days"] = {f"2026-12-{d:02d}": {"sizes": {"db": 10e9 + i * 1e9}} for i, d in enumerate(range(8, 14))}
    assert not health_history.growth({"db": int(25e9)}, base, NOW)[0]["abnormal"]            # +10 Go en dix jours


def test_caches_are_measured_once_a_day(base, monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(health_history, "_tree_bytes", lambda root: calls.append(root) or 5)
    items = health.checks(None, NOW, db_file=base, only=("growth",))
    health_history.record(items, base)
    health.checks(None, NOW, db_file=base, only=("growth",))
    assert len(calls) == 2 and items[0]["status"] == "unknown"                              # deux dossiers, une fois


# ------------------------------------------------------------------------------------------------------------- IM5

def test_each_provider_shows_its_last_download_and_the_latest_one_decides(monkeypatch):
    stamp = lambda h: (NOW - timedelta(hours=h)).isoformat()
    monkeypatch.setattr(DataStore, "_read_series_index", lambda self: {
        "SPY": {"source": "yfinance", "checked_at": stamp(3)}, "OLD": {"source": "yfinance", "checked_at": stamp(900)},
        "DGS10": {"source": "fred", "checked_at": stamp(60)}})
    monkeypatch.setattr(health, "_alfred_last", lambda: None)
    item = health._providers(NOW)
    assert item["status"] == "warning" and item["detail"] == [{"name": "Yahoo", "hours": 3.0}, {"name": "FRED", "hours": 60.0}, {"name": "ALFRED", "hours": None}]


def test_alfred_is_dated_by_its_cache(monkeypatch, tmp_path):
    from patrick.data import alfred
    monkeypatch.setattr(health.paths, "cache_dir", lambda: tmp_path)
    assert health._alfred_last() is None
    file = tmp_path / f"{alfred.CACHE_PREFIX}GDP.json"
    file.write_text("{}")
    os.utime(file, (NOW.timestamp(), NOW.timestamp()))
    assert health._alfred_last() == NOW


# ------------------------------------------------------------------------------------------------------------- pages

ERROR = health._check("signals", "error", "2026-11-13", {"total": 40, "late": 12, "never": 0, "new": 0, "examples": []},
                      ages=[{"market": "equities_us", "counts": [28, 0, 0, 0, 0, 12]}])


@pytest.mark.parametrize("lang", ["fr", "en"])
def test_a_check_is_served_alone_with_its_remedy_and_its_histogram(monkeypatch, lang):
    monkeypatch.setattr(health, "checks", lambda conn, only=(): [ERROR] if only == ("signals",) else [])
    client = TestClient(app)
    client.cookies.set("patrick_lang", lang)
    text = client.get("/fragments/health-checks/signals").text
    assert text.count("<tr data-status") == 1 and 'data-status="error"' in text and "/sante#nuit" in text and "hl-strip" in text
    assert ("Actions américaines" if lang == "fr" else "US equities") in text and "hl_" not in text.replace("hl-", "")
    assert client.get("/fragments/health-checks/data_disk").text.strip() == ""
    assert client.get("/fragments/health-checks/inconnu").status_code == 404


def test_the_page_asks_for_every_check_and_every_defect_has_a_remedy():
    from patrick.webapp.i18n.health import HEALTH_STRINGS
    page = TestClient(app).get("/sante").text
    assert all(f'data-pending="{key}"' in page for key in health.KEYS) and "health_checks.js" in page
    assert set(health.REMEDIES) == set(health.KEYS) and all(f"hl_{key}_fix" in HEALTH_STRINGS for key in health.KEYS)


def test_the_state_is_readable_as_json_with_and_without_the_server(monkeypatch):
    monkeypatch.setattr(health, "checks", lambda conn: [ERROR, health._check("disk", "ok", 100.0, 1.0)])
    body = TestClient(app).get("/api/app/health").json()
    assert (body["overall"], body["ok"], [c["key"] for c in body["checks"]]) == ("error", False, ["signals", "disk"])
    written = json.loads(health_history.path(trackdb.default_db_path()).read_text(encoding="utf-8"))["last"]
    assert written["overall"] == "error" and written["checks"] == body["checks"]


def test_the_weekly_report_says_how_many_champions_are_late():
    report = {"health": [ERROR, health._check("backup", "warning", 40.0)]}
    assert weekly_report.health_lines(report["health"]) == ["- signals : error (12 champions sur 40 en retard, dernier signal le 2026-11-13)",
                                                            "- backup : warning (40.0)"]
