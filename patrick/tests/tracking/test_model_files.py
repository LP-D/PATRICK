"""Le fichier de modèle d'un run n'appartient qu'à lui (22/12/2026). CL__val (6 horizons) et ^EVZ h10 : un second run de la même
configuration avait écrit son modèle PAR-DESSUS celui du premier (même dossier, même nom), puis perdu le duel ; son élagage a supprimé le
fichier, donc le modèle du champion en titre."""
from __future__ import annotations

from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import pytest

from patrick.config.schema import RunConfig
from patrick.tracking import champions, usage
from patrick.tracking import db as trackdb
from patrick.tracking.export import _model_path, export_best_model


@pytest.fixture
def conn(tmp_path):
    c = trackdb.connect(str(tmp_path / "patrick.db"))
    trackdb.upsert_snapshot(c, "snap", "hash", None, None, None)
    yield c
    c.close()


def _export(out_dir: Path, run_id: str | None, algo: str = "XGBoost") -> str:
    rng = np.random.default_rng(0)
    idx = pd.bdate_range("2020-01-01", periods=260)
    pool = pd.DataFrame({"TGT": 100 + np.cumsum(rng.normal(0, 1, 260)), **{f"f{j}": rng.normal(0, 0.01, 260) for j in range(4)}}, index=idx)
    config = RunConfig.model_validate({"objective": {"target_symbol": "^TGT", "horizons": [5]},
                                       "selection": {"method": "shap", "n_features_grid": [2], "shap_sample": 50},
                                       "features": {"pool_prefilter": 4}})
    best = {"horizon": 5, "regime": "GLOBAL", "N": 2, "sampler": "none", "algo": algo}
    return export_best_model(pool, "TGT", [f"f{j}" for j in range(4)], config, best, str(out_dir), run_id=run_id)


def _trial(conn, run_id: str, path: str, algo: str = "XGBoost") -> int:
    trackdb.create_run(conn, run_id, target="^TGT", horizon=5, snapshot_id="snap", config_json="{}", config_hash="h", git_sha="s", seed=42)
    trial = trackdb.create_trial(conn, run_id, "GLOBAL", algo, "none", 2, "shap")
    trackdb.mark_best_trial(conn, trial, artifact_path=path)
    return trial


def _meta(path: str) -> Path:
    return Path(path[: -len(".joblib")] + "_meta.json")


def test_a_new_run_never_lends_its_model_to_a_champion_whose_file_is_lost(conn, tmp_path):
    """Le nom habituel est libre, mais c'est celui que cite un champion dont le fichier a disparu : le ré-entraîner lui aurait donné, sans rien
    dire, le modèle de son challenger."""
    lost = tmp_path / "TGT_1_best_model_h5.joblib"
    _trial(conn, "champion", str(lost))
    path = Path(_model_path(str(tmp_path), "TGT_1_best_model_h5", "TGT_1_h5_aaaaaaaa"))
    path.write_bytes(b"modele du challenger")
    assert path.name == "TGT_1_best_model_h5_aaaaaaaa.joblib" and usage.find_model(str(lost)) is None


def test_a_second_run_never_overwrites_the_model_of_the_first(conn, tmp_path):
    first = _export(tmp_path / "sortie", "TGT_1_h5_aaaaaaaa")
    content, meta = Path(first).read_bytes(), _meta(first).read_bytes()
    _trial(conn, "TGT_1_h5_aaaaaaaa", first)
    second = _export(tmp_path / "sortie", "TGT_1_h5_bbbbbbbb", algo="LightGBM")
    _trial(conn, "TGT_1_h5_bbbbbbbb", second, algo="LightGBM")
    assert second != first and Path(second).exists() and _meta(second).exists()
    assert (Path(first).read_bytes(), _meta(first).read_bytes()) == (content, meta)

    champions.prune_run(conn, "TGT_1_h5_bbbbbbbb")                  # le second perd son duel
    assert not Path(second).exists() and not _meta(second).exists()
    assert joblib.load(first)["feature_names"] and _meta(first).exists()


@pytest.mark.parametrize("written", [str, lambda p: str(p).replace("\\", "/")])
def test_pruning_never_removes_a_file_another_run_uses(conn, tmp_path, written):
    """Les runs d'avant la correction partagent encore des fichiers ; les séparateurs de leurs chemins sont mêlés sous Windows."""
    path = tmp_path / "commun_best_model_h5.joblib"
    path.write_bytes(b"modele")
    _meta(str(path)).write_text("{}", encoding="utf-8")
    trial = _trial(conn, "gagnant", str(path))
    champions.promote(conn, "^TGT", 5, "gagnant", trial, reason="won_duel")
    _trial(conn, "perdant", written(path))

    champions.prune_run(conn, "perdant")

    assert path.exists() and _meta(str(path)).exists()
