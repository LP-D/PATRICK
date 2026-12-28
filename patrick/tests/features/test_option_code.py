"""CO2 des 70 idées : un correctif dans une variable sur option ne ressert plus l'ancien pool, et aucun pool d'avant n'est perdu."""
from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pandas as pd
import pytest

from patrick import features
from patrick.config.schema import RunConfig
from patrick.features import kalman_variants, option_code, optional_families, pool_cache
from patrick.pipeline import engine
from patrick.pipeline.identity import _config_hash, _features_payload

FEATURES = Path(features.__file__).parent
STOCK, CRYPTO, INDEX = "MC.PA", "BTC-USD", "^GSPC"
OPTIONS = {
    "equity_context": (STOCK, {"features": {"enable_equity_context_features": True}}),
    "crypto_context": (CRYPTO, {"features": {"enable_crypto_context_features": True}}),
    "cross_market": (INDEX, {"features": {"enable_cross_market_features": True}}),
    "calendar": (INDEX, {"features": {"enable_calendar_features": True}}),
    "cross_section": (INDEX, {"features": {"enable_cross_sectional_features": True}}),
    "cot": (INDEX, {"features": {"enable_cot_features": True}}),
    "macro_surprise": (INDEX, {"features": {"enable_macro_surprise_features": True}}),
    "fracdiff": (INDEX, {"validation": {"method_version": 3}}),
    "text": (INDEX, {"features": {"enable_text_features": True}}),
}
# Modules du pool sans empreinte, et pourquoi. Un module qui calcule des valeurs n'a rien à faire ici.
WITHOUT_HASH = {
    "column_memo": "mémoire de passe, ne calcule rien", "pool_cache": "le cache lui-même", "option_code": "les empreintes",
    "parametric_parallel": "répartit le calcul de spike et vol_models", "lookback": "purge du CPCV, aucune colonne",
    "hurst_fast": "identique au bit près à spike.rolling_hurst, vérifié par son test",
    "kalman_fast": "identique au bit près à vol_models, vérifié par son test",
    "kalman_variants_fast": "identique au bit près à kalman_variants, vérifié par son test",
    "hmm_fast": "égal à vol_models à l'arrondi près (1e-9), vérifié par son test ; l'original varie lui-même d'un appel à l'autre",
    "particle_fast": "identique au bit près à spike.particle_filter_vol, vérifié par son test",
    "regime_detection": "chargé par hmm_fast, qui en remplace une fonction ; aucune colonne du pool",
}


@pytest.fixture(autouse=True)
def _news_store(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))


def _config(target=INDEX, **sections) -> RunConfig:
    return RunConfig.model_validate({"objective": {"target_symbol": target, "horizons": [5]}, **sections})


def _raw() -> pd.DataFrame:
    return pd.DataFrame({"A": [1.0, 2.0, 3.0]}, index=pd.bdate_range("2020-01-01", periods=3))


def _keys(config) -> tuple[str, str]:
    return tuple(pool_cache.cache_key(stage, _raw(), _features_payload(config)) for stage in ("base", "parametric"))


def _edit(monkeypatch, option):
    monkeypatch.setitem(option_code.CODE, option, "correctif")


def test_every_option_has_a_case():
    assert set(OPTIONS) == set(option_code.SOURCES)


@pytest.mark.parametrize("option", OPTIONS)
def test_a_code_change_renews_the_base_pool_of_the_runs_that_use_the_option_only(option, monkeypatch):
    target, sections = OPTIONS[option]
    user, other = _config(target, **sections), _config(target)
    before_user, before_other, identity = _keys(user), _keys(other), _config_hash(user)
    _edit(monkeypatch, option)
    after = _keys(user)
    assert after[0] != before_user[0]
    assert after[1] == before_user[1]                   # le pool paramétrique ne lit aucune de ces variables
    assert _keys(other) == before_other
    assert _config_hash(user) == identity               # ni l'identité du run ni sa reprise ne bougent


@pytest.mark.parametrize(("option", "target"), [("equity_context", INDEX), ("crypto_context", STOCK)])
def test_an_option_that_adds_nothing_to_this_target_does_not_renew_its_pool(option, target, monkeypatch):
    config = _config(target, **OPTIONS[option][1])
    before = _keys(config)
    _edit(monkeypatch, option)
    assert _keys(config) == before


def test_the_reference_code_adds_nothing_to_the_key(monkeypatch):
    """Le code d'avant l'empreinte garde la clé d'avant : aucun des pools déjà en cache n'est perdu."""
    monkeypatch.setattr(option_code, "CODE", dict(option_code.REFERENCE))
    for target, sections in OPTIONS.values():
        assert option_code.BASE_KEY not in _features_payload(_config(target, **sections))


def test_the_references_are_frozen():
    """`REFERENCE` désigne le code du 26/12/2026. La mettre à jour après un correctif ferait resservir les anciens pools : si ce test
    échoue, c'est elle qu'il faut rétablir. Un module neuf n'y entre pas."""
    assert option_code.REFERENCE == {
        "equity_context": "517d708cc73d1ec6", "crypto_context": "5ff4bd39a557c58d", "cross_market": "e67460fd54aa36a8",
        "calendar": "ffee1f4175cd3696", "cross_section": "cf8884054b969d57", "cot": "b195d2d58f4f629a",
        "macro_surprise": "3f1fc31c53d3952e", "fracdiff": "da897d05092a2def", "text": "4d9c3bd2b4f62584"}


def test_the_hash_ignores_line_endings_and_sees_the_code(tmp_path, monkeypatch):
    monkeypatch.setattr(option_code, "_PACKAGE", tmp_path)
    monkeypatch.setitem(option_code.SOURCES, "calendar", ("calendar.py",))
    seen = []
    for text in (b"a = 1\n", b"a = 1\r\n", b"a = 2\n"):
        (tmp_path / "calendar.py").write_bytes(text)
        seen.append(option_code.code_hash("calendar"))
    assert seen[0] == seen[1] != seen[2]


def test_a_fix_is_recomputed_instead_of_serving_the_old_pool(tmp_path, monkeypatch):
    """Le défaut, de bout en bout, sur le vrai constructeur du moteur."""
    monkeypatch.setenv("PATRICK_FEATURE_CACHE_ROOT", str(tmp_path / "cache"))
    monkeypatch.setattr(engine, "download_ohlc", lambda *a, **k: None)
    raw = pd.DataFrame({"IDX_GSPC": range(100, 160)}, index=pd.bdate_range("2020-01-01", periods=60), dtype=float)
    config = _config(features={"families": ["technical"], "enable_calendar_features": True})
    column = "IDX_GSPC_cal_dow"
    old = engine.build_base_feature_pool(raw, config, "IDX_GSPC")[column]
    build = engine.feat_calendar.build_calendar_features
    monkeypatch.setattr(engine.feat_calendar, "build_calendar_features", lambda *a: build(*a) + 1)
    _edit(monkeypatch, "calendar")
    assert (engine.build_base_feature_pool(raw, config, "IDX_GSPC")[column] == old + 1).all()


# -- aucun module n'entre dans le pool sans empreinte ----------------------------------------------------------------

def _imports(tree: ast.AST) -> set[str]:
    """Modules de `patrick.features` importés dans cet arbre, imports dans les fonctions compris."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "patrick.features":
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith("patrick.features."):
            found.add(node.module.split(".")[2])
        elif isinstance(node, ast.Import):
            found |= {a.name.split(".")[2] for a in node.names if a.name.startswith("patrick.features.")}
    return {m for m in found if (FEATURES / f"{m}.py").exists()}


def _pool_modules() -> set[str]:
    """Modules de `patrick.features` lus par les constructeurs de pools du moteur, puis par ces modules, de proche en proche."""
    todo, done_functions = set(), set()
    functions = [engine._build_base_feature_pool, engine._build_parametric_pool]
    while functions:
        function = functions.pop()
        done_functions.add(function)
        tree = ast.parse(inspect.getsource(function))
        todo |= _imports(tree)
        for name in {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}:
            value = getattr(engine, name, None)
            where = value.__name__ if inspect.ismodule(value) else getattr(value, "__module__", None) or ""
            if where.startswith("patrick.features."):
                todo.add(where.split(".")[2])
            elif inspect.isfunction(value) and where == engine.__name__ and value not in done_functions:
                functions.append(value)                 # une aide du moteur (`_stationary_raw`) : lue elle aussi
    todo |= _imports(ast.parse((FEATURES / "__init__.py").read_text(encoding="utf-8")))
    seen: set[str] = set()
    while todo:
        module = todo.pop()
        seen.add(module)
        todo |= _imports(ast.parse((FEATURES / f"{module}.py").read_text(encoding="utf-8"))) - seen
    return seen


def test_no_module_enters_the_pool_without_a_hash():
    hashed = {Path(f).stem for f in (*pool_cache._FEATURE_SOURCES, *optional_families._FILES)}
    hashed |= {Path(f).stem for files in option_code.SOURCES.values() for f in files if f.startswith("features/")}
    hashed |= {"vol_models_extra", Path(kalman_variants.__file__).stem}
    used = _pool_modules()
    assert {"equity_context", "fracdiff", "cot", "text_features", "spike", "market_state"} <= used       # la recherche voit bien les modules
    missing = used - hashed - set(WITHOUT_HASH)
    assert not missing, (f"{sorted(missing)} alimentent le pool mis en cache sans empreinte : les ajouter à `option_code.SOURCES` (variable "
                         "sur option) ou, si leurs valeurs entrent dans tous les pools, à `pool_cache._FEATURE_SOURCES`")
