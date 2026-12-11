"""Test de fumée de l'interface web : le pipeline tourne pour de vrai, dans un
vrai `patrick worker` en process séparé (Phase 3.1) — pas de réseau : au lieu
de monkeypatcher `ingest()` (invisible pour un process séparé, qui ne partage
aucun état Python avec le process de test), on pré-remplit le cache disque du
`DataStore` avec la même donnée synthétique que `test_pipeline_smoke.py` ;
`ingest()` la retrouve normalement via son chemin de cache habituel, que ce
soit exécuté en process ou dans le worker séparé.

Chaque test isole sa propre base SQLite et son propre data lake sur
`tmp_path` via les variables d'environnement `PATRICK_DB_PATH`/
`PATRICK_STORE_ROOT` (lues à chaque appel, pas figées à l'import — cf.
`tracking.db.default_db_path`/`data.store._default_store_dir`), sans quoi
tous les tests partageraient la vraie base `~/.patrick/patrick.db`.
"""
from __future__ import annotations

import subprocess
import sys
import time
from unittest import mock

import numpy as np
import pandas as pd
import pytest
from conftest import NEW_RUN_INGEST_TAG
from fastapi.testclient import TestClient
from starlette.datastructures import FormData

from patrick.config import defaults as D
from patrick.config.schema import DataQualityConfig, RunConfig
from patrick.data.ingest import quality_window_tag
from patrick.data.publication_lag import PIT_VERSION
from patrick.data.store import DataStore
from patrick.tracking import db as trackdb
from patrick.tracking import jobs as jobs_db
from patrick.webapp import forms, run_manager
from patrick.webapp.app import app

# Rapport de correction, D1 : les deux tests lancent un run pipeline complet
# via un vrai worker séparé (~50s chacun mesurés) -- exclus par défaut,
# cf. pyproject.toml.
pytestmark = pytest.mark.slow

TARGET_SYMBOL = "^VIX"
# Le formulaire web crée les runs avec `D.DEFAULT_FRED_POINT_IN_TIME` (ALFRED depuis 74e3ffe) : `ingest()` ne sert le
# cache que si sa version point-in-time porte ce même mode. Figée à `publication_lag`, la donnée synthétique était
# jugée périmée, le worker retéléchargeait le vrai marché et les tests dépassaient leur délai sur la CI.
# Depuis l'ADR 0035, le formulaire fixe aussi `window_years` : la version porte l'étiquette de la fenêtre (`:qw10f`), sinon le
# même retéléchargement du vrai marché.
PIT_META = {"pit_version": f"{PIT_VERSION}:{D.DEFAULT_FRED_POINT_IN_TIME}"
                           + quality_window_tag(DataQualityConfig(window_years=D.DEFAULT_QUALITY_WINDOW_YEARS)) + NEW_RUN_INGEST_TAG}


def _synthetic_raw(n=1500, seed=0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2015-01-01", periods=n)
    target = 15 + np.cumsum(rng.normal(0, 0.5, n)).clip(min=-10)
    df = pd.DataFrame({"IDX_VIX": target}, index=idx)
    df["SPX_LIKE"] = 3000 + np.cumsum(rng.normal(0, 5, n))
    df["NFCI"] = np.cumsum(rng.normal(0, 0.02, n))
    df["T10Y2Y"] = np.cumsum(rng.normal(0, 0.01, n))
    return df


# Every detached `patrick worker` spawned by `run_manager._spawn_worker`
# during this module -- checked by the module's LAST test.
_SPAWNED_WORKERS: list[subprocess.Popen] = []


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path, monkeypatch):
    """Base + data lake dédiés à ce test, et arrêt automatique rapide du
    worker séparé une fois la file vide (pas de process fantôme entre tests)."""
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    monkeypatch.setenv("PATRICK_STORE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("PATRICK_WORKER_IDLE_TIMEOUT", "8")
    # Saved with the point-in-time version `ingest()` expects (F01): an
    # unversioned snapshot is treated as stale and the worker then fetched REAL
    # data (local cache or network) -- the test silently stopped being offline.
    DataStore(root=str(tmp_path / "store")).save(f"raw_{TARGET_SYMBOL}", _synthetic_raw(), meta=PIT_META)

    real_spawn_worker = run_manager._spawn_worker
    real_popen = subprocess.Popen

    def recording_popen(*args, **kwargs):
        proc = real_popen(*args, **kwargs)
        _SPAWNED_WORKERS.append(proc)
        return proc

    def recording_spawn_worker(idle_timeout: float) -> None:
        with mock.patch.object(run_manager.subprocess, "Popen", recording_popen):
            real_spawn_worker(idle_timeout)

    monkeypatch.setattr(run_manager, "_spawn_worker", recording_spawn_worker)
    first_spawned = len(_SPAWNED_WORKERS)
    yield

    # Tests that don't wait for their runs to finish would otherwise leave
    # the detached worker (`start_new_session`/`DETACHED_PROCESS`, see
    # `_spawn_worker`) running full pipelines into the next tests: stop it,
    # then empty this test's queue so nothing is left 'queued'/'running'.
    spawned_here = _SPAWNED_WORKERS[first_spawned:]
    for proc in spawned_here:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=30)
    if spawned_here:
        conn = trackdb.connect(str(tmp_path / "patrick.db"))
        try:
            for job_id in jobs_db.list_queued_job_ids(conn):
                jobs_db.finish_job(conn, job_id, "error", error="aborted by test teardown")
            while (job := jobs_db.active_job(conn)) is not None:
                jobs_db.finish_job(conn, job["job_id"], "error", error="aborted by test teardown")
        finally:
            conn.close()


def _form_data(tmp_path) -> dict:
    return {
        "target_symbols": [TARGET_SYMBOL],
        "horizons": ["3", "5"],
        "flat_thr": "0.003",
        "regimes": "GLOBAL",
        "start_date": "2015-01-01",
        "yf_coverage": "0.85",
        "interact_top_base": "15",
        "interact_top_pairs": "8",
        "interact_final_n": "6",
        "pool_prefilter": "60",
        "n_wf_folds": "2",
        "min_train_frac": "0.5",
        "min_train_rows": "100",
        "min_test_rows": "20",
        "selection_method": "shap",
        "n_features_grid": "5,8",
        "shap_sample": "200",
        "tuning_enabled": "on",
        "optuna_select_top_k_per_horizon": "on",
        "top_k": "2",
        "n_trials": "3",
        "cv_splits": "2",
        "output_dir": str(tmp_path / "runs"),
        "seed": "42",
        "families": ["technical", "interactions", "spike", "vol_models", "macro"],
        "vol_models": ["egarch", "kalman"],
        "sampler_candidates": ["SMOTE"],
        "algos": ["RandomForest", "XGBoost"],
    }


def _to_formdata(d: dict) -> FormData:
    """Convertit le dict de `_form_data` (valeurs `list` pour les champs
    multi-sélection) en `starlette.datastructures.FormData` -- la même forme
    que celle que `forms.build_config_dict` reçoit en production via `await
    request.form()`, sans passer par un aller-retour HTTP réel."""
    pairs = []
    for k, v in d.items():
        if isinstance(v, list):
            pairs.extend((k, item) for item in v)
        else:
            pairs.append((k, v))
    return FormData(pairs)


# Au-delà de ce taux d'occupation moyen des processeurs pendant l'attente, un délai dépassé est attribué à la machine, pas au code
# (KNOWN_ISSUES : 235 s sans même commencer les essais, charge 19 sur 4 coeurs, aucun processus de test concurrent).
SATURATED_CPU_PERCENT = 90.0


# A17 (200 idées, 2026-12-11) : le délai des tests lents n'est plus un nombre fixe de secondes mais un budget rapporté à la vitesse
# MESURÉE de la machine : un étalon (calcul numpy + boucle Python, toujours le même) est chronométré au premier appel ; 0,17 s sur le PC
# de référence (8 cœurs, 2026-12-11). Un poste deux fois plus lent a deux fois plus de temps, au plus `MAX_SLOWDOWN` fois : au-delà,
# la machine est jugée saturée (règle du `xfail` ci-dessous), jamais le délai allongé sans mesure.
REFERENCE_CALIBRATION_S = 0.17
MAX_SLOWDOWN = 4.0
_slowdown_cache: list[float] = []


def _calibration_seconds() -> float:
    import numpy as np

    t = time.perf_counter()
    rng = np.random.default_rng(0)
    a = rng.normal(size=(300, 300))
    for _ in range(20):
        a = np.tanh(a @ a.T / 300)
    s = 0
    for i in range(1_500_000):
        s += i % 7
    return time.perf_counter() - t


def machine_slowdown() -> float:
    """Lenteur de cette machine par rapport à la référence (au moins 1, au plus `MAX_SLOWDOWN`), mesurée une fois (meilleur de 3)."""
    if not _slowdown_cache:
        best = min(_calibration_seconds() for _ in range(3))
        _slowdown_cache.append(min(MAX_SLOWDOWN, max(1.0, best / REFERENCE_CALIBRATION_S)))
    return _slowdown_cache[0]


def run_budget_s(reference_s: float) -> float:
    """`reference_s` secondes sur le PC de référence, rapportées à la vitesse mesurée de cette machine."""
    return reference_s * machine_slowdown()


def _wait_for_status(client, run_id, *, not_in: set[str], deadline_s: float) -> dict:
    """Attend que le run quitte les statuts `not_in`. Délai dépassé sur une machine saturée (occupation moyenne des processeurs
    >= `SATURATED_CPU_PERCENT` pendant l'attente, mesurée) : `xfail` avec la mesure, au lieu d'un échec qui accuserait le code.
    Sur une machine disponible, le délai reste un échec. Ne JAMAIS allonger le délai à l'aveugle (règle du projet)."""
    import psutil

    psutil.cpu_percent(None)                       # amorce : la mesure suivante couvre toute l'attente
    deadline = time.time() + deadline_s
    status = None
    while time.time() < deadline:
        status = client.get(f"/runs/{run_id}/status").json()
        if status["status"] not in not_in:
            return status
        time.sleep(0.5)
    assert status is not None, "aucune réponse du serveur"
    busy = psutil.cpu_percent(None)
    if busy >= SATURATED_CPU_PERCENT:
        pytest.xfail(f"machine saturée ({busy:.0f} % des processeurs occupés pendant {deadline_s:.0f} s) : délai non imputable au code, "
                     f"statut encore {status['status']!r}")
    raise AssertionError(f"délai dépassé ({deadline_s:.0f} s, machine {machine_slowdown():.1f} fois plus lente que la référence ; "
                         f"{busy:.0f} % des processeurs occupés), statut encore {status['status']!r}: {status}")


def test_run_via_web_form_end_to_end(tmp_path):
    client = TestClient(app)
    resp = client.post("/runs", data=_form_data(tmp_path))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert len(body["runs"]) == 1, body
    run = body["runs"][0]
    # `start_run` enfile désormais toujours en base ('queued') : la transition
    # vers 'running' est décidée par le worker séparé, jamais immédiate.
    assert run["status"] == "queued", run
    run_id = run["run_id"]

    status = _wait_for_status(client, run_id, not_in={"queued", "running"}, deadline_s=run_budget_s(240))
    assert status["status"] == "done", status

    results = client.get(f"/runs/{run_id}/results").json()
    assert results["n_evaluations"] > 0
    assert results["final_best"] is not None
    assert "best_model" in results["artifacts"]
    assert "leaderboard_csv" in results["artifacts"]

    download = client.get(f"/runs/{run_id}/download/best_model")
    assert download.status_code == 200


def test_second_run_queues_then_auto_starts(tmp_path):
    """Un run soumis pendant qu'un autre tourne/attend n'est jamais rejeté
    (pas de 409) mais mis en file d'attente, puis démarré automatiquement dès
    que l'actif se termine (le worker séparé les traite un par un, FIFO)."""
    client = TestClient(app)

    form_a = _form_data(tmp_path)
    form_a["output_dir"] = str(tmp_path / "runs_a")
    resp_a = client.post("/runs", data=form_a)
    assert resp_a.status_code == 200, resp_a.text
    run_a = resp_a.json()["runs"][0]
    assert run_a["status"] == "queued"

    form_b = _form_data(tmp_path)
    form_b["output_dir"] = str(tmp_path / "runs_b")
    resp_b = client.post("/runs", data=form_b)
    assert resp_b.status_code == 200, resp_b.text
    run_b = resp_b.json()["runs"][0]
    assert run_b["status"] == "queued"

    # run_a doit être réclamé par le worker (unique) avant run_b : file FIFO.
    a_status = _wait_for_status(client, run_a["run_id"], not_in={"queued"}, deadline_s=run_budget_s(90))
    assert a_status["status"] == "running", a_status

    state = client.get("/api/run-state").json()
    assert state["active_run"]["id"] == run_a["run_id"]
    assert [q["id"] for q in state["queue"]] == [run_b["run_id"]]

    b_status = _wait_for_status(client, run_b["run_id"], not_in={"queued"}, deadline_s=run_budget_s(180))
    assert b_status["status"] in ("running", "done"), b_status


def test_batch_submit_queues_one_job_per_target(tmp_path):
    """Sélectionner plusieurs cibles dans le formulaire enfile un job par
    cible, chacun avec un nom/dossier de sortie distinct -- pas de nouvel
    orchestrateur, juste plusieurs jobs pour la même queue FIFO.

    Soumet aussi un `output_dir` explicite : c'est la seule combinaison qui
    exerce le garde-fou anti-collision de `create_run`
    (`len(targets) > 1 and raw_output_dir`) -- sans elle, un dossier partagé
    entre plusieurs cibles écraserait leurs artefacts les uns les autres, et
    rien ne le détecterait.

    ^GSPC (pas ^AORD) : univers réduit (feature/universe-reduction) --
    ^AORD a été retiré (groupe "Indices" réduit à ^GSPC/^VIX), le
    soumettre renverrait désormais 400 ("choix invalide") au lieu de 200.
    ^GSPC reste dans l'univers réduit et distinct de TARGET_SYMBOL (^VIX)."""
    DataStore(root=str(tmp_path / "store")).save("raw_^GSPC", _synthetic_raw(seed=1))
    client = TestClient(app)

    base_output_dir = str(tmp_path / "shared_runs")
    form = _form_data(tmp_path)
    form["target_symbols"] = [TARGET_SYMBOL, "^GSPC"]
    form["output_dir"] = base_output_dir
    resp = client.post("/runs", data=form)
    assert resp.status_code == 200, resp.text
    runs = resp.json()["runs"]

    assert len(runs) == 2
    assert {r["target"] for r in runs} == {TARGET_SYMBOL, "^GSPC"}
    assert len({r["run_id"] for r in runs}) == 2

    # Chaque job existe bien côté serveur, dans un état actif légitime, avec
    # un nom distinct dérivé de SA cible -- pas seulement "la réponse HTTP
    # avait 2 entrées" (assertion trop faible pour détecter un job perdu ou
    # mal routé).
    output_dirs = set()
    for r in runs:
        status = client.get(f"/runs/{r['run_id']}/status").json()
        assert status["status"] in ("queued", "running"), status
        assert status["name"].startswith(forms.slug_target(r["target"])), status

        # Le dossier de sortie réellement persisté (config du job, pas
        # simplement la réponse HTTP) doit être suffixé par le nom généré de
        # CE job, sous le dossier partagé soumis dans le formulaire -- et
        # donc distinct de celui de l'autre cible.
        config = run_manager.get_run_config(r["run_id"])
        expected_dir = f"{base_output_dir}/{status['name']}"
        assert config.output.dir == expected_dir, config.output.dir
        output_dirs.add(config.output.dir)

    assert len(output_dirs) == 2


def test_relaunch_reuses_config_with_fresh_name(tmp_path):
    client = TestClient(app)
    resp = client.post("/runs", data=_form_data(tmp_path))
    run_id = resp.json()["runs"][0]["run_id"]
    _wait_for_status(client, run_id, not_in={"queued", "running"}, deadline_s=run_budget_s(240))

    relaunch_resp = client.post(f"/runs/{run_id}/relaunch", follow_redirects=False)
    assert relaunch_resp.status_code == 303, relaunch_resp.text
    new_run_id = relaunch_resp.headers["location"].rsplit("/", 1)[-1]
    assert new_run_id != run_id

    old_config = run_manager.get_run_config(run_id)
    new_config = run_manager.get_run_config(new_run_id)
    assert new_config.objective.target_symbol == old_config.objective.target_symbol
    assert new_config.objective.horizons == old_config.objective.horizons
    assert new_config.name != old_config.name
    assert new_config.name.startswith(forms.slug_target(old_config.objective.target_symbol))


def test_relaunch_falls_back_to_run_table_for_cli_only_run(tmp_path):
    """Un run lancé en CLI (`patrick run`) n'écrit jamais de ligne `job` --
    seule une soumission via le formulaire web le fait (`run_manager.
    start_run`). `run_manager.get_run_config` (qui ne lit que `job`) renvoie
    donc `None` pour un tel run, et la relance doit basculer sur
    `run.config_json` (table remplie par TOUT run, CLI ou web) plutôt que de
    le traiter comme introuvable -- exactement le scénario que le repli de
    `relaunch_run` existe pour couvrir.

    On simule ce cas en insérant directement une ligne `run` (via
    `trackdb.upsert_snapshot`/`create_run`, sans ligne `job` correspondante)
    plutôt qu'en soumettant via `/runs` -- construire la config passe quand
    même par `forms.build_config_dict` (le même code que `create_run` en
    production), juste sans l'aller-retour HTTP. On n'attend pas que le
    pipeline relancé atteigne `done` (inutile pour vérifier le repli et le
    round-trip de config) : seule la réponse immédiate de `/relaunch` est
    vérifiée, comme suggéré en revue -- réel (vraie DB, vraie route, vraie
    queue), pas mocké."""
    client = TestClient(app)

    config_dict, errs = forms.build_config_dict(
        _to_formdata(_form_data(tmp_path)), target_symbol=TARGET_SYMBOL, name="cli_manual_run",
    )
    assert not errs, errs
    config_dict["output"]["dir"] = str(tmp_path / "cli_runs" / "cli_manual_run")
    config = RunConfig.model_validate(config_dict)

    run_id = "cli_only_run"
    conn = trackdb.connect()
    try:
        trackdb.upsert_snapshot(conn, f"snap_{run_id}", "hash", None, None, None)
        trackdb.create_run(
            conn, run_id, TARGET_SYMBOL, config.objective.horizons[0], f"snap_{run_id}",
            config.model_dump_json(), "cfghash", "sha", 42,
        )
        trackdb.finish_run(conn, run_id, status="done", n_trials=3)
    finally:
        conn.close()

    # Confirme qu'on exerce bien le repli (pas de ligne `job` pour ce run_id) --
    # sans quoi le test passerait même si `relaunch_run` ignorait le repli.
    assert run_manager.get_run_config(run_id) is None

    relaunch_resp = client.post(f"/runs/{run_id}/relaunch", follow_redirects=False)
    assert relaunch_resp.status_code == 303, relaunch_resp.text
    new_run_id = relaunch_resp.headers["location"].rsplit("/", 1)[-1]
    assert new_run_id != run_id

    new_config = run_manager.get_run_config(new_run_id)
    assert new_config.objective.target_symbol == TARGET_SYMBOL
    assert new_config.objective.horizons == config.objective.horizons
    assert new_config.name != config.name
    assert new_config.name.startswith(forms.slug_target(TARGET_SYMBOL))


def test_relaunch_404_on_unknown_run():
    client = TestClient(app)
    resp = client.post("/runs/does-not-exist/relaunch")
    assert resp.status_code == 404


# Must stay the LAST test of this module (pytest runs tests in file order):
# it checks what every previous test's teardown left behind.
def test_no_spawned_worker_outlives_its_test():
    """Tests that submit runs without waiting for them to finish
    (`test_second_run_queues_then_auto_starts`,
    `test_batch_submit_queues_one_job_per_target`, the job queued by
    `/relaunch`...) used to leave their detached worker running full
    pipelines after the test ended, competing for CPU with the next tests
    (measured locally: `test_relaunch_reuses_config_with_fresh_name` ~2x
    slower). Suspected -- not reproduced locally -- contributor to its
    240s timeout on the CI runner."""
    if not _SPAWNED_WORKERS:
        pytest.skip("no worker spawned in this session -- run the whole module")
    alive = [proc.pid for proc in _SPAWNED_WORKERS if proc.poll() is None]
    assert alive == [], f"{len(alive)} worker(s) still running after their test: {alive}"


class _StuckClient:
    """Un serveur dont le run ne quitte jamais « running »."""

    def get(self, url):
        return type("R", (), {"json": staticmethod(lambda: {"status": "running"})})()


@pytest.mark.parametrize(("busy", "outcome"), [(97.0, "xfail"), (20.0, "fail")])
def test_a_timeout_is_blamed_on_the_machine_only_when_it_was_measured_saturated(monkeypatch, busy, outcome):
    import psutil
    from _pytest.outcomes import XFailed

    monkeypatch.setattr(psutil, "cpu_percent", lambda interval=None: busy)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    expected = XFailed if outcome == "xfail" else AssertionError
    with pytest.raises(expected, match="processeurs occupés"):
        _wait_for_status(_StuckClient(), "r1", not_in={"running"}, deadline_s=0.05)


def test_the_slow_test_budget_follows_the_measured_speed_of_the_machine(monkeypatch):
    saved = list(_slowdown_cache)
    try:
        for measured, expected in ((0.10, 1.0), (0.34, 2.0), (5.0, MAX_SLOWDOWN)):
            _slowdown_cache.clear()
            monkeypatch.setattr(sys.modules[__name__], "_calibration_seconds", lambda m=measured: m)
            assert machine_slowdown() == pytest.approx(expected) and run_budget_s(240) == pytest.approx(240 * expected)
    finally:
        _slowdown_cache[:] = saved
