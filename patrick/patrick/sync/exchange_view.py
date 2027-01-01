"""Réglages > Partage : où en est l'échange avec les autres PC, lu sans toucher au dossier partagé (ADR 0047).

Tout vient de fichiers et de tables de CE PC, que chaque passage de `sync auto` tient à jour :

- dernier envoi et runs déjà partis : le cache de l'envoi (`sync_packets_cache.json`, ce que le partage a appris à ce PC) ;
- runs en attente : les runs finis de la base d'ici, moins ceux de ce cache (`packets.waiting_runs`) ;
- derniers lots reçus : la table `sync_received` ;
- motif d'un report : les derniers passages notés (`core.record_pass`) ;
- publication complète : `sync_state.json` (date de la dernière) et le réglage d'allègement.

Pourquoi pas `sync status` : il relit le partage (Google Drive : la base de 8 Go s'y ouvre quand elle a changé), compte les lignes de toutes
les tables (empreinte, dizaines de millions de prédictions) et, Drive arrêté, voyait un partage « vide ». Ici : aucune écriture, aucune
migration (base ouverte en lecture seule), et du dossier partagé on ne demande que s'il existe."""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from patrick.core import clock
from patrick.sync import champion_check, core, packets

RECENT_LOTS = 5
# Passages d'autres sortes (lancement, tâche horaire) pris ensemble : ceux notés moins de six heures avant le plus récent. Un report plus
# ancien d'une autre sorte ne dit plus rien de l'état actuel.
CURRENT_WINDOW = timedelta(hours=6)


def _parse(iso: str | None) -> datetime | None:
    if not iso:
        return None
    try:
        return clock.parse_utc(str(iso).replace(" ", "T"))
    except ValueError:
        return None


def when(iso: str | None, now: datetime) -> dict | None:
    """`{"at": "AAAA-MM-JJ HH:MM" à l'heure de ce PC, "age_min": minutes écoulées}` ; None sans date lisible."""
    moment = _parse(iso)
    if moment is None:
        return None
    return {"at": moment.astimezone().strftime("%Y-%m-%d %H:%M"), "age_min": max(0, int((now - moment).total_seconds() // 60))}


def _cache(folder: str) -> dict | None:
    """Le cache de l'envoi s'il décrit CE dossier partagé ; lu tel quel, jamais réécrit (le réécrire est le travail de l'envoi)."""
    try:
        data = json.loads(packets._cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("folder") != str(folder):
        return None
    return data


def _shared(cache: dict) -> packets.Shared | None:
    shared = packets.Shared()
    try:
        if cache.get("share"):
            shared.add(cache["share"])
        for info in (cache.get("packets") or {}).values():
            shared.add(info)
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    return shared


def job_origins() -> dict[str, str]:
    """`{job: PC qui l'a envoyé}` d'après le cache de l'envoi ; vide sans dossier partagé ou sans échange au fil de l'eau."""
    folder = core.configured_folder()
    cache = _cache(folder) if folder else None
    out: dict[str, str] = {}
    for rel, info in ((cache or {}).get("packets") or {}).items():
        if isinstance(info, dict):
            out.update(dict.fromkeys(info.get("jobs") or [], str(rel).partition("/")[0]))
    return out


def _last_sent(cache: dict, pc: str, now: datetime) -> tuple[dict | None, int]:
    """Dernier lot envoyé par ce PC (numéro, date, runs, travaux) et nombre de lots envoyés."""
    own = []
    for rel, info in (cache.get("packets") or {}).items():
        name, _, file = str(rel).partition("/")
        match = packets.NAME_RE.fullmatch(file)
        if name == pc and match and isinstance(info, dict):
            own.append((int(match[1]), info))
    if not own:
        return None, 0
    number, info = max(own, key=lambda item: item[0])
    return {"number": number, "when": when(info.get("created_at"), now), "runs": len(info.get("runs") or []),
            "jobs": len(info.get("jobs") or [])}, len(own)


def _connect_ro(db_path: str) -> sqlite3.Connection | None:
    if not os.path.exists(db_path):
        return None
    return sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)


def _waiting(conn: sqlite3.Connection, shared: packets.Shared, now: datetime) -> dict:
    runs = packets.waiting_runs(conn, "main", shared)
    oldest = None
    if runs:
        row = conn.execute("SELECT COALESCE(finished_at, started_at) FROM run WHERE run_id = ?", (runs[0],)).fetchone()
        oldest = when(row[0] if row else None, now)
    return {"runs": len(runs), "oldest": oldest}


def _received(conn: sqlite3.Connection, now: datetime) -> dict:
    try:
        rows = conn.execute("SELECT pc, number, runs, champions, received_at FROM sync_received "
                            "ORDER BY received_at DESC, number DESC LIMIT ?", (RECENT_LOTS,)).fetchall()
        total, runs = conn.execute("SELECT COUNT(*), COALESCE(SUM(runs), 0) FROM sync_received").fetchone()
        pending = conn.execute("SELECT COUNT(*) FROM sync_champion_pending").fetchone()[0]
    except sqlite3.OperationalError:                         # base d'avant la migration 0072 : rien de reçu par lots
        return {"total": 0, "runs": 0, "pending_champions": 0, "recent": []}
    recent = [{"pc": pc, "number": number, "runs": n_runs, "champions": champions, "when": when(at, now)}
              for pc, number, n_runs, champions, at in rows]
    return {"total": total, "runs": runs, "pending_champions": pending, "recent": recent}


def _reports(passes: dict, folder_found: bool, now: datetime) -> tuple[list[dict], dict | None]:
    """Motifs de report en cours (dédoublonnés) et dernier passage. Un dossier partagé absent MAINTENANT est dit même si aucun passage ne
    l'a encore noté (premier passage après une mise à jour, Drive arrêté depuis)."""
    records = sorted((r for r in passes.values() if _parse(r.get("at"))), key=lambda r: _parse(r["at"]), reverse=True)
    last = None
    if records:
        newest = records[0]
        last = {"kind": newest.get("kind"), "code": newest.get("code"), "when": when(newest["at"], now),
                "actions": list(newest.get("actions") or [])}
    out: list[dict] = []
    seen: set[str] = set()

    def add(code: str, text: str, since: str | None) -> None:
        key = code if code == "share_missing" else f"{code}:{text}"
        if key not in seen:
            seen.add(key)
            out.append({"code": code, "text": text, "since": when(since, now)})

    if not folder_found:
        since = next((r.get("since") for r in records if r.get("code") == "share_missing"), None)
        add("share_missing", "", since)
    if records:
        floor = _parse(records[0]["at"]) - CURRENT_WINDOW
        for record in records:
            if _parse(record["at"]) < floor or record.get("code") == "ok":
                continue
            if record.get("refused"):
                add("refused", str(record["refused"]), record.get("since"))
            for line in record.get("skipped") or []:
                # « au plus une publication par jour » est le rythme prévu, pas un problème : la tuile de la publication le dit.
                if isinstance(line, dict) and line.get("code") != "too_soon":
                    code = str(line.get("code") or "other")
                    # « depuis » ne vaut que pour le motif qui donne son code au passage (la première ligne reportée)
                    add(code, str(line.get("text") or ""), record.get("since") if code == record.get("code") else None)
    return out, last


def next_lot(folder: str | None, db_path: str) -> dict | None:
    """Contenu du prochain lot (`packets.preview`), lu dans la base et le cache d'ici ; None si le partage n'a encore rien appris à ce PC."""
    cache = _cache(folder) if folder else None
    conn = _connect_ro(db_path) if cache is not None else None
    if conn is None:
        return None
    try:
        return packets.preview(conn, packets.shared_from_cache(cache, core.pc_name()))
    except (sqlite3.Error, KeyError, TypeError, ValueError, AttributeError, OSError) as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}
    finally:
        conn.close()


def _links(out: dict, conn: sqlite3.Connection, now: datetime) -> list[dict]:
    """AF44 : un trait par autre PC, avec la date du dernier lot arrivé de lui ; l'envoi d'ici va au partage, donc à tous."""
    try:
        rows = conn.execute("SELECT pc, MAX(received_at) FROM sync_received GROUP BY pc ORDER BY pc").fetchall()
    except sqlite3.OperationalError:
        return []
    return [{"pc": pc, "in": when(at, now), "out": out["sent"]["when"] if out["sent"] else None} for pc, at in rows]


def _checked(now: datetime) -> dict | None:
    found = champion_check.last_result()
    if not found.get("peers"):
        return None
    return {"when": when(found.get("at"), now), "peers": [{**p, "when": when(p.get("created_at"), now)} for p in found["peers"]]}


def overview(folder: str | None, db_path: str, *, now: datetime | None = None) -> dict:
    """Tout ce qu'affiche Réglages > Partage sur l'échange par lots et la publication complète. Lecture seule, en quelques millisecondes."""
    now = now or datetime.now(UTC)
    if not folder:
        return {"folder": None}
    folder_found = os.path.isdir(folder)
    state = core.load_state()
    light = core.light_mode()
    hours = core._min_push_hours(None)
    out: dict = {"folder": folder, "folder_found": folder_found, "packets_on": packets.enabled(), "light": light,
                 "full": {"last": when(state.get("pushed_at"), now), "every_hours": round(hours, 1),
                          "next": when(core.next_full_push(state, hours), now)},
                 "sent": None, "sent_lots": 0, "waiting": None, "received": {"total": 0, "runs": 0, "pending_champions": 0, "recent": []}}
    out.update(own=core.pc_name(), links=[], check=_checked(now))
    out["reports"], out["last_pass"] = _reports(core.load_passes(), folder_found, now)
    cache = _cache(folder)
    if cache is not None:
        out["sent"], out["sent_lots"] = _last_sent(cache, core.pc_name(), now)
    conn = _connect_ro(db_path)
    if conn is None:
        return out
    try:
        shared = _shared(cache) if cache is not None else None
        if shared is not None:
            out["waiting"] = _waiting(conn, shared, now)
        out["received"] = _received(conn, now)
        out["links"] = _links(out, conn, now)
    except sqlite3.Error as exc:                             # base verrouillée longtemps ou abîmée : la page s'ouvre quand même
        out["error"] = str(exc)
    finally:
        conn.close()
    return out
