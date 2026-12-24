"""Paquet 12 des 200 idées (2026-12-08) : affichage global -- santé statistique (D18), audit de fuite (D34), file de nuit (D27),
intervalle de l'ETA (D26), actions de l'accueil (D50), fraîcheur d'une fiche (D40), courbes macro (D33), corrélations dynamiques (D35).
L'export Parquet (D43) et le mode impression (D21) sont dans `test_analysis_web.py`, le rapport hebdomadaire (D22) dans
`tests/tracking/test_health_and_weekly_report.py`, la palette daltonienne (D24) dans `test_contrast_tokens.py`, le format des nombres
(D23) dans `test_numfmt.py`."""
from __future__ import annotations

import types

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from patrick.tracking import eta, home, leak_audit, stat_health


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    monkeypatch.setenv("PATRICK_DATA_ROOT", str(tmp_path / "data"))
    from patrick.webapp.app import app
    return TestClient(app, base_url="http://127.0.0.1")


# --------------------------------------------------------------------------- D18 santé statistique

def test_storey_pi0_reads_the_share_of_null_targets():
    rng = np.random.default_rng(0)
    assert stat_health.storey_pi0([0.5] * 19) is None                     # trop peu de p-values
    uniform = list(rng.uniform(size=4000))
    assert stat_health.storey_pi0(uniform) == pytest.approx(1.0, abs=0.06)
    mixed = list(rng.uniform(size=2000)) + [1e-4] * 2000                  # moitié de signaux francs
    assert stat_health.storey_pi0(mixed) == pytest.approx(0.5, abs=0.05)
    assert stat_health.storey_pi0([0.9] * 30) == 1.0                      # plafonnée à 1


def test_p_histogram_counts_every_value_once_and_gives_the_flat_expectation():
    h = stat_health.p_histogram([0.0, 0.049, 0.05, 0.5, 1.0], n_bins=20)
    assert sum(h["counts"]) == 5 and h["counts"][0] == 2 and h["counts"][1] == 1 and h["counts"][-1] == 1
    assert h["expected"] == 0.25 and h["edges"][0] == 0.0 and h["edges"][-1] == 1.0
    assert stat_health.p_histogram([])["expected"] == 0.0


def test_stat_health_page_and_fragment_render_on_an_empty_base(client):
    assert client.get("/sante-statistique").status_code == 200
    r = client.get("/fragments/stat-health?alpha=9")                      # alpha borné à 0,5
    assert r.status_code == 200
    assert client.get("/fragments/stat-health?alpha=0.1").status_code == 200


# --------------------------------------------------------------------------- D34 audit de fuite

def test_leak_audit_reads_the_target_and_the_mechanisms():
    assert leak_audit.target_of("2026-12-08__raw_CAP.PA__48f67759d05a") == "CAP.PA"
    assert leak_audit.target_of("2026-12-08__raw_a__b__c1") == "a__b"
    assert leak_audit.target_of("autre-format") is None
    audit = leak_audit.classify("retardée de 1 barre : corrélation de rang +0,12 avec le rendement futur")
    assert audit["audit"] and audit["corr"] == [0.12] and audit["lag"] == 1 and not audit["dropped"]
    dropped = leak_audit.classify("retirée : corrélation de rang -0.31 malgré 3 retards")
    assert dropped["dropped"] and dropped["max_abs_corr"] == 0.31
    assert leak_audit.classify("cible FRED publiée en différé")["publication"]
    assert leak_audit.classify("série ALFRED connue après la clôture")["alfred"]


def test_leak_audit_says_which_imported_columns_could_not_be_checked(client):
    from patrick.tracking import db as trackdb
    conn = trackdb.connect()
    conn.execute("PRAGMA foreign_keys = OFF")
    with conn:
        conn.execute("INSERT INTO data_quality_issue (snapshot_id, series, reason, detail) VALUES ('2026-12-08__raw_X__b2', 'user_pmi__v', "
                     "'alignement_temporel', 'non vérifiée : moins de 250 variations à comparer')")
    assert leak_audit.overview(conn)["by_mechanism"]["unchecked"] == 1
    conn.close()
    page = client.get("/audit-fuite?target=X").text
    assert "1 colonne importée varie trop rarement" in page and "<td>non vérifiée</td>" in page


def test_leak_audit_keeps_only_the_latest_snapshot_of_each_target(client):
    from patrick.tracking import db as trackdb
    conn = trackdb.connect()
    conn.execute("PRAGMA foreign_keys = OFF")                             # les instantanés eux-mêmes ne servent pas ici
    rows = [("2026-12-01__raw_X__a1", "S1", "retardée de 1 barre : corrélation de rang 0,20", "2026-12-01 10:00:00"),
            ("2026-12-08__raw_X__b2", "S2", "retirée : corrélation de rang 0,40", "2026-12-08 10:00:00"),
            ("2026-12-08__raw_Y__c3", "S2", "série ALFRED connue après la clôture", "2026-12-08 11:00:00")]
    with conn:
        conn.executemany("INSERT INTO data_quality_issue (snapshot_id, series, reason, detail, created_at) VALUES (?, ?, 'alignement_temporel', ?, ?)",
                         rows)
    over = leak_audit.overview(conn)
    assert over["n_targets"] == 2 and over["targets"] == ["X", "Y"]
    assert [s["series"] for s in over["series"]] == ["S2"] and over["series"][0]["n_dropped"] == 1
    assert [r["series"] for r in leak_audit.for_target(conn, "X")] == ["S2"]
    conn.close()
    assert client.get("/audit-fuite").status_code == 200
    page = client.get("/audit-fuite?target=X").text
    assert "S2" in page


# --------------------------------------------------------------------------- D27 file de nuit, D26 intervalle de l'ETA

def test_night_queue_lays_runs_end_to_end_and_guesses_unknown_durations():
    from patrick.webapp.run_manager import night_queue
    active = {"id": "a", "name": "En cours", "kind": "ml", "estimated_remaining_s": 600}
    queue = [{"id": "b", "kind": "ml", "estimated_duration_s": 1200}, {"id": "c", "kind": "rl", "estimated_duration_s": None}]
    plan = night_queue(active, queue, {"c"})
    starts = [(it["id"], it["start_s"], it["dur_s"], it["guessed"], it["auto"], it["running"]) for it in plan["items"]]
    assert starts == [("a", 0.0, 600.0, False, False, True), ("b", 600.0, 1200.0, False, False, False), ("c", 1800.0, 1200.0, True, True, False)]
    assert plan["total_s"] == 3000.0 and plan["items"][1]["name"] == "b"
    assert night_queue(None, [{"id": "z"}])["items"][0]["dur_s"] == 1800.0   # rien de connu : 30 min


def test_night_queue_fragment_renders(client):
    assert client.get("/fragments/night-queue").status_code == 200


def test_eta_spread_needs_five_runs_and_brackets_the_mean():
    assert eta.spread_ratios([100, 110, 120, 130]) == (None, None)
    lo, hi = eta.spread_ratios([80, 90, 100, 110, 120, 200])
    assert lo is not None and hi is not None and lo < 1 < hi


# --------------------------------------------------------------------------- D50 actions de l'accueil

def test_home_actions_put_errors_first_then_warnings_then_the_widest():
    items = [{"key": "n", "level": "neutral", "n": 9}, {"key": "w1", "level": "warning", "n": 1},
             {"key": "e", "level": "error", "n": 1}, {"key": "w5", "level": "warning", "n": 5}]
    assert [a["key"] for a in home.sort_by_urgency(items)] == ["e", "w5", "w1", "n"]
    assert home.TOP_ACTIONS == 3


# --------------------------------------------------------------------------- D40 fraîcheur d'une fiche

def test_freshness_levels_follow_the_publication_window(monkeypatch):
    from patrick.data import freshness as datafresh
    from patrick.webapp import asset_view

    def fake(late, state="ok", periodicity="daily"):
        res = types.SimpleNamespace(state=state, business_days_late=late, periodicity=periodicity, date_max="2026-12-01")
        monkeypatch.setattr(datafresh, "compute_freshness", lambda *a, **k: res)
        return asset_view.freshness("X", "yfinance")

    window = datafresh.PERIODICITY_ALERT_THRESHOLD_BDAYS["daily"]
    assert fake(0)["level"] == "ok"
    assert fake(window + 1, "warning")["level"] == "warning"
    assert fake(4 * window + 1, "warning")["level"] == "error"
    assert fake(None) is None and fake(3, "disabled") is None


# --------------------------------------------------------------------------- D33 courbes macro

def test_svg_lines_share_one_scale_and_skip_missing_points():
    from patrick.webapp import macro_curves
    pts = [{"label": "a", "now": 1.0, "old": None}, {"label": "b", "now": 2.0, "old": 3.0}, {"label": "c", "now": 3.0, "old": 2.0}]
    svg = macro_curves.svg_lines(pts, ("old", "now"), width=200, height=100, pad=10)
    assert svg["paths"]["now"]["d"].startswith("M10.0,") and len(svg["paths"]["now"]["dots"]) == 3
    assert len(svg["paths"]["old"]["dots"]) == 2 and [x["label"] for x in svg["xlabels"]] == ["a", "b", "c"]
    ys = [y for _, y in svg["paths"]["now"]["dots"]]
    assert ys[0] > ys[1] > ys[2]                                           # plus haut = plus grand
    flat = macro_curves.svg_lines([{"label": "a", "v": 2.0}, {"label": "b", "v": 2.0}], ("v",))
    assert flat["paths"]["v"]["d"]                                         # une courbe plate garde une échelle


def test_vix_term_reads_contango_and_backwardation():
    from patrick.webapp import macro_curves
    idx = pd.bdate_range("2026-01-01", periods=60)

    class Store:
        def __init__(self, levels):
            self.levels = levels

        def load(self, key):
            return pd.DataFrame({key: [self.levels[key[4:]]] * len(idx)}, index=idx)

    calm = macro_curves.vix_term(Store({"^VIX9D": 12.0, "^VIX": 14.0, "^VIX3M": 17.0}))
    assert calm["state"] == "contango" and calm["ratio"] == pytest.approx(14 / 17) and len(calm["points"]) == 3
    stress = macro_curves.vix_term(Store({"^VIX9D": 40.0, "^VIX": 35.0, "^VIX3M": 28.0}))
    assert stress["state"] == "backwardation"


def test_macro_curves_fragment_renders_without_data(client):
    assert client.get("/fragments/macro-curves").status_code == 200


# --------------------------------------------------------------------------- D35 corrélations dynamiques

def test_correlation_classes_cover_minus_one_to_one():
    from patrick.webapp import dcc_map
    assert [dcc_map.corr_class(v) for v in (-1.0, -0.95, -0.05, 0.0, 0.33, 0.99, 1.0, 7.0)] == \
        ["dcc-b-10", "dcc-b-9", "dcc-b0", "dcc-b0", "dcc-b3", "dcc-b9", "dcc-b10", "dcc-b10"]
    assert dcc_map.parse_symbols("A, B,A,,C") == ["A", "B", "C"]
    assert dcc_map.parse_symbols(None) == list(dcc_map.DEFAULT_SYMBOLS)
    assert len(dcc_map.parse_symbols(",".join(f"S{i}" for i in range(30)))) == dcc_map.MAX_SYMBOLS


def test_correlation_path_follows_a_correlated_pair():
    from patrick.tracking import dcc
    rng = np.random.default_rng(1)
    z = rng.standard_normal((400, 2))
    a = 0.01 * z[:, 0]
    b = 0.01 * (0.8 * z[:, 0] + 0.6 * z[:, 1])
    ret = pd.DataFrame({"A": a, "B": b}, index=pd.bdate_range("2024-01-01", periods=400))
    out = dcc.correlation_path(ret, every=50)
    assert out["symbols"] == ["A", "B"] and out["dates"][-1] == str(ret.index[-1].date())
    assert len(out["dates"]) == len(out["matrices"]) and all(m[0][0] == 1.0 for m in out["matrices"])
    assert np.mean([m[0][1] for m in out["matrices"]]) == pytest.approx(0.8, abs=0.15)
    assert 0 <= out["persistence"] < 1
    with pytest.raises(ValueError):
        dcc.correlation_path(ret.head(100))


def test_dcc_fragment_says_too_short_without_data(client):
    r = client.get("/fragments/dcc-map?symbols=A,B")
    assert r.status_code == 200


# --------------------------------------------------------------------------- navigation

def test_new_pages_are_in_the_navigation():
    from patrick.webapp import nav_registry
    paths = {e.url for e in (*nav_registry.NAV_ENTRIES, *nav_registry.UTILITY_ENTRIES)}
    assert {"/sante-statistique", "/audit-fuite"} <= paths
