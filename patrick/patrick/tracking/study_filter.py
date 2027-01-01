"""Runs qu'une étude peut lire : le filtre d'alignement commun aux scripts et modules de recherche (27/12/2026).

Une fuite de dates ne se voit pas toujours au score : les champions DGS2 et DGS30 à 1 jour ont une AUC de 0,55 et 0,65 sur leurs plis, et
0,80 et 0,89 sur le holdout (`docs/research/fuite-taux-eurusd-2026-12-27.md`). Un seuil d'AUC les laisse passer ; ici, chaque run est classé
d'après ses entrées, sans regarder ses scores :

- `suspect` : motif de `suspicion.alignment_reason` (cible FRED, change sous la règle 1, Asie d'avant l'alignement 2), ou colonne hors univers
  qui recouvre le label (`alignment.undeclared_leaks`) ;
- `unknown` : rien ne permet de conclure (run absent ou configuration illisible, run d'avant toute garde, table d'entraînement absente) ;
- `kept` : les autres.

Une étude ne mesure que `kept` et affiche `describe()`. Lecture seule : aucune écriture en base ni dans le magasin.
"""
from __future__ import annotations

import json
import sqlite3
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from patrick.config.schema import ObjectiveConfig, UniverseConfig
from patrick.data import alignment
from patrick.data.store import DataStore, snapshot_rel
from patrick.tracking.db import alignment_reasons

UNREADABLE = "run absent ou configuration illisible"
NO_GUARD = "entraîné avant toute garde d'alignement (version 0)"
NO_TABLE = "table d'entraînement absente ou illisible"
UNDECLARED = "colonne hors univers qui recouvre le label"


@dataclass(frozen=True)
class StudyRuns:
    kept: set[str] = field(default_factory=set)
    suspect: dict[str, str] = field(default_factory=dict)       # run -> motif
    unknown: dict[str, str] = field(default_factory=dict)       # run -> ce qui manque

    def describe(self) -> list[str]:
        """Lignes à afficher par l'étude : effectifs, puis motifs du plus fréquent au plus rare."""
        total = len(self.kept) + len(self.suspect) + len(self.unknown)
        head = (f"Filtre d'alignement : {len(self.kept)} run(s) gardé(s) sur {total}, {len(self.suspect)} suspect(s) écarté(s), "
                f"{len(self.unknown)} de statut inconnu écarté(s) à part")
        lines = [head]
        for label, group in (("suspect", self.suspect), ("inconnu", self.unknown)):
            lines += [f"  - {label}, {n} run(s) : {reason}" for reason, n in Counter(group.values()).most_common()]
        return lines


def _table_columns(path: Path) -> list[str]:
    """Colonnes de données de la table (sans l'index), lues dans l'en-tête du fichier seulement."""
    schema = pq.read_schema(path)
    index = {c for c in (schema.pandas_metadata or {}).get("index_columns", []) if isinstance(c, str)}
    return [c for c in schema.names if c not in index]


def _judge(config_json: str | None, snapshot_id: str, root: Path) -> tuple[str, str]:
    """(`kept` | `suspect` | `unknown`, motif) d'un run sans motif de `suspicion.alignment_reason`."""
    try:
        config = json.loads(config_json or "")
        objective = ObjectiveConfig.model_validate(config["objective"])
        universe = UniverseConfig.model_validate(config["universe"])
        holdout_months = int((config.get("validation") or {}).get("holdout_months") or 0)
    except (KeyError, TypeError, ValueError):
        return "unknown", UNREADABLE
    if not objective.alignment.version:
        return "unknown", NO_GUARD
    path = root / snapshot_rel(snapshot_id)
    try:
        header = pd.DataFrame(columns=_table_columns(path), dtype=float)
        if (alignment.undeclared_columns(header, universe, alignment.protected_columns(objective))
                and alignment.undeclared_leaks(pd.read_parquet(path), objective, universe, holdout_months)):
            return "suspect", UNDECLARED
    except (OSError, pa.ArrowException):
        return "unknown", NO_TABLE
    return "kept", ""


def select_runs(conn: sqlite3.Connection, run_ids: Iterable[str], store_root: str | Path | None = None) -> StudyRuns:
    """Classe `run_ids` (voir le module). `store_root` : racine du magasin de données, celle de ce PC par défaut."""
    ids = list(dict.fromkeys(run_ids))
    out = StudyRuns(suspect=alignment_reasons(conn, ids))
    rest = [r for r in ids if r not in out.suspect]
    root = Path(store_root or DataStore().root)
    for start in range(0, len(rest), 500):
        chunk = rest[start:start + 500]
        rows = {r[0]: r[1:] for r in conn.execute(
            f"SELECT run_id, config_json, snapshot_id FROM run WHERE run_id IN ({','.join('?' * len(chunk))})", chunk)}
        for run_id in chunk:
            row = rows.get(run_id)
            status, reason = _judge(row[0], row[1], root) if row else ("unknown", UNREADABLE)
            if status == "kept":
                out.kept.add(run_id)
            else:
                getattr(out, status)[run_id] = reason
    return out
