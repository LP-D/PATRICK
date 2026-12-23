"""Fichiers importés par l'utilisateur (`user_<nom>`, page /donnees) lus comme variables d'un entraînement (IM18 des 300 idées).

Chaque fichier est demandé avec un délai de publication en jours ouvrés, sans valeur par défaut : la valeur datée du jour J n'entre dans le
tableau qu'à J + délai. L'entraînement et la prédiction du jour passent par ici, avec le délai enregistré dans la configuration du run.

Un fichier ne se met pas à jour tout seul. Quand sa dernière valeur dépasse `STALE_FACTOR` fois son espacement habituel (jamais moins de
`STALE_MIN_DAYS` jours), l'ingestion s'arrête avec un message qui le nomme : un modèle ne lit pas une valeur périmée en la croyant du jour."""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

from patrick.data.publication_lag import align_to_calendar

PREFIX = "user_"
STALE_FACTOR = 3
STALE_MIN_DAYS = 14


class UserSeriesError(RuntimeError):
    """Un fichier demandé par un run est absent de ce PC, ou trop ancien pour être lu comme une valeur du jour."""


def column_name(key: str, column: str) -> str:
    """`user_<nom>__<colonne>` : jamais le nom d'une colonne du pipeline."""
    return f"{key}__{re.sub(r'[^0-9A-Za-z]+', '_', str(column)).strip('_') or 'col'}"


def available(store) -> list[dict]:
    """Les fichiers importés : clé et période."""
    out = []
    for key, value in sorted((k, v) for k, v in store._read_index_shared().items() if k.startswith(PREFIX)):      # lecture partagée : rapide
        if not value.get("snapshots"):
            continue
        entry = value["snapshots"][-1]
        out.append({"key": key, "date_min": str(entry.get("date_min") or "")[:10], "date_max": str(entry.get("date_max") or "")[:10]})
    return out


def _published(s: pd.Series, lag_bdays: int) -> tuple[pd.Series, pd.Timedelta]:
    """La série à ses dates de disponibilité, et l'âge au-delà duquel sa dernière valeur est périmée."""
    s = s.dropna().sort_index()
    if s.empty:
        return pd.Series(dtype=float, index=pd.DatetimeIndex([])), pd.Timedelta(days=STALE_MIN_DAYS)
    spacing = float(np.median(np.diff(s.index.to_numpy()).astype("timedelta64[D]").astype(int))) if len(s) > 1 else 1.0
    out = pd.Series(s.to_numpy(dtype=float), index=pd.DatetimeIndex(s.index.normalize() + pd.offsets.BDay(lag_bdays)))
    return out[~out.index.duplicated(keep="last")].sort_index(), pd.Timedelta(days=max(STALE_MIN_DAYS, STALE_FACTOR * spacing))


def columns(store, wanted: dict[str, int], calendar: pd.DatetimeIndex) -> pd.DataFrame:
    """Les colonnes des fichiers demandés, à leur date de disponibilité, sur `calendar`. Fichier absent : erreur, jamais un entraînement
    sans la variable demandée."""
    out: dict[str, pd.Series] = {}
    for key, lag in sorted(wanted.items()):
        if not store.exists(key):
            raise UserSeriesError(f"Fichier importé « {key} » introuvable dans les données de ce PC : importez-le de nouveau sur la page Données.")
        frame = store.load(key)
        frame.index = pd.DatetimeIndex(frame.index)
        for column in frame.columns:
            name = column_name(key, column)
            while name in out:                               # « a b » et « a-b » donnent le même nom
                name += "_"
            s, max_age = _published(frame[column], lag)
            if s.empty or calendar[-1] - s.index[-1] > max_age:
                last = f"la dernière valeur utilisable date du {s.index[-1].date()}" if len(s) else "aucune valeur"
                raise UserSeriesError(f"Fichier importé « {key} », colonne « {column} » : {last}, trop ancienne pour être lue au "
                                      f"{calendar[-1].date()}. Réimportez le fichier avec ses valeurs récentes.")
            out[name] = align_to_calendar(s, calendar)
    return pd.DataFrame(out, index=calendar)
