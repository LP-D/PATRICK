"""« Calculer une fois » -- on-disk cache of costly feature pools, keyed by
(data vintage, fold).

- Vintage: the CONTENT hash of the raw frame the pool is built from -- a
  revised snapshot (FRED revision, Yahoo split adjustment) is another key,
  never a stale hit.
- Fold: the fit cut of the parametric models (`fit_end_idx`/`test_end_idx`,
  `None` = whole history for export/predict/explain); the base pool is
  fold-independent (causal rolling windows only).
- Plus the feature configuration, the target column, and
  `FEATURE_CODE_HASH` -- a hash of the feature source code, so that a fix to
  any feature function invalidates every cached pool without anyone having
  to remember to bump a version. Optional modules have their own hash, in the
  key of the runs that use them only (`option_code.py`).

Measured motivation: the base pool costs ~50-90 s on the real ^GSPC universe
and was recomputed by every run; every SHAP explanation, drift check and
live prediction rebuilt the FULL pool (parametric models included, ~33 s on
BTC-USD) even for a snapshot processed a minute earlier.

Layout: `<root>/<key[:2]>/<key>.parquet`, atomic writes (temp file +
`os.replace`), root = `PATRICK_FEATURE_CACHE_ROOT` or
`~/.patrick/feature_cache`. `PATRICK_FEATURE_CACHE=0` disables it.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tempfile
import time
from collections.abc import Callable, Iterator
from contextvars import ContextVar
from pathlib import Path

import pandas as pd

from patrick.core import paths
from patrick.features.option_code import BASE_KEY
from patrick.sync import feature_cache_share

_FEATURE_SOURCES = (
    "technical.py", "spike.py", "vol_models.py", "macro.py", "guida.py",
    "equity_fundamentals.py", "_utils.py", "interactions.py", "sanitize.py", "long_cycle.py",
)


def _feature_code_hash() -> str:
    here = Path(__file__).resolve().parent
    h = hashlib.sha256()
    for name in _FEATURE_SOURCES:
        path = here / name
        if path.exists():
            h.update(name.encode())
            h.update(path.read_bytes())
    return h.hexdigest()[:16]


FEATURE_CODE_HASH = _feature_code_hash()


def _root() -> Path:
    return paths.feature_cache_dir()


# Mesure (07/11/2026) : le cache pèse 143 Go pour 150 Go de plafond, mais la clé contient l'empreinte du cadre brut entier : dès qu'une barre s'ajoute, tout ce qui précède
# est inutilisable, et chaque cible a son propre cadre. Combien de lectures le cache sert-il vraiment ? Personne ne le savait ; `take_stats` le dit, par étape, et le worker
# l'écrit à la fin de chaque job.
_stats: dict[str, list[float]] = {}
_LATE_S = 86400.0                       # un pool relu après plus d'un jour sans lecture : ce qu'un plafond plus bas ferait perdre


def _count(stage: str, *, hit: bool, compute_s: float = 0.0, late: bool = False) -> None:
    entry = _stats.setdefault(stage, [0, 0, 0.0, 0])
    entry[0 if hit else 1] += 1
    entry[2] += compute_s
    entry[3] += late


def _unread_s(key: str) -> float:
    """Secondes depuis la dernière lecture du pool (`load` met la date du fichier à jour) ; 0 s'il n'est pas sur ce disque."""
    try:
        return time.time() - _path(key).stat().st_mtime
    except OSError:
        return 0.0


def take_stats() -> dict[str, dict]:
    """`{étape: {"hits", "misses", "compute_s", "late_hits"}}` depuis le dernier appel, puis remise à zéro (`compute_s` : secondes passées à
    calculer ce qui manquait ; `late_hits` : pools relus après plus d'un jour). Cumulé sur 30 jours par `pool_stats`."""
    out = {stage: {"hits": int(v[0]), "misses": int(v[1]), "compute_s": round(v[2], 1), "late_hits": int(v[3])} for stage, v in _stats.items()}
    _stats.clear()
    return out


def stats_line(stats: dict[str, dict]) -> str:
    """Une phrase pour le journal du worker ; vide s'il n'y a rien à dire."""
    parts = [f"{stage} : {v['hits']} lus / {v['misses']} calculés ({v['compute_s']:.0f} s)" for stage, v in sorted(stats.items())]
    return "pools de variables, " + " ; ".join(parts) if parts else ""


def enabled() -> bool:
    return os.environ.get("PATRICK_FEATURE_CACHE", "1") != "0"


_READ_ONLY: ContextVar[bool] = ContextVar("patrick_pool_cache_read_only", default=False)


@contextlib.contextmanager
def read_only() -> Iterator[None]:
    """Dans ce bloc, `cached` relit un pool déjà écrit mais n'en écrit aucun : pour un pool qui ne servira qu'une fois. La valeur rendue est la
    même, au bit près. Mesuré le 22/12/2026 : sur la passe du 20/12, 6 872 des 9 403 pools (30,8 Go, environ 19 min d'écriture) étaient ceux
    de barres rattrapées (`live/predict.py::_pool_as_of`), et aucun n'a été relu."""
    token = _READ_ONLY.set(True)
    try:
        yield
    finally:
        _READ_ONLY.reset(token)


def float32_enabled() -> bool:
    """Mode compact (désactivé par défaut) : les pools sont stockés en float32, environ deux fois plus petits. Pour que le résultat ne
    dépende jamais de l'état du cache, la valeur ARRONDIE en float32 est aussi celle que reçoit l'appelant au premier calcul ; les
    pools de ce mode ont leur propre clé. Activer : réglage `feature_cache_float32` ou `PATRICK_FEATURE_CACHE_FLOAT32=1`. Les résultats
    diffèrent alors de ceux du mode normal : les variables à la septième décimale, mais les prédictions bien plus (une valeur posée sur le seuil
    d'un arbre change de côté : 4,8 % des jours changent de sens, `docs/audits/cache-variables-2026-12-26.md`)."""
    env = os.environ.get("PATRICK_FEATURE_CACHE_FLOAT32")
    if env is not None:
        return env == "1"
    from patrick.core import settings
    return bool(settings.load().get("feature_cache_float32", False))


def _to_float32(df: pd.DataFrame) -> pd.DataFrame:
    cols = [c for c, t in df.dtypes.items() if t == "float64"]
    return df.astype({c: "float32" for c in cols}) if cols else df


def _to_float64(df: pd.DataFrame) -> pd.DataFrame:
    cols = [c for c, t in df.dtypes.items() if t == "float32"]
    return df.astype({c: "float64" for c in cols}) if cols else df


def frame_hash(df: pd.DataFrame) -> str:
    """Content hash of a raw frame (values + index + column names)."""
    h = hashlib.sha256(pd.util.hash_pandas_object(df, index=True).values.tobytes())
    h.update(json.dumps([str(c) for c in df.columns]).encode())
    return h.hexdigest()


def cache_key(stage: str, raw: pd.DataFrame, payload: dict) -> str:
    if stage != "base" and BASE_KEY in payload:         # code des variables sur option : elles n'entrent que dans le pool de base
        payload = {k: v for k, v in payload.items() if k != BASE_KEY}
    body = json.dumps({"stage": stage, "vintage": frame_hash(raw), "code": FEATURE_CODE_HASH,
                       **payload, **({"float32": True} if float32_enabled() else {})}, sort_keys=True, default=str)
    return hashlib.sha256(body.encode()).hexdigest()


def _path(key: str) -> Path:
    return _root() / key[:2] / f"{key}.parquet"


def load(key: str) -> pd.DataFrame | None:
    path = _path(key)
    fetched = False
    if not path.exists():
        if not feature_cache_share.fetch(key, path):    # défaut local : la réserve partagée (autre PC) peut l'avoir
            return None
        fetched = True
    try:
        frame = pd.read_parquet(path)
    except (OSError, ValueError):
        if fetched:                                     # fichier de la réserve coupé : écarté, le prochain calcul le republie
            feature_cache_share.discard(key, path)
        return None
    try:
        os.utime(path)                      # « utilisé récemment » : l'éviction (`cache_eviction`) retire d'abord les moins récemment lus
    except OSError:
        pass
    return frame


def save(key: str, df: pd.DataFrame, compute_s: float | None = None) -> None:
    path = _path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".", suffix=".parquet.tmp", dir=path.parent)
    os.close(fd)
    try:
        # zstd + byte_stream_split : sans perte (float64 conservés : une valeur relue est celle qui a été calculée, le déterminisme
        # ne change pas), nettement plus petit que snappy sur des colonnes de flottants. Les fichiers déjà écrits restent lisibles.
        df.to_parquet(tmp, compression="zstd", use_byte_stream_split=True)
        try:
            os.replace(tmp, path)
        except PermissionError:
            # Windows (WinError 5) : un autre processus écrit ou lit la même clé à cet instant (la passe du jour et le worker, 17/12/2026 :
            # la prédiction de DGE.L h15 a échoué pour cela). Même clé = même contenu : le fichier en place suffit, le nôtre est jeté.
            # Sans fichier en place, l'erreur est réelle.
            if not path.exists():
                raise
            with contextlib.suppress(OSError):
                os.remove(tmp)
            return
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    if compute_s is not None:
        # AM7 (25/11) : durée du calcul à côté du fichier ; l'éviction garde plus longtemps un pool cher à refaire (GARCH, Kalman)
        with contextlib.suppress(OSError):
            path.with_suffix(".cost").write_text(f"{compute_s:.3f}", encoding="ascii")
    feature_cache_share.publish(key, path)  # au mieux : le fichier neuf rejoint la réserve partagée (jamais d'exception)


def _as_served(hit: pd.DataFrame, raw: pd.DataFrame, compact: bool) -> pd.DataFrame:
    """Un pool relu tel que l'appelant le reçoit : float64 en mode compact, et l'index de `raw` lui-même (parquet perd ses métadonnées,
    `freq` par exemple : le pool est toujours construit sur l'index de `raw`, rendu tel quel quand il est identique)."""
    if compact:
        hit = _to_float64(hit)
    if len(hit) == len(raw) and hit.index.equals(raw.index):
        hit.index = raw.index
    return hit


def peek(stage: str, raw: pd.DataFrame, payload: dict) -> pd.DataFrame | None:
    """Le pool déjà en cache pour cette clé, relu comme par `cached`, ou None : jamais calculé, jamais compté dans `take_stats`. Sert à
    prêter les séries d'un pool déjà construit à un autre pool des mêmes données (`engine._donor_particles`)."""
    if not enabled():
        return None
    hit = load(cache_key(stage, raw, payload))
    return None if hit is None else _as_served(hit, raw, float32_enabled())


def cached(stage: str, raw: pd.DataFrame, payload: dict, compute: Callable[[], pd.DataFrame]) -> pd.DataFrame:
    """`compute()` once per key; later calls read the stored frame. Column
    names that parquet cannot store verbatim are never an issue here: every
    pool column is a string."""
    if not enabled():
        return compute()
    key = cache_key(stage, raw, payload)
    compact = float32_enabled()
    unread_s = _unread_s(key)
    hit = load(key)
    if hit is not None:
        hit = _as_served(hit, raw, compact)
        _count(stage, hit=True, late=unread_s > _LATE_S)
        return hit
    t0 = time.perf_counter()
    out = compute()
    elapsed = time.perf_counter() - t0
    _count(stage, hit=False, compute_s=elapsed)
    if compact:
        out = _to_float32(out)
    if not _READ_ONLY.get():
        save(key, out, compute_s=elapsed)
    return _to_float64(out) if compact else out     # compact : même valeur arrondie au premier calcul et aux lectures suivantes
