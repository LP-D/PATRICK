"""Structure par terme du VIX et courbe des taux du jour (D33 des 200 idées, 2026-12-08), pour la page Macro.

Lu dans le lac local seulement (instantanés `raw_<symbole>`, jamais de requête au fournisseur) :
- VIX 9 jours, 30 jours et 3 mois : la première colonne de `raw_^VIX9D`, `raw_^VIX`, `raw_^VIX3M` (la cible de chaque instantané) ;
- courbe des taux du Trésor américain, de 4 semaines à 30 ans : les colonnes `US*_Rate` de l'univers joint du plus récent instantané qui
  les porte. L'univers est reporté jour après jour (une série publiée la veille garde sa dernière valeur) : la date est celle de l'univers.

Chaque courbe est donnée aujourd'hui et un mois (21 séances) plus tôt, la courbe des taux aussi un an (252 séances) plus tôt.
"""
from __future__ import annotations

import math

import pandas as pd

VIX_TERM = (("^VIX9D", 9, "9 j"), ("^VIX", 30, "30 j"), ("^VIX3M", 93, "3 m"))
CURVE = (("US4W_Rate", 1 / 12, "1 m"), ("US3M_Rate", 0.25, "3 m"), ("US6M_Rate", 0.5, "6 m"), ("US1Y_Rate", 1, "1 a"),
         ("US2Y_Rate", 2, "2 a"), ("US3Y_Rate", 3, "3 a"), ("US5Y_Rate", 5, "5 a"), ("US7Y_Rate", 7, "7 a"),
         ("US10Y_Rate", 10, "10 a"), ("US20Y_Rate", 20, "20 a"), ("US30Y_Rate", 30, "30 a"))
BACK = {"month": 21, "year": 252}


def _value(s: pd.Series, back: int) -> float | None:
    s = s.dropna()
    if len(s) <= back:
        return None
    v = float(s.iloc[-1 - back])
    return v if math.isfinite(v) else None


def vix_term(store) -> dict | None:
    """`{points: [{label, days, now, month}], date, ratio, ratio_month, state}` ; `ratio` = VIX 30 j / VIX 3 m (au-dessus de 1 : courbe
    inversée, le marché paie plus cher la protection immédiate -- signe de tension). None sans le VIX ni le VIX 3 mois."""
    points, date = [], None
    for symbol, days, label in VIX_TERM:
        try:
            df = store.load(f"raw_{symbol}")
        except (FileNotFoundError, KeyError, ValueError, OSError):
            continue
        if df is None or df.empty:
            continue
        s = df.iloc[:, 0]
        now = _value(s, 0)
        if now is None:
            continue
        points.append({"symbol": symbol, "label": label, "days": days, "now": now, "month": _value(s, BACK["month"])})
        last = s.dropna().index.max()
        date = max(date, last) if date is not None else last
    by = {p["symbol"]: p for p in points}
    if "^VIX" not in by or "^VIX3M" not in by:
        return None
    ratio = by["^VIX"]["now"] / by["^VIX3M"]["now"]
    month = (by["^VIX"]["month"] / by["^VIX3M"]["month"]) if by["^VIX"]["month"] and by["^VIX3M"]["month"] else None
    return {"points": points, "date": str(date)[:10] if date is not None else None, "ratio": ratio, "ratio_month": month,
            "state": "backwardation" if ratio > 1 else "contango"}


def _universe_frame(store) -> pd.DataFrame | None:
    """L'univers joint le plus récent qui porte la courbe : l'instantané `raw_*` à la `date_max` la plus récente avec `US10Y_Rate`."""
    entries = sorted((e for e in store.list_snapshots() if str(e.get("key", "")).startswith("raw_") and e.get("date_max")),
                     key=lambda e: (e["date_max"], e.get("created_at") or ""), reverse=True)
    for e in entries[:6]:
        try:
            df = store.load(e["key"], e.get("snapshot_id"))
        except (FileNotFoundError, KeyError, ValueError, OSError):
            continue
        if df is not None and "US10Y_Rate" in df.columns:
            return df
    return None


def yield_curve(store) -> dict | None:
    """`{points: [{label, years, now, month, year}], date, s10_2, s10_3m, inverted}` ; None sans au moins 5 maturités."""
    df = _universe_frame(store)
    if df is None:
        return None
    points = []
    for col, years, label in CURVE:
        if col not in df.columns:
            continue
        s = df[col]
        now = _value(s, 0)
        if now is None:
            continue
        points.append({"col": col, "label": label, "years": years, "now": now,
                       "month": _value(s, BACK["month"]), "year": _value(s, BACK["year"])})
    if len(points) < 5:
        return None
    by = {p["col"]: p["now"] for p in points}
    s10_2 = by["US10Y_Rate"] - by["US2Y_Rate"] if "US10Y_Rate" in by and "US2Y_Rate" in by else None
    s10_3m = by["US10Y_Rate"] - by["US3M_Rate"] if "US10Y_Rate" in by and "US3M_Rate" in by else None
    return {"points": points, "date": str(df.index.max())[:10], "s10_2": s10_2, "s10_3m": s10_3m,
            "inverted": (s10_3m is not None and s10_3m < 0) or (s10_2 is not None and s10_2 < 0)}


def svg_lines(points: list[dict], keys: tuple[str, ...], width: int = 360, height: int = 170, pad: int = 26) -> dict:
    """Coordonnées SVG des courbes `keys` (abscisses régulières, une par point : les maturités sont très inégales) ; l'échelle des
    ordonnées couvre toutes les courbes."""
    vals = [p[k] for p in points for k in keys if p.get(k) is not None]
    lo, hi = (min(vals), max(vals)) if vals else (0.0, 1.0)
    if hi - lo < 1e-9:
        lo, hi = lo - 0.5, hi + 0.5
    margin = (hi - lo) * 0.12
    lo, hi = lo - margin, hi + margin
    n = max(1, len(points) - 1)

    def xy(i: int, v: float) -> tuple[float, float]:
        return round(pad + i * (width - 2 * pad) / n, 1), round(height - pad - (v - lo) / (hi - lo) * (height - 2 * pad), 1)
    paths = {}
    for k in keys:
        coords = [xy(i, p[k]) for i, p in enumerate(points) if p.get(k) is not None]
        paths[k] = {"d": "M" + " L".join(f"{x},{y}" for x, y in coords) if len(coords) > 1 else "", "dots": coords}
    ticks = [{"y": xy(0, v)[1], "label": f"{v:.1f}"} for v in (lo + (hi - lo) * f for f in (0.15, 0.5, 0.85))]
    xlabels = [{"x": xy(i, 0)[0], "label": p["label"]} for i, p in enumerate(points)]
    return {"paths": paths, "yticks": ticks, "xlabels": xlabels, "width": width, "height": height, "pad": pad}


def build(store=None) -> dict:
    from patrick.data.store import DataStore
    store = store or DataStore()
    vix, curve = vix_term(store), yield_curve(store)
    return {"vix": vix, "vix_svg": svg_lines(vix["points"], ("month", "now")) if vix else None,
            "curve": curve, "curve_svg": svg_lines(curve["points"], ("year", "month", "now")) if curve else None}
