"""Rendu HTML des résultats d'études (cellules formatées, graphiques SVG) : fonctions pures exposées aux gabarits Jinja.

Les graphiques sont des SVG sans script, colorés par les jetons CSS (`var(--brand)`...) donc corrects en thème clair et sombre.
Tout texte venu d'une étude (libellés, titres de tableau) passe par `escape` : un libellé hostile ne peut pas injecter de balise."""
from __future__ import annotations

import math

from markupsafe import Markup, escape

_DASH = Markup('<span class="na">—</span>')


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def fmt(value, kind: str = "str") -> Markup:
    """Formate une cellule selon sa nature (pct, pct0, num2, num3, int, p, str)."""
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return _DASH
    if kind == "str" or not _num(value):
        return Markup(escape(str(value)))
    if kind == "pct":
        return Markup(escape(f"{value * 100:+.2f} %"))
    if kind == "pct0":
        return Markup(escape(f"{value * 100:.0f} %"))
    if kind == "pct1":
        return Markup(escape(f"{value * 100:.1f} %"))
    if kind == "num2":
        return Markup(escape(f"{value:.2f}"))
    if kind == "num3":
        return Markup(escape(f"{value:.3f}"))
    if kind == "int":
        return Markup(escape(f"{int(value):d}"))
    if kind == "p":
        text = "<0.001" if value < 0.001 else f"{value:.3f}"
        cls = "p-sig" if value < 0.05 else "p-ns"
        return Markup(f'<span class="{cls}">{escape(text)}</span>')
    return Markup(escape(str(value)))


def _axis(values: list[float], pad: float = 0.08) -> tuple[float, float]:
    finite = [v for v in values if _num(v)]
    if not finite:
        return -1.0, 1.0
    lo, hi = min(finite), max(finite)
    if lo == hi:
        lo, hi = lo - 1, hi + 1
    span = hi - lo
    return lo - span * pad, hi + span * pad


def _tick(v: float, kind: str) -> str:
    if kind in ("pct", "pct0"):
        return f"{v * 100:.1f} %"
    return f"{v:.2f}"


_COLORS = ("var(--brand)", "var(--warn)", "var(--pos)", "var(--text-3)")


def line_svg(block: dict, width: int = 640, height: int = 230) -> Markup:
    xs, series = block["x"], block["series"]
    if len(xs) < 2 or not series:
        return Markup("")
    left, right, top, bottom = 56, 12, 12, 34
    ys = [v for s in series for v in s["y"]] + (block["band"]["lo"] + block["band"]["hi"] if block.get("band") else [])
    lo, hi = _axis(ys)
    kind = block.get("y_kind", "num2")

    def px(i):
        return left + (width - left - right) * i / (len(xs) - 1)

    def py(v):
        return top + (height - top - bottom) * (1 - (v - lo) / (hi - lo))

    parts = [f'<svg class="earn-chart" viewBox="0 0 {width} {height}" role="img" aria-label="{escape(block.get("title", ""))}">']
    for k in range(5):
        v = lo + (hi - lo) * k / 4
        parts.append(f'<line x1="{left}" x2="{width - right}" y1="{py(v):.1f}" y2="{py(v):.1f}" stroke="var(--chart-grid)" stroke-width="1"/>'
                     f'<text x="{left - 6}" y="{py(v) + 4:.1f}" text-anchor="end" class="earn-tick">{escape(_tick(v, kind))}</text>')
    if lo < 0 < hi:
        parts.append(f'<line x1="{left}" x2="{width - right}" y1="{py(0):.1f}" y2="{py(0):.1f}" stroke="var(--line-strong)" stroke-width="1.2"/>')
    step = max(len(xs) // 8, 1)
    for i in range(0, len(xs), step):
        parts.append(f'<text x="{px(i):.1f}" y="{height - 14}" text-anchor="middle" class="earn-tick">{escape(str(xs[i]))}</text>')
    if block.get("x_label"):
        parts.append(f'<text x="{(left + width - right) / 2:.1f}" y="{height - 2}" text-anchor="middle" class="earn-tick">{escape(block["x_label"])}</text>')
    band = block.get("band")
    if band and len(band["lo"]) == len(xs):
        up = " ".join(f"{px(i):.1f},{py(v):.1f}" for i, v in enumerate(band["hi"]))
        down = " ".join(f"{px(i):.1f},{py(v):.1f}" for i, v in reversed(list(enumerate(band["lo"]))))
        parts.append(f'<polygon points="{up} {down}" fill="var(--brand)" opacity="0.14"/>')
    for n, s in enumerate(series):
        pts = " ".join(f"{px(i):.1f},{py(v):.1f}" for i, v in enumerate(s["y"]) if _num(v))
        dash = ' stroke-dasharray="4 3"' if n > 0 and s["name"] in ("parfaite",) else ""
        parts.append(f'<polyline points="{pts}" fill="none" stroke="{_COLORS[min(n, 3)]}" stroke-width="2"{dash}/>')
    parts.append("</svg>")
    legend = "".join(f'<span class="earn-legend"><i style="background:{_COLORS[min(n, 3)]}"></i>{escape(s["name"])}</span>' for n, s in enumerate(series))
    return Markup("".join(parts) + f'<div class="earn-legend-row">{legend}</div>')


def bars_svg(block: dict, width: int = 640) -> Markup:
    labels, values, kind = block["labels"], block["values"], block.get("kind", "num2")
    pairs = [(label, v) for label, v in zip(labels, values, strict=True) if _num(v)][:24]
    if not pairs:
        return Markup("")
    lo, hi = _axis([0.0] + [v for _, v in pairs], pad=0.05)
    row_h, label_w = 22, 170
    height = row_h * len(pairs) + 8

    def px(v):
        return label_w + (width - label_w - 70) * (v - lo) / (hi - lo)

    parts = [f'<svg class="earn-chart" viewBox="0 0 {width} {height}" role="img" aria-label="{escape(block.get("title", ""))}">']
    zero = px(0)
    for k, (label, v) in enumerate(pairs):
        y = 4 + k * row_h
        x0, x1 = min(zero, px(v)), max(zero, px(v))
        color = "var(--pos)" if v >= 0 else "var(--neg)"
        parts.append(f'<text x="{label_w - 8}" y="{y + 14}" text-anchor="end" class="earn-tick">{escape(label[:26])}</text>'
                     f'<rect x="{x0:.1f}" y="{y + 3}" width="{max(x1 - x0, 1):.1f}" height="{row_h - 8}" fill="{color}" opacity="0.75"/>'
                     f'<text x="{x1 + 5:.1f}" y="{y + 14}" class="earn-tick">{escape(_tick(v, kind) if kind in ("pct", "pct0") else f"{v:.3f}")}</text>')
    parts.append(f'<line x1="{zero:.1f}" x2="{zero:.1f}" y1="0" y2="{height}" stroke="var(--line-strong)"/></svg>')
    return Markup("".join(parts))


def spark(values: list[float], width: int = 90, height: int = 22) -> Markup:
    """Mini-courbe de quelques réactions successives (signe par couleur)."""
    finite = [v for v in values if _num(v)]
    if len(finite) < 2:
        return _DASH
    lo, hi = _axis(finite, 0.15)
    pts = " ".join(f"{2 + (width - 4) * i / (len(finite) - 1):.1f},{2 + (height - 4) * (1 - (v - lo) / (hi - lo)):.1f}" for i, v in enumerate(finite))
    return Markup(f'<svg class="earn-spark" viewBox="0 0 {width} {height}" aria-hidden="true"><polyline points="{pts}" fill="none" stroke="var(--brand)" stroke-width="1.6"/></svg>')


MAX_SURPRISE_EVENTS = 20


def _both(h: dict) -> bool:
    return _num(h.get("surprise_pct")) and _num(h.get("car"))


def surprise_agreement(history: list[dict]) -> tuple[int, int]:
    """(annonces où la réaction a suivi le sens de la surprise, annonces où les deux sont connues et non nulles), sur les annonces dessinées."""
    known = [h for h in history[:MAX_SURPRISE_EVENTS] if _both(h) and h["surprise_pct"] and h["car"]]
    return sum((h["surprise_pct"] > 0) == (h["car"] > 0) for h in known), len(known)


def surprise_reaction_svg(history: list[dict], labels: dict, width: int = 640) -> Markup:
    """Surprise de BPA (haut) et réaction du cours (bas), une colonne par annonce, de la plus ancienne à la plus récente (AF42).

    Deux échelles sur un même axe feraient croire à un lien selon le réglage choisi : les deux mesures partagent les colonnes, chacune garde son
    échelle. Une surprise extrême (BPA attendu proche de zéro) est coupée à 3 fois la surprise médiane et marquée d'une pointe."""
    rows = list(reversed(history[:MAX_SURPRISE_EVENTS]))                      # `history` est du plus récent au plus ancien
    sizes = sorted(abs(h["surprise_pct"]) for h in rows if _num(h.get("surprise_pct")))
    if not sizes:
        return Markup("")
    left, right, panel, gap = 60, 12, 92, 26
    height = 2 * panel + gap + 26
    col = (width - left - right) / len(rows)
    median = sizes[len(sizes) // 2]
    s_max = min(sizes[-1], 3 * median) if median else sizes[-1]
    r_max = max((abs(h["car"]) for h in rows if _num(h.get("car"))), default=0)
    parts = [f'<svg class="earn-chart" viewBox="0 0 {width} {height}" role="img" aria-label="{escape(labels["title"])}">']
    for top, bound, text, name in ((0, s_max, f"{s_max:.0f} %", labels["surprise"]), (panel + gap, r_max, f"{r_max * 100:.0f} %", labels["reaction"])):
        mid = top + panel / 2 + 8
        parts.append(f'<text x="{left}" y="{top + 11}" class="earn-tick">{escape(name)}</text>'
                     f'<line x1="{left}" x2="{width - right}" y1="{mid:.1f}" y2="{mid:.1f}" stroke="var(--line-strong)"/>')
        if bound:
            parts.append(f'<text x="{left - 6}" y="{mid - 26:.1f}" text-anchor="end" class="earn-tick">+{text}</text>'
                         f'<text x="{left - 6}" y="{mid + 34:.1f}" text-anchor="end" class="earn-tick">−{text}</text>')

    def bar(x: float, top: float, value: float, bound: float, part: str) -> str:
        mid = top + panel / 2 + 8
        cut = abs(value) > bound
        h = max(34 * min(abs(value), bound) / bound, 1) if bound else 1
        w = min(col * 0.6, 24)
        y = mid - h if value >= 0 else mid
        out = (f'<rect data-part="{part}" x="{x - w / 2:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" '
               f'fill="var(--{"pos" if value >= 0 else "neg"})" opacity="0.8"/>')
        if cut:
            tip, base = (y - 6, y - 1) if value >= 0 else (y + h + 6, y + h + 1)
            out += (f'<path data-cut="1" d="M{x - 4:.1f} {base:.1f}L{x + 4:.1f} {base:.1f}L{x:.1f} {tip:.1f}Z" '
                    f'fill="var(--{"pos" if value >= 0 else "neg"})"/>')
        return out

    step = max(1, math.ceil(len(rows) / 8))
    for k, h in enumerate(rows):
        x = left + col * (k + 0.5)
        s = float(h["surprise_pct"]) if _num(h.get("surprise_pct")) else None
        r = float(h["car"]) if _num(h.get("car")) else None
        s_text = f"{s:+.1f} %" if s is not None else "—"
        r_text = f"{r * 100:+.2f} %" if r is not None else "—"
        parts.append(f'<g><title>{escape(h["ann_date"])} · {escape(labels["surprise"])} {s_text} · {escape(labels["reaction"])} {r_text}</title>'
                     f'<rect x="{left + col * k:.1f}" y="0" width="{col:.1f}" height="{height - 20}" fill="transparent"/>')
        if s is not None:
            parts.append(bar(x, 0, s, s_max, "surprise"))
        if r is not None:
            parts.append(bar(x, panel + gap, r, r_max, "reaction"))
        if (len(rows) - 1 - k) % step == 0:
            parts.append(f'<text x="{x:.1f}" y="{height - 6}" text-anchor="middle" class="earn-tick">{escape(h["ann_date"][:7])}</text>')
        parts.append("</g>")
    parts.append("</svg>")
    return Markup("".join(parts))
