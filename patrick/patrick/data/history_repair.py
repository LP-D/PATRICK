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

La CIBLE d'un run suit le même chemin depuis le 23/12/2026 (`restore_target`) : sans son historique, son tableau tombait à la barre du jour.
Son OHLC n'est dans aucun instantané ; `missing_ohlc_sessions` dit quelles séances manquent à une volatilité qui le lit.
"""
from __future__ import annotations

import re
from collections import defaultdict
from functools import cache

import numpy as np
import pandas as pd

from patrick.config.target_label import ALPHA_SEP
from patrick.data.session_calendar import session_lag_days
from patrick.data.store import NOISE_RTOL

MAX_GAP_DAYS = 10          # jours calendaires tolérés entre la dernière observation réelle et la barre suivante (ou la fin demandée)
MAX_SNAPSHOTS = 40         # instantanés remontés au plus, du plus récent au plus ancien
PROVIDER_REASONS = ("couverture_insuffisante", "echec_telechargement")
KEEP_BARS = 250            # barres enregistrées par série tronquée ; une série dont le fournisseur en sert plus n'est pas tronquée
SEED_DAYS = 40             # jours relus chez les autres cibles la première fois qu'une série est tronquée...
SEED_READS = 15            # ... et instantanés ouverts au plus, par cible puis par séance
SEED_GAP_DAYS = 4          # au-delà (week-end prolongé), les barres enregistrées datent d'une panne précédente


def _columns_of(path: str) -> set[str]:
    import pyarrow.parquet as pq

    return set(pq.read_schema(path).names)


def _distinct(bars: pd.Series) -> pd.Series:
    bars = bars.dropna()
    return bars[~bars.index.duplicated(keep="last")].sort_index()


def _bars_seen_by_other_targets(store, column: str, symbol: str, since: pd.Timestamp, until: pd.Timestamp) -> pd.Series:
    """Les barres déjà passées, relues dans les instantanés des cibles qui lisent `column` SANS retard : une ligne qui bouge y est une
    vraie barre, une ligne égale à la précédente peut être une valeur reportée. Pour chaque séance :
    - la valeur que porte plus de la moitié des cibles (trois au moins) : la clôture définitive, servie à toutes avant la troncature ;
    - sinon, chacune recopie le cours qu'elle a capté en passant : le dernier capté ce jour-là, le plus proche de la clôture.
    C'est la meilleure valeur disponible, pas toujours la clôture officielle."""
    by_target: dict[str, list[dict]] = defaultdict(list)
    by_day: dict[pd.Timestamp, list[dict]] = defaultdict(list)
    for entry in sorted(store.list_snapshots(), key=lambda e: e.get("created_at", ""), reverse=True):
        target = entry["key"].removeprefix("raw_")
        if not entry.get("date_max") or ALPHA_SEP in target:
            continue
        day = pd.Timestamp(entry["date_max"]).normalize()
        if since <= day <= until and not any(session_lag_days(symbol, "yfinance", target, "yfinance", rule=rule) for rule in (1, 2)):
            by_target[target].append(entry)
            by_day[day].append(entry)

    @cache
    def moved(path: str) -> pd.Series | None:
        try:
            closes = pd.read_parquet(path, columns=[column])[column].dropna()
        except (OSError, ValueError, KeyError):           # fichier retiré du disque, ou cible qui ne lit pas cette série
            return None
        return closes[closes.ne(closes.shift())].loc[since:]

    carried: dict[pd.Timestamp, list[float]] = defaultdict(list)
    for entries in by_target.values():
        latest = next((closes for e in entries[:SEED_READS] if (closes := moved(e["path"])) is not None), None)
        if latest is not None:
            for date, close in latest.items():
                carried[date].append(float(close))
    bars = {}
    for date, closes in carried.items():
        bars[date] = float(np.median(closes))
        agreed = int(np.isclose(closes, bars[date], rtol=NOISE_RTOL, atol=0.0).sum())
        if agreed < 3 or 2 * agreed <= len(closes):
            bars[date] = next((float(m.iloc[-1]) for e in by_day[date][:SEED_READS]
                               if (m := moved(e["path"])) is not None and len(m) and m.index[-1] == date), closes[0])
    return pd.Series(bars, dtype=float).sort_index()


def known_bars(store, column: str, symbol: str, served: pd.Series) -> pd.Series:
    """Les vraies clôtures récentes d'une série tronquée, non décalées : celles que le fournisseur sert à l'instant (`served`), enregistrées
    au passage, et celles qu'il a servies les jours d'avant à n'importe quelle cible."""
    served = _distinct(served)
    if len(served) > KEEP_BARS:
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
    sur `CT=F` le 07/12/2026). Une série servie en entier (plus de `KEEP_BARS` barres) n'a pas de ligne figée à combler : un jour sans
    variation y est un vrai jour, et ses cours, réajustés des dividendes depuis, ne sont plus à l'échelle de l'historique."""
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
    frozen = real.loc[placed.index].isna() if len(bars) <= KEEP_BARS else False
    placed = placed[frozen | (placed.index >= newest)]
    real.loc[placed.index] = placed
    return real.ffill()


def restore_target(store, cache_key: str, pit: str, symbol: str, served: pd.Series, start: str, *, own_days: bool,
                   just_served: bool) -> pd.Series | None:
    """La cible elle-même, tronquée par le fournisseur : ses vraies clôtures depuis `start`, ou None si elle ne peut pas être reprise.

    L'historique vient du dernier instantané complet de la cible construit sous la même règle (`pit`), la suite des barres enregistrées
    (`known_bars`). Les instantanés de quelques lignes écrits pendant la troncature sont ignorés : ils sont plus récents que lui. Même borne
    que l'univers, sur chaque trou : plus de `MAX_GAP_DAYS` jours entre deux vraies barres et rien n'est relié.

    `own_days` : l'instantané ne porte que les séances de la cible (`ingest.keep_target_days`), une ligne égale à la précédente y est une
    vraie séance sans variation. Sinon elle peut n'être qu'un report, et elle est retirée : la jonction avec l'univers la remet.
    `just_served` : `served` vient d'être téléchargé. Une copie du cache de 7 jours ne remplace pas une barre captée depuis."""
    column, served = str(served.name), _distinct(served)
    begin = pd.Timestamp(start)
    full = [e for e in store.list_snapshots(cache_key) if e.get("pit_version") == pit and (e.get("rows") or 0) > KEEP_BARS]
    full.sort(key=lambda e: (pd.Timestamp(e["date_max"]), e.get("created_at", "")), reverse=True)
    full.sort(key=lambda e: max(pd.Timestamp(e["date_min"]), begin))       # le plus long d'abord ; à longueur égale, le plus récent
    for entry in full[:MAX_SNAPSHOTS]:
        try:
            history = pd.read_parquet(entry["path"], columns=[column])[column].dropna()
            break
        except (OSError, ValueError, KeyError):           # fichier retiré du disque ou illisible : le suivant
            continue
    else:
        return None
    moved = history[history.ne(history.shift())]
    if served.empty or moved.empty or moved.index[0] >= served.index[0]:
        return None                                       # la série est courte, pas tronquée
    newest = moved.index[-1]
    bars = known_bars(store, column, symbol, served) if just_served else _distinct(pd.concat([served, store.provider_bars(symbol)]))
    if (moved.index.dayofweek >= 5).mean() <= 0.05:       # une barre datée du week-end est la réouverture du soir : la séance du lundi
        bars = bars[bars.index.dayofweek < 5]
    bars = bars[(bars.index >= newest) | ~bars.index.isin(moved.index)]    # même règle que `follow_bars`
    rebuilt = bars.combine_first(history.loc[:newest] if own_days else moved)
    recent = rebuilt.index[rebuilt.index >= newest]
    if (recent[1:] - recent[:-1] > pd.Timedelta(days=MAX_GAP_DAYS)).any():
        return None
    rebuilt.index = pd.DatetimeIndex(rebuilt.index, name=served.index.name).as_unit(served.index.unit)
    return rebuilt.loc[begin:].rename(column)


def missing_ohlc_sessions(ohlc: pd.DataFrame | None, closes: pd.Series, feature_names: list[str], column: str,
                          extra_rows: int = 0, lag: int = 0) -> pd.DatetimeIndex:
    """Les séances sans ouverture, plus haut, plus bas et clôture dans la fenêtre des volatilités OHLC (`technical.ohlc_vol_features`) que lit
    un modèle, à la dernière ligne de `closes` (la cible, jours reportés compris). Vide quand il n'en lit aucune.

    `engine` prolonge l'OHLC par report : sur une séance absente, la volatilité est un nombre plausible et faux, jamais une case vide.
    `extra_rows` : lignes lues avant la dernière par un réseau à fenêtre. `lag` : barres de retard de ces volatilités
    (`session_calendar.ohlc_lag_bars`), dont les dernières séances ne sont donc pas lues."""
    closes = closes.iloc[:len(closes) - lag]
    vol = re.compile(re.escape(column) + r"_(?:pk|gk|rs|yz)_(\d+)d")
    windows = [int(w) for name in feature_names for w in vol.findall(name)]
    if not windows:
        return pd.DatetimeIndex([])
    rows = closes.index[-(max(windows) + 1 + extra_rows):]                 # `yz` lit aussi la clôture d'avant la fenêtre
    sessions = rows[closes.ne(closes.shift()).loc[rows].to_numpy()]
    return sessions if ohlc is None else sessions.difference(ohlc.dropna().index)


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
