"""Relevé de l'historique d'un essai : tout ce que les vues comptent dans ses lignes de test et de holdout, en un seul passage.

Ces lignes ne changent plus une fois le run terminé, mais la page Signaux (mesures de direction, fiabilité des probabilités), l'accueil et le
sélecteur des fonds les relisaient chacun à chaque actualisation : une vingtaine de millions de lignes, trois à quatre fois (22/12/2026 : 142 s,
130 s et 182 s). SQLite fait ici tous les comptages d'un coup, et le relevé d'un run terminé est gardé par le processus.

Deux choses changent encore l'historique d'un run terminé : l'archivage et l'élagage le retirent, toujours pour l'essai entier ; et le duel des
champions écrit le holdout des horizons autres que le meilleur APRÈS avoir marqué le run terminé (`engine.persist_holdout`). Le holdout suit le
test : la date de la dernière ligne, relue à chaque appel par la clé primaire, suffit à voir les deux."""
from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterable
from dataclasses import dataclass

from patrick.system import interprocess_lock

_CHUNK = 500
SHARED_FROM = 150          # en dessous, relire coûte moins que d'attendre une autre vue
SPLITS = ("test", "holdout")


@dataclass(frozen=True, slots=True)
class History:
    """Un segment sans ligne est absent de `signals` et de `directions`."""
    signals: dict[str, tuple[int, int]]                       # {segment: (lignes avec une confiance, dont celles qui portent une P(hausse))}
    directions: dict[str, tuple[int, int, int, int]]          # {segment: (issues connues, hausses, hausses prédites, hausses bien prédites)}
    brier: tuple[float, float, int] | None                    # holdout : (score de Brier de P(hausse), taux de hausse, lignes)
    last_ts: str                                              # date de la dernière ligne de test ou de holdout


def _columns() -> str:
    up, called_up = "y_true >= 1.5", "y_pred >= 1.5"          # classe arrondie à 2 ou 3 : hausse faible ou forte
    out = []
    for split in SPLITS:
        signal, judged = f"split = '{split}' AND y_proba IS NOT NULL", f"split = '{split}' AND y_true IS NOT NULL"
        out += [signal, f"{signal} AND p_up IS NOT NULL", judged, f"{judged} AND {up}", f"{judged} AND {called_up}", f"{judged} AND {up} AND {called_up}"]
    scored = "CASE WHEN split = 'holdout' AND p_up IS NOT NULL AND y_true IS NOT NULL THEN"
    return ", ".join([f"TOTAL({c})" for c in out] + [f"AVG({scored} (p_up - (y_true >= 2)) * (p_up - (y_true >= 2)) END)",
                                                     f"AVG({scored} y_true >= 2 END)", f"COUNT({scored} 1 END)", "MAX(ts)"])


# INDEXED BY (le nom que SQLite donne à l'index de la clé primaire) : sans lui, le planificateur part de `split` et parcourt presque toute la table
_SQL = (f"SELECT trial_id, {_columns()} FROM prediction INDEXED BY sqlite_autoindex_prediction_1 "
        "WHERE trial_id IN ({marks}) AND split IN ('test', 'holdout') GROUP BY trial_id")
_MEMO: dict[tuple[str, int], History] = {}
_LOCK = threading.Lock()          # deux vues calculées ensemble : la seconde attend le relevé de la première au lieu de relire les mêmes lignes


def _read(conn: sqlite3.Connection, trial_ids: list[int]) -> dict[int, History]:
    out = {}
    for trial_id, *values in conn.execute(_SQL.format(marks=",".join("?" for _ in trial_ids)), trial_ids):
        signals, directions = {}, {}
        for i, split in enumerate(SPLITS):
            n, with_p, *judged = (int(v) for v in values[6 * i:6 * i + 6])
            if n:
                signals[split] = (n, with_p)
            if judged[0]:
                directions[split] = tuple(judged)
        out[trial_id] = History(signals, directions, tuple(values[12:15]) if values[14] else None, values[15])
    return out


def _unchanged(conn: sqlite3.Connection, db: str | None, trial_ids: list[int]) -> set[int]:
    """Les essais dont la dernière ligne de test ou de holdout est encore celle du relevé gardé."""
    return {t for t, last in conn.execute(
        "SELECT trial_id, (SELECT p.ts FROM prediction p INDEXED BY sqlite_autoindex_prediction_1 WHERE p.trial_id = trial.trial_id "
        "AND p.split IN ('test', 'holdout') ORDER BY p.ts DESC LIMIT 1) "
        f"FROM trial WHERE trial_id IN ({','.join('?' for _ in trial_ids)})", trial_ids) if last == _MEMO[(db, t)].last_ts}


def _chunk_history(conn: sqlite3.Connection, db: str | None, chunk: list[int]) -> dict[int, History]:
    known = [t for t in chunk if (db, t) in _MEMO]
    there = _unchanged(conn, db, known) if known else set()
    out = {t: _MEMO[(db, t)] for t in there}
    missing = [t for t in chunk if t not in there]
    if missing:
        found = _read(conn, missing)
        out.update(found)
        if db is not None:
            done = conn.execute("SELECT trial.trial_id FROM trial JOIN run ON run.run_id = trial.run_id WHERE run.status = 'done' "
                                f"AND trial.trial_id IN ({','.join('?' for _ in missing)})", missing)
            _MEMO.update({(db, t): found[t] for (t,) in done if t in found})
    return {t: out[t] for t in chunk if t in out}


def read(conn: sqlite3.Connection, trial_ids: Iterable[int]) -> dict[int, History]:
    """`{essai: relevé}`, dans l'ordre des essais ; un essai sans ligne de test ni de holdout est absent. Une courte liste (fiche d'un actif)
    n'attend jamais le verrou : une vue en cours de calcul peut le tenir une vingtaine de secondes."""
    db = interprocess_lock.sqlite_file(conn)          # None : base en mémoire (tests), jamais gardée
    ids = sorted({int(t) for t in trial_ids if t is not None})
    if len(ids) < SHARED_FROM:
        return _chunk_history(conn, db, ids) if ids else {}
    out: dict[int, History] = {}
    for start in range(0, len(ids), _CHUNK):
        with _LOCK:
            out.update(_chunk_history(conn, db, ids[start:start + _CHUNK]))
    return out
