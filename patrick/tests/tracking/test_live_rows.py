"""Lecture groupée des signaux réels (`tracking/live_rows.py`) : la voie des longues listes rend exactement ce que rend celle des courtes."""
from __future__ import annotations

import itertools
import random

import pytest

from patrick.tracking import db as trackdb
from patrick.tracking import history, live_edge, live_record, live_rows
from patrick.tracking import prediction_archive as archive

TARGETS = [f"SYM{i:02d}" for i in range(24)]
HORIZONS = [1, 5]


@pytest.fixture(scope="module", params=["migrations", "index partiel"])
def conn(tmp_path_factory, request):
    """Deux runs par couple, avec des dates en commun : l'égalité du dernier jour est fréquente. Un couple sur quatre n'a aucun signal réel,
    un sur huit aucune prédiction. L'index des lignes `live` n'existe qu'après l'entretien (`reindex_predictions`) : les deux cas sont lus."""
    conn = trackdb.connect(str(tmp_path_factory.mktemp("base") / "patrick.db"))
    rng = random.Random(7)
    trackdb.upsert_snapshot(conn, "s", "hash", None, None, None)
    for i, (target, horizon) in enumerate(itertools.product(TARGETS, HORIZONS)):
        for version in range(2):
            run_id = f"{target}_{horizon}_{9 - version}"          # l'ordre des noms n'est pas celui des dates
            trackdb.create_run(conn, run_id, target=target, horizon=horizon, snapshot_id="s", config_json="{}", config_hash=run_id,
                               git_sha="x", seed=1)
            conn.execute("UPDATE run SET status = 'done', started_at = ? WHERE run_id = ?", (f"2026-01-0{version + 1}", run_id))
            for n_features in (4, 8):
                trial = trackdb.create_trial(conn, run_id, "GLOBAL", "RandomForest", "SMOTE", n_features, "shap")
                if i % 8 == 7:
                    continue
                for split, month, n in (("test", 1, 28), ("holdout", 2, 14)):
                    trackdb.add_predictions(conn, trial, fold_index=None, split=split, ts=[f"2026-{month:02d}-{d + 1:02d}" for d in range(n)],
                                            y_true=[rng.randrange(4) for _ in range(n)], y_pred=[rng.randrange(4) for _ in range(n)],
                                            y_proba=[rng.random() for _ in range(n)])
                trackdb.add_predictions(conn, trial, fold_index=None, split="shadow", ts=["2026-06-01"], y_true=[None], y_pred=[1], y_proba=[0.5])
                if i % 4 != 3:
                    days = rng.sample(range(1, 7), 4) + [8]
                    trackdb.add_predictions(conn, trial, fold_index=None, split="live", ts=[f"2026-03-{d:02d}" for d in sorted(days)],
                                            y_true=[rng.choice([0.0, 1.0, None]) for _ in days], y_pred=[rng.randrange(4) for _ in days],
                                            y_proba=[rng.random() for _ in days])
            trackdb.mark_best_trial(conn, trial)
    conn.commit()
    if request.param == "index partiel":
        archive.reindex_predictions(conn)
    yield conn
    conn.close()


def _trials(conn):
    return [t for (t,) in conn.execute("SELECT trial_id FROM trial")]


def _both(monkeypatch, read):
    """`(courtes listes, longues listes)` : la même lecture par les deux voies."""
    out = []
    for threshold in (10**9, 1):
        monkeypatch.setattr(live_rows, "FULL_READ_FROM", threshold)
        monkeypatch.setattr(history, "GROUPED_LATEST_FROM", threshold)
        out.append(read())
    assert out[0]
    return out


def test_both_paths_return_the_same_rows_in_the_same_order(conn, monkeypatch):
    trials = _trials(conn)[::2]
    short, long = _both(monkeypatch, lambda: live_rows.fetch(conn, "ts, y_true, y_pred", trials, "y_true IS NOT NULL AND ts >= ?", ("2026-03-02",)))
    assert short == long == sorted(short, key=lambda r: (r[0], r[1])) and {r[0] for r in short} <= set(trials)
    short, long = _both(monkeypatch, lambda: live_rows.latest_ts(conn, trials))
    assert short == long and set(short.values()) == {"2026-03-08"}
    assert live_rows.fetch(conn, "ts", []) == [] and live_rows.latest_ts(conn, []) == {}


def test_a_long_list_never_rereads_every_prediction_of_every_model(conn):
    statements = []
    conn.set_trace_callback(statements.append)
    live_rows.fetch(conn, "ts", range(1, live_rows.FULL_READ_FROM + 1))
    history.latest_predictions_by_target_and_horizon(conn, TARGETS, HORIZONS)
    conn.set_trace_callback(None)
    index = archive.live_index_hint(conn)
    live = [s for s in statements if "split = 'live'" in s and "FROM prediction" in s]
    assert len(live) == 2 and all(f"INDEXED BY {index}" in s for s in live)


def test_the_latest_signals_are_the_same_for_a_long_and_a_short_list_of_targets(conn, monkeypatch):
    short, long = _both(monkeypatch, lambda: history.latest_predictions_by_target_and_horizon(conn, TARGETS, HORIZONS))
    assert short == long and len(short) == 42 and {c["split"] for c in short.values()} == {"live", "holdout"}
    short, long = _both(monkeypatch, lambda: history.latest_predictions_by_target(conn, TARGETS))
    assert short == long


def test_the_live_views_are_the_same_through_both_paths(conn, monkeypatch):
    for read in (lambda: history.live_hit_rate_by_target_and_horizon(conn, TARGETS, HORIZONS, window=3),
                 lambda: history.live_class_tally_by_target_and_horizon(conn, TARGETS, HORIZONS),
                 lambda: live_edge.fetch_judged(conn, TARGETS, HORIZONS), lambda: live_record.records(conn, _trials(conn))):
        short, long = _both(monkeypatch, read)
        assert short == long


def test_direction_metrics_counted_by_sqlite_match_scikit_learn(conn):
    from sklearn.metrics import precision_recall_fscore_support

    out = history.direction_metrics_by_target_and_horizon(conn, TARGETS, HORIZONS)
    assert sum(cell is None for cell in out.values()) == 6 and out.keys() == {(t, h) for t in TARGETS for h in HORIZONS}
    for cell in filter(None, out.values()):
        rows = conn.execute("SELECT y_true >= 2, y_pred >= 2 FROM prediction WHERE trial_id = ? AND split = 'test'", (cell["trial_id"],)).fetchall()
        precision, recall, f1, support = precision_recall_fscore_support(*zip(*rows, strict=True), labels=[0, 1], zero_division=0)
        assert (cell["n"], cell["n_down"], cell["n_up"]) == (len(rows), *support)
        for i, name in enumerate(("DOWN", "UP")):
            expected = None if support[i] < 10 else {"n": support[i], "precision": round(float(precision[i]), 4),
                                                     "recall": round(float(recall[i]), 4), "f1": round(float(f1[i]), 4)}
            assert cell["by_direction"][name] == expected


def test_a_direction_never_predicted_has_a_zero_score_not_an_error():
    up, down, scores = history._direction_scores(30, 12, 0, 0)
    assert (up, down) == (12, 18)
    assert scores["UP"] == {"n": 12, "precision": 0.0, "recall": 0.0, "f1": 0.0} and scores["DOWN"]["recall"] == 1.0
    assert history._direction_scores(30, 9, 5, 5)[2]["UP"] is None          # moins de dix cas : pas de score
