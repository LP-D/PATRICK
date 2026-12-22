"""Reprise de l'historique d'une série que le fournisseur ne sert plus en entier.

Le 2026-11-12 Yahoo s'est mis à ne renvoyer qu'UNE barre pour `OJ=F` (jus d'orange) : couverture 0,0 %, série exclue de l'univers,
et les quelque 300 modèles qui en lisaient une variable ne savaient plus prédire. L'historique n'avait pas disparu : il est dans les
instantanés du magasin (`DataStore`), téléchargé les jours d'avant. `restore` recolle cet historique aux barres que le fournisseur
sert encore.

Garde-fous :
- seules les séries perdues côté fournisseur (couverture effondrée, téléchargement vide) sont reprises, jamais celles qu'une porte de
  qualité a écartées pour leur contenu (prix figés, rendement aberrant, trou de cotation) ;
- la dernière observation RÉELLE de la série (`DataStore.series_observation`, tenue à chaque ingestion) borne la reprise : au-delà de
  `MAX_GAP_DAYS` jours sans barre réelle, la série reste exclue. Sans cela une série morte serait prolongée pour toujours, chaque
  instantané reportant la dernière valeur du précédent ;
- l'instantané repris doit avoir été construit sous la même règle point-in-time (`pit_version`).

La colonne d'un instantané est déjà décalée d'une barre quand sa séance ferme après celle de la cible (`ingest._apply_session_lag`) :
`lagged` dit d'appliquer le même décalage aux barres fraîches.

Yahoo ne sert alors que la barre du jour D, et une cible décalée a besoin de celle de la veille, que plus personne ne sert. Chaque barre
servie est donc enregistrée (`DataStore.record_provider_bars`) et `follow_bars` les remet à leur place. Avant le 22/12/2026, décaler une
barre unique ne laissait rien : `CT=F` est restée figée jusqu'à 13 séances pour toutes les cibles qui la lisent avec un retard.
"""
from __future__ import annotations

from collections import defaultdict

import pandas as pd

from patrick.config.target_label import ALPHA_SEP
from patrick.data.session_calendar import session_lag_days

MAX_GAP_DAYS = 10          # jours calendaires tolérés entre la dernière observation réelle et la barre suivante (ou la fin demandée)
MAX_SNAPSHOTS = 40         # instantanés remontés au plus, du plus récent au plus ancien
PROVIDER_REASONS = ("couverture_insuffisante", "echec_telechargement")
KEEP_BARS = 250            # barres enregistrées par série tronquée ; une série dont le fournisseur en sert autant n'est pas tronquée
SEED_DAYS = 40             # jours relus chez les autres cibles la première fois qu'une série est tronquée
SEED_READS_PER_DAY = 8
SEED_GAP_DAYS = 4          # au-delà (week-end prolongé), les barres enregistrées datent d'une panne précédente


def _columns_of(path: str) -> set[str]:
    import pyarrow.parquet as pq

    return set(pq.read_schema(path).names)


def _distinct(bars: pd.Series) -> pd.Series:
    bars = bars.dropna()
    return bars[~bars.index.duplicated(keep="last")].sort_index()


def _bars_seen_by_other_targets(store, column: str, symbol: str, since: pd.Timestamp, until: pd.Timestamp) -> pd.Series:
    """Les barres déjà passées, relues dans les instantanés des cibles qui lisent `column` SANS retard : une ligne qui bouge y est une
    vraie barre, une ligne égale à la précédente peut être une valeur reportée. Chaque cible a ses propres trous (les jours où elle n'a
    pas été ingérée), d'où la lecture de plusieurs par jour ; pour une séance, l'instantané le plus récent l'emporte : ceux d'avant la
    troncature y ont la clôture définitive, pas la barre captée le jour même."""
    by_day: dict[pd.Timestamp, list[dict]] = defaultdict(list)
    for entry in store.list_snapshots():
        target = entry["key"].removeprefix("raw_")
        if not entry.get("date_max") or ALPHA_SEP in target:
            continue
        day = pd.Timestamp(entry["date_max"]).normalize()
        if since <= day <= until and not any(session_lag_days(symbol, "yfinance", target, "yfinance", rule=rule) for rule in (1, 2)):
            by_day[day].append(entry)
    bars: dict[pd.Timestamp, float] = {}
    for day in sorted(by_day, reverse=True):
        entries = sorted(by_day[day], key=lambda e: e.get("created_at", ""), reverse=True)
        for entry in entries[::max(1, len(entries) // SEED_READS_PER_DAY)][:SEED_READS_PER_DAY]:
            try:
                closes = pd.read_parquet(entry["path"], columns=[column])[column].dropna()
            except (OSError, ValueError, KeyError):       # fichier retiré du disque, ou cible qui ne lit pas cette série
                continue
            moved = closes[closes.ne(closes.shift())].loc[since:]
            for date, close in moved.items():
                bars.setdefault(date, float(close))
            if day in moved.index:                        # la barre du jour aussi est trouvée : inutile d'en lire d'autres
                break
    return pd.Series(bars, dtype=float).sort_index()


def known_bars(store, column: str, symbol: str, served: pd.Series) -> pd.Series:
    """Les vraies clôtures récentes d'une série tronquée, non décalées : celles que le fournisseur sert à l'instant (`served`), enregistrées
    au passage, et celles qu'il a servies les jours d'avant à n'importe quelle cible."""
    served = _distinct(served)
    if len(served) >= KEEP_BARS:
        return served
    seen = store.provider_bars(symbol)
    if served.empty:
        return seen
    new = served
    if seen.empty or (served.index[0] - seen.index[-1]).days > SEED_GAP_DAYS:
        since = served.index[0] - pd.Timedelta(days=SEED_DAYS)
        new = _distinct(pd.concat([_bars_seen_by_other_targets(store, column, symbol, since, served.index[-1]), served]))
    bars = _distinct(pd.concat([seen, new])).tail(KEEP_BARS)
    if not bars.equals(seen):
        store.record_provider_bars(symbol, new)
    return bars


def follow_bars(history: pd.Series, bars: pd.Series, calendar: pd.DatetimeIndex, *, lagged: bool) -> pd.Series:
    """`history` (une colonne d'instantané, déjà décalée si `lagged`) prolongée jusqu'à la fin de `calendar`, les séances du lot, et suivant
    les vraies clôtures `bars` (jamais décalées). Une barre décalée va sur la séance suivante : celle du jour n'est donc pas lue.

    Une barre remplace une ligne figée (égale à la précédente : une valeur reportée) ou la dernière ligne qui a bougé, captée en séance.
    Un cours plus ancien de l'historique reste : c'est une clôture définitive, alors que la barre enregistrée a pu l'être avant (2 % d'écart
    sur `CT=F` le 07/12/2026)."""
    rows = history.index.union(calendar[calendar > history.index.max()])
    real = history.where(history.ne(history.shift()))
    newest = real.last_valid_index()
    dates = bars.index
    if lagged:
        following = calendar.searchsorted(dates, side="right")
        bars = bars[following < len(calendar)]
        dates = calendar[following[following < len(calendar)]]
    position = rows.searchsorted(dates)
    inside = position < len(rows)
    placed = pd.Series(bars.to_numpy(dtype=float)[inside], index=rows[position[inside]]).groupby(level=0).last()
    real = real.reindex(rows)
    placed = placed[real.loc[placed.index].isna() | (placed.index >= newest)]
    real.loc[placed.index] = placed
    return real.ffill()


def restore(store, cache_key: str, pit: str, symbols: dict[str, str], partial: dict[str, pd.Series], lagged: set[str],
            requested_end: pd.Timestamp, calendar: pd.DatetimeIndex) -> tuple[dict[str, pd.Series], dict[str, str]]:
    """`symbols` : {colonne perdue: symbole d'origine} ; `partial` : {colonne: clôtures encore servies par le fournisseur} ; `lagged` :
    colonnes décalées d'une barre ; `calendar` : les séances du lot. Renvoie `(reprises, dernières observations réelles)` : `{colonne: série recollée}` et
    `{symbole: date ISO}` pour les séries dont le fournisseur sert de nouvelles barres. Une série qui ne peut pas être reprise est
    simplement absente du résultat (elle reste exclue, comme avant)."""
    wanted = dict(symbols)
    restored: dict[str, pd.Series] = {}
    observed: dict[str, str] = {}
    entries = [e for e in reversed(store.list_snapshots(cache_key)) if e.get("pit_version") == pit][:MAX_SNAPSHOTS]
    for entry in entries:
        if not wanted:
            break
        try:
            present = [c for c in wanted if c in _columns_of(entry["path"])]
            frame = pd.read_parquet(entry["path"], columns=present) if present else None
        except (OSError, ValueError):                     # instantané retiré du disque ou illisible : on remonte au précédent
            continue
        for col in present:
            symbol = wanted.pop(col)
            stored = frame[col].dropna()
            known = store.series_observation(symbol) or {}
            if stored.empty or not known.get("date_max"):
                continue
            last_real = pd.Timestamp(known["date_max"])
            fresh = partial.get(col)
            fresh = _distinct(fresh) if fresh is not None else pd.Series(dtype=float)
            new_bars = fresh[fresh.index > last_real]
            next_real = new_bars.index.min() if len(new_bars) else pd.Timestamp(requested_end)
            if (next_real - last_real).days > MAX_GAP_DAYS:
                continue                                  # trop longtemps sans barre réelle : la série reste exclue
            restored[col] = follow_bars(stored, known_bars(store, col, symbol, fresh), calendar, lagged=col in lagged).rename(col)
            if len(new_bars):
                observed[symbol] = str(new_bars.index.max().date())
    return restored, observed
