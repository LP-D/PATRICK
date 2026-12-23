"""Les séries DEMANDÉES par un univers, notées avec chaque instantané (`data/ingest.py`).

La clé d'un instantané ne contient que la cible (`raw_<cible>`, tout l'historique en dépend). Sans autre contrôle, un univers modifié
resservait le tableau de l'ancien. On compare les séries demandées, jamais les colonnes : une série demandée peut être écartée par une porte
de qualité, son absence du tableau est alors normale.

L'entrée de l'index ne porte qu'une empreinte courte (`META`) : l'index du magasin pèse des dizaines de Mo et se réécrit en entier à chaque
enregistrement. La liste complète est écrite une seule fois par empreinte dans `_requested_series.json` ; ce fichier sert à lire, jamais à
décider : absent (autre PC, ancienne sauvegarde), le contrôle marche quand même.

Un même contenu peut venir de deux univers (une série demandée puis écartée) : l'entrée garde les deux empreintes."""
from __future__ import annotations

import hashlib
import json
import os

import pandas as pd

from patrick.config.schema import UniverseConfig

META = "requested"
MAX_DIGESTS = 8                         # univers gardés par instantané, les plus récents
_FILE = "_requested_series.json"


def requested(universe: UniverseConfig, store=None) -> dict:
    """Les séries demandées, indépendamment de leur ordre et des doublons. Un fichier importé (IM18) compte avec son délai et sa version :
    réimporté, il ne ressert pas l'ancien tableau. Sans fichier, l'empreinte est celle d'avant."""
    out = {"yf": sorted(set(universe.yf_tickers)), "fred": dict(sorted(universe.fred_series.items()))}
    if universe.user_series:
        out["user"] = {key: [lag, ((store.latest_entry(key) if store is not None else None) or {}).get("snapshot_id")]
                       for key, lag in sorted(universe.user_series.items())}
    return out


def digest(universe: UniverseConfig, store=None) -> str:
    return hashlib.sha256(json.dumps(requested(universe, store), sort_keys=True).encode()).hexdigest()[:12]


def differs(meta: dict | None, wanted: str) -> bool:
    """Vrai si l'instantané est connu pour venir d'un AUTRE univers. Une entrée d'avant ce contrôle ne dit rien : elle reste servie jusqu'à
    son actualisation normale, sinon chaque cible serait retéléchargée d'un coup."""
    known = (meta or {}).get(META)
    return bool(known) and wanted not in known


def matching_entry(entries: list[dict], pit: str, wanted: str) -> dict | None:
    """La version la plus récente construite sous la même règle pour CET univers, si elle va aussi loin que la dernière : deux modèles d'une
    même cible aux univers différents ne se retéléchargent pas à tour de rôle. Plus courte, elle n'est pas servie : la date de dernière
    cotation est celle de la cible, la porte de fraîcheur ne verrait pas qu'il lui manque des séances."""
    if not entries or not entries[-1].get("date_max"):
        return None
    end = pd.Timestamp(entries[-1]["date_max"])
    return next((e for e in reversed(entries) if e.get("pit_version") == pit and wanted in (e.get(META) or [])
                 and e.get("date_max") and pd.Timestamp(e["date_max"]) >= end), None)


def merged(old: list[str] | None, new: list[str] | None) -> list[str]:
    return list(dict.fromkeys([*(old or []), *(new or [])]))[-MAX_DIGESTS:]


def _path(store) -> str:
    return os.path.join(store.root, _FILE)


def remember(store, universe: UniverseConfig) -> str:
    """Note la liste complète de l'univers (une fois par empreinte) et renvoie l'empreinte."""
    from patrick.data.store import _read_json, update_json

    mark = digest(universe, store)
    if mark not in _read_json(_path(store)):
        with update_json(_path(store)) as lists:
            lists[mark] = requested(universe, store)
    return mark


def of_entry(store, entry: dict | None) -> list[dict]:
    """Les listes demandées d'un instantané (une par univers qui l'a produit) ; vide quand elles ne sont pas connues."""
    from patrick.data.store import _read_json

    lists = _read_json(_path(store))
    return [lists[mark] for mark in (entry or {}).get(META) or [] if mark in lists]
