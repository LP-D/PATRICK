"""Un run de reinforcement learning, du téléchargement au fichier de résultats.

Appelé par `worker.py` pour un job dont la configuration porte `"kind": "rl"` ; la sortie standard (marqueurs `[RL-DATA]`, `[RL-TRAIN]`,
`[RL-EVAL]`, `[RL-PROGRESS] fait/total`, `[RL-SAVE]`) alimente la barre d'avancement du job. Écrit dans `config.output.dir` :
`rl_result.json` (tout le résultat), `rl_oos.csv` (une ligne par date hors échantillon), `rl_journal.csv.gz` (`rl.journal`) et les modèles du dernier pli (`models/`).
"""
from __future__ import annotations

import json
import os
import sqlite3
import time

import numpy as np
import pandas as pd

from patrick.data.ingest import ensure_launchable_target, ingest
from patrick.data.session_calendar import CURRENT_SESSION_RULE
from patrick.data.sources.yfinance_source import clean_symbol
from patrick.data.store import DataStore
from patrick.rl import costs as rl_costs
from patrick.rl import data as rl_data
from patrick.rl import partial as rl_partial
from patrick.rl import reading as rl_reading
from patrick.rl import walkforward
from patrick.rl.config import RLRunConfig


def _config_dict(text: str | None) -> dict:
    try:
        out = json.loads(text or "")
    except ValueError:
        return {}
    return out if isinstance(out, dict) else {}


def count_prior_rl_runs(db_path: str | None, target: str, exclude_job: str | None = None) -> int:
    """Nombre de runs RL TERMINÉS sur cette cible (hors le job courant) : chacun est un essai de plus dans le Sharpe déflaté, pour la
    même raison que les configurations Optuna comptent dans celui du ML (un Sharpe choisi parmi N tentatives est gonflé). Un run en
    échec n'a produit aucun Sharpe et ne compte pas, sauf s'il a laissé un résultat partiel (`rl.partial`) : ce Sharpe-là a été vu."""
    if not db_path or not os.path.exists(db_path):
        return 0
    try:
        conn = sqlite3.connect(db_path)
        try:
            row = conn.execute("SELECT COUNT(*) FROM job WHERE status = 'done' AND job_id != ? "
                               "AND config_json LIKE '%\"kind\":\"rl\"%' AND config_json LIKE ?",
                               (exclude_job or "", f'%"target_symbol":"{target}"%')).fetchone()
            stopped = conn.execute("SELECT job_id, phase, config_json FROM job WHERE status = 'error' AND job_id != ? "
                                   "AND config_json LIKE '%\"kind\":\"rl\"%' AND config_json LIKE ?",
                                   (exclude_job or "", f'%"target_symbol":"{target}"%')).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return 0
    seen = sum(1 for job_id, phase, config in stopped if phase == "deleted" or rl_partial.find(_config_dict(config), job_id))
    return int(row[0] or 0) + seen


def _native(obj):
    if isinstance(obj, dict):
        return {str(k): _native(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_native(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return [_native(v) for v in obj.tolist()]
    if isinstance(obj, (np.bool_, bool)):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        f = float(obj)
        return f if np.isfinite(f) else None
    if isinstance(obj, (pd.Timestamp,)):
        return obj.strftime("%Y-%m-%d")
    return obj


def ruin_warning(result: dict, max_leverage: float) -> str | None:
    """Avertissement affiché avec les résultats quand la stratégie a perdu tout son capital (rendement d'une période à -100 % ou pire), ou quand
    un pli l'a perdu : après la ruine le compte reste vide, les chiffres de risque ne se comparent plus à ceux d'une stratégie vivante."""
    strategy = result.get("strategy") or {}
    folds = [f["fold"] for f in result.get("folds") or [] if (f.get("strategy") or {}).get("ruined")]
    if not strategy.get("ruined") and not folds:
        return None
    where = f" le {strategy['ruin_date']}" if strategy.get("ruin_date") else ""
    in_folds = f" (pli {', '.join(str(f) for f in folds)})" if folds else ""
    return (f"Capital épuisé{where}{in_folds} : une période à -100 % ou pire (position courte pendant une hausse de plus de 100 %, ou levier de "
            f"{max_leverage:g} pendant une baisse de plus de {100 / max(max_leverage, 1e-9):.0f} %). Le compte reste vide ensuite : position et "
            "rendement nuls. Une stratégie qui peut tout perdre en un jour n'est pas exploitable ; réduire le levier ou n'autoriser que les positions longues.")


def run_rl(config: RLRunConfig, store: DataStore | None = None, db_path: str | None = None, job_id: str | None = None,
           force_ingest: bool = False, progress=print) -> dict:
    from patrick.pipeline.engine import _align_raw
    from patrick.rl import agents

    agents.require_rl()
    t0 = time.time()
    store = store or DataStore()
    # Règle des séances d'aujourd'hui (ADR 0007), comme un run ML neuf : sans elle une paire Yahoo `=X` (barre datée du DÉBUT de la journée)
    # voyait les clôtures du jour (or, S&P 500...) qui expliquent son propre mouvement. Les 21 runs RL de change du moteur 1 en tiraient des
    # Sharpe de 2 à 5, nuls dès qu'on décale les positions d'un jour (analyse du 2026-11-16).
    config.objective.session_rule = CURRENT_SESSION_RULE
    run_cfg = config.to_run_config()
    progress(f"[RL-DATA] ingestion de {config.objective.target_symbol} et de son univers")
    raw = ingest(config.objective, config.universe, store, force=force_ingest, data_quality=config.data_quality)
    raw = ensure_launchable_target(raw, config.objective, config.data_quality, forced=force_ingest,  # ni cible arrêtée, ni cours figés
                                   reingest=lambda: ingest(config.objective, config.universe, store, force=True, data_quality=config.data_quality))
    raw = _align_raw(raw, run_cfg, resumed=False)
    target_col = clean_symbol(config.objective.target_symbol)
    data = rl_data.build_rl_data(raw, config, target_col)
    if config.rl.liquidity_spread:
        data.spread_bps = rl_data.liquidity_spread_rows(config.objective.target_symbol, config.universe.start_date, data.dates,
                                                        float(config.rl.slippage_bps))
        progress("[RL-DATA] glissement : demi-spread de Corwin-Schultz du jour" if data.spread_bps is not None
                 else "[RL-DATA] glissement fixe : pas de plus hauts / plus bas pour estimer le spread")
    n_trials = count_prior_rl_runs(db_path, config.objective.target_symbol, exclude_job=job_id) + 1

    out_dir = config.output.dir
    os.makedirs(out_dir, exist_ok=True)
    models_dir = os.path.join(out_dir, "models")
    last_fold = {"index": -1}
    saved: list[str] = []

    def on_model(fold_index: int, seed_index: int, model) -> None:
        if fold_index != last_fold["index"]:
            last_fold["index"] = fold_index
            saved.clear()
        os.makedirs(models_dir, exist_ok=True)
        path = os.path.join(models_dir, f"{config.name}_last_fold_seed{seed_index + 1}.zip")
        model.save(path)
        saved.append(path)

    head = {"kind": "rl", "name": config.name, "target": config.objective.target_symbol, "algo": config.rl.algo,
            "engine_version": int(config.rl.engine_version), "session_rule": int(config.objective.session_rule), "n_rows": data.n,
            "start": f"{data.dates[0]:%Y-%m-%d}", "end": f"{data.dates[-1]:%Y-%m-%d}", "n_features_pool": int(data.features.shape[1])}

    def on_fold(so_far: dict) -> None:
        rl_partial.save(out_dir, job_id, _native({**head, **so_far, "warnings": data.warnings, "config": json.loads(config.model_dump_json()),
                                                  "elapsed_s": time.time() - t0}))

    result = walkforward.run_walkforward(
        data, config, agents.train_agent, agents.policy_from_model, agents.ensemble_policy, progress=progress,
        n_trials=n_trials, on_model=on_model, on_fold=on_fold)
    oos = result.pop("oos")
    progress(f"[RL-SAVE] écriture des résultats dans {out_dir}")
    csv_path = os.path.join(out_dir, "rl_oos.csv")
    pd.DataFrame({"date": oos["dates"], "position": oos["position"], "net_return": oos["net"], "cost": oos["cost"],
                  "buy_hold_return": oos["buy_hold"], "momentum_return": oos["momentum"], "trend_return": oos["trend"],
                  "agent_position": oos["agent_position"], "agent_net_return": oos["agent_net"],
                  "agent_controls": oos["agent_controls"].astype(int)}).to_csv(csv_path, index=False)
    journal_path = os.path.join(out_dir, "rl_journal.csv.gz")
    result.pop("journal").to_csv(journal_path, index=False)
    diagnostics = result.pop("diagnostics", [])
    payload = {
        **head,
        "warnings": [*data.warnings, *diagnostics, *filter(None, [
            ruin_warning(result, float(config.rl.max_leverage)),
            rl_costs.cost_warning(config.objective.target_symbol, config.rl.cost_bps, config.rl.slippage_bps)])], **result,
        "elapsed_s": time.time() - t0, "config": json.loads(config.model_dump_json()),
        "artifacts": {"result_json": os.path.join(out_dir, "rl_result.json"), "oos_csv": csv_path, "journal_csv": journal_path,
                      **{f"model_seed{i + 1}": p for i, p in enumerate(saved)}},
    }
    payload = _native(payload)
    with open(os.path.join(out_dir, "rl_result.json"), "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, allow_nan=False)
    rl_partial.discard(out_dir, job_id)
    progress(f"[RL-SAVE] terminé en {payload['elapsed_s']:.0f} s")
    progress(f"[RL-RESULT] {rl_reading.log_line(payload)}")
    return payload
