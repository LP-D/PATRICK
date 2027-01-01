"""Section « Second regard » d'un run (VF8 à VF11, VF13 et VF15, 2027-01-01) : des outils statistiques mesurés le 26/12, montrés à côté de ceux en place.

Affichage seul : aucun de ces chiffres n'entre dans un duel, dans la famille BH ou dans le choix d'un champion. Leurs limites mesurées
(`docs/research/quant-1-inference-2026-12-26.md` et `quant-2-probabilites-2026-12-26.md`) sont écrites dans la page."""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.analysis import stats_core as sc
from patrick.analysis.context import Ctx
from patrick.analysis.sec_tests import MAX_RIVALS, _value_model
from patrick.core.lazy import lazy_module
from patrick.validation import (
    conformal_online,
    model_set,
    multiplicity,
    score_corp,
    score_pit,
    small_sample,
)
from patrick.validation.diebold_mariano import diebold_mariano

stats = lazy_module("scipy.stats")

MIN_ROWS = 60
N_NULL = 200
ALPHA = 0.2                 # même niveau que `tracking.history.conformal_for_trial`
AUC_MARGIN = 0.05           # marge de la mesure du 26/12 : en dessous, deux modèles classent aussi bien
FIXED_B_MIN_HORIZON = 10    # à un jour, le DM en place garde 7 points de puissance de plus
# Calendrier de relecture du réel, fixé le 2027-01-01 AVANT toute lecture : 12 lectures, une tous les 21 signaux jugés, la dernière au 252e.
# Le changer après avoir vu des résultats annule la garantie.
LOOKS, LOOK_EVERY = 12, 21


def _sample(ctx: Ctx, name: str) -> tuple[np.ndarray, np.ndarray]:
    """P(hausse) et hausse réalisée d'un échantillon, dans l'ordre du temps, un seul chemin CPCV."""
    d = ctx.evaluated((name,))
    d = d[d["p_up"].notna()]
    return d["p_up"].to_numpy(dtype=float), d["ut"].to_numpy(dtype=float)


def _corp(ctx: Ctx) -> dict:
    """VF8 : score de Brier = calibrage raté (MCB) - tri réussi (DSC) + incertitude (UNC), à côté de l'écart de calibration (ECE)."""
    samples = []
    for name in ("test", "holdout"):
        p, up = _sample(ctx, name)
        if len(p) >= MIN_ROWS:
            samples.append({"sample": name, "ece": sc.reliability(p, up, 10, "quantile")["ece"],
                            **score_corp.decomposition(p, up, horizon=max(1, ctx.fr.horizon), n_null=N_NULL)})
    return {"available": True, "samples": samples} if samples else {"available": False, "reason": "not_enough"}


def _pit(ctx: Ctx) -> dict:
    """VF9 : où tombe le rendement réalisé dans la loi prévue, sur les signaux RÉELS jugés. Jamais sur le contrôle final : le modèle enregistré,
    refait sur tout l'historique, l'a vu."""
    from patrick.analysis.frames import forward_and_daily, load_levels

    fr, h = ctx.fr, max(1, ctx.fr.horizon)
    rows = ctx.conn.execute(
        "SELECT ts, y_value FROM prediction INDEXED BY sqlite_autoindex_prediction_1 WHERE trial_id = ? AND split = 'live' "
        "AND y_value IS NOT NULL AND y_true IS NOT NULL AND COALESCE(live_backfill, 0) = 0 ORDER BY ts", (fr.trial["trial_id"],)).fetchall()
    if not rows:
        is_value = (fr.config.get("objective") or {}).get("task") == "value" or str(fr.run["target"]).endswith("__val")
        return {"available": False, "reason": "no_judged" if is_value else "not_value"}
    need = score_pit.MIN_BLOCKS * h
    if len(rows) < need:
        return {"available": True, "measurable": False, "n": len(rows), "need": need}
    model = _value_model(fr.trial.get("artifact_path"))
    if model is None or getattr(model, "residuals_", None) is None:
        return {"available": False, "reason": "no_model"}
    if getattr(model, "quantile_models_", None):
        return {"available": False, "reason": "quantile_mode"}
    levels, bench, _ = load_levels({**fr.run, "snapshot_id": None}, fr.config)       # le plus récent : celui du run s'arrête avant le réel
    if levels is None:
        return {"available": False, "reason": "no_returns"}
    _, fwd, _, _ = forward_and_daily(levels, bench, fr.config, fr.horizon)
    real = fwd.reindex(pd.to_datetime([str(r[0])[:10] for r in rows])).to_numpy(dtype=float)
    point = np.array([r[1] for r in rows], dtype=float)
    ok = np.isfinite(real) & np.isfinite(point)
    if ok.sum() < need:
        return {"available": True, "measurable": False, "n": int(ok.sum()), "need": need}
    pit = score_pit.pit_from_sample(real[ok], point[ok], model.residuals_)
    counts, _ = np.histogram(pit, bins=10, range=(0, 1))
    return {"available": True, "measurable": True, "n": int(ok.sum()), "need": need, "shares": (counts / counts.sum()).tolist(),
            "knuppel": score_pit.knuppel_test(pit, h)["p_value"], "berkowitz": score_pit.berkowitz_test(pit)["p_value"] if h == 1 else None}


def _coverage(ctx: Ctx) -> dict:
    """VF10 : couverture de l'ensemble de directions, seuil adaptatif et seuil piloté (PID). Les deux n'utilisent que les issues déjà connues au
    jour du signal (`conformal_online`) ; `conformal_for_trial`, affiché sur la page du run, ne tient pas compte de ce délai."""
    parts = [_sample(ctx, name) for name in ("test", "holdout", "live")]
    p, up = np.concatenate([a for a, _ in parts]), np.concatenate([b for _, b in parts])
    if len(p) < MIN_ROWS:
        return {"available": False, "reason": "not_enough"}
    h = max(1, ctx.fr.horizon)
    scores = np.where(up == 1, 1 - p, p)
    rows = []
    for name, q in (("adaptive", conformal_online.adaptive_thresholds(scores, ALPHA, horizon=h)),
                    ("pid", conformal_online.pid_thresholds(scores, ALPHA, horizon=h))):
        started = ~np.isposinf(q)
        says_up, says_down = (1 - p <= q) & started, (p <= q) & started
        single = says_up ^ says_down
        rows.append({"method": name, **conformal_online.summary(scores, q), "called": int(single.sum()),
                     "called_share": float(single.sum() / started.sum()) if started.any() else None,
                     "called_accuracy": float((says_up[single] == (up[single] == 1)).mean()) if single.any() else None})
    return {"available": True, "nominal": 1 - ALPHA, "up_rate": float(up.mean()), "n": len(p), "rows": rows}


def _equivalence(ctx: Ctx) -> dict:
    """VF11 : « pas de différence prouvée » n'est pas « équivalents ». Écart d'AUC au contrôle final, champion contre ses rivaux récents (ou
    champion contre ce run), jugé contre une marge de `AUC_MARGIN`."""
    fr, h = ctx.fr, max(1, ctx.fr.horizon)
    run_id, target = fr.run["run_id"], fr.run["target"]
    champ = ctx.conn.execute("SELECT run_id FROM champion WHERE target = ? AND horizon = ?", (target, fr.horizon)).fetchone()
    if champ is None:
        return {"available": False, "reason": "no_rival"}
    rivals = [run_id]
    if champ[0] == run_id:
        rivals = [r[0] for r in ctx.conn.execute(
            "SELECT r.run_id FROM run r JOIN trial t ON t.run_id = r.run_id AND t.is_best = 1 WHERE r.target = ? AND r.horizon = ? "
            "AND r.status = 'done' AND r.run_id <> ? ORDER BY r.started_at DESC LIMIT 25", (target, fr.horizon, run_id))]
    rows = []
    for rival in rivals:
        if len(rows) >= MAX_RIVALS:
            break
        both = model_set.candidate_p_up(ctx.conn, target, fr.horizon, [champ[0], rival])
        if both.empty or champ[0] not in both or rival not in both:
            continue
        gap = small_sample.fixed_b_auc_gap(both["_up"], both[champ[0]], both[rival], h)
        rows.append({"run_id": rival, "n": gap["n"], "gap": gap["diff"], **small_sample.equivalence_test(gap["diff"], gap["se"], AUC_MARGIN, gap["df"])})
    return {"available": True, "champion_run": champ[0], "margin": AUC_MARGIN, "rows": rows} if rows else {"available": False, "reason": "no_rival"}


def _fixed_b(ctx: Ctx) -> dict:
    """VF13 : le test de Diebold-Mariano en place et sa version « fixed-b », mêmes pertes (Brier du modèle contre le taux de hausse des plis de
    test, connu avant le contrôle final). À partir de 10 séances seulement."""
    h = max(1, ctx.fr.horizon)
    if h < FIXED_B_MIN_HORIZON:
        return {"available": False, "reason": "short_horizon", "min_horizon": FIXED_B_MIN_HORIZON}
    _, before = _sample(ctx, "test")
    p, up = _sample(ctx, "holdout")
    if len(before) < MIN_ROWS or len(p) < MIN_ROWS:
        return {"available": False, "reason": "not_enough"}
    rate = float(before.mean())
    loss, ref = (p - up) ** 2, (rate - up) ** 2
    return {"available": True, "n": len(p), "horizon": h, "rate": rate, "gain": float((ref - loss).mean()),
            "p_current": diebold_mariano(loss, ref, h)["p_value"], "p_fixed_b": small_sample.fixed_b_dm(loss, ref, h)["p_value"]}


def _looks(ctx: Ctx) -> dict:
    """VF15 : les signaux réels relus à dates fixées d'avance, seuils d'O'Brien et Fleming. Mêmes pertes que l'e-valeur (`sec_tests._e_value`) : Brier
    du modèle contre le taux de hausse connu avant le réel. Simulé avec ce calendrier : 4 à 6 % de fausses alertes selon l'horizon, contre 10 à 19 %
    sans correction."""
    known = ctx.evaluated(("test", "holdout"))
    rows = ctx.conn.execute(
        "SELECT ts, y_true, p_up FROM prediction INDEXED BY sqlite_autoindex_prediction_1 WHERE trial_id = ? AND split = 'live' "
        "AND y_true IS NOT NULL AND p_up IS NOT NULL AND COALESCE(live_backfill, 0) = 0 ORDER BY ts LIMIT ?",
        (ctx.fr.trial["trial_id"], LOOKS * LOOK_EVERY)).fetchall()
    if known.empty or not rows:
        return {"available": False, "reason": "no_judged"}
    rate = float(known["ut"].mean())
    up, p = np.array([float(r[1] >= 0.5) for r in rows]), np.array([r[2] for r in rows], dtype=float)
    loss, ref = (p - up) ** 2, (rate - up) ** 2
    out = []
    for k, bound in enumerate(multiplicity.obrien_fleming_bounds(np.arange(1, LOOKS + 1) / LOOKS), start=1):
        n = k * LOOK_EVERY
        if n > len(rows):
            break
        p_better = small_sample.fixed_b_dm(loss[:n], ref[:n], max(1, ctx.fr.horizon))["p_better"]
        z = float(stats.norm.isf(p_better)) if np.isfinite(p_better) else None
        out.append({"look": k, "n": n, "date": str(rows[n - 1][0])[:10], "gain": float((ref - loss)[:n].mean()), "z": z, "bound": float(bound),
                    "crossed": z is not None and z > bound})
    return {"available": True, "looks": LOOKS, "every": LOOK_EVERY, "n": len(rows), "rate": rate, "rows": out,
            "crossed": next((r["look"] for r in out if r["crossed"]), None)}


def second_look(ctx: Ctx) -> dict:
    return {"available": True, "horizon": max(1, ctx.fr.horizon), "looks": _looks(ctx), "corp": _corp(ctx), "pit": _pit(ctx), "coverage": _coverage(ctx),
            "equivalence": _equivalence(ctx), "fixed_b": _fixed_b(ctx)}
