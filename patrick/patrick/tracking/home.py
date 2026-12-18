"""Synthèse (page d'accueil) : l'état de l'application en six chiffres et trois questions -- les données sont-elles saines, que
valent les modèles, que disent les signaux du jour -- avec, pour chacune, le lien vers la page qui détaille.

Tout est lu sans réseau et sans calcul de modèle ; aucun nombre n'est mis en cache.
"""
from __future__ import annotations

import html
import json
import sqlite3
from collections.abc import Collection
from datetime import timedelta

from patrick.config import defaults as D
from patrick.config.target_label import run_label, split_run_label
from patrick.config.targets import is_withdrawn_target
from patrick.core.clock import utc_now
from patrick.data.store import DataStore
from patrick.tracking import class_overview, data_health, relaunch_stats
from patrick.tracking import db as trackdb
from patrick.validation import metric_panel, suspicion

RECENT_DAYS = 14


def _median(values) -> float | None:
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    mid = len(vals) // 2
    return vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2


def panel_median(runs, attr: str = "panel", keys: tuple[str, ...] = metric_panel.PANEL_KEYS) -> dict[str, float | None]:
    """Médiane de chaque mesure du panneau (ADR 0023) sur les plis de test des runs donnés, chaque mesure sur les runs qui l'ont.
    `attr` / `keys` : `value_panel` / `VALUE_PANEL_KEYS` pour le panneau de la valeur exacte (ADR 0032)."""
    runs = list(runs)
    return {key: _median((r.get(attr) or {}).get(key) for r in runs) for key in keys}


def recent_failures(failures: list[dict]) -> list[dict]:
    """Parmi `data_health.failures`, ceux des `RECENT_DAYS` derniers jours hors runs arrêtés à la main : le nombre de la ligne « échecs »
    de la synthèse, et la liste de sa page."""
    since = (utc_now() - timedelta(days=RECENT_DAYS)).strftime("%Y-%m-%d")
    return [f for f in failures if (f["at"] or "") >= since and f["kind"] not in ("stopped",)]


# -- ce qui demande encore une action (01/12/2026) ------------------------------------------------------------------------------------------
# Les lignes « À faire » comptaient tout l'historique : 29 échecs dont 22 déjà refaits depuis, 583 runs suspects dont 362 sur des cibles macro
# retirées (rien à relancer) et 65 déjà remplacés par un run sain. Une ligne ne compte plus que ce qui attend vraiment une action ; les pages
# `/a-faire/...` gardent la liste complète, avec l'état de chaque ligne.

def _cfg(raw: str | None) -> dict:
    try:
        cfg = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return cfg if isinstance(cfg, dict) else {}


def _job_label(cfg: dict) -> str:
    obj = cfg.get("objective") or {}
    return run_label(obj.get("target_symbol") or "", obj.get("target_kind") or "raw", obj.get("benchmark"), obj.get("task") or "direction")


def pending_work(conn: sqlite3.Connection) -> dict[str, set]:
    """`{"pairs": {(étiquette, horizon)}, "rl": {symbole}}` des jobs en file ou en cours : ce qui est déjà relancé."""
    pairs: set[tuple[str, int]] = set()
    rl: set[str] = set()
    for (raw,) in conn.execute("SELECT config_json FROM job WHERE status IN ('queued', 'running')"):
        cfg = _cfg(raw)
        if cfg.get("kind") == "rl":
            rl.add((cfg.get("objective") or {}).get("target_symbol") or "")
            continue
        label = _job_label(cfg)
        pairs.update((label, int(h)) for h in (cfg.get("objective") or {}).get("horizons") or [])
    return {"pairs": pairs, "rl": rl}


def _redone_after(conn: sqlite3.Connection, label: str, horizons, since: str) -> bool:
    """Un run terminé ou en cours, commencé après `since`, couvre chaque horizon de `label`."""
    horizons = [int(h) for h in horizons]
    return bool(horizons) and all(conn.execute(
        "SELECT 1 FROM run WHERE target = ? AND horizon = ? AND status IN ('done', 'running') AND started_at > ? LIMIT 1",
        (label, h, since)).fetchone() for h in horizons)


# -- une relance jugée compte comme faite (18/12/2026) --------------------------------------------------------------------------------------
# Un challenger battu au duel est élagué (`pipeline/champion_duel.py`), battu de peu il devient une ombre au statut « failed » : la table `run`
# ne le montre plus comme un run terminé. Les lignes « À faire » ne lisaient qu'elle, et une relance faite puis jugée laissait l'échec ou le run
# suspect compté indéfiniment. L'issue de chaque duel reste dans `duel_outcome` (migration 0051) : on lit un lancement par son duel, jamais
# par ses runs.

def judged_duels(conn: sqlite3.Connection) -> dict[tuple[str, int], list[tuple[str, str, str]]]:
    """`{(étiquette, horizon): [(jugé le, run, issue), ...]}` des duels joués jusqu'au bout (une panne de duel n'en est pas un)."""
    try:
        rows = conn.execute("SELECT target, horizon, decided_at, run_id, decision FROM duel_outcome WHERE decision != 'error'").fetchall()
    except sqlite3.OperationalError:            # base pas encore migrée
        return {}
    out: dict[tuple[str, int], list[tuple[str, str, str]]] = {}
    for target, horizon, at, run_id, decision in rows:
        out.setdefault((target, int(horizon)), []).append((at or "", run_id, decision))
    return out


def relaunch_outcome(judged: dict, label: str, horizon, since: str | None, exclude_run: str | None = None) -> str | None:
    """Issue du dernier duel joué sur (`label`, `horizon`) après `since` par un autre run que `exclude_run` (le run d'origine joue le sien à
    la fin de son propre entraînement) ; None si aucune relance n'a été jugée depuis."""
    best: tuple[str, str] | None = None
    for at, run_id, decision in judged.get((label, int(horizon)), ()):
        if at > (since or "") and run_id != exclude_run and (best is None or at > best[0]):
            best = (at, decision)
    return best[1] if best else None


def unresolved_failures(conn: sqlite3.Connection, failures: list[dict], pending: dict | None = None,
                        judged: dict | None = None) -> list[dict]:
    """Les échecs qui attendent encore une action : ni refaits depuis (un run plus récent couvre la même cible et les mêmes horizons, ou une
    relance a été jugée au duel sur chacun ; en renforcement, un run RL de la même cible terminé depuis), ni déjà relancés (job en file ou en
    cours sur la même cible et les mêmes horizons)."""
    pending = pending if pending is not None else pending_work(conn)
    judged = judged if judged is not None else judged_duels(conn)
    out = []
    for f in failures:
        run = conn.execute("SELECT target, horizon FROM run WHERE run_id = ?", (f["id"],)).fetchone()
        if run is not None:
            label, horizons = run[0], [int(run[1])]
        else:
            job = conn.execute("SELECT config_json FROM job WHERE job_id = ?", (f["id"],)).fetchone()
            cfg = _cfg(job[0] if job else None)
            if cfg.get("kind") == "rl":
                symbol = (cfg.get("objective") or {}).get("target_symbol") or f["target"]
                redone = conn.execute(
                    "SELECT 1 FROM job WHERE status = 'done' AND finished_at > ? AND json_extract(config_json, '$.kind') = 'rl' "
                    "AND json_extract(config_json, '$.objective.target_symbol') = ? LIMIT 1", (f["at"], symbol)).fetchone()
                if not redone and symbol not in pending["rl"]:
                    out.append(f)
                continue
            label, horizons = _job_label(cfg) or f["target"], (cfg.get("objective") or {}).get("horizons") or []
        if horizons and _redone_after(conn, label, horizons, f["at"]):
            continue
        if horizons and all(relaunch_outcome(judged, label, h, f["at"], f["id"]) for h in horizons):
            continue
        if horizons and all((label, int(h)) in pending["pairs"] for h in horizons):
            continue
        out.append(f)
    return out


def actionable_suspects(runs: list[dict], pending: dict, judged: dict | None = None, in_title: Collection[str] = ()) -> list[dict]:
    """Runs suspects qui attendent encore une action : pas sur une cible macro retirée (rien à relancer), pas remplacés depuis par un run sain
    sur la même cible et le même horizon, pas déjà relancés. Un run suspect qui n'est pas en titre (`in_title` : les runs champions) et dont la
    cellule a vu une relance jugée depuis (`judged`, `judged_duels`) est traité : la relance a eu lieu, même battue ou encore suspecte (alors
    la relancer telle quelle ne changerait rien, sa page la range « à lire »). Un champion suspect, lui, reste compté tant qu'il est en titre."""
    judged = judged or {}
    in_title = set(in_title)
    sane_latest: dict[tuple[str, int], str] = {}
    for r in runs:
        if r["status"] == "done" and not r.get("suspect"):
            key = (r["target"], int(r["horizon"] or 0))
            sane_latest[key] = max(sane_latest.get(key, ""), r.get("started_at") or "")
    out = []
    for r in runs:
        if r["status"] != "done" or not r.get("suspect"):
            continue
        if r["suspect"] == suspicion.MACRO_TARGET_REASON or is_withdrawn_target(split_run_label(r["target"])[0]):
            continue
        key = (r["target"], int(r["horizon"] or 0))
        if sane_latest.get(key, "") > (r.get("started_at") or "") or key in pending["pairs"]:
            continue
        if r["run_id"] not in in_title and relaunch_outcome(judged, html.unescape(r["target"]), key[1], r.get("started_at"), r["run_id"]):
            continue
        out.append(r)
    return out


def action_items(conn: sqlite3.Connection, n_recent_failures: int, n_suspect: int) -> list[dict]:
    """Ce qui demande une action maintenant, une ligne par sujet, avec la page où agir (ADR 0010) : échecs récents, runs suspects, file d'attente,
    champions de change d'avant la correction d'alignement. Une ligne sans objet n'apparaît pas."""
    items: list[dict] = []
    if n_recent_failures:
        items.append({"key": "failures", "n": n_recent_failures, "href": "/a-faire/failures", "level": "warning", "days": RECENT_DAYS})
    if n_suspect:
        items.append({"key": "suspect", "n": n_suspect, "href": "/a-faire/suspect", "level": "error"})
    queued = conn.execute("SELECT COUNT(*) FROM job WHERE status = 'queued'").fetchone()[0]
    running = conn.execute("SELECT COUNT(*) FROM job WHERE status = 'running'").fetchone()[0]
    if queued or running:
        items.append({"key": "queue", "n": queued, "running": running, "href": "/a-faire/queue", "level": "neutral"})
    pending = pending_work(conn)
    # devises (règle 1) et Asie (séries FRED du jour) ; un champion dont la relance est en file ou en cours n'attend plus d'action
    legacy = sum(1 for target, horizon, _run, _why in trackdb.legacy_alignment_champions(conn) if (target, int(horizon)) not in pending["pairs"])
    if legacy:
        items.append({"key": "fx_legacy", "n": legacy, "href": "/a-faire/fx_legacy", "level": "warning"})
    lost = relaunch_stats.lost_series(conn)
    if lost:
        items.append({"key": "inputs_lost", "n": sum(s["n_models"] for s in lost), "level": "error", "href": "/data-quality",
                      "series": ", ".join(f"{s['series']} ({s['n_models']})" for s in lost[:3]) + ("…" if len(lost) > 3 else "")})
    return sort_by_urgency(items)


URGENCY = {"error": 0, "warning": 1, "neutral": 2}
TOP_ACTIONS = 3


def sort_by_urgency(items: list[dict]) -> list[dict]:
    """D50 (200 idées, 2026-12-08) : l'accueil montre d'abord les `TOP_ACTIONS` lignes les plus urgentes -- erreurs, puis avertissements,
    puis le reste ; à urgence égale, la ligne qui touche le plus d'éléments d'abord (tri stable)."""
    return sorted(items, key=lambda a: (URGENCY.get(a.get("level", "neutral"), 3), -int(a.get("n") or 0)))


def home_summary(conn: sqlite3.Connection, groups: dict[str, list[tuple[str, str]]],
                 min_years: int = D.DEFAULT_MIN_HISTORY_YEARS, store: DataStore | None = None) -> dict:
    runs = trackdb.list_all_runs(conn, with_balance=False)          # ni la page ni les classes n'affichent la répartition haut / bas
    done = [r for r in runs if r["status"] == "done"]
    sane = [r for r in done if not r.get("suspect")]
    # Trois genres de modèles (`run_queries.list_run_index`) : la valeur exacte (`__val`, ADR 0029) faisait planter ce résumé (KeyError) dès
    # le premier run de valeur terminé -- l'instantané de l'accueil ne se rafraîchissait plus (constat du 2026-11-27).
    kinds = {"directional": {"n": 0, "panel": {}}, "alpha": {"n": 0, "panel": {}}, "value": {"n": 0, "panel": {}, "value_panel": {}}}
    for r in sane:
        kinds.setdefault(r["kind"], {"n": 0, "panel": {}})["n"] += 1
    for kind, k in kinds.items():
        k["panel"] = panel_median(r for r in sane if r["kind"] == kind)
    kinds["value"]["value_panel"] = panel_median((r for r in sane if r["kind"] == "value"), "value_panel", metric_panel.VALUE_PANEL_KEYS)

    failures = data_health.failures(conn)
    pending = pending_work(conn)
    judged = judged_duels(conn)
    recent = unresolved_failures(conn, recent_failures(failures), pending, judged)
    in_title = {run_id for (run_id,) in conn.execute("SELECT run_id FROM champion")}
    actionable = actionable_suspects(runs, pending, judged, in_title)
    classes = class_overview.all_classes_summary(conn, groups, min_years, store, runs=runs)
    n_champions = conn.execute("SELECT COUNT(*) FROM champion").fetchone()[0]
    from patrick.tracking import pooled_signal

    return {
        "pooled": pooled_signal.summary(conn),
        "n_done": len(done), "n_sane": len(sane), "n_suspect": len(done) - len(sane), "n_champions": n_champions,
        "kinds": kinds, "panel_median": panel_median(sane),
        "n_failures": len(failures), "n_recent_failures": len(recent), "recent_days": RECENT_DAYS,
        "n_short": sum(c["n_short"] for c in classes), "n_targets": sum(c["n_targets"] for c in classes),
        "classes": classes, "min_years": min_years,
        "n_actionable_suspect": len(actionable),
        "actions": action_items(conn, len(recent), len(actionable)),
    }
