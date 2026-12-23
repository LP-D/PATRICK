"""Suivi des relances conseillées : quelle suggestion a produit quel job, ce que le duel des champions en a fait, quels modèles ne savent plus prédire.

Tout est de la mesure, jamais une décision : une écriture qui échoue (base verrouillée, table pas encore migrée dans un worker démarré avant la mise à jour)
ne doit jamais faire échouer un lancement, un duel ou une prédiction, donc chaque fonction d'écriture avale `sqlite3.Error` et le dit par son retour.

Le conseiller s'en sert de deux façons, toutes deux inertes tant que la mesure est maigre :
- `suggestion_factor` : le taux de victoire au duel de chaque clé de suggestion, ramené vers le taux global (`PRIOR_WEIGHT`), borne le score entre
  `FACTOR_MIN` et `FACTOR_MAX` une fois `MIN_DUELS_PER_KEY` duels observés pour cette clé et `MIN_DUELS_TOTAL` au total ;
- `live_failure` : un modèle dont la prédiction quotidienne échoue `MIN_FAILURES` jours de suite faute de colonnes d'entrée déclenche la suggestion `inputs_lost`.
"""
from __future__ import annotations

import re
import sqlite3
from datetime import UTC, datetime

from patrick.tracking import live_pause

DECIDED = ("challenger_wins", "champion_wins")
# 15 duels par proposition (30 avant le 01/12/2026) : sur les 259 duels tranchés des relances conseillées, seules `derived_target` (121) et
# `overfit` (42) atteignaient 30 ; `class_balance` (11 victoires sur 16), `overconfident` (13 sur 27), `seed_check` (9 sur 23) et
# `unstable_features` (5 sur 10) restaient sans effet sur le score. Le rappel vers le taux global (`PRIOR_WEIGHT`) protège des petits échantillons.
MIN_DUELS_PER_KEY = 15
MIN_DUELS_TOTAL = 100
PRIOR_WEIGHT = 20.0
FACTOR_MIN, FACTOR_MAX = 0.7, 1.3
MIN_FAILURES = 3
_MISSING = re.compile(r"Training pool columns missing from the fresh data: \[(.*?)\]")


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")


def record_relaunch(conn: sqlite3.Connection, job_id: str, parent_run_id: str, key: str, source: str) -> bool:
    """Note que `job_id` vient de la suggestion `key` du conseiller pour `parent_run_id` (`source` : `batch` ou `form`)."""
    try:
        conn.execute("INSERT OR REPLACE INTO relaunch_log(job_id, parent_run_id, suggestion_key, source) VALUES (?, ?, ?, ?)",
                     (job_id, parent_run_id, key, source))
        conn.commit()
        return True
    except sqlite3.Error:
        return False


def record_duel(conn: sqlite3.Connection, *, job_id: str | None, run_id: str, target: str, horizon: int, decision: dict,
                duration_s: float | None = None, shadow: dict | None = None) -> bool:
    """Une ligne par duel (`decision` : le dictionnaire de `champion_duel._duel_one`). `shadow` : ce que la règle d'arrêt anticipé, observée sans agir, aurait fait."""
    shadow = shadow or {}
    linear = decision.get("linear_baseline") or {}
    beats = linear.get("challenger_beats_linear")
    values = (job_id, run_id, target, int(horizon), str(decision.get("decision")), decision.get("criterion"),
              decision.get("challenger_score", decision.get("challenger_f1_dir")), decision.get("champion_score", decision.get("champion_f1_dir")),
              duration_s, shadow.get("stop_fold"), shadow.get("best"), shadow.get("champion"), shadow.get("n_folds"))
    columns = ("job_id, run_id, target, horizon, decision, criterion, challenger_score, champion_score, duration_s, "
               "shadow_stop_fold, shadow_best, shadow_champion, n_folds")
    try:
        try:
            conn.execute(f"INSERT INTO duel_outcome({columns}, linear_score, beats_linear) VALUES ({', '.join('?' * 15)})",
                         (*values, linear.get("linear_score"), None if beats is None else int(bool(beats))))
        except sqlite3.OperationalError:
            # Base pas encore migrée (0065) : l'issue du duel est gardée sans la référence linéaire.
            conn.execute(f"INSERT INTO duel_outcome({columns}) VALUES ({', '.join('?' * 13)})", values)
        conn.commit()
        return True
    except sqlite3.Error:
        return False


def suggestion_stats(conn: sqlite3.Connection) -> dict:
    """`{"total": {"n", "wins"}, "by_key": {clé: {"n", "wins", "win_rate"}}}` sur les duels tranchés des jobs lancés depuis une suggestion."""
    out: dict = {"total": {"n": 0, "wins": 0}, "by_key": {}}
    try:
        rows = conn.execute(
            "SELECT l.suggestion_key, COUNT(*), SUM(d.decision = 'challenger_wins') FROM relaunch_log l JOIN duel_outcome d ON d.job_id = l.job_id "
            f"WHERE d.decision IN ({','.join('?' for _ in DECIDED)}) GROUP BY l.suggestion_key", DECIDED).fetchall()
    except sqlite3.Error:
        return out
    for key, n, wins in rows:
        wins = int(wins or 0)
        out["by_key"][key] = {"n": int(n), "wins": wins, "win_rate": wins / n}
        out["total"]["n"] += int(n)
        out["total"]["wins"] += wins
    return out


def suggestion_factor(stats: dict | None, key: str) -> float:
    """Multiplicateur (entre `FACTOR_MIN` et `FACTOR_MAX`) du score d'une suggestion selon ses victoires passées ; 1,0 tant que la mesure est maigre."""
    if not stats:
        return 1.0
    total, entry = stats["total"], stats["by_key"].get(key)
    if entry is None or entry["n"] < MIN_DUELS_PER_KEY or total["n"] < MIN_DUELS_TOTAL or total["wins"] == 0:
        return 1.0
    overall = total["wins"] / total["n"]
    shrunk = (entry["wins"] + PRIOR_WEIGHT * overall) / (entry["n"] + PRIOR_WEIGHT)
    return max(FACTOR_MIN, min(FACTOR_MAX, shrunk / overall))


# -- champions qui résistent --------------------------------------------------------------------------------------------
#
# Mesuré le 22/12/2026 sur 2 014 duels en AUC (15/11 au 19/12) : un challenger remplace le champion dans 36 % des cas quand le champion
# n'a encore repoussé personne, 33 % après une défaite, 20 % après deux ou plus. Calibré sur les 60 % de duels les plus anciens et
# mesuré sur les suivants, ce compte sépare 27 % de remplacements (moitié haute) de 19 % (moitié basse). Le SCORE du champion, lui, ne
# prédit rien dès qu'on le prend tel qu'il était avant le duel (19 % contre 24 %) : l'effet apparent (49 % sous 0,50, 14 % au-dessus de
# 0,58) vient de la mesure faite pendant le duel. Il n'entre donc pas dans le classement.

# Critères de duel qui mesurent une direction (les duels de valeur exacte se jugent sur une autre échelle).
AUC_CRITERIA = ("AUC_dir", "AUC_dir+Brier_up")
MAX_STREAK = 2                       # « deux défaites ou plus » : au-delà l'échantillon par case devient trop mince


def champion_record(conn: sqlite3.Connection) -> dict:
    """`{"streaks": {(cible, horizon): défaites d'affilée des challengers contre le champion en place}, "total": {"n", "wins"},
    "by_streak": {k: {"n", "wins"}}}` d'après `duel_outcome` rejoué dans l'ordre. Un champion nouveau remet le compte à zéro."""
    out: dict = {"streaks": {}, "total": {"n": 0, "wins": 0}, "by_streak": {}}
    try:
        rows = conn.execute("SELECT target, horizon, decision, criterion FROM duel_outcome ORDER BY decided_at, duel_id").fetchall()
    except sqlite3.Error:
        return out
    streaks = out["streaks"]
    for target, horizon, decision, criterion in rows:
        pair = (target, int(horizon))
        if decision in DECIDED and criterion in AUC_CRITERIA:
            before = min(streaks.get(pair, 0), MAX_STREAK)
            won = decision == "challenger_wins"
            for cell in (out["total"], out["by_streak"].setdefault(before, {"n": 0, "wins": 0})):
                cell["n"] += 1
                cell["wins"] += int(won)
            streaks[pair] = 0 if won else streaks.get(pair, 0) + 1
        elif decision in ("challenger_wins", "promoted_first"):
            streaks[pair] = 0                       # nouveau champion (suspect ou muet remplacé, premier modèle du couple)
    return out


def streak_factor(record: dict | None, target: str, horizons) -> float:
    """Multiplicateur (entre `FACTOR_MIN` et `FACTOR_MAX`) de la valeur d'une relance de `target` aux `horizons` : la moyenne, sur ces
    horizons, du taux de remplacement observé après autant de défaites d'affilée, rapporté au taux global. 1,0 pour un couple sans duel
    (rien à défendre) et tant que la mesure est maigre."""
    if not record or record["total"]["n"] < MIN_DUELS_TOTAL or record["total"]["wins"] == 0:
        return 1.0
    overall = record["total"]["wins"] / record["total"]["n"]
    factors = []
    for horizon in horizons:
        streak = record["streaks"].get((target, int(horizon)))
        cell = None if streak is None else record["by_streak"].get(min(streak, MAX_STREAK))
        if cell is None or cell["n"] < MIN_DUELS_PER_KEY:
            factors.append(1.0)
            continue
        shrunk = (cell["wins"] + PRIOR_WEIGHT * overall) / (cell["n"] + PRIOR_WEIGHT)
        factors.append(max(FACTOR_MIN, min(FACTOR_MAX, shrunk / overall)))
    return sum(factors) / len(factors) if factors else 1.0


# -- modèles qui ne savent plus prédire ---------------------------------------------------------------------------------

def record_live_failure(conn: sqlite3.Connection, run_id: str, error: str) -> bool:
    """Un échec de prédiction quotidienne ; `n` compte les échecs de suite (remis à zéro par `clear_live_failure`)."""
    reason = "missing_columns" if _MISSING.search(error or "") else "other"
    now = _now()
    try:
        conn.execute(
            "INSERT INTO live_failure(run_id, reason, detail, n, first_at, last_at) VALUES (?, ?, ?, 1, ?, ?) "
            # un jour de plus seulement : l'application relance les prédictions à chaque ouverture, plusieurs fois par jour
            "ON CONFLICT(run_id) DO UPDATE SET reason = excluded.reason, detail = excluded.detail, last_at = excluded.last_at, "
            "n = n + CASE WHEN substr(live_failure.last_at, 1, 10) < substr(excluded.last_at, 1, 10) THEN 1 ELSE 0 END",
            (run_id, reason, (error or "")[:400], now, now))
        conn.commit()
        return True
    except sqlite3.Error:
        conn.rollback()
        return False


def clear_live_failure(conn: sqlite3.Connection, run_id: str) -> bool:
    """Efface la note d'échec d'un modèle qui vient de réussir. Ne prend JAMAIS le verrou d'écriture quand il n'y a rien à effacer : un DELETE
    qui ne touche aucune ligne ouvre quand même une transaction d'écriture, que personne ne fermait (pas de commit), et la connexion de suivi,
    gardée ouverte pendant toute la boucle des prédictions du jour, bloquait alors le worker et le serveur pendant des heures."""
    try:
        if conn.execute("SELECT 1 FROM live_failure WHERE run_id = ?", (run_id,)).fetchone() is None:
            return True
        conn.execute("DELETE FROM live_failure WHERE run_id = ?", (run_id,))
        conn.commit()
        return True
    except sqlite3.Error:
        conn.rollback()
        return False


# Une note d'échec ne compte que si son modèle existe encore : un champion remplacé (run supprimé) n'a plus rien à prédire, sa note est caduque.
LIVE_MODEL_EXISTS = "EXISTS (SELECT 1 FROM run r WHERE r.run_id = lf.run_id)"
# En échec ces derniers jours, ou en pause (`live_pause`) : essayé tous les `RETRY_DAYS` jours seulement, il sortirait sinon du contrôle entre deux
# essais sans que rien soit réparé. Deux jours de marge pour une passe qui ne l'atteint pas à la date prévue ; au-delà, il n'est plus prédit.
FAILING_NOW = f"(last_at >= datetime('now', ?) OR (n >= {live_pause.PAUSE_AFTER} AND last_at >= datetime('now', ?)))"


def _window(days: int) -> tuple[str, str]:
    return f"-{int(days)} days", f"-{live_pause.RETRY_DAYS + 2} days"


def recent_failure_count(conn: sqlite3.Connection, days: int = 2) -> int:
    """Modèles encore existants dont la prédiction quotidienne a échoué ces `days` derniers jours (contrôle « Prédictions en échec » de /sante)."""
    try:
        return int(conn.execute(f"SELECT COUNT(*) FROM live_failure lf WHERE {FAILING_NOW} AND {LIVE_MODEL_EXISTS}",
                                _window(days)).fetchone()[0])
    except sqlite3.Error:
        return 0


def lost_series(conn: sqlite3.Connection, days: int = 2) -> list[dict]:
    """Séries d'entrée qui manquent aux prédictions quotidiennes de ces `days` derniers jours : `[{"series", "n_models"}]`, la plus
    répandue d'abord. Dès le premier jour (la suggestion `inputs_lost`, elle, attend `MIN_FAILURES` jours) : une seule série perdue peut
    arrêter des centaines de modèles (`OJ=F`, 300 modèles, 2026-11-12)."""
    try:
        rows = conn.execute(f"SELECT detail FROM live_failure lf WHERE reason = 'missing_columns' AND {FAILING_NOW} AND {LIVE_MODEL_EXISTS}",
                            _window(days)).fetchall()
    except sqlite3.Error:
        return []
    counts: dict[str, int] = {}
    for (detail,) in rows:
        found = _MISSING.search(detail or "")
        columns = re.findall(r"'([^']+)'", found.group(1)) if found else []
        for series in {_series_of(c) for c in columns}:
            counts[series] = counts.get(series, 0) + 1
    return [{"series": s, "n_models": n} for s, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]


def _series_of(column: str) -> str:
    """La série d'une variable : ce qui précède le premier suffixe en minuscules (`OJ=F_egarch_vol` -> `OJ=F`, `USD_CHF_vol_10d` -> `USD_CHF`)."""
    return re.split(r"_(?=[a-z])", column, maxsplit=1)[0]


def live_failure(conn: sqlite3.Connection, run_id: str) -> dict | None:
    """`{"reason", "n", "since", "missing": [colonnes…]}` si ce modèle échoue depuis au moins `MIN_FAILURES` jours de suite faute de colonnes, sinon `None`."""
    try:
        row = conn.execute("SELECT reason, detail, n, first_at FROM live_failure WHERE run_id = ?", (run_id,)).fetchone()
    except sqlite3.Error:
        return None
    if row is None or row[0] != "missing_columns" or row[2] < MIN_FAILURES:
        return None
    found = _MISSING.search(row[1] or "")
    missing = re.findall(r"'([^']+)'", found.group(1)) if found else []
    return {"reason": row[0], "n": int(row[2]), "since": row[3], "missing": missing}


# -- bilan des alertes actionnables (I34) ---------------------------------------------------------------------------------


def _wilson(wins: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n <= 0:
        return (0.0, 1.0)
    p = wins / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * (p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5 / (1 + z * z / n)
    return (max(0.0, centre - half), min(1.0, centre + half))


def alerts_backtest(conn: sqlite3.Connection) -> dict:
    """I34 (200 idées, 2026-12-11) : réussite des alertes actionnables (ADR 0034) depuis leur création. Une alerte (« run suspect »,
    « champion d'avant une correction »...) propose une relance ; elle a « vu juste » si la relance a gagné son duel contre le champion.
    Par clé de suggestion : duels tranchés, victoires, taux et intervalle de Wilson à 95 %, première alerte ; à comparer au taux des duels
    lancés SANS alerte (relances manuelles, runs neufs), la référence. Lecture seule."""
    out: dict = {"by_key": [], "advised": {"n": 0, "wins": 0}, "unadvised": {"n": 0, "wins": 0}}
    marks = ",".join("?" for _ in DECIDED)
    try:
        rows = conn.execute(
            "SELECT l.suggestion_key, COUNT(*), SUM(d.decision = 'challenger_wins'), MIN(l.created_at) FROM relaunch_log l "
            f"JOIN duel_outcome d ON d.job_id = l.job_id WHERE d.decision IN ({marks}) GROUP BY l.suggestion_key ORDER BY COUNT(*) DESC",
            DECIDED).fetchall()
        base = conn.execute(
            f"SELECT COUNT(*), SUM(decision = 'challenger_wins') FROM duel_outcome WHERE decision IN ({marks}) "
            "AND (job_id IS NULL OR job_id NOT IN (SELECT job_id FROM relaunch_log))", DECIDED).fetchone()
    except sqlite3.Error:
        return out
    for key, n, wins, first in rows:
        wins = int(wins or 0)
        lo, hi = _wilson(wins, int(n))
        out["by_key"].append({"key": key, "n": int(n), "wins": wins, "hit_rate": wins / n, "lo": lo, "hi": hi, "since": first})
        out["advised"]["n"] += int(n)
        out["advised"]["wins"] += wins
    out["unadvised"] = {"n": int(base[0] or 0), "wins": int(base[1] or 0)}
    for part in ("advised", "unadvised"):
        n, wins = out[part]["n"], out[part]["wins"]
        out[part]["hit_rate"] = wins / n if n else None
        out[part]["lo"], out[part]["hi"] = _wilson(wins, n)
    return out
