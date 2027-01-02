"""Lots prêts à lancer des pages Modèles (`webapp/launch_batches.py`, `/fragments/launch-batches`, `POST /runs` avec `only_missing`,
`/api/launch-batches/recommended`) : ce qui compte comme « fait », les trois lots, et l'équivalence entre un lot lancé côté serveur et
le formulaire pré-rempli que l'utilisateur soumettrait lui-même."""
from __future__ import annotations

import json
from datetime import date
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient
from starlette.datastructures import FormData

from patrick.config import defaults as D
from patrick.config import dl_profiles, training_profiles
from patrick.config.schema import RunConfig
from patrick.tracking import db
from patrick.tracking import jobs as jobs_db
from patrick.webapp import forms, launch_batches, run_manager
from patrick.webapp.app import app

TODAY = date(2026, 10, 11)


def _cfg(target: str, horizons=(1,), algos=("XGBoost", "LightGBM")) -> dict:
    cfg = forms.default_config_dict()
    cfg["objective"].update(target_symbol=target, horizons=list(horizons))
    cfg["models"]["algos"] = list(algos)
    return cfg


def _add_run(conn, run_id: str, target: str, horizon: int, status: str, algos=("XGBoost", "LightGBM")) -> None:
    db.create_run(conn, run_id, target, horizon, "snap", json.dumps(_cfg(target, (horizon,), algos)), "c", "s", 42)
    if status != "running":
        db.finish_run(conn, run_id, status=status, n_trials=1)


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "p.db"))
    monkeypatch.setenv("PATRICK_CACHE_ROOT", str(tmp_path / "cache"))
    connection = db.connect(str(tmp_path / "p.db"))
    db.upsert_snapshot(connection, "snap", "h", None, None, None)
    yield connection
    connection.close()


@pytest.fixture
def client(conn):
    return TestClient(app, base_url="http://127.0.0.1:8000")


# --------------------------------------------------------------------------- ce qui compte comme « fait »


def test_the_family_follows_the_algorithms():
    assert launch_batches.config_family(_cfg("^VIX", algos=("MLP", "GRU"))) == "dl"
    assert launch_batches.config_family(_cfg("^VIX", algos=("MLP", "XGBoost"))) == "ml"
    assert launch_batches.config_family({}) == "ml"


def test_done_running_and_pending_runs_count_but_failed_runs_do_not(conn):
    _add_run(conn, "a1", "^GSPC", 1, "done")
    _add_run(conn, "a2", "^GSPC", 5, "running")
    _add_run(conn, "a3", "^GSPC", 10, "failed")
    jobs_db.enqueue_job(conn, json.dumps(_cfg("^VIX", horizons=(1, 2))))
    assert launch_batches.executed_pairs(conn, "ml") == {"^GSPC": {1, 5}, "^VIX": {1, 2}}


def test_machine_learning_and_deep_learning_are_counted_apart(conn):
    _add_run(conn, "m1", "^GSPC", 1, "done")
    _add_run(conn, "d1", "^VIX", 1, "done", algos=("MLP",))
    assert launch_batches.executed_pairs(conn, "ml") == {"^GSPC": {1}}
    assert launch_batches.executed_pairs(conn, "dl") == {"^VIX": {1}}


def test_alpha_runs_and_reinforcement_jobs_are_not_classification_runs(conn):
    _add_run(conn, "al", "AAPL__alpha_^GSPC", 1, "done")
    jobs_db.enqueue_job(conn, json.dumps({"kind": "rl", "objective": {"target_symbol": "AAPL"}}, separators=(",", ":")))
    assert launch_batches.executed_pairs(conn, "ml") == {}


def test_reinforcement_targets_ignore_failed_and_deleted_runs(conn):
    def rl_job(symbol: str) -> str:
        return jobs_db.enqueue_job(conn, json.dumps({"kind": "rl", "objective": {"target_symbol": symbol}}, separators=(",", ":")))
    rl_job("AAPL")
    failed, deleted = rl_job("MSFT"), rl_job("NVDA")
    conn.execute("UPDATE job SET status = 'error' WHERE job_id = ?", (failed,))
    conn.execute("UPDATE job SET phase = 'deleted' WHERE job_id = ?", (deleted,))
    conn.commit()
    assert launch_batches.rl_executed_targets(conn) == {"AAPL"}


# --------------------------------------------------------------------------- les lots


def test_never_run_targets_and_missing_default_horizons(conn):
    for h in (1, 2, 3, 5, 7, 10):
        _add_run(conn, f"full{h}", "^GSPC", h, "done")
    _add_run(conn, "part", "^VIX", 1, "done")
    out = launch_batches.overview(conn, "ml", ["^GSPC", "^VIX", "GC=F"], {}, TODAY)
    assert out["never"] == ["GC=F"]                                       # aucun run
    assert out["missing"] == {"^VIX": [2, 3, 5, 7, 10]}                   # ^GSPC a tout, ^VIX n'a que l'horizon 1


def test_a_pending_job_already_covers_its_pairs(conn):
    jobs_db.enqueue_job(conn, json.dumps(_cfg("^VIX", horizons=D.DEFAULT_HORIZONS)))
    out = launch_batches.overview(conn, "ml", ["^VIX", "GC=F"], {}, TODAY)
    assert out == {"never": ["GC=F"], "missing": {}}


def test_a_target_with_a_known_short_history_is_left_out(conn):
    first_dates = {"NEW": "2022-01-03", "OLD": "2000-01-03"}          # 4,8 ans / 26 ans, seuil 10 ans
    out = launch_batches.overview(conn, "ml", ["NEW", "OLD", "UNKNOWN"], first_dates, TODAY)
    assert out["never"] == ["OLD", "UNKNOWN"]                           # historique inconnu : on ne sait pas, on garde


def test_a_crypto_is_held_to_its_class_threshold_not_to_ten_years(conn):
    # 11 des 13 « Crypto (majeures) » n'avaient jamais tourné : Yahoo les sert depuis 2017-2020, sous le défaut global de 10 ans
    first_dates = {"SOL-USD": "2020-04-10", "ETH-USD": "2017-11-09", "UBER": "2019-05-10"}
    out = launch_batches.overview(conn, "ml", ["SOL-USD", "ETH-USD", "UBER"], first_dates, TODAY)
    assert out["never"] == ["SOL-USD", "ETH-USD"]                      # une action récente reste tenue à 10 ans
    assert launch_batches.overview(conn, "ml", ["SOL-USD"], first_dates, TODAY, min_years=7)["never"] == []   # seuil choisi : gardé


def test_reinforcement_has_no_horizons(conn):
    jobs_db.enqueue_job(conn, json.dumps({"kind": "rl", "objective": {"target_symbol": "AAPL"}}, separators=(",", ":")))
    _add_run(conn, "ml1", "^GSPC", 1, "done")
    out = launch_batches.overview(conn, "rl", ["AAPL", "^GSPC"], {}, TODAY)
    assert out == {"never": ["^GSPC"], "missing": {}}


# --------------------------------------------------------------------------- le fragment et les pages


def test_squeeze_drops_the_indentation_only():
    from patrick.webapp.app import _squeeze
    assert _squeeze("<div>\n      <b>a  b</b>\n\n   c</div>") == "<div>\n<b>a  b</b>\nc</div>"
    assert _squeeze("<p>\n  x</p><pre>\n  y\n</pre>\n  <textarea>\n z</textarea>") == "<p>\nx</p><pre>\n  y\n</pre>\n<textarea>\n z</textarea>"


def test_the_pages_load_their_batches_after_the_first_paint(client):
    for family in ("ml", "dl", "rl"):
        html = client.get(f"/{family}").text
        assert f'data-lazy-url="/fragments/launch-batches?family={family}"' in html, family
        assert 'id="batch-gallery"' in html and "/static/launch_batches.js" in html
        assert 'data-batch="class"' not in html                          # les cartes n'arrivent qu'avec le fragment


def test_the_fragment_offers_the_lots_of_each_family(client, conn):
    _add_run(conn, "p1", "^VIX", 1, "done")
    ml = client.get("/fragments/launch-batches?family=ml").text
    assert 'data-batch="class"' in ml and 'data-batch="missing"' in ml and 'data-batch="recommended"' in ml
    assert 'data-batch="never"' not in ml                                # remplacée par une carte par classe d'actifs
    gaps = json.loads(ml.split("data-gaps='")[1].split("'")[0])
    assert gaps["^VIX"] == [2, 3, 5, 7, 10]
    dl = client.get("/fragments/launch-batches?family=dl").text
    assert 'data-batch="class"' in dl and 'data-batch="missing"' in dl and 'data-batch="recommended"' not in dl
    rl = client.get("/fragments/launch-batches?family=rl").text
    assert 'data-batch="class"' in rl and 'data-batch="missing"' not in rl and 'data-batch="recommended"' not in rl


def test_one_card_per_asset_class_selects_the_whole_class(client, conn):
    _add_run(conn, "p1", "^VIX", 1, "done")
    ml = client.get("/fragments/launch-batches?family=ml").text
    cards = {}
    for chunk in ml.split('data-batch="class" data-task="direction" data-symbols=\'')[1:]:
        symbols = json.loads(chunk.split("'")[0])
        label = chunk.split('<span class="profile-name">')[1].split("</span>")[0]
        cards[label] = symbols
    assert "^VIX" in cards["Volatilité US"]
    assert "^GSPC" in cards["Actions US"] and "^VIX" not in cards["Actions US"]
    assert "EURUSD=X" in cards["Devises"] and "GC=F" in cards["Futures"]
    every = [s for symbols in cards.values() for s in symbols]
    assert len(every) == len(set(every))                                  # une cible n'est que dans une classe
    assert "jamais lancée" in ml


def test_by_asset_class_groups_in_display_order_and_counts_the_never_run():
    out = launch_batches.by_asset_class(["GC=F", "AAPL", "^GSPC", "EURUSD=X", "SAN.PA"], never=["GC=F", "AAPL"],
                                        sources={"SOFR": "fred"})
    assert [c["key"] for c in out] == ["equities_us", "equities_europe", "futures", "fx"]
    us = out[0]
    assert us["symbols"] == ["AAPL", "^GSPC"] and us["never"] == 1
    macro = launch_batches.by_asset_class(["SOFR"], never=[], sources={"SOFR": "fred"})
    assert macro == [{"key": "macro", "symbols": ["SOFR"], "never": 0, "auc": None, "n_significant": None}]


def test_overview_only_adds_by_class_when_the_sources_are_given(conn):
    assert "by_class" not in launch_batches.overview(conn, "ml", ["^GSPC"], {}, TODAY)
    out = launch_batches.overview(conn, "ml", ["^GSPC", "GC=F"], {}, TODAY, sources={})
    assert {c["key"] for c in out["by_class"]} == {"equities_us", "futures"}


def test_an_unknown_family_is_a_404(client):
    assert client.get("/fragments/launch-batches?family=xx").status_code == 404


def test_the_fragment_is_translated(client):
    assert "US equities" in client.get("/fragments/launch-batches?family=ml&lang=en").text
    assert "Actions US" in client.get("/fragments/launch-batches?family=ml").text


# --------------------------------------------------------------------------- « horizons jamais lancés » à la soumission


def _post_data(**over) -> dict:
    base = {
        "family": "ml", "target_symbols": ["^GSPC", "^VIX", "GC=F"], "horizons": ["1", "5"], "regimes": "GLOBAL", "flat_thr": "0.003",
        "families": ["technical", "spike"], "vol_models": ["egarch"], "n_features_grid": "8,12", "sampler_candidates": ["none"],
        "algos": ["XGBoost", "LightGBM"], "selection_method": "shap", "n_wf_folds": "3", "tuning_enabled": "on", "n_trials": "10",
        "top_k": "1", "cv_splits": "3", "seed": "42", "min_history_years": "5", "output_dir": "",
    }
    base.update(over)
    return base


@pytest.fixture
def seen(monkeypatch):
    configs: list[RunConfig] = []

    def fake_start(config):
        configs.append(config)
        return {"id": f"job{len(configs)}", "status": "queued", "queue_position": len(configs)}

    monkeypatch.setattr(run_manager, "start_run", fake_start)
    monkeypatch.setattr(run_manager, "next_run_name", lambda sym: f"{forms.slug_target(sym)}_1")
    return configs


def test_without_the_flag_the_form_is_submitted_as_is(client, conn, seen):
    _add_run(conn, "g1", "^GSPC", 1, "done")
    assert client.post("/runs", data=_post_data()).status_code == 200
    assert {c.objective.target_symbol: c.objective.horizons for c in seen} == {"^GSPC": [1, 5], "^VIX": [1, 5], "GC=F": [1, 5]}


def test_only_missing_creates_only_the_pairs_without_a_run(client, conn, seen):
    _add_run(conn, "g1", "^GSPC", 1, "done")
    _add_run(conn, "g5", "^GSPC", 5, "done")
    _add_run(conn, "v1", "^VIX", 1, "done")
    resp = client.post("/runs", data=_post_data(only_missing="1"))
    assert resp.status_code == 200
    assert {c.objective.target_symbol: c.objective.horizons for c in seen} == {"^VIX": [5], "GC=F": [1, 5]}
    assert resp.json()["skipped"] == ["^GSPC"]                            # plus rien à lancer pour elle


def test_only_missing_does_not_touch_the_deep_learning_runs_of_a_target(client, conn, seen):
    _add_run(conn, "d1", "^VIX", 1, "done", algos=("MLP",))                # un run DL ne dispense pas du run ML
    client.post("/runs", data=_post_data(only_missing="1", target_symbols=["^VIX"], horizons=["1"]))
    assert [c.objective.horizons for c in seen] == [[1]]


# --------------------------------------------------------------------------- le formulaire dit côté serveur


class _Scrape(HTMLParser):
    """Ce que le navigateur enverrait en soumettant `#run-form` de la page rendue (cases cochées, listes, premier choix d'un menu)."""

    def __init__(self):
        super().__init__()
        self.in_form, self.pairs, self.select, self.multiple, self.options = False, [], None, False, []
        self.textarea, self.text = None, []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form" and a.get("id") == "run-form":
            self.in_form = True
        elif not self.in_form:
            return
        elif tag == "input":
            kind = (a.get("type") or "text").lower()
            sent = a.get("name") and "disabled" not in a and kind not in ("button", "submit", "reset", "file")
            if sent and (kind not in ("checkbox", "radio") or "checked" in a):
                self.pairs.append((a["name"], a.get("value", "on" if kind in ("checkbox", "radio") else "")))
        elif tag == "select":
            self.select, self.multiple, self.options = a.get("name"), "multiple" in a, []
        elif tag == "option" and self.select:
            self.options.append((a.get("value"), "selected" in a))
        elif tag == "textarea" and a.get("name") and "disabled" not in a:      # I44 : hypothèse pré-enregistrée
            self.textarea, self.text = a["name"], []

    def handle_data(self, data):
        if self.textarea:
            self.text.append(data)

    def handle_endtag(self, tag):
        if tag == "form":
            self.in_form = False
        elif tag == "textarea" and self.textarea:
            self.pairs.append((self.textarea, "".join(self.text)))
            self.textarea = None
        elif tag == "select" and self.select:
            chosen = [v for v, picked in self.options if picked] or ([] if self.multiple or not self.options else [self.options[0][0]])
            self.pairs.extend((self.select, v) for v in chosen)
            self.select = None


def _scrape(html: str) -> FormData:
    parser = _Scrape()
    parser.feed(html)
    return FormData(parser.pairs)


@pytest.mark.parametrize("url,family,profile", [
    ("/ml", "ml", None), ("/ml?profile=deep", "ml", "deep"), ("/ml?profile=robust", "ml", "robust"),
    ("/ml?profile=regimes", "ml", "regimes"), ("/dl", "dl", None),
])
def test_a_view_said_by_the_server_builds_the_same_config_as_the_rendered_form(client, url, family, profile):
    """Le garde-fou : si le gabarit du formulaire change de nom de champ, `FormFromView` et la page ne disent plus la même chose."""
    view = forms.to_view(forms.default_config_dict(family))
    if profile:
        view = training_profiles.apply_patch(view, (dl_profiles if family == "dl" else training_profiles).get(profile).resolved_patch())
    from_page, _ = forms.build_config_dict(_scrape(client.get(url).text), target_symbol="^VIX", name="cmp")
    from_view, _ = forms.build_config_dict(forms.FormFromView(view), target_symbol="^VIX", name="cmp")
    assert from_view == from_page


def test_every_field_said_by_the_server_exists_in_a_rendered_form(client):
    """Chaque nom de champ que `FormFromView` envoie existe dans la page ML ou DL : le gabarit n'a pas renommé un champ sans que le lot
    le sache (la page ML ne montre pas les réglages des réseaux, la page DL ne montre pas les bornes Optuna des arbres)."""
    names = {n for page in ("/ml", "/dl") for n, _ in _scrape(client.get(page).text).multi_items()}
    said = set(forms.FormFromView(forms.to_view(forms.default_config_dict("dl")))._values)
    assert {n for n in said - names if n not in ("name", "target_symbol")} == set()


def test_a_changed_view_changes_the_submitted_config():
    """Les réglages que la page ne rend qu'en valeur par défaut au test précédent passent bien par le bon nom de champ."""
    view = forms.to_view(forms.default_config_dict())
    view["technical_lookbacks"] = {**view["technical_lookbacks"], "returns_windows": "3,9"}
    view["optuna_bounds"] = {**view["optuna_bounds"], "XGBoost": {**view["optuna_bounds"]["XGBoost"], "max_depth": [4, 6]}}
    view["regime_threshold_values"] = (0.2, 0.7)
    view.update(staged_screening=True, purge=True, holdout_months=18, reduction_corr_threshold=0.8, regimes="GLOBAL,CALM")
    cfg, errors = forms.build_config_dict(forms.FormFromView(view), target_symbol="^VIX", name="cmp")
    assert not errors
    assert cfg["features"]["technical_lookbacks"]["returns_windows"] == [3, 9]
    assert cfg["tuning"]["optuna_bounds"]["XGBoost"]["max_depth"] == [4, 6]
    assert tuple(cfg["validation"]["regime_threshold_values"]) == (0.2, 0.7)
    assert cfg["selection"]["screening_mode"] == "total_window" and cfg["validation"]["purge"] is True
    assert cfg["validation"]["holdout_months"] == 18 and cfg["universe"]["reduction_corr_threshold"] == 0.8
    assert cfg["objective"]["regimes"] == ["GLOBAL", "CALM"]


# --------------------------------------------------------------------------- « runs conseillés »


def _suspect_run(conn, run_id: str = "r1", target: str = "^VIX", horizon: int = 5) -> None:
    """Un run terminé au score trop beau (F1 0,95) : le conseiller propose d'abord de refaire avec la garde anti-fuite."""
    cfg = _cfg(target, (horizon,))
    cfg["name"] = run_id
    db.create_run(conn, run_id, target, horizon, "snap", json.dumps(cfg), "c", "s", 42)
    trial = db.create_trial(conn, run_id, "GLOBAL", "XGBoost", "SMOTE", 8, "shap")
    db.mark_best_trial(conn, trial)
    for fold, auc in enumerate((0.97, 0.96, 0.98), 1):
        db.add_fold_metrics(conn, trial, fold, "test", {"F1_dir": 0.95, "AUC_ovr_4cls": auc})
    db.finish_run(conn, run_id, status="done", n_trials=1)


def test_the_recommended_lot_takes_the_best_proposal_for_each_target(conn):
    _suspect_run(conn)
    items = launch_batches.recommended(conn, {})
    assert [(i["run_id"], i["target"], i["key"]) for i in items] == [("r1", "^VIX", "fix_leak")]
    assert launch_batches.summarize(items)["by_key"] == {"fix_leak": 1}


def test_the_recommended_lot_skips_runs_at_a_descriptive_horizon(conn):
    """ADR 0045 : la cible garde ses relances, tirées de son dernier run à un horizon non descriptif, et le lot relancé perd h252."""
    _suspect_run(conn, "r5", "^VIX", 5)
    _suspect_run(conn, "r252", "^VIX", 252)                                   # plus récent, mais descriptif
    launch_batches._advice_cache.clear()
    items = launch_batches.recommended(conn, {})
    assert [(i["run_id"], i["target"]) for i in items] == [("r5", "^VIX")]
    with conn:
        conn.execute("UPDATE run SET config_json = ? WHERE run_id = 'r5'", (json.dumps({**_cfg("^VIX", (5, 252)), "name": "r5"}),))
    launch_batches._advice_cache.clear()
    config, errors = launch_batches.build_recommended_config(conn, "r5", items[0]["key"], {})
    assert not errors and config.objective.horizons == [5]
    launch_batches._advice_cache.clear()


def test_the_parallel_analysis_gives_the_same_lot_and_reports_its_progress(conn):
    """Le lot analyse chaque cible (plusieurs minutes sur la vraie base) : en plusieurs fils, avec un avancement lisible par la page."""
    for i, target in enumerate(("^VIX", "GC=F", "^GSPC", "CL=F")):
        _suspect_run(conn, f"r{i}", target)
    launch_batches._advice_cache.clear()
    alone = launch_batches.recommended(conn, {})
    launch_batches._advice_cache.clear()
    together = launch_batches.recommended(conn, {}, workers=3)
    assert together == alone and len(together) == 4
    assert launch_batches.analysis_progress() == {"running": False, "done": 4, "total": 4}
    launch_batches._advice_cache.clear()


def test_the_progress_endpoint_answers_while_nothing_runs(client):
    body = client.get("/api/launch-batches/recommended/progress").json()
    assert set(body) == {"running", "done", "total"} and body["running"] is False


def test_the_light_run_detail_keeps_what_the_advisor_reads(conn):
    """`lite=True` saute ce que le diagnostic ne lit pas (intervalles conformes, tailles, FDR…), sans changer le diagnostic."""
    from patrick.tracking import history, retrain_advisor

    _suspect_run(conn)
    full = history.run_detail(conn, "r1", with_meta_labeling=False)
    light = history.run_detail(conn, "r1", with_meta_labeling=False, lite=True)
    assert set(light) == set(full)
    assert light["conformal"] is None and light["sizes"] == {} and light["screening_decisions"] == [] and light["fdr_result"] is None
    for key in ("headline", "fold_metrics", "pbo", "baselines", "best_trial", "dm_result", "suspect", "cumulative_trials"):
        assert json.dumps(light[key], sort_keys=True, default=str) == json.dumps(full[key], sort_keys=True, default=str), key   # (NaN != NaN)
    assert retrain_advisor.diagnose_run(conn, "r1", detail=light) == retrain_advisor.diagnose_run(conn, "r1", detail=full)


def test_a_target_no_longer_in_the_launchable_universe_is_not_recommended(conn):
    """`^EVZ` a d'anciens runs terminés mais n'est plus lançable : le proposer ferait refuser tout le lot à la mise en file."""
    assert "^EVZ" not in forms.TARGET_SOURCE_BY_SYMBOL
    _suspect_run(conn, "old", "^EVZ")
    _suspect_run(conn, "r1", "^VIX")
    items = launch_batches.recommended(conn, {})
    assert [i["target"] for i in items] == ["^VIX"]
    for item in items:
        config, errs = launch_batches.build_recommended_config(conn, item["run_id"], item["key"], {})
        assert config is not None and not errs


def test_a_target_the_form_would_refuse_is_not_recommended(conn, monkeypatch):
    """Historique devenu trop court (ex. séries FRED à 2023) : sa config serait refusée, donc annulerait tout le lot."""
    _suspect_run(conn, "r1", "^VIX")
    _suspect_run(conn, "r2", "GC=F")
    real = forms.history_length.check_min_history

    def short_history(symbol, years, store=None):
        result = real(symbol, years, store)
        return result if symbol != "GC=F" else type(result)(symbol=symbol, feasible=False, min_history_years=years,
                                                           earliest="2023-10-11", source="store", reason="Historique insuffisant")
    monkeypatch.setattr(forms.history_length, "check_min_history", short_history)
    items = launch_batches.recommended(conn, {})
    assert [i["target"] for i in items] == ["^VIX"]


def test_a_target_already_in_the_queue_is_not_recommended_again(conn):
    _suspect_run(conn)
    jobs_db.enqueue_job(conn, json.dumps(_cfg("^VIX")))
    assert launch_batches.recommended(conn, {}) == []


def test_the_recommended_config_is_the_one_the_prefilled_form_would_submit(client, conn, monkeypatch):
    _suspect_run(conn)
    monkeypatch.setattr(run_manager, "next_run_name", lambda sym: "cmp")
    page = client.get("/ml?run_id=r1&suggest=fix_leak")
    assert page.status_code == 200
    expected, errors = forms.build_config_dict(_scrape(page.text), target_symbol="^VIX", name="cmp")
    assert not errors
    config, errs = launch_batches.build_recommended_config(conn, "r1", "fix_leak", {})
    assert errs == [] and config.model_dump() == RunConfig.model_validate(expected).model_dump()


def test_a_suggestion_that_is_no_longer_proposed_is_an_error_not_a_launch(conn):
    _suspect_run(conn)
    config, errs = launch_batches.build_recommended_config(conn, "r1", "calibrate", {})
    assert config is None and "calibrate" in errs[0]
    config, errs = launch_batches.build_recommended_config(conn, "nope", "fix_leak", {})
    assert config is None and "introuvable" in errs[0]


def test_the_recommended_endpoint_analyses_then_launches_on_confirmation(client, conn, seen):
    _suspect_run(conn)
    plan = client.get("/api/launch-batches/recommended").json()
    assert plan["n"] == 1 and plan["items"][0]["key"] == "fix_leak"
    assert "garde anti-fuite" in plan["lines"] and "(1)" in plan["lines"]
    resp = client.post("/api/launch-batches/recommended", json={"items": [{"run_id": "r1", "key": "fix_leak"}]})
    assert resp.status_code == 200 and len(resp.json()["runs"]) == 1
    assert [c.objective.target_symbol for c in seen] == ["^VIX"] and seen[0].objective.horizons == [5]


def test_one_invalid_recommended_item_enqueues_nothing(client, conn, seen):
    _suspect_run(conn)
    resp = client.post("/api/launch-batches/recommended",
                       json={"items": [{"run_id": "r1", "key": "fix_leak"}, {"run_id": "nope", "key": "fix_leak"}]})
    assert resp.status_code == 400 and seen == []
    assert client.post("/api/launch-batches/recommended", json={"items": []}).status_code == 400


def test_advice_is_kept_between_the_batch_and_its_confirmation(conn, monkeypatch):
    """Le lot analyse chaque cible, puis la confirmation reconstruit chaque configuration : une seule analyse par run pendant 10 minutes."""
    from patrick.tracking import retrain_advisor

    calls = []
    monkeypatch.setattr(retrain_advisor, "advise_run", lambda c, run_id, **kw: calls.append(run_id) or {"run": run_id})
    launch_batches._advice_cache.clear()
    assert launch_batches._advice(conn, "r1", {}) == {"run": "r1"}
    assert launch_batches._advice(conn, "r1", {}) == {"run": "r1"}
    assert launch_batches._advice(conn, "r2", {}) == {"run": "r2"}
    assert calls == ["r1", "r2"]

    real = launch_batches.time.monotonic()
    monkeypatch.setattr(launch_batches.time, "monotonic", lambda: real + launch_batches._ADVICE_TTL_S + 1)
    launch_batches._advice(conn, "r1", {})
    assert calls == ["r1", "r2", "r1"]                    # périmée : recalculée
    launch_batches._advice_cache.clear()


def test_a_batch_launch_remembers_which_suggestion_produced_each_job(client, conn, seen):
    _suspect_run(conn)
    client.post("/api/launch-batches/recommended", json={"items": [{"run_id": "r1", "key": "fix_leak"}]})
    row = conn.execute("SELECT parent_run_id, suggestion_key, source FROM relaunch_log WHERE job_id = 'job1'").fetchone()
    assert row == ("r1", "fix_leak", "batch")


def test_the_prefilled_form_carries_its_suggestion_to_the_launch(client, conn, seen):
    _suspect_run(conn)
    page = client.get("/ml?run_id=r1&suggest=fix_leak")
    assert 'name="suggest_key" value="fix_leak"' in page.text and 'name="suggest_run_id" value="r1"' in page.text
    assert 'name="suggest_key"' not in client.get("/ml").text                         # une page sans suggestion n'en porte pas
    fields: dict[str, list[str]] = {"target_symbols": ["^VIX"]}
    for name, value in _scrape(page.text).multi_items():
        fields.setdefault(name, []).append(value)
    resp = client.post("/runs", data=fields)
    assert resp.status_code == 200, resp.text
    row = conn.execute("SELECT parent_run_id, suggestion_key, source FROM relaunch_log").fetchone()
    assert row == ("r1", "fix_leak", "form")


def test_expected_value_weighs_the_score_by_the_pooled_signal_and_the_computing_time():
    ev = launch_batches.expected_value
    assert ev(60, 0, None) == 60 and ev(60, 60, None) == 30                 # une heure de calcul divise la valeur par deux
    assert ev(60, 30, True) > ev(60, 30, None) > ev(60, 30, False)          # signal regroupé significatif, jamais mesuré, mesuré sans signal
    assert ev(90, 240, None) < ev(50, 20, True)                             # un long run très bien noté passe après un court sur une cible à signal
    assert ev(60, None, None) == 60


def test_target_signals_reads_the_pooled_table_per_target(conn):
    conn.executemany("INSERT INTO pooled_signal (target, horizon, n_runs, n_dates, auc, auc_run_mean, p_value, q_value, significant) "
                     "VALUES (?, ?, 1, 300, 0.6, 0.6, 0.01, 0.05, ?)", [("^VIX", 1, 0), ("^VIX", 5, 1), ("AAPL", 1, 0)])
    conn.commit()

    assert launch_batches.target_signals(conn) == {"^VIX": True, "AAPL": False}


def test_top_signal_ranks_significant_targets_first_then_by_pooled_auc(conn):
    rows = [("^VIX", 1, 0.62, 1), ("AAPL", 1, 0.70, 0), ("AAPL", 5, 0.55, 0), ("MSFT", 1, 0.58, 1), ("RETIRED", 1, 0.9, 1), ("GC=F", 1, None, 0)]
    conn.executemany("INSERT INTO pooled_signal (target, horizon, n_runs, n_dates, auc, auc_run_mean, p_value, q_value, significant) "
                     "VALUES (?, ?, 1, 300, ?, 0.5, 0.01, 0.05, ?)", rows)
    conn.commit()
    candidates = ["^VIX", "AAPL", "MSFT", "GC=F", "NEVER"]

    assert launch_batches.top_signal(conn, candidates) == ["^VIX", "MSFT", "AAPL"]      # hors univers et sans AUC : écartées
    assert launch_batches.top_signal(conn, candidates, n=1) == ["^VIX"]
    conn.execute("DELETE FROM pooled_signal")
    conn.commit()
    assert launch_batches.top_signal(conn, candidates) == []


# --------------------------------------------------------------------------- vitesse du lot (17/11/2026)


def test_history_span_reads_the_index_not_the_parquet(tmp_path, monkeypatch):
    """Faisabilité et historique minimal ne veulent que la taille et le premier jour : pas de lecture du parquet (0,16 s pour chaque cible du lot)."""
    import pandas as pd

    from patrick.data.store import DataStore

    store = DataStore(root=str(tmp_path))
    df = pd.DataFrame({"x": range(30)}, index=pd.bdate_range("2015-03-02", periods=30))
    store.save("raw_ABC", df)
    monkeypatch.setattr(DataStore, "load", lambda *a, **k: pytest.fail("le parquet ne doit pas être lu"))
    assert store.history_span("raw_ABC") == (30, pd.Timestamp("2015-03-02"))
    assert store.history_span("raw_ABSENT") is None
    from patrick.validation import feasibility, history_length

    assert feasibility.check_feasibility("ABC", 1, store=store).n_obs == 30
    assert history_length.check_min_history("ABC", 5, store=store).earliest == "2015-03-02"


def test_history_span_falls_back_on_an_old_index_entry(tmp_path):
    import json

    import pandas as pd

    from patrick.data.store import DataStore

    store = DataStore(root=str(tmp_path))
    store.save("raw_OLD", pd.DataFrame({"x": range(12)}, index=pd.bdate_range("2020-01-01", periods=12)))
    index = tmp_path / "_index.json"
    data = json.loads(index.read_text())
    for field in ("rows", "date_min"):
        data["raw_OLD"]["snapshots"][-1].pop(field)                       # un index écrit avant que ces champs existent
    index.write_text(json.dumps(data))
    assert store.history_span("raw_OLD") == (12, pd.Timestamp("2020-01-01"))


def test_the_trial_averages_come_from_one_query_and_match_the_old_ones(conn):
    from patrick.tracking import history

    _suspect_run(conn)
    run_id = "r1"
    extra = db.create_trial(conn, run_id, "GLOBAL", "LightGBM", "SMOTE", 6, "shap")           # un essai sans aucune métrique
    db.add_fold_metrics(conn, extra, 1, "holdout", {"F1_dir": 0.4})
    trials = history._trials_for_run(conn, run_id)
    assert len(trials) == 2
    for trial in trials:
        assert trial["test_f1_dir"] == history._avg_metric(conn, trial["trial_id"], ("test", "test_path"))
        assert trial["holdout_f1_dir"] == history._avg_metric(conn, trial["trial_id"], ("holdout",))
    only_holdout = next(t for t in trials if t["trial_id"] == extra)
    assert only_holdout["test_f1_dir"] is None and only_holdout["holdout_f1_dir"] == pytest.approx(0.4)


def test_validating_a_batch_does_not_look_up_run_names(conn, monkeypatch):
    """La reconstruction de chaque configuration cherchait le prochain numéro de la cible (0,07 s) ; la validation d'un lot n'en a pas besoin."""
    from patrick.webapp import run_manager

    _suspect_run(conn)
    asked: list[str] = []
    real = run_manager.next_run_name
    monkeypatch.setattr(run_manager, "next_run_name", lambda symbol: asked.append(symbol) or real(symbol))
    assert [i["target"] for i in launch_batches.recommended(conn, {})] == ["^VIX"]
    assert asked == []
    config, errs = launch_batches.build_recommended_config(conn, "r1", "fix_leak", {})        # le lancement, lui, prend un vrai numéro
    assert config is not None and not errs and asked == ["^VIX"]


def test_the_ml_fragment_prewarms_the_analysis_once_and_the_switch_turns_it_off(client, conn, monkeypatch):
    started: list[str | None] = []
    monkeypatch.setattr(launch_batches.threading, "Thread", lambda target, args, name, daemon: type(
        "T", (), {"start": lambda self: started.append(name)})())
    monkeypatch.setattr(launch_batches, "_prewarm_at", None)
    monkeypatch.setenv("PATRICK_ADVICE_PREWARM", "0")
    client.get("/fragments/launch-batches?family=ml")
    assert started == []                                                   # inhibé (réglage des tests)
    monkeypatch.setenv("PATRICK_ADVICE_PREWARM", "1")
    client.get("/fragments/launch-batches?family=dl")
    assert started == []                                                   # seule la page ML a un lot conseillé
    client.get("/fragments/launch-batches?family=ml")
    client.get("/fragments/launch-batches?family=ml")
    assert started == ["advice-prewarm"]                                   # une seule fois par durée de validité
    monkeypatch.setattr(launch_batches, "_prewarm_at", None)


# --------------------------------------------------------------------------- cibles sans cotation récente (porte de fraîcheur)

STALE = {"GC=F": {"last": "2025-12-26", "checked": "2026-12-03", "late": 245}}


def test_a_target_no_longer_quoted_leaves_every_batch_and_is_listed_apart(conn):
    out = launch_batches.overview(conn, "ml", ["^GSPC", "GC=F"], {}, TODAY, sources=forms.TARGET_SOURCE_BY_SYMBOL, stale=STALE)
    assert out["never"] == ["^GSPC"]
    assert all("GC=F" not in c["symbols"] for c in out["by_class"])
    assert out["stale"] == [{"symbol": "GC=F", **STALE["GC=F"]}]


def test_a_target_no_longer_quoted_is_not_recommended(conn):
    _suspect_run(conn, "r1", "^VIX")
    assert [i["target"] for i in launch_batches.recommended(conn, {}, stale={})] == ["^VIX"]
    assert launch_batches.recommended(conn, {}, stale={"^VIX": STALE["GC=F"]}) == []


def test_the_fragment_names_the_targets_left_out(client, conn, monkeypatch):
    from patrick.tracking import data_health

    monkeypatch.setattr(data_health, "stale_targets", lambda *a, **k: STALE)
    ml = client.get("/fragments/launch-batches?family=ml").text
    cards = [json.loads(chunk.split("'")[0]) for chunk in ml.split("data-symbols='")[1:]]
    assert cards and all("GC=F" not in symbols for symbols in cards)
    assert "sans cotation récente" in ml and "dernière cotation 2025-12-26" in ml


# --------------------------------------------------------------------------- lots du RL et champions qui résistent

def _rl_job(conn, symbol: str, created_at: str, engine: int | None = 2, status: str = "done", **stats) -> None:
    job_id = jobs_db.enqueue_job(conn, json.dumps({"kind": "rl", "objective": {"target_symbol": symbol}}, separators=(",", ":")))
    conn.execute("UPDATE job SET status = ?, created_at = ?, result_json = ? WHERE job_id = ?",
                 (status, created_at, json.dumps({"engine_version": engine, "stats": stats}), job_id))
    conn.commit()


def test_the_rl_redo_lot_reads_the_last_run_of_each_target(conn):
    _rl_job(conn, "AAPL", "2026-10-01 10:00:00", engine=None)                                   # ancien moteur, jamais refait
    _rl_job(conn, "MSFT", "2026-10-01 10:00:00", engine=None)
    _rl_job(conn, "MSFT", "2026-12-01 10:00:00")                                                # refait depuis
    _rl_job(conn, "NVDA", "2026-12-01 10:00:00", delay={"suspect": True})                       # alerte de fuite
    _rl_job(conn, "AMD", "2026-10-01 10:00:00", engine=None)
    _rl_job(conn, "AMD", "2026-12-02 10:00:00", status="queued")                                # déjà en file
    assert launch_batches.rl_redo_targets(conn) == {"AAPL", "NVDA", "AMD"}
    lots = launch_batches.rl_batches(conn, ["KO", "^VIX"], ["NVDA", "AAPL", "MSFT", "AMD", "^VIX"], {"^VIX": "volatility"})
    assert lots == {"never": ["KO"], "redo": ["NVDA", "AAPL"]}


def test_the_rl_page_shows_its_two_lots_and_the_ml_page_does_not(client, conn):
    _rl_job(conn, "AAPL", "2026-10-01 10:00:00", engine=None)
    html = client.get("/fragments/launch-batches?family=rl").text
    assert 'data-rl="never"' in html and """data-rl="redo" data-symbols='["AAPL"]'""" in html
    assert "data-rl=" not in client.get("/fragments/launch-batches?family=ml").text


def test_a_champion_that_keeps_winning_lowers_the_value_of_a_relaunch(conn):
    from patrick.tracking import relaunch_stats

    def duel(target: str, decision: str, criterion: str = "AUC_dir") -> None:
        conn.execute("INSERT INTO duel_outcome(run_id, target, horizon, decision, criterion) VALUES ('x', ?, 1, ?, ?)", (target, decision, criterion))

    for i in range(40):                       # premier duel gagné une fois sur deux, troisième duel jamais
        for _ in range(3):
            duel(f"T{i}", "challenger_wins" if i % 2 else "champion_wins")
    duel("T0", "champion_wins", "RMSE")       # valeur exacte : autre échelle, ignorée
    record = relaunch_stats.champion_record(conn)
    assert record["total"] == {"n": 120, "wins": 60} and record["streaks"][("T0", 1)] == 3 and record["streaks"][("T1", 1)] == 0
    assert relaunch_stats.streak_factor(record, "T0", [1]) == relaunch_stats.FACTOR_MIN
    assert relaunch_stats.streak_factor(record, "T1", [1]) > 1.0
    assert relaunch_stats.streak_factor(record, "INCONNU", [1]) == 1.0 and relaunch_stats.streak_factor(None, "T0", [1]) == 1.0
    duel("T0", "promoted_first", None)
    assert relaunch_stats.champion_record(conn)["streaks"][("T0", 1)] == 0
    assert launch_batches.expected_value(100, 0, None, 0.7) == pytest.approx(70.0)


# --------------------------------------------------------------------------- les 28 cryptos dans la liste des cibles


def test_every_crypto_of_the_card_is_in_one_group_with_its_own_threshold(client):
    from patrick.webapp import forms

    cryptos = [s for g in ("Crypto", "Crypto (majeures)") for s, _ in forms.TARGET_GROUPS[g]]
    assert len(cryptos) >= 25
    for url in ("/ml", "/dl", "/rl"):
        html = client.get(url).text
        group = html.split('<optgroup label="Crypto">', 1)[1].split("</optgroup>", 1)[0]      # le bitcoin y était seul
        assert [s for s in cryptos if f'<option value="{s}"' not in group] == [], url
        assert 'label="Crypto (majeures)"' not in html
        if url != "/rl":
            assert group.count('data-min-years="5"') == len(cryptos)                          # sinon app.js les grise à 10 ans


def test_a_crypto_run_is_configured_with_its_class_threshold_in_every_family():
    from starlette.datastructures import FormData

    from patrick.webapp import forms_rl

    for symbol, years in (("SOL-USD", 5), ("^GSPC", 10)):
        cfg, _ = forms_rl.build_rl_config_dict(FormData(), target_symbol=symbol, name="t")
        assert cfg["data_quality"]["min_history_years"] == years


# --------------------------------------------------------------------------- ne relire que ce qui a changé (IV3, IV4 du 01/01/2027)

def _queries(conn) -> list[str]:
    seen: list[str] = []
    conn.set_trace_callback(seen.append)
    return seen


def test_the_configuration_of_a_known_run_is_not_read_again(conn):
    _add_run(conn, "a1", "^GSPC", 1, "done")
    assert launch_batches.executed_pairs(conn, "ml") == {"^GSPC": {1}}
    _add_run(conn, "a2", "^VIX", 5, "done", algos=("MLP",))
    seen = _queries(conn)
    assert launch_batches.executed_pairs(conn, "ml") == {"^GSPC": {1}} and launch_batches.executed_pairs(conn, "dl") == {"^VIX": {5}}
    read = [q for q in seen if "config_json FROM run" in q]
    assert len(read) == 1 and "'a2'" in read[0] and "'a1'" not in read[0]


def test_the_rl_lots_go_through_the_partial_index(conn):
    _rl_job(conn, "AAPL", "2026-10-01 10:00:00", engine=None)
    seen = _queries(conn)
    assert launch_batches.rl_executed_targets(conn) == launch_batches.rl_redo_targets(conn) == {"AAPL"}
    conn.set_trace_callback(None)
    lists = [q for q in seen if "target_symbol" in q]
    assert len(lists) == 2
    for query in lists:
        assert any("idx_job_rl" in row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + query)), query


def test_only_a_target_that_changed_is_diagnosed_again(conn, monkeypatch):
    from patrick.tracking import retrain_advisor

    _suspect_run(conn, "r1", "^VIX")
    _suspect_run(conn, "r2", "^GSPC")
    diagnosed: list[str] = []
    real = retrain_advisor.diagnose_run
    monkeypatch.setattr(retrain_advisor, "diagnose_run", lambda c, run_id, **kw: diagnosed.append(run_id) or real(c, run_id, **kw))

    def lot() -> list[dict]:
        launch_batches._advice_cache.clear()                  # durée de validité passée
        return launch_batches.recommended(conn, {}, stale={})

    first = lot()
    assert sorted(diagnosed) == ["r1", "r2"]
    diagnosed.clear()
    assert lot() == first and diagnosed == []
    _add_run(conn, "r3", "^GSPC", 10, "failed")               # un run de plus sur une seule des deux cibles
    assert lot() == first and diagnosed == ["r2"]


def test_a_kept_diagnosis_still_follows_the_live_record(conn):
    from patrick.tracking import retrain_advisor

    _suspect_run(conn, "r1", "^VIX")
    launch_batches._advice_cache.clear()
    assert launch_batches._advice(conn, "r1", {})["diagnosis"].live_n == 0
    trial = conn.execute("SELECT trial_id FROM trial WHERE run_id = 'r1'").fetchone()[0]
    with conn:
        conn.execute("INSERT INTO prediction(trial_id, ts, split, y_true, y_pred) VALUES (?, '2026-12-30', 'live', 3, 3)", (trial,))
        conn.execute("INSERT INTO live_failure(run_id, reason, detail, n, first_at, last_at) VALUES ('r1', 'missing_columns', "
                     "'Training pool columns missing from the fresh data: [''a'']', 5, '2026-12-20', '2026-12-30')")
    launch_batches._advice_cache.clear()
    again = launch_batches._advice(conn, "r1", {})["diagnosis"]
    assert (again.live_n, again.live_hits) == (1, 1) and again.live_failure["missing"] == ["a"]
    assert again == retrain_advisor.diagnose_run(conn, "r1", history={})
