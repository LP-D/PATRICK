"""Page `/donnees` : frise des trous de chaque série (AF15) et différence entre deux instantanés, barre par barre (AF16). Lecture seule."""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.analysis import data_explorer as dx
from patrick.analysis import stats_core as sc

MAX_BARS = 500
MAX_GAPS = 200


def _gaps(s: pd.Series, end: pd.Timestamp) -> tuple[list[dict], float | None]:
    """Les périodes sans nouvelle valeur, plus longues que le rythme habituel de la série (même règle que `data_explorer.frame_detail`).
    Les tableaux du pipeline reportent la dernière valeur : un trou s'y lit comme une valeur qui ne change plus. `resumed` : la reprise, ou
    None si le trou dure encore."""
    valid = s.dropna()
    moves = valid.index[valid.ne(valid.shift()).to_numpy()]
    if len(moves) == 0:
        return [], None
    spacing = np.diff(moves.to_numpy()).astype("timedelta64[D]").astype(int)
    typical = float(np.median(spacing)) if len(spacing) >= 2 else None
    limit = max(7.0, 2.0 * typical + 3.0) if typical is not None else 7.0
    out = [{"from": str(moves[i].date()), "resumed": str(moves[i + 1].date()), "days": int(spacing[i])} for i in np.flatnonzero(spacing > limit)]
    tail = int((end - moves[-1]).days)
    if tail > limit:
        out.append({"from": str(moves[-1].date()), "resumed": None, "days": tail})
    return out, typical


def gap_timeline(store, key: str, snapshot_id: str | None = None) -> dict:
    """Une ligne par colonne : première valeur, trous, rythme habituel. Les séries aux plus longs trous d'abord."""
    df = dx._frame(store, key, snapshot_id)
    start, end = df.index[0], df.index[-1]
    rows = []
    for column in df.columns:
        first = df[column].first_valid_index()
        gaps, typical = _gaps(df[column], end)
        rows.append({"column": str(column), "first": str(first.date()) if first is not None else None, "typical_days": typical, "n_gaps": len(gaps),
                     "gap_days": sum(g["days"] for g in gaps), "gaps": gaps[-MAX_GAPS:], "open": bool(gaps and gaps[-1]["resumed"] is None)})
    rows.sort(key=lambda r: (-r["gap_days"], r["column"]))
    return sc.jsonable({"key": key, "snapshot_id": df.attrs.get("snapshot_id"), "date_min": str(start.date()), "date_max": str(end.date()),
                        "columns": rows, "n_with_gaps": sum(r["n_gaps"] > 0 for r in rows)})


def revision_bars(store, key: str, a: str, b: str, column: str, rel_tol: float = 1e-9) -> dict:
    """Chaque barre de `column` qui diffère entre deux instantanés, de la plus récente à la plus ancienne ; l'ancien d'abord, quel que soit
    l'ordre demandé (même convention et même tolérance que `data_explorer.snapshot_revisions`)."""
    A, B = dx._frame(store, key, a), dx._frame(store, key, b)
    created = {e["snapshot_id"]: e.get("created_at") or "" for e in store.list_snapshots(key)}
    if created[A.attrs["snapshot_id"]] > created[B.attrs["snapshot_id"]]:
        A, B = B, A
    if column not in A.columns or column not in B.columns:
        raise dx.DataError("unknown_column")
    old, new = A[column], B[column]
    days = old.index.union(new.index)
    x, y = (pd.to_numeric(s, errors="coerce").reindex(days).to_numpy(dtype=float) for s in (old, new))
    has_x, has_y = np.isfinite(x), np.isfinite(y)
    differs = (has_x != has_y) | (has_x & has_y & (np.abs(x - y) > rel_tol * np.maximum(np.abs(y), 1e-12) + 1e-12))
    hits = np.flatnonzero(differs)[::-1]
    rows = [{"date": str(days[i].date()), "old": x[i] if has_x[i] else None, "new": y[i] if has_y[i] else None,
             "rel": (y[i] / x[i] - 1.0) if has_x[i] and has_y[i] and x[i] else None,
             "kind": "changed" if has_x[i] and has_y[i] else "appeared" if has_y[i] else "vanished"} for i in hits[:MAX_BARS]]
    return sc.jsonable({"key": key, "column": column, "older": A.attrs["snapshot_id"], "newer": B.attrs["snapshot_id"], "n": len(hits), "rows": rows})
