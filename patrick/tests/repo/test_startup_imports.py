"""Démarrage de l'application web sans bibliothèque de calcul lourde (A48 des 200 idées, 2026-12-09).

Mesure du 2026-12-09 : importer `patrick.webapp.app` prenait ~5,9 s, dont scipy, statsmodels, sklearn et yfinance chargés par des
modules lus seulement à la demande ; ~3,4 s une fois ces imports différés (`patrick/core/lazy.py`). Ce test garde l'acquis : il
importe l'application dans un processus neuf et vérifie qu'aucune de ces bibliothèques n'est chargée.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HEAVY = ("scipy", "statsmodels", "sklearn", "yfinance", "torch", "lightgbm", "catboost", "xgboost", "shap", "optuna", "arch")


def test_webapp_import_loads_no_heavy_library(tmp_path):
    code = ("import json, sys; import patrick.webapp.app; "
            f"print(json.dumps(sorted({{m.split('.')[0] for m in sys.modules}} & set({list(HEAVY)!r}))))")
    env = {**os.environ, "PATRICK_DB_PATH": str(tmp_path / "patrick.db"), "PATRICK_NO_AUTO_WORKER": "1",
           "PYTHONPATH": str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", "")}
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=180, check=True)
    loaded = json.loads(out.stdout.strip().splitlines()[-1])
    assert loaded == [], f"chargées au démarrage de l'application : {loaded} -- les importer à la demande (patrick/core/lazy.py)"


def test_lazy_module_loads_on_first_attribute_and_accepts_patches(monkeypatch):
    from patrick.core.lazy import is_loaded, lazy_module
    proxy = lazy_module("json")
    assert not is_loaded(proxy)
    assert proxy.dumps({"a": 1}) == '{"a": 1}' and is_loaded(proxy)
    monkeypatch.setattr(proxy, "dumps", lambda obj: "faux")
    assert proxy.dumps({}) == "faux"
    monkeypatch.undo()
    assert proxy.dumps([]) == "[]"
