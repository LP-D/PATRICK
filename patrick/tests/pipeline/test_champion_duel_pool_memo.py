"""Pool du champion reconstruit une seule fois par fin de run (`champion_duel._rebuilt_pool`).

Mesure du 18/12/2026 : 209 duels sur 211 reconstruisaient le pool de variables du champion. Les champions de plusieurs horizons d'une
même cible viennent souvent du même lancement : à chaque horizon, le même pool (mêmes données, mêmes réglages) était refait, avec sa
découverte d'interactions. La fin de run le garde désormais pour les horizons suivants. Rapide : l'évaluation du holdout et la
construction du pool sont remplacées par des doublures, la logique du duel et la base sont réelles."""
from __future__ import annotations

import inspect
import json
import re
from collections import OrderedDict
from types import SimpleNamespace

import pandas as pd
import pytest

from patrick.config.schema import RunConfig
from patrick.features import target as feat_target
from patrick.pipeline import champion_duel, engine
from patrick.tracking import champions
from patrick.tracking import db as trackdb

HORIZONS = (3, 5)
CHAMPION_FEATURES = {"families": ["technical", "long_cycle"]}       # ≠ réglages par défaut du challenger : pool reconstruit


def _config(name: str, **sections) -> RunConfig:
    raw = {"name": name, "objective": {"target_symbol": "^TEST", "horizons": list(HORIZONS), "regimes": ["GLOBAL"]}}
    raw.update(sections)
    return RunConfig.model_validate(raw)


def _run(conn, tmp_path, run_id: str, config: RunConfig, horizon: int, algo: str, started: str) -> int:
    trackdb.upsert_snapshot(conn, "snap1", "hash1", None, None, None)
    trackdb.create_run(conn, run_id, target="^TEST", horizon=horizon, snapshot_id="snap1",
                       config_json=config.model_dump_json(), config_hash="h", git_sha="sha", seed=42)
    with conn:
        conn.execute("UPDATE run SET status = 'done', started_at = datetime('now', ?) WHERE run_id = ?", (started, run_id))
    tid = trackdb.create_trial(conn, run_id, "GLOBAL", algo, "SMOTE", 4, "shap")
    path = str(tmp_path / f"{run_id}_best_model_h{horizon}.joblib")
    with open(path, "wb") as f:
        f.write(b"model")
    with open(path[: -len(".joblib")] + "_meta.json", "w") as f:
        json.dump({"feature_names": ["a", "b", "c", "d"], "best_params": {"max_depth": 3}, "N": 4,
                   "algo": algo, "sampler": "SMOTE", "regime": "GLOBAL"}, f)
    trackdb.mark_best_trial(conn, tid, artifact_path=path)
    return tid


@pytest.fixture
def env(conn, tmp_path, monkeypatch):
    """Un challenger (réglages de variables par défaut) sur les horizons 3 et 5 ; `champion(h, config)` inscrit le titulaire d'un horizon.
    `built` : un appel par pool de champion construit (réglages, coupures) ; `calls` : chaque évaluation du holdout."""
    calls, built, bases = [], [], []

    def fake_evaluate(conn_, snapshot_id, pool_builder, target_col, feature_pool, config, all_dates_full,
                      n_wf, best_cfg, seed, universe=None):
        calls.append({"algo": best_cfg["algo"], "horizon": best_cfg["horizon"], "pool_builder": pool_builder,
                      "feature_pool": feature_pool, "config": config})
        score = {"ChampAlgo": 0.60, "ChalAlgo": 0.55, "LogisticRegression": 0.52}[best_cfg["algo"]]
        return {"metrics": {"F1_dir": score, "AUC_dir": score, "Brier_up": 0.245, "MCC_4cls": 0.05}, "n_test": 300}

    class FakeBuilder:
        def __init__(self, raw, config, target_col, base_pool, fold_cuts, conn=None, snapshot_id=None, donor_config=None):
            built.append({"config": config, "fold_cuts": fold_cuts, "builder": self, "donor_config": donor_config})
            self.fold_cuts = fold_cuts

        def get(self, cut):
            return pd.DataFrame(columns=["IDX_TEST", "lc_1", "lc_2"])

    def fake_base(raw, config, target_col):
        bases.append(config)
        return pd.DataFrame()

    monkeypatch.setattr(engine, "_evaluate_holdout", fake_evaluate)
    monkeypatch.setattr(engine, "_FoldUniverse", lambda raw, target_col, config: "universe")
    monkeypatch.setattr(engine, "build_base_feature_pool", fake_base)
    monkeypatch.setattr(engine, "_FoldPoolBuilder", FakeBuilder)
    monkeypatch.setattr(engine, "persist_holdout", lambda *args, **kwargs: None)   # holdout factice : rien à enregistrer
    chal_config = _config("new")
    chal: dict[int, int] = {}

    def new_challenger():
        """(Ré)inscrit le run du challenger de chaque horizon : battu, il est élagué à la fin du duel."""
        chal.update({h: _run(conn, tmp_path, f"chal_h{h}", chal_config, h, "ChalAlgo", "-1 hours") for h in HORIZONS})

    new_challenger()
    dates = pd.bdate_range("2010-01-01", periods=1000)
    st = SimpleNamespace(conn=conn, config=chal_config, run_ids={h: f"chal_h{h}" for h in HORIZONS}, target_col="IDX_TEST",
                         snapshot_id="snap1", seed=42, raw=pd.DataFrame(index=dates),
                         pool_builder=SimpleNamespace(fold_cuts=[400, 500, 600, 700, 800, 900]),
                         feature_pool=["a", "b"], all_dates_full=dates, n_wf=900, universe=None,
                         is_walkforward=True, has_holdout=True)
    best = {h: {"horizon": h, "regime": "GLOBAL", "N": 4, "sampler": "SMOTE", "algo": "ChalAlgo", "best_params": "{}"}
            for h in HORIZONS}

    def champion(h: int, config: RunConfig, run_id: str | None = None) -> dict:
        run_id = run_id or f"champ_h{h}"
        tid = _run(conn, tmp_path, run_id, config, h, "ChampAlgo", "-2 days")
        return {"run_id": run_id, "trial_id": tid}

    def duel() -> dict:
        return champion_duel.duel_and_promote(st, best, chal)

    return SimpleNamespace(st=st, conn=conn, calls=calls, built=built, bases=bases, champion=champion, duel=duel,
                           new_challenger=new_challenger)


def _champion_calls(env) -> list[dict]:
    return [c for c in env.calls if c["algo"] == "ChampAlgo"]


def test_horizons_whose_champions_share_their_pool_settings_build_it_once(env):
    # Deux lancements distincts, mêmes réglages de variables et d'univers : seuls le nom et les modèles diffèrent.
    env.champion(3, _config("old_a", features=CHAMPION_FEATURES, models={"algos": ["XGBoost"]}))
    env.champion(5, _config("old_b", features=CHAMPION_FEATURES, models={"algos": ["LightGBM", "XGBoost"]}))

    decisions = env.duel()

    assert [d["decision"] for d in decisions.values()] == ["champion_wins", "champion_wins"]
    assert len(env.built) == 1 and len(env.bases) == 1
    # Le pool reconstruit reprend les séries que les pools du run ont déjà (`engine.build_parametric_pool`, `donor`).
    assert env.built[0]["donor_config"] is env.st.config
    first, second = _champion_calls(env)
    assert first["pool_builder"] is second["pool_builder"] is env.built[0]["builder"]
    assert first["feature_pool"] == second["feature_pool"] == ["lc_1", "lc_2"]
    # Chaque titulaire reste évalué avec SA configuration (modèles, nom), sur le pool partagé.
    assert first["config"].name == "old_a" and second["config"].name == "old_b"
    assert second["config"].models.algos == ["LightGBM", "XGBoost"]
    for row in champions.list_archive(env.conn):
        assert json.loads(row["duel_json"])["champion_pool"] == "rebuilt"


@pytest.mark.parametrize("other", [
    {"features": {"families": ["technical"]}},
    {"features": CHAMPION_FEATURES, "universe": {"yf_tickers": ["SPY"]}},
    {"features": CHAMPION_FEATURES, "universe": {"reduction_corr_threshold": 0.9}},
], ids=["features", "tickers", "reduction"])
def test_champions_with_other_pool_settings_each_get_their_own_pool(env, other):
    env.champion(3, _config("old_a", features=CHAMPION_FEATURES))
    env.champion(5, _config("old_b", **other))

    env.duel()

    assert len(env.built) == 2
    first, second = _champion_calls(env)
    assert first["pool_builder"] is not second["pool_builder"]


def test_a_champion_with_the_challengers_settings_still_reuses_the_runs_own_pool(env):
    env.champion(3, _config("old_a"))
    env.champion(5, _config("old_b", features=CHAMPION_FEATURES))

    env.duel()

    first, second = _champion_calls(env)
    assert first["pool_builder"] is env.st.pool_builder and first["feature_pool"] is env.st.feature_pool
    assert len(env.built) == 1 and second["pool_builder"] is env.built[0]["builder"]


def test_each_end_of_run_starts_with_an_empty_memory(env):
    """Une autre fin de run a d'autres données : rien n'est gardé d'un appel à l'autre."""
    env.champion(3, _config("old_a", features=CHAMPION_FEATURES))
    env.champion(5, _config("old_b", features=CHAMPION_FEATURES))
    env.duel()
    with env.conn:                                     # la même situation, rejouée : les titulaires de départ reviennent
        env.conn.execute("DELETE FROM champion")
    env.new_challenger()
    decisions = env.duel()

    assert [d["decision"] for d in decisions.values()] == ["champion_wins", "champion_wins"]
    assert len(env.built) == 2
    assert env.built[0]["builder"] is not env.built[1]["builder"]


def test_at_most_two_champion_pools_are_kept(env):
    configs = {k: _config(f"old_{k}", features={"families": fam}) for k, fam in
               (("a", ["technical"]), ("b", ["technical", "long_cycle"]), ("c", ["technical", "macro"]))}
    champs = {k: env.champion(3, cfg, run_id=f"champ_{k}") for k, cfg in configs.items()}
    pools: OrderedDict = OrderedDict()

    def setup(k: str):
        champion_duel._champion_setup(env.st, champs[k], 3, pools=pools)
        assert len(pools) <= champion_duel.POOL_MEMO_SIZE == 2

    for k in ("a", "b", "a"):
        setup(k)
    assert len(env.built) == 2                          # « a » relu
    for k in ("c", "b", "a"):
        setup(k)
    # « c » évince le moins récemment servi (« b ») ; « b » revient donc construit et évince « a », qui l'est à son tour.
    assert [entry["config"].name for entry in env.built] == ["old_a", "old_b", "old_c", "old_b", "old_a"]


def test_without_a_memory_every_champion_pool_is_rebuilt(env):
    champ = env.champion(3, _config("old_a", features=CHAMPION_FEATURES))
    champion_duel._champion_setup(env.st, champ, 3)
    champion_duel._champion_setup(env.st, champ, 3)
    assert len(env.built) == 2


def test_the_pool_key_ignores_only_the_sections_the_pool_never_reads():
    base = _config("x", features=CHAMPION_FEATURES)
    same = base.model_copy(update={"name": "y", "models": base.models.model_copy(update={"algos": ["XGBoost"]}),
                                   "selection": base.selection.model_copy(update={"n_features_grid": [3]}),
                                   "tuning": base.tuning.model_copy(update={"enabled": not base.tuning.enabled})})
    assert champion_duel._pool_key(same) == champion_duel._pool_key(base)
    for section, update in (("features", {"families": ["technical"]}), ("universe", {"yf_tickers": ["SPY"]}),
                            ("objective", {"flat_thr": 0.02}), ("validation", {"holdout_months": 7}),
                            ("data_quality", {"ingest_version": 99})):
        other = base.model_copy(update={section: getattr(base, section).model_copy(update=update)})
        assert champion_duel._pool_key(other) != champion_duel._pool_key(base), section
    assert champion_duel.POOL_FREE_SECTIONS <= set(RunConfig.model_fields)


_POOL_CODE = (engine.build_base_feature_pool, engine._build_base_feature_pool, engine.build_parametric_pool,
              engine._build_parametric_pool, engine._donor_particles, engine._parametric_column_names,
              engine._FoldPoolBuilder, engine._discover_interaction_formulas,
              engine._discover_formulas_on_rows, engine._FoldUniverse, engine._features_payload, feat_target.spec_for)


@pytest.mark.parametrize("code", _POOL_CODE, ids=lambda c: c.__name__)
def test_the_pool_building_code_never_reads_a_section_left_out_of_the_key(code):
    """Garde-fou : si la construction d'un pool se met à lire une de ces sections, deux champions qui ne diffèrent que par elle ne
    peuvent plus partager leur pool : la sortir de `POOL_FREE_SECTIONS`."""
    source = inspect.getsource(inspect.unwrap(code))
    sections = "|".join(sorted(champion_duel.POOL_FREE_SECTIONS))
    # `config.models`, `self.config.selection`, `duel_config.tuning`, `cfg.sampler`... et `getattr(config, "name")`.
    assert not re.search(rf"\b\w*(?:config|cfg)\.({sections})\b", source), code.__name__
    assert not re.search(rf"getattr\(\s*\w*(?:config|cfg)\s*,\s*[\"']({sections})[\"']", source), code.__name__


def test_the_tripwire_catches_a_read_of_a_section_left_out_of_the_key():
    sections = "|".join(sorted(champion_duel.POOL_FREE_SECTIONS))
    for line in ("k = duel_config.models.algos", "self.config.selection.method", "cfg.tuning"):
        assert re.search(rf"\b\w*(?:config|cfg)\.({sections})\b", line), line
    assert not re.search(rf"\b\w*(?:config|cfg)\.({sections})\b", "config.features.families")
