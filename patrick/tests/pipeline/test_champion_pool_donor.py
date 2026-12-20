"""Pool paramétrique du champion pendant un duel de fin de run : le filtre particulaire de chaque série est repris du pool du challenger
(mêmes données, même coupe) au lieu d'être refait (`engine.build_parametric_pool`, `donor`).

Mesure du 20/12/2026 (banc RELIANCE.NS, calcul séquentiel) : la première construction du pool d'un champion passait 104 s dans le filtre
particulaire, identique à celui du challenger. EGARCH était déjà partagé par le cache SQLite des modèles de vol ; l'ancien `kalman` d'un
champion (face au `kalman_mm` du challenger) reste à calculer. Chaque test compare au bit près au calcul complet, sans tolérance."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.config import defaults as D
from patrick.config.schema import RunConfig
from patrick.features import column_memo, parametric_parallel, pool_cache, vol_models
from patrick.pipeline import engine
from patrick.tracking import db as trackdb

MACRO_ONLY = min(D.MACRO_ONLY_COLUMNS)
SERIES = ["TGT", "AAA", "BBB"]                                     # séries ajustées ; la macro seule n'a pas de pool paramétrique
CUT, TEST_END = 260, 330


def _raw(n=400, seed=7, bump: float = 0.0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2016-01-01", periods=n)
    raw = pd.DataFrame({name: 100 * np.exp(np.cumsum(rng.normal(0, 0.012, n))) for name in SERIES}, index=idx)
    raw.iloc[::29, 1] = np.nan                                     # des trous : traités tels quels des deux côtés
    raw.iloc[-1, 2] += bump
    raw[MACRO_ONLY] = np.linspace(1.0, 2.0, n)
    return raw


def _config(models: list[str], families=("technical", "spike", "vol_models")) -> RunConfig:
    return RunConfig.model_validate({"name": "donor", "objective": {"target_symbol": "^TGT", "horizons": [1]},
                                     "features": {"families": list(families), "vol_models": models}})


CHALLENGER = _config(["egarch", "kalman_mm", "heston_proxy"])     # run neuf
CHAMPION = _config(["egarch", "kalman", "heston_proxy"])          # ancien run : seul le filtre de Kalman diffère


def _fresh(raw: pd.DataFrame, config: RunConfig, cut: int = CUT, test_end: int | None = TEST_END) -> pd.DataFrame:
    """Le calcul complet, sans cache disque ni SQLite."""
    return engine._build_parametric_pool(raw, config, cut, test_end, None, None)


def _hex(df: pd.DataFrame) -> list[list[str]]:
    return [[float(v).hex() for v in df[c].to_numpy()] for c in df.columns]


def _assert_bit_identical(got: pd.DataFrame, want: pd.DataFrame) -> None:
    assert list(got.columns) == list(want.columns)
    assert list(got.dtypes) == list(want.dtypes)
    assert got.index.equals(want.index) and got.index.freq == want.index.freq
    pd.testing.assert_frame_equal(got, want, check_exact=True)
    assert _hex(got) == _hex(want)


@pytest.fixture
def counts(monkeypatch):
    """Appels réels (dans ce processus) du filtre particulaire, de l'ancien Kalman et d'EGARCH."""
    calls = {"particle": 0, "kalman": 0, "egarch": 0}
    real_particle = engine.spike.build_spike_features_parametric

    def particle(*a, **k):
        calls["particle"] += 1
        return real_particle(*a, **k)

    monkeypatch.setattr(engine.spike, "build_spike_features_parametric", particle)
    for name, func in (("kalman", "kalman_filtered_level"), ("egarch", "egarch_conditional_vol")):
        real = getattr(vol_models, func)

        def wrapped(*a, _real=real, _name=name, **k):
            calls[_name] += 1
            return _real(*a, **k)

        monkeypatch.setattr(vol_models, func, wrapped)       # les lambdas du registre relisent le nom à l'appel
    return calls


def _reset(calls: dict) -> None:
    for k in calls:
        calls[k] = 0


def test_the_champion_takes_the_particle_filter_of_the_challenger_bit_for_bit(conn, counts):
    raw = _raw()
    engine.build_parametric_pool(raw, CHALLENGER, CUT, TEST_END, conn=conn, snapshot_id="snap")   # pool du run, en cache
    _reset(counts)

    shared = engine.build_parametric_pool(raw, CHAMPION, CUT, TEST_END, conn=conn, snapshot_id="snap", donor=CHALLENGER)

    assert counts == {"particle": 0, "kalman": len(SERIES), "egarch": 0}   # EGARCH : cache SQLite ; filtre : pool du run
    want = _fresh(raw, CHAMPION)
    _assert_bit_identical(shared, want)
    assert [c for c in shared.columns if c.endswith("_particle_vol")] == [f"{s}_particle_vol" for s in SERIES]
    # Le pool obtenu est mis en cache sous SA clé, comme un calcul complet : relu tel quel ensuite.
    _reset(counts)
    _assert_bit_identical(engine.build_parametric_pool(raw, CHAMPION, CUT, TEST_END, conn=conn, snapshot_id="snap"), want)
    assert counts == {"particle": 0, "kalman": 0, "egarch": 0}


@pytest.mark.slow
def test_sharing_through_worker_processes_is_bit_identical_too(conn, monkeypatch):
    raw = _raw()
    monkeypatch.setenv(parametric_parallel.ENV_JOBS, "2")
    engine.build_parametric_pool(raw, CHALLENGER, CUT, TEST_END, conn=conn, snapshot_id="snap")
    shared = engine.build_parametric_pool(raw, CHAMPION, CUT, TEST_END, conn=conn, snapshot_id="snap", donor=CHALLENGER)
    monkeypatch.setenv(parametric_parallel.ENV_JOBS, "1")
    _assert_bit_identical(shared, _fresh(raw, CHAMPION))


@pytest.mark.slow
def test_a_donor_built_by_worker_processes_lends_the_same_series(conn, monkeypatch, counts):
    """Le pool du challenger a pu être calculé par des workers et celui du champion dans le processus, ou l'inverse : même résultat."""
    raw = _raw()
    monkeypatch.setenv(parametric_parallel.ENV_JOBS, "2")
    engine.build_parametric_pool(raw, CHALLENGER, CUT, TEST_END, conn=conn, snapshot_id="snap")
    monkeypatch.setenv(parametric_parallel.ENV_JOBS, "1")
    _reset(counts)
    shared = engine.build_parametric_pool(raw, CHAMPION, CUT, TEST_END, conn=conn, snapshot_id="snap", donor=CHALLENGER)
    assert counts["particle"] == 0
    _assert_bit_identical(shared, _fresh(raw, CHAMPION))


def test_without_the_vol_models_family_the_pool_is_only_the_shared_filter(counts):
    raw = _raw()
    champion = _config(["kalman"], families=("technical", "spike"))
    engine.build_parametric_pool(raw, CHALLENGER, CUT, TEST_END)
    _reset(counts)
    shared = engine.build_parametric_pool(raw, champion, CUT, TEST_END, donor=CHALLENGER)
    assert counts["particle"] == 0 and list(shared.columns) == [f"{s}_particle_vol" for s in SERIES]
    _assert_bit_identical(shared, _fresh(raw, champion))


def _tampered_donor(raw: pd.DataFrame) -> None:
    """Un pool du challenger en cache dont la forme n'est pas celle attendue (une colonne de plus)."""
    pool = _fresh(raw, CHALLENGER)
    pool["extra"] = 0.0
    payload = {**engine._features_payload(CHALLENGER), "fit_end_idx": CUT, "test_end_idx": TEST_END}
    pool_cache.save(pool_cache.cache_key("parametric", raw, payload), pool)


@pytest.mark.parametrize("case", ["donor_without_spike", "champion_without_spike", "other_cut", "other_data", "cache_off",
                                  "no_donor_pool", "unexpected_shape", "prediction_memo"])
def test_nothing_is_shared_unless_the_same_series_are_in_cache(case, counts, monkeypatch):
    raw, champion, donor, cut, test_end = _raw(), CHAMPION, CHALLENGER, CUT, TEST_END
    if case == "donor_without_spike":
        donor = _config(["egarch", "kalman_mm"], families=("technical", "vol_models"))
    if case == "champion_without_spike":
        champion = _config(["egarch", "kalman"], families=("technical", "vol_models"))
    if case == "cache_off":
        monkeypatch.setenv("PATRICK_FEATURE_CACHE", "0")
    if case == "unexpected_shape":
        _tampered_donor(raw)
    elif case != "no_donor_pool":
        engine.build_parametric_pool(_raw(bump=1e-9) if case == "other_data" else raw, donor,
                                     CUT + 20 if case == "other_cut" else CUT, TEST_END)
    _reset(counts)

    if case == "prediction_memo":                       # passe de prédictions : la mémoire par série décide, comme avant
        with column_memo.activate():
            got = engine.build_parametric_pool(raw, champion, cut, test_end, donor=donor)
    else:
        got = engine.build_parametric_pool(raw, champion, cut, test_end, donor=donor)

    assert counts["particle"] == (0 if case == "champion_without_spike" else len(SERIES))
    _assert_bit_identical(got, _fresh(raw, champion))


def test_the_fold_pool_builder_of_a_champion_merges_the_same_pools(monkeypatch):
    """Le pool complet d'une coupe (base + paramétrique) que reçoit le duel est le même, donneur ou pas, à chaque coupe."""
    monkeypatch.setattr(engine, "download_ohlc", lambda *a, **k: None)
    raw = _raw()
    cuts = [200, CUT, 360]
    base = engine.build_base_feature_pool(raw, CHAMPION, "TGT")
    run_builder = engine._FoldPoolBuilder(raw, CHALLENGER, "TGT", engine.build_base_feature_pool(raw, CHALLENGER, "TGT"), cuts)
    for cut in cuts:
        run_builder.get(cut)
    shared = engine._FoldPoolBuilder(raw, CHAMPION, "TGT", base, cuts, donor_config=CHALLENGER)
    with monkeypatch.context() as m:
        m.setenv("PATRICK_FEATURE_CACHE", "0")
        fresh = engine._FoldPoolBuilder(raw, CHAMPION, "TGT", base, cuts)
        fresh_pools = {cut: fresh.get(cut) for cut in cuts}
    for cut in cuts:
        _assert_bit_identical(shared.get(cut), fresh_pools[cut])


def test_peek_reads_without_computing_or_counting(monkeypatch):
    raw = _raw()
    payload = {"x": 1}
    assert pool_cache.peek("parametric", raw, payload) is None
    pool_cache.take_stats()
    stored = pool_cache.cached("parametric", raw, payload, lambda: _fresh(raw, CHALLENGER))
    pool_cache.take_stats()
    got = pool_cache.peek("parametric", raw, payload)
    assert got.index is raw.index
    _assert_bit_identical(got, stored)
    assert pool_cache.take_stats() == {}
    monkeypatch.setenv("PATRICK_FEATURE_CACHE", "0")
    assert pool_cache.peek("parametric", raw, payload) is None


def test_the_expected_names_follow_the_real_build():
    raw = _raw()
    columns = [c for c in raw.columns if c not in D.MACRO_ONLY_COLUMNS]
    for config in (CHALLENGER, CHAMPION, _config(["gjr", "egarch"], families=("spike", "vol_models"))):
        names = engine._parametric_column_names(columns, config.features.families, config.features.vol_models)
        assert names == list(_fresh(raw, config).columns)
    assert engine._parametric_column_names(["A"], ["vol_models"], ["unknown_model"]) == []      # non paramétrique : ignoré
    vol_models._PARAMETRIC_MODELS["no_name"] = vol_models._PARAMETRIC_MODELS["kalman"]
    try:
        assert engine._parametric_column_names(["A"], ["vol_models"], ["no_name"]) is None
    finally:
        del vol_models._PARAMETRIC_MODELS["no_name"]


def test_the_vol_model_cache_is_written_as_before(tmp_path):
    """Les modèles propres au champion passent toujours par le cache SQLite : mêmes lignes qu'un calcul complet avec la même connexion."""
    raw = _raw()

    def rows(conn):
        return conn.execute("SELECT ticker, model, fit_end_idx, test_end_idx, data_hash, result_json FROM vol_model_cache "
                            "ORDER BY ticker, model").fetchall()

    shared_conn = trackdb.connect(str(tmp_path / "shared.db"))
    engine.build_parametric_pool(raw, CHALLENGER, CUT, TEST_END, conn=shared_conn, snapshot_id="snap")
    engine.build_parametric_pool(raw, CHAMPION, CUT, TEST_END, conn=shared_conn, snapshot_id="snap", donor=CHALLENGER)
    full_conn = trackdb.connect(str(tmp_path / "full.db"))
    engine._build_parametric_pool(raw, CHALLENGER, CUT, TEST_END, full_conn, "snap")
    engine._build_parametric_pool(raw, CHAMPION, CUT, TEST_END, full_conn, "snap")
    assert rows(shared_conn) == rows(full_conn) and len(rows(full_conn)) == 3 * len(SERIES)
