"""Contrôle croisé des deux PC (IM43) : même champion, même dernier signal, même fichier de modèle ?

Chaque PC écrit sur le partage un seul petit fichier, `champions-<pc>.json` : pour chaque cellule (cible, horizon), le run champion, la date et
le sens de son dernier signal, l'empreinte de son fichier de modèle. L'autre le compare à sa propre base et garde le résultat à côté de son état
de synchronisation : la page Réglages le lit là, sans toucher au partage. Rien n'est corrigé : les écarts sont comptés et nommés.

Trois écarts sont normaux un moment, et comptés à part : un champion que l'autre PC n'a pas encore reçu, un signal plus récent d'un côté, un
modèle dont l'empreinte n'est pas encore calculée (`HASH_PER_PASS` fichiers par passage). Sont de vrais écarts : un autre champion, un autre
sens à la même date, un autre fichier."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from patrick.sync import core
from patrick.tracking import live_rows, usage

PREFIX = "champions-"
FORMAT = 1
EVERY = timedelta(hours=6)               # le fichier change à chaque nuit, pas à chaque heure
HASH_PER_PASS = 300
EXAMPLES = 5
KINDS = ("other_champion", "other_signal", "other_model")


def _local(name: str) -> Path:
    return core.state_path().with_name(name)


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)


def _fingerprints(files: dict[str, Path]) -> dict[str, str]:
    """`{run: empreinte du fichier de modèle}`. Une empreinte est gardée tant que le fichier a la même date et la même taille."""
    known, out, fresh, budget = _read(_local("champion_hashes.json")), {}, {}, HASH_PER_PASS
    for run_id, file in files.items():
        try:
            st = file.stat()
            stamp = f"{st.st_mtime_ns}:{st.st_size}"
            entry = known.get(run_id)
            if not entry or entry[0] != stamp:
                if budget <= 0:
                    continue
                budget -= 1
                with open(file, "rb") as f:
                    entry = [stamp, hashlib.file_digest(f, "sha256").hexdigest()[:16]]
        except OSError:
            continue
        fresh[run_id], out[run_id] = entry, entry[1]
    if fresh != known:
        _write(_local("champion_hashes.json"), fresh)
    return out


def picture(conn: sqlite3.Connection, roots: list | None = None) -> dict[str, list]:
    """`{"cible|horizon": [run, jour du dernier signal, sens prédit, empreinte du modèle]}` des champions de cette base ; None = inconnu."""
    rows = conn.execute("SELECT c.target, c.horizon, c.run_id, c.trial_id, t.artifact_path FROM champion c LEFT JOIN trial t USING (trial_id)").fetchall()
    latest = live_rows.latest_ts(conn, [r[3] for r in rows])
    roots = usage.artifact_roots() if roots is None else roots
    files = {run_id: file for _, _, run_id, _, path in rows if path and (file := usage.find_model(path, roots)) is not None}
    prints = _fingerprints(files)
    out = {}
    for target, horizon, run_id, trial_id, _ in rows:
        ts = latest.get(trial_id)
        side = conn.execute("SELECT y_pred FROM prediction INDEXED BY sqlite_autoindex_prediction_1 WHERE trial_id = ? AND ts = ? AND split = 'live'", (trial_id, ts)).fetchone() if ts else None
        out[f"{target}|{horizon}"] = [run_id, str(ts)[:10] if ts else None, side[0] if side else None, prints.get(run_id)]
    return out


def compare(mine: dict[str, list], theirs: dict[str, list]) -> dict:
    """Écarts entre deux photos : `{"n", "same", "only_here", "only_there", "older_signal", "unknown_model", <chaque sorte de KINDS>, "examples"}`."""
    out = {"n": len(mine.keys() & theirs.keys()), "same": 0, "only_here": len(mine.keys() - theirs.keys()), "only_there": len(theirs.keys() - mine.keys()),
           "older_signal": 0, "unknown_model": 0, **dict.fromkeys(KINDS, 0), "examples": {k: [] for k in KINDS}}
    for cell in sorted(mine.keys() & theirs.keys()):
        (run_a, day_a, side_a, print_a), (run_b, day_b, side_b, print_b) = mine[cell], theirs[cell]
        gaps = []
        if run_a != run_b:
            gaps.append("other_champion")
        else:
            if day_a != day_b:
                out["older_signal"] += 1
            elif side_a != side_b:
                gaps.append("other_signal")
            if print_a is None or print_b is None:
                out["unknown_model"] += 1
            elif print_a != print_b:
                gaps.append("other_model")
        out["same"] += not gaps
        for kind in gaps:
            out[kind] += 1
            if len(out["examples"][kind]) < EXAMPLES:
                out["examples"][kind].append(cell.replace("|", " h"))
    return out


def run(folder: str, db_path: str, out: dict, now: datetime | None = None) -> None:
    """Publie la photo de ce PC et compare celles des autres. Au plus une fois toutes les `EVERY` ; ne lève jamais (`out["skipped"]`)."""
    now, own, store = now or datetime.now(UTC), core.pc_name(), _local("champion_check.json")
    last = _read(store)
    try:
        if last.get("at") and timedelta(0) <= now - datetime.fromisoformat(last["at"]) < EVERY:
            return
    except (ValueError, TypeError):
        pass                                                     # date abîmée : refait
    try:
        conn = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)
        try:
            mine = picture(conn)
        finally:
            conn.close()
        at = now.isoformat(timespec="seconds")
        _write(Path(folder) / f"{PREFIX}{own}.json", {"format": FORMAT, "pc": own, "created_at": at, "champions": mine})
        peers = []
        for path in sorted(Path(folder).glob(f"{PREFIX}*.json")):
            data = _read(path)
            if data.get("format") == FORMAT and data.get("pc") not in (None, own) and path.stem == f"{PREFIX}{data['pc']}":      # pas une copie en conflit
                peers.append({"pc": data["pc"], "created_at": data["created_at"], **compare(mine, data["champions"])})
        _write(store, {"at": at, "peers": peers})
    except (OSError, sqlite3.Error, KeyError, TypeError, ValueError) as exc:
        out["skipped"].append(f"contrôle des champions entre PC : {type(exc).__name__} : {exc}")


def last_result() -> dict:
    """Dernière comparaison gardée sur ce PC : `{"at", "peers"}`, `{}` si aucune."""
    return _read(_local("champion_check.json"))
