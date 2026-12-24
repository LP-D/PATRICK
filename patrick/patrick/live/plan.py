"""Simulation à blanc d'une nuit (IM24) : quels modèles passeraient, dans quel ordre, lesquels seraient sautés ou reportés, en combien de temps.

Rien n'est calculé, téléchargé, réservé ni écrit. La simulation déroule la VRAIE boucle (`refresh._PassLoop.run_once_per_close`) et les vrais
choix (`split_for_funds`, `order_stalest_first`, un calcul par clôture, pause après échecs, heure limite), avec une horloge qui avance de la durée
moyenne d'un modèle au lieu de le calculer : elle ne peut donc pas s'écarter de ce que ferait la nuit. Deux simplifications : tous les modèles
durent le même temps, et le second essai des modèles des fonds avant leur cycle (`predict_for_funds`) n'est pas simulé."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from patrick.live import refresh
from patrick.system import night_report
from patrick.tracking import champions
from patrick.tracking import db as trackdb

PACE_SESSIONS = 5                    # dernières phases du journal qui donnent la durée d'un modèle
PACE_MIN_MODELS = 20


class _Clock:
    def __init__(self, now: datetime):
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class _DryLoop(refresh._PassLoop):
    """La boucle de la passe, où traiter un modèle le note et avance l'horloge."""

    def __init__(self, total: int, db_path: str | None, conn, clock: _Clock, seconds: float, stop_at: datetime | None):
        super().__init__(total, None, db_path, None, False, False, None, 0, 1, None, stop_at, clock, conn)
        self.seconds, self.planned = seconds, []

    def now(self) -> datetime:
        return self.clock()

    @contextmanager
    def reserve(self, symbol: str) -> Iterator[bool]:
        yield True                                       # aucun verrou : une simulation ne retient pas une vraie passe

    def step(self, candidate: refresh.PredictCandidate) -> None:
        if self.out_of_time():
            return
        self.planned.append(candidate)
        self.clock.now += timedelta(seconds=self.seconds)
        self.report(refresh.PredictOutcome(candidate=candidate, ok=True))

    def result(self) -> dict:
        outcomes = self.summary.outcomes
        return {"total": self.total, "models": [{"run_id": c.run_id, "target": c.target, "horizon": c.horizon, "late": c.late, "followed": c.followed} for c in self.planned],
                "up_to_date": sum(o.up_to_date for o in outcomes), "paused": sum(o.paused for o in outcomes), "deferred": self.total - len(outcomes)}


def seconds_per_model(runs_dir: Path | None = None) -> float | None:
    """Durée moyenne d'un modèle dans les dernières phases de nuit d'au moins `PACE_MIN_MODELS` modèles (`daily_predict.log`) ; None sans journal."""
    spent = computed = 0.0
    done = [s for s in night_report.sessions(runs_dir) if s["first_start"] and s["ok"] + s["failed"] >= PACE_MIN_MODELS]
    for s in done[-PACE_SESSIONS:]:
        begun, last = (datetime.fromisoformat(s[k]) for k in ("first_start", "last"))
        spent += max(0.0, (last - begun).total_seconds())
        computed += s["ok"] + s["failed"] + s["skipped"]
    return spent / computed if computed and spent else None


def _serve(shadows: list, clock: _Clock, until: datetime | None, seconds: float) -> list:
    """Avance l'horloge d'une ombre à la fois jusqu'à `until` ; renvoie celles qui restent."""
    for index, _ in enumerate(shadows):
        if until is not None and clock() >= until:
            return shadows[index:]
        clock.now += timedelta(seconds=seconds)
    return []


def simulate(db_path: str | None = None, now: datetime | None = None, stop_at: datetime | None = None, seconds_per_model: float = 0.0,
             base_dir: str | None = None) -> dict:
    """`{"funds", "rest": {"total", "models", "up_to_date", "paused", "deferred"}, "shadows": {"n", "deferred"}, "seconds", "ends_at"}` d'une nuit
    qui commencerait à `now`, `stop_at` étant l'heure limite de ce qui suit le cycle des fonds."""
    now = now or datetime.now(UTC)
    clock = _Clock(now)
    conn = trackdb.connect(db_path)
    try:
        candidates = refresh.find_predictable_candidates(conn, base_dir)
        funds, rest = refresh.split_for_funds(candidates, db_path)
        if not funds:
            funds, rest = candidates, []
        first = _DryLoop(len(funds), db_path, conn, clock, seconds_per_model, None)
        first.run_once_per_close(funds)
        shadows = {"n": 0, "deferred": 0}
        waiting = [s for s in refresh.order_shadows(conn, refresh.shadows_to_predict(champions, conn)) if refresh.shadow_state(conn, s, clock()) == "due"]
        shadows["n"] = len(waiting)
        waiting = _serve(waiting, clock, refresh.shadow_slot_end(clock(), stop_at) or clock(), seconds_per_model)
        then = _DryLoop(len(rest), db_path, conn, clock, seconds_per_model, stop_at)
        then.run_once_per_close(refresh.order_stalest_first(rest, db_path))
        shadows["deferred"] = len(_serve(waiting, clock, stop_at, seconds_per_model))
    finally:
        conn.close()
    return {"funds": first.result(), "rest": then.result(), "shadows": shadows, "seconds": (clock.now - now).total_seconds(),
            "ends_at": clock.now}
