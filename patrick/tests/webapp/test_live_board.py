"""Tableau de bord du résultat réel (`tracking/live_board.py`, page `/reel`)."""
from __future__ import annotations

import datetime as dt
import html
import json

import pytest
from fastapi.testclient import TestClient
from test_fund_selection import World

from patrick.tracking import db as trackdb
from patrick.tracking import live_board, ranking
from patrick.webapp.app import app
from patrick.webapp.routes import analysis as analysis_routes

TODAY = dt.date(2026, 3, 2)
DAYS = [d.isoformat() for d in (dt.date(2026, 1, 5) + dt.timedelta(days=i) for i in range(40)) if d.weekday() < 5]


@pytest.fixture
def world(conn, monkeypatch):
    return World(conn, monkeypatch)


def _live(conn, trial_id: int, rows: list[tuple]) -> None:
    """`rows` : (jour, classe annoncée, hausse réalisée ou None, P(hausse))."""
    conn.executemany("INSERT INTO prediction (trial_id, ts, split, y_true, y_pred, y_proba, p_up) VALUES (?, ?, 'live', ?, ?, 0.6, ?)",
                     [(trial_id, day, y_true, y_pred, p_up) for day, y_pred, y_true, p_up in rows])
    conn.commit()


def test_wilson_interval_brackets_the_rate_and_handles_nothing():
    low, high = live_board.wilson(60, 100)
    assert 0.49 < low < 0.6 < high < 0.70 and live_board.wilson(0, 0) is None


def test_assets_that_move_together_do_not_count_as_independent_judgements():
    """QT2 : 50 actifs justes ou faux ensemble, quatre semaines sur huit. 2 000 lignes, mais 8 semaines : l'intervalle le dit."""
    rows = [(week, int(week in (0, 1, 4, 5)), 1) for week in range(8) for _ in range(250)]
    blocks = live_board.week_blocks(rows)
    low, high = live_board.block_interval(blocks)
    naive = live_board.wilson(1000, 2000)
    assert naive[1] - naive[0] < 0.05 and high - low > 0.3 and low < 0.5 < high
    week = live_board.week_interval(blocks[0], live_board.between_weeks(blocks))
    assert week[0] < 0.5                                                     # une semaine entière juste ne prouve rien


def test_independent_judgements_keep_about_the_wilson_interval():
    import random
    rng = random.Random(26)
    blocks = live_board.week_blocks((w, int(rng.random() < 0.55), 1) for w in range(40) for _ in range(100))
    hits = sum(b.hits for b in blocks.values())
    naive, wide = live_board.wilson(hits, 4000), live_board.block_interval(blocks)
    assert 0.9 < (wide[1] - wide[0]) / (naive[1] - naive[0]) < 1.6


def test_too_few_weeks_fall_back_on_one_judgement_per_elapsed_horizon():
    blocks = live_board.week_blocks((w, i % 2, 5) for w in range(2) for i in range(500))
    low, high = live_board.block_interval(blocks)
    assert high - low > 0.6 and live_board.block_interval({}) is None         # 10 séances à 5 jours : deux jugements indépendants


def test_the_board_sets_every_score_next_to_the_always_up_strategy(conn, world):
    """40 jugements : toujours « baisse » annoncée dans un marché qui monte 3 fois sur 4. 25 % de bonnes directions, 75 % pour « toujours
    hausse » : l'apport des modèles est de -50 points."""
    tid = world.cell("AAPL", 1, live=None)
    _live(conn, tid, [(day, 0, 1.0 if i % 4 else 0.0, 0.4) for i, day in enumerate(DAYS + [f"2026-02-{d:02d}" for d in range(16, 28)])][:40])

    board = live_board.board(conn, TODAY)

    total = board["total"]
    assert total["n"] == 40 and total["rate"] == 0.25 and total["up_rate"] == 0.75 and total["pred_up_rate"] == 0.0
    assert total["edge"] == pytest.approx(-0.5) and total["ci_low"] < 0.25 < total["ci_high"]
    assert board["n_champions"] == 1 and board["n_models_judged"] == 1
    assert [r["key"] for r in board["by_class"]] == ["equities_us"] and [r["key"] for r in board["by_horizon"]] == [1]
    assert sum(r["n"] for r in board["by_week"]) == 40 and board["by_week"][0]["key"] == "2026-01-05"     # lundi de la première semaine


def test_a_signal_not_yet_judged_is_not_counted_and_small_groups_are_hidden(conn, world):
    tid = world.cell("AAPL", 1, live=None)
    _live(conn, tid, [(DAYS[0], 3, 1.0, 0.7), (DAYS[1], 3, None, 0.7)])

    board = live_board.board(conn, TODAY)

    assert board["total"]["n"] == 1 and board["by_class"] == [] and len(board["by_week"]) == 1


def test_the_re_centred_threshold_is_learned_on_past_weeks_only(conn, world):
    """P(hausse) toujours 0,45 (donc « baisse ») dans un marché qui monte toujours : le seuil recalé sur le passé annonce des hausses."""
    days = [d.isoformat() for d in (dt.date(2025, 1, 6) + dt.timedelta(days=i) for i in range(420)) if d.weekday() < 5][:260]
    tid = world.cell("AAPL", 1, live=None)
    _live(conn, tid, [(day, 0, 1.0, 0.45) for day in days])

    bias = live_board.board(conn, TODAY)["bias"]

    assert bias["n"] == 260 - 200 and bias["rate"] == 0.0 and bias["shadow_rate"] == 1.0 and bias["gain"] == 1.0
    conn.execute("UPDATE prediction SET p_up = NULL")
    conn.commit()
    assert live_board.board(conn, TODAY)["bias"] is None                      # sans P(hausse), rien à recaler


def test_the_combined_view_averages_the_latest_signal_of_each_horizon(conn, world):
    a1, a5, a10 = (world.cell("AAPL", h, live=None) for h in (1, 5, 10))
    solo = world.cell("MC.PA", 1, live=None)
    old = world.cell("TTE.PA", 1, live=None), world.cell("TTE.PA", 5, live=None)
    _live(conn, a1, [("2026-02-26", 0, None, 0.2), ("2026-02-27", 3, None, 0.8)])        # seul le dernier signal compte
    _live(conn, a5, [("2026-02-27", 3, None, 0.7)])
    _live(conn, a10, [("2026-02-27", 0, None, 0.3)])
    _live(conn, solo, [("2026-02-27", 3, None, 0.9)])                                    # un seul horizon : pas un avis d'ensemble
    for tid in old:
        _live(conn, tid, [("2026-01-05", 3, None, 0.9)])                                # trop vieux

    (view,) = live_board.board(conn, TODAY)["consensus"]

    assert view["target"] == "AAPL" and view["direction"] == "UP" and view["score"] == pytest.approx(0.6)
    assert view["n_up"] == 2 and view["n_horizons"] == 3 and view["horizons"] == [1, 5, 10] and view["last"] == "2026-02-27"
    assert view["n_scores"] == 3 and view["n_uncalibrated"] == 3                        # aucun calibrateur d'export ici


def test_the_combined_view_says_how_many_of_its_probabilities_are_raw_scores(conn, world):
    """C33 : une P(hausse) live sans calibrateur d'export (`p_up_calibrated` NULL) est un score brut ; l'avis d'ensemble les compte."""
    a1, a5 = (world.cell("AAPL", h, live=None) for h in (1, 5))
    _live(conn, a1, [("2026-02-27", 3, None, 0.8)])
    _live(conn, a5, [("2026-02-27", 3, None, 0.7)])
    conn.execute("UPDATE prediction SET p_up_calibrated = 1 WHERE trial_id = ?", (a1,))
    conn.commit()
    (view,) = live_board.board(conn, TODAY)["consensus"]
    assert view["n_scores"] == 2 and view["n_uncalibrated"] == 1


def test_the_page_renders_empty_and_with_results_and_is_in_the_navigation(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    analysis_routes._forget("live_board")
    client = TestClient(app)

    empty = client.get("/reel")
    assert empty.status_code == 200 and "Aucune prédiction réelle jugée." in empty.text and 'href="/reel"' in empty.text

    conn = trackdb.connect(str(tmp_path / "patrick.db"))
    tid = World(conn, monkeypatch).cell("AAPL", 1, live=None)
    _live(conn, tid, [(day, 3, 1.0 if i % 3 else 0.0, 0.6) for i, day in enumerate(DAYS)])
    conn.close()
    analysis_routes._forget("live_board")

    page = client.get("/reel")
    assert page.status_code == 200 and "Stratégie sans modèle" in page.text and "Semaine après semaine" in page.text
    assert "Actions US" in page.text and "2026-01-05" in page.text
    # VI6 : la courbe et sa bande, servies en données dans un élément caché (aucun script dans une page à cadre) ; le moteur est chargé
    chart = json.loads(html.unescape(page.text.split('id="home-live-data" hidden>')[1].split("<")[0]))
    assert len(chart["weeks"]) == len(chart["low"]) == len(chart["high"]) > 1 and all(lo <= r <= hi for lo, r, hi in zip(chart["low"], chart["rate"], chart["high"], strict=True))
    assert "home_board.js" in page.text and "chart_kit.js" in page.text and 'id="home-live-chart"' not in empty.text
    frame = client.get("/reel", headers={"Sec-Fetch-Dest": "document"}).text
    assert "corps=1" in frame and "home_board.js" in frame                 # le cadre charge le script avant que le corps n'arrive
    assert " – " in page.text                                        # l'intervalle ne se coupe pas sur deux lignes
    assert client.get("/reel", headers={"Accept-Language": "en"}).status_code == 200


def test_each_champion_gets_its_live_versus_holdout_gap_worst_first(conn, world):
    """D29 : 40 jugements réels à 25 % contre un holdout à 80 % : écart de -55 points, hors de l'intervalle du réel (marqué significatif).
    Un champion bien aligné (réel 75 % contre holdout 75 %) vient après, sans marque."""
    bad, good = world.cell("AAPL", 1, live=None), world.cell("MSFT", 1, live=None)
    days = DAYS + [f"2026-02-{d:02d}" for d in range(16, 28)]
    _live(conn, bad, [(day, 0, 1.0 if i % 4 else 0.0, 0.4) for i, day in enumerate(days)][:40])
    _live(conn, good, [(day, 3, 1.0 if i % 4 else 0.0, 0.6) for i, day in enumerate(days)][:40])
    conn.executemany("INSERT INTO prediction (trial_id, ts, split, y_true, y_pred) VALUES (?, ?, 'holdout', ?, ?)",
                     [(bad, f"2025-0{1 + i // 28}-{i % 28 + 1:02d}", 3, 3 if i < 80 else 0) for i in range(100)]
                     + [(good, f"2025-0{1 + i // 28}-{i % 28 + 1:02d}", 3 if i % 4 else 0, 3) for i in range(100)])
    conn.commit()

    gaps = live_board.board(conn, TODAY)["gaps"]

    assert [g["target"] for g in gaps] == ["AAPL", "MSFT"]
    assert gaps[0]["live_rate"] == 0.25 and gaps[0]["holdout_rate"] == 0.8 and gaps[0]["gap"] == pytest.approx(-0.55)
    assert gaps[0]["significant"] is True and gaps[1]["gap"] == pytest.approx(0.0) and gaps[1]["significant"] is False


def test_the_ranking_compares_assets_on_the_same_day(conn, world):
    """Six actifs, trois montent. Le modèle à 1 jour les classe à l'envers, celui à 5 jours parfaitement et de façon plus tranchée : la moyenne des
    horizons remet l'ordre à l'endroit. Un signal à 5 jours pas encore jugé sert quand même à la moyenne."""
    champions, signals = {}, []
    for i, target in enumerate(("A", "B", "C", "D", "E", "F")):
        up = i >= 3
        champions[2 * i], champions[2 * i + 1] = {"target": target, "horizon": 1}, {"target": target, "horizon": 5}
        for day in DAYS:
            signals.append((2 * i, day, float(up), 0.45 if up else 0.55))
            signals.append((2 * i + 1, f"{day} 00:00:00", None, 0.9 if up else 0.1))
    monkey = ranking._past_rates
    try:
        ranking._past_rates = lambda _conn, first: dict.fromkeys(first, 0.5)
        (row,) = ranking.table(conn, signals, champions, min_assets=6, min_side=2)
    finally:
        ranking._past_rates = monkey
    assert row["horizon"] == 1 and row["n_days"] == len(DAYS) and row["n_assets"] == 6
    assert row["auc"] == {"model": 0.0, "average": 1.0, "past": 0.5} and row["gain"]["average"]["diff"] == 1.0
    assert ranking.table(conn, signals, champions) == []                       # moins de 100 actifs par jour : rien d'affiché


def test_the_past_rise_rate_only_reads_labels_already_due(conn, world):
    tid = world.cell("AAPL", 1, live=None)
    days = [(dt.date(2024, 1, 1) + dt.timedelta(days=i)).isoformat() for i in range(400)]
    conn.executemany("INSERT INTO prediction (trial_id, ts, split, y_true, y_pred, y_proba) VALUES (?, ?, 'test', ?, 3, 0.6)",
                     [(tid, day, 3.0 if i < 300 else 0.0) for i, day in enumerate(days)])
    conn.commit()
    assert ranking._past_rates(conn, {tid: days[300]}) == {tid: 1.0}
    assert ranking._past_rates(conn, {tid: "2025-06-01"}) == {tid: 0.75}
    assert ranking._past_rates(conn, {tid: days[100]}) == {}                    # trop peu de passé


def test_the_page_shows_the_ranking_and_the_asset_page_the_mean_view(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    row = {"horizon": 5, "n_days": 60, "n_assets": 510.0, "auc": {"past": 0.52, "model": 0.51, "average": 0.517},
           "gain": {"average": {"diff": 0.007, "interval": (0.001, 0.013)}, "past": {"diff": 0.01, "interval": None}}}
    monkeypatch.setattr(ranking, "table", lambda *a, **k: [row])
    conn = trackdb.connect(str(tmp_path / "patrick.db"))
    world = World(conn, monkeypatch)
    today = dt.datetime.now(dt.UTC).date().isoformat()
    for horizon, p_up in ((1, 0.8), (5, 0.6)):
        tid = world.cell("AAPL", horizon, live=None)
        _live(conn, tid, [(day, 3, 1.0, 0.6) for day in DAYS] + [(today, 3, None, p_up)])
    assert live_board.consensus_of(conn, "AAPL")["score"] == pytest.approx(0.7) and live_board.consensus_of(conn, "MSFT") is None
    conn.close()
    analysis_routes._forget("live_board")
    client = TestClient(app)
    html = client.get("/reel").text
    assert "Classement entre actifs" in html and "0,517" in html and "+0,007 (+0,001 / +0,013)" in html
    fragment = client.get("/fragments/asset-signals/AAPL").text
    assert "Avis moyen : 70" in fragment and "2 sur 2 à la hausse" in fragment
    analysis_routes._forget("live_board")
