"""Bilan d'une nuit : ce qu'elle a fait, sauté et reporté, pourquoi, et quand ce sera repris (IM23, AM22).

Deux journaux, lus sans rien lancer :
- `runs/nightly.log` (`night_status`, `night_history`) : les étapes et leurs codes ;
- `runs/daily_predict.log` : une ligne par prédiction (START, OK, FAIL, SKIP), les modèles à calculer et les reports à l'heure limite. Un
  processus = une « session », de la ligne « début (pid …) » à la suivante.

Le même bilan sert à `patrick explain-night` et à la page Santé ; `countdown` (AF32) en tire le temps qui reste avant l'heure limite.
La cause d'une coupure n'est pas dans les journaux (console fermée, PC éteint, processus tué) : le bilan dit où et quand, pas qui.
"""
from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

from patrick.system import night_history, night_status

LOG_NAME = "daily_predict.log"
MINUTE = "%Y-%m-%dT%H:%M"                      # heure locale, comme `night_status`
_STAMP = re.compile(rb"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ \[")
_SPLIT = re.compile(r"(\d+) prédiction\(s\) utiles aux fonds d'abord, (\d+) ensuite")
_DEFERRED = re.compile(r"Heure limite atteinte \(.*?\) : (\d+) prédiction")
_SHADOWS = re.compile(r"Challengers en ombre : (\d+) signal\(aux\), (\d+) échec\(s\), (\d+) reporté(?:\(s\), (\d+) déjà à jour, (\d+) en pause)?")
_UP_TO_DATE = re.compile(r"À JOUR target=\S+ n=(\d+)")
_UP_TO_DATE_ALL = re.compile(r"\] (\d+) modèle\(s\) déjà calculé\(s\)")
_ANNEX = re.compile(r"ÉTAPE EN ÉCHEC step=(.+?) : ")
_KEEP = ("début (pid", "EN PAUSE target=", "ÉTAPE EN ÉCHEC step=", "utiles aux fonds d'abord", "Heure limite atteinte (", "Challengers en ombre", "À JOUR target=", "modèle(s) déjà calculé(s)")
_KEEP_BYTES = tuple(k.encode("utf-8") for k in _KEEP)
_cache: dict = {}


def _new_session(when: str, text: str) -> dict:
    mode = "funds" if "--funds-only" in text else "rest" if "--skip-funds" in text else "full"
    return {"started": when, "last": when, "mode": mode, "funds_total": None, "rest_total": None, "ok": 0, "failed": 0, "skipped": 0,
            "first_start": None, "up_to_date": 0, "up_to_date_all": 0, "deferred": 0, "paused": 0, "annex_failed": [], "shadows": None}


def _parse(path: Path) -> list[dict]:
    sessions: list[dict] = []
    with open(path, "rb") as f:
        for raw in f:
            m = _STAMP.match(raw)
            if not m:
                continue
            when = m.group(1).decode()
            if sessions and "début (pid".encode() not in raw:
                sessions[-1]["last"] = when
            if b"] OK    target=" in raw or b"] FAIL  target=" in raw or b"] SKIP  target=" in raw or b"] START target=" in raw:
                if sessions:
                    s = sessions[-1]
                    if b"] START" in raw:
                        s["first_start"] = s["first_start"] or when
                    else:
                        s["ok" if b"] OK" in raw else "failed" if b"] FAIL" in raw else "skipped"] += 1
                continue
            if not any(k in raw for k in _KEEP_BYTES):
                continue
            text = raw.decode("utf-8", errors="replace").rstrip()
            if "début (pid" in text:
                sessions.append(_new_session(when, text))
                continue
            if not sessions:
                continue
            s = sessions[-1]
            if found := _SPLIT.search(text):
                s["funds_total"], s["rest_total"] = int(found.group(1)), int(found.group(2))
            elif found := _DEFERRED.search(text):
                s["deferred"] = int(found.group(1))
            elif found := _SHADOWS.search(text):
                s["shadows"] = {"ok": int(found.group(1)), "failed": int(found.group(2)), "deferred": int(found.group(3)),
                                "up_to_date": int(found.group(4) or 0), "paused": int(found.group(5) or 0)}
            elif found := _UP_TO_DATE.search(text):
                s["up_to_date"] += int(found.group(1))
            elif found := _UP_TO_DATE_ALL.search(text):
                s["up_to_date_all"] += int(found.group(1))
            elif "EN PAUSE target=" in text:
                s["paused"] += 1
            elif (found := _ANNEX.search(text)) and found.group(1) not in s["annex_failed"]:
                s["annex_failed"].append(found.group(1))
    return sessions


def sessions(runs_dir: Path | None = None) -> list[dict]:
    """Les sessions de `daily_predict.py` (journal courant et précédent), les plus anciennes d'abord ; relues seulement si le fichier a changé."""
    folder = runs_dir or night_status.repo_runs_dir()
    out: list[dict] = []
    for name in (LOG_NAME + ".1", LOG_NAME):
        path = folder / name
        try:
            st = path.stat()
            key = (st.st_size, st.st_mtime_ns)
            seen = _cache.get(str(path))
            if seen is None or seen[0] != key:
                seen = _cache[str(path)] = (key, _parse(path))
        except OSError:
            continue
        out += seen[1]
    return out


def session_spans(runs_dir: Path) -> list[tuple[dt.datetime, dt.datetime]]:
    """Première et dernière ligne de chaque session : jusqu'où une étape coupée a réellement travaillé."""
    return [(night_status._local(s["started"]), night_status._local(s["last"])) for s in sessions(runs_dir)]


def _tally(found: list[dict], total_key: str) -> dict | None:
    if not found:
        return None
    total = next((s[total_key] for s in reversed(found) if s[total_key] is not None), None)
    out = {"total": total, **{k: sum(s[k] for s in found) for k in ("ok", "failed", "skipped", "paused")},
           "up_to_date": sum(max(s["up_to_date"], s["up_to_date_all"]) for s in found)}
    done = sum(out[k] for k in ("ok", "failed", "skipped", "paused", "up_to_date"))
    out["done"] = done if total is None else min(done, total)       # un modèle repris avant le cycle des fonds compte deux fois dans le journal
    out["deferred"] = found[-1]["deferred"]
    return out


def _steps_missed(night: dict, runs_dir: Path) -> list[str]:
    """Étapes de la dernière nuit allée au bout que celle-ci n'a jamais commencées."""
    names = [s["name"] for s in night["steps"]]
    for past in reversed(night_history.history(runs_dir)[:-1]):
        steps = [s["name"] for s in past["steps"] if "(reprise)" not in s["name"]]
        if past["steps"] and not past["steps"][-1]["cut"] and len(steps) > len(names):
            return [n for n in steps if n not in names]
    return []


def build(runs_dir: Path | None = None, now: dt.datetime | None = None) -> dict:
    """`{"status", "started", "ended", "running", "steps", "funds", "rest", "shadows", "deadline", "next_at", "issues"}`. Chaque élément de
    `issues` est une chose non faite : `kind` (voir `lines`) et ses détails ; elles sont reprises à la nuit suivante (`next_at`)."""
    runs_dir = runs_dir or night_status.repo_runs_dir()
    now = now or dt.datetime.now().astimezone()
    state = night_status.night_status(runs_dir, now)
    out = {"status": state["status"], "started": state.get("started"), "ended": state.get("ended"), "running": state["status"] == "running",
           "steps": state.get("steps") or [], "funds": None, "rest": None, "shadows": None, "deadline": None, "next_at": None, "issues": []}
    if out["started"] is None:
        return out
    night = night_status.parse_last_night(night_status._tail_lines(runs_dir / "nightly.log")) or {}
    started = night["started"]
    out["steps"] = night["steps"]
    limit = night_status.deadline(started)
    if night["stop_at"]:
        try:
            limit = dt.datetime.fromisoformat(night["stop_at"])
        except ValueError:
            pass
    out["deadline"] = limit.strftime(MINUTE)
    following = started.replace(tzinfo=None)
    while following <= now.replace(tzinfo=None):
        following += dt.timedelta(days=1)
    out["next_at"] = following.strftime(MINUTE)
    mine = [s for s in sessions(runs_dir) if night_status._local(s["started"]) >= started]
    out["funds"] = _tally([s for s in mine if s["mode"] == "funds"], "funds_total")
    rest = [s for s in mine if s["mode"] == "rest"]
    out["rest"] = _tally(rest, "rest_total")
    out["shadows"] = next((s["shadows"] for s in reversed(rest) if s["shadows"]), None)
    out["annex_failed"] = list(dict.fromkeys(name for s in mine for name in s["annex_failed"]))
    out["rest_since"] = rest[-1]["first_start"] if rest else None
    if state["status"] == "missed":
        out["issues"].append({"kind": "missed"})
    elif not out["running"]:
        out["issues"] = _issues(out, state, runs_dir)
    return out


def _issues(report: dict, state: dict, runs_dir: Path) -> list[dict]:
    issues: list[dict] = []
    cut = state.get("interrupted_step")
    if cut:
        last = night_history.history(runs_dir)[-1]
        step = last["steps"][-1]
        at = night_status._local(step["start"]).astimezone(dt.UTC) + dt.timedelta(seconds=step["seconds"] or 0)
        issues.append({"kind": "cut", "step": cut, "at": at.astimezone(night_status.TZ).strftime(MINUTE)})
    if not state.get("funds_cycle"):
        issues.append({"kind": "funds_missed"})
    if cut:
        missed = _steps_missed(report, runs_dir)
        if missed:
            issues.append({"kind": "steps_missed", "steps": missed})
    codes = {s["name"]: s["code"] for s in report["steps"]}
    issues += [{"kind": "step_failed", "step": name, "code": codes.get(name)} for name in state.get("failed_steps") or [] if name != cut]
    tallies = [t for t in (report["funds"], report["rest"]) if t]
    failed = sum(t["failed"] for t in tallies)
    if failed:
        issues.append({"kind": "models_failed", "n": failed})
    if report["annex_failed"]:
        issues.append({"kind": "annex_failed", "steps": report["annex_failed"]})
    rest = report["rest"]
    if rest and rest["deferred"]:
        issues.append({"kind": "models_deferred", "n": rest["deferred"], "deadline": report["deadline"]})
    elif rest and cut and rest["total"] is not None and rest["total"] > rest["done"]:
        issues.append({"kind": "models_not_reached", "n": rest["total"] - rest["done"]})
    if report["shadows"] and report["shadows"]["deferred"]:
        issues.append({"kind": "shadows_deferred", "n": report["shadows"]["deferred"], "deadline": report["deadline"]})
    return issues


def countdown(report: dict, now: dt.datetime | None = None) -> dict | None:
    """Pendant une nuit : `{"deadline", "seconds_left", "total", "left", "share_left", "will_defer"}` des « autres prédictions ». `will_defer` :
    modèles qui ne tiendront pas, au rythme observé depuis le premier (None tant qu'aucun n'est fini). None hors d'une nuit."""
    if not report["running"]:
        return None
    now = now or dt.datetime.now().astimezone()
    limit = night_status._local(report["deadline"].replace("T", " ") + ":00")
    seconds = max(0, round((limit.astimezone(dt.UTC) - now.astimezone(dt.UTC)).total_seconds()))
    out = {"deadline": report["deadline"], "seconds_left": seconds, "total": None, "left": None, "share_left": None, "will_defer": None}
    rest = report["rest"]
    if not rest or not rest["total"]:
        return out
    left = rest["total"] - rest["done"]
    out.update(total=rest["total"], left=left, share_left=round(left / rest["total"], 3))
    if rest["done"] and report["rest_since"]:
        spent = (now.astimezone(dt.UTC) - night_status._local(report["rest_since"]).astimezone(dt.UTC)).total_seconds()
        per_model = max(spent, 1.0) / rest["done"]
        out["will_defer"] = max(0, left - int(seconds / per_model))
    return out


def _when(minute: str) -> str:
    return f"{minute[8:10]}/{minute[5:7]} à {minute[11:16]}"


def issue_line(issue: dict, next_at: str | None) -> str:
    """Une chose non faite, en une phrase : quoi, pourquoi, quand ce sera repris."""
    resume = f"nuit suivante, le {_when(next_at)}" if next_at else "nuit suivante"
    kind = issue["kind"]
    if kind == "missed":
        return f"Aucune nuit depuis plus de {night_status.STALE_HOURS} h : PC éteint ou tâche désactivée. Reprise : {resume}."
    if kind == "cut":
        return (f"Nuit coupée pendant « {issue['step']} » le {_when(issue['at'])} : le processus a disparu sans message (console fermée, PC éteint "
                f"ou arrêt forcé). Reprise : {resume}.")
    if kind == "funds_missed":
        return f"Cycle des fonds non atteint : aucun ordre placé cette nuit. Reprise : au prochain cycle de l'application, ou {resume}."
    if kind == "steps_missed":
        return f"Étapes jamais commencées : {', '.join(issue['steps'])}. Reprise : {resume}."
    if kind == "step_failed":
        return f"Étape « {issue['step']} » en échec (code {issue['code']}). Nouvel essai : {resume}."
    if kind == "annex_failed":
        return f"Étapes annexes en échec : {', '.join(issue['steps'])} (détail dans runs/{LOG_NAME}). Nouvel essai : {resume}."
    if kind == "models_failed":
        return f"{issue['n']} modèle(s) en échec (détail dans runs/{LOG_NAME}). Nouvel essai : {resume}."
    if kind == "models_deferred":
        return f"{issue['n']} modèle(s) reporté(s) : heure limite atteinte ({_when(issue['deadline'])}). Reprise en tête de liste : {resume}."
    if kind == "models_not_reached":
        return f"{issue['n']} modèle(s) non atteints avant la coupure. Reprise en tête de liste : {resume}."
    return f"{issue['n']} challenger(s) en ombre reporté(s) : heure limite atteinte ({_when(issue['deadline'])}). Reprise : {resume}."


_STATUS = {"ok": "complète", "partial": "partielle", "failed": "cycle des fonds non fait", "running": "en cours", "missed": "manquée"}


def _tally_line(label: str, t: dict) -> str:
    total = f" sur {t['total']}" if t["total"] is not None else ""
    return (f"{label} : {t['done']}{total} traité(s), dont {t['ok']} calculé(s), {t['up_to_date']} déjà à jour, "
            f"{t['skipped']} sauté(s), {t['paused']} en pause, {t['failed']} en échec.")


def lines(report: dict) -> list[str]:
    """Le bilan en texte (`patrick explain-night`)."""
    if report["started"] is None:
        return ["Aucun journal de nuit sur ce PC."]
    head = f"Nuit commencée le {_when(report['started'])} : {_STATUS[report['status']]}" + (f", finie le {_when(report['ended'])}" if report["ended"] else "")
    out = [head + "."]
    for label, key in (("Modèles des fonds", "funds"), ("Autres modèles", "rest")):
        if report[key]:
            out.append(_tally_line(label, report[key]))
    if report["shadows"]:
        s = report["shadows"]
        out.append(f"Challengers en ombre : {s['ok']} calculé(s), {s['failed']} en échec, {s['deferred']} reporté(s).")
    out += [issue_line(i, report["next_at"]) for i in report["issues"]]
    if not report["issues"] and not report["running"]:
        out.append("Rien à reprendre.")
    return out
