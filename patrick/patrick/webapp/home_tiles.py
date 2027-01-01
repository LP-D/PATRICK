"""Tuiles « au jour le jour » de la Synthèse (demande du 18/12/2026) : ce qui s'est passé depuis la veille et quoi lancer ensuite.

- `fund_day` : la dernière séance de chaque catégorie de fonds, lue dans la vue en cache des fonds (`cached_views.FUND_OVERVIEW`) ; une
  catégorie à la fois, jamais un total qui mélangerait un capital virtuel et un fonds réel (`fund/service.py::overview`) ;
- `last_run` : le dernier lancement fini sur ce PC (résumé du téléphone) ;
- `journal` : les dernières 24 heures (lancements terminés, nouveaux champions, erreurs) et l'état de la passe de prédictions ;
- `advice` : le résumé du lot « runs conseillés » (`launch_batches.recommended`), calculé en tâche de fond (`cached_views.LAUNCH_ADVICE`).

Rien n'est calculé à l'ouverture de la page : chaque tuile est un fragment chargé après le cadre, qui lit un cache ou quelques lignes de la base.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta

from patrick.core.clock import parse_utc, utc_now

JOURNAL_HOURS = 24
JOURNAL_EVENTS = 6
ADVICE_SHOWN = 5
NEW_CHAMPION = ("challenger_wins", "promoted_first")


def _local(stamp: str | None) -> str:
    """Horodatage UTC de la base (`datetime('now')` ou ISO) -> « JJ/MM HH:MM » à l'heure de ce PC ; "" s'il est illisible."""
    if not stamp:
        return ""
    try:
        return parse_utc(str(stamp).replace(" ", "T")).astimezone().strftime("%d/%m %H:%M")
    except (TypeError, ValueError):
        return ""


# ---------------------------------------------------------------------------------------------------------------------- fonds

def _last_two(series: list[dict]) -> tuple[dict, dict] | None:
    points = [p for p in series or [] if p.get("nav") is not None]
    return (points[-2], points[-1]) if len(points) >= 2 else None


def fund_day(overview: dict | None) -> list[dict]:
    """Une ligne par catégorie de fonds non vide : `category`, `date` (la dernière séance de la catégorie, ISO ; `day` : JJ/MM), `delta` (variation de la valeur, en
    devise de base), `pct` (rapportée à la valeur de la veille), `n` (stratégies qui ont coté ce jour-là), `pnl` / `pnl_pct` (P&L net de la catégorie depuis le départ), `best` / `worst` (`name`, `pct`).
    Une stratégie dont la dernière valeur date d'avant la séance de la catégorie n'y entre pas (elle n'a pas bougé ce jour-là)."""
    out = []
    for cat in (overview or {}).get("categories") or []:
        moves = []
        for group in cat.get("groups") or []:
            for snap in group.get("strategies") or []:
                pair = _last_two(snap.get("series"))
                if pair is None:
                    continue
                before, last = pair
                moves.append({"name": (snap.get("strategy") or {}).get("name") or "", "date": last["t"], "before": float(before["nav"]),
                              "delta": float(last["nav"]) - float(before["nav"])})
        if not moves:
            continue
        day = max(m["date"] for m in moves)
        today = [m for m in moves if m["date"] == day]
        base = sum(m["before"] for m in today)
        for m in today:
            m["pct"] = m["delta"] / m["before"] if m["before"] else None
        ranked = sorted((m for m in today if m["pct"] is not None), key=lambda m: m["pct"])
        delta = sum(m["delta"] for m in today)
        out.append({"category": cat.get("category"), "date": day, "day": f"{day[8:10]}/{day[5:7]}", "delta": delta, "pct": delta / base if base else None, "n": len(today),
                    "pnl": (cat.get("fund") or {}).get("pnl"), "pnl_pct": (cat.get("fund") or {}).get("pnl_pct"),
                    "best": {"name": ranked[-1]["name"], "pct": ranked[-1]["pct"]} if len(ranked) > 1 else None,
                    "worst": {"name": ranked[0]["name"], "pct": ranked[0]["pct"]} if len(ranked) > 1 else None})
    return out


# ---------------------------------------------------------------------------------------------------------------------- dernier run

def last_run(conn: sqlite3.Connection) -> dict | None:
    """Le dernier lancement fini sur CE PC (`target`, `horizons`, `family`, `status` done|error, `at` en UTC). Un job reçu d'un autre PC n'a pas
    de `worker_pid` (`sync/merge.py`) ; un arrêt à la main n'est pas un résultat."""
    from patrick.tracking import data_health

    for status, cfg_json, finished_at, error in conn.execute(
            "SELECT status, config_json, finished_at, error FROM job WHERE status IN ('done', 'error') AND finished_at IS NOT NULL "
            "AND worker_pid IS NOT NULL AND phase != 'deleted' ORDER BY finished_at DESC"):
        if status == "error" and data_health.classify_error(error)[0] == "stopped":
            continue
        target, horizons, family = _label(cfg_json)
        return {"target": target, "horizons": horizons, "family": family, "status": status,
                "at": parse_utc(str(finished_at).replace(" ", "T")).isoformat(timespec="seconds")}
    return None


# ---------------------------------------------------------------------------------------------------------------------- journal

def _label(cfg_json: str | None) -> tuple[str, list[int], str]:
    try:
        cfg = json.loads(cfg_json or "{}")
    except (TypeError, ValueError):
        cfg = {}
    cfg = cfg if isinstance(cfg, dict) else {}
    obj = cfg.get("objective") if isinstance(cfg.get("objective"), dict) else {}
    horizons = [int(h) for h in obj.get("horizons") or [] if isinstance(h, int | float)]
    return str(obj.get("target_symbol") or ""), horizons, "rl" if cfg.get("kind") == "rl" else "ml"


def journal(conn: sqlite3.Connection, now: datetime | None = None, hours: int = JOURNAL_HOURS, limit: int = JOURNAL_EVENTS) -> dict:
    """Les `hours` dernières heures : `n_done` / `n_error` (lancements terminés / en erreur), `n_new_champions` (duels gagnés ou premiers
    modèles d'une cellule), `events` (les `limit` plus récents : `kind` done|error, `at` à l'heure de ce PC, `target`, `horizons`, `family`,
    `href`, `won` / `judged` pour un lancement terminé, `cause` (`data_health.classify_error`) et `error` (première ligne) pour un échec ;
    un lancement arrêté à la main n'est pas une erreur)."""
    from patrick.tracking import data_health

    since = ((now or utc_now()).astimezone(UTC) - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")
    rows = conn.execute(
        "SELECT job_id, status, config_json, finished_at, error FROM job WHERE finished_at >= ? AND status IN ('done', 'error') "
        "ORDER BY finished_at DESC", (since,)).fetchall()
    duels: dict[str, list[str]] = {}
    try:
        for job_id, decision in conn.execute("SELECT job_id, decision FROM duel_outcome WHERE decided_at >= ? AND job_id IS NOT NULL", (since,)):
            duels.setdefault(job_id, []).append(decision)
        n_new = conn.execute(f"SELECT COUNT(*) FROM duel_outcome WHERE decided_at >= ? AND decision IN ({','.join('?' * len(NEW_CHAMPION))})",
                             (since, *NEW_CHAMPION)).fetchone()[0]
    except sqlite3.OperationalError:            # base pas encore migrée
        n_new = 0
    events: list[dict] = []
    n_done = n_error = 0
    for job_id, status, cfg_json, finished_at, error in rows:
        cause = data_health.classify_error(error)[0] if status == "error" else ""
        if cause == "stopped":
            continue
        n_done += status == "done"
        n_error += status == "error"
        if len(events) >= limit:
            continue
        target, horizons, family = _label(cfg_json)
        decisions = duels.get(job_id) or []
        events.append({"kind": status, "at": _local(finished_at), "target": target, "horizons": horizons, "family": family,
                       "href": f"/runs/{job_id}", "won": sum(d in NEW_CHAMPION for d in decisions), "judged": len(decisions),
                       "cause": cause, "error": ((error or "").strip().splitlines() or [""])[0][:140] if status == "error" else ""})
    return {"hours": hours, "n_done": n_done, "n_error": n_error, "n_new_champions": int(n_new or 0), "events": events}


def predictions_pass(state: dict | None) -> dict | None:
    """L'état de la passe de prédictions (`live/refresh.py::read_pass_state`) : `running` (+ `since`), et la dernière passe complète
    (`finished`, `done`, `failed`, `judged`, `judged_right`) ; None sans marqueur."""
    if not state:
        return None
    return {"running": bool(state.get("running")), "since": _local(state.get("started_at")), "finished": _local(state.get("finished_at")),
            "done": state.get("done"), "failed": state.get("failed"), "judged": state.get("judged"), "judged_right": state.get("judged_right")}


# ---------------------------------------------------------------------------------------------------------------------- conseils

def advice(ranked: list[dict], batch_size: int, shown: int = ADVICE_SHOWN) -> dict:
    """Résumé du lot « runs conseillés » pour la Synthèse : `total` (cibles à relancer), `batch` (taille d'un clic), `worst` / `never` (dans le
    prochain lot : cibles aux pires résultats, jamais relancées), `minutes` (temps estimé du prochain lot), `items` (les `shown` premiers :
    `target`, `key`, `est_minutes`, `worst`, `signal`)."""
    batch = ranked[:batch_size]
    minutes = [float(i["est_minutes"]) for i in batch if i.get("est_minutes") is not None]
    return {"total": len(ranked), "batch": len(batch), "worst": sum(1 for i in batch if i.get("worst")),
            "never": sum(1 for i in batch if not i.get("relaunched")), "minutes": round(sum(minutes)) if minutes else None,
            "items": [{"target": i["target"], "key": i["key"], "est_minutes": i.get("est_minutes"), "worst": bool(i.get("worst")),
                       "signal": i.get("signal")} for i in ranked[:shown]]}
