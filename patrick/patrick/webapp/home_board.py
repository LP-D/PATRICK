"""Tuiles de tête de la Synthèse (refonte v5, ADR 0039) : la courbe des bonnes directions en réel et la carte des signaux du jour.

Aucun calcul statistique ici : les deux tuiles relisent le tableau du suivi réel (`tracking/live_board.py`, mémorisé par
`cached_views.LIVE_BOARD`) et les paires significatives du signal regroupé (`tracking/pooled_signal.py`). Ce module ne fait que le choix
des cibles montrées et la géométrie de la carte."""
from __future__ import annotations

from patrick.webapp.fund_visuals import squarify

MAX_TILES = 48                      # au-delà, une case ne porte plus son nom
HEAD_SHARE = 0.11                   # part de la hauteur de la carte réservée au nom de la classe
MAP_W, MAP_H = 1000.0, 560.0        # repère de calcul : les cases sont ensuite exprimées en pourcentages


def weekly_series(board: dict) -> dict:
    """Courbe hebdomadaire : bonnes directions, intervalle à 95 %, et la meilleure stratégie sans modèle (« toujours hausse » ou
    « toujours baisse », la plus forte des deux, semaine par semaine)."""
    weeks = [w for w in board.get("by_week", []) if w.get("rate") is not None]
    return {"weeks": [w["key"] for w in weeks], "n": [w["n"] for w in weeks], "rate": [w["rate"] for w in weeks],
            "low": [w["ci_low"] for w in weeks], "high": [w["ci_high"] for w in weeks],
            "naive": [max(w["up_rate"], 1 - w["up_rate"]) for w in weeks]}


def proven_pairs(pooled_rows: list[dict]) -> set[tuple[str, int]]:
    """Couples (cible, horizon) dont l'AUC regroupée dépasse le hasard après correction de Benjamini-Hochberg."""
    return {(r["target"], int(r["horizon"])) for r in pooled_rows if r.get("significant")}


def signal_map(consensus: list[dict], proven: set[tuple[str, int]], max_tiles: int = MAX_TILES) -> dict:
    """Carte des signaux du jour, par classe d'actifs. Surface d'une case : nombre d'horizons suivis pour la cible. `proven` : au moins un
    de ces horizons bat le hasard -- le gabarit ne colore que ces cases-là, une conviction sans signal démontré reste grise.
    Les cibles au signal démontré passent d'abord, puis les avis les plus tranchés."""
    rows = [{**c, "proven": any((c["target"], int(h)) in proven for h in c["horizons"])} for c in consensus]
    rows.sort(key=lambda c: (not c["proven"], -abs(c["score"] - 0.5), c["target"]))
    kept = rows[:max_tiles]
    by_class: dict[str, list[dict]] = {}
    for c in kept:
        by_class.setdefault(c["asset_class"], []).append(c)
    ordered = sorted(by_class.items(), key=lambda kv: (-sum(c["n_horizons"] for c in kv[1]), kv[0]))
    rects = squarify([float(sum(c["n_horizons"] for c in items)) for _, items in ordered], 0.0, 0.0, MAP_W, MAP_H)
    groups = []
    for (key, items), (gx, gy, gw, gh) in zip(ordered, rects, strict=True):
        items = sorted(items, key=lambda c: (-c["n_horizons"], not c["proven"], -abs(c["score"] - 0.5), c["target"]))
        body = max(gh - HEAD_SHARE * MAP_H, 1.0)
        tiles = [{**c, "strength": round(min(abs(c["score"] - 0.5) / 0.25, 1.0), 2), "box": _box(x, y, w, h, gw, body)}
                 for c, (x, y, w, h) in zip(items, squarify([float(c["n_horizons"]) for c in items], 0.0, 0.0, gw, body), strict=True)]
        groups.append({"key": key, "box": _box(gx, gy, gw, gh, MAP_W, MAP_H), "tiles": tiles})
    return {"groups": groups, "n_shown": len(kept), "n_total": len(rows), "n_proven": sum(1 for c in rows if c["proven"])}


def _box(x: float, y: float, w: float, h: float, total_w: float, total_h: float) -> str:
    """Position d'une case, en pourcentages de son cadre (déclarations CSS calculées par les données)."""
    return (f"left:{x / total_w * 100:.2f}%;top:{y / total_h * 100:.2f}%;"
            f"width:{w / total_w * 100:.2f}%;height:{h / total_h * 100:.2f}%")
