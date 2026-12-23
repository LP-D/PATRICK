"""Robust series-by-series FRED download (follows the pattern established in
VIX_FINAL_FEATURES/VIX_VAR_MACRO): one series failing does not lose the
others.

Two retrieval paths:
- Official FRED API (https://fred.stlouisfed.org/docs/api/fred/), used if the
  FRED_API_KEY environment variable is set (free key at
  https://fred.stlouisfed.org/docs/api/api_key.html). Stable, authenticated,
  doesn't depend on the public HTML/CSV.
- `pandas_datareader` (scrape of the public fredgraph.csv), used as a fallback
  if no key is provided. This is this module's historical path, but it is
  subject to blocking/format changes on fred.stlouisfed.org's side (observed:
  systematic failures on every FRED series while yfinance kept working) —
  hence the addition of the API path.

Phase 0.5 (ALFRED vintages): by default, the FRED API returns each series AS
REVISED TODAY (`realtime_start`/`realtime_end` default to today's date) —
January 2020's CPI, for instance, has been revised several times since its
first publication; using it as-is in a walk-forward backtest over 2020 is a
look-ahead bias (the model "sees" a revision that didn't exist yet at the
time). `download_series(..., realtime_date=...)` switches to ALFRED vintages
(same FRED endpoints, `realtime_start=realtime_end=<date>`): returns the
series as it was known at `realtime_date`, not today. Only the API path
allows this; the scrape fallback can historically only return the current
(latest) version of each series, never a past vintage —
`download_fred_universe` emits an explicit warning in that case.
"""
from __future__ import annotations

import os

import pandas as pd
import pandas_datareader.data as web
import requests

from patrick.data.sources import net

FRED_API_KEY_ENV = "FRED_API_KEY"
FRED_API_URL = "https://api.stlouisfed.org/fred/series/observations"


def _download_via_api(series_id: str, start: str, api_key: str,
                       realtime_date: str | None = None) -> pd.Series:
    params = {
        "series_id": series_id,
        "api_key": api_key,
        "file_type": "json",
        "observation_start": start,
    }
    if realtime_date:
        # ALFRED vintage: returns, for each observation date, the value as it
        # was known at `realtime_date` (not the current revision).
        params["realtime_start"] = realtime_date
        params["realtime_end"] = realtime_date
    observations = net.get_json(FRED_API_URL, params, session=requests, timeout=30)["observations"]
    data = {o["date"]: float(o["value"]) for o in observations if o["value"] != "."}
    s = pd.Series(data, dtype="float64")
    s.index = pd.to_datetime(s.index)
    return s


def download_first_release(series_id: str, start: str, api_key: str) -> pd.Series:
    """F01 -- ALFRED "initial release only" (`output_type=4`): each
    observation's FIRST published value, indexed on its `realtime_start`
    (the day it was published) rather than on its reference date. Exactly
    point-in-time: no publication look-ahead, no revision look-ahead. API
    path only (a key is required)."""
    params = {
        "series_id": series_id,
        "api_key": api_key,
        "file_type": "json",
        "observation_start": start,
        "realtime_start": "1776-07-04",
        "realtime_end": "9999-12-31",
        "output_type": 4,
    }
    rows = [(o["realtime_start"], float(o["value"])) for o in net.get_json(FRED_API_URL, params, session=requests)["observations"]
            if o.get("value") not in (".", None, "")]
    if not rows:
        return pd.Series(dtype="float64", name=series_id)
    s = pd.Series({pd.Timestamp(d): v for d, v in rows}, dtype="float64", name=series_id)
    s = s[~s.index.duplicated(keep="last")].sort_index()
    return s


# Pourquoi le dernier `download_series` d'une série a échoué (`net.ABSENT` / `net.OUTAGE`) : sa signature (None = échec) est celle que
# connaissent ses appelants et leurs doublures d'essai, le motif passe donc à côté.
_FAILURES: dict[str, str] = {}


def download_series(name: str, series_id: str, start: str,
                     realtime_date: str | None = None) -> pd.Series | None:
    """`realtime_date` (YYYY-MM-DD): fetches the ALFRED vintage known as of
    that date rather than the series as revised today — requires the API
    path (FRED_API_KEY set); silently ignored on the scrape fallback
    (impossible without the API, see module docstring)."""
    api_key = os.environ.get(FRED_API_KEY_ENV)
    try:
        s = _download_via_api(series_id, start, api_key, realtime_date) if api_key \
            else web.DataReader(series_id, "fred", start).squeeze()
        s.name = name
        _FAILURES.pop(series_id, None)
        return s
    except Exception as e:  # noqa: BLE001 -- provider boundary: one failing series never loses the others
        _FAILURES[series_id] = net.failure_kind(e)
        print(f"  [WARN] FRED {series_id}: {net.safe_error(e)}")
        return None


def download_fred_universe(series_map: dict[str, str], start: str,
                            realtime_date: str | None = None, issues: list | None = None,
                            first_release: bool = False) -> pd.DataFrame:
    """series_map: {column_name: FRED_identifier}. `realtime_date`: see
    `download_series` — propagated to every series in the universe.

    `issues` (Phase 6.5, P6.5): if provided, every series with no data
    (fetch failure or discontinued series) adds a `QualityIssue` to it.

    `first_release` (F01): ALFRED first releases indexed on their
    publication date (`download_first_release`) -- requires FRED_API_KEY;
    the caller checks `frame.attrs["point_in_time"]` to know whether the
    frame is already point-in-time or still on reference dates."""
    from patrick.data.quality import check_fred_missing

    api_key = os.environ.get(FRED_API_KEY_ENV)
    if first_release and api_key:
        # ALFRED par défaut (`data/alfred.py`) : première publication quand ALFRED l'a, version actuelle de FRED datée
        # par la table de retards avant, FRED seul si la série n'existe pas dans ALFRED -- jamais une série perdue
        # parce qu'ALFRED refuse (séries quotidiennes : trop de dates de vintage pour une seule requête).
        from patrick.data import alfred

        cols, modes, last_obs, obs_index = [], {}, {}, {}
        for name, sid in series_map.items():
            failure = None
            try:
                result = alfred.alfred_series(sid, start, api_key, name=name)
                s = result.series
                modes[name] = result.mode
                last_obs[name] = result.info.get("last_obs")
                if result.obs_index is not None:
                    obs_index[name] = result.obs_index
            except Exception as e:  # noqa: BLE001 -- provider boundary: one failing series never loses the others
                print(f"  [WARN] ALFRED {sid}: {net.safe_error(e)}")
                s, failure = None, net.failure_kind(e)
            if s is not None and not s.empty:
                cols.append(s)
            elif issues is not None:
                issue = check_fred_missing(name, s, outage=failure == net.OUTAGE)
                if issue is not None:
                    issues.append(issue)
        # `sort=True` explicite : le tri des dates qu'appliquait pandas par défaut (pandas 3 l'annonce retiré, avec un avertissement à chaque
        # appel dans le journal technique) ; même résultat qu'avant.
        frame = pd.concat(cols, axis=1, sort=True) if cols else pd.DataFrame()
        frame.attrs["point_in_time"] = True
        frame.attrs["alfred_modes"] = modes
        frame.attrs["last_obs"] = last_obs
        frame.attrs["obs_index"] = obs_index        # {colonne: dates des observations} : trous mesurés sur la série, pas sur ses dates de sortie
        return frame
    if not api_key:
        print("  [WARN] FRED_API_KEY not set: falling back to the public CSV scrape, which "
              "can only return the version REVISED TODAY of each series (no point-in-time "
              "vintage possible). Macro features derived from these series may therefore be "
              "ahead of the information actually available at the backtest's historical "
              "dates (look-ahead bias on revisions). "
              "Set FRED_API_KEY to enable ALFRED vintages (Phase 0.5).")
    cols = []
    for name, sid in series_map.items():
        s = download_series(name, sid, start, realtime_date=realtime_date)
        # An EMPTY series is missing too: a discontinued series (DTB1 ended
        # 2001, OILPRICE 2013 -- both since removed from the default universe)
        # returns nothing after its end date and used to become an all-NaN
        # column that crashed the Kalman feature.
        if s is not None and not s.dropna().empty:
            cols.append(s)
        elif issues is not None:
            issue = check_fred_missing(name, s, outage=s is None and _FAILURES.get(sid) == net.OUTAGE)
            if issue is not None:
                issues.append(issue)
    if not cols:
        return pd.DataFrame()
    return pd.concat(cols, axis=1)
