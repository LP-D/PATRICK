"""Score d'extrapolation I24 (`live/extrapolation.py`) : mêmes octets, même score au bit près, quels que soient le processus, le nombre de
fils BLAS (OpenBLAS, 6 fils sur le PC de Léon) et la disposition mémoire de la matrice d'entraînement.

Contexte (20/12/2026) : deux passes de prédictions sur des données « figées » donnaient 0,5561 puis 0,5563 pour RI.PA (essai 129900). La
cause était en amont : l'OHLC ajusté de Yahoo (`download_ohlc`, hors des données figées du banc) varie de quelques ulps float32 d'un
téléchargement à l'autre (~1e-6 relatif), ce qui déplace `gk_10d`/`yz_10d` et le rang du jour d'une ou deux lignes sur 6 968. Ce test
garde la moitié du constat qui relève du code : à entrée identique, le score ne bouge pas."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
from threadpoolctl import threadpool_limits

from patrick.live import extrapolation

_CHILD = """
import json, sys
import numpy as np
from threadpoolctl import threadpool_limits
from patrick.live import extrapolation

X, P = np.load(sys.argv[1]), np.load(sys.argv[2])


def scores():
    fn = extrapolation.domain_score_fn(X)
    return [float(fn(p)).hex() for p in P]


default = scores()
with threadpool_limits(1):
    one = scores()
print(json.dumps({"file": extrapolation.__file__, "default": default, "one_thread": one}))
"""


def _matrix() -> np.ndarray:
    """3 000 lignes x 30 variables corrélées (précision non diagonale, produits matriciels assez gros pour qu'OpenBLAS se répartisse sur
    plusieurs fils), quelques lignes incomplètes que le score écarte."""
    rng = np.random.default_rng(20261220)
    X = rng.normal(size=(3000, 30)) @ rng.normal(size=(30, 30))
    X[::97, 3] = np.nan
    return X


def _probes(X: np.ndarray) -> np.ndarray:
    """Des lignes d'entraînement elles-mêmes (distance égale à l'une des distances triées : le moindre écart de bit change le rang) et
    deux points hors des lignes."""
    finite = X[np.isfinite(X).all(axis=1)]
    return np.vstack([finite[::37], np.zeros((1, X.shape[1])), 1.5 * finite[5:6]])


def _scores(X: np.ndarray, probes: np.ndarray) -> list[str]:
    fn = extrapolation.domain_score_fn(X)
    assert fn is not None
    return [float(fn(p)).hex() for p in probes]


def _misaligned(X: np.ndarray) -> np.ndarray:
    buf = np.empty(X.size + 1)[1:].reshape(X.shape)          # adresse décalée de 8 octets
    buf[...] = X
    return buf


def test_same_bytes_give_the_same_score_whatever_the_memory_layout():
    X, probes = _matrix(), _probes(_matrix())
    reference = _scores(X, probes)
    assert len(set(reference)) > 10                           # des rangs variés : le test n'est pas trivial
    for variant in (np.asfortranarray(X), np.repeat(X, 2, axis=1)[:, ::2], _misaligned(X)):
        assert _scores(variant, probes) == reference


def test_same_bytes_give_the_same_score_in_another_process_and_with_one_blas_thread(tmp_path):
    X, probes = _matrix(), _probes(_matrix())
    np.save(tmp_path / "X.npy", X)
    np.save(tmp_path / "P.npy", probes)
    reference = _scores(X, probes)
    with threadpool_limits(1):
        assert _scores(X, probes) == reference
    code_root = str(Path(extrapolation.__file__).resolve().parents[2])  # le paquet testé, pas une autre installation
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(p for p in (code_root, os.environ.get("PYTHONPATH")) if p)}
    out = subprocess.run([sys.executable, "-c", _CHILD, str(tmp_path / "X.npy"), str(tmp_path / "P.npy")], capture_output=True,
                         text=True, env=env, timeout=120, check=True)
    child = json.loads(out.stdout.strip().splitlines()[-1])
    assert Path(child["file"]).resolve() == Path(extrapolation.__file__).resolve()
    assert child["default"] == reference
    assert child["one_thread"] == reference
