"""VI15 (2026-12-19) : mini-courbes des tableaux (`/runs`, `/predictions`), écrites en SVG côté serveur.

Rien n'est lu ici : les valeurs arrivent déjà calculées (plis d'un run, courbe de capital RL, cours des signaux live). Une seule teinte de
sens par courbe, celle du système (`--pos` / `--neg`) ; la référence (hasard, acheter-garder) en gris pointillé. Le texte du survol
(`<title>`) et l'étiquette d'accessibilité répètent ce que la courbe montre : la donnée chiffrée reste dans les colonnes du tableau."""
from __future__ import annotations

import math
from collections.abc import Sequence

from markupsafe import Markup, escape

WIDTH = 84
HEIGHT = 22
PAD = 2.0
MAX_POINTS = 64                 # au-delà, la courbe est amincie (une colonne de tableau n'en montre pas plus)
MAX_DOTS = 16                   # points de pli marqués un à un jusqu'à ce nombre ; au-delà ils se touchent


def _finite(values: Sequence | None) -> list[float]:
    out = []
    for v in values or ():
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if math.isfinite(f):
            out.append(f)
    return out


def thin(values: Sequence, max_points: int = MAX_POINTS) -> list:
    """Au plus `max_points` valeurs régulièrement espacées, la première et la dernière gardées."""
    n = len(values)
    if n <= max_points:
        return list(values)
    step = (n - 1) / (max_points - 1)
    return [values[round(i * step)] for i in range(max_points)]


def _fmt(v: float) -> str:
    return f"{v:.1f}"


def spark(values: Sequence | None, label: str = "", *, ref: float | None = None, ref_values: Sequence | None = None,
          tone: str = "trend", dots: bool = False, width: int = WIDTH, height: int = HEIGHT) -> Markup:
    """Mini-courbe SVG de `values` (dans l'ordre du temps).

    - `ref` : un niveau de référence (hasard d'une mesure : 0,5 pour une AUC) en pointillé ; `dots` marque chaque point au-dessus
      (`--pos`) ou au-dessous (`--neg`) de lui ;
    - `ref_values` : une courbe de référence de même longueur (acheter-garder), en pointillé ;
    - `tone` : « trend » colore la courbe selon que la fin dépasse le début (ou la référence finale), « neutral » la laisse grise.

    Moins de deux valeurs : un tiret, comme une case vide du tableau."""
    pts = _finite(thin(list(values or [])))
    if len(pts) < 2:
        return Markup('<span class="spark-empty">—</span>')
    refs = _finite(thin(list(ref_values or []))) if ref_values is not None else []
    if refs and len(refs) != len(pts):
        refs = []
    scale = pts + refs + ([ref] if ref is not None else [])
    lo, hi = min(scale), max(scale)
    span = (hi - lo) or 1.0
    n = len(pts)

    def x(i: int) -> float:
        return PAD + i * (width - 2 * PAD) / (n - 1)

    def y(v: float) -> float:
        return height - PAD - (v - lo) / span * (height - 2 * PAD)

    end_ref = refs[-1] if refs else (ref if ref is not None else pts[0])
    if tone == "neutral":
        stroke = "var(--text-2)"
    else:
        stroke = "var(--pos)" if pts[-1] >= end_ref else "var(--neg)"
    parts = [f'<svg class="spark" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="{escape(label)}">']
    if label:
        parts.append(f"<title>{escape(label)}</title>")
    if ref is not None:
        parts.append(f'<line class="spark-ref" x1="{_fmt(PAD)}" x2="{_fmt(width - PAD)}" y1="{_fmt(y(ref))}" y2="{_fmt(y(ref))}"/>')
    if refs:
        parts.append(f'<polyline class="spark-ref" points="{" ".join(f"{_fmt(x(i))},{_fmt(y(v))}" for i, v in enumerate(refs))}"/>')
    parts.append(f'<polyline class="spark-line" stroke="{stroke}" points="{" ".join(f"{_fmt(x(i))},{_fmt(y(v))}" for i, v in enumerate(pts))}"/>')
    if dots and ref is not None and n <= MAX_DOTS:
        for i, v in enumerate(pts):
            parts.append(f'<circle class="spark-dot" cx="{_fmt(x(i))}" cy="{_fmt(y(v))}" r="1.8" fill="{"var(--pos)" if v >= ref else "var(--neg)"}"/>')
    else:
        parts.append(f'<circle class="spark-dot" cx="{_fmt(x(n - 1))}" cy="{_fmt(y(pts[-1]))}" r="1.8" fill="{stroke}"/>')
    parts.append("</svg>")
    return Markup("".join(parts))
