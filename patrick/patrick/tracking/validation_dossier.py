"""Dossier de validation d'un champion (I50 des 200 idées, 2026-12-11) : tout ce qui justifie sa promotion, en un seul fichier JSON
signé par son empreinte, pour l'archivage.

Contenu : la promotion (run, essai, date, motif), le manifeste du run (code, données, bibliothèques, plateforme), les mesures du holdout
de l'essai retenu (moyennes par pli et diagnostics), les tests DM (classe, Brier), le PBO de la paire, le DSR de la stratégie
longue-courte (page « Performance » d'un run), l'ensemble de confiance de modèles (MCS) et le test SPA, les duels, et le journal des
accès au holdout. Une partie impossible à calculer est notée `{"error": ...}` plutôt que d'empêcher le dossier.

Signature : SHA-256 du corps sérialisé (clés triées, flottants tels quels). `verify` recalcule l'empreinte ; elle prouve que le fichier
n'a pas changé depuis son export, pas qui l'a produit (pas de clé privée).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import sqlite3

FORMAT = "patrick-validation-dossier/1"


def _rows(conn: sqlite3.Connection, sql: str, args: tuple) -> list[dict]:
    cur = conn.execute(sql, args)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]


def _safe(fn):
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001 -- une partie manquante est notée dans le dossier, elle ne l'empêche pas
        return {"error": f"{type(exc).__name__}: {exc}"}


def _canonical(body: dict) -> bytes:
    return json.dumps(body, sort_keys=True, ensure_ascii=False, default=str, separators=(",", ":")).encode("utf-8")


def build(conn: sqlite3.Connection, target: str, horizon: int, *, mcs_reps: int = 500) -> dict:
    from patrick.tracking import live_record
    from patrick.tracking import stats as trackstats
    from patrick.tracking.manifest import build_manifest
    from patrick.validation import model_set

    champ = conn.execute("SELECT run_id, trial_id, promoted_at, reason, holdout_f1_dir FROM champion WHERE target = ? AND horizon = ?",
                         (target, horizon)).fetchone()
    if champ is None:
        raise KeyError(f"pas de champion pour {target} h{horizon}")
    run_id, trial_id, promoted_at, reason, f1 = champ
    regime_row = conn.execute("SELECT regime, algo, sampler, n_features, selector, params_json FROM trial WHERE trial_id = ?",
                              (trial_id,)).fetchone()
    regime = regime_row[0] if regime_row else "GLOBAL"

    def dsr():
        from patrick.analysis import sec_perf
        from patrick.analysis.context import Ctx
        from patrick.analysis.registry import get_frame
        fr = get_frame(conn, run_id, trial_id)
        if fr is None:
            return {"error": "run sans cadre d'analyse"}
        eq = sec_perf.equity(Ctx(conn, fr, {}))
        return {"dsr": eq.get("dsr"), "n_trials": eq.get("n_trials"), "cost_bps": eq.get("cost_bps")}

    body = {
        "format": FORMAT,
        "exported_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "target": target, "horizon": int(horizon),
        "promotion": {"run_id": run_id, "trial_id": trial_id, "promoted_at": promoted_at, "reason": reason, "holdout_f1_dir": f1,
                      "trial": dict(zip(("regime", "algo", "sampler", "n_features", "selector", "params_json"), regime_row, strict=True))
                      if regime_row else None},
        "manifest": _safe(lambda: build_manifest(conn, run_id)),
        "holdout_metrics": _safe(lambda: {r["metric"]: r["value"] for r in _rows(
            conn, "SELECT metric, AVG(value) AS value FROM fold_metric WHERE trial_id = ? AND split = 'holdout' GROUP BY metric", (trial_id,))}),
        "holdout_diagnostics": _safe(lambda: {r["metric"]: r["value"] for r in _rows(
            conn, "SELECT metric, value FROM holdout_diagnostic WHERE trial_id = ?", (trial_id,))}),
        "dm": _safe(lambda: _rows(conn, "SELECT kind, baseline, dm_stat, p_value FROM dm_result WHERE run_id = ?", (run_id,))),
        "dm_brier": _safe(lambda: _rows(conn, "SELECT baseline, brier_model, brier_baseline, dm_stat, p_value, n_obs FROM dm_brier_result "
                                              "WHERE run_id = ?", (run_id,))),
        "pbo": _safe(lambda: trackstats.pbo_for_target(conn, target, int(horizon), regime)),
        "dsr": _safe(dsr),
        "model_set": _safe(lambda: model_set.evaluate(conn, target, int(horizon), reps=mcs_reps)),
        "forward_test": _safe(lambda: live_record.forward_test(conn, target, int(horizon))),     # I36
        "duels": _safe(lambda: _rows(conn, "SELECT run_id, decision, criterion, challenger_score, champion_score, decided_at FROM duel_outcome "
                                           "WHERE target = ? AND horizon = ? ORDER BY decided_at", (target, horizon))),
        "holdout_access": _safe(lambda: _rows(conn, "SELECT accessed_at, purpose, run_id, holdout_start, holdout_end, n_rows FROM holdout_access "
                                                    "WHERE target = ? AND horizon = ? ORDER BY accessed_at", (target, horizon))),
    }
    body = json.loads(_canonical(body))           # même forme que relue d'un fichier (types JSON), pour une empreinte stable
    return {"dossier": body, "sha256": hashlib.sha256(_canonical(body)).hexdigest()}


def verify(document: dict) -> bool:
    body, digest = document.get("dossier"), document.get("sha256")
    return isinstance(body, dict) and isinstance(digest, str) and hashlib.sha256(_canonical(body)).hexdigest() == digest
