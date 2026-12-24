"""Suivi live sur les 4 mouvements : seuils causaux memorises au signal, classe
realisee resolue a l'echeance de l'horizon, comptage « bonnes / jugees » par
mouvement predit, jours de marche ferme (aucune barre = aucune ligne), et
affichage dans /predictions. Sans pipeline ni reseau : DB et series synthetiques."""
from __future__ import annotations

import numpy as np
import pandas as pd
from page_support import FullPageClient as TestClient

from patrick.features.target import classify_return, live_class_thresholds
from patrick.live import predict as predict_module
from patrick.tracking import db
from patrick.tracking import history as trackhistory
from patrick.webapp.app import app


def _series(n=600, seed=0) -> pd.Series:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2022-01-03", periods=n)
    return pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.01, n))), index=idx, name="X")


def _seed_trial(conn, target="^VIX", horizon=5):
    db.upsert_snapshot(conn, "s", "h", None, None, None)
    db.create_run(conn, "r", target, horizon, "s", "{}", "c", "g", 1)
    tid = db.create_trial(conn, "r", "GLOBAL", "XGBoost", "none", 5, "shap")
    db.mark_best_trial(conn, tid)
    db.finish_run(conn, "r", "done", n_trials=1)
    return tid


def test_live_thresholds_are_causal():
    s = _series()
    lo, hi = live_class_thresholds(s.iloc[:400], 5)
    corrupted = s.copy()
    corrupted.iloc[400:] = corrupted.iloc[400:] * 5  # futur tordu : ne doit rien changer
    assert live_class_thresholds(corrupted.iloc[:400], 5) == (lo, hi)
    assert lo < 0 < hi


def test_outcome_resolution_stores_the_realized_four_class_index(tmp_path):
    conn = db.connect(str(tmp_path / "p.db"))
    tid = _seed_trial(conn)
    s = _series(120)
    horizon = 5
    signal_pos = 50
    ts = str(s.index[signal_pos])
    db.add_predictions(conn, tid, 0, "live", [ts], [None], [3])
    db.set_live_signal_context(conn, tid, ts, -0.02, 0.02, backfill=False)
    raw = pd.DataFrame({"X": s})
    ret = s.iloc[signal_pos + horizon] / s.iloc[signal_pos] - 1

    assert predict_module._update_live_outcomes(conn, tid, horizon, raw, "X") == 1

    y_true, y_class = conn.execute(
        "SELECT y_true, y_class FROM prediction WHERE trial_id = ? AND ts = ?", (tid, ts)).fetchone()
    assert y_true == (1.0 if ret > 0 else 0.0)  # y_true reste binaire
    assert y_class == classify_return(ret, "L", {"L": (-0.02, 0.02)})


def test_outcome_without_stored_thresholds_leaves_class_unknown(tmp_path):
    conn = db.connect(str(tmp_path / "p.db"))
    tid = _seed_trial(conn)
    s = _series(120)
    ts = str(s.index[50])
    db.add_predictions(conn, tid, 0, "live", [ts], [None], [3])  # ligne anterieure a la migration 0028
    predict_module._update_live_outcomes(conn, tid, 5, pd.DataFrame({"X": s}), "X")
    y_true, y_class = conn.execute("SELECT y_true, y_class FROM prediction WHERE ts = ?", (ts,)).fetchone()
    assert y_true in (0.0, 1.0) and y_class is None


def test_horizon_counts_bars_so_closed_market_days_do_not_elapse(tmp_path):
    conn = db.connect(str(tmp_path / "p.db"))
    tid = _seed_trial(conn)
    s = _series(120)
    pos = len(s) - 3  # signal il y a 3 barres, horizon 5 : pas ecoule, meme si des jours calendaires passent
    ts = str(s.index[pos])
    db.add_predictions(conn, tid, 0, "live", [ts], [None], [2])
    assert predict_module._update_live_outcomes(conn, tid, 5, pd.DataFrame({"X": s}), "X") == 0


def test_bars_to_record_skips_in_sample_bars_and_known_bars():
    idx = pd.bdate_range("2026-09-01", periods=10)
    pool = pd.DataFrame({"f": range(10)}, index=idx)
    model_date = idx[4]
    already = {str(idx[6])}
    todo = predict_module._bars_to_record(pool, already, model_date, max_backfill=400)
    assert [t for t, _ in todo] == [idx[5], idx[7], idx[8], idx[9]]
    assert [b for _, b in todo] == [True, True, True, False]
    # marche ferme : la derniere barre est deja enregistree -> rien a ecrire pour aujourd'hui
    assert idx[9] not in [t for t, _ in predict_module._bars_to_record(pool, {str(idx[9])}, model_date, 400)]


def test_tally_counts_hits_per_predicted_movement(tmp_path):
    conn = db.connect(str(tmp_path / "p.db"))
    tid = _seed_trial(conn)
    rows = [  # (ts, y_true, y_pred, y_class)
        ("2026-09-01", 1.0, 3, 3), ("2026-09-02", 1.0, 3, 2), ("2026-09-03", 0.0, 0, 0),
        ("2026-09-04", 1.0, 2, 2), ("2026-09-05", None, 3, None), ("2026-09-06", 0.0, 3, None),
    ]
    for ts, yt, yp, yc in rows:
        db.add_predictions(conn, tid, 0, "live", [ts], [yt], [yp])
        if yt is not None:
            db.update_prediction_outcome(conn, tid, ts, yt, yc)

    t = trackhistory.live_class_tally_by_target_and_horizon(conn, ["^VIX"], [5])[("^VIX", 5)]

    assert t["classes"][3] == {"n": 2, "hits": 1}   # hausse forte : 1 bonne sur 2 jugees
    assert t["classes"][2] == {"n": 1, "hits": 1}
    assert t["classes"][0] == {"n": 1, "hits": 1}
    assert t["classes"][1] == {"n": 0, "hits": 0}
    assert t["pending"] == 1
    assert (t["direction_n"], t["direction_hits"]) == (5, 4)  # la ligne sans y_class compte pour le sens seulement
    assert t["since"] == "2026-09-01"
    assert trackhistory.live_class_tally_by_target_and_horizon(conn, ["^GSPC"], [5]) == {}


def test_predictions_page_shows_the_tally_in_the_hover_detail(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "p.db"))
    conn = db.connect(str(tmp_path / "p.db"))
    tid = _seed_trial(conn)
    for i, (yt, yc) in enumerate([(1.0, 3), (1.0, 2), (0.0, 0)]):
        ts = f"2026-09-0{i + 1}"
        db.add_predictions(conn, tid, 0, "live", [ts], [None], [3])
        db.update_prediction_outcome(conn, tid, ts, yt, yc)
    db.add_predictions(conn, tid, 0, "live", ["2026-09-09"], [None], [0], y_proba=[0.6])
    conn.close()

    html = TestClient(app).get("/predictions").text

    assert "Réussites par mouvement prédit" in html and "depuis le 2026-09-01" in html
    assert "Baisse forte" in html
    # hausse forte prédite 3 fois : 1 exacte, 1 bon sens / mauvaise intensité (hausse faible), 1 mauvais sens
    assert "2 directions seules" in html and "pop-track-4" in html and "pop-matrix" in html
    assert "Prédit ↓ · Réel →" in html and "Réussite" in html
    # journal : chaque signal jugé, du plus récent au plus ancien, avec son verdict
    assert "Derniers signaux jugés" in html and "2026-09-03 · Hausse forte → Baisse forte" in html
    assert html.count('<th scope="col"') >= 7  # Actif + une colonne par horizon, pas une ligne par paire


def test_backfilled_bar_is_simulated_as_of_its_own_date(monkeypatch):
    """Anti-fuite : le pool d'une barre reconstituee ne voit AUCUNE donnee posterieure
    a cette barre (les ajustements parametriques sont refaits sur la coupe)."""
    seen = []

    def fake_pool(raw, config, target_col, formulas=None, base_pool=None):
        seen.append(raw.index.max())
        return pd.DataFrame({"f": range(len(raw))}, index=raw.index)

    monkeypatch.setattr(predict_module, "build_full_feature_pool", fake_pool)
    raw = pd.DataFrame({"X": range(20)}, index=pd.bdate_range("2026-09-01", periods=20))
    t = raw.index[12]
    pool = predict_module._pool_as_of(raw, None, "X", [], t)
    assert seen == [t] and pool.index.max() == t


def test_rolling_part_read_first_is_cut_at_the_bar_too(monkeypatch):
    """Anti-fuite : la partie glissante, calculee en premier pour ecarter les barres incompletes, voit la meme coupe a la date t que le
    pool complet, et c'est elle que le pool complet reprend."""
    seen, handed = [], []

    def fake_base(raw, config, target_col):
        seen.append(raw.index.max())
        return pd.DataFrame({"f": [float(i) for i in range(len(raw))]}, index=raw.index)

    def fake_pool(raw, config, target_col, formulas=None, base_pool=None):
        seen.append(raw.index.max())
        handed.append(base_pool)
        return base_pool

    monkeypatch.setattr(predict_module, "build_base_feature_pool", fake_base)
    monkeypatch.setattr(predict_module, "build_full_feature_pool", fake_pool)
    raw = pd.DataFrame({"X": range(20)}, index=pd.bdate_range("2026-09-01", periods=20))
    t = raw.index[12]
    row = predict_module._row_as_of(raw, None, "X", [], ["f"], t)
    assert seen == [t, t] and handed[0].index.max() == t
    assert row.ravel().tolist() == [12.0]


def test_tally_separates_the_direction_error_from_the_intensity_error(tmp_path):
    """Hausse forte prédite 4 fois : 1 exacte, 2 hausse faible (bonne direction, mauvaise intensité), 1 baisse (direction)."""
    from patrick.webapp.app import _tally_view

    conn = db.connect(str(tmp_path / "p.db"))
    tid = _seed_trial(conn)
    outcomes = [(1.0, 3), (1.0, 2), (1.0, 2), (0.0, 1)]
    for i, (yt, yc) in enumerate(outcomes):
        ts = f"2026-09-0{i + 1}"
        db.add_predictions(conn, tid, 0, "live", [ts], [None], [3])
        db.update_prediction_outcome(conn, tid, ts, yt, yc)
    # une hausse faible prédite, baisse réalisée sans classe (ligne ancienne) : ne compte que pour la direction
    db.add_predictions(conn, tid, 0, "live", ["2026-09-09"], [None], [2])
    db.update_prediction_outcome(conn, tid, "2026-09-09", 0.0, None)

    tally = trackhistory.live_class_tally_by_target_and_horizon(conn, ["^VIX"], [5])[("^VIX", 5)]
    assert tally["matrix"][3] == {3: 1, 2: 2, 1: 1, 0: 0}
    assert tally["direction"] == {"up": {"up": 3, "down": 2}, "down": {"up": 0, "down": 0}}

    view = _tally_view(tally)
    strong_up = next(c for c in view["classes"] if c["label"] == "Hausse forte")
    assert (strong_up["n"], strong_up["exact"], strong_up["intensity"], strong_up["wrong_way"]) == (4, 1, 2, 1)
    assert strong_up["exact"] + strong_up["intensity"] + strong_up["wrong_way"] == strong_up["n"]
    up = next(d for d in view["direction"] if d["label"] == "Hausse prédite")
    assert (up["n"], up["hits"], up["wrong"]) == (5, 3, 2)
    assert view["n_four"] == 4          # la ligne sans classe n'entre pas dans les 4 mouvements
    # matrice prédit × réel : colonnes dans l'ordre hausse forte, hausse faible, baisse faible, baisse forte
    assert strong_up["cells"] == [1, 2, 1, 0] and strong_up["pct"] == 25
    assert (view["four_hits"], view["four_pct"]) == (1, 25)
    # 2 directions seules : 5 hausses prédites dont 3 vraies ; la case diagonale est « hausse réalisée »
    assert (up["cells"], up["pct"]) == ([3, 2], 60)
    assert (view["direction_hits"], view["direction_n"], view["direction_pct"]) == (3, 5, 60)
    down = next(d for d in view["direction"] if d["label"] == "Baisse prédite")
    assert (down["n"], down["pct"]) == (0, None)


def test_tally_view_journal_says_for_each_judged_signal_whether_it_was_right(tmp_path):
    """Verdict : `exact` (bon mouvement), `direction` (bon sens, mauvaise intensité), `wrong` (mauvais sens) ; le plus récent d'abord."""
    from patrick.webapp.app import _tally_view

    conn = db.connect(str(tmp_path / "p.db"))
    tid = _seed_trial(conn)
    for ts, y_pred, yt, yc in [("2026-09-01", 3, 1.0, 3), ("2026-09-02", 3, 1.0, 2), ("2026-09-03", 3, 0.0, 0),
                               ("2026-09-04", 0, 0.0, None)]:   # dernière : ligne antérieure à la migration 0028
        db.add_predictions(conn, tid, 0, "live", [ts], [None], [y_pred])
        db.update_prediction_outcome(conn, tid, ts, yt, yc)
    db.add_predictions(conn, tid, 0, "live", ["2026-09-05"], [None], [2])   # pas encore jugée : hors journal

    tally = trackhistory.live_class_tally_by_target_and_horizon(conn, ["^VIX"], [5])[("^VIX", 5)]
    journal = _tally_view(tally)["journal"]

    assert [(j["date"], j["verdict"]) for j in journal] == [
        ("2026-09-04", "direction"), ("2026-09-03", "wrong"), ("2026-09-02", "direction"), ("2026-09-01", "exact")]
    assert journal[0]["real"] == "Baisse"            # classe réalisée inconnue : seul le sens est dit
    assert (journal[2]["predicted"], journal[2]["real"]) == ("Hausse forte", "Hausse faible")


def test_update_live_outcomes_reports_whether_each_judged_signal_had_the_right_direction(tmp_path):
    conn = db.connect(str(tmp_path / "p.db"))
    tid = _seed_trial(conn)
    s = _series(120)
    horizon = 5
    pos_a, pos_b = 40, 50
    for pos, y_pred in ((pos_a, 3), (pos_b, 0)):
        db.add_predictions(conn, tid, 0, "live", [str(s.index[pos])], [None], [y_pred])
    up_a = s.iloc[pos_a + horizon] > s.iloc[pos_a]
    up_b = s.iloc[pos_b + horizon] > s.iloc[pos_b]
    verdicts: list[bool] = []

    n = predict_module._update_live_outcomes(conn, tid, horizon, pd.DataFrame({"X": s}), "X", verdicts=verdicts)

    assert n == 2 and sorted(verdicts) == sorted([bool(up_a), not up_b])


def _frozen_then_fixed(horizon=2):
    """Série où le cours est figé après la barre `pos` (source en panne, forward-fill), puis la version corrigée."""
    s = _series(120)
    pos = 60
    frozen = s.copy()
    frozen.iloc[pos + 1:] = frozen.iloc[pos]
    return s, frozen, pos


def test_a_frozen_price_judges_nothing_instead_of_counting_a_zero_return(tmp_path):
    """Rendement exactement nul (cours figé) : ni hausse ni baisse -- le signal reste en attente, au lieu d'être
    « pas de hausse » dans un tableau et « hausse faible » dans l'autre."""
    conn = db.connect(str(tmp_path / "p.db"))
    tid = _seed_trial(conn, horizon=2)
    s, frozen, pos = _frozen_then_fixed()
    ts = str(s.index[pos])
    db.add_predictions(conn, tid, 0, "live", [ts], [None], [3])
    db.set_live_signal_context(conn, tid, ts, -0.01, 0.012, backfill=False)

    assert predict_module._update_live_outcomes(conn, tid, 2, pd.DataFrame({"X": frozen}), "X") == 0
    assert conn.execute("SELECT y_true, y_class FROM prediction WHERE ts = ?", (ts,)).fetchone() == (None, None)


def test_a_verdict_taken_on_bad_data_is_redone_once_the_source_is_corrected(tmp_path):
    conn = db.connect(str(tmp_path / "p.db"))
    tid = _seed_trial(conn, horizon=2)
    s, _frozen, pos = _frozen_then_fixed()
    ts = str(s.index[pos])
    db.add_predictions(conn, tid, 0, "live", [ts], [None], [3])
    db.set_live_signal_context(conn, tid, ts, -0.01, 0.012, backfill=False)
    # jugé sur un mauvais cours : le verdict gravé (baisse forte) ne correspond pas au marché réel
    db.update_prediction_outcome(conn, tid, ts, 0.0, 0)
    real = s.iloc[pos + 2] / s.iloc[pos] - 1
    raw = pd.DataFrame({"X": s})

    # sans fenêtre de re-vérification : le verdict déjà pris n'est jamais revu (comportement historique)
    assert predict_module._update_live_outcomes(conn, tid, 2, raw, "X") == 0
    assert conn.execute("SELECT y_true, y_class FROM prediction WHERE ts = ?", (ts,)).fetchone() == (0.0, 0)

    # avec la fenêtre : corrigé, mais pas compté comme « nouvellement jugé »
    assert predict_module._update_live_outcomes(conn, tid, 2, raw, "X", recheck_since="2000-01-01") == 0
    y_true, y_class = conn.execute("SELECT y_true, y_class FROM prediction WHERE ts = ?", (ts,)).fetchone()
    assert y_true == (1.0 if real > 0 else 0.0) and y_class == classify_return(real, "L", {"L": (-0.01, 0.012)})


def test_a_signal_judged_on_a_frozen_price_goes_back_to_waiting_when_the_price_is_still_frozen(tmp_path):
    conn = db.connect(str(tmp_path / "p.db"))
    tid = _seed_trial(conn, horizon=2)
    s, frozen, pos = _frozen_then_fixed()
    ts = str(s.index[pos])
    db.add_predictions(conn, tid, 0, "live", [ts], [None], [3])
    db.update_prediction_outcome(conn, tid, ts, 0.0, 2)   # le verdict contradictoire vu en vrai sur l'or

    predict_module._update_live_outcomes(conn, tid, 2, pd.DataFrame({"X": frozen}), "X", recheck_since="2000-01-01")

    assert conn.execute("SELECT y_true, y_class FROM prediction WHERE ts = ?", (ts,)).fetchone() == (None, None)


def test_both_tables_agree_even_on_a_contradictory_legacy_verdict(tmp_path):
    """Ligne ancienne « pas de hausse » + classe « hausse faible » : écartée des deux tableaux (en attente)."""
    from patrick.webapp.app import _tally_view

    conn = db.connect(str(tmp_path / "p.db"))
    tid = _seed_trial(conn)
    for ts, yt, yc in [("2026-09-01", 1.0, 3), ("2026-09-02", 0.0, 2)]:
        db.add_predictions(conn, tid, 0, "live", [ts], [None], [3])
        db.update_prediction_outcome(conn, tid, ts, yt, yc)

    tally = trackhistory.live_class_tally_by_target_and_horizon(conn, ["^VIX"], [5])[("^VIX", 5)]
    view = _tally_view(tally)

    assert (view["direction_n"], view["n_four"], tally["pending"]) == (1, 1, 1)
    assert [j["date"] for j in view["journal"]] == ["2026-09-01"]
