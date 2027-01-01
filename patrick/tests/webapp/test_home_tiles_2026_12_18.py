"""Tuiles « au jour le jour » de la Synthèse (demande du 18/12/2026, `webapp/home_tiles.py`) : fonds à la dernière séance, journal des
24 heures, conseils de lancement ; et le tri des encarts de l'accueil."""
from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from patrick.tracking import db, relaunch_stats
from patrick.tracking import jobs as jobs_db
from patrick.webapp import home_tiles


def _snap(name: str, navs: list[tuple[str, float]]) -> dict:
    return {"strategy": {"name": name}, "series": [{"t": d, "nav": v} for d, v in navs]}


def test_each_fund_category_gets_its_own_last_session_never_a_mixed_total():
    overview = {"categories": [
        {"category": "quant", "groups": [{"strategies": [
            _snap("A", [("2026-12-16", 1000.0), ("2026-12-17", 1010.0)]),
            _snap("B", [("2026-12-16", 2000.0), ("2026-12-17", 1980.0)]),
            _snap("Vieux", [("2026-12-10", 500.0), ("2026-12-11", 900.0)]),       # n'a pas coté à la dernière séance : n'y entre pas
        ]}]},
        {"category": "real", "groups": [{"wrapper": "PEA", "strategies": [_snap("PEA 1", [("2026-12-16", 5000.0), ("2026-12-17", 5050.0)])]}]},
        {"category": "lab", "groups": [{"strategies": [_snap("Neuf", [("2026-12-17", 100.0)])]}]},        # un seul jour : rien à dire
    ]}
    quant, real = home_tiles.fund_day(overview)
    assert (quant["category"], quant["date"], quant["day"], quant["n"]) == ("quant", "2026-12-17", "17/12", 2)
    assert quant["delta"] == pytest.approx(-10.0) and quant["pct"] == pytest.approx(-10.0 / 3000.0)
    assert quant["best"]["name"] == "A" and quant["worst"]["name"] == "B"
    assert (real["category"], real["delta"], real["best"]) == ("real", pytest.approx(50.0), None)       # une seule stratégie : pas de palmarès


def test_no_fund_no_line():
    assert home_tiles.fund_day(None) == [] and home_tiles.fund_day({"categories": []}) == []


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "p.db"))
    connection = db.connect(str(tmp_path / "p.db"))
    yield connection
    connection.close()


def _job(conn, target: str, status: str, finished: str, error: str | None = None) -> str:
    job_id = jobs_db.enqueue_job(conn, json.dumps({"objective": {"target_symbol": target, "horizons": [1, 5]}}))
    conn.execute("UPDATE job SET status = ?, finished_at = ?, error = ? WHERE job_id = ?", (status, finished, error, job_id))
    conn.commit()
    return job_id


def test_the_journal_counts_the_last_24_hours_and_leaves_manual_stops_out(conn):
    now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    won = _job(conn, "GC=F", "done", "2026-12-18 09:00:00")
    _job(conn, "SI=F", "error", "2026-12-18 08:00:00", "OperationalError: database is locked")
    _job(conn, "HG=F", "error", "2026-12-18 07:00:00", "Stopped by user")
    _job(conn, "CL=F", "done", "2026-12-16 09:00:00")                                   # avant les 24 heures
    for h, decision in ((1, "challenger_wins"), (5, "champion_wins")):
        relaunch_stats.record_duel(conn, job_id=won, run_id=f"GC_F_h{h}", target="GC=F", horizon=h, decision={"decision": decision})
    conn.execute("UPDATE duel_outcome SET decided_at = '2026-12-18 09:00:00'")
    conn.commit()

    log = home_tiles.journal(conn, now=now)

    assert (log["n_done"], log["n_error"], log["n_new_champions"]) == (1, 1, 1)
    done, error = log["events"]
    assert (done["target"], done["horizons"], done["won"], done["judged"], done["href"]) == ("GC=F", [1, 5], 1, 2, f"/runs/{won}")
    assert (error["kind"], error["target"], error["cause"]) == ("error", "SI=F", "db_locked")


def test_each_pc_shows_its_own_last_finished_run(conn):
    """Un job reçu n'a pas de `worker_pid` ; un arrêt à la main ou un job coupé par l'échange n'est pas un résultat."""
    here = _job(conn, "GC=F", "done", "2026-12-18 08:00:00")
    stopped = _job(conn, "HG=F", "error", "2026-12-18 09:00:00", "Stopped by user")
    conn.execute("UPDATE job SET worker_pid = 12 WHERE job_id IN (?, ?)", (here, stopped))
    cut = _job(conn, "CL=F", "error", "2026-12-18 11:00:00", "Interrompu : importé par patrick sync")
    there = _job(conn, "SI=F", "done", "2026-12-18 10:00:00")
    older = _job(conn, "NG=F", "done", "2026-12-17 10:00:00")
    conn.commit()

    runs = home_tiles.last_runs(conn, dict.fromkeys((cut, there, older), "fixe"), "portable")

    assert [(r["pc"], r["own"], r["target"], r["href"]) for r in runs] == [
        ("portable", True, "GC=F", f"/runs/{here}"), ("fixe", False, "SI=F", f"/runs/{there}")]
    unknown = home_tiles.last_runs(conn, {}, "portable")                            # échange par lots éteint : reçu, origine inconnue
    assert [(r["pc"], r["target"]) for r in unknown] == [("portable", "GC=F"), (None, "SI=F")]


def test_the_origin_of_a_job_comes_from_the_exchange_cache(tmp_path, monkeypatch):
    from patrick.sync import core, exchange_view, packets

    monkeypatch.setenv("PATRICK_SETTINGS_PATH", str(tmp_path / "settings.json"))
    assert exchange_view.job_origins() == {}
    folder = str(tmp_path / "share")
    core.settings_mod.save({core.KEY_SYNC_FOLDER: folder})
    path = packets._cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"folder": folder, "packets": {"fixe/000001.json": {"jobs": ["j1"]}, "portable/000001.json": {"jobs": ["j2"]}}}),
                    encoding="utf-8")
    assert exchange_view.job_origins() == {"j1": "fixe", "j2": "portable"}


def test_the_predictions_pass_reads_its_marker():
    state = {"running": True, "started_at": "2026-12-18T10:23:06+00:00", "finished_at": "2026-12-08T03:58:05+00:00", "done": 3975,
             "failed": 19}
    out = home_tiles.predictions_pass(state)
    assert out["running"] and out["since"] and out["finished"] and (out["done"], out["failed"]) == (3975, 19)
    assert home_tiles.predictions_pass({}) is None


def test_the_advice_tile_summarises_the_next_batch():
    ranked = [{"target": f"T{i}", "key": "fix_leak", "est_minutes": 30.0, "worst": i == 0, "signal": None, "relaunched": i % 2}
              for i in range(8)]
    out = home_tiles.advice(ranked, batch_size=4, shown=3)
    assert (out["total"], out["batch"], out["worst"], out["never"], out["minutes"]) == (8, 4, 1, 2, 120)
    assert [i["target"] for i in out["items"]] == ["T0", "T1", "T2"]
    assert home_tiles.advice([], batch_size=4)["total"] == 0


def test_the_home_page_keeps_only_cards_that_say_something_new():
    """Tri du 18/12/2026 : les questions « données » et « signaux » répétaient « Chiffres clés » et la navigation ; les tuiles du jour
    arrivent en haut. Le gabarit seul fait foi (l'ordre des blocs)."""
    from pathlib import Path

    import patrick.webapp as webapp_pkg

    html = (Path(webapp_pkg.__file__).parent / "templates" / "synthesis.html").read_text(encoding="utf-8")
    blocks = [part.split('"', 1)[0] for part in html.split('data-home-block="')[1:]]
    assert blocks == ["live", "journal", "funds", "board", "advice", "figures", "models", "signal", "classes", "regime", "detail"]
    assert "home-trio" not in html and "home_q_data" not in html and "home_q_signals" not in html


@pytest.mark.parametrize("lang", ["fr", "en"])
def test_the_three_tiles_render_from_their_caches(conn, tmp_path, lang):
    """Rendu réel des fragments (un dictionnaire a une méthode `items` : `advice.items` dans le gabarit itérait sur la méthode)."""
    from fastapi.testclient import TestClient

    import patrick.webapp.app as webapp
    from patrick.webapp import cached_views
    from patrick.webapp.view_cache import Snapshot

    path = str(tmp_path / "p.db")
    _job(conn, "SI=F", "error", datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S"), "OperationalError: database is locked")
    overview = {"categories": [{"category": "quant", "groups": [{"strategies": [
        _snap("A", [("2026-12-16", 1000.0), ("2026-12-17", 1010.0)]), _snap("B", [("2026-12-16", 2000.0), ("2026-12-17", 1980.0)])]}]}]}
    advice = home_tiles.advice([{"target": "GC=F", "key": "fix_leak", "est_minutes": 90.0, "worst": True, "signal": None, "relaunched": 0}],
                               batch_size=50)
    for view, value in ((cached_views.FUND_OVERVIEW, overview), (cached_views.LAUNCH_ADVICE, advice)):
        marker, hard = view.markers(path)
        view.save(Snapshot(value, datetime.now(UTC), marker, hard, {}, 0.1), None, path)
    client = TestClient(webapp.app)

    pages = {name: client.get(f"/fragments/home-{name}?lang={lang}") for name in ("funds", "journal", "advice")}

    assert {name: r.status_code for name, r in pages.items()} == {"funds": 200, "journal": 200, "advice": 200}
    assert "Systematic" in pages["funds"].text
    assert "SI=F" in pages["journal"].text or "Silver" in pages["journal"].text or "Argent" in pages["journal"].text
    assert "/ml" in pages["advice"].text and "<li>" in pages["advice"].text


# --------------------------------------------------------------------------- les tuiles lisent ce que les vrais calculs produisent


def test_the_fund_tile_reads_the_real_fund_overview(conn, monkeypatch):
    """Les tests ci-dessus construisent l'aperçu des fonds à la main : celui-ci passe par `service.overview`, le calcul de la vue en cache."""
    from fund_support import freeze_today, install

    from patrick.fund import service, store

    install(monkeypatch)
    freeze_today(monkeypatch)
    store.create_strategy(conn, "Alpha", "PEA", 10000, "2025-06-02")

    lines = home_tiles.fund_day(service.overview(conn, service.current_date()))

    assert lines and all(line["delta"] is not None and line["n"] >= 1 and line["day"] for line in lines)


def test_the_advice_tile_reads_the_real_advisor(conn):
    """Le calcul de la vue `LAUNCH_ADVICE` (conseiller réel de /ml) sur une base avec un run terminé au score trop beau."""
    from patrick.webapp import cached_views, forms, launch_batches
    from patrick.webapp.i18n.core import STRINGS
    from patrick.webapp.view_cache import Progress

    db.upsert_snapshot(conn, "snap", "h", None, None, None)
    cfg = forms.default_config_dict()
    cfg["objective"].update(target_symbol="^VIX", horizons=[5])
    db.create_run(conn, "r1", "^VIX", 5, "snap", json.dumps(cfg), "c", "s", 42)
    trial = db.create_trial(conn, "r1", "GLOBAL", "XGBoost", "SMOTE", 8, "shap")
    db.mark_best_trial(conn, trial)
    for fold in (1, 2, 3):
        db.add_fold_metrics(conn, trial, fold, "test", {"F1_dir": 0.95, "AUC_ovr_4cls": 0.97})
    db.finish_run(conn, "r1", status="done", n_trials=1)
    launch_batches._advice_cache.clear()
    try:
        out = cached_views._launch_advice(conn.execute("PRAGMA database_list").fetchone()[2], "", Progress({}, {}))
    finally:
        launch_batches._advice_cache.clear()

    assert (out["total"], out["batch"]) == (1, 1)
    assert set(out["items"][0]) >= {"target", "key", "worst"} and out["items"][0]["target"] == "^VIX"
    assert f"adv_{out['items'][0]['key']}_title" in STRINGS
