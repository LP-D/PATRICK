"""Frise des champions d'une cible (D26) : qui a tenu le titre, de quand à quand, pour chaque horizon.

Le champion en titre est dans `champion` (avec `promoted_at`) ; chaque champion détrôné est archivé dans `model_archive` avec le rôle
`replaced_champion` et la date de sa défaite (`decided_at`). Son règne commençait à la défaite du précédent (le successeur est promu dans
le même duel) ; le premier règne connu commence à la fin de son run. Lecture seule.

D41 (200 idées, 2026-12-07) : chaque remplacement porte aussi son critère (`criterion`), l'écart de score au moment du duel (`gap`,
challenger − champion, dans le sens où plus haut est meilleur), le test de DeLong enregistré avec le duel (`delong_p`, informatif) et le
nombre de blocs indépendants du holdout (`n_blocks` ≈ séances / horizon). `noise` = True quand DeLong ne distingue pas les deux modèles
(p ≥ `NOISE_ALPHA`) : le remplacement s'est joué sur un écart que le holdout ne permet pas de trancher (correction 27).

A35 (2026-12-08) : `beats_linear` dit si le modèle du règne battait, quand il a pris le titre, la régression logistique rejouée avec sa
configuration sur le même holdout (`duel_outcome.beats_linear`, migration 0065) ; None quand la mesure n'existe pas (duel antérieur).
"""
from __future__ import annotations

import datetime as dt
import json
import sqlite3

import numpy as np

NOISE_ALPHA = 0.05


def _parse(text: str | None) -> dt.datetime | None:
    if not text:
        return None
    try:
        return dt.datetime.fromisoformat(str(text).replace("Z", "+00:00").replace(" ", "T")).replace(tzinfo=None)
    except ValueError:
        return None


def history(conn: sqlite3.Connection, target: str, now: dt.datetime | None = None) -> dict[int, list[dict]]:
    """`{horizon: [règne, ...]}` du plus ancien au plus récent ; un règne = `run_id`, `algo`, `start`, `end` (None = en titre), `days`,
    `current`, `lost_by` (règle du duel qui l'a détrôné, si connue) et le détail du duel (`duel_detail`)."""
    now = (now or dt.datetime.now(dt.UTC)).astimezone(dt.UTC).replace(tzinfo=None)      # les dates de la base sont en UTC sans fuseau
    out: dict[int, list[dict]] = {}
    rows = conn.execute(
        "SELECT horizon, run_id, algo, decided_at, run_finished_at, duel_json FROM model_archive "
        "WHERE target = ? AND role = 'replaced_champion' ORDER BY horizon, decided_at, archive_id", (target,)).fetchall()
    for horizon, run_id, algo, decided_at, finished_at, duel_json in rows:
        reigns = out.setdefault(int(horizon), [])
        start = _parse(reigns[-1]["end_raw"]) if reigns else _parse(finished_at)
        duel = None
        if duel_json:
            try:
                duel = json.loads(duel_json) or {}
            except ValueError:
                duel = None
        reigns.append({"run_id": run_id, "algo": algo, "start_raw": start.isoformat(sep=" ") if start else None, "end_raw": decided_at,
                       "current": False, "lost_by": (duel or {}).get("rule"), **duel_detail(duel, int(horizon))})
    for horizon, run_id, promoted_at, reason, algo in conn.execute(
            "SELECT c.horizon, c.run_id, c.promoted_at, c.reason, t.algo FROM champion c LEFT JOIN trial t ON t.trial_id = c.trial_id "
            "WHERE c.target = ? ORDER BY c.horizon", (target,)):
        out.setdefault(int(horizon), []).append({"run_id": run_id, "algo": algo, "start_raw": promoted_at, "end_raw": None,
                                                  "current": True, "lost_by": None, "reason": reason, **duel_detail(None, int(horizon))})
    linear = beats_linear(conn, [r["run_id"] for reigns in out.values() for r in reigns])
    for reigns in out.values():
        for r in reigns:
            r["beats_linear"] = linear.get(r["run_id"])
            start, end = _parse(r.pop("start_raw")), _parse(r.pop("end_raw"))
            r["start"] = start.date().isoformat() if start else None
            r["end"] = end.date().isoformat() if end else None
            r["days"] = max(0, ((end or now) - start).days) if start else None
    return dict(sorted(out.items()))


def beats_linear(conn: sqlite3.Connection, run_ids: list[str]) -> dict[str, bool]:
    """`{run_id: le modèle battait la référence logistique quand il a pris le titre}` (A35), pour les runs qui ont la mesure."""
    if not run_ids:
        return {}
    try:
        rows = conn.execute(
            f"SELECT run_id, beats_linear FROM duel_outcome WHERE run_id IN ({','.join('?' * len(run_ids))}) "
            "AND decision IN ('promoted_first', 'challenger_wins') AND beats_linear IS NOT NULL ORDER BY duel_id", list(run_ids)).fetchall()
    except sqlite3.Error:            # base sans `duel_outcome` ou pas encore migrée (0065)
        return {}
    return {run_id: bool(flag) for run_id, flag in rows}


def duel_detail(duel: dict | None, horizon: int) -> dict:
    """Ce que le duel enregistré dit du remplacement (D41) : critère, écart, DeLong et blocs indépendants. Valeurs None si inconnues."""
    out = {"criterion": None, "gap": None, "delong_p": None, "n_blocks": None, "noise": None, "live_override": False,
           "shadow_live_p": None}
    if not duel:
        return out
    out["criterion"] = duel.get("criterion")
    if duel.get("criterion") == "live_mcnemar":                   # ADR 0038 : détrôné par son ombre, meilleure en réel
        p_live = (duel.get("shadow_record") or {}).get("p_value")
        out["shadow_live_p"] = float(p_live) if isinstance(p_live, (int, float)) else float("nan")
        return out
    out["live_override"] = bool(duel.get("champion_live") and (duel.get("champion_live") or {}).get("failing")
                                and str(duel.get("rule", "")).startswith("champion clearly below chance"))
    chal, champ = duel.get("challenger_score"), duel.get("champion_score")
    if isinstance(chal, (int, float)) and isinstance(champ, (int, float)):
        out["gap"] = float(chal) - float(champ)
    start, end = duel.get("holdout_start"), duel.get("holdout_end")
    if start and end:
        try:
            sessions = int(np.busday_count(str(start)[:10], str(end)[:10])) + 1
            out["n_blocks"] = max(1, sessions // max(1, int(horizon)))
        except ValueError:
            pass
    delong = duel.get("delong") or {}
    p = delong.get("p_value")
    if isinstance(p, (int, float)) and np.isfinite(p):
        out["delong_p"] = float(p)
        out["noise"] = bool(p >= NOISE_ALPHA)
    return out


def noise_summary(reigns: list[dict]) -> dict:
    """Remplacements d'un horizon : combien ont été testés par DeLong et combien se sont joués dans le bruit."""
    replaced = [r for r in reigns if not r.get("current")]
    tested = [r for r in replaced if r.get("noise") is not None]
    return {"replaced": len(replaced), "tested": len(tested), "noise": sum(1 for r in tested if r["noise"])}
