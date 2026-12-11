"""D31 (200 idées, 2026-12-08) : le cours d'un actif et les signaux de son champion sur le même graphique (SVG rendu côté serveur).

Chaque signal réel (`split='live'`) est une flèche à sa date d'émission -- vers le haut pour « hausse », vers le bas pour « baisse » --
verte quand la direction s'est réalisée à l'horizon, rouge sinon, grise tant que l'horizon n'est pas écoulé ; un trait fin la relie à la
date de sortie (émission + horizon séances). Sans signal réel, ceux du holdout (jamais vus pendant la sélection) les remplacent."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

MAX_DAYS = 260          # environ un an de séances
MAX_MARKERS = 260


def build(levels: pd.Series | None, df: pd.DataFrame, horizon: int, days: int = MAX_DAYS, width: float = 760, height: float = 220,
          pad: float = 28) -> dict | None:
    """`{path, markers, y_ticks, x_ticks, source, n, hits, misses, pending, width, height}` ; `None` sans cours ni signal."""
    if levels is None or levels.dropna().empty or df is None or df.empty:
        return None
    px = levels.dropna().sort_index()
    signals = df[(df["split_name"] == "live") & df["up"].notna()]
    source = "live"
    if signals.empty:
        signals, source = df[(df["split_name"] == "holdout") & df["up"].notna()], "holdout"
    if signals.empty:
        return None
    last = max(px.index[-1], signals["ts"].max())
    px = px[px.index >= last - pd.Timedelta(days=int(days * 7 / 5))]
    signals = signals[signals["ts"] >= px.index[0]].tail(MAX_MARKERS)
    if len(px) < 2 or signals.empty:
        return None
    t0, t1 = px.index[0].value, max(px.index[-1], signals["ts"].max()).value
    lo, hi = float(px.min()), float(px.max())
    span = (hi - lo) or abs(hi) or 1.0
    lo, hi = lo - 0.08 * span, hi + 0.08 * span

    def X(ts) -> float:
        return round(pad + (width - 2 * pad) * (pd.Timestamp(ts).value - t0) / max(t1 - t0, 1), 1)

    def Y(v: float) -> float:
        return round(height - pad - (height - 2 * pad) * (v - lo) / (hi - lo), 1)

    path = "M" + " L".join(f"{X(d)},{Y(float(v))}" for d, v in px.items())
    pos = px.index
    markers = []
    for row in signals.itertuples(index=False):
        ts = pd.Timestamp(row.ts)
        k = min(int(pos.searchsorted(ts, side="right")) - 1, len(pos) - 1)
        if k < 0:
            continue
        exit_k = min(k + int(horizon), len(pos) - 1)
        up = bool(row.up)
        ut = getattr(row, "ut", np.nan)
        state = "pending" if ut is None or (isinstance(ut, float) and math.isnan(ut)) else ("hit" if bool(ut >= 0.5) == up else "miss")
        markers.append({"x": X(ts), "y": Y(float(px.iloc[k])), "x_exit": X(pos[exit_k]), "y_exit": Y(float(px.iloc[exit_k])),
                        "up": up, "state": state, "date": ts.date().isoformat(), "p_up": None if pd.isna(row.p_up) else round(float(row.p_up), 3)})
    ticks = np.linspace(lo + 0.08 * span, hi - 0.08 * span, 4)
    months = pd.date_range(px.index[0], pd.Timestamp(t1), freq="MS")[:: max(1, len(pd.date_range(px.index[0], pd.Timestamp(t1), freq="MS")) // 6)]
    return {"path": path, "markers": markers, "source": source, "n": len(markers),
            "hits": sum(m["state"] == "hit" for m in markers), "misses": sum(m["state"] == "miss" for m in markers),
            "pending": sum(m["state"] == "pending" for m in markers),
            "y_ticks": [{"y": Y(float(v)), "label": f"{v:,.2f}".replace(",", " ")} for v in ticks],
            "x_ticks": [{"x": X(m), "label": m.strftime("%Y-%m")} for m in months],
            "width": width, "height": height, "pad": pad}
