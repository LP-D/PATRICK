"""Réussite par sens (`tracking/side_hits.py`) : la précision des annonces de hausse et de baisse, chacune avec sa base."""
import numpy as np
import pytest

from patrick.tracking import db, side_hits
from patrick.validation import direction


@pytest.fixture
def conn(tmp_path):
    side_hits._cache.clear()
    c = db.connect(tmp_path / "patrick.db")
    c.execute("PRAGMA foreign_keys = OFF")                         # pas de ligne snapshot : sans objet ici
    yield c
    c.close()
    side_hits._cache.clear()


def _fold(seed: int = 0, n: int = 200):
    rng = np.random.default_rng(seed)
    p_up = rng.uniform(0.2, 0.8, n)
    classes = np.where(rng.random(n) < p_up, rng.integers(2, 4, n), rng.integers(0, 2, n))      # 0-1 baisse, 2-3 hausse
    return classes, p_up


def _run(conn, run_id: str, folds, *, split: str = "test", best: bool = True) -> int:
    conn.execute("INSERT INTO run (run_id, started_at, status, target, horizon, snapshot_id, config_json, config_hash, git_sha, seed, lib_versions) "
                 "VALUES (?, '2026-12-01', 'done', '^GSPC', 5, 's', '{}', 'h', 'x', 1, '{}')", (run_id,))
    trial_id = conn.execute("INSERT INTO trial (run_id, regime, algo, sampler, n_features, selector, params_json, is_best) "
                            "VALUES (?, 'wf', 'XGBoost', 'none', 5, 'mi', '{}', ?)", (run_id, int(best))).lastrowid
    for k, (classes, p_up) in enumerate(folds):
        conn.executemany("INSERT INTO prediction (trial_id, ts, fold_index, split, y_true, y_pred, p_up) VALUES (?, ?, ?, ?, ?, ?, ?)",
                         [(trial_id, f"{2000 + k}-{i:04d}", k, split, float(c), float(c), None if p is None else float(p))
                          for i, (c, p) in enumerate(zip(classes, p_up, strict=True))])
    conn.commit()
    return trial_id


def test_each_side_is_the_share_of_its_own_calls_that_were_right():
    classes, p_up = _fold()
    hits = side_hits.side_hits([(classes, p_up)])
    said, went = direction.direction_from_p_up(p_up), classes >= 2
    assert hits["up"]["n"] + hits["down"]["n"] == len(classes)
    assert hits["up"]["hit"] == pytest.approx(sum(went[said == 1]) / sum(said == 1))
    assert hits["down"]["hit"] == pytest.approx(sum(~went[said == 0]) / sum(said == 0))
    assert hits["up"]["base"] == pytest.approx(went.mean()) and hits["down"]["base"] == pytest.approx(1 - went.mean())


def test_the_decision_restarts_at_each_fold():
    """La médiane causale ne traverse pas les plis : chaque pli a son modèle, donc son échelle de probabilités."""
    a, b = _fold(1), _fold(2)
    shifted = (b[0], b[1] * 0.2)                                   # même ordre, échelle plus basse : un calcul d'un seul tenant dirait « baisse »
    hits = side_hits.side_hits([a, shifted])
    said = np.concatenate([direction.direction_from_p_up(a[1]), direction.direction_from_p_up(shifted[1])])
    assert hits["up"]["n"] == int(said.sum())


def test_a_side_called_too_rarely_is_not_shown():
    classes, p_up = _fold(n=12)
    assert side_hits.side_hits([(classes, p_up)]) is None
    assert side_hits.side_hits([]) is None
    assert side_hits.side_hits([(classes, np.full(12, np.nan))]) is None


def test_only_the_best_trial_and_its_test_folds_are_read(conn):
    folds = [_fold(3), _fold(4)]
    _run(conn, "bon", folds)
    _run(conn, "holdout_seul", folds, split="holdout")
    _run(conn, "sans_meilleur", folds, best=False)
    _run(conn, "sans_proba", [(folds[0][0], [None] * 200)])
    out = side_hits.batch_side_hits(conn, ["bon", "holdout_seul", "sans_meilleur", "sans_proba", "inconnu"])
    assert out == {"bon": side_hits.side_hits(folds)}


def test_cached_only_never_reads_the_predictions(conn, monkeypatch):
    _run(conn, "a", [_fold(5)])
    _run(conn, "sans_proba", [(_fold(5)[0], [None] * 200)])
    ids = ["a", "sans_proba"]
    assert side_hits.batch_side_hits(conn, ids, cached_only=True) is side_hits.NOT_READY
    full = side_hits.batch_side_hits(conn, ids)
    monkeypatch.setattr(side_hits, "_read", lambda *a: pytest.fail("relecture d'un essai déjà en mémoire"))
    ready = side_hits.batch_side_hits(conn, ids, cached_only=True)
    assert ready == full and ready is not side_hits.NOT_READY       # un run sans P(hausse) est « prêt » : il ne bloque pas la liste
    assert side_hits.batch_side_hits(conn, [], cached_only=True) is not side_hits.NOT_READY
