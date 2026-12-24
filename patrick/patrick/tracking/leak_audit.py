"""Audit de fuite (D34 des 200 idées, 2026-12-08) : quelles séries la garde anti-fuite (`data/alignment.py`) a retardées ou retirées,
pour quelles cibles, et pourquoi.

Source : les décisions déjà écrites à chaque run dans `data_quality_issue` (motif `alignement_temporel`, `db.add_alignment_issues`), une
ligne par série touchée et par instantané. Seul le DERNIER instantané de chaque cible compte (les décisions changent avec les données).
Quatre cas, lus dans le motif :
- `publication` : cible FRED publiée en différé, toute série de marché attend la même publication ;
- `alfred` : série FRED quotidienne connue après la clôture d'une cible qui ferme avant les États-Unis ;
- `audit` : corrélation de rang (Spearman) du rendement du jour de la série avec le rendement futur de la cible au-delà du seuil
  statistique ; la corrélation est relevée dans le motif.
- `unchecked` : colonne d'un fichier importé qui varie trop rarement pour être auditée ; gardée telle quelle, son délai saisi la protège seul.
Une série `retirée` l'est quand les retards d'audit n'ont pas suffi.
"""
from __future__ import annotations

import re
import sqlite3
from collections import defaultdict

REASON = "alignement_temporel"
_CORR = re.compile(r"corrélation de rang ([+-]?\d+[.,]\d+)")
_LAG = re.compile(r"retardée de (\d+) barre")


def target_of(snapshot_id: str) -> str | None:
    """`2026-12-08__raw_CAP.PA__48f67759d05a` -> `CAP.PA` (cible de l'instantané), None pour un autre format."""
    parts = str(snapshot_id).split("__")
    if len(parts) >= 3 and parts[1].startswith("raw_"):
        return "__".join(parts[1:-1])[4:]
    return None


def classify(detail: str) -> dict:
    """Mécanismes d'un motif (`publication`, `alfred`, `audit`), corrélations d'audit relevées, retard et retrait."""
    text = detail or ""
    corrs = [float(c.replace(",", ".")) for c in _CORR.findall(text)]
    lag = _LAG.search(text)
    return {"publication": "cible FRED publiée" in text, "alfred": "ALFRED" in text, "audit": bool(corrs), "corr": corrs,
            "max_abs_corr": max((abs(c) for c in corrs), default=None), "dropped": text.startswith("retirée"), "unchecked": text.startswith("non vérifiée"),
            "lag": int(lag.group(1)) if lag else 0}


def latest_rows(conn: sqlite3.Connection) -> dict[str, list[dict]]:
    """`{cible: [{series, detail, created_at, **classify}]}` pour le dernier instantané de chaque cible."""
    latest: dict[str, str] = {}
    rows = conn.execute("SELECT snapshot_id, series, detail, created_at FROM data_quality_issue WHERE reason = ? ORDER BY created_at",
                        (REASON,)).fetchall()
    for snapshot_id, _series, _detail, _created in rows:
        target = target_of(snapshot_id)
        if target is not None:
            latest[target] = snapshot_id                     # trié par date : le dernier l'emporte
    out: dict[str, list[dict]] = defaultdict(list)
    for snapshot_id, series, detail, created in rows:
        target = target_of(snapshot_id)
        if target is not None and latest.get(target) == snapshot_id:
            out[target].append({"series": series, "detail": detail, "created_at": created, **classify(detail)})
    return dict(out)


def overview(conn: sqlite3.Connection) -> dict:
    """Vue par série : `{series: [{series, n_targets, n_audit, n_alfred, n_publication, n_dropped, max_abs_corr, targets}], n_targets,
    n_series, by_mechanism}`, les séries triées par nombre de cibles touchées par l'audit puis par corrélation."""
    per_target = latest_rows(conn)
    agg: dict[str, dict] = {}
    for target, rows in per_target.items():
        for r in rows:
            a = agg.setdefault(r["series"], {"series": r["series"], "n_targets": 0, "n_audit": 0, "n_alfred": 0, "n_publication": 0,
                                             "n_dropped": 0, "n_unchecked": 0, "max_abs_corr": None, "targets": []})
            a["n_targets"] += 1
            a["n_audit"] += r["audit"]
            a["n_alfred"] += r["alfred"]
            a["n_publication"] += r["publication"]
            a["n_dropped"] += r["dropped"]
            a["n_unchecked"] += r["unchecked"]
            if r["max_abs_corr"] is not None:
                a["max_abs_corr"] = max(a["max_abs_corr"] or 0.0, r["max_abs_corr"])
            a["targets"].append(target)
    series = sorted(agg.values(), key=lambda a: (-a["n_audit"], -(a["max_abs_corr"] or 0.0), -a["n_targets"], a["series"]))
    for a in series:
        a["targets"] = sorted(a["targets"])
    flat = [r for rows in per_target.values() for r in rows]
    return {"series": series, "n_targets": len(per_target), "n_series": len(series), "targets": sorted(per_target),
            "by_mechanism": {"audit": sum(r["audit"] for r in flat), "alfred": sum(r["alfred"] for r in flat),
                             "publication": sum(r["publication"] for r in flat), "dropped": sum(r["dropped"] for r in flat),
                             "unchecked": sum(r["unchecked"] for r in flat)}}


def for_target(conn: sqlite3.Connection, target: str) -> list[dict]:
    """Les décisions du dernier instantané d'une cible, triées : retirées, puis audit (plus forte corrélation d'abord), puis règles."""
    rows = latest_rows(conn).get(target, [])
    return sorted(rows, key=lambda r: (not r["dropped"], not r["audit"], -(r["max_abs_corr"] or 0.0), r["series"]))
