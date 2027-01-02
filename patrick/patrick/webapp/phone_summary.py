"""Résumé de CE PC pour le widget iPhone : un petit fichier JSON que la tâche horaire (`sync auto`) pose dans le dossier partagé.

    patrick-telephone-<pc>.txt      fonds (P&L), run en cours ou dernier run fini, gros mouvements

Le widget lit les fichiers de tous les PC par le connecteur Google Drive de Claude. L'extension `.txt` : le connecteur lit du texte simple.
Chaque PC n'écrit que le sien, sous son nom final (le lecteur virtuel de Drive supporte mal les renommages, `sync/core.py`) ; un fichier lu
au milieu d'une écriture n'est pas un JSON valide, le lecteur garde alors l'ancien. Coupé au départ : `patrick sync setup --phone`.

Une partie en échec vaut None (« inconnu ») et sa raison est rendue à l'appelant ; elle n'empêche jamais les autres de partir."""
from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from patrick.core import settings as settings_mod
from patrick.core.clock import utc_now
from patrick.sync import core as sync_core
from patrick.tracking import db as trackdb
from patrick.tracking import jobs as jobs_db
from patrick.webapp import alerts, cached_views, home_tiles, instruments, run_manager

FORMAT = 1
PREFIX = "patrick-telephone-"
KEY_SYNC_PHONE = "sync_phone"
_FUND_KEYS = ("category", "date", "delta", "pct", "pnl", "pnl_pct")


def enabled() -> bool:
    return bool(settings_mod.load().get(KEY_SYNC_PHONE))


def _name(symbol: str | None) -> str:
    return instruments.name_of(symbol, "fr")


def _funds() -> list[dict]:
    cached_views.FUND_OVERVIEW.refresh_if_stale_sync()
    snap = cached_views.FUND_OVERVIEW.load()
    return [{key: day[key] for key in _FUND_KEYS} for day in home_tiles.fund_day(snap.value if snap else None)]


def _runs() -> dict:
    """`active` (None : rien ne tourne ; un job dont le worker a disparu ne tourne pas), `queued` et `last`, le dernier lancement fini ici."""
    conn = trackdb.connect()
    try:
        dead = {job_id for job_id, _resumes in jobs_db.dead_running_jobs(conn)}
        queued = len(jobs_db.list_queued_job_ids(conn))
        last = home_tiles.last_run(conn)
    finally:
        conn.close()
    view = run_manager.active_run()
    active = None
    if view is not None and view["id"] not in dead:
        active = {"target": _name(view["target"]), "kind": view["kind"], "paused": view["paused"], "pct": view["progress_pct"],
                  "remaining_s": view["estimated_remaining_s"]}
    return {"active": active, "queued": queued, "last": last and {**last, "target": _name(last["target"])}}


def _moves() -> list[dict]:
    alerts._compute_once()
    market = alerts.get_cached()
    if market["error"]:
        raise RuntimeError(market["error"])
    return [{"symbol": m["symbol"], "name": _name(m["symbol"]), "pct": m["pct"], "sigmas": m["sigmas"], "date": m["asof"]}
            for m in market["big_moves"]]


def build(now: datetime | None = None) -> tuple[dict, list[str]]:
    """Le résumé et les parties en échec (`« fonds : raison »`)."""
    problems: list[str] = []

    def part(label: str, compute: Callable[[], object]) -> object:
        try:
            return compute()
        except Exception as exc:  # noqa: BLE001 -- une partie en échec (fournisseur, base occupée) ne retient pas les autres
            problems.append(f"{label} : {exc}")
            return None

    summary = {"format": FORMAT, "pc": sync_core.pc_name(), "pilot": settings_mod.fund_pilot(),
               "funds": part("fonds", _funds), "runs": part("runs", _runs), "moves": part("gros mouvements", _moves)}
    return {**summary, "at": (now or utc_now()).isoformat(timespec="seconds")}, problems


def publish(folder: str) -> list[str]:
    """Écrit le résumé de ce PC dans le dossier partagé ; lignes pour le compte rendu du passage (vide : tout est parti)."""
    summary, problems = build()
    path = Path(folder) / f"{PREFIX}{summary['pc']}.txt"
    try:
        path.write_text(json.dumps(summary, ensure_ascii=False, indent=1, allow_nan=False), encoding="utf-8")
    except (OSError, ValueError) as exc:
        problems.append(f"fichier non écrit : {exc}")
    return [f"Résumé pour le téléphone, {problem}" for problem in problems]
