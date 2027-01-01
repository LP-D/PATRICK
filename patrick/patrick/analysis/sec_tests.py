"""Section « Tests complémentaires » d'un run (lot J, 2026-12-23) : ce que les tests du duel ne disent pas.

Tout est INFORMATIF : rien ici ne change un champion, un duel ou un fonds. Les prédictions du contrôle final sont relues telles que stockées,
aucun modèle n'est réévalué ; comme `validation/model_set.py`, c'est une lecture diagnostique qui ne s'ajoute pas au registre du holdout."""
from __future__ import annotations

import logging
import warnings

import numpy as np
import pandas as pd

from patrick.analysis.context import Ctx
from patrick.tracking import usage
from patrick.validation import metric_panel, model_set
from patrick.validation.diebold_mariano import MIN_BLOCKS_PER_HORIZON
from patrick.validation.forecast_tests import encompassing_test, murphy_diagram
from patrick.validation.giacomini_white import volatility_predictability

logger = logging.getLogger(__name__)
MAX_RIVALS = 5
MAX_ARTIFACT_BYTES = 400 * 1024 * 1024
MAX_HISTORY = 2000


def holm(pvalues: list[float | None]) -> list[float | None]:
    """Correction de Holm (taux d'erreur de la famille), les tests non rendus (None ou NaN) restant hors de la famille."""
    known = [i for i, p in enumerate(pvalues) if p is not None and np.isfinite(p)]
    out: list[float | None] = [None] * len(pvalues)
    running = 0.0
    for rank, i in enumerate(sorted(known, key=lambda j: pvalues[j])):
        running = max(running, min(1.0, (len(known) - rank) * pvalues[i]))
        out[i] = round(running, 4)
    return out


def _pair(ctx: Ctx) -> dict:
    """Le run contre le champion de sa paire (ou, sur la page du champion, contre ses rivaux les plus récents)."""
    fr, conn = ctx.fr, ctx.conn
    run_id, target, h = fr.run["run_id"], fr.run["target"], max(1, fr.horizon)
    champ = conn.execute("SELECT run_id FROM champion WHERE target = ? AND horizon = ?", (target, fr.horizon)).fetchone()
    if champ is None:
        return {"available": False, "reason": "no_rival"}
    is_champion = champ[0] == run_id
    if is_champion:
        rivals = [r[0] for r in conn.execute(
            "SELECT r.run_id FROM run r JOIN trial t ON t.run_id = r.run_id AND t.is_best = 1 WHERE r.target = ? AND r.horizon = ? "
            "AND r.status = 'done' AND r.run_id <> ? ORDER BY r.started_at DESC LIMIT 25", (target, fr.horizon, run_id))]
    else:
        rivals = [run_id]
    rows, murphy, murphy_run = [], None, None
    for rival in rivals:
        if len(rows) >= MAX_RIVALS:
            break
        frame = model_set.candidate_p_up(conn, target, fr.horizon, [champ[0], rival])
        if frame.empty or champ[0] not in frame or rival not in frame:
            continue
        up, pc, pr = frame["_up"].to_numpy(), frame[champ[0]].to_numpy(), frame[rival].to_numpy()
        rows.append({"run_id": rival, **encompassing_test(up, pc, pr, h),
                     "brier_champion": float(np.mean((pc - up) ** 2)), "brier_rival": float(np.mean((pr - up) ** 2))})
        if murphy is None:
            murphy, murphy_run = murphy_diagram(up, pc, pr), rival
    if not rows:
        return {"available": False, "reason": "no_rival"}
    for row, p in zip(rows, holm([r["p_value"] for r in rows]), strict=True):
        row["p_holm"] = p
    return {"available": True, "champion_run": champ[0], "is_champion": is_champion, "encompassing": rows, "murphy": murphy,
            "murphy_run": murphy_run, "auc": _joint_auc(ctx, champ[0], [r["run_id"] for r in rows], h), "min_blocks": MIN_BLOCKS_PER_HORIZON, "horizon": h}


def _joint_auc(ctx: Ctx, champion: str, rivals: list[str], h: int) -> list[dict]:
    """AM25 : AUC du champion et de ses rivaux sur leurs dates communes, intervalles simultanés ; vide sous le minimum de blocs."""
    frame = model_set.candidate_p_up(ctx.conn, ctx.fr.run["target"], ctx.fr.horizon, [champion, *rivals])
    if frame.empty or len(frame) / h < MIN_BLOCKS_PER_HORIZON:
        return []
    res = metric_panel.simultaneous_auc_intervals(frame["_up"], {c: frame[c] for c in frame.columns if c != "_up"}, h)
    return [{"run_id": k, **v} for k, v in res.items()]


def _value_model(path: str | None):
    found = usage.find_model(path)
    if found is None or found.stat().st_size > MAX_ARTIFACT_BYTES:
        return None
    try:
        import joblib
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")                       # modèle enregistré avec une autre version de scikit-learn
            return joblib.load(found).get("model")
    except Exception as exc:  # noqa: BLE001 -- fichier d'un autre environnement : la note est simplement indisponible
        logger.debug("modèle de valeur illisible (%s) : %s: %s", path, type(exc).__name__, exc)
        return None


def _crps(ctx: Ctx) -> dict:
    """CRPS des prévisions de valeur exacte faites en réel, contre la loi des rendements passés (« climatologie »).

    Au contrôle final, le CRPS est mesuré pendant le run (`_crps_holdout`) : le modèle enregistré, refait sur tout l'historique, l'a vu."""
    from patrick.analysis.frames import forward_and_daily, load_levels
    from patrick.validation.metrics import crps_sample

    fr, h = ctx.fr, max(1, ctx.fr.horizon)
    if (fr.config.get("objective") or {}).get("task") != "value" and not str(fr.run["target"]).endswith("__val"):
        rows = ctx.conn.execute("SELECT 1 FROM prediction INDEXED BY sqlite_autoindex_prediction_1 WHERE trial_id = ? AND y_value IS NOT NULL LIMIT 1",
                                (fr.trial["trial_id"],)).fetchall()
        if not rows:
            return {"available": False, "reason": "not_value"}
    rows = ctx.conn.execute(
        "SELECT ts, y_value FROM prediction INDEXED BY sqlite_autoindex_prediction_1 WHERE trial_id = ? AND split = 'live' "
        "AND y_value IS NOT NULL AND y_true IS NOT NULL AND COALESCE(live_backfill, 0) = 0 ORDER BY ts", (fr.trial["trial_id"],)).fetchall()
    if not rows:
        return {"available": False, "reason": "no_judged"}
    model = _value_model(fr.trial.get("artifact_path"))
    if model is None or getattr(model, "residuals_", None) is None:
        return {"available": False, "reason": "no_model"}
    if getattr(model, "quantile_models_", None):
        return {"available": False, "reason": "quantile_mode"}
    levels, bench, _ = load_levels({**fr.run, "snapshot_id": None}, fr.config)       # le plus récent : celui du run s'arrête avant le réel
    if levels is None:
        return {"available": False, "reason": "no_returns"}
    _, fwd, _, _ = forward_and_daily(levels, bench, fr.config, fr.horizon)
    days = pd.to_datetime([str(r[0])[:10] for r in rows])
    real = fwd.reindex(days).to_numpy(dtype=float)
    point = np.array([r[1] for r in rows], dtype=float)
    ok = np.isfinite(real) & np.isfinite(point)
    n = int(ok.sum())
    out = {"available": True, "n": n, "blocks": n / h, "min_blocks": MIN_BLOCKS_PER_HORIZON, "measurable": n / h >= MIN_BLOCKS_PER_HORIZON,
           "crps": None, "crps_history": None, "mae": None, "skill": None}
    if not out["measurable"]:
        return out
    history = fwd.dropna()
    history = history[history.index < days[0] - pd.offsets.BDay(h)].to_numpy()[-MAX_HISTORY:]      # rendements connus avant le premier signal
    own = float(np.mean(crps_sample(real[ok], point[ok], model.residuals_)))
    ref = float(np.mean(crps_sample(real[ok], np.zeros(n), history))) if len(history) >= 100 else None
    return {**out, "crps": own, "crps_history": ref, "mae": float(np.mean(np.abs(real[ok] - point[ok]))),
            "skill": 1 - own / ref if ref else None}


def _crps_holdout(ctx: Ctx) -> dict:
    """CRPS du contrôle final, écrit par le run (`models/value.holdout_crps`) avec les erreurs du modèle ajusté avant ce contrôle. Absent des
    runs d'avant le 23/12/2026, qui ne gardaient pas la valeur prévue."""
    trial_id = ctx.fr.trial["trial_id"]
    found = dict(ctx.conn.execute("SELECT metric, value FROM fold_metric WHERE trial_id = ? AND split = 'holdout' AND metric IN ('CRPS', 'CRPS_ref')",
                                  (trial_id,)).fetchall())
    if "CRPS" not in found or not found.get("CRPS_ref"):
        return {"available": False}
    n = ctx.conn.execute("SELECT COUNT(*) FROM prediction INDEXED BY sqlite_autoindex_prediction_1 WHERE trial_id = ? AND split = 'holdout' "
                         "AND y_value IS NOT NULL", (trial_id,)).fetchone()[0]
    return {"available": True, "n": n, "crps": found["CRPS"], "crps_history": found["CRPS_ref"], "skill": 1 - found["CRPS"] / found["CRPS_ref"]}


VOL_WINDOW = 20


def _volatility(ctx: Ctx) -> dict:
    """QT24 : gain de Brier du modèle sur le taux de hausse passé, par niveau de volatilité (tiers calculés sur le passé seulement)."""
    fr, h = ctx.fr, max(1, ctx.fr.horizon)
    if fr.daily is None or fr.fwd is None:
        return {"available": False, "reason": "no_returns"}
    vol = fr.daily.rolling(VOL_WINDOW).std()
    d = ctx.evaluated(("test", "holdout"))
    d = d[d["p_up"].notna()]
    samples = []
    for name in ("holdout", "test"):
        g = d[d["split_name"] == name]
        if g.empty:
            continue
        before = int(fr.fwd.index.searchsorted(g["ts"].min()))
        past_vol, past_up = vol.iloc[:before].dropna(), fr.fwd.iloc[:max(0, before - h)].dropna()     # issues déjà connues ce jour-là
        if len(past_vol) < 250 or len(past_up) < 250:
            continue
        cuts, base = np.quantile(past_vol, [1 / 3, 2 / 3]), float((past_up > 0).mean())
        up, p = g["ut"].to_numpy(dtype=float), g["p_up"].to_numpy(dtype=float)
        res = volatility_predictability((p - up) ** 2, (base - up) ** 2, g["ts"].map(vol).to_numpy(dtype=float), cuts, h)
        samples.append({"sample": name, "reference": base, **res})
    return {"available": True, "samples": samples} if samples else {"available": False, "reason": "not_enough"}


def _chance(ctx: Ctx) -> dict:
    """QT25 : le contrôle final dépasse-t-il le hasard ? Chaque prédiction n'est comparée qu'aux précédentes, contre le taux de hausse d'avant
    (`validation/pooled_signal.causal_test`, ADR 0060). Remplace un placebo par décalage que toute prédiction liée au niveau du cours trompait."""
    from patrick.validation.pooled_signal import MIN_BLOCKS, causal_test
    h = max(1, ctx.fr.horizon)
    d = ctx.evaluated(("holdout",))
    d = d[d["p_up"].notna()].sort_values("ts")
    if len(d) / h < MIN_BLOCKS:
        return {"available": False, "reason": "blocks", "blocks": len(d) / h, "need": MIN_BLOCKS}
    past = ctx.evaluated(("test",)).sort_values("ts")
    past = past[past["ts"] < d["ts"].min()]["ut"].iloc[:-h]                     # étiquettes déjà échues au premier jour du contrôle final
    res = causal_test(d["ut"].to_numpy(dtype=float), d["p_up"].to_numpy(dtype=float), h, float(past.mean()) if len(past) >= 250 else None)
    return {"available": bool(np.isfinite(res["p_value"])), "reason": "not_enough", **res}


def _e_value(ctx: Ctx) -> dict:
    """QT19 : l'e-valeur du modèle sur ses signaux réels jugés, contre le taux de hausse de son test et de son contrôle final (connu avant)."""
    from patrick.tracking.live_record import E_ALARM, e_process
    fr = ctx.fr
    known = ctx.evaluated(("test", "holdout"))
    rows = ctx.conn.execute(
        "SELECT ts, y_true, p_up FROM prediction INDEXED BY sqlite_autoindex_prediction_1 WHERE trial_id = ? AND split = 'live' "
        "AND y_true IS NOT NULL AND p_up IS NOT NULL AND COALESCE(live_backfill, 0) = 0 ORDER BY ts", (fr.trial["trial_id"],)).fetchall()
    if known.empty or not rows:
        return {"available": False, "reason": "no_judged"}
    base = float(known["ut"].mean())
    path = e_process([r[2] for r in rows], [base] * len(rows), [float(r[1] >= 0.5) for r in rows], fr.horizon)
    return {"available": True, "t": [str(r[0])[:10] for r in rows], "e": path, "current": path[-1], "max": max(path), "alarm": E_ALARM,
            "reference": base, "n": len(rows)}


def extra_tests(ctx: Ctx) -> dict:
    return {"available": True, "horizon": max(1, ctx.fr.horizon), "pair": _pair(ctx), "crps": _crps(ctx), "crps_holdout": _crps_holdout(ctx),
            "volatility": _volatility(ctx), "chance": _chance(ctx), "e_value": _e_value(ctx)}
