"""Actualisation des prédictions live (une par couple actif x horizon).

Partagé par `scripts/daily_predict.py` (planificateur de tâches) et par
l'app web : au lancement, puis chaque jour tant que l'app reste ouverte,
chaque modèle déjà entraîné rejoue `predict_live` sur les données du jour --
il fait sa nouvelle prédiction ET juge celles dont l'horizon est écoulé. Le
tableau /predictions montre donc le signal du jour, pas celui de
l'entraînement. Un jour où l'app était fermée est reconstitué au lancement
suivant (`predict.py`, `live_backfill=1`).

Jour de marché fermé : `predict_live` lit la dernière barre de la série de
l'actif lui-même. Pas de nouvelle barre = pas de nouvelle ligne (rien n'est
réécrit), et le signal affiché garde la date de sa dernière séance.

Une passe complète coûte une douzaine d'heures de processeur (~15 s par modèle : le pool de variables est reconstruit même quand aucune
nouvelle barre n'est à écrire). L'app et la tâche de nuit en faisaient chacune une, l'une après l'autre ou en même temps (2026-11-20 : le
serveur à 90 % du processeur, la base disputée par deux écrivains). Un marqueur partagé (`live_pass.json`, dossier maison) dit qui a
fini une passe et quand, ou qui en fait une : une autre passe complète terminée depuis moins de `PATRICK_LIVE_REFRESH_MIN_GAP_H` heures
(12 par défaut, 0 = toujours refaire), ou en cours dans un processus vivant, dispense de refaire les prédictions, tant qu'aucun modèle n'attend
le calcul d'une clôture plus récente.

Un modèle est calculé une fois après chaque clôture de son marché, par la première passe qui arrive (ADR 0050, 22/12/2026) : `predict_live` note
la dernière séance dont il a écrit le signal (`tracking/live_computed.py`), et une passe saute les modèles qui ont déjà la dernière clôture. Un
actif n'est calculé que par un processus à la fois (`_reserved`). La nuit du 21 au 22/12, l'app et la tâche de nuit avaient calculé chacune les 848
modèles des fonds, 5,7 h de travail en double.

Depuis le 01/12/2026, une passe garde en mémoire les variables de chaque série déjà calculées (`features/column_memo.py`) : les horizons
d'une même cible, et leurs barres de rattrapage du même jour, ne refont plus les mêmes ajustements (Kalman, Hurst, filtre particulaire).
Les données brutes partagées sont bornées (`predict.RawCache`) au lieu de s'accumuler toute la passe.
"""
from __future__ import annotations

import contextlib
import dataclasses
import errno
import json
import logging
import os
import shutil
import sqlite3
import threading
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from functools import partial
from pathlib import Path
from urllib.parse import quote

import numpy as np

from patrick.config.target_label import split_run_label
from patrick.config.targets import is_withdrawn_target
from patrick.core import paths, settings
from patrick.core.clock import parse_utc, utc_now, utc_today
from patrick.data.freshness import ShortHistoryError, StaleTargetError
from patrick.data.session_calendar import classify_asset_class, last_closed_session
from patrick.features import pool_stats
from patrick.storage import cache_eviction
from patrick.system import priority
from patrick.system.interprocess_lock import LockTimeout, file_lock
from patrick.tracking import db as trackdb
from patrick.tracking import jobs as jobs_db
from patrick.tracking import live_computed, live_pause, live_rows, relaunch_stats

logger = logging.getLogger("patrick.live.refresh")


@dataclass
class PredictCandidate:
    """Un (ticker, horizon) avec un run `done` exploitable identifié en base."""
    target: str
    horizon: int
    run_id: str
    trial_id: int
    artifact_path: str
    late: bool = False               # en retard sur son marché : la passe traite ces modèles avant tous les autres (`order_stalest_first`)
    followed: bool = False           # suivi (`_followed`) : traité avant même les retards


@dataclass
class PredictOutcome:
    """Résultat de l'appel `predict_live` pour un candidat -- succès ou échec."""
    candidate: PredictCandidate
    ok: bool
    detail: dict | None = None
    error: str | None = None
    started_at: str = ""
    finished_at: str = ""
    skipped: bool = False            # le modèle a disparu pendant la passe (champion remplacé, run supprimé) : ni réussite, ni échec
                                     # (de même pour une cible à l'historique tronqué, `ShortHistoryError`)
    stale_target: bool = False       # sauté parce que sa cible n'a plus de cotation récente (`StaleTargetError`) : idem
    up_to_date: bool = False         # sauté parce qu'il a déjà été calculé depuis la dernière clôture de son marché (ADR 0050) : idem
    paused: bool = False             # sauté parce qu'il échoue depuis plusieurs jours (`tracking/live_pause.py`) : idem


@dataclass
class RunSummary:
    """Agrégat succès/échecs d'une exécution complète (tous les candidats). `aborted` : raison (déjà journalisée) d'un arrêt avant la fin,
    disque plein ; les candidats restants n'ont alors pas été tentés. `stopped` : l'heure limite est atteinte (`stop_at`), ce n'est pas une
    erreur ; les candidats restants passeront en tête de la passe suivante (`order_stalest_first`)."""
    outcomes: list[PredictOutcome] = field(default_factory=list)
    aborted: str | None = None
    stopped: str | None = None

    @property
    def successes(self) -> list[PredictOutcome]:
        return [o for o in self.outcomes if o.ok]

    @property
    def failures(self) -> list[PredictOutcome]:
        return [o for o in self.outcomes if not o.ok and not o.skipped]

    def add(self, outcome: PredictOutcome) -> None:
        self.outcomes.append(outcome)


def find_predictable_candidates(conn, base_dir: str | None = None) -> list[PredictCandidate]:
    """Un candidat par (target, horizon) : le run `status='done'` le plus
    récent dont le trial `is_best=1` a un `artifact_path` non vide ET dont le
    fichier existe réellement -- vérifié sur disque, pas seulement en base
    (l'audit de la DB de production a trouvé des lignes `trial.artifact_path`
    non NULL pointant vers des fichiers déjà supprimés/déplacés).

    Chemins relatifs résolus contre `base_dir` (défaut `os.getcwd()`) :
    `predict_live()` fait `joblib.load(artifact_path)` tel quel, donc c'est le
    cwd du PROCESS au moment de l'appel qui doit correspondre."""
    base_dir = base_dir or os.getcwd()
    # Le champion en titre d'abord : un run plus récent qui n'a pas pu être comparé (CPCV de confirmation, run sans holdout) n'est pas
    # le modèle de la cellule. Sans cela le champion ne recevait plus de signal du jour, alors que les fonds, la sélection du pilote
    # et la page des prédictions lisent le sien (31 cellules dans ce cas le 2026-11-13).
    rows = conn.execute(
        "SELECT r.run_id, r.target, r.horizon, t.trial_id, t.artifact_path "
        "FROM run r JOIN trial t ON t.run_id = r.run_id AND t.is_best = 1 "
        "LEFT JOIN champion c ON c.target = r.target AND c.horizon = r.horizon AND c.trial_id = t.trial_id "
        "WHERE r.status = 'done' AND t.artifact_path IS NOT NULL AND t.artifact_path != '' "
        "ORDER BY r.target, r.horizon, (c.trial_id IS NOT NULL) DESC, r.finished_at DESC"
    ).fetchall()

    latest_per_pair: dict[tuple[str, int], PredictCandidate] = {}
    for run_id, target, horizon, trial_id, artifact_path in rows:
        key = (target, horizon)
        if key in latest_per_pair:
            continue  # déjà gardé le plus récent (lignes triées DESC par finished_at)
        if is_withdrawn_target(target):
            continue                  # série macro : plus une cible (2026-10-31), son signal du jour serait de la fausse information
        resolved = artifact_path if os.path.isabs(artifact_path) else os.path.join(base_dir, artifact_path)
        if not os.path.exists(resolved):
            logger.debug("Ignoré (fichier introuvable) : target=%s horizon=%s run_id=%s artifact_path=%s "
                         "(résolu: %s)", target, horizon, run_id, artifact_path, resolved)
            continue
        latest_per_pair[key] = PredictCandidate(target=target, horizon=horizon, run_id=run_id,
                                                  trial_id=trial_id, artifact_path=artifact_path)
    return list(latest_per_pair.values())


LATE_SESSIONS = 2                    # au-delà de deux séances manquées, un modèle est en retard : une passe pas encore faite, plus un jour férié
ATTEMPTS_KEPT_DAYS = 30


def order_stalest_first(candidates: list[PredictCandidate], db_path: str | None = None) -> list[PredictCandidate]:
    """Rotation de la passe bornée par une heure limite (18/12/2026). Les quelque 4 000 autres modèles ne tiennent plus dans une nuit : la passe du
    14/12 a tourné jusqu'au 18/12, et Windows a refusé trois nuits de suite (ni sauvegarde, ni cycle des fonds).

    Les modèles suivis d'abord (AM21, `followed`) : actifs des listes de suivi, et champions qui ont un challenger en ombre, car les deux ne se
    comparent que sur les jours où chacun a un signal.

    Ensuite deux groupes (23/12/2026) : les modèles jamais prédits ou en retard de plus de `LATE_SESSIONS` séances (`late`), puis les autres. Avant, un actif
    était classé selon le pire de ses modèles : un seul modèle jamais prédit faisait passer devant tous les autres modèles de l'actif, même à jour.
    Dans chaque groupe, l'actif au modèle le plus ancien passe d'abord et ses modèles (horizons, `__val`, alpha) restent ensemble : la passe réutilise
    ses données et ses variables d'un horizon à l'autre (`RawCache`, `column_memo`).

    L'ancienneté d'un modèle est celle de son dernier signal réel (`split='live'`) ou de son dernier essai (`read_attempts`), le plus récent des deux :
    un modèle qui échoue ou qui est sauté chaque nuit n'a jamais de signal, et resterait sinon en tête pour toujours. Il redevient en retard, donc
    retenté parmi les premiers, au bout de quelques séances. Base illisible : l'ordre reçu."""
    try:
        conn = trackdb.connect(db_path)
        try:
            latest = live_rows.latest_ts(conn, [c.trial_id for c in candidates])
            symbols, cells = _followed(conn)
        finally:
            conn.close()
    except Exception:
        logger.exception("ÉTAPE EN ÉCHEC step=ordre de passage : ordre d'origine conservé")
        return list(candidates)
    attempts, now = read_attempts(db_path), utc_now()
    groups: dict[int, dict[str, list[tuple[tuple[str, str], PredictCandidate]]]] = {rank: {} for rank in RANKS}
    for c in candidates:
        symbol, signal = split_run_label(c.target)[0], latest.get(c.trial_id, "")[:10]
        seen = max(signal, attempts.get(c.run_id, ""))
        late = not seen or _missed_sessions(symbol, date.fromisoformat(seen), now) > LATE_SESSIONS
        c = dataclasses.replace(c, late=late, followed=symbol in symbols or (c.target, c.horizon) in cells)
        groups[_rank(c)].setdefault(symbol, []).append(((seen, signal), c))
    return [c for rank in RANKS
            for _, members in sorted(groups[rank].items(), key=lambda item: (min(age for age, _ in item[1]), item[0]))
            for _, c in members]


RANKS = (0, 1, 2)                    # suivis, en retard, autres


def _rank(c: PredictCandidate) -> int:
    return 0 if c.followed else 1 if c.late else 2


def _followed(conn) -> tuple[set[str], set[tuple[str, int]]]:
    """Les actifs des listes de suivi, et les cellules (cible, horizon) dont le champion a un challenger en ombre."""
    from patrick.tracking import champions, watchlists

    def step():
        return ({symbol for row in watchlists.list_all(conn) for symbol in row["symbols"]},
                {(s["target"], s["horizon"]) for s in champions.list_shadows(conn)})
    return annex_step("modèles suivis", step, (set(), set()))


def _missed_sessions(symbol: str, day: date, now: datetime) -> int:
    """Séances de `symbol` closes après `day`. Les jours fériés ne sont pas connus : ils comptent (`LATE_SESSIONS` en tolère un)."""
    due = last_closed_session(symbol, "yfinance", now)
    return (due - day).days if classify_asset_class(symbol) == "crypto" else int(np.busday_count(day, due))


def attempts_path(db_path: str | None = None) -> Path:
    """Dernier essai de chaque modèle, à côté de la base : `{run: séance close au moment de l'essai}`. État de ce PC, jamais partagé."""
    return Path(f"{db_path or trackdb.default_db_path()}.live-attempts.json")


def _load_attempts(db_path: str | None) -> dict[str, str]:
    """Fichier absent ou abîmé : vide. Fichier illisible pour l'instant (`OSError`) : l'erreur remonte, son contenu ne doit pas être remplacé."""
    try:
        return {str(run_id): date.fromisoformat(day).isoformat()
                for run_id, day in json.loads(attempts_path(db_path).read_text(encoding="utf-8")).items()}
    except FileNotFoundError:
        return {}
    except (ValueError, TypeError, AttributeError) as exc:
        logger.warning("essais des passes précédentes abîmés, ignorés : %s", exc)
        return {}


def read_attempts(db_path: str | None = None) -> dict[str, str]:
    """`{run: séance de son dernier essai}` ; vide si le fichier ne se lit pas (l'ordre se fait alors sur les seuls signaux)."""
    try:
        return _load_attempts(db_path)
    except OSError as exc:
        logger.warning("essais des passes précédentes illisibles : %s", exc)
        return {}


def _note_attempt(candidate: PredictCandidate, db_path: str | None) -> None:
    """Note l'essai AVANT la prédiction : une nuit coupée, ou un modèle qui fait planter le processus, laisse ainsi sa trace. Ni `live_failure`
    (qui proposerait de relancer un modèle seulement sauté) ni `live_computed` (réussites avec signal) ne le disent. Jamais bloquant."""
    now, path = utc_now(), attempts_path(db_path)
    oldest = (now.date() - timedelta(days=ATTEMPTS_KEPT_DAYS)).isoformat()
    session = last_closed_session(split_run_label(candidate.target)[0], "yfinance", now).isoformat()
    try:
        with file_lock(f"{path}.lock", timeout_s=5.0, poll_s=0.05):
            kept = {run_id: day for run_id, day in _load_attempts(db_path).items() if day >= oldest}
            tmp = path.with_name(f"{path.name}.tmp")
            tmp.write_text(json.dumps({**kept, candidate.run_id: session}), encoding="utf-8")
            os.replace(tmp, path)
    except (OSError, LockTimeout) as exc:
        logger.warning("essai de %s non noté : %s", candidate.run_id, exc)


def _past(stop_at: datetime | None, clock) -> bool:
    return stop_at is not None and (clock or utc_now)() >= stop_at


def annex_step(label: str, step, default=None):
    """Une étape qui suit les prédictions (promotions, rapport, vues...) : `step()`, ou `default` si elle échoue. Seule barrière large de ces étapes
    (AM23) : une panne, même imprévue, ne doit pas faire perdre la nuit, mais elle ne passe plus inaperçue non plus -- la ligne « ÉTAPE EN ÉCHEC »
    est relevée par le bilan de la nuit (`system/night_report.py`), donc affichée sur /sante."""
    try:
        return step()
    except Exception as exc:
        reason = f"{type(exc).__name__}: {exc}"
        logger.exception("ÉTAPE EN ÉCHEC step=%s : %s", label, reason)
        return default


def _with_base(db_path: str | None, use):
    conn = trackdb.connect(db_path)
    try:
        return use(conn)
    finally:
        conn.close()


def shadows_to_predict(champions, conn) -> list[dict]:
    """Les challengers en ombre, jamais le modèle en titre de leur cellule : sa ligne `shadow` du jour écraserait sa ligne `live` (même clé essai
    + jour)."""
    return [s for s in champions.list_shadows(conn)
            if (champions.current(conn, s["target"], s["horizon"]) or {}).get("run_id") != s["run_id"]]


def order_shadows(conn, shadows: list[dict]) -> list[dict]:
    """L'actif à l'ombre calculée il y a le plus longtemps (ou jamais) d'abord, ses ombres ensemble : une passe trop courte ne laisse pas toujours
    les mêmes de côté."""
    seen = {s["run_id"]: live_computed.through(conn, live_computed.key(s["run_id"], "shadow")) or "" for s in shadows}
    oldest: dict[str, str] = {}
    for s in shadows:
        symbol = split_run_label(s["target"])[0]
        oldest[symbol] = min(oldest.get(symbol, "9"), seen[s["run_id"]])
    return sorted(shadows, key=lambda s: (oldest[symbol := split_run_label(s["target"])[0]], symbol, seen[s["run_id"]], s["target"], s["horizon"]))


SHADOW_SHARE = 0.15                  # part de la passe bornée réservée aux ombres, avant la longue file des autres modèles
SHADOW_SLOT_MIN = timedelta(minutes=10)


def shadow_slot_end(now: datetime, stop_at: datetime | None) -> datetime | None:
    """Fin du créneau réservé aux ombres dans une passe qui commence à `now` et s'arrête à `stop_at` ; None : pas d'heure limite (les ombres
    passeront à la fin) ou soirée trop courte pour en réserver un."""
    if stop_at is None or (stop_at - now) * SHADOW_SHARE < SHADOW_SLOT_MIN:
        return None
    return now + (stop_at - now) * SHADOW_SHARE


def shadow_slot(db_path: str | None, stop_at: datetime | None, tried: dict[str, str], clock=None, **kwargs) -> None:
    """Le créneau des ombres au début de la passe bornée (AM21). Elles passaient après tous les champions, dont la file ne tient pas dans une
    nuit : simulation du 23/12/2026, 124 ombres reportées sur 124, donc aucune comparaison réelle avec leur champion. `tried` reçoit le résultat
    de chacune ; le passage de fin de nuit (`shadow_round`) ne les refait pas et les compte."""
    clock = clock or utc_now
    end = shadow_slot_end(clock(), stop_at)
    if end is None or _stop_for_low_space(data_root_free_bytes, min_free_bytes(), 0):
        return
    annex_step("créneau des ombres", lambda: run_shadow_predictions(db_path, stop_at=end, clock=clock, tried=tried, **kwargs))
    logger.info("Créneau des ombres : %d essayée(s), %d signal(aux).", len(tried), sum(state == "ok" for state in tried.values()))


def shadow_state(conn, shadow: dict, now: datetime) -> str:
    """`due` (à calculer), `up_to_date` (déjà calculée depuis la dernière clôture de son marché) ou `paused` (échoue depuis plusieurs jours)."""
    if not _is_due(conn, shadow["run_id"], shadow["target"], now, split="shadow"):
        return "up_to_date"
    return "paused" if conn is not None and live_pause.is_paused(conn, shadow["run_id"], now) else "due"


def run_shadow_predictions(db_path: str | None = None, predict_live_fn=None, stop_at: datetime | None = None, clock=None, pace=None,
                           once_per_close: bool | None = None, track_failures: bool | None = None,
                           tried: dict[str, str] | None = None) -> dict:
    """I35 : signal du jour de chaque challenger en ombre (`split='shadow'`), après ceux des champions. Une erreur sur une ombre est
    journalisée et n'arrête pas les autres. Passé `stop_at`, les ombres restantes sont reportées (une centaine d'ombres = plusieurs heures).

    Mêmes règles que les champions depuis le 23/12/2026 : un échec est noté dans `live_failure` (donc compté dans « Prédictions en échec » de
    /sante, CO26), cinq jours d'échec mettent l'ombre en pause, une ombre déjà calculée depuis la dernière clôture n'est pas refaite (la nuit et
    l'application s'en chargent toutes les deux, CO28) et une ombre dont l'actif est en cours de calcul ailleurs attend la passe suivante.
    `once_per_close` et `track_failures` : par défaut seulement avec la vraie prédiction, comme `run_daily_predictions`.
    `tried` : résultat des ombres déjà essayées cette nuit, comptées sans être refaites ; les nouvelles y sont ajoutées.
    `{"n", "ok", "failed", "deferred", "up_to_date", "paused", "skipped"}`."""
    from patrick.tracking import champions

    once_per_close = predict_live_fn is None if once_per_close is None else once_per_close
    track_failures = predict_live_fn is None if track_failures is None else track_failures
    if predict_live_fn is None:
        from patrick.live import predict as predict_module
        predict_live_fn = partial(predict_module.predict_live, raw_cache=predict_module.RawCache())
    conn = trackdb.connect(db_path)
    try:
        shadows = order_shadows(conn, shadows_to_predict(champions, conn))
        tried = {} if tried is None else tried
        out = {"n": len(shadows), "ok": 0, "failed": 0, "deferred": 0, "up_to_date": 0, "paused": 0, "skipped": 0}
        for shadow in shadows:
            run_id = shadow["run_id"]
            if run_id in tried:
                out[tried[run_id]] += 1
                continue
            if _past(stop_at, clock):
                state = shadow_state(conn, shadow, utc_now()) if once_per_close else "due"
                out["deferred" if state == "due" else state] += 1
                continue
            if not once_per_close:
                tried[run_id] = _predict_shadow(shadow, predict_live_fn, db_path, conn if track_failures else None)
                out[tried[run_id]] += 1
                continue
            state = shadow_state(conn, shadow, utc_now())
            if state != "due":
                out[state] += 1
                continue
            if pace is not None:
                pace()
            with _reserved(split_run_label(shadow["target"])[0], db_path) as ours:
                state = shadow_state(conn, shadow, utc_now()) if ours else "deferred"        # relu : un autre processus vient peut-être de la finir
                if state == "due":
                    state = tried[run_id] = _predict_shadow(shadow, predict_live_fn, db_path, conn if track_failures else None)
                out[state] += 1
        if out["deferred"]:
            logger.warning("%d challenger(s) en ombre reporté(s) (heure limite, ou actif en cours de calcul ailleurs)", out["deferred"])
        return out
    finally:
        conn.close()


def _predict_shadow(shadow: dict, predict_live_fn, db_path: str | None, tracker) -> str:
    """`ok`, `failed` ou `skipped` (historique trop court, cible arrêtée, ombre remplacée entre-temps : pas un défaut du modèle)."""
    run_id = shadow["run_id"]
    try:
        predict_live_fn(run_id, db_path=db_path, split="shadow")
        outcome = "ok"
    except (StaleTargetError, ShortHistoryError) as exc:
        logger.warning("SHADOW SKIP target=%s horizon=%s run_id=%s : %s", shadow["target"], shadow["horizon"], run_id, exc)
        outcome = "skipped"
    except Exception as exc:
        if not _vanished(exc):
            logger.exception("shadow prediction failed for %s h=%s (run %s)", shadow["target"], shadow["horizon"], run_id)
            if tracker is not None and not _is_disk_full(exc):
                relaunch_stats.record_live_failure(tracker, run_id, str(exc))
            return "failed"
        outcome = "skipped"
    if tracker is not None:
        relaunch_stats.clear_live_failure(tracker, run_id)
    return outcome


PROMOTION_WAIT_S = 120.0             # une promotion prend quelques secondes ; au-delà, l'autre processus fait ce travail


def promotion_lock_path(db_path: str | None = None) -> Path:
    return Path(f"{db_path or trackdb.default_db_path()}.live-locks") / "promotion.lock"


def _promotions(label: str, db_path: str | None, use) -> list[dict]:
    """`use(conn)` sous un verrou commun à la nuit et à l'application : chaque titre est relu puis donné par un seul processus à la fois, jamais
    deux fois. L'ombre promue garde à écrire son signal réel : son dernier calcul est noté à part (`live_computed.key`)."""
    def step() -> list[dict]:
        try:
            with file_lock(promotion_lock_path(db_path), timeout_s=PROMOTION_WAIT_S):
                return _with_base(db_path, use)
        except LockTimeout:
            logger.warning("%s : déjà en cours dans un autre processus, laissée à celui-ci.", label)
            return []
    return annex_step(label, step, [])


def promote_shadows(db_path: str | None = None) -> list[dict]:
    """Décision du 2026-12-11 (ADR 0038) : après les signaux des ombres, celles qui font nettement mieux que leur champion en réel
    prennent le titre (`champions.promote_ahead_shadows`). Une panne est journalisée, jamais propagée."""
    from patrick.tracking import champions

    return _promotions("promotion des ombres", db_path, champions.promote_ahead_shadows)


def replace_legacy_champions(db_path: str | None = None) -> list[dict]:
    """18/12/2026 : l'ombre alignée d'un champion entraîné avant une correction d'alignement prend son titre
    (`champions.replace_legacy_champions`). Une panne est journalisée, jamais propagée."""
    from patrick.tracking import champions

    return _promotions("remplacement des champions d'avant correction", db_path, champions.replace_legacy_champions)


def shadow_round(db_path: str | None = None, **kwargs) -> dict:
    """Les ombres prédisent, puis celles qui le méritent prennent le titre : la même suite pour la nuit et pour l'application ouverte (CO28).
    Elles passent après les champions ; dans une nuit bornée, un créneau leur est réservé avant (`shadow_slot`).
    `{"shadows", "promoted", "replaced"}` ; `kwargs` : ceux de `run_shadow_predictions`."""
    shadows = annex_step("challengers en ombre", lambda: run_shadow_predictions(db_path, **kwargs), {"n": 0})
    promoted = promote_shadows(db_path) if shadows["n"] else []
    replaced = replace_legacy_champions(db_path)
    for p in (*promoted, *replaced):
        logger.info("ombre promue : %s h=%s, %s remplace %s", p["target"], p["horizon"], p["run_id"], p["replaced"])
    return {"shadows": shadows, "promoted": promoted, "replaced": replaced}


# --- Disque plein : le 15/11/2026, D: pleine, 2 984 prédictions tentées pour 2 985 échecs « [Errno 28] » sans alerte ------------------

KEY_MIN_FREE_GB = "predict_min_free_gb"
DEFAULT_MIN_FREE_GB = 5.0           # comme `FOLDER_MIN_FREE_BYTES` de sync.py
DISK_CHECK_EVERY = 25               # une prédiction dure une vingtaine de secondes : environ toutes les dix minutes
_WINERROR_DISK_FULL = 112           # ERROR_DISK_FULL ; Python le traduit déjà en errno 28, gardé par prudence


def min_free_bytes() -> int:
    """Seuil d'espace libre (réglage `predict_min_free_gb`, 5 Go) sous lequel les prédictions s'arrêtent ; 0 désactive le garde-fou.
    Un réglage illisible ou négatif ne le désactive pas : retour au défaut."""
    value = settings.load().get(KEY_MIN_FREE_GB, DEFAULT_MIN_FREE_GB)
    try:
        gb = float(value)
    except (TypeError, ValueError):
        return int(DEFAULT_MIN_FREE_GB * 1e9)
    return int(gb * 1e9) if gb >= 0 else int(DEFAULT_MIN_FREE_GB * 1e9)


def data_root_free_bytes() -> int:
    """Octets libres sur le disque de la racine de données (store, cache de variables, caches : tout ce que les prédictions écrivent)."""
    return shutil.disk_usage(paths.data_root()).free


def _gb(n: float) -> str:
    return f"{n / 1e9:.1f}".replace(".", ",") + " Go"


def _root_hint() -> str:
    try:
        return str(paths.data_root())
    except paths.DataRootUnavailable:
        return "dossier de données absent"


def _is_disk_full(exc: BaseException) -> bool:
    """`[Errno 28] No space left on device`, levée telle quelle, cause d'une autre exception, ou seulement dans le texte d'une
    erreur re-levée par une bibliothèque."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, OSError) and (current.errno == errno.ENOSPC or getattr(current, "winerror", None) == _WINERROR_DISK_FULL):
            return True
        current = current.__cause__ or current.__context__
    return "No space left on device" in str(exc) or "[Errno 28]" in str(exc)


def trim_feature_cache() -> dict | None:
    """Ramène le cache de variables sous son plafond (réglage `feature_cache_max_gb`, 150 Go) : les fichiers les moins récemment lus
    d'abord, jamais ceux d'une heure ou moins. Seul ce cache : jamais la base (`evict_vol_cache`, `prune_db_caches` : elle ne se modifie
    pas pendant qu'un worker vit). Ne lève jamais ; renvoie le compte rendu de `evict_feature_cache`, ou `None` si l'éviction a échoué."""
    if line := annex_step("mesure du cache de variables", lambda: pool_stats.take_and_record("passe")):       # OP3
        logger.info(line)
    result = annex_step("éviction du cache de variables", cache_eviction.evict_feature_cache)      # racine absente, lecteur qui redémarre...
    if result is None:
        return None
    logger.info("cache de variables : %d fichier(s) retiré(s) (%s), plafond %s", result.get("removed_files", 0),
                _gb(result.get("removed_bytes", 0)), _gb(result.get("cap", 0)))
    return result


def _eviction_sentence(result: dict | None) -> str:
    if result is None:
        return "L'éviction du cache de variables n'a pas pu être faite."
    n = result.get("removed_files", 0)
    sentence = f"L'éviction du cache de variables a retiré {n} fichier{'s' if n > 1 else ''} ({_gb(result.get('removed_bytes', 0))})"
    if "bytes" in result and "cap" in result:
        sentence += f", il reste {_gb(result['bytes'] - result.get('removed_bytes', 0))} pour un plafond de {_gb(result['cap'])}"
    return sentence + "."


def _stop_for_low_space(free_bytes_fn, floor: int, remaining: int) -> str | None:
    """Mesure l'espace libre ; sous `floor`, évince le cache de variables et mesure de nouveau. `None` : assez de place (ou mesure
    impossible : elle ne doit jamais empêcher une prédiction, qui dira elle-même son erreur). Sinon le message d'arrêt, journalisé UNE fois."""
    free = annex_step("mesure de l'espace libre", free_bytes_fn)       # racine absente, lecteur qui redémarre : pas un motif d'arrêt
    if free is None or free >= floor:
        return None
    logger.warning("Disque presque plein : %s libres sur %s (seuil %s) : éviction du cache de variables.", _gb(free), _root_hint(), _gb(floor))
    evicted = trim_feature_cache()
    free_after = annex_step("mesure de l'espace libre", free_bytes_fn, free)
    if free_after >= floor:
        logger.info("Disque : %s libres après l'éviction, les prédictions continuent.", _gb(free_after))
        return None
    message = (f"Disque presque plein : {_gb(free_after)} libres sur {_root_hint()} (seuil {_gb(floor)}). {_eviction_sentence(evicted)} "
               f"Prédictions arrêtées, {remaining} non tentée{'s' if remaining > 1 else ''} : libère de la place (`patrick storage evict --feature-cache-gb 100`, "
               "anciennes sauvegardes) puis relance.")
    logger.error(message)
    return message


def _open_failure_tracker(db_path: str | None):
    """Connexion qui sert à noter les échecs et à lire ce qui est déjà calculé ; `None` si la base est inaccessible (ni l'un ni l'autre ne doit
    empêcher une prédiction)."""
    return annex_step("suivi des échecs", lambda: trackdb.connect(db_path))


def _vanished(exc: BaseException) -> bool:
    """Le run à prédire n'existe plus (`predict_live` : « Run not found »)."""
    return isinstance(exc, ValueError) and str(exc).startswith("Run not found:")


def run_daily_predictions(candidates: list[PredictCandidate], predict_live_fn=None,
                           db_path: str | None = None, on_item=None, track_failures: bool | None = None,
                           free_bytes_fn=None, check_every: int = DISK_CHECK_EVERY, pace=None, stop_at: datetime | None = None,
                           clock=None, once_per_close: bool | None = None) -> RunSummary:
    """Appelle `predict_live_fn(candidate.run_id, db_path=db_path)` pour
    chaque candidat, un par un. Une exception sur UN item ne doit JAMAIS
    interrompre le traitement des suivants -- try/except par item, erreur
    loggée, boucle continue. Seule exception : un disque plein (voir ci-dessous).

    `pace()` (facultatif) est appelée avant chaque modèle : l'app y met `priority.wait_for_idle`, pour que la navigation passe avant une passe de
    plusieurs heures ; la tâche de nuit n'en met pas.

    `stop_at` (date avec fuseau, facultative) : heure limite. Elle est regardée avant chaque modèle ; atteinte, la boucle s'arrête proprement
    (`RunSummary.stopped`) et les modèles restants attendent la passe suivante. La tâche de nuit la pose pour finir avant sa prochaine
    exécution (sinon Windows refuse de la relancer). `clock()` : l'heure, injectable dans les tests.

    `predict_live_fn` est injectable (mocké dans les tests) ; par défaut,
    `patrick.live.predict.predict_live` avec un cache de téléchargement partagé
    entre les runs de même objectif/univers. `on_item(outcome)` : rappel de
    progression (affichage de l'avancement dans l'app).

    `once_per_close` : sauter les modèles déjà calculés depuis la dernière clôture de leur marché, et réserver chaque actif le temps de son calcul
    (ADR 0050). Par défaut seulement avec la vraie prédiction, comme `track_failures` ; `False` refait tout (`--force-predictions`).

    Les candidats marqués `late` (`order_stalest_first`) sont tous traités avant les autres.

    `track_failures` : noter l'essai de chaque modèle (`attempts_path`) et, dans la base (`live_failure`), les modèles qui échouent et effacer la note de ceux qui réussissent ; le conseiller de relance s'en sert
    (suggestion `inputs_lost`). Par défaut seulement avec la vraie prédiction : un `predict_live_fn` injecté (tests) n'écrit jamais dans la base.

    Disque plein (15/11/2026 : D: pleine, 2 984 prédictions tentées, 2 985 échecs « [Errno 28] »). `free_bytes_fn()` mesure l'espace libre, avant la
    première prédiction puis toutes les `check_every` : sous le seuil (réglage `predict_min_free_gb`, 5 Go) le cache de variables est évincé d'abord
    (jamais la base), puis, si la place manque encore, la boucle s'arrête avec UN message d'erreur (`RunSummary.aborted`). Une erreur « disque plein »
    sur une prédiction arrête aussi la boucle : les suivantes échoueraient de même, et elle n'est pas notée comme un échec du modèle. Mesure par défaut
    (disque de la racine de données) seulement avec la vraie prédiction, ou si `free_bytes_fn` est donnée, comme `track_failures`."""
    if track_failures is None:
        track_failures = predict_live_fn is None
    if once_per_close is None:
        once_per_close = predict_live_fn is None
    guard = free_bytes_fn is not None or predict_live_fn is None
    if free_bytes_fn is None:
        free_bytes_fn = data_root_free_bytes
    floor, check_every = min_free_bytes(), max(1, int(check_every))
    if predict_live_fn is None:
        from patrick.live import (
            predict as predict_module,  # chargé ici : tire sklearn / xgboost / le pipeline (~1 s)
        )

        # Téléchargement partagé entre les horizons d'une cible, borné : les candidats arrivent cible par cible.
        predict_live_fn = partial(predict_module.predict_live, raw_cache=predict_module.RawCache())

    from patrick.features import (
        column_memo,  # variables d'une série calculées une fois pour tous les horizons de la passe
    )

    conn = _open_failure_tracker(db_path) if track_failures or once_per_close else None
    loop = _PassLoop(len(candidates), predict_live_fn, db_path, on_item, track_failures, guard, free_bytes_fn, floor, check_every, pace, stop_at,
                     clock, conn)
    try:
        with column_memo.activate() as memo:
            (loop.run_once_per_close if once_per_close else loop.run)(candidates)
    finally:
        if conn is not None:
            conn.close()
    if memo.hits or memo.misses:
        logger.info("variables par série : %d relues, %d calculées (%d gardées, %.0f Mo)", memo.hits, memo.misses, len(memo),
                    memo.bytes / 1e6)
    return loop.summary


class _PassLoop:
    """La boucle de `run_daily_predictions` : `step` traite un candidat, `run` les prend dans l'ordre reçu, `run_once_per_close` actif par actif
    en sautant ceux qui sont à jour (ADR 0050)."""

    def __init__(self, total: int, predict_live_fn, db_path: str | None, on_item, track_failures: bool, guard: bool, free_bytes_fn, floor: int,
                 check_every: int, pace, stop_at: datetime | None, clock, conn):
        self.total, self.predict_live_fn, self.db_path, self.on_item = total, predict_live_fn, db_path, on_item
        self.guard, self.free_bytes_fn, self.floor, self.check_every, self.pace = guard, free_bytes_fn, floor, check_every, pace
        self.stop_at, self.clock, self.conn = stop_at, clock, conn
        self.tracker = conn if track_failures else None
        self.summary, self.n_tried = RunSummary(), 0
        self.computed_before: dict[str, str] = {}
        self.wanted: list[PredictCandidate] = []            # rempli par `run_once_per_close`

    @property
    def over(self) -> bool:
        return bool(self.summary.aborted or self.summary.stopped)

    @property
    def remaining(self) -> int:
        return self.total - len(self.summary.outcomes)

    def report(self, outcome: PredictOutcome) -> None:
        self.summary.add(outcome)
        if self.on_item is not None:
            self.on_item(outcome)

    def out_of_time(self) -> bool:
        if self.stop_at is None or not _past(self.stop_at, self.clock):
            return False
        self._count_done_elsewhere()
        self.summary.stopped = (f"Heure limite atteinte ({self.stop_at.astimezone():%d/%m %H:%M}) : {self.remaining} prédiction(s) reportée(s) "
                                "à la prochaine passe, où les plus en retard passent en premier.")
        logger.warning(self.summary.stopped)
        return True

    def run(self, candidates: list[PredictCandidate]) -> None:
        for candidate in candidates:
            self.step(candidate)
            if self.over:
                return

    def step(self, candidate: PredictCandidate) -> None:
        """Prédit un candidat, sauf si l'heure limite est atteinte ou le disque plein (`over` passe alors à vrai)."""
        if self.out_of_time():
            return
        if self.pace is not None:
            self.pace()                      # passe lancée dans l'app : la navigation passe d'abord (`priority.wait_for_idle`)
        if self.guard and self.n_tried % self.check_every == 0:
            self.summary.aborted = _stop_for_low_space(self.free_bytes_fn, self.floor, self.remaining)
            if self.summary.aborted:
                return
        self.n_tried += 1
        if self.tracker is not None:
            _note_attempt(candidate, self.db_path)
        self.report(self._predict(candidate))

    def _predict(self, candidate: PredictCandidate) -> PredictOutcome:
        started_at = datetime.now(UTC).isoformat()
        tracker = self.tracker
        logger.info("START target=%s horizon=%s run_id=%s", candidate.target, candidate.horizon,
                    candidate.run_id)
        try:
            detail = self.predict_live_fn(candidate.run_id, db_path=self.db_path)
            finished_at = datetime.now(UTC).isoformat()
            logger.info("OK    target=%s horizon=%s run_id=%s y_pred=%s y_proba=%s "
                        "n_outcomes_updated=%s", candidate.target, candidate.horizon, candidate.run_id,
                        detail.get("y_pred"), detail.get("y_proba"), detail.get("n_outcomes_updated"))
            if tracker is not None:
                relaunch_stats.clear_live_failure(tracker, candidate.run_id)
            return PredictOutcome(candidate=candidate, ok=True, detail=detail, started_at=started_at, finished_at=finished_at)
        except (StaleTargetError, ShortHistoryError) as exc:
            # Cible arrêtée chez le fournisseur (MTF=F depuis le 2025-12-26) ou dont il ne sert plus qu'un bout d'historique (CT=F depuis le
            # 2026-12-10) : pas un défaut du modèle, et le relancer n'y changerait rien.
            # Une ligne au journal, aucune note `live_failure` (elle proposerait une relance sur /sante), la passe continue.
            logger.warning("SKIP  target=%s horizon=%s run_id=%s : %s", candidate.target, candidate.horizon, candidate.run_id, exc)
            if tracker is not None:
                relaunch_stats.clear_live_failure(tracker, candidate.run_id)
            return PredictOutcome(candidate=candidate, ok=False, error=str(exc), started_at=started_at,
                                  finished_at=datetime.now(UTC).isoformat(), skipped=True,
                                  stale_target=isinstance(exc, StaleTargetError))
        except Exception as exc:
            finished_at = datetime.now(UTC).isoformat()
            if _vanished(exc):
                # La liste des candidats est lue au début d'une passe de plusieurs heures ; un duel gagné entre-temps remplace le champion et
                # supprime l'ancien run. Ce n'est pas un échec du modèle : le 01/12/2026, 46 des 55 « modèles en échec » de /sante étaient ces runs.
                logger.info("SKIP  target=%s horizon=%s run_id=%s (remplacé pendant la passe)", candidate.target, candidate.horizon,
                            candidate.run_id)
                if tracker is not None:
                    relaunch_stats.clear_live_failure(tracker, candidate.run_id)
                return PredictOutcome(candidate=candidate, ok=False, error=str(exc), started_at=started_at, finished_at=finished_at, skipped=True)
            disk_full = _is_disk_full(exc)
            if disk_full:
                self.summary.aborted = (f"Disque plein pendant la prédiction de {candidate.target} (horizon {candidate.horizon}) : {exc}. Les "
                                        f"{self.remaining - 1} prédiction(s) suivante(s) échoueraient de même : arrêt. Libère de la place sur "
                                        f"{_root_hint()} (`patrick storage evict --feature-cache-gb 100`, anciennes sauvegardes) puis relance.")
                logger.error(self.summary.aborted)  # un seul message, pas une traceback par cible
            else:
                logger.exception("FAIL  target=%s horizon=%s run_id=%s", candidate.target,
                                 candidate.horizon, candidate.run_id)
            if tracker is not None and not disk_full:               # le disque n'est pas la faute du modèle : pas de note `live_failure`
                relaunch_stats.record_live_failure(tracker, candidate.run_id, str(exc))
            return PredictOutcome(candidate=candidate, ok=False, error=str(exc), started_at=started_at, finished_at=finished_at)

    def now(self) -> datetime:
        return utc_now()

    def reserve(self, symbol: str):
        return _reserved(symbol, self.db_path)

    # --- Un calcul par modèle après chaque clôture (ADR 0050) ---

    def run_once_per_close(self, candidates: list[PredictCandidate]) -> None:
        """Actif par actif, chacun réservé le temps de son calcul. Un actif réservé par un autre processus est laissé pour la fin : ses modèles
        sont alors le plus souvent à jour. S'il reste réservé sans avancer, il est calculé quand même : un doublon vaut mieux qu'un signal
        manquant.

        Les modèles suivis d'abord, puis ceux en retard, tous actifs confondus, puis les autres : un actif qui a des modèles dans plusieurs groupes
        est visité plusieurs fois. Un actif réservé ailleurs est regardé une seconde fois avant le groupe suivant, sans attendre."""
        if self.conn is not None:
            with contextlib.suppress(sqlite3.Error):                   # illisible : au pire un doublon
                self.computed_before = live_computed.moments(self.conn)
        self.wanted = candidates
        groups: dict[int, dict[str, list[PredictCandidate]]] = {rank: {} for rank in RANKS}
        for c in candidates:
            groups[_rank(c)].setdefault(split_run_label(c.target)[0], []).append(c)
        waiting: list[tuple[str, list[PredictCandidate]]] = []
        for rank in RANKS:
            waiting += self._visit(list(groups[rank].items()))
            if waiting and rank != RANKS[-1] and not self.over:
                waiting = self._visit(waiting)
            if self.over:
                break
        last_progress = time.monotonic()
        while waiting and not self.over and not self.out_of_time():
            before = sum(len(members) for _, members in waiting)
            waiting = self._visit(waiting)
            if sum(len(members) for _, members in waiting) < before:
                last_progress = time.monotonic()
            elif waiting and time.monotonic() - last_progress > RESERVED_WAIT_MAX_S:
                logger.warning("%s : réservés par un autre processus qui n'avance plus, calculés sans attendre.", ", ".join(dict.fromkeys(symbol for symbol, _ in waiting)))
                for _, members in waiting:
                    self.run(self._due(members))
                    if self.over:
                        break
                break
            elif waiting:
                time.sleep(RESERVED_POLL_S)
        n_done = sum(o.up_to_date for o in self.summary.outcomes)
        if n_done:
            logger.info("%d modèle(s) déjà calculé(s) depuis la dernière clôture de leur marché : pas refaits.", n_done)

    def _just_done_elsewhere(self, c: PredictCandidate) -> bool:
        """Calculé par un autre processus depuis le début de cette passe, il y a moins de `JUST_DONE_S`, et depuis la dernière clôture : la barre
        manque à la source (sinon le modèle serait à jour), la redemander aussitôt donnerait le même signal. Plus tard, on réessaie : elle est
        peut-être arrivée."""
        if self.conn is None:
            return False
        try:
            moment = live_computed.moment(self.conn, c.run_id)
        except sqlite3.Error:
            return False
        if moment is None or moment == self.computed_before.get(c.run_id):
            return False
        if (self.now() - parse_utc(moment)).total_seconds() > JUST_DONE_S:
            return False
        symbol = split_run_label(c.target)[0]
        return last_closed_session(symbol, "yfinance", parse_utc(moment)) == last_closed_session(symbol, "yfinance", self.now())

    def _count_done_elsewhere(self) -> None:
        """Heure limite : ce qu'un autre processus a calculé sans que cette passe y soit revenue est à jour, pas reporté. Lecture seule."""
        seen = {o.candidate.run_id for o in self.summary.outcomes}
        self._due([c for c in self.wanted if c.run_id not in seen], only_up_to_date=True)

    def _visit(self, families: list[tuple[str, list[PredictCandidate]]]) -> list[tuple[str, list[PredictCandidate]]]:
        """Calcule ce qui reste à faire de chaque actif libre ; renvoie, pour les actifs réservés ailleurs, les modèles encore à faire."""
        busy = []
        for symbol, members in families:
            due = self._due(members)
            if not due:
                continue
            with self.reserve(symbol) as ours:
                if ours:
                    self.run(self._due(due))             # relu sous la réservation : un autre processus vient peut-être de les finir
                else:
                    busy.append((symbol, due))
            if self.over:
                return []
            # Ce que l'autre processus vient de finir est compté tout de suite : le compte à rebours de /sante lit ces lignes.
            busy = [(s, still) for s, models in busy if (still := self._due(models))]
        return busy

    def _due(self, members: list[PredictCandidate], only_up_to_date: bool = False) -> list[PredictCandidate]:
        """Les modèles à calculer ; les autres (déjà à jour, ou en pause après trop d'échecs) sont comptés comme faits (la progression avance).
        `only_up_to_date` : ne compte que ceux qui sont à jour."""
        due, done = [], Counter()
        for c in members:
            up_to_date = not _is_due(self.conn, c.run_id, c.target, self.now()) or self._just_done_elsewhere(c)
            if not up_to_date and (only_up_to_date or not (self.conn is not None and live_pause.is_paused(self.conn, c.run_id, self.now()))):
                due.append(c)
                continue
            if up_to_date:
                done[split_run_label(c.target)[0]] += 1
            else:
                logger.info("EN PAUSE target=%s horizon=%s run_id=%s : %d jours d'échec ou plus, un essai tous les %d jours", c.target, c.horizon,
                            c.run_id, live_pause.PAUSE_AFTER, live_pause.RETRY_DAYS)
            now = datetime.now(UTC).isoformat()
            self.report(PredictOutcome(candidate=c, ok=False, started_at=now, finished_at=now, skipped=True, up_to_date=up_to_date,
                                       paused=not up_to_date))
        for symbol, n_done in done.items():
            logger.info("À JOUR target=%s n=%d", symbol, n_done)      # compté par `night_report` pendant la passe
        return due


# --- Un calcul par modèle après chaque clôture de son marché (ADR 0050) ------------------------------------------------

RESERVED_POLL_S = 5.0                # entre deux regards sur les actifs réservés par un autre processus
JUST_DONE_S = 3600.0                 # un modèle calculé ailleurs sans sa dernière clôture n'est pas retenté avant ce délai
RESERVED_WAIT_MAX_S = 3600.0         # sans aucun progrès de l'autre processus : bien plus que les modèles d'un actif


def _is_due(conn, run_id: str, target: str, now: datetime, split: str = "live") -> bool:
    """Une séance de son marché s'est terminée depuis le dernier calcul du modèle. Base illisible : à calculer."""
    if conn is None:
        return True
    try:
        through = live_computed.through(conn, live_computed.key(run_id, split))
    except sqlite3.Error as exc:
        logger.warning("trace du dernier calcul illisible pour %s : %s", run_id, exc)
        return True
    return through is None or through < last_closed_session(split_run_label(target)[0], "yfinance", now).isoformat()


def asset_lock_path(target: str, db_path: str | None = None) -> Path:
    """Verrou de l'actif d'une étiquette de cible, dans un dossier voisin de la base. Le préfixe évite les noms réservés de Windows (`CON`...)."""
    return Path(f"{db_path or trackdb.default_db_path()}.live-locks") / f"asset-{quote(split_run_label(target)[0], safe='')}.lock"


@contextmanager
def _reserved(symbol: str, db_path: str | None) -> Iterator[bool]:
    """Réserve un actif à ce processus le temps du bloc. Faux : un autre processus le tient. Le système libère le verrou d'un processus mort ;
    un verrou impossible à poser (dossier en lecture seule...) n'empêche jamais une prédiction."""
    lock, ours, held = file_lock(asset_lock_path(symbol, db_path)), True, False
    try:
        lock.__enter__()
        held = True
    except LockTimeout:
        ours = False
    except OSError as exc:
        logger.warning("réservation de %s impossible, calcul sans elle : %s", symbol, exc)
    try:
        yield ours
    finally:
        if held:
            lock.__exit__(None, None, None)


def _venue(target: str) -> tuple[str, str]:
    """Place de cotation d'une cible, pour savoir si d'autres actifs y ont coté : dans une même région du calendrier (Tokyo et Hong Kong, Paris et
    Francfort), les jours fériés diffèrent. Un indice hors des États-Unis n'a pas de suffixe de place : il est seul dans la sienne."""
    symbol = split_run_label(target)[0]
    asset_class = classify_asset_class(symbol)
    if symbol.startswith("^") and asset_class not in ("equities_us", "volatility_index"):
        return asset_class, symbol
    return asset_class, symbol.rpartition(".")[2] if "." in symbol else ""


def predict_for_funds(candidates: list[PredictCandidate], run, db_path: str | None = None) -> RunSummary:
    """Les prédictions utiles aux fonds, juste avant leur cycle : `run(candidats)` une fois, puis une seconde pour les modèles qui n'ont toujours
    pas la dernière clôture de leur marché. Deux cas : le marché a clôturé pendant la phase (minuit UTC pour les cryptos et les devises), ou la
    source n'avait pas encore la barre de cet actif alors que d'autres de la même place l'ont eue (sinon : jour férié, rien à redemander)."""
    begun = utc_now()
    summary = run(candidates)
    if getattr(summary, "aborted", None) or getattr(summary, "stopped", None):
        return summary
    ended = utc_now()

    def closed(candidate: PredictCandidate, now: datetime) -> date:
        return last_closed_session(split_run_label(candidate.target)[0], "yfinance", now)

    conn = _open_failure_tracker(db_path)
    try:
        # Un modèle en pause n'est ni à reprendre, ni la preuve que sa place a coté.
        paused = {c.run_id for c in candidates if conn is not None and live_pause.is_paused(conn, c.run_id, ended)}
        due = [c for c in candidates if c.run_id not in paused and _is_due(conn, c.run_id, c.target, ended)]
    finally:
        if conn is not None:
            conn.close()
    still_due = {c.run_id for c in due} | paused
    open_venues = {_venue(c.target) for c in candidates if c.run_id not in still_due}
    late = [c for c in due if closed(c, ended) > closed(c, begun) or _venue(c.target) in open_venues]
    if late:
        logger.info("%d modèle(s) des fonds sans la dernière clôture de leur marché : repris avant le cycle.", len(late))
        again = run(late)
        redone = {o.candidate.run_id: o for o in again.outcomes}
        summary.outcomes = [redone.get(o.candidate.run_id, o) for o in summary.outcomes]
        summary.aborted, summary.stopped = again.aborted, again.stopped
    return summary


# --- Marqueur de passe : une passe complète par jour, pas une par processus ---------------------------------------------

PASS_STATE_FILE = "live_pass.json"
ENV_MIN_GAP_H = "PATRICK_LIVE_REFRESH_MIN_GAP_H"
DEFAULT_MIN_GAP_H = 12.0
MAX_RUNNING_H = 24.0                 # une passe « en cours » plus vieille est une passe morte, quoi qu'en dise le numéro de processus
_FIGURES = ("total", "done", "failed", "judged", "judged_right")
_LAST_PASS = ("finished_at", "finished_source", *_FIGURES)      # les champs de la dernière passe TERMINÉE : gardés pendant la suivante


def pass_state_path() -> Path:
    return paths.home_dir() / PASS_STATE_FILE


def read_pass_state() -> dict:
    try:
        data = json.loads(pass_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_pass_state(state: dict) -> None:
    """Écriture atomique (fichier temporaire puis remplacement) ; une panne est journalisée, jamais levée : le marqueur ne doit pas arrêter
    une prédiction (sans lui, la passe suivante se fait, comme avant)."""
    path = pass_state_path()
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        logger.warning("marqueur de passe live non écrit : %s", path, exc_info=True)


def min_gap_hours() -> float:
    try:
        return max(0.0, float(os.environ.get(ENV_MIN_GAP_H, DEFAULT_MIN_GAP_H)))
    except ValueError:
        return DEFAULT_MIN_GAP_H


def _pass_is_alive(state: dict, now: datetime) -> bool:
    started = parse_utc(state["started_at"])
    if (now - started).total_seconds() > MAX_RUNNING_H * 3600:
        return False
    return jobs_db.worker_process_alive(state.get("pid"), started.strftime("%Y-%m-%d %H:%M:%S"))


def recent_pass(now: datetime | None = None) -> dict | None:
    """La passe d'un AUTRE processus qui rend celle-ci inutile : `{**marqueur, "why": "running"}` si elle tourne dans un processus vivant,
    `{**marqueur, "why": "recent"}` si une passe complète a fini depuis moins de `min_gap_hours()` heures ; sinon `None` (il faut la faire).
    Un marqueur illisible, absent ou incohérent ne dispense jamais de rien."""
    gap = min_gap_hours()
    if gap <= 0:
        return None
    state, now = read_pass_state(), now or utc_now()
    try:
        if state.get("running") and state.get("pid") != os.getpid() and _pass_is_alive(state, now):
            return {**state, "why": "running"}
        finished = state.get("finished_at")
        if finished and 0 <= (now - parse_utc(finished)).total_seconds() < gap * 3600:
            return {**state, "why": "recent"}
    except (KeyError, TypeError, ValueError):
        return None
    return None


def useless_pass(candidates: list[PredictCandidate], db_path: str | None = None) -> dict | None:
    """`recent_pass`, sauf qu'une passe récente ne dispense plus de rien si un modèle attend le calcul d'une clôture plus récente : une passe finie
    à 17 h aurait fait manquer le signal du soir (ADR 0050). Un modèle qui échoue depuis des jours faute de colonnes (`relaunch_stats.live_failure`)
    ou en pause (`live_pause`) ne compte pas : il échouerait encore."""
    other = recent_pass()
    if other is None or other["why"] != "recent":
        return other
    conn = _open_failure_tracker(db_path)
    if conn is None:
        return other
    try:
        now = utc_now()
        n_due = sum(_is_due(conn, c.run_id, c.target, now) and relaunch_stats.live_failure(conn, c.run_id) is None
                    and not live_pause.is_paused(conn, c.run_id, now) for c in candidates)
    finally:
        conn.close()
    if not n_due:
        return other
    logger.info("une autre passe est %s, mais %d modèle(s) n'ont pas la dernière clôture de leur marché : la passe se fait.", describe_pass(other), n_due)
    return None


def begin_pass(source: str) -> None:
    previous = read_pass_state()
    state = {k: previous[k] for k in _LAST_PASS if k in previous}
    state.update(running=True, pid=os.getpid(), started_at=utc_now().isoformat(), source=source)
    _write_pass_state(state)


def end_pass(source: str, completed: bool, figures: dict) -> None:
    """Une passe interrompue (disque plein, exception) ne compte pas : `finished_at` garde la valeur de la dernière passe terminée."""
    previous = read_pass_state()
    state = {k: previous[k] for k in _LAST_PASS if k in previous}
    if completed:
        state.update(finished_at=utc_now().isoformat(), finished_source=source, **{k: int(figures.get(k) or 0) for k in _FIGURES})
    state.update(running=False, pid=os.getpid(), source=source)
    _write_pass_state(state)


@contextmanager
def tracked_pass(source: str) -> Iterator[dict]:
    """`with tracked_pass("nightly") as figures:` : marque la passe en cours, puis terminée si le corps a posé `figures["completed"] = True`
    (avec les chiffres `total`, `done`, `failed`, `judged`, `judged_right`) ; une sortie par exception ou par retour anticipé ne la marque pas."""
    begin_pass(source)
    figures: dict = {"completed": False}
    try:
        yield figures
    finally:
        end_pass(source, bool(figures["completed"]), figures)


def describe_pass(other: dict) -> str:
    """La passe d'un autre processus, en une proposition de journal (`recent_pass`)."""
    if other.get("why") == "running":
        return f"en cours dans le processus {other.get('pid')} ({other.get('source')})"
    return f"terminée à {other.get('finished_at')} ({other.get('finished_source')})"


def summary_figures(summary: RunSummary, total: int) -> dict:
    details = [o.detail or {} for o in summary.outcomes]
    return {"total": total, "done": len(summary.outcomes), "failed": len(summary.failures),
            "judged": sum(int(d.get("n_outcomes_updated") or 0) for d in details),
            "judged_right": sum(int(d.get("n_outcomes_right") or 0) for d in details)}


# --- Actualisation au lancement de l'app --------------------------------

_state_lock = threading.Lock()
_state: dict = {"running": False, "done": 0, "total": 0, "failed": 0, "judged": 0, "judged_right": 0,
                "started_at": None, "finished_at": None}
_started = False
_stop = threading.Event()

# Une app laissée ouverte plusieurs jours doit continuer à prédire et à juger : on regarde toutes les 30 min si le jour a changé.
REFRESH_CHECK_SECONDS = 30 * 60


def _fund_cells(db_path: str | None = None) -> set[tuple[str, int]]:
    """Les (cible, horizon) dont un fonds a besoin du signal du jour : les modèles que le pilote automatique de chaque stratégie
    retiendrait (sélection sans la limite de fraîcheur : c'est justement le signal à renouveler), ceux des règles saisies à la main et ceux
    que les fonds combinés lisent sans les trader (modèles des indices de volatilité, `fund/combo.py`)."""
    from patrick.fund import autopilot, combo, selection, store

    conn = trackdb.connect(db_path)
    try:
        policies = {}                          # deux fonds aux mêmes règles (capital ou enveloppe différents) : une seule sélection
        for strategy in store.list_strategies(conn):
            stored = store.get_autopilot(conn, strategy["strategy_id"])
            if stored and stored.get("enabled"):
                policies[dataclasses.replace(autopilot.Settings.from_dict(stored.get("settings")).selection, fresh_days=365)] = None
        cells: set[tuple[str, int]] = {(m["target"], m["horizon"]) for policy in policies for m in selection.select_models(conn, policy)["selected"]}
        for (config_json,) in conn.execute("SELECT config_json FROM fund_rule").fetchall():
            trial_id = json.loads(config_json).get("trial_id")
            row = conn.execute("SELECT run.target, run.horizon FROM trial JOIN run ON run.run_id = trial.run_id "
                               "WHERE trial.trial_id = ?", (trial_id,)).fetchone() if trial_id else None
            if row:
                cells.add((row[0], row[1]))
        cells |= combo.auxiliary_cells(conn)
        return cells
    finally:
        conn.close()


def split_for_funds(candidates: list[PredictCandidate], db_path: str | None = None) -> tuple[list[PredictCandidate], list[PredictCandidate]]:
    """`(prioritaires, autres)` : les candidats dont un fonds a besoin passent en premier, pour que son cycle ne dépende pas des quelque
    2 000 autres prédictions (environ 13 h : la tâche de nuit était interrompue avant le cycle). L'ordre d'origine est gardé dans chaque
    lot. Aucun fonds concerné, ou une panne du calcul : `([], candidates)`, l'appelant garde alors l'ordre d'avant (tout, puis le cycle)."""
    try:
        needed = _fund_cells(db_path)
    except Exception:
        logger.exception("ÉTAPE EN ÉCHEC step=modèles utiles aux fonds : ordre d'origine conservé")
        return [], list(candidates)
    first = [c for c in candidates if (c.target, c.horizon) in needed]
    return first, [c for c in candidates if (c.target, c.horizon) not in needed]


def run_autopilots(db_path: str | None = None) -> list[dict]:
    """Un cycle du pilote automatique des fonds pour chaque stratégie activée : sélection des modèles, règles, ordres
    échus. Avant lui, les règles saisies à la main qui suivent le champion passent au nouveau champion (un meilleur modèle
    entraîné entre-temps). À lancer APRÈS les prédictions du jour (il lit leurs signaux). Une erreur sur une stratégie est
    dans son compte rendu, jamais levée ; l'appelant protège le reste.

    Les fonds combinés qui lisent un agent RL passent en dernier : leurs agents sont d'abord rejoués sur les données du jour (`rl/live.py`,
    quelques dizaines de secondes par agent), pour que les autres fonds n'attendent pas ce calcul."""
    from patrick.fund import autopilot, combo, systematic
    from patrick.rl import live as rl_live

    conn = trackdb.connect(db_path)
    try:
        for rolled in annex_step("suivi du champion par les règles", lambda: list(systematic.roll_to_champions(conn)), []):
            if "error" in rolled:
                logger.warning("règle %s : le champion n'a pas pu la remplacer (%s)", rolled["rule_id"], rolled["error"])
            else:
                logger.info("règle %s remplacée par %s (nouveau champion, essai %s) : %s ordre(s) de l'ancien modèle supprimé(s)",
                            rolled["retired"], rolled["created"], rolled["trial_id"], rolled.get("purged_orders", 0))
        reports = autopilot.run_all(conn, needs_rl=False)
        # en échec, les fonds combinés tournent quand même, sans l'avis du RL du jour
        for done in annex_step("positions des agents RL", lambda: list(rl_live.refresh(conn, combo.rl_jobs_needed(conn))), []):
            logger.info("agent RL %s : %s (%s position(s) écrite(s))", done["job_id"], done["status"], done.get("written", 0))
        reports += autopilot.run_all(conn, needs_rl=True)
    finally:
        conn.close()
    for report in reports:
        if "error" in report:
            logger.error("autopilot %s : %s", report["strategy_id"], report["error"])
        else:
            logger.info("autopilot %s : %d modèle(s), %d ordre(s) placé(s), %d en attente", report["strategy_id"],
                        report["selected"], report["placed"], report["pending"])
    return reports


def refresh_metric_panel(db_path: str | None = None) -> dict | None:
    """Rattrape le panneau de métriques (ADR 0023 : AUC_dir, Brier_up, MCC_4cls, Acc_dir_p) des modèles évalués avant qu'il existe, à partir de
    leurs prédictions en base (`tracking/metric_backfill.py`, ajout seulement). Ne fait rien une fois tout rattrapé ; une panne est journalisée,
    jamais levée."""
    from patrick.tracking import metric_backfill

    report = annex_step("panneau de métriques", lambda: _with_base(db_path, metric_backfill.backfill))
    if report and report["n_rows"]:
        logger.info("panneau de métriques rattrapé : %d essai(s), %d mesure(s) ajoutée(s) en %.0f s", report["n_touched"], report["n_rows"],
                    report["seconds"])
    return report


def refresh_pooled_signal(db_path: str | None = None) -> dict | None:
    """Tient à jour l'AUC regroupée par paire cible-horizon (`tracking/pooled_signal.py`), lue par la Synthèse et les cartes de lots.
    À lancer après les prédictions du jour ; une panne est journalisée, jamais levée."""
    from patrick.tracking import pooled_signal

    report = annex_step("signal regroupé", lambda: _with_base(db_path, pooled_signal.refresh_if_stale))
    if report and report["refreshed"]:
        logger.info("AUC regroupée recalculée : %d paire(s), %d significative(s)", report["n_pairs"], report["n_significant"])
    return report


def write_weekly_report(db_path: str | None = None) -> str | None:
    """Écrit le rapport de la semaine écoulée s'il n'existe pas encore (`tracking/weekly_report.py`) ; renvoie son chemin. À lancer après
    les prédictions du jour ; une panne est journalisée, jamais levée."""
    from patrick.tracking import weekly_report

    written = annex_step("rapport hebdomadaire",
                         lambda: _with_base(db_path, lambda conn: weekly_report.write_if_due(conn, folder=weekly_report.default_folder(db_path))))
    if written is not None:
        logger.info("rapport hebdomadaire écrit : %s", written)
    return str(written) if written is not None else None


def refresh_health_state(db_path: str | None = None) -> str | None:
    """L'état de santé du jour, gardé pour l'historique de /sante et écrit en JSON pour une tâche planifiée (`tracking/health_history.py`)."""
    from patrick.tracking import health, health_history

    def use(conn) -> str:
        items = health.checks(conn, db_file=db_path)
        health_history.record(items, db_path, complete=True)
        return health.overall(items)
    return annex_step("état de santé du jour", lambda: _with_base(db_path, use))


def refresh_predictions_snapshot(db_path: str | None = None, background: bool = True) -> None:
    """Les signaux sont écrits : recalcule le tableau de /predictions (`webapp/predictions_snapshot.py`) et les autres vues lourdes
    (`webapp/cached_views.py`) maintenant, pour qu'elles soient prêtes à l'ouverture des pages. `background=True` : fil séparé (l'app) ; sinon dans ce processus (tâche de nuit). Une erreur
    est journalisée, jamais propagée."""
    def step() -> None:
        from patrick.webapp import cached_views, predictions_snapshot

        if background:
            predictions_snapshot.request_refresh(db_path)
            cached_views.request_all_refresh(db_path, force=True)  # les autres pages lourdes (accueil, fonds, analyse...) : vues en cache, une par une
        else:
            predictions_snapshot.refresh_if_stale_sync(db_path)
            cached_views.refresh_all_sync(db_path, force=True)
    annex_step("vues des pages", step)


def refresh_status() -> dict:
    """Copie de l'état d'avancement (affiché en tête de /predictions)."""
    with _state_lock:
        return dict(_state)


def refresh_due(last_day: date | None, today: date) -> bool:
    """Une actualisation par jour (UTC) : la première au lancement, puis dès que le jour a changé."""
    return last_day is None or today > last_day


def _adopt_pass(other: dict) -> None:
    """Une autre passe (tâche de nuit, ou l'app lancée avant) a déjà fait, ou fait, le travail : la page montre SES chiffres au lieu de
    « 0 / 0 », et ce processus ne recalcule rien."""
    with _state_lock:
        if other.get("why") == "recent":
            _state.update(running=False, finished_at=other.get("finished_at"), **{k: int(other.get(k) or 0) for k in _FIGURES})
        else:
            _state.update(running=False)


def _refresh_once(db_path: str | None = None) -> None:
    conn = trackdb.connect(db_path)
    try:
        candidates = find_predictable_candidates(conn)
    finally:
        conn.close()
    other = useless_pass(candidates, db_path)
    if other is not None:
        logger.info("passe live non refaite : une autre passe est %s ; %s=0 pour forcer.", describe_pass(other), ENV_MIN_GAP_H)
        _adopt_pass(other)
        if other["why"] != "running":
            _app_shadow_round(db_path)           # la nuit a pu finir les champions et reporter les ombres à son heure limite
        return
    with _state_lock:
        _state.update(running=True, done=0, failed=0, judged=0, judged_right=0, total=len(candidates),
                      started_at=datetime.now(UTC).isoformat(), finished_at=None)

    def _progress(outcome: PredictOutcome) -> None:
        detail = outcome.detail or {}
        with _state_lock:
            _state["done"] = min(_state["done"] + 1, _state["total"])      # un modèle repris avant le cycle des fonds passe deux fois ici
            _state["failed"] += 0 if outcome.ok or outcome.skipped else 1
            _state["judged"] += int(detail.get("n_outcomes_updated") or 0)
            _state["judged_right"] += int(detail.get("n_outcomes_right") or 0)

    first, rest = split_for_funds(candidates, db_path)
    if not first:
        first, rest = candidates, []             # aucun fonds concerné : tout, puis le cycle (l'ordre d'avant)
    predict = partial(run_daily_predictions, db_path=db_path, on_item=_progress, pace=priority.wait_for_idle)
    try:
        with tracked_pass("app") as figures:
            aborted = getattr(predict_for_funds(first, predict, db_path), "aborted", None)
            # les signaux utiles aux fonds sont écrits : le pilote automatique les traite sans attendre le reste
            annex_step("cycle des fonds", lambda: run_autopilots(db_path))
            if rest and not aborted:
                aborted = getattr(predict(rest), "aborted", None)
            with _state_lock:
                figures.update({k: _state[k] for k in _FIGURES}, completed=not aborted)      # un disque plein ne compte pas comme une passe faite
        refresh_pooled_signal(db_path)
        refresh_metric_panel(db_path)
        write_weekly_report(db_path)
        refresh_predictions_snapshot(db_path)
    finally:
        with _state_lock:
            _state.update(running=False, finished_at=datetime.now(UTC).isoformat())
    if not aborted:
        _app_shadow_round(db_path)


def _app_shadow_round(db_path: str | None) -> None:
    """CO28 : les ombres après tout le reste (une à deux heures de calcul, invisibles à l'écran) ; le tableau des prédictions n'est refait que si
    un champion a changé."""
    done = shadow_round(db_path, pace=priority.wait_for_idle)
    if done["promoted"] or done["replaced"]:
        refresh_predictions_snapshot(db_path)


def _refresh_loop(db_path: str | None = None) -> None:
    """Prédit et juge au lancement, puis une fois par jour tant que l'app reste ouverte. Une erreur est loggée, jamais
    propagée : la boucle continue et retente au prochain tour."""
    last_day: date | None = None
    while True:
        today = utc_today()
        if refresh_due(last_day, today):
            last_day = today
            try:
                _refresh_once(db_path)
            except Exception:
                logger.exception("live refresh failed")
                with _state_lock:
                    _state.update(running=False, finished_at=datetime.now(UTC).isoformat())
        if _stop.wait(REFRESH_CHECK_SECONDS):
            return


def start_background_refresh(db_path: str | None = None) -> None:
    """Lance en tâche de fond la boucle d'actualisation quotidienne (jamais deux ; désactivable par
    `PATRICK_LIVE_REFRESH=0`). Ne bloque ni le démarrage ni les pages."""
    global _started
    if os.environ.get("PATRICK_LIVE_REFRESH", "1") == "0":
        return
    with _state_lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_refresh_loop, args=(db_path,), name="live-refresh", daemon=True).start()
